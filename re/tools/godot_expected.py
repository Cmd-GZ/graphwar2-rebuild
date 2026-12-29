"""Typed exceptions for two Godot 4.7 headless checks. Exit and summary checks stay mandatory."""

from collections import Counter
import re

ANSI = re.compile(r"\x1b\[[0-9;]*m")
FATAL = re.compile(
    r"\bERROR:|^thread .*panicked|CrashHandlerException:|Program crashed with signal"
    r"|^handle_crash:|^FATAL(?: ERROR)?:|^terminate called|^Stack overflow"
)
VIEW = "recovered_view_check.gd"
SIGNAL = "signal_classes_check.gd"
TRACE = "GDScript backtrace (most recent call first):"
PARSE = "_parse_all (res://tools/recovered_view_check.gd:#)"
BIND = (
    "Gd<T>::bind_mut() failed, already bound; T = gw2_rebuild::graphwar_button::GraphwarButton.",
    "Make sure to use `self.base_mut()` instead of `self.to_gd()` when possible.",
    "Details: cannot borrow while accessible mutable borrow exists.",
)


def _expected_views() -> Counter:
    """Signatures are (message, origin, first frame, explicit D-section attachment)."""
    wanted = Counter()

    def parse(line, reason):
        at = f"GDScript::reload (res://tools/recovered/Ad_holder.gd:{line})"
        wanted["SCRIPT ERROR: Parse Error: " + reason, at, PARSE, False] += 1

    for line, symbol in [(4, "AdView"), (49, "LoadAdError")]:
        parse(line, f'Could not find type "{symbol}" in the current scope.')
    for line, symbols in [
        (13, "MobileAds"),
        (27, "AdSize AdPosition AdView"),
        (31, "AdRequest"),
        (47, "AdListener"),
    ]:
        for symbol in symbols.split():
            parse(line, f'Identifier "{symbol}" not declared in the current scope.')
    for line, var in [(31, "ad_request"), (47, "ad_listener")]:
        parse(
            line,
            f'Cannot infer the type of "{var}" variable because the value doesn\'t have a set type.',
        )
    wanted[
        'ERROR: Failed to load script "res://tools/recovered/Ad_holder.gd" with error "Parse error".',
        "load (modules/gdscript/gdscript_resource_format.cpp:#)",
        PARSE,
        False,
    ] += 1

    def frame(file, line, method="_ready"):
        return f"{method} (res://tools/recovered/{file}.gd:{line})"

    def missing(file, line, node, path="/root/GraphwarRootNode", direct=False):
        kind = "absolute path attempted from" if path.startswith("/") else "relative to"
        msg = f'ERROR: Node not found: "{path}" ({kind} "/root/@Control@#/@{node}@#").'
        wanted[msg, "get_node (scene/main/node.cpp:#)", frame(file, line), direct] += 1

    def script(file, line, reason, method="_ready", direct=False):
        origin = frame(file, line, method)
        wanted["SCRIPT ERROR: " + reason, origin, origin, direct] += 1

    def prop(key, base="null instance"):
        return f"Invalid access to property or key '{key}' on a base object of type '{base}'."

    # B sweeps the bare scripts. D attaches AdContainer without a holder, then a bare Control.
    for direct in [False, True]:
        missing(
            "AdContainer",
            7,
            "MarginContainer",
            "/root/GraphwarRootNode/Ad_holder",
            direct,
        )
        script("AdContainer", 8, prop("ad_loaded"), direct=direct)
    script("AdContainer", 8, prop("ad_loaded", "Control"), direct=True)
    for file in ["Android_mediastore_holder", "IOS_album_holder"]:
        missing(file, 8, "Control")
    missing("IAP_IOS", 18, "Node")
    missing("android_iap", 47, "Node")
    log = "Attempt to call function 'log' in base 'null instance' on a null instance."
    script("IAP_IOS", 36, log)
    script("android_iap", 116, log, "run_iapp_billing")
    missing("IAP_holder", 9, "Control", "IAP_Android")
    script("IAP_holder", 9, prop("purchase_confirmed"))
    missing(
        "ExtraOptionsHBox",
        7,
        "HBoxContainer",
        "../../../LeftControls/LeftTopButtonsContainer",
    )
    missing("ShowExtraButtons", 8, "GraphwarButton", "../../../../PlaneContainer")
    script("ExtraOptionsHBox", 8, prop("item_rect_changed"))
    script("ShowExtraButtons", 9, prop("item_rect_changed"))
    for file in ["ExtraOptionPad", "ViewFunctionPad"]:
        script(file, 4, "Cannot call method 'get_node' on a null value.")
    for line in (6, 7, 8):
        wanted[
            'ERROR: Parameter "child" is null.',
            "set_tab_title (scene/gui/tab_container.cpp:#)",
            frame("PlayerTabContainer", line),
            False,
        ] += 1
    return wanted


def _view_record(lines, i):
    # Only engine-generated IDs, engine source lines and harness lines may move.
    def norm(text):
        return re.sub(r"(\.cpp|/recovered_view_check\.gd):[1-9]\d*\)$", r"\1:#)", text)

    msg, at, trace, frame, follow, caller = (lines[i : i + 6] + [""] * 6)[:6]
    if trace != TRACE or not at.startswith("at: ") or not frame.startswith("[0] "):
        raise ValueError(f"incomplete Godot diagnostic: {msg}")
    msg = re.sub(r"(?<=@)[1-9]\d*(?=[/\"])", "#", msg)
    direct = (
        norm(follow) == "[1] _attach (res://tools/recovered_view_check.gd:#)"
        and norm(caller)
        == "[2] _check_ad_container (res://tools/recovered_view_check.gd:#)"
    )
    return msg, norm(at[4:]), norm(frame[4:]), direct


def _signal_error(lines, indices):
    if len(indices) != 1:
        raise ValueError(
            f"expected one GraphwarButton reentrancy error, found {len(indices)}"
        )
    i = indices[0]
    marker = "reentrancy_probe() = panic: " + BIND[0]
    probes = [j for j, s in enumerate(lines) if s.startswith("reentrancy_probe() = ")]
    if len(probes) != 1 or lines[probes[0] : probes[0] + 3] != [marker, *BIND[1:]]:
        raise ValueError("missing or mismatched caught reentrancy panic")
    block = [s.replace("\\", "/") for s in lines[i : i + 8]]
    if not (
        len(block) == 8
        and re.fullmatch(
            r"ERROR: \[panic (?:.+/)?godot-core/src/storage/mod\.rs:[1-9]\d*\]",
            block[0],
        )
        and block[1:5] == [*BIND, "in GraphwarButton::reentrancy_probe()"]
        and re.fullmatch(
            r"at: godot_core::private::set_gdext_hook::\{\{closure\}\} "
            r"\((?:.+/)?godot-core/src/private\.rs:[1-9]\d*\)",
            block[5],
        )
        and block[6] == TRACE
        and re.fullmatch(
            r"\[0\] _check_button \(res://tools/signal_classes_check\.gd:[1-9]\d*\)",
            block[7],
        )
    ):
        raise ValueError("unexpected reentrancy error or caller")


def verify_godot_diagnostics(name: str, log: str) -> None:
    """Validate the merged stdout and stderr. Use an unprivileged name for import and selftest."""
    lines = [s.strip() for s in ANSI.sub("", log).splitlines()]
    errors = [i for i, line in enumerate(lines) if FATAL.search(line)]
    if name == SIGNAL:
        _signal_error(lines, errors)
    elif name == VIEW:
        wanted = _expected_views()
        got = Counter(_view_record(lines, i) for i in errors)
        if got != wanted:
            raise ValueError(
                f"view diagnostics: extra={list((got - wanted).items())[:2]} "
                f"missing={list((wanted - got).items())[:2]}"
            )
    elif errors:
        raise ValueError(f"unexpected Godot diagnostic: {lines[errors[0]][:200]}")


def verify_import(log: str) -> None:
    """The editor must scan the staged project and initialize the extension."""
    verify_godot_diagnostics("import", log)
    plain = ANSI.sub("", log)
    init = re.search(r"^Initialize godot-rust \(([^)\r\n]+)\)", plain, re.M)
    if not init or not init[1].strip():
        raise ValueError("missing GDExtension initialization")
    if not re.search(r"^\[\s*DONE\s*\]\s+first_scan_filesystem\s*$", plain, re.M):
        raise ValueError("missing editor scan")
