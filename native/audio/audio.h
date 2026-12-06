#pragma once
#include <cstdint>

// Linux prototype, one audio session per process. All times use Dart's
// monotonic clock after an explicitly measured clock offset. These are native
// delivery timestamps and frame counts, NOT ADC/DAC timestamps or device IDs.
extern "C" {
struct WadeAudioStats {
  uint64_t epoch, frames, callbacks, resyncs, invalid, clipped, overwritten;
  int64_t last_callback_us, origin_us;
  double level, peak, max_processing_ms, clock_error_ms;
  uint64_t source;
};
int64_t wade_audio_now();
uint32_t wade_audio_abi();
// source: 1=recorder, 2=SoLoud; the pinned plugin must already be initialized.
int wade_audio_attach(const char* plugin, int source, int64_t engine_id,
                      double gain, int64_t clock_offset);
void wade_audio_stop();
int wade_audio_reset(double gain, int enabled);
void wade_audio_stats(WadeAudioStats* output);
// Integrate source bins against up to 12 physics substeps. Metadata contains
// estimated final covered bin midpoint, native delivery time, end frame, epoch.
int wade_audio_sample(int64_t start_us, uint32_t steps, double* output,
                      int64_t* metadata);
// Deterministic/headless boundary probe; never used by the app's input adapter.
int wade_audio_probe(const float* pcm, uint32_t frames, uint32_t channels,
                     int64_t arrival_us);
}
