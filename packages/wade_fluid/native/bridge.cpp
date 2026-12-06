#include "world.h"
#include "wade_fluid.h"
#include "runtime_config.h"
#include <atomic>

INIT_LOGGING
INIT_TIMING
INIT_COUNTING

namespace {
std::atomic<bool> occupied{false};

// Keep fast barriers inside a solver batch, then release the calling thread's
// OpenMP resources before returning to Dart's event loop. Isolates can migrate
// between OS threads; otherwise old teams can keep spinning while Dart sleeps.
struct IdleThreads {
    ~IdleThreads() {
#ifdef _OPENMP
        if (omp_pause_resource(omp_pause_soft, omp_get_initial_device()) != 0)
            std::cerr << "Wade: could not release idle OpenMP resources\n";
#endif
    }
};
}

struct WadeWorld {
    World physics;
    uint64_t step = 0;
    Metrics metrics;
    explicit WadeWorld(const Config& c) : physics(c) {}
};

uint32_t wade_abi_version(void) { return 2; }

WadeWorld* wade_create(double nu, double amplitude, double frequency) {
    IdleThreads idle;
    bool expected = false;
    if (!occupied.compare_exchange_strong(expected, true)) return nullptr;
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
        auto world = std::make_unique<WadeWorld>(config);
        if (world->physics.fluid->numActiveParticles() != 935)
            throw std::runtime_error("ABI 2 requires 935 particles");
        return world.release();
    } catch (const std::exception& e) {
        std::cerr << "Wade create: " << e.what() << '\n';
        occupied = false;
        return nullptr;
    }
}

static int32_t advance(WadeWorld* world, uint32_t steps, const double* acceleration) {
    IdleThreads idle;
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
            p.step(t, acceleration ? acceleration+i : nullptr);
            ++world->step;
            world->metrics = measure(*p.fluid, p.c);
            if (world->metrics.escaped ||
                p.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS) >= 200 ||
                p.pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS_V) >= 200 ||
                p.visc->getValue<unsigned>(Viscosity_Weiler2018::ITERATIONS) >= 200)
                throw std::runtime_error("Containment or iteration guard failed");
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Wade advance: " << e.what() << '\n';
        return -1;
    }
}

int32_t wade_advance(WadeWorld* world, uint32_t steps) {
    return advance(world, steps, nullptr);
}

int32_t wade_advance_driven(WadeWorld* world, uint32_t steps, const double* acceleration) {
    if (!acceleration) return -1;
    return advance(world, steps, acceleration);
}

int32_t wade_snapshot(WadeWorld* world, WadeSnapshot* info,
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
    return 0;
}

void wade_destroy(void* world) {
    if (!world) return;
    IdleThreads idle;
    delete static_cast<WadeWorld*>(world);
    occupied = false;
}
