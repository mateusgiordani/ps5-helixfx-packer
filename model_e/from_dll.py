# SPDX-License-Identifier: GPL-3.0-only
"""Build Model E profiles from a trusted local Vulkan DLL."""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from compact import compact
from pack_hxbin import pack_bundle, verify_bundle


PROFILES = {
    "1080-2160": ("--4k1080", 1920, 3840),
    "1440-1440": ("--native1440", 2560, 2560),
    "1440-2160": ("--4k1440", 2560, 3840),
    "720-1440": ("--e33", 1280, 2560),
    "720-2160": ("--4k720", 1280, 3840),
    "1080-1440": ("--1440p", 1920, 2560),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dll", type=Path)
    ap.add_argument("--capture-exe", type=Path, required=True)
    ap.add_argument("-o", type=Path, required=True)
    ap.add_argument("--profile", choices=[*PROFILES, "all"], default="1080-1440")
    ap.add_argument("--wave32", action="store_true")
    args = ap.parse_args()
    failed = []
    for profile in PROFILES if args.profile == "all" else [args.profile]:
        try:
            build(args, profile)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"Failed {profile}: {exc}", flush=True)
            failed.append(profile)
    if failed:
        raise SystemExit("Failed profiles: " + ", ".join(failed))


def build(args, profile):
    flag, lw, ow = PROFILES[profile]
    lh, oh = profile.split("-")
    print("Building", profile, flush=True)
    probes = {"base": [], "jitter-a": ["--jitter", "0.25", "-0.375"],
              "jitter-b": ["--jitter", "-0.125", "0.3125"], "reset": ["--reset-all"]}
    with tempfile.TemporaryDirectory(prefix="helixsr-") as tmp:
        root = Path(tmp) / "artifacts"
        for name, extra in probes.items():
            work = root if name == "base" else root / name
            work.mkdir(exist_ok=True)
            shutil.copyfile(args.dll, work / "helixsr.dll")
            shutil.copyfile(args.capture_exe, work / "capture.exe")
            (work / "helixsr.ini").write_text(f"[Upscaling]\nNetworkResolution = full\nDeepReuse = exact\n[Sharpening]\nSharpener = off\n[Compatibility]\nWaveSize = {32 if args.wave32 else 64}\n")
            print("Capturing", name, flush=True)
            subprocess.run([str(work / "capture.exe"), "--sequence", flag, "--mvlo", *extra],
                           cwd=work, check=True, timeout=180)
        rows = [(op, list(map(int, values))) for op, *values in
                map(str.split, (root / "frame.txt").read_text().splitlines())]
        out = root / "compact"
        out.mkdir()
        shutil.copyfile(root / "frame.bin", out / "frame.bin")
        (out / "frame.txt").write_text("".join(op + " " + " ".join(map(str, values)) + "\n"
                                               for op, values in compact(rows)))
        bundle = pack_bundle(root, root, wave32=args.wave32)
        if bundle.name != f"model-e-{'w32-' if args.wave32 else ''}{lw}x{lh}-{ow}x{oh}.hxbin":
            raise ValueError("capture dimensions differ from requested profile")
        verify_bundle(bundle)
        if not args.wave32:  # Older capture helpers only understand legacy packs.
            subprocess.run([str(root / "capture.exe"), "--verify", bundle.name], cwd=root, check=True)
        args.o.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle, args.o / bundle.name)
        print("Saved", args.o / bundle.name)


if __name__ == "__main__":
    main()
