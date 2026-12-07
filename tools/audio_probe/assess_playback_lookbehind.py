#!/usr/bin/env python3
"""Compare ordinary playback windows across fresh starts, seek and restart."""

import argparse
import json
import math
from pathlib import Path
from statistics import median

from assess_default_profile import clock_shift, physical_step
from assess_ownership import sha


def reports(log, tag):
    return [
        json.loads(line.split(tag, 1)[1]) for line in log.splitlines() if tag in line
    ]


def controls(audio, metrics, actions):
    """Verify button effects against player position, elapsed time and native epochs."""
    if [a["action"] for a in actions] != ["seek", "restart"]:
        raise ValueError("Expected Seek +10 s followed by Restart track")
    if len({a["session"] for a in audio}) != 1 or any(
        a["source"] != "music" or a["transport"] != "native" for a in audio
    ):
        raise ValueError("Playback source or session changed")
    edges = [
        (left, right)
        for left, right in zip(audio, audio[1:])
        if left["epoch"] != right["epoch"]
    ]
    result = {}
    for action in actions:
        before, after = action["before"], action["after"]
        index = action["preceding_report"]
        click = action["click_monotonic_ns"] // 1000
        # Another old-epoch status can arrive while the button is focused.
        between = audio[audio.index(before) : audio.index(after)]
        if not (
            0 < index < len(metrics)
            and before["micros"] <= click <= after["micros"]
            and metrics[index - 1]["worker_sample_us"]
            < click
            and after["micros"] < metrics[index]["worker_sample_us"]
            and between
            and all(a["epoch"] == before["epoch"] for a in between)
            and after["epoch"] > before["epoch"]
        ):
            raise ValueError(
                "Control is not bracketed by the reported audio and worker clocks"
            )
        # Remove normal playback progression between the sparse reports.
        jump = (
            after["playhead_us"]
            - before["playhead_us"]
            - (after["micros"] - before["micros"])
        )
        name = action["action"]
        if name == "seek":
            if abs(jump - 10_000_000) > 500000:
                raise ValueError("Player did not advance ten seconds")
        elif not (jump < -10_000_000 and 0 <= after["playhead_us"] < 4_000_000):
            raise ValueError("Player did not restart near the beginning")
        result[index] = dict(
            action=name,
            epoch=after["epoch"],
            measured_jump_us=jump,
            first_reported_playhead_us=after["playhead_us"],
        )
    if list(result) != [3, 6]:
        raise ValueError("Controls did not follow the prescribed window sequence")
    return result, len(edges) - len(actions)


def window(left, right, phase):
    events = right["drive_clock_resyncs"]
    skipped = right["drive_clock_skipped_us"]
    steps = physical_step(right)
    missing = right["missing_drive_steps"]
    if left is not None:
        events -= left["drive_clock_resyncs"]
        skipped -= left["drive_clock_skipped_us"]
        steps -= physical_step(left)
        missing -= left["missing_drive_steps"]
        if abs(steps * 0.003 - (right["simulation_s"] - left["simulation_s"])) > 1e-8:
            raise ValueError("Solver step count differs from elapsed simulation time")
    if not (
        0 <= missing <= steps
        and steps > 0
        and events >= 0
        and (skipped == 0 if events == 0 else skipped > events * 120000)
    ):
        raise ValueError("Invalid missing steps or skipped time for the rebase count")
    bounds = None
    if phase == "steady":
        bounds = clock_shift(left, right)
        if bounds is not None and not bounds[0] <= skipped / 1000 <= bounds[1]:
            raise ValueError("Skipped time differs from source-frame progression")
    p95, peak = (
        right[k]
        for k in ("native_delivery_to_scene_p95_ms", "native_delivery_to_scene_max_ms")
    )
    if p95 is not None and not (
        math.isfinite(p95)
        and p95 >= 0
        and peak is not None
        and math.isfinite(peak)
        and p95 <= peak
    ):
        raise ValueError("Invalid callback ages")
    return dict(
        phase=phase,
        seconds=right["seconds"],
        steps=steps,
        missing=missing,
        rebases=events,
        skipped_us=skipped,
        pcm_shift_bounds_ms=bounds,
        headroom=right["worker_headroom"],
        callback_p95_ms=p95,
        callback_max_ms=peak,
        input_midpoint_p95_ms=right["input_bin_age_estimate_p95_ms"],
    )


def summarize(windows):
    ages = [w["callback_p95_ms"] for w in windows if w["callback_p95_ms"] is not None]
    peaks = [w["callback_max_ms"] for w in windows if w["callback_max_ms"] is not None]
    headroom = [w["headroom"] for w in windows]
    return dict(
        windows=len(windows),
        seconds=sum(w["seconds"] for w in windows),
        steps=sum(w["steps"] for w in windows),
        missing=sum(w["missing"] for w in windows),
        rebases=sum(w["rebases"] for w in windows),
        skipped_us=sum(w["skipped_us"] for w in windows),
        minimum_headroom=min(headroom),
        windows_below_20pct=sum(v < 0.2 for v in headroom),
        median_window_callback_p95_ms=median(ages) if ages else None,
        range_window_callback_p95_ms=[min(ages), max(ages)] if ages else None,
        max_callback_ms=max(peaks, default=None),
    )


def profile(folder, setting, sustained, bundle_sha):
    m = json.loads((folder / "manifest.json").read_text())
    args = m["command"][1:]
    log = (folder / "profile-final.log").read_text()
    if (
        args[:3] != ["--steps=0", "--execution=0", f"--lookbehind-us={setting}"]
        or len(args) != 4
        or not args[3].startswith("--trial-music=")
        or m["source"] != "music"
        or m["lookbehind_us"] != setting
        or not m["completed"]
        or not m["owned_processes_stopped"]
        or m["monitor_exit_code"] != 0
        or any(
            m["environment"].get(k) is not None
            for k in (
                "WADE_WORKER_TRACE",
                "WADE_PHASE_DIR",
                "OMP_NUM_THREADS",
                "OMP_THREAD_LIMIT",
                "OMP_WAIT_POLICY",
                "GOMP_SPINCOUNT",
                "OMP_PROC_BIND",
                "OMP_PLACES",
                "GOMP_CPU_AFFINITY",
            )
        )
        or (folder / "batches.csv").exists()
        or any(tag in log for tag in ("WADE_SCENE_TICK ", "WADE_AUDIO_HISTORY "))
    ):
        raise ValueError(f"{folder}: unverified run or unexpected trace or settings")
    hashes = {Path(p).name: digest for p, digest in m["binary_sha256"].items()}
    if (
        hashes != bundle_sha
        or m["binary_sha256"][m["mapped_solver"]] != hashes["libwade_fluid.so"]
    ):
        raise ValueError("Loaded solver or profile build differs")
    for path, digest in m["source_sha256"].items():
        if sha(folder / "measured-source" / path) != digest:
            raise ValueError(f"Measured source differs: {path}")
    route = json.loads((folder / "route.json").read_text())
    if route["pid"] != m["pid"] or not any(
        r["source_pid"] == m["pid"] and r["target"] == "wade_probe"
        for r in route["links"]
    ):
        raise ValueError("Playback did not use the isolated sink")
    audio = reports(log, "WADE_AUDIO ")
    metrics = reports(log, "WADE_METRICS ")
    if (
        len(metrics) < (38 if sustained else 10)
        or any(a["micros"] >= b["micros"] for a, b in zip(audio, audio[1:]))
        or not audio[0]["micros"]
        < metrics[0]["worker_sample_us"]
        < metrics[-1]["worker_sample_us"]
        < audio[-1]["micros"]
    ):
        raise ValueError("Incomplete recording")
    actions, unexpected_epochs = controls(
        audio, metrics, json.loads((folder / "actions.json").read_text())
    )
    windows = []
    left = None
    for i, r in enumerate(metrics):
        r["session"] = audio[0]["session"]
        phase = (
            "startup" if i == 0 else actions[i]["action"] if i in actions else "steady"
        )
        if (
            r["covered_audio_catch_up"]
            or r["retained_late_batches"]
            or r["audio_lookbehind_ms"] != setting / 1000
            or r["worker_quantum_ms"] != 33.333
            or r["worker_execution"] != "isolate"
            or r["seconds"] < 10
        ):
            raise ValueError("Runtime policy differs from the trial")
        if phase == "steady" and (
            not r["worker_accounting_complete"]
            or r["worker_headroom"] is None
            or not math.isfinite(r["worker_headroom"])
        ):
            raise ValueError("Missing worker accounting in steady playback")
        windows.append(window(left, r, phase))
        left = r
    steady = [w for w in windows if w["phase"] == "steady"]
    after_restart = windows[max(actions) + 1 :]
    if sustained and sum(w["seconds"] for w in after_restart) < 300:
        raise ValueError("Less than five continuous minutes following restart")
    if any(
        max(a["peak_acceleration_m_s2"] for a in audio if a["epoch"] == epoch) <= 0
        for epoch in [audio[0]["epoch"], *(a["epoch"] for a in actions.values())]
    ):
        raise ValueError("An intended playback epoch produced no forcing")
    return dict(
        setting_us=setting,
        sustained=sustained,
        controls=list(actions.values()),
        unexpected_epoch_changes=unexpected_epochs,
        max_native_resyncs=max(a["resyncs"] for a in audio),
        max_invalid_packets=max(a["invalid_packets"] for a in audio),
        steady=summarize(steady),
        after_restart=summarize(after_restart),
        windows=windows,
        log_sha256=sha(folder / "profile-final.log"),
        manifest_sha256=sha(folder / "manifest.json"),
    ), m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    base = args.root
    route = json.loads((base / "measured-routes.json").read_text())
    if not route["closed"]:
        raise ValueError("Audio routes have not been restored")
    bundle = base / "bundle"
    hashes = {p.name: sha(p) for p in [bundle / "wade", *(bundle / "lib").glob("*.so")]}
    old = json.loads(Path(__file__).with_name("lookbehind_reference.json").read_text())
    if hashes["libwade_fluid.so"] != old["binaries"]["libwade_fluid.so"]:
        raise ValueError("Solver differs from previous lookbehind profiles")
    if b"WADE_AUDIO_HISTORY " in (bundle / "lib/libwade_audio.so").read_bytes():
        raise ValueError("Native audio read tracing enabled")
    order = [(80, 1, True), (60, 1, False), (60, 2, True), (80, 2, False)]
    runs = {}
    identity = None
    for ms, repeat, sustained in order:
        name = f"music-{ms}-{repeat}"
        runs[name], manifest = profile(base / name, ms * 1000, sustained, hashes)
        current = (
            manifest["source_sha256"],
            manifest["available_cpus"],
            manifest["fixture_sha256"],
        )
        if (identity is not None and current != identity) or current[-1] != old[
            "fixture_sha256"
        ]:
            raise ValueError("Trial sources, CPU set or fixture differ")
        identity = current
    result = dict(
        binaries={
            k: hashes[k] for k in ("libapp.so", "libwade_audio.so", "libwade_fluid.so")
        },
        fixture_sha256=identity[-1],
        runs=runs,
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
