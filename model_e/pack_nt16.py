# SPDX-License-Identifier: GPL-3.0-only
"""Derive Nontemporal (NT16) Wave32 output variants from the user's BYOF Model E packs.

Marks the 16 OpImageWrite instructions of each output pipeline (pipe[14] on 16-pipe profiles;
pipe[15..18] on 20-pipe split-output profiles) with SPIR-V 1.6 Image Operand Nontemporal (0x4000),
leaving input/encoder/decoder/exposure pipelines and all original offsets untouched.

Preserves exact backward compatibility for 720-1440 (BASE -> NT SHA-256 fc3b446c...).
"""
import argparse
from hashlib import sha256
from pathlib import Path
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from pack_hxbin import fnv64

NAME = 'model-e-w32-1280x720-2560x1440.hxbin'
BASE = '8ced76018bd334aa8d6d24debf4630d7227ecbe45c1d61fe9554711a711f1469'
NT = 'fc3b446cde71415225851fa853d071f6c8ce514ae8ed36041547b552cf1a2a32'

PROFILES = {
    '720-1440': 'model-e-w32-1280x720-2560x1440.hxbin',
    '1080-1440': 'model-e-w32-1920x1080-2560x1440.hxbin',
    '1440-1440': 'model-e-w32-2560x1440-2560x1440.hxbin',
    '720-2160': 'model-e-w32-1280x720-3840x2160.hxbin',
    '1080-2160': 'model-e-w32-1920x1080-3840x2160.hxbin',
    '1440-2160': 'model-e-w32-2560x1440-3840x2160.hxbin',
}

WAVE32_MVLO_FLAGS = 6  # HX_BUNDLE_FLAG_WAVE32 (1<<2) | HX_BUNDLE_FLAG_MVLO (1<<1)
WAVE32_GEN_TAG = 0x4832
SPV_MAGIC = 0x07230203
SPV_VER_16 = 0x10600
OP_IMAGE_WRITE = 99
IMG_OP_NONTEMPORAL = 0x4000


def output_pipes(n_pipes):
    """Return output pipeline indices that perform the 16 final RGBA16F image stores."""
    if n_pipes == 16:
        return (14,)
    if n_pipes == 20:
        return (15, 16, 17, 18)
    raise ValueError(f'Unsupported Model E pipeline count for NT16: {n_pipes}')


def patch_output_spv(words):
    """Mark all 16 OpImageWrite instructions as Nontemporal (SPIR-V 1.6). Refuses already-NT shaders."""
    count = len(words)
    if count < 5 or words[0] != SPV_MAGIC:
        raise ValueError('Invalid SPIR-V header')
    if words[2] != WAVE32_GEN_TAG:
        raise ValueError(f'Expected Wave32 generator tag {WAVE32_GEN_TAG:#x}, got {words[2]:#x}')
    result = list(words[:5])
    result[1] = SPV_VER_16  # Nontemporal on OpImageWrite requires SPIR-V 1.6.
    i, writes = 5, 0
    while i < count:
        length, op = divmod(words[i], 65536)
        if not length or i + length > count:
            raise ValueError('Malformed SPIR-V instruction')
        instr = list(words[i:i + length])
        if op == OP_IMAGE_WRITE:
            if length == 4:
                instr[0] += 1 << 16
                instr.append(0)
            elif instr[4] & IMG_OP_NONTEMPORAL:
                raise ValueError('Output shader already marked Nontemporal')
            instr[4] |= IMG_OP_NONTEMPORAL
            writes += 1
        result.extend(instr)
        i += length
    if writes != 16:
        raise ValueError(f'Unexpected image store count: {writes} (expected 16)')
    return result


def convert_bundle(data, *, expect_base=None, expect_nt=None):
    """Convert any validated Wave32 BYOF Model E bundle to its Nontemporal output variant."""
    if len(data) < 88 or data[:8] != b'HXPS5B01':
        raise ValueError('Not an HXPS5B01 bundle')
    if expect_base is not None and sha256(data).hexdigest() != expect_base:
        raise ValueError('Input bundle SHA-256 does not match expected baseline')
    version, flags = struct.unpack_from('<2I', data, 8)
    if version != 1 or flags != WAVE32_MVLO_FLAGS:
        raise ValueError(f'Expected Wave32 MVLO v1 bundle (flags={WAVE32_MVLO_FLAGS}), got v{version} flags={flags}')
    nb, ni, nl, np, nd, ng, npl, size = struct.unpack_from('<8I', data, 40)
    stored_sum, reserved = struct.unpack_from('<2Q', data, 72)
    if reserved != 0:
        raise ValueError('Unexpected reserved header bits')
    if fnv64(data[88:]) != stored_sum:
        raise ValueError('Input bundle FNV64 checksum mismatch')
    table_bytes = 16 * (nb + ni) + 12 * nl + 16 * np + 32 * nd + 24 * ng + 40 * npl
    if 88 + table_bytes + size != len(data):
        raise ValueError('Input bundle size does not match header tables + blob')

    buf = bytearray(data)
    blob_start = len(buf) - size
    pipe_base = 88 + 16 * (nb + ni) + 12 * nl
    # Verify every pipeline carries the Wave32 generator marker before modifying anything.
    for k in range(np):
        off, count = struct.unpack_from('<2I', buf, pipe_base + 16 * k)
        if count < 5 or off + 4 * count > size:
            raise ValueError(f'Pipeline {k} out of blob bounds')
        magic, _, gen = struct.unpack_from('<3I', buf, blob_start + off)
        if magic != SPV_MAGIC or gen != WAVE32_GEN_TAG:
            raise ValueError(f'Pipeline {k} missing Wave32 SPIR-V marker')

    cur_size = size
    for k in output_pipes(np):
        entry = pipe_base + 16 * k
        off, count = struct.unpack_from('<2I', buf, entry)
        words = struct.unpack_from(f'<{count}I', buf, blob_start + off)
        result = patch_output_spv(words)
        # Keep the original offsets for all other pipelines, including their weights.
        new_off = (cur_size + 15) & ~15
        struct.pack_into('<2I', buf, entry, new_off, len(result))
        buf.extend(bytes(new_off - cur_size))
        buf.extend(struct.pack(f'<{len(result)}I', *result))
        cur_size = new_off + 4 * len(result)

    struct.pack_into('<I', buf, 68, cur_size)
    struct.pack_into('<Q', buf, 72, fnv64(buf[88:]))
    if expect_nt is not None and sha256(buf).hexdigest() != expect_nt:
        raise ValueError('Output differs from the measured NT16 pack')
    return buf


def convert(data):
    """Exact compatibility entry point for the measured 720p -> 1440p NT16 pack."""
    if sha256(data).hexdigest() != BASE:
        raise ValueError('Expected the tested 720p to 1440p original Wave32 pack')
    return convert_bundle(data, expect_base=BASE, expect_nt=NT)


def write_nt16_profile(profile, *, src_dir=None, dst_dir=None):
    if profile not in PROFILES:
        raise ValueError(f'Unknown profile: {profile}')
    name = PROFILES[profile]
    src = (Path(src_dir) if src_dir is not None else Path('out/model-e-default')) / name
    dst = (Path(dst_dir) if dst_dir is not None else Path('out/model-e-nt16')) / name
    raw = src.read_bytes()
    if profile == '720-1440':
        data = convert(raw)
    else:
        data = convert_bundle(raw)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.read_bytes() != data:
        raise FileExistsError(dst)
    if not dst.exists():
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            work = Path(tmp) / name
            work.write_bytes(data)
            work.replace(dst)
    digest = sha256(dst.read_bytes()).hexdigest()
    print(digest, dst)
    return digest, dst


def main(profile='720-1440', *, src_dir=None, dst_dir=None):
    if profile == 'all':
        for key in PROFILES:
            write_nt16_profile(key, src_dir=src_dir, dst_dir=dst_dir)
    else:
        write_nt16_profile(profile, src_dir=src_dir, dst_dir=dst_dir)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Derive Nontemporal (NT16) Wave32 Model E BYOF packs.')
    parser.add_argument('--profile', default='720-1440', choices=['all', *PROFILES.keys()],
                        help='Profile to convert (default: 720-1440; use "all" for all six Wave32 profiles)')
    parser.add_argument('--src-dir', type=Path, default=Path('out/model-e-default'), help='Directory with Wave32 packs')
    parser.add_argument('--dst-dir', type=Path, default=Path('out/model-e-nt16'), help='Output directory for NT16 packs')
    args = parser.parse_args()
    main(args.profile, src_dir=args.src_dir, dst_dir=args.dst_dir)
