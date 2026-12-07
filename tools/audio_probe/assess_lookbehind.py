#!/usr/bin/env python3
"""Measure per-source lookbehind against the history locked by each worker read."""

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import Path

from assess_clustered_stalls import scene_ticks
from assess_default_profile import audio_reports
from assess_ownership import sha
from assess_stalls import read_trace
from replay_catchup import elapsed, steps


@dataclass(frozen=True)
class Read:
    start: int
    count: int
    epoch: int
    first: int
    end: int
    missing: int
    callback: int

    def incomplete(self):
        partial = empty = 0
        for i in range(self.count):
            left = self.start + 3000 * i
            width = max(0, min(left + 3000, self.end) - max(left, self.first))
            partial += 0 < width < 3000
            empty += width == 0
        return partial, empty

    def bounds(self, setting):
        # The entire request must fit between first and end. Increasing
        # lookbehind shifts both ends of the request earlier by the same amount.
        start = self.start + setting
        return max(0, start + self.count * 3000 - self.end), start - self.first


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(p95=ordered[math.ceil(0.95 * len(ordered)) - 1], maximum=ordered[-1])


def samples(log):
    reads = []
    for line in log.splitlines():
        if "WADE_AUDIO_HISTORY " in line:
            read = Read(*map(int, line.split("WADE_AUDIO_HISTORY ", 1)[1].split(",")))
            if (
                not 1 <= read.count <= 12
                or not 0 <= read.end - read.first <= 768000
                or (read.end - read.first) % 3000
                or read.missing != sum(read.incomplete())
            ):
                raise ValueError(
                    "Native missing count disagrees with complete-bin history"
                )
            last = read.start + read.count * 3000
            if bool(read.callback) != (read.first <= last - 3000 and last <= read.end):
                raise ValueError("Final substep metadata disagrees with history")
            reads.append(read)
    return reads


def join_worker(trace, reads, setting):
    # The source selection resets the synthetic world. Default worker traces omit
    # request metadata, so reconstruct every request and check it against the tap.
    worlds = {
        r["generation"]
        for r in trace
        if r["frame"] == 1 and r["steps"] and r["begin_us"] - setting == reads[0].start
    }
    if len(worlds) != 1:
        raise ValueError("Could not identify native worker generation")
    rows = [r for r in trace if r["generation"] in worlds]
    baseline = rows[0]["begin_us"]
    accepted = []
    for row in rows:
        count = row["steps"]
        prior = row["frame"] - bool(count)
        if row["begin_us"] != baseline + elapsed(prior):
            raise ValueError("Unexpected worker baseline")
        late = row["woke_us"] - row["begin_us"] > 120000
        if late != (count == 0):
            raise ValueError("Worker did not use the 120 ms rebase")
        if late:
            baseline = row["done_us"] - elapsed(prior)
            continue
        read = reads[len(accepted)]
        if (
            count != steps(prior + 1) - steps(prior)
            or read.count != count
            or read.callback > row["advance_us"]
            or read.start != baseline + steps(prior) * 3000 - setting
        ):
            raise ValueError("Native and worker request streams differ")
        accepted.append((row, read))
    # Termination can leave up to 31 completed worker rows buffered and one
    # in-progress native read. The assessment ends before this suffix.
    if not 0 <= len(reads) - len(accepted) <= 32:
        raise ValueError("Native reads extend beyond the worker trace buffer")
    return rows, accepted


def verify_app(root, log, accepted, manifest):
    setting = manifest["lookbehind_us"]
    command = manifest["command"][1:]
    source = manifest["source"]
    selector = (
        command[-1].startswith("--trial-music=")
        if source == "music"
        else command[-1] == "--trial-loopback"
    )
    if (
        command[:-1] != ["--steps=0", "--execution=0", f"--lookbehind-us={setting}"]
        or not selector
        or not manifest["completed"]
        or not manifest["owned_processes_stopped"]
        or manifest["monitor_exit_code"] != 0
    ):
        raise ValueError("Wrong profile configuration or incomplete capture")
    route = json.loads((root / "route.json").read_text())
    pid = manifest["pid"]
    if source == "music":
        routed = any(
            r["source_pid"] == pid and r["target"] == "wade_probe"
            for r in route["links"]
        )
    else:
        routed = any(
            r["target_pid"] == pid and r["source"] == "wade_capture"
            for r in route["links"]
        ) and any(
            r["source"] == "paplay" and r["target"] == "wade_probe"
            for r in route["links"]
        )
    if route["pid"] != pid or not routed:
        raise ValueError("Unexpected audio route")
    cumulative = {}
    missing = 0
    for row, read in accepted:
        missing += read.missing
        cumulative[row["done_us"]] = missing
    reports = 0
    for line in log.splitlines():
        if "WADE_METRICS " in line:
            r = json.loads(line.split("WADE_METRICS ", 1)[1])
            sample = r["worker_sample_us"]
            if sample in cumulative:
                if (
                    r["missing_drive_steps"] != cumulative[sample]
                    or r["covered_audio_catch_up"]
                    or r["audio_lookbehind_ms"] != setting / 1000
                    or r["worker_quantum_ms"] != 33.333
                    or r["worker_execution"] != "isolate"
                ):
                    raise ValueError(
                        "App counters or runtime settings disagree with the trace"
                    )
                reports += 1
    if not reports:
        raise ValueError("No app report matched the measured generation")


def analyze(root, duration, *, expected_frames=None, sensitivity_ms=None):
    m = json.loads((root / "manifest.json").read_text())
    setting = m["lookbehind_us"]
    log = (root / "profile-final.log").read_text()
    reads = samples(log)
    rows, accepted = join_worker(read_trace(root / "batches.csv"), reads, setting)
    verify_app(root, log, accepted, m)
    start = rows[0]["begin_us"] + 2_000_000
    end = start + duration * 1_000_000
    if rows[-1]["before_us"] < end:
        raise ValueError(f"{root}: truncated worker window")
    steady = [(r, s) for r, s in accepted if start <= r["before_us"] < end]
    audio = audio_reports(root)
    observed = [a for a in audio if start <= a["micros"] < end]
    epochs = {s.epoch for _, s in steady}
    if (
        len(epochs) != 1
        or any(s.end == 0 for _, s in steady)
        or not observed
        or max(a["peak_acceleration_m_s2"] for a in observed) <= 0
        or any(
            a["source"] != m["source"]
            or a["epoch"] not in epochs
            or a["invalid_packets"]
            or a["resyncs"]
            for a in observed
        )
    ):
        raise ValueError("Steady interval lacks continuous active native input")
    if expected_frames is None:
        expected_frames = 512 if m["source"] == "music" else 2048
    if sensitivity_ms is None:
        sensitivity_ms = (
            (45, 47, 50, 55, 60, 80) if m["source"] == "music" else (75, 77, 79, 80, 85)
        )
    excess = [a["frames"] - expected_frames * a["callbacks"] for a in observed]
    clock_error = [round(a["clock_error_ms"] * 1000) for a in observed]
    bounds = [s.bounds(setting) for _, s in steady]
    lower, upper = zip(*bounds)
    # Keep the shutdown tail for coverage. A forced exit can leave a suffix of
    # native calls without a flushed worker row. Only the fixed window is used
    # for wall-clock, worker and Scene comparisons.
    warmup = [s for r, s in accepted if r["before_us"] < start]
    all_warm = reads[len(warmup) :]
    if {s.epoch for s in all_warm} != epochs or any(not s.end for s in all_warm):
        raise ValueError("Native input ended or changed epoch after warmup")
    all_bounds = [s.bounds(setting) for s in all_warm]
    all_partial, all_empty = map(sum, zip(*(s.incomplete() for s in all_warm)))
    peak_row, peak_read = steady[lower.index(max(lower))]
    peak = dict(
        frame=peak_row["frame"],
        steps=peak_read.count,
        read_start_minus_scheduled_wake_us=peak_row["before_us"] - peak_row["begin_us"],
        scheduled_wake_minus_newest_bin_end_us=peak_row["begin_us"] - peak_read.end,
        unshifted_request_end_minus_scheduled_wake_us=(
            peak_read.start + setting + peak_read.count * 3000 - peak_row["begin_us"]
        ),
    )
    partial, empty = map(sum, zip(*(s.incomplete() for _, s in steady)))
    resets = [r for r in rows if start <= r["before_us"] < end and not r["steps"]]
    headroom = []
    for offset in range(0, duration, 10):
        left = start + offset * 1_000_000
        group = [r for r, _ in steady if left <= r["before_us"] < left + 10_000_000]
        headroom.append(
            1
            - sum(r["done_us"] - r["before_us"] for r in group)
            / (3000 * sum(r["steps"] for r in group))
        )
    by_done = {r["done_us"]: (r, s) for r, s in accepted}
    ticks = scene_ticks(root)
    if ticks[0].time > start or ticks[-1].time < end:
        raise ValueError("Scene trace does not span the analysis window")
    ages, midpoint_ages = [], []
    unknown = 0
    for prev, t in zip(ticks, ticks[1:]):
        if not start <= t.time < end:
            continue
        row, read = by_done[t.sample]
        if (
            row["frame"] != t.frame
            or t.callback != read.callback
            or not prev.sample <= t.sample <= t.time
            or t.epoch != (read.epoch if read.callback else 0)
        ):
            raise ValueError("Displayed snapshot differs from native read")
        if prev.sample != t.sample:
            if read.callback:
                ages.append(t.time - read.callback)
                midpoint_ages.append(t.time - (read.start + 3000 * read.count - 1500))
            else:
                unknown += 1
    return dict(
        source=m["source"],
        setting_us=setting,
        start_us=start,
        duration_s=duration,
        batches=len(steady),
        steps=sum(s.count for _, s in steady),
        warmup_missing_steps=sum(s.missing for s in warmup),
        all_post_warmup_reads=dict(
            batches=len(all_warm),
            steps=sum(s.count for s in all_warm),
            full_coverage_range_us=[
                max(lo for lo, _ in all_bounds),
                min(hi for _, hi in all_bounds),
            ],
            partial_steps=all_partial,
            empty_steps=all_empty,
        ),
        partial_steps=partial,
        empty_steps=empty,
        observed_full_coverage_range_us=[max(lower), min(upper)],
        required_us=distribution(lower),
        first_worst_batch=peak,
        native_read_and_trace_us=distribution(
            [r["advance_us"] - r["before_us"] for r, _ in steady]
        ),
        reported_clock_error_range_us=[min(clock_error), max(clock_error)],
        reported_frames_minus_nominal_callbacks=[min(excess), max(excess)],
        sensitivity_incomplete_batches={
            str(ms): sum(not lo <= ms * 1000 <= hi for lo, hi in bounds)
            for ms in sensitivity_ms
        },
        rebases=len(resets),
        skipped_us=sum(r["done_us"] - r["begin_us"] for r in resets),
        minimum_10s_headroom=round(min(headroom), 6),
        windows_below_20pct=sum(h < 0.2 for h in headroom),
        fresh_scene_with_callback=len(ages),
        fresh_scene_without_callback=unknown,
        fresh_callback_age_us=distribution(ages),
        fresh_input_midpoint_age_us=distribution(midpoint_ages),
        trace_sha256=sha(root / "batches.csv"),
        log_sha256=sha(root / "profile-final.log"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    for path in [
        args.trial / "measured-routes.json",
        *args.trial.glob("followup*-routes.json"),
    ]:
        if not json.loads(path.read_text())["closed"]:
            raise ValueError(f"{path}: isolated routes were not restored")
    runs = {}
    common = None
    for directory in sorted(args.trial.glob("*/manifest.json")):
        m = json.loads(directory.read_text())
        hashes = {Path(p).name: v for p, v in m["binary_sha256"].items()}
        identity = (
            hashes,
            m["source_sha256"],
            m["fixture_sha256"],
            m["available_cpus"],
        )
        if common and common != identity:
            raise ValueError(
                "Profiles differ in build, fixture, sources or CPU affinity"
            )
        common = identity
        duration = 300 if m["duration_requested_s"] >= 300 else 30
        runs[directory.parent.name] = analyze(directory.parent, duration)
    expected = Counter(
        [
            ("music", 80000, 30),
            ("music", 45000, 30),
            ("music", 50000, 300),
            ("music", 60000, 30),
            ("music", 60000, 30),
            ("microphone", 75000, 30),
            ("microphone", 79000, 30),
            ("microphone", 80000, 300),
        ]
    )
    populations = Counter(
        (r["source"], r["setting_us"], r["duration_s"]) for r in runs.values()
    )
    if expected - populations:
        raise ValueError("Incomplete control, edge or sustained measurements")
    native = json.loads((args.trial / "native-check.json").read_text())
    source_ranges = {}
    for source in ("music", "microphone"):
        ranges = [
            r["all_post_warmup_reads"]["full_coverage_range_us"]
            for r in runs.values()
            if r["source"] == source
        ]
        source_ranges[source] = [
            max(lo for lo, _ in ranges),
            min(hi for _, hi in ranges),
        ]
    result = dict(
        ideal_native_check=native,
        fixture_sha256=common[2],
        binaries={
            k: common[0][k]
            for k in ("libapp.so", "libwade_audio.so", "libwade_fluid.so")
        },
        all_post_warmup_full_coverage_range_us=source_ranges,
        runs=runs,
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
