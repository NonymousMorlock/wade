#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// ABI 1. One live handle per process. All calls on a handle are serialized by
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
// Advance 1..12 fixed substeps, including common settling. Returns 0 on success.
int32_t wade_advance(WadeWorld* world, uint32_t steps);
int32_t wade_snapshot(WadeWorld* world, WadeSnapshot* info,
                      WadeParticle* particles, uint32_t capacity);
// Suitable for a NativeFinalizer as well as explicit worker shutdown.
void wade_destroy(void* world);

#ifdef __cplusplus
}
#endif
