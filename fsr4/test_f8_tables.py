# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic F8 layout and independent wire format checks."""
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import f8_tables as f8

BASE = 33734560
REL = 475216 + 34074896 + 46374352 - 46362896
BIAS = 475216 + 16384


def fixture():
    data = bytearray(REL + 318936)
    data[:4] = b"\x7fELF"
    data[64:68] = b"w_x\0"
    cursor = REL

    def pointer(slot, address):
        nonlocal cursor
        struct.pack_into("<QQq", data, cursor, slot - BIAS, 8, address - BIAS)
        cursor += 24

    for i in range(87):
        p = BASE + 29312 + 24*i
        pointer(p, 64)
        pointer(p+8, 128 + i*4)
        struct.pack_into("<I", data, p+16, 4)
        struct.pack_into("<I", data, 128 + i*4, i+1)
    for i in range(65):
        struct.pack_into("<9I", data, 1024 + 36*i, 0x07230203, 0x10500, i, 2, 0,
                         (4 << 16) | 71, 1, 33, 7)
    seq = 0
    for i in range(24):
        v = BASE + 1168*i
        family = i // 12
        pointer(v, 64)
        pointer(v+8, 64)
        struct.pack_into("<7I", data, v+16, family, i+1, 16, 8, 8, 256, 13+family)
        for j in range(13+family):
            p = v + 48 + 80*j
            pointer(p, 64)
            pointer(p+8, 1024 + 36*(seq % 65))
            struct.pack_into("<4IHBB", data, p+16, 9, 1, 1, 1, 7, 0, 11 + seq % 87)
            seq += 1
    return data


def check_pack(raw, family):
    magic, version, kind, length, checksum = struct.unpack_from("<8sIIQQ", raw)
    if (magic, version, kind) != (b"F4PS5B01", 1, family) or length != len(raw)-32:
        raise ValueError("header")
    h = 0xcbf29ce484222325
    for byte in raw[32:]:
        h = (h ^ byte) * 0x100000001b3 % (1 << 64)
    if h != checksum:
        raise ValueError("checksum")


class F8Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.source = Path(tmp.name) / "fake.elf"
        data = fixture()
        cls.source.write_bytes(data)
        cls.digest = hashlib.sha256(data).hexdigest()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "out"
        for mock in (patch.dict(os.environ, F4_NT="0"), patch.object(f8, "EXPECTED_F8_SHA256", self.digest)):
            mock.start()
            self.addCleanup(mock.stop)

    def cli(self, *args):
        with patch.object(sys, "argv", ["f8", "--f8-elf", str(self.source), "-o", str(self.dest), *args]):
            f8.main()

    def test_verify_only(self):
        self.cli("--verify-only")
        self.assertFalse(self.dest.exists())

    def test_extract(self):
        self.dest.mkdir()
        for suffix in ("exp", "rcas", "hist"):
            (self.dest / f"f4_{suffix}.spv").write_bytes(bytes(4))
        self.cli("--no-header")
        header = self.dest / "fsr4_f4_data.h"
        self.assertFalse(header.exists())
        self.cli()
        self.assertIn("f8_w_1[2]={48u,48u}", header.read_text())
        for i, kind in enumerate(("lite", "full")):
            raw = (self.dest / f"fsr4-f8-{kind}.f4bin").read_bytes()
            check_pack(raw, i)
            self.assertEqual(len(raw), 32 + 87*16 + 64*48 + 36)
            self.assertEqual(raw[32:52], b"\1" + bytes(15) + b"\2" + bytes(3))
            self.assertEqual(raw[32+87*16:36+87*16], b"\3\2#\7")
            for pos in (0, 8, 12, 16, 24, -1):
                bad = bytearray(raw)
                bad[pos] ^= 1
                with self.assertRaises(ValueError):
                    check_pack(bad, i)

    def test_family_membership_and_offsets(self):
        self.dest.mkdir()
        rows = []
        f8.write_packs(self.dest, rows, {"a": b"lite", "b": b"full", "c": b"both"},
                       [{"a", "c"}, {"b", "c"}])
        for family, name in enumerate(("lite", "full")):
            raw = (self.dest / f"fsr4-f8-{name}.f4bin").read_bytes()
            check_pack(raw, family)
            self.assertEqual(raw[32:], name.encode() + bytes(12) + b"both")
        self.assertIn("static const uint32_t a[2]={32u,0u};", rows)
        self.assertIn("static const uint32_t b[2]={0u,32u};", rows)

    def test_missing(self):
        with self.assertRaises(FileNotFoundError):
            f8.generate_f8(self.dest, self.dest)

    def test_corrupt_input(self):
        bad = self.dest.parent / "bad"
        data = bytearray(self.source.read_bytes())
        for pos in (0, 128, None):
            if pos is None:
                data.pop()
            else:
                data[pos] ^= 1
            bad.write_bytes(data)
            if pos is not None:
                data[pos] ^= 1
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                f8.generate_f8(bad, self.dest)
        self.assertFalse(self.dest.exists())

    def test_malformed_tables(self):
        bad = self.dest.parent / "bad"
        for pos, reason in ((1024, "shader header"), (BASE+16, "variant header"),
                            (BASE+80, "binding mismatch"), (BASE+83, "descriptor role"),
                            (BASE+29328, "extent"), (1046, "instruction")):
            data = bytearray(self.source.read_bytes())
            data[pos] = 255
            bad.write_bytes(data)
            with patch.object(f8, "EXPECTED_F8_SHA256", hashlib.sha256(data).hexdigest()):
                with self.assertRaisesRegex(ValueError, reason):
                    f8.generate_f8(bad, self.dest, verify_only=True)
        self.assertFalse(self.dest.exists())

    def test_atomic_failure(self):
        self.dest.mkdir()
        target = self.dest / "fsr4-f8-lite.f4bin"
        target.write_bytes(b"old")
        with patch.object(os, "replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
                f8.write_packs(self.dest, [], {"x": b"data"}, [{"x"}, set()])
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(list(self.dest.iterdir()), [target])


if __name__ == "__main__":
    unittest.main()
