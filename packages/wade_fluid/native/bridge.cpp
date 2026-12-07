#include "world.h"
#include "wade_fluid.h"
#include "runtime_config.h"
#include <atomic>
#include <array>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include "owner.h"

INIT_LOGGING
INIT_TIMING
INIT_COUNTING

namespace {
std::atomic<bool> occupied{false};
thread_local bool releaseIdle = true;

// Keep fast barriers inside a solver batch, then release the calling thread's
// OpenMP resources before returning to Dart's event loop. Isolates can migrate
// between OS threads; otherwise old teams can keep spinning while Dart sleeps.
struct IdleThreads {
    ~IdleThreads() {
#ifdef _OPENMP
        if (releaseIdle && omp_pause_resource(omp_pause_soft, omp_get_initial_device()) != 0)
            std::cerr << "Wade: could not release idle OpenMP resources\n";
#endif
    }
};
}

#ifdef WADE_PHASE_PROBE
#include "phase_trace.h"
#endif

struct FluidState {
    World physics;
    uint64_t step = 0;
    Metrics metrics;
#ifdef WADE_PHASE_PROBE
    PhaseTrace trace{physics.c};
#endif
    explicit FluidState(const Config& c) : physics(c) {}
};

uint32_t wade_abi_version(void) { return 2; }

static FluidState* createState(double nu, double amplitude, double frequency) {
    IdleThreads idle;
    try {
        if (!std::isfinite(nu) || nu < 1e-6 || nu > .01 ||
            !std::isfinite(amplitude) || amplitude < 0 || amplitude > 6 ||
            !std::isfinite(frequency) || frequency < 4 || frequency > 8)
            throw std::runtime_error("Unsupported runtime material or drive setting");
        auto input = json::parse(wadeRuntimeConfig);
        input["nu_m2_s"] = nu;
        input["acceleration_m_s2"] = amplitude;
        input["frequency_hz"] = frequency;
#ifdef _OPENMP
        omp_set_dynamic(0);
        omp_set_num_threads(4);
#endif
        Config config(input);
        if (config.dt != .003 || config.settle != 1.5 ||
            std::abs(config.radius - .02/3) > 1e-12)
            throw std::runtime_error("ABI 2 requires the recorded 3 ms, 935-particle profile");
        auto world = std::make_unique<FluidState>(config);
        if (world->physics.fluid->numActiveParticles() != 935)
            throw std::runtime_error("ABI 2 requires 935 particles");
        return world.release();
    } catch (const std::exception& e) {
        std::cerr << "Wade create: " << e.what() << '\n';
        return nullptr;
    }
}

static int32_t advance(FluidState* world, uint32_t steps, const double* acceleration) {
    if (!world || steps < 1 || steps > 12) return -1;
    // Validate the entire block before advancing any physical state.
    if (acceleration) for (uint32_t i = 0; i < steps; ++i)
        if (!std::isfinite(acceleration[i]) || std::abs(acceleration[i]) > 6) return -1;
    try {
        // A Dart isolate can move between OS threads across event-loop turns.
        // OpenMP team settings are thread-local, so set them at every entry.
#ifdef _OPENMP
        omp_set_dynamic(0);
        omp_set_num_threads(4);
#endif
        auto& p = world->physics;
        const auto settleSteps = uint64_t(std::llround(p.c.settle/p.c.dt));
        for (uint32_t i = 0; i < steps; ++i) {
            if (world->step == settleSteps) p.beginExperiment();
            const double t = (double(world->step)-settleSteps)*p.c.dt;
#ifdef WADE_PHASE_PROBE
            StepObservation observed;
            const double applied =
#endif
            p.step(t, acceleration ? acceleration+i : nullptr);
            ++world->step;
            world->metrics = measure(*p.fluid, p.c);
            if (world->metrics.escaped ||
                p.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS) >= 200 ||
                p.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS_V) >= 200 ||
                p.visc->getValue<unsigned>(Viscosity_Weiler2018::ITERATIONS) >= 200)
                throw std::runtime_error("Containment or iteration guard failed");
#ifdef WADE_PHASE_PROBE
            world->trace.step(observed, world->step, i, steps, applied, p);
#endif
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Wade advance: " << e.what() << '\n';
        return -1;
    }
}

static int32_t snapshot(FluidState* world, WadeSnapshot* info,
                      WadeParticle* particles, uint32_t capacity) {
    if (!world || !info || !particles) return -1;
    const auto& p = world->physics;
    const auto count = p.fluid->numActiveParticles();
    if (capacity < count) return -1;
    *info = {world->step, double(world->step)*p.c.dt-p.c.settle,
        world->metrics.ke, world->metrics.compression, count,
        uint32_t(double(world->step)*p.c.dt < p.c.settle), world->metrics.escaped,
        p.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS)};
    for (unsigned i = 0; i < count; ++i) {
        const auto& pos = p.fluid->getPosition(i);
        particles[i] = {float(pos.x()), float(pos.y()), float(pos.z()),
            float(p.fluid->getVelocity(i).norm()), p.fluid->getParticleId(i)};
    }
#ifdef WADE_PHASE_PROBE
    if (!world->trace.snapshot(*info, particles)) return -1;
#endif
    return 0;
}

// Mode 0 preserves direct isolate calls; modes 1/2 own all solver access on
// one native OS thread. Mode 2 retains its OpenMP team between calls and is a
// probe only: its idle CPU cost depends on the process OpenMP wait policy.
struct WadeWorld {
    uint32_t mode;
    std::unique_ptr<OwnerThread> owner;
    FluidState* state = nullptr;
    std::array<uint64_t, 6> stats{};
    explicit WadeWorld(uint32_t execution) : mode(execution) {
        if (mode) owner = std::make_unique<OwnerThread>();
    }
    template<class F> void run(F&& function) {
        const uint64_t caller = syscall(SYS_gettid);
        if (stats[5] && stats[5] != caller) ++stats[1];
        stats[5] = caller;
        ++stats[0];
        auto execute = [&] {
            releaseIdle = mode != 2;
            const uint64_t execution = syscall(SYS_gettid);
            if (stats[4] && stats[4] != execution) ++stats[2];
            if (!stats[3]) stats[3] = execution;
            stats[4] = execution;
            function();
        };
        if (owner) owner->invoke(execute);
        else execute();
    }
    ~WadeWorld() {
        run([&] {
            // Destruction and OpenMP cleanup always run on the owner too.
            releaseIdle = true;
            IdleThreads idle;
            delete state;
        });
    }
};

WadeWorld* wade_create_execution(double nu, double amplitude, double frequency,
                                uint32_t execution) {
    if (execution > 2) return nullptr;
    bool expected = false;
    if (!occupied.compare_exchange_strong(expected, true)) return nullptr;
    try {
        auto world = std::make_unique<WadeWorld>(execution);
        world->run([&] { world->state = createState(nu, amplitude, frequency); });
        if (!world->state) throw std::runtime_error("Cannot create fluid state");
        return world.release();
    } catch (const std::exception& e) {
        std::cerr << "Wade owner: " << e.what() << '\n';
        occupied = false;
        return nullptr;
    }
}

WadeWorld* wade_create(double nu, double amplitude, double frequency) {
    return wade_create_execution(nu, amplitude, frequency, 0);
}

static int32_t dispatchAdvance(WadeWorld* world, uint32_t steps, const double* acceleration) {
    if (!world) return -1;
    int32_t result = -1;
    world->run([&] {
        IdleThreads idle;
        result = advance(world->state, steps, acceleration);
    });
    return result;
}

int32_t wade_advance(WadeWorld* world, uint32_t steps) {
    return dispatchAdvance(world, steps, nullptr);
}

int32_t wade_advance_driven(WadeWorld* world, uint32_t steps, const double* acceleration) {
    if (!acceleration) return -1;
    return dispatchAdvance(world, steps, acceleration);
}

// Read paired clocks on the actual solver thread. Durations use differences
// only; absolute native and Dart clock origins need not match.
static int64_t nanos(clockid_t clock) {
    timespec stamp{};
    if (clock_gettime(clock, &stamp) != 0) return -1;
    return int64_t(stamp.tv_sec) * 1000000000 + stamp.tv_nsec;
}

int32_t wade_advance_timed(WadeWorld* world, uint32_t steps, const double* acceleration,
                           int64_t* times, uint32_t capacity) {
    if (!world || !times || capacity < 4) return -1;
    int32_t result = -1;
    world->run([&] {
        const auto start = nanos(CLOCK_MONOTONIC);
        const auto cpu = nanos(CLOCK_THREAD_CPUTIME_ID);
        int64_t solved, solverCpu;
        {
            IdleThreads idle;
            result = advance(world->state, steps, acceleration);
            solverCpu = nanos(CLOCK_THREAD_CPUTIME_ID);
            solved = nanos(CLOCK_MONOTONIC);
        }
        const auto released = nanos(CLOCK_MONOTONIC);
        const auto releaseCpu = nanos(CLOCK_THREAD_CPUTIME_ID);
        if (start < 0 || cpu < 0 || solved < start || solverCpu < cpu ||
            released < solved || releaseCpu < solverCpu) {
            result = -1;
            return;
        }
        times[0] = solved - start;
        times[1] = solverCpu - cpu;
        times[2] = released - solved;
        times[3] = releaseCpu - solverCpu;
    });
    return result;
}

int32_t wade_snapshot(WadeWorld* world, WadeSnapshot* info,
                      WadeParticle* particles, uint32_t capacity) {
    if (!world) return -1;
    int32_t result = -1;
    world->run([&] { result = snapshot(world->state, info, particles, capacity); });
    return result;
}

int32_t wade_thread_stats(WadeWorld* world, uint64_t* values, uint32_t capacity) {
    if (!world || !values || capacity < 6) return -1;
    std::copy(world->stats.begin(), world->stats.end(), values);
    return 0;
}

void wade_destroy(void* world) {
    if (!world) return;
    delete static_cast<WadeWorld*>(world);
    occupied = false;
}
