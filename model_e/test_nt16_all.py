# SPDX-License-Identifier: GPL-3.0-only
"""Host tests for multi-profile Nontemporal (NT16) BYOF conversion across all six Model E profiles."""
from hashlib import sha256
import os
from pathlib import Path
import struct
import unittest

import pack_nt16 as pack


def _make_synthetic_bundle(n_pipes):
    """Build a minimal valid Wave32 MVLO HXPS5B01 bundle with 16 OpImageWrite ops on output pipes."""
    out_set = set(pack.output_pipes(n_pipes))
    blob = bytearray()
    pipe_entries = bytearray()
    for k in range(n_pipes):
        words = [pack.SPV_MAGIC, 0x10300, pack.WAVE32_GEN_TAG, 100, 0]
        if k in out_set:
            for j in range(16):
                words.extend([(4 << 16) | pack.OP_IMAGE_WRITE, 10, 20 + j, 30])
        else:
            words.append((1 << 16) | 0)  # OpNop
        off = len(blob)
        blob.extend(struct.pack(f'<{len(words)}I', *words))
        pipe_entries.extend(struct.pack('<4I', off, len(words), 0, 0))
    body = bytes(pipe_entries) + bytes(blob)
    hdr = struct.pack(
        '<8s2I4I2I8I2Q',
        b'HXPS5B01', 1, pack.WAVE32_MVLO_FLAGS,
        1280, 720, 2560, 1440,
        0, 0,
        0, 0, 0, n_pipes, 0, 0, 0, len(blob),
        pack.fnv64(body), 0,
    )
    return hdr + body


class Nt16AllProfilesTest(unittest.TestCase):
    def test_output_pipes_mapping(self):
        self.assertEqual(pack.output_pipes(16), (14,))
        self.assertEqual(pack.output_pipes(20), (15, 16, 17, 18))
        for bad in (0, 12, 15, 17, 24):
            with self.assertRaises(ValueError):
                pack.output_pipes(bad)

    def test_reject_invalid_inputs(self):
        with self.assertRaises(ValueError):
            pack.convert_bundle(b'not-a-bundle')
        with self.assertRaises(ValueError):
            pack.convert_bundle(b'HXPS5B01' + bytes(80))

    def test_synthetic_16_and_20_pipe_conversion(self):
        for n_pipes in (16, 20):
            src = _make_synthetic_bundle(n_pipes)
            out = pack.convert_bundle(src)
            self.assertEqual(src[8:40], out[8:40])
            with self.assertRaises(ValueError):
                pack.convert_bundle(bytes(out))

    def test_all_six_profiles_conversion(self):
        env_dir = os.environ.get('HELIXFX_W32_DIR')
        base_dir = Path(env_dir) if env_dir else Path('out/model-e-default')
        if not base_dir.is_dir():
            self.skipTest('requires local model-e-default Wave32 packs')
        for key, filename in pack.PROFILES.items():
            src_path = base_dir / filename
            if not src_path.is_file():
                self.skipTest(f'missing {src_path}')
            src = src_path.read_bytes()
            out = pack.convert(src) if key == '720-1440' else pack.convert_bundle(src)
            # Dimensions, VRAM budget, and flags must stay identical.
            self.assertEqual(src[8:40], out[8:40], key)
            if key == '720-1440':
                self.assertEqual(sha256(out).hexdigest(), pack.NT)

            nb, ni, nl, np, nd, ng, npl, size_src = struct.unpack_from('<8I', src, 40)
            _, _, _, np2, _, _, _, size_out = struct.unpack_from('<8I', out, 40)
            self.assertEqual(np, np2)
            self.assertGreater(size_out, size_src)
            outs = set(pack.output_pipes(np))
            pipe_base = 88 + 16 * (nb + ni) + 12 * nl
            blob_src = len(src) - size_src
            blob_out = len(out) - size_out
            for k in range(np):
                off1, cnt1 = struct.unpack_from('<2I', src, pipe_base + 16 * k)
                off2, cnt2 = struct.unpack_from('<2I', out, pipe_base + 16 * k)
                spv1 = src[blob_src + off1:blob_src + off1 + 4 * cnt1]
                spv2 = out[blob_out + off2:blob_out + off2 + 4 * cnt2]
                if k not in outs:
                    self.assertEqual(off1, off2, f'{key} pipe {k} offset moved')
                    self.assertEqual(spv1, spv2, f'{key} non-output pipe {k} changed')
                else:
                    words = struct.unpack_from(f'<{cnt2}I', spv2, 0)
                    self.assertEqual(words[1], pack.SPV_VER_16, f'{key} pipe {k} version')
                    self.assertEqual(words[2], pack.WAVE32_GEN_TAG, f'{key} pipe {k} tag')
                    i, writes, nt_writes = 5, 0, 0
                    while i < cnt2:
                        length, op = divmod(words[i], 65536)
                        if op == pack.OP_IMAGE_WRITE:
                            writes += 1
                            if length >= 5 and (words[i + 4] & pack.IMG_OP_NONTEMPORAL):
                                nt_writes += 1
                        i += length
                    self.assertEqual((writes, nt_writes), (16, 16), f'{key} pipe {k} writes')

            # Double conversion must be rejected.
            with self.assertRaises(ValueError):
                pack.convert_bundle(out)
            # Corrupted checksum must be rejected.
            bad = bytearray(src)
            bad[-1] ^= 1
            with self.assertRaises(ValueError):
                pack.convert_bundle(bytes(bad))


if __name__ == '__main__':
    unittest.main()
