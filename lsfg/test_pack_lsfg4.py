#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Private-data-free ABI v2 fixtures shared with the C++ sanitizer suite."""
import shutil
import struct
import unittest
import zlib

import pack_lsfg4 as p
from test_pack_lsfg import spirv


def fixture():
    # A synthetic compute module with the expected entry point. The four
    # descriptor graphs are FGNG's GPL descriptions, independent of the DLL.
    code = spirv().replace(b"fixture\0", b"main\0\0\0\0")
    shaders = []
    pos = code.index(struct.pack("<I", 9 << 16 | 25)) + 32
    for i in range(33):
        module = bytearray(code)
        struct.pack_into("<I", module, pos, p.storage_format(i))
        shaders.append(module)
    return p.pack(shaders, bytes(32))


def corruptions(good):
    directory = p.DIR
    shader = directory+8
    graph = shader+16
    start = p.SECTION.unpack_from(good, shader)[1]
    _, g, length, _ = p.SECTION.unpack_from(good, graph)
    _, _, _, _, images, passes, _, _ = p.GRAPH.unpack_from(good, g)
    im = g+20
    op = im+images*16
    bind = op+passes*16

    def edit(pos, fmt, value):
        bad = bytearray(good)
        struct.pack_into("<"+fmt, bad, pos, value)
        if pos >= g:
            struct.pack_into("<I", bad, graph+12, zlib.crc32(bad[g:g+length]))
        elif pos >= start:
            struct.pack_into("<I", bad, shader+12, zlib.crc32(bad[start:g]))
            n = 4*p.ROW.unpack_from(good, 96)[3]
            struct.pack_into("<I", bad, 112, zlib.crc32(bad[start:start+n]))
        bad[64:96] = p.digest(bad)
        return bad

    image_type = good.index(struct.pack("<I", 9 << 16 | 25), start)
    yield "r8_storage", edit(image_type+32, "I", 15)
    yield "unsupported_capability", edit(start+24, "I", 10)
    yield "truncated", good[:-1]
    yield "sha", good[:64]+bytes(32)+good[96:]
    for name, pos, fmt, value in [
        ("magic", 0, "B", 0), ("header", 8, "H", 95), ("rowsize", 10, "H", 20),
        ("major", 12, "H", 3), ("minor", 14, "H", 1), ("count", 16, "I", 32),
        ("abi", 20, "I", 1), ("size", 24, "Q", 1 << 32), ("logical", 96, "I", 432),
        ("resource", 100, "I", 400), ("offset", 104, "I", start+4),
        ("small", 108, "I", 4), ("large", 108, "I", 131073), ("crc", 112, "I", 0),
        ("flags", 116, "I", 1), ("retype", 116+30*24, "I", 0), ("hdr", 116+32*24, "I", 0),
        ("sections", directory, "I", 4), ("reserved", directory+4, "I", 1),
        ("tag", shader, "I", 0), ("section_crc", shader+12, "I", 0),
        ("graph_crc", graph+12, "I", 0), ("overlap", graph+4, "I", g-4),
        ("wrap", graph+8, "I", 0xffffffff), ("module", start, "I", 0),
        ("instruction", start+20, "I", 0), ("entry", start+60, "I", 0),
        ("width", g, "H", 0), ("scale", g+4, "I", 32768), ("states", g+8, "H", 1),
        ("images", g+10, "H", 513), ("passes", g+12, "H", 2049),
        ("binds", g+14, "H", 65535), ("heap", g+16, "I", 0xffffffff),
        ("format", im+32, "B", 4), ("role", im+1, "B", 7),
        ("history", im+34, "B", good[im+34] ^ 3), ("padding", im+35, "B", 1),
        ("extent", im+36, "H", 0), ("pitch", im+44, "I", 256),
        ("external", im+8, "I", 256), ("heap_wrap", im+40, "I", 0xffffff00),
        ("shader_index", op, "H", 33), ("list", op+2, "H", 4),
        ("groups", op+4, "H", 0), ("first", op+8, "I", 0xffffffff),
        ("slots", op+12, "H", 18), ("level", op+14, "H", 1),
        ("kind", bind, "B", 3), ("ubo", bind+2, "H", 0),
        ("sampler", bind+5, "B", 3), ("image", bind+6, "H", images),
        ("same_pass", bind+18, "H", 2),
    ]:
        yield name, edit(pos, fmt, value)
    # Two pyramid outputs written by the same dispatch cannot share a range.
    a, b = [p.BIND.unpack_from(good, bind+4*k)[2] for k in (3, 4)]
    offset = p.IMAGE.unpack_from(good, im+16*a)[6]
    assert offset != p.IMAGE.unpack_from(good, im+16*b)[6]
    yield "lifetime_overlap", edit(im+16*b+8, "I", offset)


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
        self.assertIn("33 shaders", p.inspect(good, shutil.which("spirv-val")))

    def test_corruptions(self):
        for name, bad in corruptions(fixture()):
            with self.subTest(name=name), self.assertRaises(ValueError):
                p.inspect(bad)

    def test_cross_state_history(self):
        # Image 1 is read first only in state 1. Images 2 and 3 are
        # disjoint in state 0 but live together in state 1.
        ops = [(0, 0, 1, 1, [(2, 0, 1), (2, 0, 2)]),
               (0, 0, 1, 1, [(2, 0, 3)]),
               (0, 2, 1, 1, [(1, 2, 1), (2, 0, 2), (2, 0, 3)])]
        rows, heap = p.plan([(1, 1, 1, 1)]+[(1, 0, 1, 1)]*3, ops)
        self.assertEqual(heap, 768)
        self.assertEqual(p.IMAGE.unpack_from(rows, 16)[2], 3)
        self.assertEqual(p.plan([(1, 1, 1, 1)]+[(1, 0, 1, 1)]*3, ops[:2])[1], 512)

    def test_wrong_dll(self):
        with self.assertRaisesRegex(ValueError, "Steam"):
            p.compile_all(b"synthetic", False)


if __name__ == "__main__":
    unittest.main()
