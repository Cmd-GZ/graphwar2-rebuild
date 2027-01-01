"""Validate capture actions and frame order. Never open recorded paths."""

import hashlib
import json
from pathlib import Path


def _seconds(value):
    return type(value) in (int, float) and 0 <= value < float("inf")


def _trigger_file(manifest, index):
    match = manifest.get("match")
    if not isinstance(match, dict):
        raise ValueError("missing trigger metadata")
    first = match.get("trigger_file")
    paths = match.get("trigger_files", [first])
    if (
        not isinstance(paths, list)
        or len(paths) <= index
        or paths[0] != first
        or not isinstance(paths[index], str)
        or Path(paths[index]).name != f"phase{index + 2}.trigger"
    ):
        raise ValueError(f"inconsistent trigger for phase {index + 2}")
    if "out" in manifest:
        base = manifest["out"]
        if not isinstance(base, str) or Path(paths[index]).parent != Path(base):
            raise ValueError(f"wrong output for trigger {index + 2}")
    return paths[index]


def validate_flow(manifest, screens):
    """Check both recorded order and the steps needed to reach the selected screens."""
    import frame_capture as capture

    side, flow = manifest.get("side"), manifest.get("flow")
    if side not in ("original", "ours"):
        raise ValueError("unknown capture side")
    try:
        plan = capture.steps_for(
            flow, side, obstacle_replay="obstacle_replay_sha256" in manifest
        )
    except SystemExit as exc:
        raise ValueError(str(exc)) from exc
    names = [name for name, _ in plan]
    if (
        not screens
        or not all(s in names for s in screens)
        or len(set(screens)) != len(screens)
    ):
        raise ValueError(f"{side}: invalid selection")
    end = max(names.index(s) for s in screens)
    required = [(name, step) for name, steps in plan[: end + 1] for step in steps]
    steps = manifest.get("steps")
    if not isinstance(steps, list) or len(steps) < len(required):
        raise ValueError(f"{side}: incomplete step log")

    wait = None
    delays = dict.fromkeys(names, 0.0)
    for pos, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValueError(f"{side}: invalid step {pos}")
        if pos >= len(required):
            if step.get("screen") not in names[end + 1 :]:
                raise ValueError(f"{side}: unexpected step {pos}")
            continue
        screen, (kind, *args) = required[pos]
        expected = dict(screen=screen, action=kind)
        if kind in ("click", "hold"):
            expected.update(xy=list(args[0]), settle_s=args[-1])
            if kind == "hold":
                expected["hold_s"] = args[1]
        elif kind in ("type", "key"):
            expected["text" if kind == "type" else "key"] = args[0]
        elif kind == "trigger":
            expected["file"] = _trigger_file(manifest, args[0] or 0)
        elif kind == "wait":
            if flow == "endgame" and screen == "endgame_popup":
                # --endgame-wait is recorded only in the step. Pair it across runs.
                wait = step.get("seconds")
                if not _seconds(wait):
                    raise ValueError(f"{side}: invalid endgame wait")
                expected["seconds"] = wait
            else:
                expected["seconds"] = args[0]
        else:
            raise ValueError(f"{side}: undefined step {kind}")
        if (
            step != expected
            or any(type(step[k]) is bool for k in step)
            or any(type(v) is not int for v in step.get("xy", []))
        ):
            raise ValueError(f"{side}: step {pos} does not match {screen}/{kind}")

        # Sum only explicit sleeps. Rendering and image import can take longer.
        delays[screen] += sum(step.get(k, 0) for k in ("settle_s", "hold_s", "seconds"))

    frames = manifest.get("frames")
    if not isinstance(frames, list):
        raise ValueError(f"{side}: missing frame log")
    previous, seen, times = -1, [], []
    for frame in frames:
        if not isinstance(frame, dict) or frame.get("screen") not in names:
            raise ValueError(f"{side}: unknown frame group")
        screen = frame["screen"]
        rank = names.index(screen)
        if rank < previous:
            raise ValueError(f"{side}: frame groups out of order")
        previous = rank
        if screen not in screens:
            continue
        index, when = frame.get("index"), frame.get("t_rel_s")
        if type(index) is not int or not _seconds(when):
            raise ValueError(f"{side}: invalid frame number or time for {screen}")
        seen.append((screen, index))
        times.append(when)
    if seen != [(s, i) for s in names if s in screens for i in (1, 2, 3)]:
        raise ValueError(f"{side}: missing, duplicate or reordered frames")

    # Earlier captures never initialized _t0. Signed zeros supply no timing evidence.
    if "frame_clock" not in manifest and all(
        _seconds(row.get("t_rel_s")) and row["t_rel_s"] == 0 for row in frames
    ):
        return dict(time_status="legacy_unmeasured", endgame_wait=wait)
    if "frame_clock" in manifest and manifest["frame_clock"] != "monotonic":
        raise ValueError(f"{side}: unknown frame clock")
    clock = manifest.get("frame_clock", "legacy")
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError(f"{side}: non-increasing frame times")
    first = manifest.get("settle_boot_s", 0)
    if not _seconds(first):
        raise ValueError(f"{side}: invalid startup delay")
    # Compare elapsed times, so slow startup cannot hide a short later gap.
    minimum = {}
    for screen in names[: end + 1]:
        first += delays[screen]
        for i in range(capture.FRAMES_PER_SCREEN):
            minimum[screen, i + 1] = first + i * capture.FRAME_GAP_S
        first += (capture.FRAMES_PER_SCREEN - 1) * capture.FRAME_GAP_S
    before = required_before = 0
    for key, elapsed in zip(seen, times):
        earliest = minimum[key]
        if elapsed - before + 1e-6 < earliest - required_before:
            raise ValueError(f"{side}: insufficient wait for {key}")
        before, required_before = elapsed, earliest
    return dict(time_status=clock, endgame_wait=wait)


def capture_mode(manifest, screens):
    """Same stop plan can prescribe different probes. Do not infer tick equality."""
    import frame_capture as capture

    if not any(k in manifest for k in ("stop_agent", "stop_plan", "stops")):
        return {"mode": "free"}
    agent, plan, rows = (manifest.get(k) for k in ("stop_agent", "stop_plan", "stops"))
    if (
        not isinstance(agent, dict)
        or type(agent.get("observe")) is not bool
        or not isinstance(rows, list)
        or not all(isinstance(r, dict) for r in rows)
    ):
        raise ValueError("incomplete frame mode")
    observed = agent["observe"]
    mode = {"mode": "observe" if observed else "plan"}
    if not observed:
        if not isinstance(plan, dict):
            raise ValueError("no stop plan")
        mode.update(sha256=plan.get("sha256"), freeze_tick=plan.get("freeze_tick"))
        digest, tick = mode["sha256"], mode["freeze_tick"]
        if (
            (
                digest is not None
                and (
                    not isinstance(digest, str)
                    or len(digest) != 64
                    or not set(digest) <= set("0123456789abcdef")
                )
            )
            or (tick is not None and not _seconds(tick))
            or (digest is None and tick is None)
        ):
            raise ValueError("missing stop plan identity")
    for screen in screens:
        versions = [row for row in rows if row.get("screen") == screen]
        if len(versions) != 1:
            raise ValueError(f"{screen}: incomplete stop record")
        row = versions[0]
        kind = row.get("stop_kind")
        if observed:
            if kind != "observe":
                raise ValueError(f"{screen}: inconsistent observation")
        elif kind != "none" and (
            kind not in capture.STOP_KINDS or row.get("stop_frozen") is not True
        ):
            raise ValueError(f"{screen}: stop not confirmed")
    return mode


def server_receipt(directory, manifest, screens):
    """Compare the fixture phases sent on each side, not dynamic tick replies."""
    import frame_capture as capture

    flow, side = manifest["flow"], manifest["side"]
    if flow not in capture.MATCH_FLOWS:
        return None
    info = manifest.get("match")
    digest = info.get("fixture_sha256") if isinstance(info, dict) else None
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or not set(digest) <= set("0123456789abcdef")
    ):
        raise ValueError(f"{side}: missing fixture digest")
    with (Path(directory) / "serve.jsonl").open(encoding="utf-8") as src:
        rows = [json.loads(line) for line in src]
    if not rows or any(
        not isinstance(r, dict) or not isinstance(r.get("type"), str) for r in rows
    ):
        raise ValueError(f"{side}: malformed local server record")
    config = rows[0]
    if (
        config["type"] != "config"
        or config.get("side") != side
        or config.get("fixture_sha256") != digest
        or sum(r["type"] == "config" for r in rows) != 1
        or not any(r["type"] == "listening" for r in rows)
    ):
        raise ValueError(f"{side}: server configuration mismatch")

    from match_serve import ENDGAME_SHA, TURN_PREFIXES, TURN_PAUSE

    prefix = info.get("turn_prefix")
    if prefix is not None and (
        flow != "endgame"
        or digest != ENDGAME_SHA
        or type(prefix) is not int
        or prefix not in TURN_PREFIXES
    ):
        raise ValueError(f"{side}: invalid turn prefix")
    if prefix is None and any(r["type"] == "turn_prefix" for r in rows):
        raise ValueError(f"{side}: undeclared turn prefix")

    # These three flows need the room advertisement, not a joined session.
    if flow in ("setup", "connect", "lobby"):
        return {"fixture": digest, "sent": []}
    phases = config.get("phases")
    if not isinstance(phases, list) or not phases:
        raise ValueError(f"{side}: missing phases")
    if flow == "matchpop":
        needed = ["match_ready"]
    else:
        names = [name for name, _ in capture.steps_for(flow, side)]
        needed = names[: 1 + max(names.index(s) for s in screens)]
    if len(phases) < len(needed):
        raise ValueError(f"{side}: too few scripted phases")

    events = iter(
        r
        for r in rows
        if r["type"]
        in (
            "turn_prefix",
            "phase_begin",
            "phase_done",
            "accepted",
            "trigger_seen",
            "auto_phase",
            "auto_phase2",
        )
        or (r["type"] == "send" and "index" in r)
    )

    def expect(kind, **fields):
        row = next(events, None)
        if (
            not row
            or row["type"] != kind
            or any(
                type(row.get(k)) is not type(v) or row[k] != v
                for k, v in fields.items()
            )
        ):
            raise ValueError(f"{side}: expected {kind} {fields}")
        return row

    expect("accepted")
    sent = []
    for pos, name in enumerate(needed):
        if pos:
            expect("trigger_seen")
        phase = phases[pos]
        count = phase.get("frames") if isinstance(phase, dict) else None
        if type(count) is not int or count <= 0 or phase.get("name") != name:
            raise ValueError(f"{side}: invalid fixture phase {pos + 1}")
        expect("phase_begin", phase=name, frames=count)
        batch = prefix if name == "endgame_popup" else None
        if batch is not None:
            marker = expect("turn_prefix", count=batch)
            if count != 20:
                raise ValueError(f"{side}: unexpected endgame event count")
            wire = hashlib.sha256()
        h = hashlib.sha256()
        for i in range(1, count + 1):
            row = expect("send", phase=name, index=i)
            payload = row.get("payload")
            if (
                not isinstance(payload, str)
                or not payload
                or type(row.get("bytes")) is not int
                or row["bytes"] > 65537
                or row["bytes"] != 2 + len(payload.encode())
            ):
                raise ValueError(f"{side}: missing payload in {name}")
            if batch is not None and i <= batch:
                wire.update(len(payload.encode()).to_bytes(2, "big"))
                wire.update(payload.encode())
                if i == batch:
                    last = row.get("t")
                    if marker.get("sha256") != wire.hexdigest() or not _seconds(last):
                        raise ValueError(f"{side}: invalid turn batch")
            if batch is not None and i == batch + 1:
                # Server timestamps are rounded to milliseconds.
                if not _seconds(row.get("t")) or row["t"] - last + 0.001 < TURN_PAUSE:
                    raise ValueError(f"{side}: turn pause too short")
            h.update(len(payload.encode()).to_bytes(4, "big"))
            h.update(payload.encode())
        expect("phase_done", phase=name)
        sent.append({"phase": name, "frames": count, "sha256": h.hexdigest()})
    if needed[-1] == "endgame_popup" and next(events, None) is not None:
        raise ValueError(f"{side}: extra records after endgame")
    return {"fixture": digest, "sent": sent, "turn_prefix": prefix}
