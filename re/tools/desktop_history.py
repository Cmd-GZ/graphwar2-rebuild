"""Identity of the 31 available desktop releases. Game files stay local."""

from csv import DictReader
from hashlib import sha256
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_history.tsv"
BASE = Path(".reference/steam/history")
RUST = {
    "linux": "libgraphwarrust.so",
    "macos": "Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib",
    "windows": "graphwarrust.dll",
}
PACK = {
    "linux": "Graphwar.pck",
    "macos": "Graphwar.app/Contents/Resources/Graphwar.pck",
    "windows": "Graphwar.exe",
}


def releases(index=INDEX):
    # Bind version aliases to the manifest, Rust digest and pack together.
    text = index.read_text(encoding="ascii")
    digest = sha256(text.encode("ascii")).hexdigest()
    if digest != "6f502a8cb51e2624d7686eefd133f459b68791e3c47b9dc5c271a91da4087638":
        raise ValueError("unexpected desktop release inventory")
    return {r["build"]: r for r in DictReader(text.splitlines(), delimiter="\t")}


def release_path(row, paths, base=BASE):
    return base / row["depot"] / row["manifest"] / paths[row["os"]]


def main():
    for tag, row in releases().items():
        if (
            sha256(release_path(row, RUST).read_bytes()).hexdigest()
            != row["rust_sha256"]
        ):
            raise ValueError((tag, "Rust library digest"))
        print(tag, row["manifest"], row["rust_sha256"], sep="\t")


if __name__ == "__main__":
    main()
