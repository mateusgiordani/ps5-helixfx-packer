# SPDX-License-Identifier: GPL-3.0-only
"""Validate Model E packs (legacy Wave64, Wave32 default, and optional NT16) with C++ parser and spirv-val."""
import argparse
import struct
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
INCLUDE = HERE.parent / "include"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from pack_nt16 import NAME, BASE, NT, PROFILES, output_pipes, OP_IMAGE_WRITE, IMG_OP_NONTEMPORAL, SPV_VER_16


def check_nt_writes(words, expect_nt):
    ver = words[1]
    if expect_nt and ver != SPV_VER_16:
        raise ValueError(f"Expected SPIR-V 1.6 (0x10600) on NT16 output pipe, got {ver:#x}")
    i, writes, nt_writes = 5, 0, 0
    while i < len(words):
        length, op = divmod(words[i], 65536)
        if not length or i + length > len(words):
            raise ValueError("Malformed SPIR-V instruction")
        if op == OP_IMAGE_WRITE:
            writes += 1
            if length >= 5 and (words[i + 4] & IMG_OP_NONTEMPORAL):
                nt_writes += 1
        i += length
    if expect_nt:
        if writes != 16 or nt_writes != 16:
            raise ValueError(f"Expected 16/16 Nontemporal OpImageWrite, got {nt_writes}/{writes}")
    elif nt_writes != 0:
        raise ValueError(f"Unexpected Nontemporal OpImageWrite on non-output pipe: {nt_writes}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--legacy-dir", type=Path, required=True, help="Directory with 6 baseline model-e-*.hxbin packs")
    ap.add_argument("--w32-dir", type=Path, required=True, help="Directory with 6 Wave32 model-e-w32-*.hxbin packs")
    ap.add_argument("--nt16-dir", type=Path, default=None, help="Optional directory with NT16 model-e-w32-*.hxbin packs")
    ap.add_argument("--validator", default="spirv-val", help="Path to spirv-val executable")
    ap.add_argument("--strict-hashes", action="store_true", help="Also assert exact measured 720-1440 SHA-256 hashes")
    args = ap.parse_args()

    legacy = sorted(args.legacy_dir.glob("model-e-[0-9]*.hxbin"))
    if len(legacy) != 6:
        raise SystemExit(f"Expected six baseline packs in {args.legacy_dir}, found {len(legacy)}")
    new = [args.w32_dir / p.name.replace("model-e-", "model-e-w32-") for p in legacy]
    nt_paths = set()
    if args.nt16_dir is not None:
        if args.strict_hashes:
            index = next(i for i, path in enumerate(new) if path.name == NAME)
            cand_720 = args.nt16_dir / NAME
            if sha256(new[index].read_bytes()).hexdigest() != BASE or sha256(cand_720.read_bytes()).hexdigest() != NT:
                raise ValueError("NT16 control or variant differs from the measured 720-1440 profile")
        for i, base_path in enumerate(list(new)):
            cand = args.nt16_dir / base_path.name
            if cand.is_file():
                new.append(cand)
                legacy.append(legacy[i])
                nt_paths.add(cand)

    with tempfile.TemporaryDirectory() as name:
        exe = Path(name) / "wave_default_test"
        subprocess.run(
            ["g++", "-std=c++17", f"-I{INCLUDE}", str(HERE / "wave_default_test.cpp"), "-o", str(exe)],
            check=True,
        )
        subprocess.run([str(exe), *map(str, legacy), *map(str, new)], check=True)
        count = 0
        for old, p in zip(legacy, new):
            b = p.read_bytes()
            orig = old.read_bytes()
            if b[16:40] != orig[16:40]:
                raise ValueError(f"{p} size or memory changed")
            nb, ni, nl, np_cnt, nd, ng, npl, blob = struct.unpack_from("<8I", b, 40)
            is_nt = p in nt_paths
            nt_outs = set(output_pipes(np_cnt)) if is_nt else set()
            for k in range(np_cnt):
                off, n = struct.unpack_from("<2I", b, 88 + 16 * (nb + ni) + 12 * nl + 16 * k)
                pos = len(b) - blob + off
                spv = b[pos : pos + n * 4]
                if is_nt:
                    words = struct.unpack_from(f"<{n}I", spv, 0)
                    check_nt_writes(words, k in nt_outs)
                subprocess.run([args.validator, "--target-env", "vulkan1.3", "-"], input=spv, check=True)
                count += 1
        print(f"Validated SPIR-V modules: {count} (NT16 bundles: {len(nt_paths)}/{len(PROFILES)})")


if __name__ == "__main__":
    main()
