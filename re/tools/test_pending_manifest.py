"""Check build identities on small files without an Android development kit."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pending_manifest as manifest


class PendingBuild(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "base").write_bytes((manifest.BASE + "\n").encode())
        self.group(self.root, manifest.SERIES)

    @staticmethod
    def group(root, names, **overrides):
        aliases = {
            f"traced{suffix}.so": f"{mode}.so"
            for mode, suffix in manifest.MODES.items()
        }
        aliases["remark.so"] = "plain.so"
        aliases.update(overrides)
        rows = []
        for name in sorted(names):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = str(root / aliases.get(name, name)).encode()
            path.write_bytes(payload)
            rows.append(f"{sha256(payload).hexdigest()}  {name}\n".encode())
        (root / "SHA256SUMS").write_bytes(b"".join(rows))

    def test_manifest_bound_to_exact_names(self):
        file = self.root / "SHA256SUMS"
        data = file.read_bytes()
        first, rest = data.split(b"\n", 1)
        self.assertEqual(len(manifest.check_group(self.root)), 26)
        for bad in (
            data + first + b"\n",
            rest,
            data[:-1],
            data.replace(b"  ", b" *", 1),
            data.replace(b"unit/cgu4.so", b"../outside"),
            data.replace(b"unit/cgu4.so", b"unit/cgu16.so"),
        ):
            with self.subTest(row=bad[:84]):
                file.write_bytes(bad)
                with self.assertRaises(ValueError):
                    manifest.check_group(self.root, only={"plain.so"})

    def test_crossed_codegen_units(self):
        self.assertEqual(len(manifest.UNITS), 12)
        for suffix in (".so", "-remark"):
            left = self.root / f"unit/cgu4{suffix}"
            right = self.root / f"unit/cgu8{suffix}"
            a, b = left.read_bytes(), right.read_bytes()
            left.write_bytes(b)
            right.write_bytes(a)
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                manifest.check_group(self.root, only=manifest.UNITS)
            left.write_bytes(a)
            right.write_bytes(b)
            manifest.check_group(self.root, only=manifest.UNITS)

    def test_selection(self):
        for names in (set(), {"unknown"}, {"plain.so", "unsigned.so"}):
            with self.assertRaises(ValueError):
                manifest.check_group(self.root, only=names)

    def test_scheduler_roles(self):
        names = ("plain.so", "early.so", "late.so", "both.so")
        modern = [self.root / name for name in names]
        self.group(self.root / "legacy", manifest.SERIES)
        legacy = [self.root / "legacy" / name for name in names]
        manifest.check_matrix(modern, legacy=False)
        manifest.check_matrix(legacy, legacy=True)
        with self.assertRaisesRegex(ValueError, "legacy/"):
            manifest.check_matrix(modern, legacy=True)
        with self.assertRaises(FileNotFoundError):
            manifest.check_matrix(legacy, legacy=False)
        for paths in (
            modern[:-1],
            modern + modern,
            [modern[i] for i in (0, 2, 1, 3)],
            [modern[i] for i in (0, 1, 1, 3)],
            [self.root / "traced.so", *modern[1:]],
        ):
            with self.subTest(paths=paths), self.assertRaisesRegex(ValueError, "roles"):
                manifest.check_matrix(paths, legacy=False)
        for i in range(4):
            mixed = modern.copy()
            mixed[i] = legacy[i]
            with (
                self.subTest(i=i),
                self.assertRaisesRegex(ValueError, "same build series"),
            ):
                manifest.check_matrix(mixed, legacy=False)

    def test_scheduler_files(self):
        paths = [self.root / f"{mode}.so" for mode in manifest.MODES]
        for path in (*paths, self.root / "base", self.root / "dumps-late"):
            with self.subTest(path=path):
                data = path.read_bytes()
                path.write_bytes(data + b"!")
                with self.assertRaises(ValueError):
                    manifest.check_matrix(paths, legacy=False)
                path.write_bytes(data)
        (self.root / "SHA256SUMS").unlink()
        with self.assertRaises(FileNotFoundError):
            manifest.check_matrix(paths, legacy=False)

    def test_scheduler_aliases(self):
        for name, reason in (
            ("early.so", "duplicate scheduler"),
            ("traced-early.so", "wrong traced"),
            ("remark.so", "wrong remark"),
        ):
            self.group(self.root, manifest.SERIES, **{name: "both.so"})
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                manifest.check_series(self.root)

    def test_products(self):
        self.group(self.root / "legacy", manifest.SERIES)
        self.group(self.root / "ctrl", {"api29.so"})
        samples = {
            "a": ("plain.so",),
            "b": ("legacy/plain.so",),
            "c": ("ctrl/api29.so",),
        }
        manifest.check_products(self.root, samples)
        for file in ("base", "plain.so", "legacy/plain.so", "ctrl/api29.so"):
            with self.subTest(file=file):
                path = self.root / file
                old = path.read_bytes()
                path.write_bytes(old + b"\0")
                with self.assertRaises(ValueError):
                    manifest.check_products(self.root, samples)
                path.write_bytes(old)


if __name__ == "__main__":
    unittest.main()
