# SPDX-License-Identifier: GPL-3.0-only
"""Generate Wave32 (and optional NT16) Model E HXPS5B01 packs from your local HelixSR Vulkan DLL."""
import argparse
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAVE32_MARK = 0x4832


def replace_once(s: str, old: str, new: str) -> str:
    if s.count(old) != 1:
        raise ValueError(f"Expected unique match for {old!r}")
    return s.replace(old, new)


def tag_wave32(bundle: Path, packer_dir: Path) -> None:
    """Tag every SPIR-V shader header generator word with 0x4832 (Wave32) and update FNV-64."""
    sys.path.insert(0, str(packer_dir))
    from pack_hxbin import fnv64, verify_bundle

    verify_bundle(bundle)
    raw = bytearray(bundle.read_bytes())
    nb, ni, nl, np_cnt, nd, ng, npl, blob = struct.unpack_from("<8I", raw, 40)
    if not (0 < np_cnt <= 24 and 0 < ng <= 128 and npl == 3):
        raise ValueError(f"Unexpected Model E counts: pipes={np_cnt}, groups={ng}, plans={npl}")
    for k in range(np_cnt):
        off, n = struct.unpack_from("<2I", raw, 88 + 16 * (nb + ni) + 12 * nl + 16 * k)
        pos = len(raw) - blob + off
        if raw[pos : pos + 4] != b"\x03\x02#\x07" or n < 5 or pos + 4 * n > len(raw):
            raise ValueError(f"Invalid SPIR-V pipeline {k}")
        struct.pack_into("<I", raw, pos + 8, WAVE32_MARK)
    struct.pack_into("<Q", raw, 72, fnv64(raw[88:]))
    bundle.write_bytes(raw)
    verify_bundle(bundle)


def pack_wave32(dll: Path, capture_exe: Path, profile: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="helixfx-w32-", dir=out_dir) as tmp:
        work = Path(tmp)
        packer = work / "packer"
        packer.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / "compact.py", packer / "compact.py")
        for fname in ("pack_hxbin.py", "from_dll.py"):
            s = (HERE / fname).read_text(encoding="utf-8")
            s = replace_once(s, "model-e-{lw}", "model-e-w32-{lw}")
            if fname == "pack_hxbin.py":
                s = replace_once(s, "FLAG_WAVE64 = 1 << 0", "FLAG_WAVE64 = 1 << 2")
                s = s.replace("wave != 64", "wave != 32").replace("wave64", "wave32").replace("FLAG_WAVE64", "FLAG_WAVE32")
            else:
                s = replace_once(s, "WaveSize = 64", "WaveSize = 32")
                verify_line = next(x for x in s.splitlines() if '"--verify"' in x)
                s = replace_once(s, verify_line, "")
            (packer / fname).write_text(s, encoding="utf-8")

        subprocess.run(
            [sys.executable, "-B", str(packer / "from_dll.py"), str(dll),
             "--capture-exe", str(capture_exe), "--profile", profile, "-o", str(work)],
            check=True,
        )
        bundles = sorted(work.glob("model-e-w32-*.hxbin"))
        expected = 6 if profile == "all" else 1
        if len(bundles) != expected:
            raise ValueError(f"Incomplete set of Wave32 profiles: got {len(bundles)}, expected {expected}")
        for path in bundles:
            tag_wave32(path, packer)
            dest = out_dir / path.name
            path.replace(dest)
            print("Saved", dest, flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dll", type=Path, help="Path to your local HelixSR 3.4.1 --vulkan helixsr.dll")
    ap.add_argument("--capture-exe", type=Path, help="Path to compiled capture.exe (from model_e/reference.cpp)")
    ap.add_argument("--profile", default="all", choices=["all", "720-1440", "1080-1440", "1440-1440", "720-2160", "1080-2160", "1440-2160"])
    ap.add_argument("-o", "--out-dir", type=Path, default=Path("out/model-e-default"), help="Output directory for Wave32 packs")
    ap.add_argument("--nt16", action="store_true", help="Derive Nontemporal (NT16) output variants from --src-dir into --nt16-dir")
    ap.add_argument("--src-dir", type=Path, default=None, help="Input directory of Wave32 packs (for --nt16; defaults to --out-dir)")
    ap.add_argument("--nt16-dir", type=Path, default=Path("out/model-e-nt16"), help="Output directory for NT16 packs")
    args = ap.parse_args()

    if args.nt16:
        from pack_nt16 import main as nt16_main
        nt16_main(args.profile, src_dir=(args.src_dir or args.out_dir), dst_dir=args.nt16_dir)
        return

    if not args.dll or not args.capture_exe:
        ap.error("--dll and --capture-exe are required unless --nt16 is used")
    pack_wave32(args.dll.resolve(), args.capture_exe.resolve(), args.profile, args.out_dir.resolve())


if __name__ == "__main__":
    main()
