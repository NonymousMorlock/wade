#!/usr/bin/env python3
"""Measure injected worker stalls and compare observed physics with timely PCM reads."""

import argparse
import csv
import ctypes as C
import hashlib
import json
from pathlib import Path
import struct

import numpy as np

from assess_ownership import sha
from assess_stalls import read_trace
from check_catchup_particles import Particle, Snapshot, trajectory
from check_native_audio import load
from replay_catchup import InputHistory, elapsed, steps


def trial_rows(root):
    rows = read_trace(root / "batches.csv")
    generations = {r["generation"] for r in rows if r["injection_us"]}
    if len(generations) != 1:
        raise ValueError(f"{root}: expected one injected world")
    return [r for r in rows if r["generation"] in generations]


def timing(rows, policy, lookbehind=80000):
    events = []
    skipped = rebases = missing = 0
    prior_epoch = 0
    baseline = rows[0]["begin_us"]
    for i, row in enumerate(rows):
        count = row["steps"]
        frame = row["frame"] if count else row["frame"] + 1
        previous = steps(frame - 1)
        if (
            row["begin_us"] != baseline + elapsed(frame - 1)
            or row["request_us"] != baseline + previous * 3000 - lookbehind
            or (count and count != steps(frame) - previous)
        ):
            raise ValueError("Physical step or input clock discontinuity")
        if row["prior_epoch"] != prior_epoch:
            raise ValueError("Worker epoch differs from the preceding accepted batch")
        if count:
            if not 0 <= row["missing"] <= count:
                raise ValueError("Invalid coverage count")
            prior_epoch = row["epoch"]
        late = row["woke_us"] - row["begin_us"]
        if late > 120000:
            attempt = policy != "reset" and late <= 250000 and row["prior_epoch"] != 0
            retain = (
                attempt and row["missing"] == 0 and row["epoch"] == row["prior_epoch"]
            )
            if bool(count) != retain or (
                not count and (row["missing"] >= 0) != attempt
            ):
                raise ValueError("Invalid late wake decision")
        if not count:
            shift = row["done_us"] - row["begin_us"]
            skipped += shift
            baseline += shift
            rebases += 1
        else:
            missing += row["missing"]
        if row["injection_us"]:
            episode = []
            for r in rows[i:]:
                episode.append(r)
                if r["steps"] and r["done_us"] <= r["deadline_us"]:
                    break
            else:
                raise ValueError("Injected episode did not recover")
            accepted = [r for r in episode if r["steps"]]
            events.append(
                dict(
                    frame=frame,
                    injected_us=row["injection_us"],
                    wake_late_us=late,
                    decision="retain" if count else "rebase",
                    trial_missing=row["missing"],
                    prior_epoch=row["prior_epoch"],
                    sampled_epoch=row["epoch"],
                    skipped_us=sum(
                        r["done_us"] - r["begin_us"] for r in episode if not r["steps"]
                    ),
                    batches_to_deadline=len(accepted),
                    recovery_us=episode[-1]["done_us"] - row["woke_us"],
                    peak_finish_debt_us=max(
                        0, max(r["done_us"] - r["deadline_us"] for r in accepted)
                    ),
                    peak_callback_age_at_copy_us=max(
                        r["done_us"] - r["callback_us"]
                        for r in accepted
                        if r["callback_us"]
                    ),
                )
            )
    return dict(
        batches=rows[-1]["frame"],
        steps=sum(r["steps"] for r in rows),
        missing=missing,
        rebases=rebases,
        skipped_us=skipped,
        events=events,
    )


def verify_fixture(root, rows, libs, dest):
    meta = json.loads((root / "epochs.json").read_text())
    audio = load(libs / "libwade_audio.so")
    # Identical square-wave samples at 48 kHz. Fetch each accepted interval
    # shortly after its end in a fresh native ring, independent of worker wakes.
    packet = np.where(np.arange(480) % 48 < 24, 0.125, -0.125).astype("<f4")
    pcm = np.tile(packet, 6500).reshape(-1, 1)
    epoch = history = None
    forces, counts = [], []
    counters = {}
    missing = resyncs = retained = skipped_us = 0
    for r in rows:
        count = r["steps"]
        if not count:
            resyncs += 1
            skipped_us += r["done_us"] - r["begin_us"]
            continue
        if not r["epoch"] or r["missing"]:
            raise ValueError("Unexpected incomplete accepted fixture interval")
        if r["epoch"] != epoch:
            epoch = r["epoch"]
            history = InputHistory(audio, pcm, 480, meta["origins_us"][str(epoch)])
        start = r["request_us"]
        history.deliver(start + 3000 * count + 14000)
        gaps, timely = history.sample(start, count)
        actual = struct.pack(
            f"<{count}q", *(r[f"drive_bits_{i}"] for i in range(count))
        )
        if gaps or timely != actual:
            raise ValueError(f"Applied forcing differs at frame {r['frame']}")
        forces.append(timely)
        counts.append(count)
        missing += r["missing"]
        retained += r["woke_us"] - r["begin_us"] > 120000
        counters[r["frame"]] = (missing, resyncs, retained, skipped_us)

    fluid = C.CDLL(str((libs / "libwade_fluid.so").resolve()))
    fluid.wade_create.argtypes = [C.c_double] * 3
    fluid.wade_create.restype = C.c_void_p
    fluid.wade_advance_driven.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_double)]
    fluid.wade_snapshot.argtypes = [
        C.c_void_p,
        C.POINTER(Snapshot),
        C.POINTER(Particle),
        C.c_uint32,
    ]
    fluid.wade_destroy.argtypes = [C.c_void_p]
    drive = b"".join(forces)
    hashes, _ = trajectory(fluid, np.frombuffer(drive, dtype="<f8"), counts, 0, dest)
    seen = set()
    with (
        (root / "frames.csv").open() as stream,
        (root / "particles.bin").open("rb") as binary,
    ):
        for s in csv.DictReader(stream):
            frame = int(s["frame"])
            record = binary.read(935 * C.sizeof(Particle))
            if (
                frame in seen
                or int(s["step"]) != steps(frame)
                or counters[frame][:2] != (int(s["missing"]), int(s["resyncs"]))
                or ("retained" in s and int(s["retained"]) != counters[frame][2])
                or ("skipped_us" in s and int(s["skipped_us"]) != counters[frame][3])
                or hashlib.sha256(record).hexdigest() != hashes[frame - 1][1]
            ):
                raise ValueError(f"Worker snapshot or accounting differs at {frame}")
            seen.add(frame)
        expected = (
            {100, 120} if meta["policy"] == "expiry" else {100, 175, 250, 325, 400, 430}
        )
        if binary.read(1) or not expected.issubset(seen):
            raise ValueError("Incomplete worker snapshot population")
    return dict(
        forcing_steps=sum(counts),
        forcing_sha256=hashlib.sha256(drive).hexdigest(),
        snapshots_compared=len(seen),
        first_snapshot=min(seen),
        last_snapshot=max(seen),
    )


def playback_window(root, rows):
    manifest = json.loads((root / "manifest.json").read_text())
    route = json.loads((root / "route.json").read_text())
    if not (
        manifest["completed"]
        and manifest["owned_processes_stopped"]
        and any(
            r["target"] == "wade_probe" and r["source_pid"] == manifest["pid"]
            for r in route["links"]
        )
    ):
        raise ValueError("Incomplete playback trial or unverified sink")
    metrics = [
        json.loads(line.split("WADE_METRICS ", 1)[1])
        for line in (root / "profile-final.log").read_text().splitlines()
        if "WADE_METRICS " in line
    ]
    injected = [r["woke_us"] for r in rows if r["injection_us"]]
    for prev, end in zip(metrics, metrics[1:]):
        if (
            end["worker_accounting_complete"]
            and prev["worker_sample_us"] < min(injected)
            and max(injected) <= end["worker_sample_us"]
            and prev["drive_epoch"] == end["drive_epoch"]
        ):
            return {
                k: end[k]
                for k in (
                    "seconds",
                    "worker_all_batches",
                    "scene_fps",
                    "native_delivery_to_scene_p95_ms",
                    "worker_headroom",
                )
            } | {
                "new_missing_steps": end["missing_drive_steps"]
                - prev["missing_drive_steps"],
                "aot_sha256": next(
                    v
                    for k, v in manifest["binary_sha256"].items()
                    if k.endswith("/libapp.so")
                ),
            }
    raise ValueError("No complete Scene measurement window spanning the injections")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--fixtures-only",
        action="store_true",
        help="Check the three controlled workers without a desktop capture",
    )
    parser.add_argument(
        "--libs", type=Path, default=Path("build/linux/x64/profile/bundle/lib")
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    results = {}
    for kind in ("fixture",) if args.fixtures_only else ("fixture", "music"):
        for policy in (
            ("reset", "covered", "expiry")
            if kind == "fixture"
            else ("reset", "covered")
        ):
            key = f"{kind}-{policy}"
            root = args.trial / key
            rows = trial_rows(root)
            result = timing(rows, policy, 620000 if policy == "expiry" else 80000)
            events = result["events"]
            cases = [101, 176, 251] + ([326, 401] if kind == "fixture" else [])
            if policy == "expiry":
                cases = [101]
                event = events[0]
                if not (
                    0 < event["trial_missing"] < steps(101) - steps(100)
                    and event["prior_epoch"] == event["sampled_epoch"] != 0
                ):
                    raise ValueError("Same-epoch partial expiry was not exercised")
            if [r["frame"] for r in events] != cases:
                raise ValueError("Missing or repeated injected wake")
            for event in events:
                retain = policy == "covered" and event["frame"] in (101, 176)
                if (event["decision"] == "retain") != retain:
                    raise ValueError(
                        f"{key}: expected recovery branch was not exercised"
                    )
            if kind == "fixture":
                if policy == "covered" and not (
                    0 < events[3]["trial_missing"] < steps(326) - steps(325)
                    and events[4]["trial_missing"] == 0
                    and events[4]["prior_epoch"] != events[4]["sampled_epoch"]
                ):
                    raise ValueError(
                        "Partial-history and epoch controls were not exercised"
                    )
                result.update(
                    verify_fixture(
                        root, rows, args.libs, args.output / f"{key}-oracle.csv"
                    )
                )
            else:
                result["scene_window"] = playback_window(root, rows)
            result["trace_sha256"] = sha(root / "batches.csv")
            results[key] = result
    if (
        not args.fixtures_only
        and results["music-covered"]["scene_window"]["aot_sha256"]
        != results["music-reset"]["scene_window"]["aot_sha256"]
    ):
        raise ValueError("Playback builds differ")
    libs = {
        name: sha(args.libs / name) for name in ("libwade_audio.so", "libwade_fluid.so")
    }
    (args.output / "results.json").write_text(
        json.dumps(dict(libraries=libs, trials=results), indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
