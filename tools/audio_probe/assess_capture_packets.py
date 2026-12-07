#!/usr/bin/env python3
"""Compare recorder packet size, PCM continuity and live worker coverage on loopback."""

import argparse
from bisect import bisect_left
import json
from pathlib import Path
from statistics import median

from assess_default_profile import audio_reports
from assess_lookbehind import analyze, distribution
from assess_ownership import sha
from check_lookbehind import check


LOOKBEHIND_MS = (55, 58, 60, 65, 75, 79, 80)


def load(path):
    return json.loads(path.read_text())


def packet_cost(log, reports, frames, start, duration):
    packets = [
        tuple(map(int, line.split("WADE_CAPTURE_PACKET ", 1)[1].split(",")))
        for line in log.splitlines()
        if "WADE_CAPTURE_PACKET " in line
    ]
    arrivals = [time for time, _, _ in packets]
    if not packets or any(size != frames * 4 or cost < 0 for _, size, cost in packets):
        raise ValueError("Unexpected packet size or cost")
    if any(b <= a for a, b in zip(arrivals, arrivals[1:])):
        raise ValueError("Nonmonotonic packet arrivals")
    origin = arrivals[0] - (frames * 1000000 + 24000) // 48000

    def clock_error(i):
        nominal_end = origin + ((i + 1) * frames * 1000000 + 24000) // 48000
        return arrivals[i] - nominal_end

    for report in reports:
        if not report["callbacks"]:
            continue
        idx = bisect_left(arrivals, report["last_native_callback_micros"])
        if (
            idx >= len(arrivals)
            or arrivals[idx] != report["last_native_callback_micros"]
            or idx + 1 != report["callbacks"]
            or report["frames"] != (idx + 1) * frames
            or clock_error(idx) != round(report["clock_error_ms"] * 1000)
            or report["invalid_packets"]
            or report["resyncs"]
        ):
            raise ValueError("Packet trace differs from native counters")
    stop = start + duration * 1_000_000
    left, right = bisect_left(arrivals, start), bisect_left(arrivals, stop)
    if (
        left == 0
        or right == len(arrivals)
        or right <= left
        or not any(r["last_native_callback_micros"] >= stop for r in reports)
    ):
        raise ValueError("Packet trace does not span the window")
    gaps = [arrivals[i] - arrivals[i - 1] for i in range(left, right)]
    costs = [cost for _, _, cost in packets[left:right]]
    errors = [clock_error(i) for i in range(left, right)]
    return dict(
        first_interval_us=arrivals[1] - arrivals[0],
        receipt_minus_estimated_packet_end_us=dict(
            minimum=min(errors), median=median(errors), maximum=max(errors)
        ),
        callbacks=len(costs),
        frames=len(costs) * frames,
        callbacks_per_s=len(costs) / duration,
        interval_us=distribution(gaps),
        tap_wall_us=distribution(costs),
        tap_ms_per_second=sum(costs) / duration / 1000,
        tap_over_packet_period=sum(cost * 48000 >= frames * 1000000 for cost in costs),
    )


def continuity(root, frames, recorder):
    pcm = root / "pcm"
    identity = load(pcm / "identity.json")
    data = load(pcm / "capture.json")
    result = load(pcm / "assessment.json")
    route = data["capture_route"]
    if (
        identity["recorder"] != recorder
        or route["properties"]["target.object"] != "wade_capture"
        or route["sample_specification"] != "float32le 1ch 48000Hz"
        or not result["passed"]
        or set(result["comparisons"])
        != {"mixer_left", "mixer_right", "microphone_mono"}
        or any(
            not r["passed"] or r["compared_frames"] != 576000
            for r in result["comparisons"].values()
        )
        or any(sha(pcm / path) != digest for path, digest in result["sha256"].items())
    ):
        raise ValueError("Incomplete or mismatched coded PCM recording")
    rows = [r for r in data["arrivals"] if r["source"] == 1]
    if (
        not rows
        or any(
            r["bytes"] != 4 * frames or r["offset"] != i * 4 * frames
            for i, r in enumerate(rows)
        )
        or len(rows) * 4 * frames != (pcm / "microphone.f32le").stat().st_size
    ):
        raise ValueError("Coded capture offsets or packet sizes differ")
    return dict(
        aot_sha256=identity["aot"],
        fixture_sha256=result["sha256"]["fixture.f32le"],
        delivery=result["delivery"]["1"],
        comparisons=result["comparisons"],
    )


def profile(folder, manifest, frames, duration):
    result = analyze(
        folder, duration, expected_frames=frames, sensitivity_ms=LOOKBEHIND_MS
    )
    packets = packet_cost(
        (folder / "profile-final.log").read_text(),
        audio_reports(folder),
        frames,
        result["start_us"],
        duration,
    )
    samples = [
        json.loads(line) for line in (folder / "process.jsonl").read_text().splitlines()
    ]
    # Dart Timeline and the process monitor can use different origins.
    # Anchor membership to the latest WADE_AUDIO timestamp instead.
    samples = [
        r
        for r in samples
        if r["pid"] == manifest["pid"]
        and r["report_micros"]
        and result["start_us"]
        <= r["report_micros"]
        < result["start_us"] + duration * 1_000_000
    ]
    first, last = samples[0], samples[-1]
    seconds = last["monotonic_s"] - first["monotonic_s"]
    if abs(seconds - duration) > 5:
        raise ValueError("Process samples do not cover the sustained profile")
    result.update(
        packet_frames=frames,
        packets=packets,
        process_sample_s=round(seconds, 3),
        process_cpu_percent=round(
            100 * (last["cpu_seconds"] - first["cpu_seconds"]) / seconds, 2
        ),
    )
    return result


def assess(root):
    recorder_name = "libflutter_recorder_plugin.so"
    stock = sha(root / "profile/lib" / recorder_name)
    ordinary = root / "profile/lib/libwade_audio.so"
    builds, runs, recordings, ideal = {}, {}, {}, {}
    common = None
    for v, frames in [("control", 2048), ("candidate", 1024)]:
        variant = root / v
        recorder = sha(variant / recorder_name)
        if (v == "control") != (recorder == stock):
            raise ValueError("Expected the stock recorder only for the control")
        builds[v] = recorder
        recordings[v] = continuity(variant, frames, recorder)
        ideal[v] = check(ordinary, frames, 1, settings=LOOKBEHIND_MS)
        for suffix, duration in [("", 300), ("-repeat", 30)]:
            folder = root / f"{v}-80{suffix}"
            manifest = load(folder / "manifest.json")
            hashes = {
                Path(p).name: digest for p, digest in manifest["binary_sha256"].items()
            }
            if (
                hashes.pop(recorder_name) != recorder
                or manifest["packet_frames"] != frames
                or manifest["duration_requested_s"] < duration
                or manifest["source"] != "microphone"
                or manifest["lookbehind_us"] != 80000
            ):
                raise ValueError("Wrong integrated recorder or capture settings")
            identity = (
                hashes,
                manifest["source_sha256"],
                manifest["fixture_sha256"],
                manifest["available_cpus"],
            )
            if common is not None and common != identity:
                raise ValueError("A/B profiles differ outside the recorder")
            common = identity
            route = load(folder / "route.json")
            if not any(
                r["source_pid"] == manifest["playback_pid"]
                and r["target"] == "wade_probe"
                for r in route["links"]
            ):
                raise ValueError("Wrong fixture player")
            runs[folder.name] = profile(folder, manifest, frames, duration)
    if (
        recordings["control"]["aot_sha256"] != recordings["candidate"]["aot_sha256"]
        or recordings["control"]["fixture_sha256"]
        != recordings["candidate"]["fixture_sha256"]
    ):
        raise ValueError("Continuity builds or source recordings differ")
    if not all(
        load(root / f"{series}-routes.json")["closed"]
        for series in ("paired", "repeat")
    ):
        raise ValueError("Loopback routes were not restored")
    return dict(
        recorder_sha256=builds,
        recorder_source_sha256={
            v: sha(root / v / "plugin/src/capture.cpp") for v in builds
        },
        audio_source_sha256=common[1]["native/audio/audio.cpp"],
        profile_binaries=common[0],
        fixture_sha256=common[2],
        ordinary_audio_sha256=sha(ordinary),
        ideal=ideal,
        continuity=recordings,
        runs=runs,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.write_text(json.dumps(assess(args.root), indent=2) + "\n")
