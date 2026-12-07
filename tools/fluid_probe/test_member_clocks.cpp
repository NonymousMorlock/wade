// Exercise the diagnostic reader on a known CPU workload and a voluntary sleep.
#include "member_clock.h"
#include <cerrno>
#include <cstdio>
#include <initializer_list>

int main() {
    SchedulerReader reader;
    std::puts("work,body_ns,bracket_ns,thread_cpu_ns,runqueue_ns,voluntary,involuntary");
    for (bool sleeping : {false, true}) {
        ThreadSample a{}, b{};
        if (!reader.sample(a)) return 1;
        if (sleeping) {
            timespec duration{0, 80000000};
            while (nanosleep(&duration, &duration) != 0)
                if (errno != EINTR) return 1;
        } else {
            // Complete 80 ms charged to this thread even if it is preempted.
            timespec t{};
            do {
                if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) return 1;
            } while (int64_t(t.tv_sec) * 1000000000 + t.tv_nsec - a.cpu < 80000000);
        }
        if (!reader.sample(b)) return 1;
        const auto body = b.before - a.after;
        const auto brackets = (a.after - a.before) + (b.after - b.before);
        const auto cpu = b.cpu - a.cpu, queue = b.queue - a.queue;
        std::printf("%s,%lld,%lld,%lld,%lld,%ld,%ld\n", sleeping ? "sleep" : "cpu",
            static_cast<long long>(body), static_cast<long long>(brackets),
            static_cast<long long>(cpu), static_cast<long long>(queue),
            b.voluntary - a.voluntary, b.involuntary - a.involuntary);
        if (queue < 0 || (sleeping ? (body - cpu - queue < 70000000 || b.voluntary <= a.voluntary)
                                   : cpu < 80000000)) return 1;
    }
}
