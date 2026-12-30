# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic instructions for the optional Model K store hints."""
import contextlib
import hashlib
import io
import struct
import sys
import unittest
from unittest.mock import Mock, patch

import pack_hxkbin as k


def module(*instructions, version=0x10500):
    words = [0x07230203, version, 0, 100, 0]
    for op, *args in instructions:
        words.extend([(len(args)+1) << 16 | op, *args])
    return struct.pack(f"<{len(words)}I", *words)


class StackTests(unittest.TestCase):
    def test_access_masks(self):
        for stage, binding in ((3, 64), (5, 12), (31, 13)):
            for version in (0x10500, 0x10600):
                prefix = [(71, 1, 33, binding), (59, 2, 1, 12), (65, 3, 4, 1, 5),
                          (66, 3, 6, 4, 7), (83, 3, 8, 6)]
                untouched = [(59, 2, 9, 4), (62, 9, 10), (71, 11, 33, 14),
                             (59, 2, 11, 12), (62, 11, 10)]
                n = k.STACK_COUNTS[stage] - 2
                before = [(62, 8, 10, 3, 16), (62, 4, 10, 4)] + [(62, 6, 10)]*n
                after = [(62, 8, 10, 7, 16), (62, 4, 10, 4)] + [(62, 6, 10, 4)]*n
                src = module(*prefix, *before, *untouched, version=version)
                self.assertEqual(k.stream_stores(src, stage),
                                 module(*prefix, *after, *untouched, version=version))

    def test_wrong_root_or_count(self):
        for binding, storage, count in ((12, 12, 4), (64, 4, 4), (64, 12, 3)):
            src = module((71, 1, 33, binding), (59, 2, 1, storage), *[(62, 1, 3)]*count)
            with self.assertRaisesRegex(ValueError, "store count"):
                k.stream_stores(src, 3)

    def test_malformed(self):
        for src in (b"", bytes(20), module()+bytes(4), module((62, 1)), module((71, 1, 33)),
                    module((71, 1, 33, 64), (71, 1, 33, 12))):
            with self.assertRaises(ValueError):
                k.stream_stores(src, 3)

    def test_history_only(self):
        prefix = [(71, i, 33, i) for i in range(8, 12)] + [(61, 1, i+10, i) for i in range(8, 12)]
        writes = [(99, i+10, 2, 3, 2) for i in (8, 8, 8, 8, 9, 10, 11)]
        src = module(*prefix, *writes)
        with patch.object(k, "OUTPUT_SHAPES", {0: ("fake", hashlib.sha256(src).hexdigest())}):
            self.assertEqual(k.variant(src, "base"), src)
            for profile, start in (("others", 4), ("all", 0)):
                expected = writes[:start] + [(*a[:-1], 0x4002) for a in writes[start:]]
                self.assertEqual(k.variant(src, profile), module(*prefix, *expected, version=0x10600))
        with self.assertRaises(ValueError):
            k.variant(src, "others")

    def test_stack_verifier_pins(self):
        pair = (1280, 720, 2560, 1440)
        part = module()
        digest = k.fnv(part)
        layout = bytes(2376)
        entries = b"".join(struct.pack("<3I", 2836 + i*len(part), len(part), digest)
                           for i in range(35))
        path = Mock()
        buffers = k.fnv(struct.pack("<28I", *([digest]*28)))
        for flags, buf, out, failure in (
            (42, buffers, digest, None), (46, buffers, digest, "unsupported flags"),
            (42, buffers ^ 1, digest, "buffer shader"), (42, buffers, digest ^ 1, "output shader"),
        ):
            header = struct.pack("<8s7I", b"HXPS5K01", 2836+35*len(part), flags, *pair, 33) + entries + layout
            path.read_bytes.return_value = header + struct.pack("<I", k.fnv(header)) + part*35
            with patch.multiple(k, PINS={pair: (k.fnv(layout), digest, digest)},
                                STACK_BUFFERS=(buf,), STACK_OUTPUT={(720, 1440): (out,)}):
                if failure:
                    with self.assertRaisesRegex(ValueError, failure):
                        k.verify_hxk(path)
                else:
                    with contextlib.redirect_stdout(io.StringIO()):
                        k.verify_hxk(path)

    def test_cli_profiles_exclusive(self):
        with patch.object(sys, "argv", ["pack", "--nt", "--nt-stack", "a", "b", "c"]):
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                k.main()
            self.assertIn("not allowed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
