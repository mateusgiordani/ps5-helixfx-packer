#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Private-data-free HXLS1001 fixtures, shared with the C++ sanitizer suite (ls1_byof_test.cpp)."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

import pack_ls1 as p


def spirv(tag=0, image_format=9, local=(16, 16, 1), capability=49, slots=(0, 1, 2), group=0,
          ubo_class=2, name=b"main\0\0\0\0", block=2, extra=()):
    """An empty compute shader with the LS1 Performance interface. Arguments break one rule each."""
    w = [0x07230203, 0x10000, tag, 40, 0]

    def op(code, *args):
        w.extend([(len(args)+1) << 16 | code, *args])

    op(17, 1)
    op(17, capability)
    for words in extra:
        op(*words)
    op(14, 0, 1)
    op(15, 5, 1, *struct.unpack("<2I", name))
    op(16, 1, 17, *local)
    for var, slot in zip((20, 21, 22), slots):
        op(71, var, 34, group)
        op(71, var, 33, slot)
    op(71, 10, block)
    for i in range(3):
        op(72, 10, i, 35, 16*i)
    op(71, 22, 25)
    op(19, 2)
    op(33, 3, 2)
    op(22, 4, 32)
    op(21, 5, 32, 0)
    op(23, 6, 5, 4)
    op(30, 10, 6, 6, 6)
    op(25, 11, 4, 1, 0, 0, 0, 1, 0)
    op(27, 12, 11)
    op(25, 13, 4, 1, 0, 0, 0, 2, image_format)
    for pointer, storage, kind, var in ((14, ubo_class, 10, 20), (15, 0, 12, 21), (16, 0, 13, 22)):
        op(32, pointer, storage, kind)
        op(59, pointer, var, storage)
    op(54, 2, 1, 0, 3)
    op(248, 30)
    op(253)
    op(56)
    return struct.pack(f"<{len(w)}I", *w)


def fixture():
    return p.pack([spirv(tag=i) for i in range(5)], bytes(range(32)))


def corruptions(good):
    def seal(bad):
        bad[64:96] = p.digest(bad)
        return bad

    def edit(pos, fmt, value):
        bad = bytearray(good)
        struct.pack_into("<"+fmt, bad, pos, value)
        return seal(bad)

    def replace(row, code):
        # Rebuild a consistent pack around one shader that breaks the interface.
        shaders = [spirv(tag=i) for i in range(5)]
        shaders[row] = code
        bad = bytearray(p.START)
        for i, s in enumerate(shaders):
            p.ROW.pack_into(bad, 96+24*i, i, 141+i, len(bad), len(s)//4, zlib.crc32(s), 1)
            bad += s
        p.HEADER.pack_into(bad, 0, b"HXLS1001", 96, 24, 1, 0, 5, 1, len(bad), bytes(32), bytes(32))
        return seal(bad)

    yield "empty", b""
    yield "header_only", good[:96]
    yield "truncated", good[:-4]
    yield "trailing", seal(bytearray(good)+bytes(4))
    yield "sha", good[:64]+bytes(32)+good[96:]
    flipped = bytearray(good)
    flipped[-9] ^= 1
    yield "bitflip", flipped
    yield "crc_shader", seal(bytearray(flipped))
    row = 96+2*24
    for name, pos, fmt, value in [
        ("magic", 0, "B", 0), ("lsfg_magic", 0, "8s", b"HXLSFG01"), ("header", 8, "H", 95),
        ("rowsize", 10, "H", 20), ("family", 12, "H", 2), ("minor", 14, "H", 1), ("count", 16, "I", 4),
        ("abi", 20, "I", 2), ("size", 24, "Q", len(good)+1), ("size_high", 24, "Q", len(good) | 1 << 32),
        ("sharpness", row, "I", 3), ("resource", row+4, "I", 146), ("offset", row+8, "I", 216),
        ("offset_wrap", row+8, "I", 0xfffffff0), ("small", row+12, "I", 4), ("large", row+12, "I", 131073),
        ("words_wrap", row+12, "I", 0x40000001), ("crc", row+16, "I", 0), ("flags", row+20, "I", 0),
        ("last_large", 96+4*24+12, "I", 131072),
    ]:
        yield name, edit(pos, fmt, value)
    code = bytearray(spirv())
    endless = bytes(code[:20])+bytes(4)+bytes(code[24:])
    overrun = bytes(code[:20])+struct.pack("<I", 0xffff << 16 | 17)+bytes(code[24:])
    for i, (name, bad) in enumerate([
        ("spv_magic", bytes(4)+bytes(code[4:])), ("spv_version", bytes(code[:4])+struct.pack("<I", 0x20000)+bytes(code[8:])),
        ("instruction_zero", endless), ("instruction_overrun", overrun), ("dxbc", b"DXBC"+bytes(code[4:])),
        ("r8_snorm", spirv(image_format=20)), ("local_size", spirv(local=(32, 32, 1))),
        ("capability", spirv(capability=11)), ("extension", spirv(extra=[(10, 0x58)])),
        ("binding_range", spirv(slots=(0, 1, 32))), ("binding_twice", spirv(slots=(0, 1, 1))),
        ("binding_swap", spirv(slots=(0, 2, 1))), ("set", spirv(group=1)), ("push", spirv(ubo_class=9)),
        ("ssbo", spirv(block=3)), ("entry", spirv(name=b"other\0\0\0")), ("no_function", bytes(code[:-28-12])),
    ]):
        yield name, replace(i % 5, bad)


def fixtures(folder):
    folder.mkdir()
    good = fixture()
    (folder/"good").write_bytes(good)
    for name, bad in corruptions(good):
        (folder/name).write_bytes(bad)


class Tests(unittest.TestCase):
    def test_round_trip(self):
        good = fixture()
        self.assertEqual(good, fixture())
        self.assertEqual(len(good), p.START+5*len(spirv()))
        self.assertIn("sharpness 0..4", p.inspect(good, shutil.which("spirv-val")))

    def test_corruptions(self):
        names = set()
        for name, bad in corruptions(fixture()):
            names.add(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                p.inspect(bad)
        self.assertGreaterEqual(len(names), 40)

    def test_wrong_dll(self):
        for data in (b"synthetic", bytes(4096)):
            with self.assertRaises((ValueError, struct.error)):
                p.compile_all(data, False)
        import test_pack_lsfg
        with self.assertRaisesRegex(ValueError, "missing resource 141"):
            p.compile_all(bytes(test_pack_lsfg.pe()), False)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            dll, out = Path(tmp)/"synthetic.dll", Path(tmp)/"ls1.pack"
            dll.write_bytes(b"synthetic")
            out.write_bytes(b"previous")
            for args in (["--dll", dll, "--out", out], ["--dll", dll], ["--dll", dll, "--out", dll], ["--inspect", out]):
                self.assertNotEqual(subprocess.run([sys.executable, p.__file__, *args], capture_output=True).returncode, 0)
            self.assertEqual(out.read_bytes(), b"previous")
            self.assertEqual(sorted(x.name for x in Path(tmp).iterdir()), ["ls1.pack", "synthetic.dll"])


if __name__ == "__main__":
    unittest.main()
