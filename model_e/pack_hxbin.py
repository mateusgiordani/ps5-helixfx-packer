#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pack a user's locally captured HelixSR Model E Vulkan graph into an HXPS5B01 .hxbin bundle for PS5 BYOF."""
from collections import defaultdict
from pathlib import Path
import argparse
import hashlib
import struct
import sys

MAGIC = b"HXPS5B01"
VERSION = 1
FLAG_WAVE64 = 1 << 0
FLAG_MVLO = 1 << 1
UBO_BYTES = 8192
NO_DATA = 0xFFFFFFFF
SPV_MAGIC = b"\x03\x02\x23\x07"
FMT_BPP = {97: 8, 83: 4, 76: 4, 100: 4, 37: 4, 44: 4}


def fnv64(data: bytes) -> int:
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def parse_rows(path: Path):
    return [(op, list(map(int, args))) for op, *args in map(str.split, path.read_text(encoding="ascii").splitlines())]


def read_ubo_constants(folder: Path):
    blob = (folder / "frame.bin").read_bytes()
    out = []
    for op, a in parse_rows(folder / "frame.txt"):
        if op in ("upload", "patch") and a[0] == 2:
            _, start, n, pos = a
            if start != len(out) * 524288:
                raise ValueError(f"unexpected UBO upload offset {start} in {folder}")
            out.append(blob[pos : pos + min(n, UBO_BYTES)].ljust(UBO_BYTES, b"\0"))
    if len(out) < 3:
        raise ValueError(f"expected at least 3 UBO frames in {folder}, got {len(out)}")
    return out


def align16(buf: bytearray):
    rem = len(buf) & 15
    if rem:
        buf.extend(b"\0" * (16 - rem))


def pack_bundle(capture_dir: Path, out_dir: Path, mvlo: bool = True) -> Path:
    compact = capture_dir / "compact"
    src_dir = compact if (compact / "frame.txt").is_file() else capture_dir
    ops = parse_rows(src_dir / "frame.txt")
    data = (src_dir / "frame.bin").read_bytes()

    def select(tag):
        return [a for op, a in ops if op == tag]

    externals = select("external")
    if len(externals) != 4:
        raise ValueError(f"expected 4 external images, got {len(externals)}")
    ext_by_idx = {a[0]: a for a in externals}
    if set(ext_by_idx) != set(range(4)) or not mvlo:
        raise ValueError("expected four external images and mvlo")
    if any(ext_by_idx[i][3:5] != ext_by_idx[0][3:5] for i in (1, 2)):
        raise ValueError("depth and motion vectors must match render resolution")
    lw, lh = ext_by_idx[0][3], ext_by_idx[0][4]
    ow, oh = ext_by_idx[3][3], ext_by_idx[3][4]
    ext_map = {a[1]: 512 + [2, 1, 0, 3][a[0]] for a in externals}

    mem = {k: m for k, m, off in select("memory") if off == 0}
    uploads = {k: data[pos : pos + n] for k, off, n, pos in select("upload") if off == 0}
    if mem.get(1) != 2:
        raise ValueError("expected UBO buffer 1 bound to memory 2")
    if select("copy"):
        raise ValueError("capture still contains staging copies; run compact pass first")

    blob = bytearray()
    buffers = []
    buf_vram = 0
    for k, size, usage in select("buffer"):
        if k == 1:
            continue
        buf_vram += size
        raw = uploads.get(mem[k])
        if raw is not None:
            if len(raw) != size:
                raise ValueError(f"buffer {k} upload size mismatch")
            align16(blob)
            data_off = len(blob)
            blob.extend(raw)
        else:
            data_off = NO_DATA
        buffers.append((k, size, usage, data_off))

    images = []
    img_vram = 0
    img_fmt_map = {}
    for k, w, h, fmt, *_ in select("image"):
        eff_fmt = 83 if fmt == 76 else fmt  # ps5vk: R16_SFLOAT storage -> R16G16_SFLOAT
        images.append((k, w, h, eff_fmt))
        img_fmt_map[k] = eff_fmt
        img_vram += w * h * FMT_BPP[eff_fmt]

    views = {k: ext_map.get(im, im) for k, im, fmt in select("view")}
    for k, im, fmt in select("view"):
        if im not in ext_map and img_fmt_map[im] != (83 if fmt == 76 else fmt):
            raise ValueError(f"image view {k} format mismatch")

    shaders = {}
    for k, n, pos in select("shader"):
        spv = data[pos : pos + n]
        if len(spv) != n or n % 4 != 0 or spv[:4] != SPV_MAGIC:
            raise ValueError(f"shader {k} is not valid SPIR-V")
        align16(blob)
        shaders[k] = (len(blob), n // 4)
        blob.extend(spv)

    pl = dict(select("pl"))
    samplers = {a[0]: a[1] for a in select("sampler")}
    layouts_by_id = defaultdict(list)
    for k, *a in select("layout"):
        layouts_by_id[k].append(a)

    pipes = []
    pids = {}
    flat_layouts = []
    for k, l_id, sh_id, wave in select("pipe"):
        if wave != 64:
            raise ValueError(f"pipeline {k} has wave {wave}, PS5 requires wave64")
        layout = layouts_by_id[pl[l_id]]
        pids[k] = (len(pipes), layout)
        spv_off, spv_words = shaders[sh_id]
        pipes.append((spv_off, spv_words, len(flat_layouts), len(layout)))
        flat_layouts.extend((a[0], a[1], a[2]) for a in layout)

    bindings = defaultdict(list)
    descriptors = []
    dispatches = []
    starts = [0]
    for op, a in ops:
        if op == "next":
            starts.append(len(dispatches))
            if len(starts) == 4:
                break
        elif op in ("img", "buf"):
            bindings[a[0]].append(a[1:])
        elif op == "dispatch":
            pipe_id, ds_key, gx, gy, gz = a
            p_idx, layout = pids[pipe_id]
            first = len(descriptors)
            for slot, typ, count, samp in layout:
                if samp:
                    descriptors.append((slot, 0, 0, samplers[samp], 0, 0, 0))
            for slot, elem, typ, res, *tail in bindings[ds_key]:
                if typ in (2, 3):
                    descriptors.append((slot, elem, typ, views[res], 0, 0, 0))
                else:
                    off, sz = tail
                    if res == 1:
                        off -= (len(starts) - 1) * 524288
                        if off < 0 or off + sz > UBO_BYTES:
                            raise ValueError(f"UBO slice out of range: {off}+{sz}")
                    descriptors.append((slot, elem, typ, res, off, 0, sz))
            if len(descriptors) - first != sum(x[2] for x in layout):
                raise ValueError(f"descriptor coverage mismatch on dispatch {len(dispatches)}")
            dispatches.append((p_idx, gx, gy, gz, first, len(descriptors) - first))

    if len(starts) != 4:
        raise ValueError(f"expected 3 frame plans (initial, odd, even), found {len(starts) - 1}")

    original = read_ubo_constants(src_dir)
    has_probes = all((capture_dir / p / "frame.txt").is_file() for p in ("jitter-a", "jitter-b", "reset"))
    if has_probes:
        ja = read_ubo_constants(capture_dir / "jitter-a")
        jb = read_ubo_constants(capture_dir / "jitter-b")
        rst = read_ubo_constants(capture_dir / "reset")
    else:
        raise ValueError("capture directory must include jitter-a, jitter-b, and reset probe subdirectories")

    plans = []
    for f in range(3):
        align16(blob)
        args_off = len(blob)
        blob.extend(original[f])
        diff = lambda a, b: [i for i in range(0, UBO_BYTES, 4) if a[i : i + 4] != b[i : i + 4]]
        jit = diff(original[f], ja[f])
        if len(jit) != (4 if f == 0 else 6):
            raise ValueError(f"plan {f}: expected {4 if f == 0 else 6} jitter floats, found {len(jit)}")
        xy = [*jit[:2], *(jit[2:4] if f else [0, 0]), *jit[-2:]]
        for probe, jx, jy in ((ja, 0.25, -0.375), (jb, -0.125, 0.3125)):
            expected_vals = (jx, jy, jy, jx, jy, jx)
            for off, val in zip(xy, expected_vals):
                if off and struct.unpack_from("<f", probe[f], off)[0] != val:
                    raise ValueError(f"plan {f}: jitter probe mismatch at UBO offset {off}")
        flags = diff(original[f], rst[f])
        if len(flags) != (0 if f == 0 else 1):
            raise ValueError(f"plan {f}: expected {0 if f == 0 else 1} reset offset, found {len(flags)}")
        if flags and struct.unpack_from("<I", rst[f], flags[0])[0] != 1:
            raise ValueError(f"plan {f}: reset flag value != 1")
        plans.append((starts[f], starts[f + 1] - starts[f], args_off, *xy, flags[0] if flags else 0))

    align16(blob)
    # VRAM estimate: buffers + images + 8*8KB UBOs + 16 MiB tiling/alignment margin
    vram_bytes = buf_vram + img_vram + 8 * UBO_BYTES + (16 << 20)

    payload = bytearray()
    for row in buffers:
        payload.extend(struct.pack("<4I", *row))
    for row in images:
        payload.extend(struct.pack("<4I", *row))
    for row in flat_layouts:
        payload.extend(struct.pack("<3I", *row))
    for row in pipes:
        payload.extend(struct.pack("<4I", *row))
    for row in descriptors:
        payload.extend(struct.pack("<6IQ", *row))
    for row in dispatches:
        payload.extend(struct.pack("<6I", *row))
    for row in plans:
        payload.extend(struct.pack("<10I", *row))
    payload.extend(blob)

    checksum = fnv64(payload)
    hdr = struct.pack(
        "<8s16IQQ",
        MAGIC,
        VERSION,
        FLAG_WAVE64 | (FLAG_MVLO if mvlo else 0),
        lw,
        lh,
        ow,
        oh,
        vram_bytes,
        UBO_BYTES,
        len(buffers),
        len(images),
        len(flat_layouts),
        len(pipes),
        len(descriptors),
        len(dispatches),
        len(plans),
        len(blob),
        checksum,
        0,
    )
    assert len(hdr) == 88
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"model-e-{lw}x{lh}-{ow}x{oh}.hxbin"
    out_path.write_bytes(hdr + payload)
    print(
        f"Wrote {out_path} ({out_path.stat().st_size / 1048576:.2f} MiB): "
        f"{lw}x{lh} -> {ow}x{oh}, {len(pipes)} pipes, {len(buffers)} bufs, "
        f"{len(images)} imgs, {len(dispatches)} dispatches, est VRAM {vram_bytes / 1048576:.1f} MiB"
    )
    return out_path


def verify_bundle(path: Path):
    raw = path.read_bytes()
    if len(raw) < 88:
        raise ValueError("file smaller than 88-byte header")
    fields = struct.unpack_from("<8s16IQQ", raw, 0)
    magic, ver, flags, lw, lh, ow, oh, vram, ubo, nb, ni, nl, np, nd, ng, npl, bsz, csum, _ = fields
    if magic != MAGIC or ver != VERSION:
        raise ValueError(f"bad magic/version: {magic!r} v{ver}")
    expected = 88 + nb * 16 + ni * 16 + nl * 12 + np * 16 + nd * 32 + ng * 24 + npl * 40 + bsz
    if len(raw) != expected:
        raise ValueError(f"size mismatch: file {len(raw)} vs header {expected}")
    if flags != FLAG_WAVE64 | FLAG_MVLO or _ or ubo != UBO_BYTES or npl != 3:
        raise ValueError("invalid bundle profile")
    if not (0 < lw <= ow <= 8192 and 0 < lh <= oh <= 8192):
        raise ValueError("invalid dimensions")
    counts = (nb, ni, nl, np, nd, ng)
    if any(not 0 < n <= limit for n, limit in zip(counts, (128, 64, 512, 24, 4096, 128))):
        raise ValueError("invalid table size")
    estimate = 8 * UBO_BYTES + (16 << 20)
    for i in range(nb + ni):
        rid, x, y, fmt = struct.unpack_from("<4I", raw, 88 + 16 * i)
        if i < nb:
            estimate += x
        elif fmt in FMT_BPP and fmt != 76 and 0 < x <= 8192 and 0 < y <= 8192:
            estimate += x * y * FMT_BPP[fmt]
        else:
            raise ValueError("invalid internal image")
    if estimate != vram:
        raise ValueError("inconsistent VRAM estimate")
    actual = fnv64(raw[88:])
    if actual != csum:
        raise ValueError(f"FNV-64 mismatch: {actual:#x} != {csum:#x}")
    print(
        f"SHA256={hashlib.sha256(raw).hexdigest()} OK {path.name}: {lw}x{lh}->{ow}x{oh}, flags={flags:#x}, "
        f"pipes={np}, bufs={nb}, imgs={ni}, dispatches={ng}, est_vram={vram/1048576:.1f} MiB, fnv64={csum:016x}"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify", type=Path, help="verify an existing .hxbin bundle")
    ap.add_argument("capture_dir", type=Path, nargs="?", help="local capture directory containing compact/ + probes")
    ap.add_argument("-o", "--out-dir", type=Path, default=Path("."), help="output directory for .hxbin")
    args = ap.parse_args()
    if args.verify:
        verify_bundle(args.verify)
        return
    if not args.capture_dir:
        ap.error("provide capture_dir or --verify <file.hxbin>")
    out = pack_bundle(args.capture_dir, args.out_dir)
    verify_bundle(out)


if __name__ == "__main__":
    main()
