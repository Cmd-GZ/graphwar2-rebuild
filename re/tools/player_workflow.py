"""Derive the standalone workflow without altering the shared matrix or SDK setup."""

import re


RESEARCH = (
    "Check test accounting and binary validation",
    "Check the pinned Godot bindings and Cargo source selection",
    "Check synthetic Android package and library inputs",
    "Measure the system math calls used by the two Mac libraries",
    "Public regression tests and checked-in fixtures",
)
PLAYER = "Build and load a clean player library without re/"
COMMANDS = (
    "player ${{ matrix.target }}",
    "smoke ${{ matrix.target }}",
    "player aarch64-apple-ios",
)


def standalone(source: str) -> str:
    """Keep the matrix and all player conditions unchanged. Fail on drift."""
    start = "      - name: " + RESEARCH[0] + "\n"
    stop = "      - name: " + PLAYER + "\n"
    if source.count(start) != 1 or source.count(stop) != 1:
        raise ValueError("review the native workflow boundaries")
    begin, end = source.index(start), source.index(stop)
    block = source[begin:end]
    names = tuple(re.findall(r"^      - (.+)$", block, re.M))
    if names != tuple("name: " + step for step in RESEARCH):
        raise ValueError("review the research steps")
    result = source[:begin] + source[end:]
    replacements = [
        ("      - name: " + PLAYER, "      - name: Build and load the standalone player library"),
        ("      - name: Cross-compile the library for iPhoneOS without re/",
         "      - name: Cross-compile the standalone library for iPhoneOS"),
    ]
    replacements.extend(
        ("        run: python re/tools/native_ci.py " + args,
         "        run: python -E -s -B -X utf8 build_support/player_ci.py " + args)
        for args in COMMANDS
    )
    for old, new in replacements:
        if result.count(old + "\n") != 1:
            raise ValueError("review the player steps")
        result = result.replace(old + "\n", new + "\n")
    if "re/" in result:
        raise ValueError("unexpected research reference")
    return result
