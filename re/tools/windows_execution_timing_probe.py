#!/usr/bin/env python3
"""Verify frozen Windows execution timing evidence without Cargo or Godot.

Run with Python -I. The default `verify` command writes no files, including .pyc.
It reuses windows_path_probe.Oracle, verifies the original DLL SHA256, runs its
ABI smoke controls, then calls the original evaluator/sampler. It compares full
point counts, first strict-radius hit indices, retained endpoint bits, and wire
A/D/E ticks. T and finish are instruction-derived, not observed execute_results
outputs. The reverse empty ODE prefix is identified by the captured exact stop
point; this tool does not execute an obstacle mask, LifeManager, or whole GSM.
Hole H uses the zero-based obstacle-stop index, while explosion E uses retained
point count L=Istop+1. --static-only checks original byte/range hashes and boundary
arithmetic without loading the DLL or repeating the three sampler cases. Static
anchors also verify actual-fire flag38=1 and raw sample coordinates for both
HoleRecord/scratch circles and execute_results ExplosionEffect endpoints.
--sort-only directly calls the separately SHA-pinned original small sorter on
opaque32-byte records after two ABI controls; it never calls the dedup consumer.
"""
import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
MASK = 0xFFFF_FFFF


def load_oracle_module():
    # -I deliberately omits the script directory from sys.path. Load this one
    # known local module explicitly, without importing from a specimen folder.
    spec = importlib.util.spec_from_file_location(
        "windows_path_probe", ROOT / "tools/windows_path_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rva_bytes(image, rva, length):
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    section_count = struct.unpack_from("<H", image, pe + 6)[0]
    optional_size = struct.unpack_from("<H", image, pe + 20)[0]
    sections = pe + 24 + optional_size
    for index in range(section_count):
        _, address, raw_size, raw_offset = struct.unpack_from(
            "<IIII", image, sections + 40 * index + 8)
        if address <= rva and rva + length <= address + raw_size:
            offset = raw_offset + rva - address
            return image[offset:offset + length]
    raise ValueError("instruction RVA not backed by file data: %#x" % rva)


def u32(value):
    return value & MASK


def schedule(tick, lengths):
    # Present zero-length Vecs still contribute; an absent Vec is not in lengths.
    return max([u32(tick + 1)] +
               [u32(tick + 120 + (length & MASK) // 30) for length in lengths])


class Verifier:
    def __init__(self, truth, module):
        self.truth = truth
        self.module = module
        self.checks = 0
        self.sources = {}

    def equal(self, name, actual, expected):
        self.checks += 1
        if actual != expected:
            raise ValueError("%s: actual=%r expected=%r" % (name, actual, expected))

    def hex_point(self, point):
        return ["%016x" % value for value in point]

    def float_bits(self, values):
        return ["%016x" % self.module.bits(value) for value in values]

    def event(self, rows, line, name):
        row = rows[line - 1]
        body = row.get("event", row)
        self.equal("capture line %d event" % line, list(body), [name])
        return body[name]

    def bracket(self, rows, line, value, label):
        ticks = [(index + 1, row.get("event", row)["TickReply"]["current_tick"])
                 for index, row in enumerate(rows)
                 if "TickReply" in row.get("event", row)]
        before = next((item for item in reversed(ticks) if item[0] < line), None)
        after = next((item for item in ticks if item[0] > line), None)
        if before is not None:
            self.equal(label + " >= preceding TickReply", value >= before[1], True)
        if after is not None:
            self.equal(label + " <= following TickReply", value <= after[1], True)
        return {"preceding_tick_reply": before, "following_tick_reply": after,
                "checked_value": value,
                "grade": "capture-order interval, not an exact server call tick"}

    def verify_sources(self):
        for name, source in self.truth["sources"].items():
            raw = (ROOT / source["path"]).read_bytes()
            self.equal(name + " capture SHA256", hashlib.sha256(raw).hexdigest(),
                       source["sha256"])
            rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
            self.sources[name] = rows
            snapshot = source["obstacle_snapshot"]
            clear = snapshot["clear_line"]
            self.event(rows, clear, "ClearObstacles")
            last_clear = max(index + 1 for index, row in
                             enumerate(rows[:snapshot["before_line"] - 1])
                             if "ClearObstacles" in row)
            self.equal(name + " last obstacle clear", last_clear, clear)
            first, last = snapshot["add_lines"]
            circles = [self.event(rows, line, "AddObstacle")
                       for line in range(first, last + 1)]
            actual = [self.float_bits([c["pos_x"], c["pos_y"], c["radius"]])
                      for c in circles]
            expected = [self.float_bits(circle) for circle in snapshot["circles"]]
            self.equal(name + " full captured obstacle snapshot", actual, expected)
            self.equal(name + " no later obstacle mutations before shot",
                       [i + 1 for i, row in enumerate(rows[last:snapshot["before_line"] - 1], last)
                        if any(key in row for key in
                               ("AddObstacle", "ClearObstacles", "DestroyObstacle"))], [])

    def verify_instruction_bytes(self, image):
        groups = [self.truth["timing_instruction_bytes"],
                  self.truth["life_manager_appendix"]["instruction_bytes"],
                  self.truth["obstacle_scheduling_appendix"]["instruction_bytes"],
                  self.truth["small_sorter_probe"]["instruction_bytes"],
                  self.truth["batch_sample_interleaving_appendix"]["instruction_bytes"],
                  self.truth["wire_life_info_appendix"]["instruction_bytes"],
                  self.truth["wire_tick_reply_appendix"]["instruction_bytes"]]
        for anchors in groups:
            for anchor in anchors:
                expected = bytes.fromhex(anchor["bytes"])
                actual = rva_bytes(image, int(anchor["rva"], 16), len(expected))
                self.equal("original bytes " + anchor["rva"], actual.hex(), expected.hex())
        for function in self.truth["obstacle_scheduling_appendix"]["function_range_hashes"]:
            begin, end = (int(value, 16) for value in function["range_rva"])
            actual = hashlib.sha256(rva_bytes(image, begin, end - begin)).hexdigest()
            self.equal("complete function bytes " + function["name"], actual, function["sha256"])
        sorter = self.truth["small_sorter_probe"]
        begin, end = (int(value, 16) for value in sorter["body_range_rva"])
        digest = hashlib.sha256(rva_bytes(image, begin, end - begin)).hexdigest()
        self.equal("small sorter complete body SHA256", digest, sorter["body_sha256"])
        batch = self.truth["batch_sample_interleaving_appendix"]
        begin, end = (int(value, 16) for value in batch["body_range_rva"])
        digest = hashlib.sha256(rva_bytes(image, begin, end - begin)).hexdigest()
        self.equal("batch calculator complete body SHA256", digest, batch["body_sha256"])
        for key in ("wire_life_info_appendix", "wire_tick_reply_appendix"):
            appendix = self.truth[key]
            dispatch = appendix["dispatch"]
            relative = struct.unpack("<i", rva_bytes(image, int(dispatch["entry_rva"], 16), 4))[0]
            self.equal(appendix["event"] + " branch target", int(dispatch["table_rva"], 16) + relative,
                       int(dispatch["branch_rva"], 16))
        tick_reply = self.truth["wire_tick_reply_appendix"]
        begin, end = (int(value, 16) for value in tick_reply["normal_branch_range_rva"])
        digest = hashlib.sha256(rva_bytes(image, begin, end - begin)).hexdigest()
        self.equal("TickReply normal branch SHA256", digest, tick_reply["normal_branch_sha256"])
        return sum(map(len, groups))

    def verify_small_sorter(self, oracle):
        import ctypes as C

        spec = self.truth["small_sorter_probe"]
        sorter = C.CFUNCTYPE(None, C.c_void_p, C.c_size_t, C.c_size_t, C.c_void_p)(
            oracle.library._handle + int(spec["rva"], 16))
        low_base, high_base = (int(spec[key], 16) for key in
                               ("opaque_tail_low_base", "opaque_tail_high_base"))
        guard = spec["canaries"]
        before = bytes.fromhex(guard["before_value_hex"]) * guard["before_bytes"]
        after = bytes.fromhex(guard["after_value_hex"]) * guard["after_bytes"]

        def run(case, grade):
            rows = case["input"]
            if not 1 < len(rows) < 21:
                raise ValueError("small sorter only accepts these guarded probes with 1<len<21")
            records = [(marker, struct.pack("<QIIQQ", int(tag, 16), entity, index,
                                           low_base + marker, high_base + marker))
                       for tag, entity, index, marker in rows]
            by_marker = dict(records)
            self.equal(case["name"] + " distinct opaque markers", len(by_marker), len(rows))
            original = b"".join(record for _, record in records)
            storage = C.create_string_buffer(before + original + after)
            dummy = C.c_uint8(0)
            sorter(C.addressof(storage) + len(before), len(rows), 1, C.byref(dummy))
            result = bytes(storage.raw[len(before):len(before) + len(original)])
            self.equal(case["name"] + " before canary", storage.raw[:len(before)], before)
            self.equal(case["name"] + " after canary",
                       storage.raw[len(before) + len(original):len(before) + len(original) + len(after)], after)
            markers = [struct.unpack_from("<Q", result, offset + 16)[0] - low_base
                       for offset in range(0, len(result), 32)]
            self.equal(case["name"] + " native output marker order", markers,
                       case["expected_output_markers"])
            expected = b"".join(by_marker[marker] for marker in case["expected_output_markers"])
            self.equal(case["name"] + " exact32-byte records including opaque tails", result, expected)
            return {"name": case["name"], "grade": grade, "output_markers": markers,
                    "canaries": "PASS", "full_record_copies": "PASS"}

        # An exception from either positive control prevents all non-control calls.
        if len(spec["positive_controls"]) != 2:
            raise ValueError("exactly two sorter ABI positive controls are required")
        results = [run(case, "direct-original-ABI-positive-control")
                   for case in spec["positive_controls"]]
        results.extend(run(case, "direct-original-small-sorter") for case in spec["cases"])
        return results

    def first_hit(self, points, target, radius):
        tx, ty = target
        for index, (xb, yb) in enumerate(points):
            dx, dy = self.module.number(xb) - tx, self.module.number(yb) - ty
            if math.sqrt(dx * dx + dy * dy) < radius:
                return index
        return None

    def negatives(self, oracle, case, expected, target, radius, positive_points):
        m = self.module
        controls = case["negative_controls"]
        tokens = [(tag, int(raw, 16)) for tag, raw in case["raw_tokens"]]
        start = [m.number(int(raw, 16)) for raw in case["start_bits"]]
        step = m.number(int(case["step_bits"], 16))
        raw_points = oracle.path(tokens, *start, step, case["flip"], case["ode"])
        self.equal("Normal raw negative L", len(raw_points), controls["uncorrected"]["full_length"])
        self.equal("Normal raw negative end bits", self.hex_point(raw_points[-1]),
                   controls["uncorrected"]["end_bits"])
        self.equal("raw is not the corrected path", raw_points == positive_points, False)
        value_bits, consumed = oracle.eval(tokens, *start, 0.0)
        self.equal("raw evaluator prefix AST consumed", consumed, len(tokens))
        constant = start[1] - m.number(value_bits)
        negative = controls["unrounded"]
        self.equal("unrounded c bits", "%016x" % m.bits(constant), negative["constant_bits"])
        unrounded = [(3, 0)] + tokens + [(17, m.bits(constant))]
        points = oracle.path(unrounded, *start, step, case["flip"], case["ode"])
        self.equal("Normal unrounded negative L", len(points), negative["full_length"])
        index = self.first_hit(points, target, radius)
        self.equal("Normal unrounded negative I", index, negative["first_hit_index"])
        self.equal("Normal unrounded negative end bits", self.hex_point(points[-1]), negative["end_bits"])
        self.equal("unrounded preserves terminal x", points[-1][0], positive_points[-1][0])
        self.equal("unrounded terminal y must differ", points[-1][1] == positive_points[-1][1], False)
        return {"raw_L": len(raw_points), "raw_end_bits": self.hex_point(raw_points[-1]),
                "unrounded_c_bits": "%016x" % m.bits(constant), "unrounded_L": len(points),
                "unrounded_I": index, "unrounded_end_bits": self.hex_point(points[-1]),
                "negative_controls_detected": True}

    def verify_case(self, oracle, case):
        m = self.module
        label = case["id"]
        rows = self.sources[case["source"]]
        capture = case["capture"]
        observed = case["observed_wire"]
        expected = case["expected_sampler"]
        info = self.event(rows, capture["function_info_line"], "FunctionInfo")
        self.equal(label + " captured raw text", info["function"], case["raw_function"])
        self.equal(label + " captured corrected text", info["corrected_function"],
                   case["corrected_function"])
        self.equal(label + " captured owner", info["owner_id"], case["owner_id"])
        start = [m.number(int(raw, 16)) for raw in case["start_bits"]]
        shooter = self.event(rows, capture["shooter_pos_line"], "PosInfo")
        self.equal(label + " shooter identity", shooter["entity_id"], case["owner_id"])
        self.equal(label + " captured start bits", self.float_bits([shooter["pos_x"], shooter["pos_y"]]),
                   case["start_bits"])
        tokens = [(tag, int(raw, 16)) for tag, raw in case["tokens"]]
        step = m.number(int(case["step_bits"], 16))
        self.equal(label + " sampler step bits", case["step_bits"], self.truth["specimen"]["sampler_step_bits"])
        points = oracle.path(tokens, *start, step, case["flip"], case["ode"])
        self.equal(label + " original full sample L", len(points), expected["full_length"])
        self.equal(label + " original full end bits", self.hex_point(points[-1]), expected["full_end_bits"])
        self.equal(label + " original first point", self.hex_point(points[0]), case["start_bits"])
        explosion = self.event(rows, capture["explosion_line"], "EffectInfo")
        self.equal(label + " explosion effect type", explosion["effect_type"], "ExplosionEffect")
        captured_end_bits = (m.bits(explosion["pos_x"]), m.bits(explosion["pos_y"]))
        if "capture_stop_index" in expected:
            matches = [index for index, point in enumerate(points) if point == captured_end_bits]
            self.equal(label + " captured stop identifies exact native index", matches,
                       [expected["capture_stop_index"]])
            retained = points[:matches[0] + 1]
        else:
            retained = points
        self.equal(label + " retained L", len(retained), expected["retained_length"])
        self.equal(label + " retained end bits", self.hex_point(retained[-1]), expected["retained_end_bits"])
        self.equal(label + " wire explosion position bits", self.hex_point(captured_end_bits),
                   expected["retained_end_bits"])
        function_points = self.event(rows, capture["function_points_line"], "FunctionPoints")
        self.equal(label + " FunctionPoints owner", function_points["owner_id"], case["owner_id"])
        self.equal(label + " FunctionPoints start", self.float_bits([
            function_points["start_x"], function_points["start_y"]]), case["start_bits"])
        self.equal(label + " FunctionPoints end x bits", "%016x" % m.bits(function_points["end_x"]),
                   expected["retained_end_bits"][0])
        active = self.event(rows, capture["active_line"], "FunctionActive")
        self.equal(label + " FunctionActive owner", active["owner_id"], case["owner_id"])
        self.equal(label + " observed A", active["active_tick"], observed["activation_tick"])
        tick = u32(active["active_tick"] - 60)
        self.equal(label + " derived execution T", tick, case["derived"]["execution_tick"])
        self.equal(label + " A=T+60", u32(tick + 60), active["active_tick"])
        explosion_tick = u32(tick + 60 + (len(retained) & MASK) // 30)
        self.equal(label + " derived E matches captured tick", explosion_tick, explosion["start_tick"])
        self.equal(label + " observed E", explosion["start_tick"], observed["explosion_tick"])
        result = {"id": label, "original_sampler_L": len(points), "retained_L": len(retained),
                  "full_end_bits": self.hex_point(points[-1]), "retained_end_bits": self.hex_point(retained[-1]),
                  "observed_wire_A": active["active_tick"], "observed_wire_E": explosion["start_tick"],
                  "derived_T": tick, "derived_own_finish_candidate": u32(tick + 120 + (len(retained) & MASK) // 30),
                  "execution_tick_capture_interval": self.bracket(
                      rows, capture["active_line"], tick, label + " execution T")}
        if "own_finish_candidate" in case["derived"]:
            self.equal(label + " own finish candidate", result["derived_own_finish_candidate"],
                       case["derived"]["own_finish_candidate"])
        if "target_id" in case:
            target = self.event(rows, capture["target_pos_line"], "PosInfo")
            self.equal(label + " target identity", target["entity_id"], case["target_id"])
            target_xy = [target["pos_x"], target["pos_y"]]
            self.equal(label + " target position bits", self.float_bits(target_xy), case["target_bits"])
            self.equal(label + " target radius bits", "%016x" % m.bits(target["radius"]), case["target_radius_bits"])
            index = self.first_hit(retained, target_xy, target["radius"])
            self.equal(label + " strict first hit I", index, expected["first_hit_index"])
            self.equal(label + " exact hit point bits", self.hex_point(retained[index]), expected["hit_point_bits"])
            death_tick = u32(tick + 60 + index // 30)
            life = self.event(rows, capture["life_queued_line"], "LifeQueuedDeath")
            self.equal(label + " queued victim", life["entity_id"], case["target_id"])
            self.equal(label + " observed D", life["tick"], observed["death_tick"])
            self.equal(label + " D=T+60+floor(I/30)", death_tick, life["tick"])
            death_effect = self.event(rows, capture["death_effect_line"], "EffectInfo")
            self.equal(label + " death effect type", death_effect["effect_type"], "DeathEffect")
            self.equal(label + " death effect future start", death_effect["start_tick"], death_tick)
            self.equal(label + " death effect position", self.float_bits([
                death_effect["pos_x"], death_effect["pos_y"]]), case["target_bits"])
            life_info = self.event(rows, capture["life_info_line"], "LifeInfo")
            self.equal(label + " eventual LifeInfo identity", life_info["entity_id"], case["target_id"])
            self.equal(label + " eventual LifeInfo alive", life_info["alive"], False)
            result.update(derived_I=index, observed_wire_D=life["tick"],
                          hit_point_bits=self.hex_point(retained[index]),
                          death_capture_interval=self.bracket(rows, capture["life_info_line"],
                                                              death_tick, label + " death D"))
            if "negative_controls" in case:
                result["negative_controls"] = self.negatives(
                    oracle, case, expected, target_xy, target["radius"], points)
        else:
            queue = self.event(rows, capture["queue_destroy_line"], "QueueDestroyObstacle")
            destroy = self.event(rows, capture["destroy_line"], "DestroyObstacle")
            for name, body in (("queued hole", queue), ("actual hole", destroy)):
                self.equal(label + " " + name + " position bits", self.float_bits([
                    body["pos_x"], body["pos_y"]]), expected["retained_end_bits"])
            self.equal(label + " queued hole tick", queue["tick"], observed["hole_tick"])
            hole_tick = u32(tick + 60 + (expected["capture_stop_index"] & MASK) // 30)
            self.equal(label + " H=T+60+floor(Istop/30)", queue["tick"], hole_tick)
            circle = self.event(rows, capture["related_obstacle_line"], "AddObstacle")
            result.update(capture_stop_index=expected["capture_stop_index"],
                          derived_hole_tick=hole_tick,
                          observed_wire_hole_tick=queue["tick"], related_obstacle=circle,
                          hole_capture_interval=self.bracket(rows, capture["destroy_line"],
                                                             queue["tick"], label + " hole"),
                          retention_grade=case["retention_boundary"])
        return result

    def verify_arithmetic_controls(self):
        for control in self.truth["arithmetic_controls"]:
            self.equal("wrapping activation control", u32(control["T"] + 60), control["activation"])
            self.equal("unsigned max / zero Vec control", schedule(control["T"], control["present_lengths"]),
                       control["finish"])
        for control in self.truth["hole_explosion_boundary_controls"]:
            tick, index, length = control["T"], control["stop_index"], control["retained_L"]
            hole = u32(tick + 60 + (index & MASK) // 30)
            explosion = u32(tick + 60 + (length & MASK) // 30)
            self.equal("retained L includes stop sample", length, index + 1)
            self.equal("hole uses stop index", hole, control["hole"])
            self.equal("explosion uses retained L", explosion, control["explosion"])
            self.equal("wrapping E-H boundary difference", u32(explosion - hole),
                       control["E_minus_H_wrapping"])
        return self.truth["hole_explosion_boundary_controls"]

    def verify(self, oracle):
        self.verify_sources()
        results = [self.verify_case(oracle, case) for case in self.truth["cases"]]
        for case, result in zip(self.truth["cases"], results):
            members = [r for c, r in zip(self.truth["cases"], results)
                       if c["source"] == case["source"] and r["derived_T"] == result["derived_T"]]
            finish = schedule(result["derived_T"], [r["retained_L"] for r in members])
            expected = case["derived"].get("finish_tick", case["derived"].get("shared_batch_finish_tick"))
            self.equal(case["id"] + " derived shared finish", finish, expected)
            ending = self.event(self.sources[case["source"]], case["capture"]["ending_line"], "GameStateInfo")
            self.equal(case["id"] + " captured ending state", ending["game_state"], "EndingGame")
            result["derived_shared_finish"] = finish
            result["finish_capture_interval"] = self.bracket(
                self.sources[case["source"]], case["capture"]["ending_line"], finish,
                case["id"] + " finish")
        self.verify_arithmetic_controls()
        return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="verify", choices=["verify"])
    parser.add_argument("--original", type=Path, default=REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll")
    parser.add_argument("--fixture", type=Path, default=ROOT / "fixtures/windows_execution_timing_truth.json")
    parser.add_argument("--json", action="store_true", help="print full verification report to stdout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--static-only", action="store_true",
                      help="verify SHA, instruction bytes/function hashes and arithmetic controls without loading the DLL or repeating sampler cases")
    mode.add_argument("--sort-only", action="store_true",
                      help="after SHA/body/ABI controls, directly verify only the original small sorter (no timing sampler case repetition)")
    args = parser.parse_args(argv)
    truth = json.loads(args.fixture.read_text(encoding="utf-8"))
    module = load_oracle_module()
    verifier = Verifier(truth, module)
    verifier.equal("fixture original SHA contract", truth["specimen"]["sha256"], module.ORIGINAL_SHA256)
    image = args.original.read_bytes()
    verifier.equal("original DLL SHA256", hashlib.sha256(image).hexdigest(), module.ORIGINAL_SHA256)
    anchors = verifier.verify_instruction_bytes(image)
    sorter_results = []
    if args.static_only:
        verifier.verify_arithmetic_controls()
        results = []
    else:
        # Recorded function hashes are checked before creating native callables.
        # Oracle independently refuses the wrong SHA before loading its DLL.
        oracle = module.Oracle(args.original)
        oracle.smoke()
        if args.sort_only:
            sorter_results = verifier.verify_small_sorter(oracle)
            results = []
        else:
            results = verifier.verify(oracle)
    report = {"status": "PASS", "original_sha256": module.ORIGINAL_SHA256,
              "mode": "static-only" if args.static_only else "small-sorter" if args.sort_only else "full-sampler",
              "sorter_cases": sorter_results,
              "abi_smoke": "NOT RUN (no DLL loading)" if args.static_only else "PASS",
              "instruction_byte_anchors": anchors,
              "checks": verifier.checks, "cases": results,
              "hole_explosion_boundary_controls": truth["hole_explosion_boundary_controls"],
              "evidence_grades": truth["evidence_grades"], "limitations": truth["limitations"]}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("PASS original SHA256 %s" % module.ORIGINAL_SHA256)
        print("PASS %d original instruction anchors; queue/small-sorter/batch/TickReply range SHA256; %d checks" % (anchors, verifier.checks))
        if args.sort_only:
            print("PASS Oracle.smoke, then two sorter ABI positive controls before comparison cases")
            for result in sorter_results:
                print("PASS %s output_markers=%s canaries=%s full32Bcopies=%s" % (
                    result["name"], result["output_markers"], result["canaries"], result["full_record_copies"]))
            print("Scope: direct original small sorter only, len<21; dedup consumer is static evidence. No files written.")
            return 0
        print("PASS 8 hole/explosion boundary controls: Istop 29/30/59/60 with normal and wrapping T")
        if args.static_only:
            print("Static-only: no DLL loading, ABI smoke or sampler cases repeated. No files written.")
            return 0
        print("PASS Oracle.smoke")
        for result in results:
            print("PASS %s L=%d retainedL=%d I=%s A=%d D=%s E=%d derivedT=%d derivedFinish=%d" % (
                result["id"], result["original_sampler_L"], result["retained_L"],
                result.get("derived_I", "none"), result["observed_wire_A"],
                result.get("observed_wire_D", "none"), result["observed_wire_E"],
                result["derived_T"], result["derived_shared_finish"]))
        print("PASS Normal raw-L1 and unrounded-c wrong-terminal-y negative controls")
        print("Scope: original sampler/evaluator + frozen captures + static byte anchors; no whole GSM or mask execution.")
        print("T/finish are derived; reverse retainedL is an exact captured-stop/sample-prefix cross-check. No files written.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, IndexError, OSError) as error:
        print("FAIL " + str(error), file=sys.stderr)
        sys.exit(1)
