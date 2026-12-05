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
INIT_LOGGING
INIT_TIMING
INIT_COUNTING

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

std::ofstream output(const std::filesystem::path& path) {
    std::ofstream file(path);
    file.exceptions(std::ios::badbit | std::ios::failbit);
    file << std::setprecision(10);
    return file;
}

int main(int argc, char** argv) {
    try {
        // Opt-in debugger aid: stop at the first invalid arithmetic operation.
        if (std::getenv("WADE_TRAP_FP")) feenableexcept(FE_INVALID | FE_DIVBYZERO | FE_OVERFLOW);
        if (argc != 3) throw std::runtime_error("Usage: wade_fluid_probe CONFIG.json NEW_OUTPUT_DIR");
        std::ifstream configFile(argv[1]);
        if (!configFile) throw std::runtime_error("Cannot open configuration");
        json input; configFile >> input;
        if (!input.is_object()) throw std::runtime_error("Configuration must be an object");
        Config c(input);
        const std::filesystem::path dir(argv[2]);
        if (std::filesystem::exists(dir)) throw std::runtime_error("Output directory already exists");
        std::filesystem::create_directories(dir);
        auto configOut = output(dir/"config.json"); configOut << input.dump(2) << '\n';
        auto csv = output(dir/"metrics.csv");
        csv << "time_s,stage,container_acceleration_m_s2,kinetic_energy_j,com_x_m,surface_rms_m,surface_mode_m,mean_positive_density_error,mean_absolute_density_error,max_positive_density_error,max_speed_m_s,max_y_m,escaped_particles,occupied_surface_bins,pressure_iterations,divergence_iterations,viscosity_iterations,step_ms\n";
        std::ofstream particles;
        if (c.snapshots) {
            particles = output(dir/"particles.csv");
            particles << "time_s,id,x_m,y_m,z_m,speed_m_s\n";
        }

        // The singleton owns the pressure solver, models, boundaries and TimeManager.
        std::unique_ptr<Simulation> owner(Simulation::getCurrent());
        auto* sim = owner.get();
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
        auto* fluid = sim->getFluidModel(0);
        fluid->setDensity0(1000.);
        fluid->getXSPH()->setValue<Real>(XSPH::FLUID_COEFFICIENT, 0.);
        fluid->getXSPH()->setValue<Real>(XSPH::BOUNDARY_COEFFICIENT, 0.);
        fluid->setViscosityMethod(Viscosity_Weiler2018::METHOD_NAME);
        auto* visc = fluid->getViscosityBase();
        visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT, Real(c.settleNu));
        visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT_BOUNDARY, Real(c.wallNu));
        visc->setValue<Real>(Viscosity_Weiler2018::MAX_ERROR, Real(c.viscosityError));
        visc->setValue<unsigned>(Viscosity_Weiler2018::MAX_ITERATIONS, 200u);
        fluid->setSurfaceTensionMethod(SurfaceTension_Akinci2013::METHOD_NAME);
        fluid->getSurfaceTensionBase()->setValue<Real>(SurfaceTension_Akinci2013::SURFACE_TENSION, Real(c.surfaceCoefficient));
        fluid->getSurfaceTensionBase()->setValue<Real>(SurfaceTension_Akinci2013::SURFACE_TENSION_BOUNDARY, 0.);
        sim->setSimulationMethod(int(SimulationMethods::DFSPH));
        auto* pressure = sim->getTimeStep();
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
        sim->setSimulationInitialized(true);
        boundary->deferredInit();
        sim->performNeighborhoodSearchSort();
        sim->updateBoundaryVolume();
        auto* tm = TimeManager::getCurrent();
        tm->setTime(0.); tm->setTimeStepSize(Real(c.dt));
        const int settleSteps = std::lround(c.settle/c.dt);
        const int runSteps = std::lround(c.duration/c.dt);
        double nextSample = -c.settle, nextSnapshot = 0;
        double solverWall = 0, exportWall = 0, lateEnergy = 0;
        unsigned lateCount = 0, maxEscaped = 0, maxPressure = 0, maxViscosity = 0, maxDivergence = 0;
        double maxCompression = 0, settleEnergy = 0;
        std::vector<double> stepTimes;
        std::vector<ParticleSnapshot> producer(fluid->numActiveParticles()), consumer(producer.size());
        std::vector<double> copyTimes, frameWorkTimes, lateness;
        double frameWork = 0, nextRuntimeSnapshot = 1/c.snapshotHz;
        volatile double snapshotChecksum = 0;
        double experimentWork = 0, experimentWall = 0, windowWork = 0, nextWindow = 1.;
        double sleepWall = 0;
        json windows = json::array();
        auto budgetCsv = output(dir/"runtime.csv");
        budgetCsv << "time_s,compute_ms,resident_mib,max_lateness_ms\n";
        double windowLateness = 0;
        const double initialResident = residentMiB();
        auto experimentStart = Clock::now();
        const auto start = Clock::now();
        for (int step = 0; step < settleSteps + runSteps; ++step) {
            const auto iterationStart = Clock::now();
            const double t = (step - settleSteps)*c.dt;
            if (step == settleSteps) {
                experimentStart = Clock::now();
                settleEnergy = measure(*fluid, c).ke;
                visc->setValue<Real>(Viscosity_Weiler2018::VISCOSITY_COEFFICIENT, Real(c.nu));
                for (unsigned i = 0; i < fluid->numActiveParticles(); ++i)
                    fluid->getVelocity(i).x() += Real(c.kick);
                // Upstream reset() is empty for this model; clear the warm start
                // explicitly when changing the material after the common settle.
                auto* weiler = static_cast<Viscosity_Weiler2018*>(visc);
                for (unsigned i = 0; i < fluid->numActiveParticles(); ++i)
                    weiler->setVDiff(i, Vector3r::Zero());
            }
            // Exact mean of ramped sine over this substep (ramp: 1-exp(-t/tau)).
            // This avoids sampling the shaker at the render frequency.
            const auto primitive = [&](double s) {
                const double w = 2*pi*c.frequency, a = -1/c.ramp;
                return -std::cos(w*s)/w - std::exp(a*s)*(a*std::sin(w*s)-w*std::cos(w*s))/(a*a+w*w);
            };
            const double acceleration = t < 0 ? 0 : c.amplitude*(primitive(t+c.dt)-primitive(t))/c.dt;
            Vector3r gravity(0., Real(-9.81-acceleration), 0.);
            sim->setVecValue<Real>(Simulation::GRAVITATION, gravity.data());
            const auto before = Clock::now();
            pressure->step();
            const double ms = std::chrono::duration<double, std::milli>(Clock::now()-before).count();
            solverWall += ms/1000.;
            if (step >= settleSteps) stepTimes.push_back(ms);
            const double endTime = t+c.dt;
            const auto exportStart = Clock::now();
            const unsigned pIter = pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS);
            const unsigned vIter = visc->getValue<unsigned>(Viscosity_Weiler2018::ITERATIONS);
            maxDivergence = std::max(maxDivergence, pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS_V));
            maxPressure = std::max(maxPressure, pIter); maxViscosity = std::max(maxViscosity, vIter);
            // Check every step, not just exported frames, for leakage and non-finite states.
            Metrics m;
            try { m = measure(*fluid, c); }
            catch (const std::exception& e) {
                throw std::runtime_error(std::string(e.what()) + " at experiment time " + std::to_string(endTime));
            }
            maxEscaped = std::max(maxEscaped, m.escaped);
            maxCompression = std::max(maxCompression, m.maxCompression);
            if (endTime >= c.duration/2) { lateEnergy += m.ke; ++lateCount; }
            if (endTime + 1e-8 >= nextSample) {
                csv << endTime << ',' << (t < 0 ? "settle" : "experiment") << ',' << acceleration << ','
                    << m.ke << ',' << m.comX << ',' << m.surfaceRms << ',' << m.surfaceMode << ','
                    << m.compression << ',' << m.absoluteDensity << ',' << m.maxCompression << ','
                    << m.maxSpeed << ',' << m.maxY << ',' << m.escaped << ',' << m.occupied << ','
                    << pIter << ',' << pressure->getValue<unsigned>(TimeStepDFSPH::SOLVER_ITERATIONS_V)
                    << ',' << vIter << ',' << ms << '\n';
                nextSample += c.sampleInterval;
            }
            if (c.snapshots && t >= 0 && endTime + 1e-8 >= nextSnapshot) {
                for (unsigned i = 0; i < fluid->numActiveParticles(); ++i) {
                    const auto& p = fluid->getPosition(i);
                    particles << endTime << ',' << fluid->getParticleId(i) << ',' << p.x() << ','
                        << p.y() << ',' << p.z() << ',' << fluid->getVelocity(i).norm() << '\n';
                }
                nextSnapshot += c.snapshotInterval;
            }
            exportWall += std::chrono::duration<double>(Clock::now()-exportStart).count();
            const auto copyStart = Clock::now();
            const bool publish = c.runtimeSnapshots && t >= 0 && endTime + 1e-8 >= nextRuntimeSnapshot;
            if (publish) {
                for (unsigned i = 0; i < producer.size(); ++i) {
                    const auto& p = fluid->getPosition(i);
                    producer[i] = {float(p.x()), float(p.y()), float(p.z()),
                        float(fluid->getVelocity(i).norm()), fluid->getParticleId(i)};
                }
                std::memcpy(consumer.data(), producer.data(), producer.size()*sizeof(ParticleSnapshot));
                snapshotChecksum = snapshotChecksum + consumer[copyTimes.size()%consumer.size()].x;
                copyTimes.push_back(std::chrono::duration<double, std::milli>(Clock::now()-copyStart).count());
            }
            if (t >= 0) {
                const double work = std::chrono::duration<double, std::milli>(Clock::now()-iterationStart).count();
                experimentWork += work; windowWork += work; frameWork += work;
                if (publish) {
                    frameWorkTimes.push_back(frameWork); frameWork = 0;
                    const auto deadline = experimentStart + std::chrono::duration_cast<Clock::duration>(
                        std::chrono::duration<double>(endTime));
                    const double lag = std::max(0., std::chrono::duration<double, std::milli>(Clock::now()-deadline).count());
                    lateness.push_back(lag); windowLateness = std::max(windowLateness, lag);
                    if (c.paced) {
                        const auto sleepStart = Clock::now();
                        std::this_thread::sleep_until(deadline);
                        sleepWall += std::chrono::duration<double>(Clock::now()-sleepStart).count();
                    }
                    nextRuntimeSnapshot += 1/c.snapshotHz;
                }
                if (endTime+1e-8 >= nextWindow || step == settleSteps+runSteps-1) {
                    const double memory = residentMiB();
                    windows.push_back({{"time_s", endTime}, {"compute_ms", windowWork},
                        {"resident_mib", memory}, {"max_lateness_ms", windowLateness}});
                    budgetCsv << endTime << ',' << windowWork << ',' << memory << ',' << windowLateness << '\n';
                    budgetCsv.flush();
                    windowWork = 0; windowLateness = 0; nextWindow += 1.;
                }
            }
        }
        experimentWall = std::chrono::duration<double>(Clock::now()-experimentStart).count();
        struct rusage usage{};
        getrusage(RUSAGE_SELF, &usage);
        const double elapsed = std::chrono::duration<double>(Clock::now()-start).count();
        std::sort(stepTimes.begin(), stepTimes.end());
        json profile = json::object();
        for (const auto& entry : Utilities::Timing::m_averageTimes) {
            const auto& timer = entry.second;
            profile[timer.name] = {{"total_ms", timer.totalTime}, {"calls", timer.counter},
                {"mean_ms", timer.totalTime/timer.counter}};
        }
        json summary = {{"solver_revision", WADE_SOLVER_REVISION}, {"compiler", __VERSION__},
            {"profile_inclusive", profile},
            {"adhesion_patch_sha256", WADE_PATCH_SHA256},
            {"precision_bytes", sizeof(Real)}, {"particles", fluid->numActiveParticles()},
            {"boundary_particles", walls.size()}, {"fluid_mass_kg", fluid->numActiveParticles()*fluid->getMass(0)},
            {"dt_s", c.dt}, {"radius_m", c.radius}, {"nu_m2_s", c.nu}, {"wall_nu_m2_s", c.wallNu},
            {"settle_nu_m2_s", c.settleNu}, {"settle_s", c.settle}, {"duration_s", c.duration},
            {"acceleration_m_s2", c.amplitude}, {"frequency_hz", c.frequency}, {"kick_m_s", c.kick},
            {"surface_coefficient", c.surfaceCoefficient}, {"settled_kinetic_energy_j", settleEnergy},
            {"late_mean_kinetic_energy_j", lateEnergy/lateCount}, {"max_escaped_particles", maxEscaped},
            {"max_positive_density_error", maxCompression}, {"max_pressure_iterations", maxPressure},
            {"max_viscosity_iterations", maxViscosity}, {"solver_wall_s", solverWall},
            {"max_divergence_iterations", maxDivergence},
            {"pressure_error_percent", c.pressureError}, {"divergence_error_percent", c.divergenceError},
            {"viscosity_relative_error", c.viscosityError},
            {"runtime_snapshots", c.runtimeSnapshots}, {"runtime_snapshot_hz", c.snapshotHz}, {"paced", c.paced},
            {"runtime_snapshot_count", copyTimes.size()}, {"snapshot_bytes", producer.size()*sizeof(ParticleSnapshot)},
            {"snapshot_copy_total_ms", std::accumulate(copyTimes.begin(), copyTimes.end(), 0.)},
            {"snapshot_copy_p95_ms", quantile(copyTimes, .95)}, {"snapshot_checksum", double(snapshotChecksum)},
            {"frame_compute_p95_ms", quantile(frameWorkTimes, .95)}, {"frame_compute_p99_ms", quantile(frameWorkTimes, .99)},
            {"frame_compute_max_ms", quantile(frameWorkTimes, 1.)},
            {"deadline_lateness_p95_ms", quantile(lateness, .95)}, {"deadline_lateness_max_ms", quantile(lateness, 1.)},
            {"experiment_compute_s", experimentWork/1000}, {"experiment_wall_s", experimentWall},
            {"experiment_capacity_ratio", c.duration/(experimentWork/1000)},
            {"experiment_capacity_including_bookkeeping", c.duration/(experimentWall-sleepWall)},
            {"experiment_sleep_wall_s", sleepWall},
            {"deadline_lateness_final_ms", lateness.empty() ? 0. : lateness.back()},
            {"peak_resident_mib", usage.ru_maxrss/1024.},
            {"resident_initial_mib", initialResident}, {"resident_final_mib", residentMiB()}, {"runtime_windows", windows},
            {"diagnostics_export_wall_s", exportWall}, {"loop_wall_s", elapsed},
            {"simulation_to_wall_ratio", (c.settle+c.duration)/elapsed},
            {"experiment_step_mean_ms", std::accumulate(stepTimes.begin(), stepTimes.end(), 0.)/stepTimes.size()},
            {"experiment_step_p95_ms", stepTimes[std::min(stepTimes.size()-1, size_t(.95*stepTimes.size()))]}};
#ifdef _OPENMP
        summary["openmp_threads"] = omp_get_max_threads();
#endif
#ifdef USE_AVX
        summary["avx"] = true;
#else
        summary["avx"] = false;
#endif
        auto summaryOut = output(dir/"summary.json"); summaryOut << summary.dump(2) << '\n';
        std::cout << summary.dump(2) << '\n';
        return maxEscaped ? 2 : 0;
    } catch (const std::exception& e) {
        std::cerr << "Fluid probe: " << e.what() << '\n';
        return 1;
    }
}
