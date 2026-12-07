#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// ABI 2. One live handle per process. All calls on a handle are serialized by
// its owning Dart worker. No solver memory crosses this boundary.
typedef struct WadeWorld WadeWorld;
typedef struct { float x, y, z, speed; uint32_t id; } WadeParticle;
typedef struct {
    uint64_t step;
    double time_s, kinetic_energy_j, mean_compression;
    uint32_t count, settling, escaped, pressure_iterations;
} WadeSnapshot;

uint32_t wade_abi_version(void);
WadeWorld* wade_create(double nu_m2_s, double acceleration_m_s2, double frequency_hz);
// Additive ABI 2 probe: 0 = direct (wade_create), 1 = native owner with idle
// release, 2 = native owner retaining its OpenMP team. Serialized synchronous
// calls; all solver access, construction and destruction use the owner thread.
WadeWorld* wade_create_execution(double nu_m2_s, double acceleration_m_s2,
                                double frequency_hz, uint32_t execution);
// Six uint64 values: calls, caller transitions, execution transitions, first
// execution TID, last execution TID, last caller TID. Excludes this read/destroy.
int32_t wade_thread_stats(WadeWorld* world, uint64_t* values, uint32_t capacity);
// Advance 1..12 fixed substeps, including common settling. Returns 0 on success.
int32_t wade_advance(WadeWorld* world, uint32_t steps);
// One mean container acceleration (m/s²) per fixed substep. All values must be
// finite and within [-6, 6]. Settling always ignores external forcing.
int32_t wade_advance_driven(WadeWorld* world, uint32_t steps, const double* acceleration);
// Diagnostic equivalent of advance (null input) or advance_driven. Four int64
// nanoseconds: solver wall/calling-thread CPU, idle release wall/thread CPU.
int32_t wade_advance_timed(WadeWorld* world, uint32_t steps, const double* acceleration,
                           int64_t* times, uint32_t capacity);
int32_t wade_snapshot(WadeWorld* world, WadeSnapshot* info,
                      WadeParticle* particles, uint32_t capacity);
// Suitable for a NativeFinalizer as well as explicit worker shutdown.
void wade_destroy(void* world);

#ifdef __cplusplus
}
#endif
