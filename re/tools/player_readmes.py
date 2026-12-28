"""Project the two committed guides onto the standalone player tree."""

from __future__ import annotations

from pathlib import Path
import re

# Drop whole, named sections only. New player sections survive by default.
OMIT = {
    "README.md": ("Repository Layout", "Development & Verification"),
    "client/README.md": ("Developer Workflow",),
}


def player_readme(name: str, source: str) -> str:
    intro, *parts = source.split("\n## ")
    titles = [part.partition("\n")[0] for part in parts]
    for title in OMIT[name]:
        if titles.count(title) != 1:
            raise ValueError(f"{name}: expected one section named {title}")
    kept = [part for title, part in zip(titles, parts) if title not in OMIT[name]]
    text = "\n## ".join([intro, *kept]).rstrip("\n") + "\n"
    if re.search(r"(?<![\w-])(?:re[/\\]|client/run\.sh\b)", text):
        raise ValueError(f"{name}: research-only path in player guide")
    return text


def check_readmes(root: Path) -> None:
    """Pin the three local links and their one shared target heading."""
    anchor = "#custom-asset-packs-gw2-asset-pack-v1"
    client = "client/README.md"
    for name, expected in {
        "README.md": [client, client + anchor],
        client: [anchor],
    }.items():
        text = (root / name).read_text(encoding="utf-8")
        if sorted(re.findall(r"\]\(([^)]*)\)", text)) != expected:
            raise ValueError(f"{name}: unexpected or missing player link")
        if name == client:
            heading = "## Custom Asset Packs (`GW2 Asset Pack v1`)"
        else:
            heading = "## Notice & Licensing"
        if text.splitlines().count(heading) != 1:
            raise ValueError(f"{name}: expected one {heading} heading")


def export_readmes(root: Path) -> None:
    """Use the files extracted from the selected commit, never the live checkout."""
    for name in OMIT:
        path = root / name
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"{name}: unexpected guide symlink")
        text = player_readme(name, path.read_text(encoding="utf-8"))
        path.write_bytes(text.encode("utf-8"))
    check_readmes(root)
