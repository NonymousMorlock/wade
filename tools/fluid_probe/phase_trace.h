// Linux/GCC diagnostic build of the serialized fluid bridge.
#pragma once
#include <openssl/sha.h>
#include <cstdio>
#ifdef WADE_MEMBER_PROBE
#include "member_trace.h"
#endif

namespace {
int64_t tick() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        Clock::now().time_since_epoch()).count();
}

enum Phase { pressurePhase, divergencePhase, viscosityCG, otherPhase, phaseCount };

Phase currentPhase() {
    const auto& stack = Utilities::Timing::m_timingStack;
    if (!stack.empty()) {
        const auto& name = stack.top().name;
        if (name == "pressureSolve") return pressurePhase;
        if (name == "divergenceSolve") return divergencePhase;
        if (name == "CG solve") return viscosityCG;
    }
    return otherPhase;
}

struct ParallelTimes {
    int regions = 0;
    bool complete = true;
    int64_t barrier = 0, peer = 0, tail = 0;
};
thread_local ParallelTimes* activeStep = nullptr;
thread_local ParallelTimes* activeRegion = nullptr;

struct Region {
    void (*body)(void*);
    void* data;
    ParallelTimes* times;
    int observedTeam = 0;
    struct alignas(64) Member {
        int64_t end = 0;
#ifdef WADE_MEMBER_PROBE
        MemberSpan span;
#endif
    };
    std::array<Member, 4> members{};
};

void runMember(void* data) {
    auto& region = *static_cast<Region*>(data);
    const int member = omp_get_thread_num();
    if (member >= 4) { region.body(region.data); return; }
    if (member == 0) {
        region.observedTeam = omp_get_num_threads();
        activeRegion = region.times;
    }
#ifdef WADE_MEMBER_PROBE
    thread_local SchedulerReader reader;
    auto& span = region.members[member].span;
    span.tid = reader.tid;
    span.valid = reader.sample(span.begin);
    memberBody = &span;
#endif
    region.body(region.data);
#ifdef WADE_MEMBER_PROBE
    memberBody = nullptr;
    span.valid = reader.sample(span.end) && span.valid;
#endif
    region.members[member].end = tick();
    if (member == 0) activeRegion = nullptr;
}

void barrier(void (*call)()) {
#ifdef WADE_MEMBER_PROBE
    if (memberBody) {
        const auto begin = tick();
        call();
        const auto elapsed = tick() - begin;
        memberBody->barrierNs += elapsed;
        if (activeRegion) activeRegion->barrier += elapsed;
        return;
    }
#endif
    if (!activeRegion) { call(); return; }
    const auto begin = tick();
    call();
    activeRegion->barrier += tick() - begin;
}

// Read the solver's existing cumulative timers without modifying their IDs
// or resetting state. Only these three nonoverlapping solver intervals appear
// as separate phases; viscosity CG is nested inside computeNonPressureForces.
std::array<double, 3> totals() {
    std::array<double, 3> result{};
    for (const auto& entry : Utilities::Timing::m_averageTimes) {
        const auto& timer = entry.second;
        if (timer.name == "pressureSolve") result[pressurePhase] += timer.totalTime;
        if (timer.name == "divergenceSolve") result[divergencePhase] += timer.totalTime;
        if (timer.name == "CG solve") result[viscosityCG] += timer.totalTime;
    }
    return result;
}

struct StepObservation {
    std::array<ParallelTimes, phaseCount> parallel{};
    std::array<double, 3> before = totals();
    int64_t start = tick();
#ifdef WADE_MEMBER_PROBE
    MemberObservations members;
#endif
    StepObservation() {
        activeStep = parallel.data();
#ifdef WADE_MEMBER_PROBE
        memberStep = &members;
#endif
    }
    ~StepObservation() {
        activeStep = nullptr;
#ifdef WADE_MEMBER_PROBE
        memberStep = nullptr;
#endif
    }
};

struct CloseFile { void operator()(FILE* file) const { std::fclose(file); } };
using File = std::unique_ptr<FILE, CloseFile>;
File createFile(const std::string& path) {
    File file(std::fopen(path.c_str(), "wx"));
    if (!file) throw std::runtime_error("Cannot create phase trace " + path);
    return file;
}

struct PhaseTrace {
    File steps, snapshots;
#ifdef WADE_MEMBER_PROBE
    File members;
#endif
    explicit PhaseTrace(const Config& config) {
        const char* dir = std::getenv("WADE_PHASE_DIR");
        if (!dir || !*dir) throw std::runtime_error("Set WADE_PHASE_DIR to a fresh directory");
        static unsigned sequence = 0;
        const auto prefix = std::string(dir) + "/world-" + std::to_string(++sequence);
        auto settings = createFile(prefix + ".json");
        if (std::fprintf(settings.get(), "{\"nu\":%.17g,\"amplitude\":%.17g,\"frequency\":%.17g}\n",
                         config.nu, config.amplitude, config.frequency) < 0 || std::fflush(settings.get()))
            throw std::runtime_error("Cannot write phase trace settings");
#ifdef WADE_MEMBER_PROBE
        members = createFile(prefix + "-members.csv");
        std::fputs("step,region,phase,member,tid,cpu_begin,cpu_end,dispatch_ns,return_ns,"
                   "begin_before_ns,begin_after_ns,end_before_ns,end_after_ns,thread_cpu_ns,"
                   "runqueue_ns,voluntary,involuntary,barrier_ns\n", members.get());
#endif
        steps = createFile(prefix + "-steps.csv");
        snapshots = createFile(prefix + "-snapshots.csv");
        std::fputs("step,offset,count,applied,start_ns,end_ns,p_iter,d_iter,v_iter,p_ns,d_ns,v_ns", steps.get());
        for (const char* phase : {"p", "d", "v", "other"})
            std::fprintf(steps.get(), ",%s_regions,%s_barrier_ns,%s_peer_ns,%s_tail_ns", phase, phase, phase, phase);
        std::fputs(",team_size\n", steps.get());
        std::fputs("step,info_sha256,particles_sha256\n", snapshots.get());
    }

    void step(const StepObservation& observation, uint64_t index, unsigned offset,
              unsigned count, double applied, World& world) {
        const auto end = tick();
        const auto after = totals();
#ifdef WADE_MEMBER_PROBE
        writeMembers(members.get(), index, observation.members);
        if (offset + 1 == count && std::fflush(members.get()))
            throw std::runtime_error("Cannot flush member trace");
#endif
        auto* out = steps.get();
        std::fprintf(out, "%llu,%u,%u,%.17g,%lld,%lld,%u,%u,%u",
            static_cast<unsigned long long>(index), offset, count, applied,
            static_cast<long long>(observation.start), static_cast<long long>(end),
            world.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS),
            world.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS_V),
            world.visc->getValue<unsigned>(Viscosity_Weiler2018::ITERATIONS));
        for (size_t i = 0; i < after.size(); ++i)
            std::fprintf(out, ",%lld", std::llround((after[i] - observation.before[i]) * 1e6));
        for (const auto& p : observation.parallel) {
            if (!p.complete) throw std::runtime_error("Unexpected OpenMP team in phase trace");
            std::fprintf(out, ",%d,%lld,%lld,%lld", p.regions, static_cast<long long>(p.barrier),
                static_cast<long long>(p.peer), static_cast<long long>(p.tail));
        }
        std::fprintf(out, ",%d\n", std::min(4, omp_get_thread_limit()));
        if (std::ferror(out) || (offset + 1 == count && std::fflush(out)))
            throw std::runtime_error("Failed to write physical steps");
    }

    bool snapshot(const WadeSnapshot& info, const WadeParticle* particles) {
        auto* out = snapshots.get();
        std::fprintf(out, "%llu", static_cast<unsigned long long>(info.step));
        auto digest = [&](const void* ptr, size_t size) {
            unsigned char hash[SHA256_DIGEST_LENGTH];
            if (!SHA256(static_cast<const unsigned char*>(ptr), size, hash)) return false;
            std::fputc(',', out);
            for (auto byte : hash) std::fprintf(out, "%02x", unsigned(byte));
            return true;
        };
        return digest(&info, sizeof(info)) && digest(particles, info.count * sizeof(*particles))
            && std::fputc('\n', out) != EOF && std::fflush(out) == 0;
    }
};
}

extern "C" {
void __real_GOMP_parallel(void (*)(void*), void*, unsigned, unsigned);
void __real_GOMP_barrier();
void __real_GOMP_loop_end();

void __wrap_GOMP_parallel(void (*body)(void*), void* data, unsigned threads, unsigned flags) {
    if (!activeStep) { __real_GOMP_parallel(body, data, threads, flags); return; }
    // The pinned solver has flat parallel regions. Nested accounting would
    // double charge the initiating thread and invalidate the phase totals.
    if (activeRegion) {
        activeRegion->complete = false;
        __real_GOMP_parallel(body, data, threads, flags);
        return;
    }
    const auto phase = currentPhase();
    auto& times = activeStep[phase];
    Region region{body, data, &times};
#ifdef WADE_MEMBER_PROBE
    const auto dispatch = tick();
#endif
    __real_GOMP_parallel(runMember, &region, threads, flags);
    const auto returned = tick();
#ifdef WADE_MEMBER_PROBE
    const int ordinal = ++memberStep->regions;
    for (const auto& m : region.members)
        if (!m.span.valid) throw std::runtime_error("Cannot read member scheduler counters");
    if (returned - dispatch >= slowRegionNs) {
        SlowRegion record{phase, ordinal, dispatch, returned};
        for (size_t i = 0; i < region.members.size(); ++i)
            record.members[i] = region.members[i].span;
        memberStep->slow.push_back(record);
    }
#endif
    // The bridge requests four. A diagnostic replay may cap libgomp at two
    // in the child process. Check the actual team after every joined region.
    const int size = region.observedTeam;
    if ((size != 2 && size != 4) || size != std::min(4, omp_get_thread_limit()))
        times.complete = false;
    int64_t last = 0;
    for (int i = 0; i < std::min(size, 4); ++i) {
        const auto& member = region.members[i];
        if (!member.end) times.complete = false;
        last = std::max(last, member.end);
    }
    ++times.regions;
    times.peer += last - region.members[0].end;
    times.tail += returned - last;
}
void __wrap_GOMP_barrier() { barrier(__real_GOMP_barrier); }
void __wrap_GOMP_loop_end() { barrier(__real_GOMP_loop_end); }
}
