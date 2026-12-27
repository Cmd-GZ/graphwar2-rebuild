#!/usr/bin/env python3
"""Adversarial negative tests for Audit-194 verifiers (Groups 1-6).

Proves that every upgraded verifier REJECTS false positives, hidden multi-symbol ICF
overclaims, same-ratio cross-type swaps, same-stride/same-body swaps, mislabeled helpers,
real FDE/LSDA entries fed to FDE-split checks, and incomplete ICF sets.

Usage:
    .reference/venv/bin/python re/tools/test_audit194_negative.py
"""
from __future__ import annotations

import builtins
import copy
import dataclasses
import pickle
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import addr_probe as ap  # noqa: E402
import audit194_g1_typeid as g1  # noqa: E402
import audit194_g2_mgrdrop as g2  # noqa: E402
import audit194_g3_fdesplit as g3  # noqa: E402
import audit194_g4_dropmutex as g4  # noqa: E402
import audit194_g5_hashbrown as g5  # noqa: E402
import audit194_g6_libs as g6  # noqa: E402
import unknown_c_edge as uce  # noqa: E402
import unknown_c_mid as ucm  # noqa: E402


class TestAudit194Negative(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g6_ctx = g6.Ctx()
        cls.g5_ctx = g5.ap.Ctx(str(g5.LINUX_SO))
        cls.g5_md = g5.Cs(g5.CS_ARCH_X86, g5.CS_MODE_64)
        cls.g5_md.detail = True
        cls.g4_lin = g4.Linux()
        cls.g1_ref = g1.find_reference_dir()
        cls.g1_tools = g1.bind_tools(cls.g1_ref)
        cls.g1_meta = g1.load_module_meta()
        _, cls.g1_mac_seqs = g1.verify_macos(cls.g1_ref, cls.g1_meta, cls.g1_tools)
        cls.g2_lin = g2.Linux()

    # ------------------------------------------------------------------ A1 / G6 #209
    def test_g6_209_rejects_same_ratio_wrong_candidate_0x5b1b18(self):
        """#209 (0x4af928): wrong macOS 0x5b1b18 (u64,u64) has IDENTICAL mnemonic ratio to
        true 0x594a45 ((usize,usize),(usize,usize)) yet MUST be rejected."""
        c = self.g6_ctx
        lin_mn = [i.mnemonic for i in c.e.body(0x4AF928)]
        r_true = g6.ratio(lin_mn, c.m.mnems(0x594A45))
        r_wrong = g6.ratio(lin_mn, c.m.mnems(0x5B1B18))
        # Prove the exact ratio tie that fooled the old verifier
        self.assertEqual(r_true, r_wrong)
        self.assertAlmostEqual(r_true, 28 / 31, places=12)
        self.assertEqual(
            c.m.demangle_all(0x5B1B18),
            ["core::panicking::assert_failed::<u64, u64>"],
        )
        self.assertEqual(
            c.m.demangle_all(0x594A45),
            ["core::panicking::assert_failed::<(usize, usize), (usize, usize)>"],
        )

        # True candidate passes
        facts = g6.chk_assert_failed(c, 0x4AF928, mac_va=0x594A45, mac_arm_va=0x4C9F7C)
        self.assertTrue(any("yuv.rs:122:9" in f for f in facts))

        # Wrong same-ratio x86_64 candidate 0x5b1b18 MUST fail
        with self.assertRaises(AssertionError):
            g6.chk_assert_failed(c, 0x4AF928, mac_va=0x5B1B18, mac_arm_va=0x4C9F7C)

        # Wrong arm64 candidate MUST fail
        with self.assertRaises(AssertionError):
            g6.chk_assert_failed(c, 0x4AF928, mac_va=0x594A45, mac_arm_va=0x4C9F00)

    def test_local_openh264_yuv_source_line(self):
        matches = list(g6.REF.glob("cargo-home/registry/src/*/openh264-0.6.1/src/formats/yuv.rs"))
        if not matches:
            self.skipTest("requires the local openh264 0.6.1 crate source")
        line122 = matches[0].read_text(encoding="utf-8").splitlines()[121].strip()
        self.assertEqual(line122, "assert_eq!(self.dimensions(), rgb.dimensions());")

    # ------------------------------------------------------------------ G6 #061 hidden ICF
    def test_g6_061_pin_rejects_hidden_multi_symbol_icf(self):
        """#061 (0x4362f0): c.pin() MUST reject 4-way ICF macOS 0xe9560, and incomplete pin_icf MUST fail."""
        c = self.g6_ctx
        self.assertEqual(len(c.m.demangle_all(0xE9560)), 4)
        with self.assertRaises(AssertionError):
            c.pin(0x4362F0, 0xE9560, "Callable>::from_object_method", 0.9)
        with self.assertRaises(AssertionError):
            c.pin_icf(0x4362F0, 0xE9560, ["Node, &str"], 0.9)
        # Complete 4-way ICF succeeds
        out = c.pin_icf(0x4362F0, 0xE9560, ["Control, &str", "Button, &str", "Node, &str", "LineEdit, &str"], 0.9)
        self.assertIn("4-way-ICF", out)

    # G6 #089: the Linux role does not settle the generic type.
    def test_g6_089_rejects_symbol_claim_and_wrong_scale(self):
        c = self.g6_ctx
        _, a, cls, sub, sym, check = next(row for row in g6.ROWS if row[0] == "089")
        c._pins_for_row = []
        facts = check(c, a)
        g6.verify_g6_row_symbol(c, "089", a, cls, sub, sym, facts)
        for name in ("Normal<f64>", "StandardNormal"):
            claim = f"<rand_distr::{name} as rand_distr::Distribution<f64>>::sample (Ziggurat)"
            with self.assertRaisesRegex(AssertionError, "normal sampler mismatch"):
                g6.verify_g6_row_symbol(c, "089", a, cls, sub, claim, facts)
        rd = c.e.rd
        with mock.patch.object(c.e, "rd", side_effect=lambda pc, n: bytes(n) if n == 257 * 8 else rd(pc, n)):
            with self.assertRaisesRegex(AssertionError, "normal tables"):
                check(c, a)
        with mock.patch.object(c.e, "rd", side_effect=lambda pc, n: rd(0x19FCD8 if pc == 0x19F7E8 else pc, n)):
            with self.assertRaisesRegex(AssertionError, "caller transform 0x3f1e82"):
                check(c, a)

    # ------------------------------------------------------------------ G6 #034 write_all ABI
    def test_g6_034_rejects_write_all_abi(self):
        """#034 (0x3ca9b0): <Vec<u8> as io::Write>::write_all (mac 0x564230, xor eax,eax) MUST be rejected."""
        c = self.g6_ctx
        r_wa = g6.ratio([i.mnemonic for i in c.e.body(0x3CA9B0)], c.m.mnems(0x564230))
        self.assertGreater(r_wa, 0.92)
        with self.assertRaises(AssertionError):
            g6.chk_extend(c, 0x3CA9B0, mac_va=0x564230)
        # True Vec<u8>::extend_from_slice passes
        facts = g6.chk_extend(c, 0x3CA9B0, mac_va=0xE24F0)
        self.assertTrue(any("extend_from_slice" in f for f in facts))

    # ------------------------------------------------------------------ G6 #055..#060 & #035..#042 & #147/#148
    def test_g6_rejects_wrong_class_rtti_compound_and_hash_swaps(self):
        """Same-ratio class swaps in check_rtti, Compound serializers, and 1B-enum hash_one MUST fail."""
        c = self.g6_ctx
        # Old TextEdit 0x6a060 pin for Label 0x4061a0 has ratio ~0.969 yet MUST fail
        self.assertGreater(g6.ratio([i.mnemonic for i in c.e.body(0x4061A0)], c.m.mnems(0x6A060)), 0.95)
        with self.assertRaises(AssertionError):
            g6.chk_godot_getter("Label", 0x6A060)(c, 0x4061A0)
        # Swapping Label checker onto Button address 0x407630 MUST fail
        with self.assertRaises(AssertionError):
            g6.chk_godot_getter("Label", 0x69840)(c, 0x407630)
        # Compound cross-type mismatch: EffectType #036 (0x3cb330) with String #035 fields or extractor MUST fail
        with self.assertRaises(AssertionError):
            g6.chk_ser(c, 0x3CB330, g6.x_effect_type, ("room_name",))
        with self.assertRaises(AssertionError):
            g6.chk_ser(c, 0x3CB330, g6.x_str, ("effect_type",))
        # Swapping identical-body 1B enum hash_one #147 AxisMode (0x47dc00) <-> #148 TimeMode (0x47dd60) MUST fail
        with self.assertRaises(AssertionError):
            g6.chk_hash(
                c, 0x47DD60, "8", "AxisMode",
                load_op="movzx eax, byte ptr [rsi]",
                exact_callers=[0x3B0830, 0x43F7C0, 0x492FD0, 0x4C6F40, 0x4D3180, 0x4F90B0],
            )

    # ------------------------------------------------------------------ G6 #216 false mac 0x5642a0 & #012/#013/#115 chains
    def test_g6_216_and_connected_vtable_chains(self):
        """#216 rejects old false mac 0x5642a0 (ToSocketAddrs); #012/#013/#115 reject swapped addresses/vtables."""
        c = self.g6_ctx
        # Prove old cited mac 0x5642a0 was actually String::to_socket_addrs
        self.assertEqual(
            c.m.demangle_all(0x5642A0),
            ["<alloc::string::String as std::net::socket_addr::ToSocketAddrs>::to_socket_addrs"],
        )
        with self.assertRaises(AssertionError):
            g6.chk_expected(c, 0x4FFDB0, mac_va=0x5642A0)
        # True mac 0x195d80 and twin 0x3d0bd0 pass
        facts = g6.chk_expected(c, 0x4FFDB0, mac_va=0x195D80)
        self.assertTrue(any("0x1b4407" in f and "195d80" in f for f in facts))
        g6.chk_expected(c, 0x4FFDB0, mac_va=0x3D0BD0)
        # #012 EntityDrawer checker rejects #013 GraphwarPlane address and swapped vtable slot
        ed_chk = g6.chk_drop_game(
            "entity_drawer::EntityDrawer", 0x404D0, 0.78, 0x951188, 0x4218E0,
            0x4B27A0, "EntityDrawer", 0x4BBCC0, "src/entity_drawer.rs",
        )
        with self.assertRaises(AssertionError):
            ed_chk(c, 0x3B9DC0)
        bad_vt_chk = g6.chk_drop_game(
            "entity_drawer::EntityDrawer", 0x404D0, 0.78, 0x9511C8, 0x4218E0,
            0x4B27A0, "EntityDrawer", 0x4BBCC0, "src/entity_drawer.rs",
        )
        with self.assertRaises(AssertionError):
            bad_vt_chk(c, 0x3B9AF0)
        # #115 ClassId Debug checker rejects another 9B deref thunk (#047 0x3e6140)
        with self.assertRaises(AssertionError):
            g6.chk_classid_debug(c, 0x3E6140)

    # ------------------------------------------------------------------ G1 same-size ICF module swap
    def test_g1_rejects_same_size_icf_module_swap_linux_android_and_windows(self):
        """G1: swapping two 80B ICF-drop modules (Player <-> Soldier) MUST fail Linux, Android, AND Windows."""
        swapped = copy.deepcopy(self.g1_meta)
        p, s = swapped["GraphwarPlayerManager"], swapped["GraphwarSoldierManager"]
        self.assertEqual(p["size"], s["size"])
        # 1. Linux x86 swap
        p["x86"], s["x86"] = s["x86"], p["x86"]
        with self.assertRaises(AssertionError):
            g1.verify_linux(self.g1_ref, swapped, self.g1_tools, self.g1_mac_seqs)
        # 2. Android arm64 swap (previously unverified!)
        swapped_and = copy.deepcopy(self.g1_meta)
        pa, sa = swapped_and["GraphwarPlayerManager"], swapped_and["GraphwarSoldierManager"]
        pa["arm64"], sa["arm64"] = sa["arm64"], pa["arm64"]
        with self.assertRaises(AssertionError):
            g1.verify_android(self.g1_ref, swapped_and, self.g1_tools, self.g1_mac_seqs)
        # 3. Windows mac_reg_seqs swap
        bad_seqs = copy.deepcopy(self.g1_mac_seqs)
        for k in ("client", "server"):
            bad_seqs[k] = [
                "GraphwarSoldierManager" if x == "GraphwarPlayerManager"
                else ("GraphwarPlayerManager" if x == "GraphwarSoldierManager" else x)
                for x in bad_seqs[k]
            ]
        with self.assertRaises(AssertionError):
            g1.verify_windows(self.g1_meta, self.g1_tools, bad_seqs)

    # ------------------------------------------------------------------ G2 mislabeled helper & prologue swap
    def test_g2_rejects_mislabeled_0x509760_and_wrong_niche(self):
        """G2: reverting 0x509760 label to old false Result<EventInfo,Error> OR swapping Option/plain niche MUST fail."""
        fake_audit = object.__new__(g2.Audit)
        fake_audit.lin = self.g2_lin
        # Valid helper label passes
        fake_audit._verify_helper_labels_and_index()
        # Reverting VERIFIED_HELPER_LABELS[0x509760] to the old false label MUST fail
        with mock.patch.dict(
            g2.VERIFIED_HELPER_LABELS,
            {0x509760: "drop_in_place<Result<EventInfo, serde_json::Error>>"},
        ):
            with self.assertRaises(SystemExit):
                fake_audit._verify_helper_labels_and_index()
        # Plain GraphwarGameServer #238 (0x521700) fails Option zero0 niche check
        with self.assertRaises(SystemExit):
            fake_audit.check_struct_invariants({"addr": 0x521700, "niche": "zero0"})
        # Option<GraphwarGameClient> #006 (0x3b7550) fails plain_rc0 check
        with self.assertRaises(SystemExit):
            fake_audit.check_struct_invariants({"addr": 0x3B7550, "niche": "plain_rc0"})
        # Backend 0x3b7dd0 chain: swapping 0x3b76c0 (disc=4 GameServer) <-> 0x3b7920 (disc=2 ReplayPlayer) MUST fail
        fake_audit.mac = g2.Mac()
        fake_audit.win = g2.Windows(g2.WIN_DLL)
        sq0 = g2.SPECS[0]["sq"]
        lo, mo, _, mseq, lseq = sq0
        # Valid 4-platform chain passes
        fake_audit.verify_backend_option_chain(lo, mo, mseq, lseq)
        # Swapping slot 0 (0x3b76c0 disc=4) and slot 2 (0x3b7920 disc=2) MUST fail
        with self.assertRaises(SystemExit):
            fake_audit.verify_backend_option_chain(lo, mo, mseq, [lseq[2], lseq[1], lseq[0], lseq[3]])
        # Swapping macOS Option sequence MUST fail
        with self.assertRaises(SystemExit):
            fake_audit.verify_backend_option_chain(lo, mo, [mseq[1], mseq[0], mseq[2], mseq[3]], lseq)

    # ------------------------------------------------------------------ G3 real FDE & LSDA lpad rejection
    def test_g3_rejects_real_fde_start_and_lsda_landing_pad(self):
        """G3: feeding a real FDE entry (0x47b920) OR an LSDA landing pad (0x47ba87) MUST fail analyze_all."""
        so = g3.find_so()
        # 1. Real FDE entry 0x47b920 violates strict enclosure fs < addr < fe
        with mock.patch.object(g3, "TARGETS", [(999, 0x47B920)]):
            with self.assertRaises(AssertionError):
                g3.analyze_all(so)
        # 2. Real LSDA landing pad 0x47ba87 inside 0x47b920 MUST fail lpad_set check
        with mock.patch.object(g3, "TARGETS", [(999, 0x47BA87)]):
            with self.assertRaises(AssertionError):
                g3.analyze_all(so)

    # ------------------------------------------------------------------ G4 incomplete ICF & wrong #217 caller
    def test_g4_rejects_incomplete_icf_and_non_button_217(self):
        """G4: omitting an ICF member (e.g. ConnectionState in #077 or TeamData in #028) or wrong #217 caller fails."""
        L = self.g4_lin
        # Exercise real g4.mutex_rows with corrupted vtable owner set (dropping ConnectionState 0x9574b0)
        orig_rip = L.rip.get(0x9574B0, [])
        g4.FAILS.clear()
        with mock.patch.dict(L.rip, {0x9574B0: []}):
            g4.mutex_rows(L, {})
        self.assertTrue(any("0x9574b0" in m for m in g4.FAILS), g4.FAILS)
        g4.FAILS.clear()
        self.assertEqual(L.rip.get(0x9574B0, []), orig_rip)

        # Exercise real g4.other_rows with corrupted #217 caller set (injecting non-GraphwarButton caller 0x4500c0)
        orig_refs = L.refs
        def bad_refs(a):
            r = dict(orig_refs(a))
            if a == 0x5010F0:
                r["owners"] = sorted(set(r["owners"]) | {0x4500C0})
            return r
        with mock.patch.object(L, "refs", side_effect=bad_refs):
            g4.other_rows(L, {})
        self.assertTrue(any("217" in m for m in g4.FAILS), g4.FAILS)
        g4.FAILS.clear()

        # Verify #217 subscribers push check rejects a non-GraphwarButton FnMut vtable (0x956120 in 0x4500c0)
        self.assertFalse(g4.verify_217_vtable_push(L, 0x4500C0, 0x956120))
        # Verify #030 Location line check rejects swapping 0x952d70 (:416) <-> 0x952dd0 (:410)
        sc_src = "src/graphwar_shot_calculator.rs"
        g4.verify_030_vt_lines(L, {0x952D70: {(sc_src, 410)}, 0x952DD0: {(sc_src, 416)}})
        self.assertTrue(any("#030 vt 0x952d70" in m for m in g4.FAILS), g4.FAILS)
        g4.FAILS.clear()
        # Verify PoisonError direct-site check rejects omitting 0x9574b0 from #077's vtable set
        g4.verify_poison_call_sites(L, 0x45E530, {0x9574F0, 0x957530})
        self.assertTrue(any("0x45e530" in m for m in g4.FAILS), g4.FAILS)
        g4.FAILS.clear()

    # ------------------------------------------------------------------ G5 same-stride & identical-body swaps
    def test_g5_rejects_same_stride_hash_and_identical_body_swaps(self):
        """G5: swapping same-stride/same-hash_one #068 <-> #072 OR identical-body #172 <-> #174 MUST fail."""
        by_idx = {s.idx: s for s in g5.SPECS}
        ctx, md = self.g5_ctx, self.g5_md
        direct, rips, imms = ctx.index()
        rel_rev: dict[int, list[int]] = {}
        for slot, dest in ctx.rel.items():
            rel_rev.setdefault(dest, []).append(slot)

        # 1. #068 (TurnMode, 24B, hash_one=0x47e020) vs #072 (ViewFunctionMode, 24B, hash_one=0x47e020)
        s068, s072 = by_idx["068"], by_idx["072"]
        self.assertEqual((s068.elem_size, s068.hash_fn), (s072.elem_size, s072.hash_fn))
        swapped_068 = dataclasses.replace(s068, addr=s072.addr, fde_end=s072.fde_end)
        with self.assertRaises(ValueError):
            g5._verify_insert_or_entry(ctx, md, swapped_068, set())

        # 2. #172 (0x4863a0, 3-way ICF (u32, Vec<...>)) vs #174 (0x486990, (u32, String)):
        # Prove they have the EXACT SAME 32B stride and identical machine-code body,
        # yet the REAL g5._verify_closed_callers() verifier rejects swapping #172 onto #174!
        s172, s174 = by_idx["172"], by_idx["174"]
        self.assertEqual(s172.elem_size, s174.elem_size)
        b172 = [i.mnemonic for i in md.disasm(ctx.read(s172.addr, s172.fde_end - s172.addr), s172.addr)]
        b174 = [i.mnemonic for i in md.disasm(ctx.read(s174.addr, s174.fde_end - s174.addr), s174.addr)]
        self.assertEqual(b172, b174)
        # Valid specs pass real closed-caller verifier
        g5._verify_closed_callers(ctx, s172, direct, rips, imms, rel_rev)
        g5._verify_closed_callers(ctx, s174, direct, rips, imms, rel_rev)
        # Swapping s172 onto s174's address MUST fail real g5._verify_closed_callers()
        swapped_172_on_174 = dataclasses.replace(s172, addr=s174.addr, fde_end=s174.fde_end)
        with self.assertRaises(ValueError):
            g5._verify_closed_callers(ctx, swapped_172_on_174, direct, rips, imms, rel_rev)

        # 3. A2: Swapping (macos_symbols, macos_x86_addr) ONLY on identical-body #068<->#072
        #    AND #172<->#174 MUST fail g5._verify_cross_platform() via SVG & macOS caller binding!
        caller_locs = {
            0x3F1D30: "src/graphwar_obstacle_manager.rs",
            0x454020: "src/graphwar_life_manager.rs",
            0x470840: "src/graphwar_game_state_manager.rs",
            0x469220: "src/graphwar_graphics_manager.rs",
            0x519030: "src/graphwar_name_manager.rs",
        }
        swapped_svg_068 = dataclasses.replace(
            s068, macos_symbols=s072.macos_symbols, macos_x86_addr=s072.macos_x86_addr
        )
        with self.assertRaises(ValueError):
            g5._verify_cross_platform(ctx, md, caller_locs, specs=(swapped_svg_068,))
        swapped_sym_172 = dataclasses.replace(
            s172, macos_symbols=s174.macos_symbols, macos_x86_addr=s174.macos_x86_addr, android_icf_addrs=()
        )
        with self.assertRaises(ValueError):
            g5._verify_cross_platform(ctx, md, caller_locs, specs=(swapped_sym_172,))

    # ------------------------------------------------------------------ A2: Symbol-only swaps across G2, G3, G4, G6
    def test_a2_symbol_only_swaps_fail_across_g2_g3_g4_g6(self):
        """A2: Swapping ONLY concrete_symbol / parent name (keeping all binary params intact)
        MUST fail in G2, G3, G4, and G6."""
        # G2: swap ONLY s["sym"] on tw (0x5215a0 Client <-> 0x521700 Server) and sq (0x3b7550 <-> 0x3b7ac0)
        g2_audit = object.__new__(g2.Audit)
        g2_audit.lin = self.g2_lin
        g2_audit.mac = g2.Mac()
        g2_audit.andr = g2.Android(g2.ANDROID_SO)
        g2_audit.win = g2.Windows(g2.WIN_DLL)
        g2_audit.cand = [
            (n, a, g2_audit.mac.trace(a))
            for n, ads in g2_audit.mac.m.names.items()
            for a in ads
        ]
        by_g2 = {s["addr"]: s for s in g2.SPECS}
        bad_tw = dict(by_g2[0x5215A0], sym=by_g2[0x521700]["sym"])
        with self.assertRaises(SystemExit):
            g2_audit.row_tw(bad_tw)
        bad_sq = dict(by_g2[0x3B7550], sym=by_g2[0x3B7AC0]["sym"])
        with self.assertRaises(SystemExit):
            g2_audit.row_sq(bad_sq)
        bad_ch = dict(by_g2[0x400B20], sym="core::ptr::drop_in_place<alloc::string::String>")
        with self.assertRaises(SystemExit):
            g2_audit.row_ch(bad_ch)

        # G3: swap ONLY PARENT_SPECS["name"] between two 80B RefCell vtables (0x47b920 <-> 0x47cef0)
        so = g3.find_so()
        bad_parents = copy.deepcopy(g3.PARENT_SPECS)
        bad_parents[0x47B920]["name"], bad_parents[0x47CEF0]["name"] = (
            bad_parents[0x47CEF0]["name"],
            bad_parents[0x47B920]["name"],
        )
        with mock.patch.object(g3, "PARENT_SPECS", bad_parents):
            with self.assertRaises(AssertionError):
                g3.analyze_all(so)

        # G4: swap ONLY row.sym between #054 (ObstacleData) <-> #135 (TurnData), drop ICF member from #077,
        #     swap by-val #008 <-> by-ref #083, append bogus tag to #043, and tamper #234 Weak crate/module
        g4.FAILS.clear()
        g4_rows, g4_ctx = g4.build(self.g4_lin, return_ctx=True)
        self.assertEqual(g4.FAILS, [])
        self.assertEqual(g4.verify_row_symbols(g4_rows, g4_ctx), [])
        bad_g4 = copy.deepcopy(g4_rows)
        bad_g4["054"].sym, bad_g4["135"].sym = bad_g4["135"].sym, bad_g4["054"].sym
        bad_g4["077"].sym = bad_g4["077"].sym.replace(", bool", "")
        bad_g4["234"].sym = bad_g4["234"].sym.replace("graphwar_play_screen_control", "wrong_mod").replace("alloc::rc::Weak", "alloc::sync::Weak")
        bad_g4["245"].sym = g4_rows["234"].sym
        bad_g4["008"].sym = g4_rows["083"].sym
        bad_g4["043"].sym = g4_rows["043"].sym + " [BOGUS TAG]"
        errs = g4.verify_row_symbols(bad_g4, g4_ctx)
        for tag in ("#054", "#135", "#077", "#234", "#245", "#008", "#043"):
            self.assertTrue(any(tag in e for e in errs), (tag, errs))

        # G6: swap ONLY sym on #055 RawGd<Label> <-> #060 RawGd<Button>, #147 <-> #148, #004 <-> #005,
        #     plus adversarial crate/module swap, primitive generic swap, ICF extra member, and CGU copy tamper
        c = self.g6_ctx
        by_g6 = {r[0]: r for r in g6.ROWS}
        for i1, i2 in (("055", "060"), ("147", "148"), ("004", "005")):
            _, a1, cls1, sub1, _, chk1 = by_g6[i1]
            sym2 = by_g6[i2][4]
            c._pins_for_row = []
            facts1 = chk1(c, a1)
            with self.assertRaises(AssertionError):
                g6.verify_g6_row_symbol(c, i1, a1, cls1, sub1, sym2, facts1)
        for idx_m, old_s, new_s in (
            ("001", "serde_json::", "bogus_json::"),
            ("034", "Vec::<u8>", "Vec::<u16>"),
            ("036", "graphwar_effect_manager", "wrong_mod"),
            ("041", ", u32>", ", u64>"),
            ("061", "LineEdit", "LineEdit / BogusClass"),
            ("048", "CGU copy 1", "CGU copy 99"),
            ("011", "CGU copy 1", "CGU copy 2"),
        ):
            _, am, clsm, subm, symm, chkm = by_g6[idx_m]
            c._pins_for_row = []
            factsm = chkm(c, am)
            with self.assertRaises(AssertionError):
                g6.verify_g6_row_symbol(c, idx_m, am, clsm, subm, symm.replace(old_s, new_s, 1), factsm)

        # G3 + unknown_b_weak + unknown_c_edge sibling/tag swaps
        import unknown_b_weak as ubw
        wctx = ubw.Ctx()
        w_by_addr = {r[1]: r for r in ubw.ROWS}
        for addr_w, bad_sym_w in (
            (0x6F3380, w_by_addr[0x6F3380][5].replace("[openh264-sys2]", "[minimp4]")),
            (0x4D87E0, w_by_addr[0x4D87E0][5].replace("(CGU copy 2)", "[minimp4]")),
        ):
            _, _, _, clsw, subw, _, chkw = w_by_addr[addr_w]
            _, slw, _, fcw = chkw(wctx, addr_w)
            with self.assertRaises(AssertionError):
                ubw.verify_row_symbol_binding(wctx, addr_w, clsw, subw, bad_sym_w, slw, fcw)
        # unknown_c_edge: swapping _aesni_encrypt6 <-> _aesni_encrypt8 parent identities MUST fail
        bad_ce_parents = copy.deepcopy(uce.PARENT_META)
        bad_ce_parents[0x64D4A0]["identity"], bad_ce_parents[0x64D580]["identity"] = (
            bad_ce_parents[0x64D580]["identity"],
            bad_ce_parents[0x64D4A0]["identity"],
        )
        with mock.patch.object(uce, "PARENT_META", bad_ce_parents):
            with self.assertRaises(AssertionError):
                uce.analyze_all(uce.find_so(), uce.find_funcstarts_pkl())

    # ------------------------------------------------------------------ A4: Circularity perturbation & cache invalidation
    def test_a4_non_circular_verifiers_never_read_global_triage(self):
        """A4: Blocking opens of global_triage.tsv MUST NOT break audit194_g2.Linux, unknown_c_mid, or unknown_c_edge.analyze_all."""
        real_open = builtins.open

        def guarded_open(file, *args, **kwargs):
            if "global_triage.tsv" in str(file):
                raise RuntimeError(f"Circular read of global_triage.tsv forbidden: {file}")
            return real_open(file, *args, **kwargs)

        with mock.patch.object(builtins, "open", side_effect=guarded_open):
            lin = g2.Linux()
            self.assertIn(0x4500C0, lin.names)
            mid_rows, mid_stats = ucm.analyze_all(ucm.find_so())
            self.assertEqual(mid_stats["resolved"], 167)
            self.assertEqual(len(mid_rows), 167)
            edge_rows, _ = uce.analyze_all(uce.find_so(), uce.find_funcstarts_pkl())
            self.assertEqual(len(edge_rows), 97)

    def test_a4_c5_preaudit_invariant_under_same_layer_perturbation(self):
        """A4: Deleting and mutating ALL L6-unknown-* & L6-audit194-* rows in a temp global_triage.tsv
        MUST leave unknown_c_edge.analyze_c5_preaudit() output 100% identical."""
        so = uce.find_so()
        pkl = uce.find_funcstarts_pkl()
        baseline_rows, baseline_sum = uce.analyze_c5_preaudit(so, pkl)
        self.assertEqual(len(baseline_rows), 183)

        orig_lines = Path(uce.GT_PATH).read_text(encoding="utf-8").splitlines()
        perturbed = []
        hdr = None
        mutated_n = 0
        v3_n = sites_n = 0
        for line in orig_lines:
            if not line.strip() or line.startswith("#"):
                perturbed.append(line)
                continue
            cells = line.split("\t")
            if hdr is None:
                hdr = cells
                perturbed.append(line)
                continue
            layer = cells[hdr.index("layer")]
            v3_n += layer.startswith("L6-v3-")
            sites_n += layer.startswith("L6-sites-")
            if layer.startswith(("L6-unknown-", "L6-v2-", "L6-v3-", "L6-sites-")):
                mutated_n += 1
                # Delete half, corrupt half to bogus implemented game rows
                if mutated_n % 2 == 0:
                    continue
                cells[hdr.index("cls")] = "implemented"
                cells[hdr.index("module")] = "src/bogus_perturbed.rs"
                cells[hdr.index("name")] = "BOGUS_PERTURBED"
            elif layer.startswith("L6-audit194-"):
                mutated_n += 1
                cells[hdr.index("cls")] = "implemented"
                cells[hdr.index("module")] = "src/bogus_audit194.rs"
            perturbed.append("\t".join(cells))
        self.assertEqual((v3_n, sites_n), (1662, 176))
        self.assertEqual(mutated_n, 194 + 379 + 936 + v3_n + sites_n)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_gt = Path(tmp) / "global_triage.tsv"
            tmp_gt.write_text("\n".join(perturbed) + "\n", encoding="utf-8")
            with mock.patch.object(uce, "GT_PATH", str(tmp_gt)):
                pert_rows, pert_sum = uce.analyze_c5_preaudit(so, pkl)
        self.assertEqual(pert_rows, baseline_rows)
        self.assertEqual(pert_sum, baseline_sum)

    def test_a4_addr_probe_cache_invalidates_stale_sha256_and_legacy_key(self):
        """A4: Stale/corrupt cache keys in addr_probe.Ctx.index() MUST be rejected and recomputed."""
        ctx = ap.Ctx(str(g5.LINUX_SO))
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "probe_index.pkl"
            # Write a poisoned cache entry with wrong SHA-256 key
            with cache_file.open("wb") as fh:
                pickle.dump(("v2:0000000000000000:1", ({}, {}, {})), fh)
            calls, rip, imm = ctx.index(cache=str(cache_file))
            # Must NOT have returned empty poisoned dicts; positive GOT control 0x9bac98 must have real RIP refs!
            self.assertIn(0x3C30C1, rip.get(0x9BAC98, []))
            self.assertTrue(len(calls) > 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
