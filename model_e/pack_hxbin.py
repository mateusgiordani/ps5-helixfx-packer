#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pack a user's locally captured HelixSR Model E Vulkan graph into an HXPS5B01 .hxbin bundle for PS5 BYOF."""
from collections import defaultdict
from pathlib import Path
import argparse
import hashlib
import struct
import tempfile
import os

CAP = 64 << 20

MAGIC = b"HXPS5B01"
VERSION = 1
FLAG_WAVE64 = 1 << 0
FLAG_MVLO = 1 << 1
FLAG_WAVE32 = 1 << 2
WAVE32_TAG = 0x4832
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


def pack_bundle(capture_dir: Path, out_dir: Path, mvlo: bool = True, *, wave32: bool = False) -> Path:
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
    expected_wave = 32 if wave32 else 64
    for k, l_id, sh_id, wave in select("pipe"):
        if wave != expected_wave:
            raise ValueError(f"pipeline {k} has wave {wave}, expected wave{expected_wave}")
        layout = layouts_by_id[pl[l_id]]
        pids[k] = (len(pipes), layout)
        spv_off, spv_words = shaders[sh_id]
        if wave32:
            if spv_words < 5:
                raise ValueError("short SPIR-V header")
            struct.pack_into("<I", blob, spv_off + 8, WAVE32_TAG)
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

    validate_bindings(buffers, flat_layouts, pipes, descriptors, dispatches, plans)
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
        (FLAG_WAVE32 if wave32 else FLAG_WAVE64) | (FLAG_MVLO if mvlo else 0),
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
    out_path = out_dir / f"model-e-{'w32-' if wave32 else ''}{lw}x{lh}-{ow}x{oh}.hxbin"
    publish(out_path, hdr + payload)
    print(
        f"Wrote {out_path} ({out_path.stat().st_size / 1048576:.2f} MiB): "
        f"{lw}x{lh} -> {ow}x{oh}, {len(pipes)} pipes, {len(buffers)} bufs, "
        f"{len(images)} imgs, {len(dispatches)} dispatches, est VRAM {vram_bytes / 1048576:.1f} MiB"
    )
    return out_path


def validate_bindings(buffers, layouts, pipes, descriptors, dispatches, plans):
    resources = {rid: (size, usage) for rid, size, usage, _ in buffers}
    if len(resources) != len(buffers) or any(not 2 <= rid < 512 for rid in resources):
        raise ValueError("invalid buffer IDs")
    expected = []
    for _, _, first, count in pipes:
        if not 1 <= count <= 32 or first + count > len(layouts):
            raise ValueError("invalid pipeline layout")
        elements = set()
        slots = set()
        for slot, typ, n in layouts[first:first + count]:
            if slot in slots or not 0 <= slot < 128 or not 1 <= n <= 32 or typ not in (0, 2, 3, 6, 7):
                raise ValueError("invalid descriptor layout")
            slots.add(slot)
            elements.update((slot, i, typ) for i in range(n))
        expected.append(elements)
    for pipe, _, _, _, first, count in dispatches:
        if pipe >= len(pipes) or first + count > len(descriptors):
            raise ValueError("invalid dispatch")
        missing = expected[pipe].copy()
        for slot, elem, typ, rid, off, _, size in descriptors[first:first + count]:
            key = slot, elem, typ
            if key not in missing:
                raise ValueError("duplicate or unexpected descriptor")
            missing.remove(key)
            if typ in (6, 7):
                limit, usage = (UBO_BYTES, 0x10) if rid == 1 else resources.get(rid, (0, 0))
                whole = typ == 7 and size == (1 << 64) - 1
                if not usage & (0x10 if typ == 6 else 0x20) or not 0 <= off < limit or not (whole or 0 < size <= limit - off):
                    raise ValueError("invalid buffer descriptor")
        if missing:
            raise ValueError("incomplete descriptor coverage")
    for i, (first, count, _, *offsets) in enumerate(plans):
        if not 1 <= count <= 32 or first + count > len(dispatches):
            raise ValueError("invalid plan")
        for j, off in enumerate(offsets):
            optional = i == 0 and j in (2, 3, 6)
            if (not optional and not off) or off % 4 or not 0 <= off <= UBO_BYTES - 4:
                raise ValueError("invalid patch offset")
        if bool(offsets[2]) != bool(offsets[3]):
            raise ValueError("incomplete previous jitter pair")


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        with staged.open("wb") as out:
            if out.write(data) != len(data):
                raise OSError("short Model E write")
            out.flush()
            os.fsync(out.fileno())
        verify_bundle(staged)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def verify_bundle(path: Path):
    with path.open("rb") as src:
        raw = src.read(CAP + 1)
    if len(raw) > CAP:
        raise ValueError("bundle exceeds 64 MiB")
    if len(raw) < 88:
        raise ValueError("file smaller than 88-byte header")
    fields = struct.unpack_from("<8s16IQQ", raw, 0)
    magic, ver, flags, lw, lh, ow, oh, vram, ubo, nb, ni, nl, np, nd, ng, npl, bsz, csum, _ = fields
    if magic != MAGIC or ver != VERSION:
        raise ValueError(f"bad magic/version: {magic!r} v{ver}")
    expected = 88 + nb * 16 + ni * 16 + nl * 12 + np * 16 + nd * 32 + ng * 24 + npl * 40 + bsz
    if bsz < 16 or bsz % 4:
        raise ValueError("invalid blob size")
    if len(raw) != expected:
        raise ValueError(f"size mismatch: file {len(raw)} vs header {expected}")
    if flags not in (FLAG_WAVE64 | FLAG_MVLO, FLAG_WAVE32 | FLAG_MVLO) or _ or ubo != UBO_BYTES or npl != 3:
        raise ValueError("invalid bundle profile")
    if not (0 < lw <= ow <= 8192 and 0 < lh <= oh <= 8192):
        raise ValueError("invalid dimensions")
    counts = (nb, ni, nl, np, nd, ng)
    if any(not 0 < n <= limit for n, limit in zip(counts, (128, 64, 512, 24, 4096, 128))):
        raise ValueError("invalid table size")
    estimate = 8 * UBO_BYTES + (16 << 20)
    images = set()
    for i in range(nb + ni):
        rid, x, y, fmt = struct.unpack_from("<4I", raw, 88 + 16 * i)
        if i < nb:
            if not x or (fmt != NO_DATA and (fmt % 4 or fmt + x > bsz)):
                raise ValueError("invalid buffer size or upload range")
            estimate += x
        elif fmt in FMT_BPP and fmt != 76 and 0 < x <= 8192 and 0 < y <= 8192:
            if not 0 < rid < 512 or rid in images:
                raise ValueError("invalid image ID")
            images.add(rid)
            estimate += x * y * FMT_BPP[fmt]
        else:
            raise ValueError("invalid internal image")
    if estimate != vram:
        raise ValueError("inconsistent VRAM estimate")
    pos = 88 + 16 * (nb + ni)

    def table(fmt, count):
        nonlocal pos
        start = pos
        pos += struct.calcsize(fmt) * count
        return list(struct.iter_unpack(fmt, raw[start:pos]))

    layouts, pipes = table("<3I", nl), table("<4I", np)
    descriptors = table("<6IQ", nd)
    dispatches, plans = table("<6I", ng), table("<10I", npl)
    for off, words, _, _ in pipes:
        if off % 4 or words < 5 or off + 4 * words > bsz or raw[pos+off:pos+off+4] != SPV_MAGIC:
            raise ValueError("invalid SPIR-V range or magic")
        generator, = struct.unpack_from("<I", raw, pos + off + 8)
        if (generator == WAVE32_TAG) != bool(flags & FLAG_WAVE32):
            raise ValueError("SPIR-V wave profile mismatch")
    for _, x, y, z, first, count in dispatches:
        if not (x and y and z):
            raise ValueError("empty dispatch")
        for _, _, typ, rid, *_ in descriptors[first:first+count]:
            if typ == 0 and rid > 1:
                raise ValueError("invalid sampler")
            if typ in (2, 3) and rid not in images and not 512 <= rid < 516:
                raise ValueError("invalid image reference")
    for _, _, off, *_ in plans:
        if off % 4 or off + UBO_BYTES > bsz:
            raise ValueError("plan UBO template out of bounds")
    validate_bindings(list(struct.iter_unpack("<4I", raw[88:88 + 16 * nb])),
                      layouts, pipes, descriptors, dispatches, plans)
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
    try:
        if args.verify:
            verify_bundle(args.verify)
        elif args.capture_dir:
            pack_bundle(args.capture_dir, args.out_dir)
        else:
            ap.error("provide capture_dir or --verify <file.hxbin>")
    except (OSError, ValueError, struct.error, KeyError, IndexError, OverflowError) as exc:
        ap.error(f"{args.verify or args.capture_dir}: {exc}")


if __name__ == "__main__":
    main()
