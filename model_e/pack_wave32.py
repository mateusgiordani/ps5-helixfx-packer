# SPDX-License-Identifier: GPL-3.0-only
"""Generate Wave32 (and optional NT16) Model E HXPS5B01 packs from your local HelixSR Vulkan DLL."""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def pack_wave32(dll: Path, capture_exe: Path, profile: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="helixfx-w32-", dir=out_dir) as tmp:
        work = Path(tmp)
        subprocess.run(
            [sys.executable, "-B", str(HERE / "from_dll.py"), str(dll), "--wave32",
             "--capture-exe", str(capture_exe), "--profile", profile, "-o", str(work)],
            check=True,
        )
        bundles = sorted(work.glob("model-e-w32-*.hxbin"))
        expected = 6 if profile == "all" else 1
        if len(bundles) != expected:
            raise ValueError(f"Incomplete set of Wave32 profiles: got {len(bundles)}, expected {expected}")
        for path in bundles:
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
