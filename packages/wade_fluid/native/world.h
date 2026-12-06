#pragma once

// Shared by the headless physics probe and the Flutter C ABI. SI units.
#include "SPlisHSPlasH/BoundaryModel_Akinci2012.h"
#include "SPlisHSPlasH/Pressure/DFSPH/TimeStepDFSPH.h"
#include "SPlisHSPlasH/Simulation.h"
#include "SPlisHSPlasH/StaticRigidBody.h"
#include "SPlisHSPlasH/SurfaceTension/SurfaceTension_Akinci2013.h"
#include "SPlisHSPlasH/TimeManager.h"
#include "SPlisHSPlasH/Viscosity/Viscosity_Weiler2018.h"
#include "SPlisHSPlasH/XSPH.h"
#include "extern/json/json.hpp"
#include "Utilities/Counting.h"
#include "Utilities/Timing.h"
#include <algorithm>
#include <chrono>
#include <cfenv>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <numeric>
#include <stdexcept>
#include <thread>
#include <sys/resource.h>
#include <unistd.h>
#ifdef _OPENMP
#include <omp.h>
#endif

using namespace SPH;
using json = nlohmann::json;
using Clock = std::chrono::steady_clock;
constexpr double pi = 3.14159265358979323846;

struct Config {
    double width = .24, depth = .16, height = .24, fill = .08;
    double radius = .005, dt = .001, settle = 1.5, duration = 3.;
    double nu = 1e-6, wallNu = 0., settleNu = .001;
    double kick = .03, amplitude = 0., frequency = 6., ramp = .25;
    double surfaceCoefficient = .05, sampleInterval = .02, snapshotInterval = .1;
    double pressureError = .01, divergenceError = .01, viscosityError = 1e-5;
    double snapshotHz = 30.;
    bool snapshots = false, runtimeSnapshots = false, paced = false;

    explicit Config(const json& j) {
#define READ(member, key) member = j.value(key, member)
        READ(width, "width_m"); READ(depth, "depth_m"); READ(height, "height_m");
        READ(fill, "fill_m"); READ(radius, "radius_m"); READ(dt, "dt_s");
        READ(settle, "settle_s"); READ(duration, "duration_s");
        READ(nu, "nu_m2_s"); READ(wallNu, "wall_nu_m2_s");
        READ(settleNu, "settle_nu_m2_s"); READ(kick, "kick_m_s");
        READ(amplitude, "acceleration_m_s2"); READ(frequency, "frequency_hz");
        READ(ramp, "ramp_s"); READ(surfaceCoefficient, "surface_coefficient");
        READ(sampleInterval, "sample_interval_s");
        READ(snapshotInterval, "snapshot_interval_s"); READ(snapshots, "snapshots");
        READ(pressureError, "pressure_error_percent"); READ(divergenceError, "divergence_error_percent");
        READ(viscosityError, "viscosity_relative_error"); READ(snapshotHz, "runtime_snapshot_hz");
        READ(runtimeSnapshots, "runtime_snapshots"); READ(paced, "paced");
#undef READ
        const std::vector<std::string> keys = {"width_m", "depth_m", "height_m", "fill_m",
            "radius_m", "dt_s", "settle_s", "duration_s", "nu_m2_s", "wall_nu_m2_s",
            "settle_nu_m2_s", "kick_m_s", "acceleration_m_s2", "frequency_hz", "ramp_s",
            "surface_coefficient", "sample_interval_s", "snapshot_interval_s", "snapshots",
            "pressure_error_percent", "divergence_error_percent", "viscosity_relative_error",
            "runtime_snapshot_hz", "runtime_snapshots", "paced"};
        for (auto it = j.begin(); it != j.end(); ++it)
            if (std::find(keys.begin(), keys.end(), it.key()) == keys.end())
                throw std::runtime_error("Unknown configuration key: " + it.key());
        for (double v : {width, depth, height, fill, radius, dt, settle, duration, nu,
                wallNu, settleNu, kick, amplitude, frequency, ramp, surfaceCoefficient,
                sampleInterval, snapshotInterval, pressureError, divergenceError, viscosityError, snapshotHz})
            if (!std::isfinite(v)) throw std::runtime_error("All values must be finite");
        if (radius <= 0 || dt <= 0 || settle <= 0 || duration <= 0 || nu < 0 || wallNu < 0 ||
            settleNu < 0 || frequency <= 0 || ramp <= 0 || surfaceCoefficient < 0 ||
            sampleInterval < dt || snapshotInterval < dt || width < 10*radius ||
            depth < 10*radius || fill < 6*radius || height <= fill + 4*radius)
            throw std::runtime_error("Invalid geometry, timing, or material configuration");
        if (pressureError < 1e-6 || divergenceError < 1e-6 || viscosityError < 1e-6 ||
                snapshotHz <= 0 || snapshotHz*dt > 1 || (paced && !runtimeSnapshots))
            throw std::runtime_error("Invalid solver tolerance or snapshot pacing configuration");
        if (dt * frequency > .025)
            throw std::runtime_error("Drive needs at least 40 steps per cycle");
        for (double length : {width, depth, height, fill})
            if (std::abs(length/(2*radius) - std::round(length/(2*radius))) > 1e-5)
                throw std::runtime_error("Geometry lengths must be multiples of particle diameter");
        for (double time : {settle, duration})
            if (std::abs(time/dt - std::round(time/dt)) > 1e-5)
                throw std::runtime_error("Stage durations must be multiples of dt");
    }
};

struct ParticleSnapshot { float x, y, z, speed; uint32_t id; };
static_assert(sizeof(ParticleSnapshot) == 20);

double residentMiB() {
    std::ifstream stat("/proc/self/statm");
    unsigned long pages, resident;
    if (!(stat >> pages >> resident)) throw std::runtime_error("Cannot read resident memory");
    return resident*double(sysconf(_SC_PAGESIZE))/(1024*1024);
}

double quantile(std::vector<double> values, double q) {
    if (values.empty()) return 0.;
    std::sort(values.begin(), values.end());
    return values[std::min(values.size()-1, size_t(q*values.size()))];
}

struct Metrics {
    double ke = 0, compression = 0, absoluteDensity = 0, maxCompression = 0;
    double maxSpeed = 0, comX = 0, surfaceRms = 0, surfaceMode = 0, maxY = 0;
    unsigned escaped = 0, occupied = 0;
};

Metrics measure(FluidModel& model, const Config& c) {
    Metrics m;
    constexpr int nx = 12, nz = 8; // fixed physical probes across resolutions
    std::vector<double> tops(nx*nz, -1.);
    const unsigned count = model.numActiveParticles();
    for (unsigned i = 0; i < count; ++i) {
        const auto& p = model.getPosition(i);
        const auto& v = model.getVelocity(i);
        const double rho = model.getDensity(i)/model.getDensity0() - 1.;
        if (!p.allFinite() || !v.allFinite() || !std::isfinite(rho))
            throw std::runtime_error("Non-finite solver state");
        m.ke += .5 * model.getMass(i) * v.squaredNorm();
        m.maxSpeed = std::max(m.maxSpeed, double(v.norm()));
        m.comX += p.x()/count;
        m.compression += std::max(0., rho)/count;
        m.absoluteDensity += std::abs(rho)/count;
        m.maxCompression = std::max(m.maxCompression, rho);
        m.maxY = std::max(m.maxY, double(p.y()));
        if (std::abs(p.x()) > c.width/2 || std::abs(p.z()) > c.depth/2 ||
                p.y() < 0 || p.y() > c.height) ++m.escaped;
        const int x = int(std::floor((p.x()/c.width + .5)*nx));
        const int z = int(std::floor((p.z()/c.depth + .5)*nz));
        if (x >= 0 && x < nx && z >= 0 && z < nz)
            tops[x*nz+z] = std::max(tops[x*nz+z], double(p.y()));
    }
    double mean = 0;
    for (double h : tops) if (h >= 0) { mean += h; ++m.occupied; }
    if (!m.occupied) throw std::runtime_error("No particles remain in surface probes");
    mean /= m.occupied;
    for (int x = 0; x < nx; ++x) for (int z = 0; z < nz; ++z) {
        const double h = tops[x*nz+z];
        if (h >= 0) {
            m.surfaceRms += (h-mean)*(h-mean)/m.occupied;
            m.surfaceMode += 2*(h-mean)*std::cos(pi*(x+.5)/nx)/m.occupied;
        }
    }
    m.surfaceRms = std::sqrt(m.surfaceRms);
    return m;
}

struct World {
    Config c;
    std::unique_ptr<Simulation> owner;
    Simulation* sim = nullptr;
    FluidModel* fluid = nullptr;
    Viscosity_Weiler2018* visc = nullptr;
    TimeStep* pressure = nullptr;
    size_t boundaryCount = 0;

    explicit World(const Config& config) : c(config) {
        // The singleton owns the pressure solver, models, boundaries and TimeManager.
        owner.reset(Simulation::getCurrent());
        sim = owner.get();
        sim->init(Real(c.radius), false);
        sim->setBoundaryHandlingMethod(BoundaryHandlingMethods::Akinci2012);
        sim->setValue<int>(Simulation::CFL_METHOD, Simulation::ENUM_CFL_NONE);
        std::vector<Vector3r> positions;
        const double d = 2*c.radius;
        const int nx = std::lround(c.width/d), nz = std::lround(c.depth/d);
        const int ny = std::lround(c.fill/d), wallY = std::lround(c.height/d);
        for (int x = 1; x < nx; ++x) for (int y = 1; y < ny; ++y)
            for (int z = 1; z < nz; ++z)
                positions.emplace_back(-c.width/2+x*d, y*d, -c.depth/2+z*d);
        std::vector<Vector3r> velocities(positions.size(), Vector3r::Zero());
        std::vector<unsigned> ids(positions.size(), 0);
        sim->addFluidModel("liquid", positions.size(), positions.data(), velocities.data(), ids.data(), 0);
        fluid = sim->getFluidModel(0);
        fluid->setDensity0(1000.);
        fluid->getXSPH()->setValue<Real>(XSPH::FLUID_COEFFICIENT, 0.);
        fluid->getXSPH()->setValue<Real>(XSPH::BOUNDARY_COEFFICIENT, 0.);
        fluid->setViscosityMethod(Viscosity_Weiler2018::METHOD_NAME);
        visc = static_cast<Viscosity_Weiler2018*>(fluid->getViscosityBase());
        visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT, Real(c.settleNu));
        visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT_BOUNDARY, Real(c.wallNu));
        visc->setValue<Real>(Viscosity_Weiler2018::MAX_ERROR, Real(c.viscosityError));
        visc->setValue<unsigned>(Viscosity_Weiler2018::MAX_ITERATIONS, 200u);
        fluid->setSurfaceTensionMethod(SurfaceTension_Akinci2013::METHOD_NAME);
        fluid->getSurfaceTensionBase()->setValue<Real>(SurfaceTension_Akinci2013::SURFACE_TENSION, Real(c.surfaceCoefficient));
        fluid->getSurfaceTensionBase()->setValue<Real>(SurfaceTension_Akinci2013::SURFACE_TENSION_BOUNDARY, 0.);
        sim->setSimulationMethod(int(SimulationMethods::DFSPH));
        pressure = sim->getTimeStep();
        pressure->setValue<Real>(TimeStepDFSPH::MAX_ERROR, Real(c.pressureError));
        pressure->setValue<Real>(TimeStepDFSPH::MAX_ERROR_V, Real(c.divergenceError));
        pressure->setValue<unsigned>(TimeStepDFSPH::MAX_ITERATIONS, 200u);
        pressure->setValue<unsigned>(TimeStepDFSPH::MAX_ITERATIONS_V, 200u);

        // Two layers of static boundary particles, including the corners, without
        // duplicates. The top stays open; escaped particles are counted, never clamped.
        std::vector<Vector3r> walls;
        for (int x = -1; x <= nx+1; ++x) for (int y = -1; y <= wallY; ++y)
            for (int z = -1; z <= nz+1; ++z)
                if (y <= 0 || x <= 0 || x >= nx || z <= 0 || z >= nz)
                    walls.emplace_back(-c.width/2+x*d, y*d, -c.depth/2+z*d);
        auto* rigid = new StaticRigidBody();
        rigid->setPosition(Vector3r::Zero()); rigid->setPosition0(Vector3r::Zero());
        rigid->setRotation(Quaternionr::Identity()); rigid->setRotation0(Quaternionr::Identity());
        auto* boundary = new BoundaryModel_Akinci2012();
        boundary->initModel(rigid, walls.size(), walls.data());
        sim->addBoundaryModel(boundary);
        boundaryCount = walls.size();
        sim->setSimulationInitialized(true);
        boundary->deferredInit();
        sim->performNeighborhoodSearchSort();
        sim->updateBoundaryVolume();
        auto* tm = TimeManager::getCurrent();
        tm->setTime(0.); tm->setTimeStepSize(Real(c.dt));
    }

    void beginExperiment() {
        visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT, Real(c.nu));
        for (unsigned i = 0; i < fluid->numActiveParticles(); ++i)
            fluid->getVelocity(i).x() += Real(c.kick);
        // Upstream reset() is empty for this model; clear the warm start
        // explicitly when changing the material after the common settle.
        auto* weiler = static_cast<Viscosity_Weiler2018*>(visc);
        for (unsigned i = 0; i < fluid->numActiveParticles(); ++i)
            weiler->setVDiff(i, Vector3r::Zero());
    }

    double step(double t, const double* externalAcceleration = nullptr) {
        // Exact mean of ramped sine over this substep (ramp: 1-exp(-t/tau)).
        // This avoids sampling the shaker at the render frequency.
        const auto primitive = [&](double s) {
            const double w = 2*pi*c.frequency, a = -1/c.ramp;
            return -std::cos(w*s)/w - std::exp(a*s)*(a*std::sin(w*s)-w*std::cos(w*s))/(a*a+w*w);
        };
        const double acceleration = t < 0 ? 0 : externalAcceleration ? *externalAcceleration :
            c.amplitude*(primitive(t+c.dt)-primitive(t))/c.dt;
        Vector3r gravity(0., Real(-9.81-acceleration), 0.);
        sim->setVecValue<Real>(Simulation::GRAVITATION, gravity.data());
        pressure->step();
        return acceleration;
    }
};
