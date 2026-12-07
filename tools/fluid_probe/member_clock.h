// Per-thread, bracketed Linux scheduler and CPU counters.
#pragma once
#include <charconv>
#include <cstdint>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
#include <sched.h>
#include <sys/resource.h>

namespace {
struct ThreadSample {
    int64_t before{}, after{}, cpu{}, queue{};
    long voluntary{}, involuntary{};
    int processor{};
};

int64_t monotonicNs() {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return int64_t(t.tv_sec) * 1000000000 + t.tv_nsec;
}

struct SchedulerReader {
    int fd = open("/proc/thread-self/schedstat", O_RDONLY | O_CLOEXEC);
    int tid = static_cast<int>(syscall(SYS_gettid));
    ~SchedulerReader() { if (fd >= 0) close(fd); }

    bool sample(ThreadSample& s) const {
        s.before = monotonicNs();
        char buffer[128];
        const auto n = pread(fd, buffer, sizeof(buffer), 0);
        if (n <= 0) return false;
        const char* end = buffer + n;
        int64_t runtime;
        auto first = std::from_chars(buffer, end, runtime);
        if (first.ec != std::errc{}) return false;
        auto next = first.ptr;
        while (next < end && *next == ' ') ++next;
        if (std::from_chars(next, end, s.queue).ec != std::errc{}) return false;
        timespec t{};
        rusage usage{};
        if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) || getrusage(RUSAGE_THREAD, &usage)) return false;
        s.cpu = int64_t(t.tv_sec) * 1000000000 + t.tv_nsec;
        s.voluntary = usage.ru_nvcsw;
        s.involuntary = usage.ru_nivcsw;
        s.processor = sched_getcpu();
        s.after = monotonicNs();
        return s.processor >= 0;
    }
};

}
