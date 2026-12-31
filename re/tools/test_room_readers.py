"""Portable checks for archived room readers and both port protocols."""

from csv import DictReader
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_port_history as ports
import room_reader_history as readers


def port_rows():
    header, *data = ports.TABLE.read_text("ascii").splitlines()
    if header.split("\t") != ports.FIELDS:
        raise ValueError("port headers")
    return [tuple(r.split("\t")) for r in data]


def reader_rows():
    with readers.TABLE.open(encoding="ascii", newline="") as file:
        return list(DictReader(file, delimiter="\t"))


class PortHistory(unittest.TestCase):
    def test_release_boundaries(self):
        rows = port_rows()
        ports.validate(rows)
        self.assertEqual(sum(row[2] == "poll" for row in rows), 16)
        self.assertEqual(sum(row[2] == "channel" for row in rows), 25)
        data = {(r[0], r[1]): dict(zip(ports.FIELDS, r)) for r in rows}
        self.assertEqual(data["l60", "x86_64"]["print175"], "0x44f480")
        self.assertEqual(data["w60", "x86_64"]["free_input"], "0x16fcdb")
        self.assertEqual(data["a60", "arm64"]["name_format"], "0x4832dc")
        self.assertEqual(
            ports.template(164),
            b"\x01[\xc0$] src/graphwar_game_server.rs:164 - \xc0\x01\n\0",
        )

    def test_duplicate_arch_and_incompatible_columns(self):
        rows = port_rows()
        with self.assertRaises(ValueError):
            ports.validate([*rows[:-1], rows[0]])
        for tag, key, value in [
            ("w45", "recv", "0x105970"),
            ("m50", "sleep", "-"),
            ("l53a", "stop", "-"),
            ("w53b", "drop", "0x0"),
            ("a60", "writes", "rx,channel,clear"),
            ("m60", "trials", "15"),
        ]:
            with self.subTest(tag=tag, key=key):
                rows = port_rows()
                i = next(i for i, row in enumerate(rows) if row[0] == tag)
                changed = list(rows[i])
                changed[ports.FIELDS.index(key)] = value
                rows[i] = tuple(changed)
                with self.assertRaises(ValueError):
                    ports.validate(rows)


class ReaderHistory(unittest.TestCase):
    def test_lock_and_copy_sites(self):
        rows = reader_rows()
        readers.validate(rows)
        target = next(row for row in rows if row["build"] == "w60")
        self.assertEqual(
            (target["get_first_dst"], target["get_last_dst"]), ("0x16f8b5", "0x16f8e0")
        )
        self.assertEqual([len(readers.ROLES[k]) for k in ("get", "query")], [27, 12])
        self.assertEqual(len(set(r["trace"] for r in rows)), 9)
        self.assertTrue(all(len(bytes.fromhex(r["trace"])) == 32 for r in rows))

    def test_impossible_read_history(self):
        rows = reader_rows()
        with self.assertRaises(ValueError):
            readers.validate(rows[:-1])
        for change in [
            {"cases": "4"},
            {"get_size": "909"},
            {"getF_line": "190:67"},
            {"get_first_dst": "0x16f920"},
            {"get_last_dst": "0x16f8f6"},
            {"get_F_release": "0x16f919"},
            {"query_read": "0x16fde3"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                readers.validate(
                    [r | change if r["build"] == "w60" else r for r in rows]
                )


if __name__ == "__main__":
    unittest.main()
