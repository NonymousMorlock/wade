#include "../../packages/wade_fluid/native/world.h"
INIT_LOGGING
INIT_TIMING
INIT_COUNTING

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

        World world(c);
        auto* fluid = world.fluid;
        auto* visc = world.visc;
        auto* pressure = world.pressure;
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
                world.beginExperiment();
            }
            const auto before = Clock::now();
            const double acceleration = world.step(t);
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
            {"boundary_particles", world.boundaryCount}, {"fluid_mass_kg", fluid->numActiveParticles()*fluid->getMass(0)},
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
