#!/usr/bin/env python3
"""Join worker attempts to every Scene tick during two prescribed stall pairs."""

import argparse
from bisect import bisect_right
from dataclasses import dataclass
import json
from pathlib import Path

from assess_ownership import sha
from assess_worker_catchup import timing, trial_rows

PAIRS = (((101, 138000), (105, 138000)), ((251, 138000), (254, 213000)))
WINDOW_US = 1_500_000
AGE_LIMITS_US = (100000, 150000, 250000)


@dataclass(frozen=True)
class Tick:
    time: int
    frame: int
    sample: int
    callback: int
    epoch: int


def scene_ticks(root):
    ticks = []
    for line in (root / "profile-final.log").read_text().splitlines():
        if "WADE_SCENE_TICK " in line:
            ticks.append(
                Tick(*map(int, line.split("WADE_SCENE_TICK ", 1)[1].split(",")))
            )
    if not ticks or any(b.time <= a.time for a, b in zip(ticks, ticks[1:])):
        raise ValueError(f"{root}: missing or unordered Scene ticks")
    return ticks


def exposure(ticks, start, end):
    """Integrate callback age while the Scene holds each snapshot between ticks."""
    if len(ticks) < 2 or not (ticks[0].time <= start < end <= ticks[-1].time):
        raise ValueError("Scene ticks do not bracket the entire interval")
    above = {ms: 0 for ms in AGE_LIMITS_US}
    peak = repeated = total = 0
    longest_hold = 0
    held_since, last_sample = start, None
    for current, following in zip(ticks, ticks[1:]):
        left, right = max(start, current.time), min(end, following.time)
        if right <= left:
            continue
        if current.callback <= 0 or current.callback > left:
            raise ValueError("Missing or future callback on a displayed snapshot")
        total += right - left
        peak = max(peak, right - current.callback)
        for limit in above:
            above[limit] += max(0, right - max(left, current.callback + limit))
        if current.sample == following.sample:
            repeated += 1
        if current.sample != last_sample:
            held_since = left
        longest_hold = max(longest_hold, right - held_since)
        last_sample = current.sample
    if total != end - start:
        raise ValueError("Gap in Scene coverage")
    new_ages = [
        b.time - b.callback
        for a, b in zip(ticks, ticks[1:])
        if start <= b.time < end and b.sample != a.sample
    ]
    return dict(
        above_us={str(k): v for k, v in above.items()},
        peak_held_age_us=peak,
        repeated_tick_intervals=repeated,
        longest_held_snapshot_us=longest_hold,
        fresh_snapshots=len(new_ages),
        fresh_above_150ms=sum(age > 150000 for age in new_ages),
        peak_fresh_age_us=max(new_ages, default=None),
    )


def physical_frame(r):
    return r["frame"] if r["steps"] else r["frame"] + 1


def analyze_pair(rows, ticks, events):
    first, second = events
    start = max(first["armed_us"], first["begin_us"])
    end = start + WINDOW_US
    # Charge each zero-step attempt once, even when the second injection occurs
    # during the first recovery. Only a completion after the second wake can
    # establish recovery from the pair.
    selected = [r for r in rows if start <= r["woke_us"] < end]
    recovery = next(
        (
            r
            for r in selected
            if r["steps"]
            and r["done_us"] >= second["woke_us"]
            and r["done_us"] <= r["deadline_us"]
        ),
        None,
    )
    if recovery is None or recovery["done_us"] > end:
        raise ValueError("Recovery extends outside the analysis interval")
    accepted = {r["done_us"]: r for r in rows if r["steps"]}
    times = [t.time for t in ticks]

    def joined(left, right):
        lower, upper = bisect_right(times, left) - 1, bisect_right(times, right)
        if lower < 0 or upper >= len(ticks):
            raise ValueError("Scene trace ends inside the analysis interval")
        block = ticks[lower : upper + 1]
        for t in block:
            batch = accepted.get(t.sample)
            if (
                not batch
                or t.sample > t.time
                or not t.callback
                or not t.epoch
                or (t.frame, t.callback, t.epoch)
                != (batch["frame"], batch["callback_us"], batch["epoch"])
            ):
                raise ValueError("Displayed snapshot differs from worker trace")
        if any(
            b.frame < a.frame or b.epoch != a.epoch for a, b in zip(block, block[1:])
        ):
            raise ValueError("Scene stepped backwards or changed epoch")
        return block

    block = joined(start, end)
    before = joined(start - WINDOW_US, start)
    # The Scene can miss individual recovered batches. Use the first tick
    # carrying that frame or a later one, not an interpolation of the ticks.
    visible = next(
        (t for t in block if t.frame >= recovery["frame"] and t.time <= end), None
    )
    if not visible:
        raise ValueError("No Scene tick with a recovered worker snapshot")
    injections = []
    for r in events:
        actual = r["woke_us"] - max(r["begin_us"], r["armed_us"])
        if actual < r["injection_us"] - 2000:
            raise ValueError(
                "Timer did not add the requested hold to the ordinary wait"
            )
        injections.append(
            dict(
                frame=physical_frame(r),
                requested_us=r["injection_us"],
                actual_added_wait_us=actual,
                wake_late_us=r["woke_us"] - r["begin_us"],
                inherited_at_arm_us=max(0, r["armed_us"] - r["begin_us"]),
                decision="retain" if r["steps"] else "rebase",
            )
        )
    return dict(
        start_us=start,
        injections=injections,
        rebases=sum(not r["steps"] for r in selected),
        skipped_us=sum(
            r["done_us"] - r["begin_us"] for r in selected if not r["steps"]
        ),
        retained_late_batches=sum(
            1 for r in selected if r["steps"] and r["woke_us"] - r["begin_us"] > 120000
        ),
        missing_steps=sum(r["missing"] for r in selected if r["steps"]),
        peak_finish_debt_us=max(
            0, max(r["done_us"] - r["deadline_us"] for r in selected if r["steps"])
        ),
        recovery_from_start_us=recovery["done_us"] - start,
        recovery_after_second_wake_us=recovery["done_us"] - second["woke_us"],
        recovered_frame=recovery["frame"],
        recovered_scene_frame=visible.frame,
        recovered_scene_from_start_us=visible.time - start,
        scene=exposure(block, start, end),
        preceding_scene=exposure(before, start - WINDOW_US, start),
    )


def assess_run(root, source, policy):
    meta = json.loads((root / "manifest.json").read_text())
    route = json.loads((root / "route.json").read_text())
    expected = [
        "--steps=0",
        "--execution=0",
        "--lookbehind-us=80000",
        "--cluster-trial",
    ]
    if source == "music":
        music = [a for a in meta["command"] if a.startswith("--trial-music=")]
        if len(music) != 1 or not music[0].removeprefix("--trial-music="):
            raise ValueError(f"{root}: unexpected playback fixture")
        expected.extend(music)
    else:
        expected.append("--trial-loopback")
    if policy == "covered":
        expected.append("--covered-catch-up")
    links = route["links"]
    routed = (
        any(
            r["source_pid"] == meta["pid"] and r["target"] == "wade_probe"
            for r in links
        )
        if source == "music"
        else any(
            r["target_pid"] == meta["pid"] and r["source"] == "wade_capture"
            for r in links
        )
        and any(r["source"] == "paplay" and r["target"] == "wade_probe" for r in links)
    )
    if (
        meta["source"] != source
        or sorted(meta["command"][1:]) != sorted(expected)
        or not meta["completed"]
        or not meta["owned_processes_stopped"]
        or meta["monitor_exit_code"] != 0
        or route["pid"] != meta["pid"]
        or not routed
    ):
        raise ValueError(f"{root}: incomplete or mismatched trial")
    log = (root / "profile-final.log").read_text().splitlines()
    reports = [
        json.loads(line.split("WADE_METRICS ", 1)[1])
        for line in log
        if "WADE_METRICS " in line
    ]
    active = [r for r in reports if r["drive_epoch"] and r["drive_source_frame"]]
    if not active or any(
        r["covered_audio_catch_up"] != (policy == "covered") for r in active
    ):
        raise ValueError(f"{root}: active worker did not report the expected policy")
    packets = [
        json.loads(line.split("WADE_AUDIO ", 1)[1])
        for line in log
        if "WADE_AUDIO " in line
    ]
    if (
        not packets
        or len({(r["source"], r["session"], r["epoch"]) for r in packets}) != 1
        or any(
            r["source"] != source or r["resyncs"] or r["invalid_packets"]
            for r in packets
        )
    ):
        raise ValueError(f"{root}: source or epoch interrupted during trial")
    rows, ticks = trial_rows(root), scene_ticks(root)
    timing(rows, policy)  # checks the physical clock and every late decision
    events = [r for r in rows if r["injection_us"]]
    if [(physical_frame(r), r["injection_us"]) for r in events] != [
        p for pair in PAIRS for p in pair
    ]:
        raise ValueError(f"{root}: missing or repeated injection")
    pairs = [analyze_pair(rows, ticks, events[i : i + 2]) for i in (0, 2)]
    binaries = {Path(p).name: digest for p, digest in meta["binary_sha256"].items()}
    if (
        binaries["libwade_fluid.so"]
        != meta["native_build_manifest"]["bridge"]["library_sha256"]
        or meta["binary_sha256"][meta["mapped_solver"]] != binaries["libwade_fluid.so"]
    ):
        raise ValueError("Unexpected solver binary")
    identity = dict(
        binaries=binaries,
        sources=meta["source_sha256"],
        fixture=meta["fixture_sha256"],
        cpus=meta["available_cpus"],
    )
    return dict(
        pairs=pairs,
        trace_sha256=sha(root / "batches.csv"),
        log_sha256=sha(root / "profile-final.log"),
        screenshot_sha256=sha(root / "sustained.png"),
    ), identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    runs = {}
    identity = None
    for source in ("music", "microphone"):
        if not json.loads((args.trial / f"{source}-routes.json").read_text())["closed"]:
            raise ValueError("Audio route cleanup incomplete")
        for repeat in (1, 2):
            for policy in ("reset", "covered"):
                name = f"{source}-{policy}-{repeat}"
                runs[name], measured = assess_run(args.trial / name, source, policy)
                if identity is not None and identity != measured:
                    raise ValueError(
                        "Trials used different builds, fixtures or affinity"
                    )
                identity = measured
    reference = json.loads(
        Path(__file__).with_name("sustained_catchup_reference.json").read_text()
    )
    if identity["fixture"] != reference["fixture_sha256"] or any(
        identity["binaries"][name] != reference["binary_sha256"][name]
        for name in ("libwade_audio.so", "libwade_fluid.so")
    ):
        raise ValueError(
            "Fixture or native libraries differ from the sustained comparison"
        )
    args.output.write_text(
        json.dumps(dict(window_us=WINDOW_US, identity=identity, runs=runs), indent=2)
        + "\n"
    )


if __name__ == "__main__":
    main()
