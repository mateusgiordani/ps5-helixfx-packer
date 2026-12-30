# SPDX-License-Identifier: GPL-3.0-only
"""Pack and verify HXPS5K01 Model K BYOF bundles from local k_frame_prep recordings."""
import argparse
import errno
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ro_weights

AUX = ["expo_sum.spv", "dump_reduce.spv", "dump_expo.spv", "dump_input.spv", "dump_keep.spv"]
MAX_TOTAL = 32 << 20
MAX_PART = 4 << 20

# Pins mirror hxk_header_ok in include/hxk_bundle.h.
PINS = {
    (1280, 720, 2560, 1440): (0x763CBBB2, 0xFCB5ECF4, 0xF1DF3BDE),
    (1920, 1080, 2560, 1440): (0x763CBBB2, 0x4F34B80B, 0x297A050F),
    (1280, 720, 3840, 2160): (0x16F65D72, 0x09D50D0D, 0x92050C73),
}

OUTPUT_SHAPES = {
    (1280, 720, 2560, 1440): ("SPV_OUT_SHAPE_22.spv", "0de7ee30e947ccc15a3cd8bdbcd1c461b5170a7d23054e6cfccf66e9f81c5b4f"),
    (1920, 1080, 2560, 1440): ("SPV_OUT_LO_CONSTRELAX.spv", "df43238e3de86345e9013efc888b62e87efb46817e636ca26197b19356f28ce9"),
    (1280, 720, 3840, 2160): ("SPV_OUT_SHAPE_38.spv", "fbd3b1f35084a08aa0ba79a1c874dfc13a660de9af07c36c03f9208752fabf86"),
}

OUTPUT_PART_PINS_1440 = {
    720: (0x6B374172, 0xAF4051B6, 0xDD95A063, 0x38F07957),
    1080: (0x18DEC413, 0x6181F157, 0x757164E6, 0x145B73AA),
}


def fnv(blob: bytes) -> int:
    h = 2166136261
    for b in blob:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def names(folder: Path):
    net = re.findall(r'"(SPV_[A-Z0-9_]+\.spv)"', (folder / "ktable.h").read_text())
    if len(set(net)) != 28 or len(net) != 28:
        raise ValueError("Expected 28 unique network shaders in ktable.h")
    return AUX + net


def variant(blob: bytes, profile: str) -> bytes:
    """Apply optional SPIR-V 1.6 Nontemporal (0x4000) output store mask to verified K output shaders."""
    if hashlib.sha256(blob).hexdigest() not in {h for _, h in OUTPUT_SHAPES.values()}:
        raise ValueError("Unknown K output shader")
    if profile == "base":
        return blob
    bindings = {"version": set(), "all": {8, 9, 10, 11}, "eight": {8}, "others": {9, 10, 11}}[profile]
    w = list(struct.unpack(f"<{len(blob) // 4}I", blob))
    w[1] = 0x10600
    bmap, loads, stores = {}, {}, []
    i = 5
    while i < len(w):
        n, op = divmod(w[i], 65536)
        if op == 71 and w[i + 2] == 33:
            bmap[w[i + 1]] = w[i + 3]
        if op == 61:
            loads[w[i + 2]] = w[i + 3]
        if op == 99:
            b = bmap[loads[w[i + 1]]]
            stores.append(b)
            if n != 5 or (w[i + 4] & 0x4000):
                raise ValueError("Unexpected image operands on K output store")
            if b in bindings:
                w[i + 4] |= 0x4000
        i += n
    if stores != [8, 8, 8, 8, 9, 10, 11]:
        raise ValueError(f"Unexpected output store bindings: {stores}")
    return struct.pack(f"<{len(w)}I", *w)


STACK_FLAG = 32
STACK_COUNTS = dict(zip((3, *range(5, 32)), (
    4, 8, 12, 14, 7, 2, 3, 4, 8, 8, 8, 2, 2, 3, 4, 8, 8, 4, 2, 3, 4, 8, 8, 4, 3, 8, 8, 6,
)))
# SHA-256 over the ordered source module digests, before RO or Wave32.
STACK_SOURCE = "0256c7c0ce5f38c05639e9238c8fa955f5767c1d00a440235c92d64d08b02e30"
STACK_BUFFERS = (0xE8144C47, 0xE4168175, 0x1F1839F9, 0x581ABA33)
STACK_OUTPUT = {
    (720, 1440): (0x1D19D363, 0xCCA77257),
    (1080, 1440): (0xB6F03666, 0x8172EF2A),
    (720, 2160): (0x6A352DC9, 0xA92EB9CD),
}


def stream_stores(blob: bytes, stage: int) -> bytes:
    """Follow StorageBuffer pointers only. Preserve optional alignment and scope operands."""
    if len(blob) < 20 or len(blob) % 4:
        raise ValueError("Truncated stack shader")
    words = struct.unpack(f"<{len(blob) // 4}I", blob)
    if words[0] != 0x07230203 or words[1] not in (0x10500, 0x10600):
        raise ValueError("Unexpected stack shader header")
    out = list(words[:5])
    bindings, pointers = {}, set()
    targets = {64} if stage == 3 else {12, 13}
    at, count = 5, 0
    while at < len(words):
        n, op = divmod(words[at], 65536)
        if not n or at + n > len(words) or (op in (59, 65, 66, 83) and n < 4) or (op in (62, 71) and n < 3):
            raise ValueError("Malformed stack instruction")
        a = list(words[at:at+n])
        at += n
        if op == 71 and a[2] == 33:  # OpDecorate Binding
            if n != 4 or a[1] in bindings:
                raise ValueError("Ambiguous stack binding")
            bindings[a[1]] = a[3]
        elif op == 59 and a[3] == 12 and bindings.get(a[2]) in targets:
            pointers.add(a[2])
        elif op in (65, 66, 83) and a[3] in pointers:
            pointers.add(a[2])
        elif op == 62 and a[1] in pointers:
            if n == 3:
                a[0] += 1 << 16
                a.append(0)
            a[3] |= 4
            count += 1
        out.extend(a)
    if count != STACK_COUNTS.get(stage):
        raise ValueError(f"Unexpected stack store count at stage {stage}: {count}")
    return struct.pack(f"<{len(out)}I", *out)


def build(folder: Path, kernels: Path, wave32: bool, nt: str, validator: str, expected=None, ro: bool = False) -> bytes:
    frames = (folder / "frames.bin").read_bytes()
    layout = frames[:2376]
    magic, w, h = struct.unpack_from("<4sII", layout)
    if magic != b"KLY1" or (w, h) not in ((2560, 1440), (3840, 2160)):
        raise ValueError("Unknown K profile")
    parts = [frames[5148:9916] + frames[2380:5068], (folder / "arena.bin").read_bytes()]
    signature = tuple(map(fnv, [layout] + parts))
    pair = next((key for key, value in PINS.items() if signature == value), None)
    if pair is None or pair[2:] != (w, h) or (expected and pair != expected):
        raise ValueError(f"{folder}: unverified or mismatched K trace, layout, template or tables")
    lw, lh = pair[:2]
    if ro:
        ro_weights.check_layout(layout, parts[0][4768:], parts[1])
    stage_names = names(folder)
    modules = [((folder if i < 5 else kernels) / name).read_bytes()
               for i, name in enumerate(stage_names)]
    if nt == "stack":
        source = hashlib.sha256(b"".join(hashlib.sha256(modules[i]).digest() for i in STACK_COUNTS))
        if source.hexdigest() != STACK_SOURCE:
            raise ValueError("Unknown stack source shaders")
    for i, (name, blob) in enumerate(zip(stage_names, modules)):
        if i == 32:
            if (name, hashlib.sha256(blob).hexdigest()) != OUTPUT_SHAPES[pair]:
                raise ValueError(f"{folder}: K output shader {name} does not match recorded pair {pair}")
        if ro and i - 5 in ro_weights.STAGES:
            blob = ro_weights.rewrite(blob, i - 5)
        if nt == "stack" and i in STACK_COUNTS:
            blob = stream_stores(blob, i)
        if i == 32:
            blob = variant(blob, "others" if nt == "stack" else nt)
        if wave32:
            blob = blob[:8] + struct.pack("<I", 0x4832) + blob[12:]
        subprocess.run([validator, "--target-env", "vulkan1.3", "-"], input=blob, check=True)
        parts.append(blob)
    pos = 2836
    entries = bytearray()
    for i, blob in enumerate(parts):
        if not 0 < len(blob) <= MAX_PART:
            raise ValueError(f"{folder}: part {i} size {len(blob)} exceeds 4 MiB cap")
        entries.extend(struct.pack("<III", pos, len(blob), fnv(blob)))
        pos += len(blob)
    if pos > MAX_TOTAL:
        raise ValueError(f"{folder}: total size {pos} exceeds 32 MiB cap")
    flags = 10 | int(wave32) | (4 if nt == "all" else 0) | (ro_weights.FLAG if ro else 0)
    if nt == "stack":
        flags |= STACK_FLAG
    header = struct.pack("<8s7I", b"HXPS5K01", pos, flags, lw, lh, w, h, 33) + entries + layout
    return header + struct.pack("<I", fnv(header)) + b"".join(parts)


def publish(path: Path, data: bytes) -> str:
    if path.exists():
        if path.read_bytes() == data:
            return "verified"
        raise FileExistsError(f"{path}: destination already exists with different content")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        with staged.open("wb") as out:
            if out.write(data) != len(data):
                raise OSError("short Model K write")
            out.flush()
            os.fsync(out.fileno())
        if os.name == "nt":
            os.rename(staged, path)
        else:
            try:
                os.link(staged, path)
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV):
                    raise
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                with os.fdopen(fd, "wb") as out:
                    if out.write(data) != len(data):
                        raise OSError("short Model K write")
                    out.flush()
                    os.fsync(out.fileno())
    finally:
        staged.unlink(missing_ok=True)
    return str(len(data))


def verify_hxk(path: Path) -> None:
    blob = path.read_bytes()
    if len(blob) < 2836 or len(blob) > MAX_TOTAL or blob[:8] != b"HXPS5K01":
        raise ValueError(f"{path}: not a valid HXPS5K01 bundle (size/magic)")
    total, flags, lw, lh, ow, oh, n_stages = struct.unpack_from("<7I", blob, 8)
    stored_hdr_hash = struct.unpack_from("<I", blob, 2832)[0]
    if total != len(blob) or n_stages != 33 or stored_hdr_hash != fnv(blob[:2832]):
        raise ValueError(f"{path}: header length/stage/hash mismatch")
    pair = (lw, lh, ow, oh)
    if pair not in PINS:
        raise ValueError(f"{path}: unregistered profile {pair}")
    at = 2836
    part_hashes = []
    for i in range(35):
        off, sz, digest = struct.unpack_from("<3I", blob, 36 + i * 12)
        if not 0 < sz <= MAX_PART or off != at or off + sz > len(blob) or fnv(blob[off : off + sz]) != digest:
            raise ValueError(f"{path}: corrupted part {i}")
        part_hashes.append(digest)
        at += sz
    if at != len(blob):
        raise ValueError(f"{path}: trailing bytes after last part")
    layout_hash = fnv(blob[456:2832])
    if (layout_hash, part_hashes[0], part_hashes[1]) != PINS[pair]:
        raise ValueError(f"{path}: layout/template/table signature mismatch")
    if (flags & ~(21 | STACK_FLAG)) != 10 or (flags & STACK_FLAG and flags & 4):
        raise ValueError(f"{path}: unsupported flags 0x{flags:x}")
    if flags & STACK_FLAG:
        hashes = struct.pack("<28I", *(part_hashes[i + 2] for i in STACK_COUNTS))
        if fnv(hashes) != STACK_BUFFERS[(flags & 1) + 2 * bool(flags & ro_weights.FLAG)]:
            raise ValueError(f"{path}: stack buffer shader pin mismatch")
        if part_hashes[34] != STACK_OUTPUT[lh, oh][flags & 1]:
            raise ValueError(f"{path}: stack output shader pin mismatch")
    elif oh == 1440:
        flavour = (flags & 1) | ((flags & 4) >> 1)
        if part_hashes[34] != OUTPUT_PART_PINS_1440[lh][flavour]:
            raise ValueError(f"{path}: 1440p output shader pin mismatch for {lw}x{lh} flags=0x{flags:x}")
    ro_tag = " ro-weights" if (flags & ro_weights.FLAG) else ""
    print(f"OK {path} ({lw}x{lh} -> {ow}x{oh}, flags=0x{flags:x}{ro_tag}, {len(blob):,} B, sha256={hashlib.sha256(blob).hexdigest()[:16]}...)")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", help="Recording folder (or parent with frame-<lh>-<oh> when --all)")
    p.add_argument("kernels", type=Path, nargs="?", help="Directory with extracted Preset K SPV_*.spv shaders")
    p.add_argument("out", type=Path, nargs="?", help="Output file (or output directory when --all)")
    p.add_argument("--verify", type=Path, default=None, help="Verify an existing HXPS5K01 .hxbin file")
    p.add_argument("--wave32", action="store_true", help="Tag SPIR-V modules with 0x4832 for PS5 Wave32")
    hints = p.add_mutually_exclusive_group()
    hints.add_argument("--nt-stack", action="store_true", help="Experimental nontemporal scratch and history stores")
    hints.add_argument("--nt", action="store_true", help="Apply experimental SPIR-V 1.6 Nontemporal stores on stage 32")
    p.add_argument("--ro-weights", action="store_true", help="Split static weight tables onto read-only binding 14 (requires HelixFX v1.4.1+, -5.58%% bit-exact)")
    p.add_argument("--validator", default="spirv-val", help="Path to spirv-val executable")
    p.add_argument("--all", action="store_true", help="Scan frame-<lh>-<oh> directories and write available pairs to out/")
    a = p.parse_args()
    profile = "stack" if a.nt_stack else "all" if a.nt else "base"

    try:
        if a.verify is not None:
            verify_hxk(a.verify)
            return
        if not (a.folder and a.kernels and a.out):
            p.error("folder, kernels, and out are required unless --verify is used")

        if a.all:
            a.out.mkdir(parents=True, exist_ok=True)
            count = 0
            for pair in PINS:
                lw, lh, ow, oh = pair
                folder = a.folder / f"frame-{lh}-{oh}"
                if not (folder / "frames.bin").is_file():
                    print(f"{folder}: missing trace/layout")
                    continue
                data = build(folder, a.kernels, a.wave32, profile, a.validator, pair, ro=a.ro_weights)
                prefix = "model-k-w32" if a.wave32 else "model-k"
                path = a.out / f"{prefix}-{lw}x{lh}-{ow}x{oh}.hxbin"
                print(path, publish(path, data))
                count += 1
            if not count:
                p.error("No verified K traces found")
            return

        data = build(a.folder, a.kernels, a.wave32, profile, a.validator, ro=a.ro_weights)
        print(a.out, publish(a.out, data))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
