"""Map the four out-of-line specializations in MathFunction's lexer.

Usable by global_triage with just the Linux image and the parser truth file.
macos_parser.py checks the sites live, including Android and the named Mach-Os.
"""
import json
from pathlib import Path

TRUTH = Path(__file__).resolve().parents[1] / 'fixtures/math_function_truth.jsonl'
NEW, COLLECT, NEXT, RELEASE, REGEX = 0x4ed670, 0x3bf430, 0x3bdc10, 0x3c7cb0, 0x501560
NAMES = {
    COLLECT: 'Vec<&str>::from_iter(Map<Matches, create_regular_notation_tokens::{closure#0}>)',
    NEXT: 'Map<Matches, create_regular_notation_tokens::{closure#0}>::next',
    RELEASE: 'drop_glue::<Map<Matches, create_regular_notation_tokens::{closure#0}>>',
    REGEX: 'drop_glue::<regex::regex::string::Regex>',
}
# Target -> all Linux direct sites, ordered by address. Includes cleanup.
SITES = {
    COLLECT: (0x4ed9f5,),
    NEXT: (0x3bf44a, 0x3bf528),
    RELEASE: (0x3bf565, 0x3bf59b, 0x3bf5d4, 0x3bf5eb),
    REGEX: (0x4edcad, 0x4ee07f),
}
ANDROID = (0x3b43b8, 0x3b27bc, 0x3b9a38, 0x4583d8)


def examples():
    rows = [json.loads(line) for line in TRUTH.read_text().splitlines()]
    return [row for row in rows if 'text' in row]


def expected_sites(size):
    """Loop back once for each match, including the final next returning None."""
    return [0x4ed9f5, 0x3bf44a, *([0x3bf528] * size),
            0x3bf565 if size else 0x3bf59b, 0x4edcad]


def validate(ctx):
    calls, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('parser: RIP positive control')
    for target, sites in SITES.items():
        parent = NEW if target in (COLLECT, REGEX) else COLLECT
        if (ctx.fde_extent(target)[0] != target or target in ctx.rel.values()
                or sorted(calls.get(target, ())) != list(sites)
                or any(ctx.fde_extent(site)[0] != parent for site in sites)):
            raise ValueError(f'{target:#x}: parser calls or FDE')
