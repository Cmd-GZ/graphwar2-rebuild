"""Account for the independent symbols retained in three player grid builds."""

import argparse
from pathlib import Path

import impl_groups as groups
from itch_reference import require
import player_type_arguments as types

ROLES = ("baseline", "owner", "candidate")
OMITTED = {
    "baseline": set(),
    "owner": {
        (
            "function_history_recorder",
            "FunctionHistoryRecorder",
            "handle_function_fire_event",
        ),
    },
    "candidate": {
        (
            "graphwar_tick_handler",
            "GraphwarTickHandler",
            "handle_connected_to_server_event",
        ),
        *(
            ("function_drawer", "FunctionDrawer", key)
            for key in (
                "draw",
                "remove_function",
                "update_function",
                "update_function_fade",
                "update_transform",
            )
        ),
    },
}


def verify(groups_by_build, ref, paths_by_build, keys):
    """Bind the marks and types separately. A missing symbol has no ordinal vote."""
    x, a = (ref["m60", arch] for arch in groups.ARCHS)
    before, _, _ = groups_by_build
    common = before.keys() & x.keys() & a.keys()
    first = paths_by_build[0]
    wanted = {
        k: v
        for k, v in types.observed_arguments().items()
        if k[1] not in (types.GRID, "EffectData")
    }
    retained = set(common)
    for role, markers, paths in zip(
        ROLES, groups_by_build, paths_by_build, strict=True
    ):
        entered = markers.keys() & x.keys() & a.keys()
        same = {k for k in entered if markers[k][0] == x[k][0] == a[k][0]}
        lost = OMITTED[role]
        require(entered == common - lost and lost <= common, (role, common ^ entered))
        require(
            all(before[k][0] == markers[k][0] for k in entered),
            (role, "changed marker on retained path"),
        )
        require((len(same), len(entered)) == (305 - len(lost), 329 - len(lost)), role)
        retained &= entered
        stats, typed = types.compare(keys, paths)
        require(stats["direct", "missing"] == 17 + len(lost) and typed == wanted, stats)
        delta = {k for k in keys if first.get(k) != paths.get(k)}
        require(delta == {(*k, "") for k in lost}, (role, delta))
        require(all(not paths.get(k) for k in delta), (role, "ambiguous spelling"))
        print(role, len(same), "/", len(entered), "no independent match", sorted(lost))
    matches = sum(before[k][0] == x[k][0] == a[k][0] for k in retained)
    require((matches, len(retained)) == (298, 322), "common set")
    print(
        "Common strict markers",
        matches,
        "/",
        len(retained),
        "same",
        len(wanted),
        "explicit arguments",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--linux96v0", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    players = [args.linux96v0 / f"{role}.so" for role in ROLES]
    verify(
        list(map(groups.player, players)),
        groups.reference(),
        list(map(types.symbols, players)),
        types.plain_keys(types.ms.images()),
    )


if __name__ == "__main__":
    main()
