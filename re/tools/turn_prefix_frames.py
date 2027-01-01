"""Compare the function row at each endgame delivery boundary.

This checks a hypothesis about the displayed text. Use frame_diff separately for
whole-frame acceptance. The reference frames must be read visually to assign text.
"""

import json
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

import numpy as np

from frame_capture import FIXTURES
from frame_diff import checked_frames, check_capture, read_run
from frame_flow import capture_mode, server_receipt, validate_flow
from match_serve import ENDGAME_SHA, TURN_PREFIXES, load_fixture

FINAL = "endgame_popup"
PLAY = "match_play"
# Each row is compared with a real first frame. Omit only the indicated caret
# column range from the text diagnostic. All remaining RGB samples must agree.
COLUMNS = {4: 821, 6: 841, 7: 821, 10: 1002}
EXPECTED = {4: 4, 5: 4, 6: 6, 7: 7, 8: 7, 9: 7, 10: 10, 11: 10}
# Original Linux 2.0.60, 1920x1160. See 16-client §121. Do not learn a
# new label from both clients making the same mistake on a later run.
REFERENCE = {
    4: "bdf82829a2fe7f966c3e83430106c7324bb203ee92ed913bff0a04e8ae932af4",
    6: "20af7e02cb51e5467e38352b09567d5dde160b45b58c47426b77409eac3661ba",
    7: "048d3b3e90411983a2f38f063e9eac64b30c4362a6fd4bfe0003284671030777",
    10: "9b9cc449aa3f096b1b254104261ee5f1bd6eaff8577f9a81fda6a2a8aba41130",
}
SIDES = ("original", "ours")


FORMULAS = {4: "x+2sin(20x)", 6: "x+2sin(0x)", 7: "x+2sin(10x)", 10: None}


def read_updates(rows):
    # The room pumps reads after phase_done. Its timestamps are not send times.
    phases = []
    updates = []
    closed = ticks = 0
    for row in rows:
        kind = row["type"]
        if closed:
            raise ValueError("records after connection close")
        if kind == "phase_done":
            phases.append(row["phase"])
        elif kind == "peer_closed":
            closed += 1
        elif kind == "recv":
            name = row.get("name")
            if not isinstance(name, str) or name == "<unparsed>":
                raise ValueError("incomplete loopback record")
            if name == "FunctionFireRequest":
                raise ValueError("unexpected manual fire")
            if name == "TickRequest" and len(phases) == 3:
                ticks += 1
            if name == "FunctionUpdateRequest":
                data = row.get("body")
                if (
                    not isinstance(data, dict)
                    or set(data) != {"player_id", "function"}
                    or type(data["player_id"]) is not int
                    or data["player_id"] != 229
                    or not isinstance(data["function"], str)
                ):
                    raise ValueError("invalid player or update")
                updates.append((len(phases), data["function"]))
    if (
        phases != ["match_ready", "match_play", "endgame_popup"]
        or not ticks
        or closed != 1
        or updates[:1] != [(1, "")]
    ):
        raise ValueError("missing initial empty update, phase or observation tail")
    if len(updates) == 1:
        return None
    if len(updates) != 2 or updates[1][0] != 3:
        raise ValueError("unexpected client update order")
    return updates[1][1]


def require(value, message):
    if not value:
        raise ValueError(message)


def check_events(folder, manifest):
    _, phases, digest = load_fixture(Path(FIXTURES) / "frame_endgame_events.txt")
    require(digest == ENDGAME_SHA, "endgame reference changed")
    receipt = server_receipt(folder, manifest, [FINAL])
    require(receipt["fixture"] == ENDGAME_SHA, "capture fixture changed")
    expected = []
    for name, events in phases:
        h = sha256()
        for p in events:
            h.update(len(p).to_bytes(4, "big"))
            h.update(p)
        expected.append({"phase": name, "frames": len(events), "sha256": h.hexdigest()})
    require(receipt["sent"] == expected, "recorded events differ from fixture")
    return receipt["turn_prefix"]


def sample(directory, side):
    folder = directory / side
    manifest, screens = read_run(folder, side)
    require(manifest["flow"] == "endgame", "expected the endgame flow")
    check_capture(manifest, side)
    timing = validate_flow(manifest, screens)
    require(timing["time_status"] == "monotonic", "timing not measured")
    require(
        capture_mode(manifest, screens) == {"mode": "free"},
        "expected a free-running capture",
    )
    conditions = {
        k: manifest[k]
        for k in ("renderer", "msaa_2d_unsupported", "game_args", "settle_boot_s")
    }
    conditions["endgame_wait"] = timing["endgame_wait"]
    n = check_events(folder, manifest)
    rows = {}
    for screen in screens:
        images = checked_frames(folder, manifest, screen)
        if screen in (PLAY, FINAL):
            rows[screen] = [im[1066:1156, 290:1920].copy() for im in images]
    with (folder / "serve.jsonl").open(encoding="utf-8") as log:
        update = read_updates(map(json.loads, log))
    return n, conditions, rows, update


def row_digest(row, label):
    rgb = row.astype(np.uint8, copy=True)
    x = COLUMNS[label] - 290
    rgb[:, x : x + 3] = 0
    return sha256(rgb.tobytes()).hexdigest()


def matches(row, anchors):
    result = []
    for label, anchor in anchors.items():
        x = COLUMNS[label] - 290
        if np.array_equal(row[:, :x], anchor[:, :x]) and np.array_equal(
            row[:, x + 3 :], anchor[:, x + 3 :]
        ):
            result.append(label)
    return result


def check(directories, natural):
    runs = {}
    controls = []
    baseline = None
    for controlled, items in ((True, directories), (False, natural)):
        for folder in items:
            sides = {}
            for side in SIDES:
                n, conditions, rows, update = sample(folder, side)
                if baseline is None:
                    baseline = conditions
                require(conditions == baseline, "mixed display or timing conditions")
                sides[side] = (n, rows, update)
            require(all(pair[0] == n for pair in sides.values()), "mixed turn prefixes")
            if controlled:
                require(
                    n in TURN_PREFIXES and n not in runs,
                    f"invalid or duplicate prefix {n}",
                )
                runs[n] = sides
            else:
                require(n is None, "expected natural timing")
                controls.append(sides)
    require(
        set(runs) == set(TURN_PREFIXES),
        "one capture pair required for each prefix 4..11",
    )
    anchors = {n: runs[n]["original"][1][FINAL][0] for n in COLUMNS}
    for label, row in anchors.items():
        require(matches(row, anchors) == [label], "reference rows not distinct")
        digest = row_digest(row, label)
        print("reference", label, "masked RGB", digest)
        require(
            digest == REFERENCE[label],
            f"reference {label} changed, inspect the original frame",
        )

    ok = True
    for n, sides in [*sorted(runs.items()), *[(None, s) for s in controls]]:
        for side, (_, rows, update) in sides.items():
            before = [matches(row, anchors) for row in rows[PLAY]]
            after = [matches(row, anchors) for row in rows[FINAL]]
            print(
                n or "natural",
                side,
                "before",
                before,
                "after",
                after,
                "update",
                repr(update),
            )
            if n is not None:
                expected = EXPECTED[n]
                ok &= (
                    before == [[10]] * 3
                    and after == [[expected]] * 3
                    and update == FORMULAS[expected]
                )
    return ok


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pair",
        type=Path,
        action="append",
        required=True,
        help="one directory containing original/ and ours/ per --turn-prefix",
    )
    parser.add_argument(
        "--natural",
        type=Path,
        action="append",
        default=[],
        help="optional unsplit control, reported independently",
    )
    args = parser.parse_args()
    try:
        ok = check(args.pair, args.natural)
    except (ValueError, OSError, KeyError, SyntaxError) as error:
        parser.error(str(error))
    print(
        "Function row and updates only. Check the four original anchors and score full frames separately."
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
