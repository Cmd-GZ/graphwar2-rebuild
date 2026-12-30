"""Synthetic controls only. No host SDK, device, Cargo, or private references."""

from pathlib import Path
import shlex
from struct import pack_into
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import android_player as m
from clean_player import INPUTS, REPO_ROOT

# A small NDK-style image with a non-page-aligned executable segment.
# Its virtual and file addresses nevertheless differ by one 16 KiB page.
PH = 64
TEXT = PH + 56
NOTE = 0x180
SYM = 0x220
STR = 0x280
DYN = 0x300
CODE = 0x580
SH = 0x600


VIDEO_DEPS = (b"libdl.so", b"libm.so", b"libc++_shared.so")


def ndk(*extra_needed):
    image = bytearray(SH + 6 * 64)
    pack_into(
        "<16sHHIQQQI6H",
        image,
        0,
        b"\x7fELF\2\1\1",
        3,
        183,
        1,
        0,
        PH,
        SH,
        0,
        64,
        56,
        4,
        64,
        6,
        5,
    )
    names = b"\0.note.android.ident\0.dynsym\0.dynstr\0.text\0.shstrtab\0"
    strings = b"\0libc.so\0gdext_rust_init\0gw2_parse_len\0"
    needed = []
    for name in extra_needed:
        needed.append((1, len(strings)))
        strings += name + b"\0"
    for i, (kind, flags, off, addr, size, align) in enumerate(
        [
            (1, 4, 0, 0, 0x500, 0x4000),
            (1, 5, CODE, 0x4000 + CODE, 32, 0x4000),
            (4, 4, NOTE, NOTE, 152, 4),
            (2, 4, DYN, DYN, 112 + 16 * len(needed), 8),
        ]
    ):
        pack_into(
            "<II6Q", image, PH + i * 56, kind, flags, off, addr, addr, size, size, align
        )
    for i, (name, kind, flags, addr, off, size, link, stride) in enumerate(
        [
            (b".note.android.ident", 7, 2, NOTE, NOTE, 152, 0, 0),
            (b".dynsym", 11, 2, SYM, SYM, 72, 3, 24),
            (b".dynstr", 3, 2, STR, STR, len(strings), 0, 0),
            (b".text", 1, 6, 0x4000 + CODE, CODE, 32, 0, 0),
            (b".shstrtab", 3, 0, 0, 0x500, len(names), 0, 0),
        ],
        1,
    ):
        pack_into(
            "<II4QII2Q",
            image,
            SH + i * 64,
            names.index(name),
            kind,
            flags,
            addr,
            off,
            size,
            link,
            0,
            1,
            stride,
        )
    pack_into(
        "<III8sI64s64s", image, NOTE, 8, 132, 1, b"Android", 29, b"r27c", b"12479018"
    )
    for i, (tag, value) in enumerate(
        [
            (1, 1),
            *needed,
            (5, STR),
            (6, SYM),
            (10, len(strings)),
            (11, 24),
            (0x6FFFFFFB, 1),
            (0, 0),
        ]
    ):
        pack_into("<QQ", image, DYN + i * 16, tag, value)
    pack_into("<IBBHQQ", image, SYM + 24, 9, 0x12, 0, 4, CODE + 0x4000, 24)
    pack_into("<IBBHQQ", image, SYM + 48, 1, 0x12, 0, 0, 0, 0)
    image[STR : STR + len(strings)] = strings
    image[0x500 : 0x500 + len(names)] = names
    return bytes(image)


def seed_tree(root, paths):
    for name in INPUTS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name in {"src", "compat", "build_support", "client"}:
            path.mkdir()
        else:
            path.touch()
    for path in paths:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.touch()
    for name in m.CURRENT_ANDROID:
        (root / name).parent.mkdir(exist_ok=True, parents=True)
        (root / name).write_bytes((REPO_ROOT / name).read_bytes())


class AndroidLibrary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="clean source ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.lib = self.tmp / "library"

    def test_ndk_shared_object(self):
        image = ndk()
        self.lib.write_bytes(image)
        self.assertEqual(
            m.android(self.lib), (29, "r27c", (0x4000, 0x4000), CODE + 0x4000)
        )
        self.assertEqual(m.android_alignments(image), (0x4000, 0x4000))
        # Larger powers of two work if congruence is preserved.
        self.assertEqual(
            m.android_alignments(self.changed(PH + 48, "Q", 0x10000)), (0x10000, 0x4000)
        )
        for size in (0, 63, 64, SH - 1, len(image) - 1):
            with self.subTest(size=size), self.assertRaises(ValueError):
                m.android_image(image[:size])

    @staticmethod
    def changed(offset, fmt, value):
        data = bytearray(ndk())
        pack_into("<" + fmt, data, offset, value)
        return bytes(data)

    def test_extension_video_dependency(self):
        video = ndk(*VIDEO_DEPS)
        self.assertEqual(m.android_image(video, video_codecs=True).api, 29)
        with self.assertRaisesRegex(ValueError, "DT_NEEDED"):
            m.android_image(video, video_codecs=False)
        for data in (
            ndk() + b"libc++_shared.so",
            ndk(*VIDEO_DEPS, b"libc++_shared.so"),
            ndk(*VIDEO_DEPS, b"other.so"),
            ndk(b"libc++_shared.so"),
        ):
            with self.assertRaises(ValueError):
                m.android_image(data, video_codecs=True)

    def test_selected_toolchain_and_codec_targets(self):
        ndk_root = self.tmp / "ndk"
        tools = ndk_root / "toolchains/llvm/prebuilt/linux-x86_64/bin"
        tools.mkdir(parents=True)
        (tools / "llvm-ar").touch()
        clang = tools / "aarch64-linux-android29-clang"
        clang.touch()
        target = self.tmp / "build"
        self.assertEqual(
            m.android_env(target, ndk_root)["CC_aarch64_linux_android"], str(clang)
        )
        cxx, sysroot = tools / (clang.name + "++"), tools.parent / "sysroot"
        for missing in ("cxx", "sysroot"):
            with (
                self.subTest(missing=missing),
                self.assertRaisesRegex(ValueError, "compiler or sysroot"),
            ):
                m.android_env(target, ndk_root, video_codecs=True)
            if missing == "cxx":
                cxx.touch()
        sysroot.mkdir()
        with (
            patch.object(m, "export_player", return_value="synthetic"),
            patch.object(m, "check_tree"),
            patch.object(
                m,
                "cargo_env",
                return_value={
                    "CXX_aarch64-linux-android": "wrong",
                    "BINDGEN_EXTRA_CLANG_ARGS_aarch64-linux-android": "wrong",
                    "CXX": "host",
                },
            ),
            patch.object(m.subprocess, "run") as run,
            patch("builtins.print"),
        ):
            m.build(target, ndk_root, video_codecs=True)
        self.assertEqual(run.call_count, 2)
        for call, triple in zip(run.call_args_list, (m.ANDROID, m.LINUX)):
            args = call.args[0]
            self.assertEqual(args[args.index("--target") + 1], triple)
            self.assertEqual(
                args[args.index("--features") + 1], "player-build,video-codecs"
            )
            self.assertIn("--no-default-features", args)
            env = call.kwargs["env"]
            self.assertEqual(env["CXX"], "host")
            self.assertNotIn("wrong", env.values())
            self.assertEqual(env["CXX_aarch64_linux_android"], str(cxx))
            self.assertEqual(
                env["CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER"], str(clang)
            )
            self.assertEqual(
                shlex.split(env["BINDGEN_EXTRA_CLANG_ARGS_aarch64_linux_android"]),
                ["--target=aarch64-linux-android29", f"--sysroot={sysroot}"],
            )

    def test_header_comparison_changes_only_cxx(self):
        ndk_root = self.tmp / "ndk"
        tools = ndk_root / "toolchains/llvm/prebuilt/linux-x86_64/bin"
        tools.mkdir(parents=True)
        (tools.parent / "sysroot").mkdir()
        (tools / "llvm-ar").touch()
        (tools / "aarch64-linux-android29-clang").touch()
        (tools / "aarch64-linux-android29-clang++").touch()
        target = self.tmp / "build"
        with self.assertRaisesRegex(ValueError, "requires video codecs"):
            m.android_env(target, ndk_root, video_cxx_api=21)
        with self.assertRaisesRegex(ValueError, "compiler or sysroot"):
            m.android_env(target, ndk_root, video_codecs=True, video_cxx_api=21)
        normal = m.android_env(target, ndk_root, video_codecs=True)
        for api in (21, 22, 23, 29):
            with self.subTest(api=api):
                cxx = tools / f"aarch64-linux-android{api}-clang++"
                cxx.touch()
                env = m.android_env(target, ndk_root, video_codecs=True, video_cxx_api=api)
                self.assertEqual(env, dict(normal, CXX_aarch64_linux_android=str(cxx)))

    def test_all_loads_and_table_bounds(self):
        for off, fmt, value in [
            (5, "B", 2),
            (16, "H", 2),
            (18, "H", 62),
            (20, "I", 0),
            (24, "Q", CODE),
            (32, "Q", 0),
            (40, "Q", 1 << 63),
            (52, "H", 0),
            (54, "H", 48),
            (56, "H", 0),
            (58, "H", 0),
            (60, "H", 0xFFFF),
            (62, "H", 6),
            (PH, "I", 3),
            (PH + 48, "Q", 4096),
            (PH + 48, "Q", 0x6000),
            (TEXT, "I", 0),
            (TEXT + 48, "Q", 0),
            (TEXT + 48, "Q", 8192),
            (TEXT + 48, "Q", 0x8000),
            (TEXT + 8, "Q", CODE + 1),
            (TEXT + 16, "Q", CODE + 0x5000),
            (TEXT + 16, "Q", CODE),
            (TEXT + 8, "Q", 1 << 63),
            (TEXT + 40, "Q", 8),
            (TEXT + 40, "Q", (1 << 64) - 1),
            (TEXT + 32, "Q", SH),
        ]:
            with self.subTest(offset=off, value=value), self.assertRaises(ValueError):
                m.android_alignments(self.changed(off, fmt, value))

    def test_note_boundaries(self):
        data = bytearray(ndk())
        first = NOTE - 80
        pack_into("<III4s64s", data, first, 4, 64, 3, b"GNU", b"example")
        pack_into("<II6Q", data, PH + 2 * 56, 4, 4, first, first, first, 232, 232, 4)
        self.assertEqual(m.android_image(bytes(data)).api, 29)
        # A copy of the Android bytes inside another record's body is not a note.
        pack_into("<I", data, first + 4, 216)
        with self.assertRaisesRegex(ValueError, "Android note"):
            m.android_image(bytes(data))
        # Reject competing Android identities, even if one is genuine.
        data = bytearray(ndk())
        pack_into("<H", data, 56, 5)
        pack_into("<II6Q", data, PH + 4 * 56, 4, 4, 0x380, 0x380, 0x380, 152, 152, 4)
        data[0x380 : 0x380 + 152] = data[NOTE : NOTE + 152]
        with self.assertRaises(ValueError):
            m.android_image(bytes(data))

    def test_ndk_identity_and_entry_are_structural(self):
        for off, fmt, value in [
            (NOTE, "I", 7),
            (NOTE + 4, "I", 4),
            (NOTE + 8, "I", 2),
            (NOTE + 12, "8s", b"Linux"),
            (NOTE + 20, "I", 24),
            (NOTE + 20, "I", 30),
            (NOTE + 24, "64s", b""),
            (PH + 2 * 56, "I", 0),
            (PH + 2 * 56 + 32, "Q", 151),
            (PH + 2 * 56 + 40, "Q", 0),
            (PH + 2 * 56 + 32, "Q", 156),
            (PH + 3 * 56 + 40, "Q", 0),
            (SH + 64 + 4, "I", 1),
            (SH + 64 + 24, "Q", 0x500),
            (SH + 64 + 32, "Q", 144),
            (SH + 64, "I", 0xFFFE),
            (DYN, "Q", 0),
            (DYN + 8, "Q", 9),
            (DYN + 24, "Q", STR + 1),
            (DYN + 88, "Q", 0x08000000),
            (DYN + 96, "Q", 2),
            (STR + 1, "8s", b"not-lib"),
            (STR, "B", 1),
            (SYM, "I", 1),
            (SYM + 24, "I", 1),
            (SYM + 28, "B", 0x11),
            (SYM + 29, "B", 2),
            (SYM + 30, "H", 0),
            (SYM + 30, "H", 6),
            (SYM + 32, "Q", 0),
            (SYM + 32, "Q", 0x4000 + CODE + 16),
            (SYM + 40, "Q", 0),
            (TEXT + 4, "I", 4),
            (SH + 4 * 64 + 8, "Q", 2),
            (SH + 2 * 64 + 40, "I", 5),
            (SH + 2 * 64 + 56, "Q", 16),
        ]:
            with self.subTest(offset=off, value=value), self.assertRaises(ValueError):
                m.android_image(
                    self.changed(off, fmt, value)
                    + ndk()[NOTE : NOTE + 152]
                    + b"gdext_rust_init"
                )
        leak = bytearray(ndk())
        pack_into("<IBBHQQ", leak, SYM + 48, 25, 0x12, 0, 4, 0x4000 + CODE, 24)
        with self.assertRaisesRegex(ValueError, "research export"):
            m.android_image(bytes(leak))

    def test_android_math_inputs_follow_checked_sources(self):
        root = self.tmp / "historical"
        pins = {}
        for name in m.LEGACY_ANDROID:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            pins[name] = m.sha256(path.read_bytes()).hexdigest()
        current = (m.audited_modules() - {m.VIDEO_WRITER}) | {"src/lib.rs", "compat/runtime/bot_workers.rs"}
        old = current | pins.keys()
        caller = root / "src/math_function.rs"
        caller.write_bytes(b"legacy")
        allowed = {m.sha256(caller.read_bytes()).hexdigest()}
        with patch.dict(m.LEGACY_ANDROID, pins), patch.object(m, "LEGACY_CALLERS", allowed):
            caller.write_bytes(b"new")
            with self.assertRaisesRegex(ValueError, "changed historical caller"):
                m.check_project_inputs(root, old, is_android=True)
            caller.write_bytes(b"legacy")
            lib = root / "src/lib.rs"
            lib.write_bytes(b"src/lib.rs\n")
            with self.assertRaisesRegex(ValueError, "changed current"):
                m.check_project_inputs(root, current, is_android=True)
            lib.write_bytes(b"src/lib.rs")
            m.check_project_inputs(root, old, is_android=True)
            with self.assertRaisesRegex(ValueError, "historical Android input"):
                m.check_project_inputs(root, old, is_android=True, video_codecs=True)
            for files in (current, old | {"re/scaffold/mod.rs"}):
                with self.assertRaisesRegex(ValueError, "historical Android inputs"):
                    m.check_project_inputs(root, files, is_android=True)
            (root / "compat/math/mod.rs").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed historical"):
                m.check_project_inputs(root, old, is_android=True)
        with self.assertRaisesRegex(ValueError, "changed current"):
            m.check_project_inputs(root, current, is_android=True)
        for name in m.CURRENT_ANDROID:
            (root / name).write_bytes((REPO_ROOT / name).read_bytes())
        m.check_project_inputs(root, current, is_android=True)
        with self.assertRaisesRegex(ValueError, "unexpected player-build"):
            m.check_project_inputs(root, old, is_android=True)

    def test_android_rejects_desktop_profiles(self):
        for platform in ("windows", "macos"):
            with self.subTest(platform=platform), self.assertRaisesRegex(ValueError, "conflicting"):
                m.check_player_dep_info([], android=True, **{platform: True})

    def test_current_android_math_bindings(self):
        root = self.tmp / "current"
        files = (m.audited_modules() - {m.VIDEO_WRITER}) | {"src/lib.rs", "compat/runtime/bot_workers.rs"}
        for name in m.CURRENT_ANDROID:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = (REPO_ROOT / name).read_bytes()
            if name.startswith("src/"):
                data += b"\nconst OTHER: () = ();\n"
            path.write_bytes(data)
        m.check_project_inputs(root, files, is_android=True)
        lib = root / "src/lib.rs"
        data = lib.read_bytes().replace(m.PORTABLE_GUARDED, m.GUARDED)
        self.assertEqual(data.count(m.GUARDED), 1)
        for block in (m.GUARDED, m.PORTABLE_GUARDED):
            lib.write_bytes(data.replace(m.GUARDED, block))
            m.check_project_inputs(root, files, is_android=True)
            for wrong in (
                b"/*\n" + block + b"*/",
                b"#[cfg(any())]\n" + block,
                block.replace(b'target_env = "gnu"', b'target_env = "musl"', 1),
                block + m.GUARDED,
                block + m.PORTABLE_GUARDED,
            ):
                with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "changed current"):
                    lib.write_bytes(data.replace(m.GUARDED, wrong))
                    m.check_project_inputs(root, files, is_android=True)
        lib.write_bytes(data)
        for name, old, new in (
            ("src/math_function.rs", b"use crate::function_math;", b"use other::function_math;"),
            ("src/math_function.rs", b"function_math::powf", b"function_math::pow"),
            ("src/math_function.rs", b"function_math::powf(a, b)", b"function_math::powf(b, a)"),
            ("compat/math/mod.rs", b"pow as powf", b"pow"),
            ("compat/math/elf_math.rs", b"GLIBC_2.2.5", b"GLIBC_2.29"),
        ):
            with self.subTest(name=name, old=old):
                path = root / name
                data = path.read_bytes()
                self.assertIn(old, data)
                path.write_bytes(data.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, "changed current"):
                    m.check_project_inputs(root, files, is_android=True)
                path.write_bytes(data)

    def test_same_release_and_clean_inputs(self):
        root = self.tmp / "source"
        target = self.tmp / "out"
        release = target / m.ANDROID / "release"
        release.mkdir(parents=True)
        lib = release / "libgw2_rebuild.so"
        lib.write_bytes(ndk())
        paths = [
            root / "src" / x.name
            for x in (REPO_ROOT / "src").glob("*.rs")
            if x.name != "graphwar_video_writer.rs"
        ]
        paths.append(root / "compat/runtime/bot_workers.rs")
        seed_tree(root, paths)
        dep = lib.with_suffix(".d")

        def verify():
            return m.verify(root, target)

        with self.assertRaises(ValueError):
            verify()
        for artifact in (lib, lib.with_suffix(".rlib")):
            artifact.touch()
            text = (
                str(artifact).replace(" ", r"\ ")
                + ": "
                + " ".join(str(p).replace(" ", r"\ ") for p in paths)
            )
            dep.write_text(text, encoding="utf-8")
            self.assertEqual(verify(), 83)
        text = dep.read_text()
        first = str(paths[0]).replace(" ", r"\ ")
        for bad in [
            text.replace(first, str(paths[0].relative_to(root))),
            text.replace(first, first + "\nother.rlib:"),
            text + " " + first,
            text + " re/scaffold/mod.rs",
            text + " compat/runtime/linux_signals.rs",
            text.replace("release", "debug"),
            text.replace("source", "different_source"),
            text + " compat/math/mod.rs",
            text + " compat/math/elf_math.rs",
            text + " compat/math/windows_math.rs",
            text.replace("bot_workers.rs", "windows_math.rs"),
            text.replace("lib.rs", "other.rs"),
        ]:
            dep.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError):
                verify()
        dep.write_text(text, encoding="utf-8")
        paths[0].unlink()
        paths[0].symlink_to(paths[1])
        with self.assertRaisesRegex(ValueError, "aliased input"):
            verify()
        paths[0].unlink()
        paths[0].touch()
        (root / "re").mkdir()
        with self.assertRaises(ValueError):
            verify()


if __name__ == "__main__":
    unittest.main()
