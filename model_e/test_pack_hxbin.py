# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pack_hxbin as hx


def fixture(blob=hx.SPV_MAGIC + bytes(8188), words=5, image=1, ref=1, upload=hx.NO_DATA, args=0, x=1, flags=3):
    payload = (pack("<8I", 2, 4, 32, upload, image, 1, 1, 37)
               + pack("<7I", 0, 2, 1, 0, words, 0, 1)
               + pack("<6IQ", 0, 0, 2, ref, 0, 0, 0)
               + pack("<6I", 0, x, 1, 1, 0, 1)
               + pack("<10I", 0, 1, args, 4, 8, 12, 16, 20, 24, 28) * 3 + blob)
    return pack("<8s16IQQ", hx.MAGIC, 1, flags, 1, 1, 1, 1, (16 << 20) + 65544,
                8192, 1, 1, 1, 1, 1, 1, 3, len(blob), hx.fnv64(payload), 0) + payload


class ModelE(unittest.TestCase):
    def test_wave_profiles(self):
        tagged = hx.SPV_MAGIC + pack("<II", 0x10300, 0x4832) + bytes(8180)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.hxbin"
            for valid in (fixture(), fixture(flags=6, blob=tagged)):
                path.write_bytes(valid)
                hx.verify_bundle(path)
                for corrupt in (valid[:-1], b"!" + valid[1:], valid[:12] + pack("<I", 7) + valid[16:]):
                    path.write_bytes(corrupt)
                    with self.assertRaises(ValueError):
                        hx.verify_bundle(path)
            # Both payloads have correct checksums but disagree with their headers.
            for mismatch in (fixture(flags=6), fixture(blob=tagged)):
                path.write_bytes(mismatch)
                with self.assertRaisesRegex(ValueError, "wave profile mismatch"):
                    hx.verify_bundle(path)

    def test_corrupt_and_empty(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.hxbin"
            for kw in (dict(blob=b"", words=0), dict(words=0), dict(blob=bytes(8192)),
                       dict(words=2049), dict(image=512), dict(ref=516), dict(ref=2),
                       dict(upload=8192), dict(args=4), dict(x=0), dict(blob=hx.SPV_MAGIC + bytes(8189))):
                with self.subTest(fields=list(kw)), self.assertRaises(ValueError):
                    path.write_bytes(fixture(**kw))
                    hx.verify_bundle(path)

    def test_atomic_publish(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.hxbin"
            path.write_bytes(b"owner")
            with self.assertRaises(ValueError):
                hx.publish(path, fixture()[:-1])
            with patch.object(hx.os, "replace", side_effect=OSError), self.assertRaises(OSError):
                hx.publish(path, fixture())
            self.assertEqual(path.read_bytes(), b"owner")
            hx.publish(path, fixture())
            self.assertEqual(path.read_bytes(), fixture())
            self.assertEqual(list(path.parent.iterdir()), [path])
