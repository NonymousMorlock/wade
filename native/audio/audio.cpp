#include "audio.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <mutex>
#if defined(WADE_AUDIO_TRACE_HISTORY) || defined(WADE_AUDIO_TRACE_CAPTURE)
#include <cinttypes>
#include <cstdio>
#endif

namespace {
constexpr double pi = 3.14159265358979323846;
constexpr int capacity = 256;
struct Bin { int64_t time, delivered; uint64_t frame; double value; };
std::mutex mutex;
WadeAudioStats stats{};
std::array<Bin, capacity> bins{};
int count = 0, write = 0, binSamples = 0;
double gain = 4, previous = 0, dc = 0, envelope = 0, sum = 0;
const double dcPole = std::exp(-2 * pi * 20 / 48000);
const double envelopePole = std::exp(-2 * pi * 2 / 48000);
bool enabled = false;
int64_t offset = 0;
void (*stopCapture)() = nullptr;
unsigned char* (*takePacket)(unsigned char*, unsigned int*, size_t*) = nullptr;
void (*freePacket)(void*) = nullptr;

void clear() {
  count = write = binSamples = 0;
  previous = dc = envelope = sum = 0;
  stats.frames = 0;
  stats.origin_us = stats.last_callback_us = 0;
  stats.level = stats.peak = stats.clock_error_ms = 0;
  ++stats.epoch;
}

int process(const float* pcm, uint32_t frames, uint32_t channels, int64_t now) {
  const auto begin = wade_audio_now();
  std::lock_guard<std::mutex> guard(mutex);
  if (!enabled) return 0;
  if (!pcm || !frames || frames > 5760 || channels < 1 || channels > 2) {
    ++stats.invalid;
    clear();
    return -1;
  }
  // Validate the entire packet before changing DSP state (even channels that
  // cancel). Access via memcpy also permits unaligned plugin-owned byte arrays.
  auto sample = [&](uint32_t i) {
    float x;
    std::memcpy(&x, reinterpret_cast<const unsigned char*>(pcm) + i * 4, 4);
    return x;
  };
  for (uint32_t i = 0; i < frames * channels; ++i) {
    if (!std::isfinite(sample(i))) {
      ++stats.invalid;
      clear();
      return -1;
    }
  }
  if (stats.last_callback_us) {
    const int64_t predicted = stats.origin_us +
        std::llround((stats.frames + frames) * 1000000.0 / 48000);
    stats.clock_error_ms = (now - predicted) / 1000.0;
    if (std::abs(now - predicted) > 120000 ||
        now - stats.last_callback_us > 180000 || now <= stats.last_callback_us) {
      ++stats.resyncs;
      clear();
    }
  }
  if (!stats.last_callback_us)
    stats.origin_us = now - std::llround(frames * 1000000.0 / 48000);
  stats.last_callback_us = now;
  ++stats.callbacks;
  for (uint32_t i = 0; i < frames; ++i) {
    double mono = 0;
    for (uint32_t c = 0; c < channels; ++c) {
      const double x = sample(i * channels + c);
      if (std::abs(x) >= 1) ++stats.clipped;
      mono += std::clamp(x, -1.0, 1.0) / channels;
    }
    dc = mono - previous + dcPole * dc;
    previous = mono;
    envelope = (1 - envelopePole) * std::abs(dc) + envelopePole * envelope;
    stats.level = std::clamp(envelope * gain, 0.0, 1.0);
    sum += 6 * stats.level * std::sin(2 * pi * 6 * (stats.frames + .5) / 48000);
    ++stats.frames;
    if (++binSamples == 144) {
      const double mean = sum / 144;
      bins[write] = {stats.origin_us + static_cast<int64_t>(stats.frames / 144 - 1) * 3000,
                     now, stats.frames, mean};
      write = (write + 1) % capacity;
      if (count == capacity) ++stats.overwritten;
      count = std::min(count + 1, capacity);
      stats.peak = std::max(stats.peak, std::abs(mean));
      sum = 0;
      binSamples = 0;
    }
  }
  stats.max_processing_ms = std::max(stats.max_processing_ms,
                                    (wade_audio_now() - begin) / 1000.0);
  return 0;
}

void microphone(const unsigned char* data, int length) {
  const auto begin = wade_audio_now();
  const auto now = begin + offset;
  if (length > 0 && length % 4 == 0)
    process(reinterpret_cast<const float*>(data), length / 4, 1, now);
  else process(nullptr, 0, 1, now);
  // flutter_recorder 2.0.8 allocates this exact packet with new unsigned char[].
  delete[] data;
#ifdef WADE_AUDIO_TRACE_CAPTURE
  // Measure through packet release. Keep trace I/O outside the history lock.
  std::fprintf(stderr, "WADE_CAPTURE_PACKET %" PRId64 ",%d,%" PRId64 "\n",
               now, length, wade_audio_now() - begin);
#endif
}

void music(unsigned char* token, uint64_t /*notificationLength*/) {
  const auto now = wade_audio_now() + offset;
  unsigned int capture = 0;
  size_t length = 0;
  auto* data = takePacket(token, &capture, &length);
  if (!data) return;
  if (length && length % 8 == 0 && length / 8 <= 5760)
    process(reinterpret_cast<const float*>(data), length / 8, 2, now);
  else process(nullptr, 0, 2, now);
  freePacket(data);
}
} // namespace

extern "C" {
uint32_t wade_audio_abi() { return 1; }
int64_t wade_audio_now() {
  return std::chrono::duration_cast<std::chrono::microseconds>(
      std::chrono::steady_clock::now().time_since_epoch()).count();
}
int wade_audio_reset(double value, int active) {
  if (!std::isfinite(value) || value < 1 || value > 10) return -1;
  std::lock_guard<std::mutex> guard(mutex);
  gain = value;
  enabled = active != 0;
  clear();
  return 0;
}
void wade_audio_stop() {
  // Never hold the history lock while joining plugin callback threads.
  if (stopCapture) stopCapture();
  stopCapture = nullptr;
  std::lock_guard<std::mutex> guard(mutex);
  enabled = false;
  const auto epoch = stats.epoch;
  stats = {};
  stats.epoch = epoch;
  clear();
}
int wade_audio_attach(const char* path, int source, int64_t engine,
                      double value, int64_t clockOffset) {
  if (!path || (source != 1 && source != 2) || !std::isfinite(value) ||
      value < 1 || value > 10) return -1;
  wade_audio_stop();
  // The plugins own engine lifecycle and keep their native-asset DSOs loaded.
  // RTLD_NOLOAD refuses an unexpected second instance or an uninitialized DSO.
  void* plugin = dlopen(path, RTLD_NOW | RTLD_NOLOAD);
  if (!plugin) return -2;
  if (source == 1) {
    using Register = void (*)(void (*)(bool*, float*), void (*)(const unsigned char*, int), int64_t);
    const auto registration = reinterpret_cast<Register>(
        dlsym(plugin, "flutter_recorder_setDartEventCallbackForEngine"));
    if (!registration) { dlclose(plugin); return -3; }
    offset = clockOffset;
    { std::lock_guard<std::mutex> guard(mutex); stats.source = source; }
    wade_audio_reset(value, 1);
    registration(nullptr, microphone, engine);
  } else {
    using Register = bool (*)(void (*)(unsigned char*, uint64_t), int64_t);
    using Start = int (*)(int, int, int, int, int, int);
    const auto registration = reinterpret_cast<Register>(dlsym(plugin, "setMixerOutputCallbackForEngine"));
    const auto start = reinterpret_cast<Start>(dlsym(plugin, "startMixerCapture"));
    const auto stop = reinterpret_cast<void (*)()>(dlsym(plugin, "stopMixerCapture"));
    takePacket = reinterpret_cast<decltype(takePacket)>(dlsym(plugin, "takeMixerOutputPacket"));
    freePacket = reinterpret_cast<decltype(freePacket)>(dlsym(plugin, "nativeFree"));
    if (!registration || !start || !stop || !takePacket || !freePacket) {
      dlclose(plugin); return -3;
    }
    offset = clockOffset;
    { std::lock_guard<std::mutex> guard(mutex); stats.source = source; }
    wade_audio_reset(value, 1);
    if (!registration(music, engine)) { wade_audio_stop(); dlclose(plugin); return -4; }
    stopCapture = stop;
    // Notification threshold = 512 stereo frames. Fixed-chunk mode requires
    // >=2048 frames in 5.5.1, so use the stream's threshold mode instead.
    const int result = start(0, 48000, 2, 49152, 4096, 0);
    if (result != 0) { wade_audio_stop(); dlclose(plugin); return -100 - result; }
  }
  // A loaded dependency already pins the DSO; balance our RTLD_NOLOAD reference.
  dlclose(plugin);
  return 0;
}
void wade_audio_stats(WadeAudioStats* output) {
  if (!output) return;
  std::lock_guard<std::mutex> guard(mutex);
  *output = stats;
}
int wade_audio_sample(int64_t start, uint32_t steps, double* output, int64_t* meta) {
  if (!steps || steps > 12 || !output || !meta) return -1;
  std::unique_lock<std::mutex> guard(mutex);
  std::fill(meta, meta + 4, 0);
  int missing = 0;
  for (uint32_t s = 0; s < steps; ++s) {
    const int64_t t = start + s * 3000;
    double integral = 0;
    int64_t covered = 0, delivered = 0;
    uint64_t endFrame = 0;
    for (int n = 0; n < count; ++n) {
      const auto& bin = bins[(write - 1 - n + capacity) % capacity];
      if (bin.time + 3000 <= t) break;
      const auto overlap = std::min(bin.time + 3000, t + 3000) - std::max(bin.time, t);
      if (overlap > 0) {
        integral += bin.value * overlap;
        covered += overlap;
        delivered = std::max(delivered, bin.delivered);
        endFrame = std::max(endFrame, bin.frame);
      }
    }
    output[s] = integral / 3000;
    if (covered != 3000) ++missing;
    if (s == steps - 1 && covered == 3000) {
      meta[0] = t + 1500;
      meta[1] = delivered;
      meta[2] = endFrame;
      meta[3] = stats.epoch;
    }
  }
#ifdef WADE_AUDIO_TRACE_HISTORY
  // All complete bins in this epoch are contiguous. These bounds describe
  // exactly what this read could use, even if its final substep was missing.
  const auto first = count ? bins[(write - count + capacity) % capacity].time : 0;
  const auto end = count ? bins[(write - 1 + capacity) % capacity].time + 3000 : 0;
  const auto epoch = stats.epoch;
  guard.unlock();
  std::fprintf(stderr, "WADE_AUDIO_HISTORY %" PRId64 ",%u,%" PRIu64
               ",%" PRId64 ",%" PRId64 ",%d,%" PRId64 "\n",
               start, steps, epoch, first, end, missing, meta[1]);
#endif
  return missing;
}
int wade_audio_probe(const float* pcm, uint32_t frames, uint32_t channels, int64_t arrival) {
  return process(pcm, frames, channels, arrival);
}
}
