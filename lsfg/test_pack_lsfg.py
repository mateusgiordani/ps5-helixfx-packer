#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Self-contained fixtures shared with the sanitizer harness."""
from pathlib import Path
import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

import pack_lsfg as pack


def spirv():
    words = [0x07230203, 0x10000, 0, 12, 0]

    def op(code, *args):
        words.extend([(len(args)+1) << 16 | code, *args])

    op(17, 1)  # Shader
    op(17, 49)  # StorageImageExtendedFormats
    op(14, 0, 1)
    op(15, 5, 1, *struct.unpack("<2I", b"fixture\0"))
    op(16, 1, 17, 8, 8, 1)
    for target, binding, group in [(7, 11, 1), (8, 23, 0), (9, 5, 0)]:
        op(71, target, 33, binding)
        op(71, target, 34, group)
    op(19, 2)  # void
    op(33, 3, 2)
    op(22, 4, 32)
    op(25, 5, 4, 1, 0, 0, 0, 2, 15)  # storage image R8
    op(32, 6, 0, 5)
    for target in (7, 8, 9):
        op(59, 6, target, 0)
    op(54, 2, 1, 0, 3)
    op(248, 10)
    op(253)
    op(56)
    return struct.pack(f"<{len(words)}I", *words)


def pe(plus=True):
    code = spirv()
    raw, va = 512, 4096
    size = (1280+25*len(code)+511) & ~511
    data = bytearray(raw+size)

    def put(pos, fmt, *args):
        struct.pack_into("<"+fmt, data, pos, *args)

    put(0, "2s", b"MZ")
    put(60, "I", 128)
    opt = 152
    dirs = 112 if plus else 96
    put(128, "4sHH12xH", b"PE", 0x8664 if plus else 332, 1, dirs+128)
    put(opt, "H", 0x20b if plus else 0x10b)
    put(opt+dirs-4, "I16xII", 16, va, size)
    put(opt+dirs+128, "8sIIII", b".rsrc", size, va, size, raw)
    put(raw+14, "HII", 1, 10, 0x80000018)
    put(raw+38, "H", 25)
    for i, logical in enumerate(pack.IDS):
        lang, leaf, start = 240+i*24, 840+i*16, 1280+i*len(code)
        put(raw+40+8*i, "II", logical+49, 0x80000000+lang)
        put(raw+lang+14, "HII", 1, 1033, leaf)
        put(raw+leaf, "II", va+start, len(code))
        data[raw+start:raw+start+len(code)] = code
    return data


def corruptions(good):
    for name, offset, value in [
        ("magic", 0, 0), ("abi", 20, 2), ("version", 12, 4), ("size64", 28, 1),
        ("duplicate", 120, 255), ("resource", 100, 0), ("gap", 104, 700),
        ("overlap", 128, 696), ("short", 108, 4), ("long", 108, 131073),
        ("overflow", 108, 0xffffffff), ("reserved", 116, 1), ("crc", 688, 0),
        ("spv", 696, 0), ("instruction", 716, 0), ("entry", 696+4*16, 0xffffffff)
    ]:
        bad = good.copy()
        struct.pack_into("<I", bad, offset, value)
        if offset >= 696:
            struct.pack_into("<I", bad, 112, zlib.crc32(bad[696:696+len(spirv())]))
        bad[64:96] = pack.digest(bad)
        yield name, bad
    bad = good.copy()
    bad[96:120], bad[120:144] = bad[120:144], bad[96:120]
    bad[64:96] = pack.digest(bad)
    yield "reordered", bad
    bad = good.copy()
    bad[64] ^= 1
    yield "sha", bad
    yield "truncated", good[:-1]


def fixtures(folder):
    good = pack.build(pe(), "3.1")
    (folder/"good").write_bytes(good)
    # Pad the last function with OpNop before OpReturn, exactly 512 KiB.
    large = good.copy()
    last = 96+24*24
    start = struct.unpack_from("<I", good, last+8)[0]
    large[-8:-8] = struct.pack("<I", 1 << 16) * (131072-len(spirv())//4)
    struct.pack_into("<II", large, last+12, 131072, zlib.crc32(large[start:]))
    struct.pack_into("<Q", large, 24, len(large))
    large[64:96] = pack.digest(large)
    pack.inspect(large)
    (folder.parent/"maximum").write_bytes(large)
    for name, bad in corruptions(good):
        (folder/name).write_bytes(bad)


class Tests(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            dll, out = Path(tmp)/"synthetic.dll", Path(tmp)/"lsfg.pack"
            dll.write_bytes(pe())
            cmd = [sys.executable, pack.__file__, "--no-spirv-val"]
            subprocess.run(cmd+["--dll", dll, "--ls-version", "3.1", "--out", out], check=True)
            original = out.read_bytes()
            self.assertEqual(original[32:64], hashlib.sha256(dll.read_bytes()).digest())
            dll.write_bytes(b"broken")
            self.assertNotEqual(subprocess.run(cmd+["--dll", dll, "--ls-version", "3.1",
                                                     "--out", out], capture_output=True).returncode, 0)
            self.assertEqual(out.read_bytes(), original)
            dll.unlink()
            subprocess.run(cmd+["--inspect", out], check=True)
            self.assertEqual(out.read_bytes(), pack.build(pe(), "3.1"))
            out.write_bytes(original[:-1])
            self.assertNotEqual(subprocess.run(cmd+["--inspect", out], capture_output=True).returncode, 0)

    def test_adoption(self):
        for plus in (True, False):
            for version in pack.VERSIONS:
                data = pack.build(pe(plus), version)
                self.assertIn(version, pack.inspect(data))
                for i, key in enumerate(pack.IDS):
                    logical, rid, pos, n, _, _ = pack.ROW.unpack_from(data, 96+i*24)
                    self.assertEqual((logical, rid), (key, key+49))
                    words = struct.unpack_from(f"<{n}I", data, pos)
                    self.assertEqual([words[j+3] for j, op in enumerate(words)
                                      if op == 0x40047 and words[j+2] == 33], [2, 1, 0])

    @unittest.skipUnless(shutil.which("spirv-val"), "spirv-val unavailable")
    def test_validator(self):
        pack.shader(spirv(), shutil.which("spirv-val"), True, 255)

    def test_caps_and_stable_ties(self):
        source = bytearray(spirv())
        # Equal keys must retain decoration order, including when Set comes later.
        for i in range(3):
            struct.pack_into("<I", source, (26+8*i)*4, 11)
            struct.pack_into("<I", source, (30+8*i)*4, 0)
        adopted = pack.shader(source, None, True, 255)
        self.assertEqual([struct.unpack_from("<I", adopted, (26+8*i)*4)[0]
                          for i in range(3)], [0, 1, 2])
        struct.pack_into("<I", source, 8*4, 0xffff)
        with self.assertRaisesRegex(ValueError, "capability"):
            pack.shader(source, None, True, 255)

    def test_steam_33(self):
        data = pe()
        struct.pack_into("<H", data, 550, 32)
        for i in range(32):
            lang, leaf, start = 320+24*i, 1088+16*i, 1600+20*i
            struct.pack_into("<II", data, 552+8*i, 401+i, 0x80000000+lang)
            struct.pack_into("<12xHHII", data, 512+lang, 0, 1, 1033, leaf)
            struct.pack_into("<II8x", data, 512+leaf, 4096+start, 20)
            struct.pack_into("<4s16x", data, 512+start, b"DXBC")
        self.assertEqual(len(dict(pack.resources(data, range(401, 433), 0))), 32)
        with self.assertRaisesRegex(ValueError, r"pack_lsfg4\.py.*3\.1/3\.2"):
            pack.build(data, "3.3")

    def test_bad_pe(self):
        for offset, value in [(552, 0), (560, 304), (556, 0xffffffff), (1352, 0xffffffff),
                              (1792, b"DXBC"), (1792, b"DXIL")]:
            bad = pe()
            struct.pack_into("<4s" if isinstance(value, bytes) else "<I", bad, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                pack.build(bad, "3.1")

    def test_bad_pack(self):
        for name, bad in corruptions(pack.build(pe(), "3.1")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                pack.inspect(bad)


if __name__ == "__main__":
    unittest.main()
