#!/usr/bin/env python3
"""Verify one Godot impl regrouping before macro expansion, using rustc as parser only."""

from collections import Counter
import argparse
import difflib
import os
from pathlib import Path
import re
import subprocess

GD = '#[cfg(feature = "gdext-bindings")]\n'
DIAG = '#[cfg(not(feature = "player-build"))]\n'
BOTH = '#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]\n'
API = GD + "#[godot_api]\n"
JOIN = '#[cfg_attr(feature = "gdext-bindings", godot_api)]\n'
FILES = ("root_node", "setup_control", "button")


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def parse(rustc, text, owner):
    """Keep each occurrence in source order, including semicolon-only #[signal] declarations."""
    tree = subprocess.check_output(
        [
            rustc,
            "--edition=2021",
            "--crate-type=lib",
            "--crate-name=proof",
            "-Zunpretty=ast-tree",
            "-",
        ],
        input=text,
        text=True,
        env=dict(os.environ, RUSTC_BOOTSTRAP="1"),
    )
    lines = text.splitlines(True)
    blocks = []

    def span(item, depth):
        match = re.search(rf"(?m)^ {{{depth}}}span: <anon>:(\d+):\d+: (\d+):", item)
        require(match, "unrecognized rustc AST item span")
        attr = re.search(rf"(?m)^ {{{depth + 8}}}span: <anon>:(\d+):", item[: match.start()])
        return int((attr or match)[1]) - 1, int(match[1]) - 1, int(match[2])

    for item in re.split(r"(?m)^ {8}Item \{\n", tree)[1:]:
        first, head, end = span(item, 12)
        if lines[head] != f"impl {owner} {{\n":
            continue
        members = []
        for child in re.split(r"(?m)^ {24}Item \{\n", item)[1:]:
            start, decl, stop = span(child, 28)
            name = re.search(r"\bfn (\w+)", lines[decl])
            require(name and head < start <= decl < stop < end, f"bad member at {decl + 1}")
            members.append((name[1], "".join(lines[start:stop])))
        attrs = "".join(lines[first:head])
        raw = "".join(lines[first:end])
        rendered = attrs + lines[head] + "\n".join(s for _, s in members) + "}\n"
        require(raw == rendered, f"unaccounted source in {owner} at {head + 1}")
        blocks.append((attrs, members))
    require(len(blocks) == lines.count(f"impl {owner} {{\n") > 0, "incomplete impl parse")
    return blocks


def expected(text, owner, blocks):
    """Only build the allowed byte sequence. Never index methods by name."""

    def take(i, header, names):
        actual, members = blocks[i]
        require(
            actual == header and [n for n, _ in members] == names.split(),
            f"unexpected baseline {owner} impl {i}",
        )
        return [s for _, s in members]

    def group(attrs, methods):
        return attrs + f"impl {owner} {{\n" + "\n".join(methods) + "}\n"

    def edit(old, new):
        nonlocal text
        require(text.count(old) == 1, "ambiguous move")
        text = text.replace(old, new)

    gate = "    " + GD
    if owner == "GraphwarRootNode":
        require(len(blocks) == 8 and blocks[3][0] == GD, "root donor")
        (button,) = [s for n, s in blocks[3][1] if n == "process_button_pressed"]
        level, check = take(4, "", "completed_level check_save_level")
        calls = take(
            5,
            API,
            "request_permissions_result log purchase_confirmed purchase_pending purchase_denied",
        )
        args = take(7, "", "user_args print_help_and_exit_if_requested")
        require(check.startswith(gate), "ungated check_save_level")
        edit(button + "\n", "")
        edit(group("", args) + "\n", "")
        target = [gate + button, check] + [gate + calls[i] for i in (0, 2, 3, 4, 1)] + args
        edit(
            group("", [level, check]) + "\n" + group(API, calls),
            group("", [level]) + "\n" + group(JOIN, target),
        )
    elif owner == "GraphwarSetupControl":
        helpers = take(
            0,
            GD,
            "update_name update_rank update_soldiers connect_entry_buttons remove_old_players clear_state",
        )
        leader = take(1, "", "is_leader_local")
        api = take(
            2,
            API,
            "options_changed start_requested exit_requested chat_message "
            "on_visibility_change enable_play_chat_button on_text_change force_title_update on_chat_submitted",
        )
        target = [gate + s for s in helpers] + leader
        for signal in api[:4]:
            require(signal.count("    " + DIAG + "    #[signal]") == 1, "signal gate")
            target.append(signal.replace(DIAG, BOTH, 1))
        for i in (5, 6, 4, 7, 8):
            doc, body = api[i].split("\n", 1)
            require(
                doc.startswith("    ///") and body.startswith(("    #[func]", "    pub fn")),
                "setup gate",
            )
            target.append(doc + "\n" + gate + body)
        edit("\n".join([group(GD, helpers), group("", leader), group(API, api)]), group(JOIN, target))
    else:
        funcs = take(1, API, "long_press_finished input_selected button_down pressed button_up")
        edit(group(API, funcs), group(API, [funcs[i] for i in (0, 1, 3, 4, 2)]))
    return text


def projection(stem, blocks, gd, player):
    """Compare effective outer cfg on the affected groups, not cfg inside bodies."""
    enabled = {GD: gd, DIAG: not player, BOTH: gd and not player}
    result = Counter()
    for i, (header, items) in enumerate(blocks):
        if stem == "root_node" and i not in (3, 4, 5, 7) or stem == "button" and i != 1:
            continue
        require(header in ("", GD, API, JOIN), "unknown impl attributes")
        for name, src in items:
            if stem == "root_node" and i == 3 and name != "process_button_pressed":
                continue
            guards = [GD] if header in (GD, API) else []
            lines = src.splitlines(True)
            for line in lines.copy():
                if not line.startswith(("    #", "    ///")):
                    break
                if line.startswith("    #[cfg"):
                    guards.append(line[4:])
                    lines.remove(line)
            require(all(g in enabled for g in guards), "unknown member gate")
            if all(enabled[g] for g in guards):
                marked = any(line.startswith(("    #[func", "    #[signal]")) for line in lines)
                require(not marked or gd and header in (API, JOIN), "misplaced Godot annotation")
                result["".join(lines)] += 1
    return result


def verify(rustc, base, candidate, stem):
    owner = "Graphwar" + stem.title().replace("_", "")
    before = parse(rustc, base, owner)
    after = parse(rustc, candidate, owner)
    allowed = expected(base, owner, before)
    active = []
    for gd, player in ((False, False), (False, True), (True, False), (True, True)):
        profile = projection(stem, before, gd, player)
        require(profile == projection(stem, after, gd, player), f"method drift {gd=} {player=}")
        active.append(sum(profile.values()))
    if candidate != allowed:
        diff = difflib.unified_diff(
            allowed.splitlines(), candidate.splitlines(), "allowed", "actual", n=1
        )
        raise ValueError("\n".join(diff)[:700])
    counts = [sum(len(m) for _, m in groups) for groups in (before, after)]
    require(counts[0] == counts[1], "changed member count")
    return f"{owner} impls {len(before)} -> {len(after)}, {counts[0]} inherent members, scoped active {active}"


def replace(text, old, new):
    require(text.count(old) == 1, f"bad test anchor {old!r}")
    return text.replace(old, new)


def negative(args):
    def pair(stem):
        return [
            (d / f"graphwar_{stem}.rs").read_bytes().decode() for d in (args.base, args.candidate)
        ]

    def reject(label, stem, base, edited, reason="method drift"):
        try:
            verify(args.rustc, base, edited, stem)
        except ValueError as e:
            require(str(e).startswith(reason), f"{label} unexpected error {e}")
            print("rejected", label)
        else:
            raise RuntimeError(f"{label} was accepted")

    root, joined = pair("root_node")
    setup, merged = pair("setup_control")
    button, ordered = pair("button")
    reject(
        "method body",
        "button",
        button,
        ordered.replace("animation.bind_mut().stop()", "animation.bind_mut().start()"),
    )
    reject("registration argument", "root_node", root, replace(joined, "#[func(gd_self)]", "#[func]"))
    reject(
        "cli gated",
        "root_node",
        root,
        replace(joined, "    pub fn user_args(", "    " + GD + "    pub fn user_args("),
    )
    reject(
        "macro dropped", "root_node", root, replace(joined, JOIN, ""), "misplaced Godot annotation"
    )
    reject("signal in player", "setup_control", setup, merged.replace(BOTH, GD, 1))
    reject(
        "signal lost",
        "button",
        button,
        replace(
            ordered,
            "    #[signal]\n    fn input_selected(text: GString);",
            "    fn input_selected(text: GString);",
        ),
    )
    reject("old order", "button", button, button, "--- allowed")
    reject(
        "other impl",
        "button",
        button,
        replace(ordered, "fn ready(", "fn ready_changed("),
        "--- allowed",
    )

    # A map keyed only by the name would overwrite the first occurrence.
    anchor = "    pub fn set_input_text_native"
    pair_src = (
        "    #[cfg(test)]\n    fn same() -> i32 { 1 }\n\n"
        "    #[cfg(not(test))]\n    fn same() -> i32 { 2 }\n\n"
    )
    a, b = (replace(t, anchor, pair_src + anchor) for t in (button, ordered))
    verify(args.rustc, a, b, "button")
    print("accepted cfg-disjoint pair")
    reject(
        "first of two same-name methods",
        "button",
        a,
        replace(b, "i32 { 1 }", "i32 { 3 }"),
        "--- allowed",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="baseline src directory")
    parser.add_argument("candidate", type=Path, help="candidate src directory")
    parser.add_argument("--rustc", default="rustc")
    parser.add_argument("--negative", action="store_true", help="run cfg, order and content controls")
    args = parser.parse_args()
    for stem in FILES:
        path = f"graphwar_{stem}.rs"
        texts = [(root / path).read_bytes().decode() for root in (args.base, args.candidate)]
        print(verify(args.rustc, *texts, stem))
    if args.negative:
        negative(args)


if __name__ == "__main__":
    main()
