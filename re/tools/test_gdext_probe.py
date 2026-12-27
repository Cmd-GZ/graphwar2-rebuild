"""Negative controls for the isolated gdext build and startup checks."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import gdext_probe_build as build
import gdext_startup as startup
import hashmap_order_analysis as analysis


class BindingProbe(unittest.TestCase):
    def test_exact_folded_names(self):
        for label in (analysis.FOLDED_METHOD_LOAD, analysis.FOLDED_DYN_TRAIT):
            event = dict(label=label, phase="pre_dlopen", site_rank=0)
            self.assertEqual(
                analysis.canonical_reb_release(event, 0, []), "gdext_internal"
            )
            for altered in (label + "_test", "other::" + label, label[:-1]):
                self.assertNotEqual(
                    analysis.canonical_reb_release(dict(event, label=altered), 0, []),
                    "gdext_internal",
                )
            event["ev"] = "player_info_event"
            self.assertEqual(
                analysis.canonical_reb_release(event, 0, []), "sub:player_info_event"
            )

    def test_prefix_requires_ordinals_and_binding_order(self):
        ev = dict(
            label=analysis.FOLDED_METHOD_LOAD,
            phase="pre_dlopen",
            site_rank=0,
            ordinal=0,
            delta=2,
            release=True,
        )
        body = [dict(ev, ordinal=n, delta=1, ev=f"event{n}") for n in range(2, 214)]
        self.assertEqual(len(startup.prefix_events("rebuilt", [ev, *body], 2)), 214)
        with self.assertRaisesRegex(ValueError, "ordinals"):
            startup.prefix_events("rebuilt", [dict(ev, delta=1), *body], 2)
        with self.assertRaisesRegex(ValueError, "binding prefix"):
            startup.prefix_events("rebuilt", [dict(ev, label="unclassified"), *body], 2)

    def test_binding_sites_precede_business_operations(self):
        for mode in startup.PREFIX:
            labels = startup.binding_order(mode)
            self.assertEqual(len(labels), startup.PREFIX[mode])
            events = []
            for i, token in enumerate(labels):
                label, rank = next(k for k, v in startup.RELEASE.items() if token == v)
                events.append(
                    dict(
                        ordinal=i,
                        delta=1,
                        label=label,
                        site_rank=rank,
                        ev=None,
                        phase="pre_dlopen",
                        polling_rx=False,
                        release=True,
                        resub=False,
                    )
                )
            startup.check_raw_prefix(events, True, mode)
            wrong = [dict(ev) for ev in events]
            wrong[0]["site_rank"] = 1
            with self.assertRaisesRegex(ValueError, "binding site"):
                startup.check_raw_prefix(wrong, True, mode)
            if mode.endswith("lazy"):
                joined = events[:3] + [dict(events[3], delta=2)] + events[5:]
                startup.check_raw_prefix(joined, True, mode)
                wrong = events[:4] + [dict(events[4], site_rank=0)] + events[5:]
                with self.assertRaisesRegex(ValueError, "binding site"):
                    startup.check_raw_prefix(wrong, True, mode)
            if mode == "old-lazy":
                sites = {v: k for k, v in startup.ORIGINAL.items()}
                orig = [
                    dict(e, site=sites[k], release=False)
                    for e, k in zip(events, labels, strict=True)
                ]
                startup.check_raw_prefix(orig, False, mode)
                orig[0]["site"], orig[1]["site"] = orig[1]["site"], orig[0]["site"]
                with self.assertRaisesRegex(ValueError, "binding site"):
                    startup.check_raw_prefix(orig, False, mode)

    def test_generated_sources_require_one_unit_and_matching_content(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = []
            for n in ("a", "b"):
                f = (
                    root
                    / "build"
                    / ("godot-core-" + n * 16)
                    / "out/classes/ref_counted.rs"
                )
                f.parent.mkdir(parents=True)
                f.write_text("lazy")
                files.append(f)
            a, b = files
            self.assertEqual(
                build.generated_digest(root, [a]), build.generated_digest(root, [b])
            )
            b.write_text("eager")
            self.assertNotEqual(
                build.generated_digest(root, [a]), build.generated_digest(root, [b])
            )
            with self.assertRaisesRegex(ValueError, "mixed outputs"):
                build.generated_digest(root, files)

    def test_rustc_outputs_and_guards_are_bound_to_this_build(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            deps = root / "target/deps"
            deps.mkdir(parents=True)
            lib = root / "target/libgw2_rebuild.so"
            lib.touch()
            os.link(lib, deps / lib.name)
            rlib = (deps / lib.name).with_suffix(".rlib")
            rlib.touch()
            info = deps / "gw2_rebuild.d"
            files = ("src/lib.rs", "src/../compat/math/mod.rs")
            output = (info, deps / lib.name, rlib)
            lines = [str(p) + ": " + " ".join(files) for p in output] + [
                p + ":" for p in files
            ]
            data = "\n".join(lines)
            info.write_text(data)
            self.assertEqual(
                build.rustc_inputs(root, lib), ["compat/math/mod.rs", "src/lib.rs"]
            )
            for bad in (
                data.replace(lib.name, "other.so"),
                data.replace("src/lib.rs", "src/lib.rs src/lib.rs", 1),
                data[:-5] + "x.rs:",
            ):
                info.write_text(bad)
                with self.assertRaises(ValueError):
                    build.rustc_inputs(root, lib)

    def test_only_one_permutation_is_allowed(self):
        events = [
            (
                i,
                ("resub:" if 120 <= i < 139 else "sub:") + str(i),
                "p5_replay_lobby",
                False,
            )
            for i in range(212)
        ]

        def different(a, b):
            return startup.compare_business(events, a + b)

        self.assertEqual(
            different(events[:120], list(reversed(events[120:139])) + events[139:]), 18
        )
        with self.assertRaisesRegex(ValueError, "subscription set"):
            different(events[:121], events[120:121] + events[122:])
        with self.assertRaisesRegex(ValueError, "ordered"):
            different([events[1], events[0]], events[2:])
        with self.assertRaisesRegex(ValueError, "resubscriptions"):
            different(events[:119], events[120:140] + events[119:120] + events[140:])
        with self.assertRaisesRegex(ValueError, "ordered"):
            different(events[:1], events[1:-1])

    def test_reject_ambiguous_recorder_patch(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "sample.rs"
            original = "is_init() is_init() is_init()"
            f.write_text(original)
            with self.assertRaisesRegex(ValueError, "expected 2"):
                build.change(f, "is_init()", "init()", 2)
            self.assertEqual(f.read_text(), original)

    @staticmethod
    def lock(source):
        data = '[[package]]\nname = "other"\nversion = "1.0.0"\n'
        for name, checksum in build.BINDINGS.items():
            api = name == "gdextension-api"
            version = "0.5.1" if api else ("0.5.5" if source == "registry" else "0.5.4")
            data += f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
            if source == "registry":
                data += f'source = "{build.REGISTRY}"\nchecksum = "{checksum}"\n'
            elif source == "git":
                if api:
                    data += f'source = "git+https://github.com/godot-rust/godot4-prebuilt?branch=release-v0.5#{build.API[0]}"\n'
                else:
                    data += f'source = "git+https://github.com/godot-rust/gdext?rev={build.GDEXT[0]}#{build.GDEXT[0]}"\n'
            if name == "godot":
                data += 'dependencies = ["godot-core"]\n'
        return data

    def test_both_origins_produce_the_same_neutral_player(self):
        for pinned in (False, True):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                manifest = root / "Cargo.toml"
                manifest.write_text(
                    "[dependencies]\n"
                    + (build.PINNED_GODOT if pinned else build.REGISTRY_GODOT)
                )
                lock = root / "Cargo.lock"
                lock.write_text(self.lock("git" if pinned else "registry"))
                rec = root / "src/graphwar_game_recorder.rs"
                rec.parent.mkdir()
                check = "is_initialized" if pinned else "is_godot_initialized"
                rec.write_text(f"godot::sys::{check}()\n" * 2)
                build.prepare_registry(root)
                self.assertEqual(
                    manifest.read_text(), "[dependencies]\n" + build.REGISTRY_GODOT
                )
                self.assertEqual(lock.read_text(), self.lock("registry"))
                self.assertEqual(
                    rec.read_text(), "godot::sys::is_godot_initialized()\n" * 2
                )

    def test_reject_mixed_or_drifted_sources(self):
        pinned = "[dependencies]\n" + build.PINNED_GODOT
        registry = "[dependencies]\n" + build.REGISTRY_GODOT
        current, git = self.lock("registry"), self.lock("git")
        for manifest, lock in (
            (pinned, current),
            (registry, git),
            (pinned.replace("lazy-function-tables", "other"), git),
            (pinned, git.replace("release-v0.5", "main")),
            (pinned, git.replace(build.API[0], "0" * 40)),
            (pinned, git.replace("#" + build.GDEXT[0], "#" + "a" * 40, 1)),
            (pinned, git.replace("0.5.4", "0.5.3", 1)),
            (registry, current.replace(build.BINDINGS["godot-core"], "b" * 64)),
        ):
            with self.assertRaises(ValueError):
                build.registry_lock(manifest, lock)

    def test_lock_overrides_only_the_binding_family(self):
        current, old = self.lock("registry"), self.lock("path")
        base = current + '[[package]]\nname = "gw2-re"\nversion = "0.1.0"\n'
        build.verify_lock(base, current, False)
        build.verify_lock(base, old, True)
        with self.assertRaisesRegex(ValueError, "lockfile metadata"):
            build.verify_lock(base, "version = 4\n" + old, True)
        with self.assertRaisesRegex(ValueError, "path package"):
            build.verify_lock(base, current, True)
        with self.assertRaisesRegex(ValueError, "path package"):
            build.verify_lock(base, old.replace('["godot-core"]', '["other"]'), True)
        with self.assertRaisesRegex(ValueError, "research member"):
            build.verify_lock(base, base, False)
        with self.assertRaisesRegex(ValueError, "unrelated"):
            build.verify_lock(
                base, old.replace('name = "other"', 'name = "added"'), True
            )


if __name__ == "__main__":
    unittest.main()
