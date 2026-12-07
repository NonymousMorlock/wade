// Linux scheduling observations for the diagnostic four-member phase probe.
#pragma once
#include "member_clock.h"
#include <array>
#include <cstdio>
#include <stdexcept>
#include <vector>

namespace {
struct MemberSpan {
    ThreadSample begin{}, end{};
    int tid{};
    bool valid{};
    int64_t barrierNs{};
};
thread_local MemberSpan* memberBody = nullptr;
struct SlowRegion {
    int phase{}, ordinal{};
    int64_t dispatch{}, returned{};
    std::array<MemberSpan, 4> members{};
};
struct MemberObservations {
    unsigned regions = 0;
    std::vector<SlowRegion> slow;
};
thread_local MemberObservations* memberStep = nullptr;
constexpr int64_t slowRegionNs = 1000000;

void writeMembers(FILE* out, uint64_t step, const MemberObservations& observations) {
    for (const auto& region : observations.slow) {
        for (size_t i = 0; i < region.members.size(); ++i) {
            const auto& m = region.members[i];
            const auto& a = m.begin;
            const auto& b = m.end;
            if (std::fprintf(out, "%llu,%d,%d,%zu,%d,%d,%d,%lld,%lld,%lld,%lld,%lld,%lld,%lld,%lld,%ld,%ld,%lld\n",
                    static_cast<unsigned long long>(step), region.ordinal, region.phase, i, m.tid,
                    a.processor, b.processor, static_cast<long long>(region.dispatch),
                    static_cast<long long>(region.returned), static_cast<long long>(a.before),
                    static_cast<long long>(a.after), static_cast<long long>(b.before),
                    static_cast<long long>(b.after), static_cast<long long>(b.cpu - a.cpu),
                    static_cast<long long>(b.queue - a.queue), b.voluntary - a.voluntary,
                    b.involuntary - a.involuntary, static_cast<long long>(m.barrierNs)) < 0)
                throw std::runtime_error("Cannot write member trace");
        }
    }
}
}
