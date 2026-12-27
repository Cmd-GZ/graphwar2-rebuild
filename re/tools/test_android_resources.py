"""Generate small in-memory APK controls; use no game data or SDK."""

import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import warnings
from zipfile import ZipFile

from android_resources import inspect_resources, slots


class ResourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.scene = Path(tmp.name)
        cls.files = {}

        def add(path, blob, staged=None):
            dest = cls.scene / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob if staged is None else staged)
            cls.files[path] = blob

        for kind, typ, records in (
            ("texture", "CompressedTexture2D", slots.TEXTURE_SLOTS.values()),
            (
                "font_data_dynamic",
                "FontFile",
                [slots.FONT_SLOTS[k] for k in slots.REQUIRED_FONT_SLOTS],
            ),
        ):
            for record in records:
                src = record["source_ref"][6:] + ".import"
                dst = "assets/" + record["staged"]
                add(
                    src,
                    f'[remap]\n\nimporter="{kind}"\ntype="{typ}"\npath="res://{dst}"\n'.encode(),
                )
                add(dst, b"dummy graphic")
        for slot in sorted(slots.REQUIRED_AUDIO_SLOTS - {"humm"}):
            key = hashlib.md5(
                f"res://sounds/{slot}.mp3".encode(), usedforsecurity=False
            ).hexdigest()
            dst = f".godot/imported/{slot}.mp3-{key}.mp3str"
            remap = (
                f'[remap]\n\nimporter="mp3"\ntype="AudioStreamMP3"\n'
                f'uid="uid://test"\npath="res://{dst}"\n'
            ).encode()
            add(f"sounds/{slot}.mp3.import", remap + b"\0", remap + b"\n[deps]\n")
            add(dst, b"dummy cache")
        add("sounds/humm.wav", b"dummy wav")
        cls.svg = next(p for p in cls.files if p.endswith(".svg.import"))
        cls.font = next(p for p in cls.files if p.endswith(".ttf.import"))
        cls.ctex = next(p for p in cls.files if p.endswith(".ctex"))
        cls.cache = next(p for p in cls.files if p.endswith(".mp3str"))
        cls.mp3 = "sounds/pop.mp3.import"
        cls.wav = "sounds/humm.wav"

    def audit(self, *, drop=None, change=None, extra=None):
        buf = BytesIO()
        with ZipFile(buf, "w") as archive:
            for key, data in (self.files | (change or {})).items():
                if key != drop:
                    archive.writestr("assets/" + key, data)
            if extra:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    archive.writestr("assets/" + extra, b"dummy")
        with ZipFile(buf) as archive:
            return inspect_resources(archive, self.scene)

    def test_positive(self):
        self.assertEqual(self.audit(), dict(aliases=144, mp3_remaps=5, mp3_caches=5, raw_wavs=1))

    def test_missing(self):
        for key in (self.svg, self.font, self.ctex, self.mp3, self.cache, self.wav):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "missing resource"):
                self.audit(drop=key)

    def test_mismatch(self):
        for key in (self.svg, self.font, self.ctex, self.mp3, self.cache, self.wav):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "staged bytes differ"):
                self.audit(change={key: bytes(len(self.files[key]))})

    def test_duplicates_and_shadows(self):
        for key in (
            self.svg,
            "sounds/pop.mp3",
            "other.MP3",
            "assets/sounds/pop.mp3.import",
            "assets/sounds/humm.wav",
            "assets/sounds/extra.txt",
            "extra.mp3str",
            "other.wav",
            "sounds/humm.wav.import",
            "other.sample",
            "extra.svg.import",
            "extra.ttf.import",
            "sounds/pop.mp3.remap",
            "sounds/../pop",
            "sounds\\humm.wav",
        ):
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(ValueError, "ambiguous|unexpected resource"),
            ):
                self.audit(extra=key)

    def test_bad_mapping_also_in_stage(self):
        for key, wrong in (
            (self.svg, self.files[self.svg].replace(b"res://assets/", b"res://bad/")),
            (self.svg, self.files[self.svg] + b'path.mobile="res://other"\n'),
            (self.font, self.files[self.svg]),
            (self.mp3, self.files["sounds/spark.mp3.import"]),
            (self.mp3, self.files[self.mp3].replace(b"path=", b'path="res://bad"\npath=')),
            (self.mp3, self.files[self.mp3].replace(b"AudioStreamMP3", b"AudioStreamWAV")),
        ):
            dest = self.scene / key
            original = dest.read_bytes()
            with self.subTest(key=key):
                try:
                    dest.write_bytes(wrong.removesuffix(b"\0"))
                    with self.assertRaisesRegex(ValueError, "unexpected remap"):
                        self.audit(change={key: wrong})
                finally:
                    dest.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
