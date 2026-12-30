# SPDX-License-Identifier: GPL-3.0-only
"""Extract external F4PS5B01 FSR4 packs (fsr4-f8-lite.f4bin / fsr4-f8-full.f4bin) from your local F8 ELF.

Never distribute generated .f4bin files or fsr4_f4_data.h tables.
"""
import argparse
import json
import os
import struct
import tempfile
from hashlib import sha256
from pathlib import Path

EXPECTED_F8_SHA256 = "3e247b93269c85fe9347b82049575d93b82fa4799f617c3f3b57b10cb0dc5a76"


def atomic_write(path: Path, data: bytes) -> None:
    """Publish one complete file, preserving the previous file on failure."""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    staged = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def write_packs(dest: Path, output: list, payloads: dict, members: list) -> None:
    """Write fsr4-f8-lite.f4bin and fsr4-f8-full.f4bin and append matching FNV-64 / offset tables."""
    output.extend([
        "#if !G6_F4_EXTERNAL",
        "#error External F8 tables require the external loader",
        "#endif",
        "#define F4_EXTERNAL_PACKS 1",
    ])
    offsets = {name: [0, 0] for name in payloads}
    for family, kind in enumerate(("lite", "full")):
        body = bytearray()
        for name, raw in payloads.items():
            if name in members[family]:
                body.extend(bytes(-len(body) % 16))
                offsets[name][family] = 32 + len(body)
                body.extend(raw)
        h = 14695981039346656037
        for x in body:
            h = ((h ^ x) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
        header = struct.pack("<8sIIQQ", b"F4PS5B01", 1, family, len(body), h)
        out_path = dest / f"fsr4-f8-{kind}.f4bin"
        atomic_write(out_path, header + body)
        print(f"Wrote {out_path} ({len(header) + len(body):,} B, fnv64=0x{h:016x})")
        output.append(f"#define F4_PACK_{family}_SIZE {len(body)}u")
        output.append(f"#define F4_PACK_{family}_HASH {h}ull")
    for name, (lite, full) in offsets.items():
        assert lite or full
        output.append(f"static const uint32_t {name}[2]={{{lite}u,{full}u}};")


def generate_f8(f8_elf: Path, out_dir: Path = None, verify_only: bool = False, write_header: bool = True) -> None:
    nt = os.getenv("F4_NT", "0")
    if nt not in ("0", "1"):
        raise ValueError("invalid F4_NT (expected 0 or 1)")
    if nt == "1" and not verify_only:
        from patch_f4_nt import patch, MASKS, POST_IDS
        mask = os.getenv("F4_NT_BINDINGS", "33,34,38")
        if mask not in MASKS:
            raise ValueError(f"Unsupported F4_NT_BINDINGS={mask}")

    b = f8_elf.read_bytes()
    if sha256(b).hexdigest() != EXPECTED_F8_SHA256:
        raise ValueError(f"Unexpected F8 ELF SHA-256 (expected {EXPECTED_F8_SHA256})")

    bias = 475216 + 16384
    rt = 475216 + 34074896 + 46374352 - 46362896
    rel = {a + bias: c + bias for a, t, c in struct.iter_unpack("<QQq", b[rt : rt + 318936]) if t == 8}

    def read(fmt, p):
        return struct.unpack_from("<" + fmt, b, p)

    def label(p):
        off = rel[p]
        return json.dumps(b[off : b.index(bytes(1), off, off + 256)].decode("utf8"))

    def blob(p, n):
        off = rel[p]
        if not 0 < n <= len(b) - off or n % 4:
            raise ValueError("invalid graphics extent")
        return b[off : off + n]

    payloads = {}
    members = [set(), set()]
    output = []

    def emit(name, raw):
        if verify_only:
            return
        if name.startswith("f8_"):
            payloads[name] = raw
            return
        output.append("alignas(16) static const uint32_t " + name + "[]={")
        for i in range(0, len(raw), 128):
            output.append(",".join(hex(x[0]) for x in struct.iter_unpack("<I", raw[i : i + 128])) + ",")
        output.append("};")

    base = 33734560
    weights = []
    for i in range(87):
        p = base + 29312 + 24 * i
        size = read("I", p + 16)[0]
        if not label(p).startswith('"w_'):
            raise ValueError("weight name")
        name = f"f8_w_{i}"
        emit(name, blob(p + 8, size))
        weights.append("{%s,reinterpret_cast<const uint8_t*>(%s),%du}," % (label(p), name, size))

    shaders = {}
    variants = []
    used = set()
    pairs = set()
    for i in range(24):
        v = base + i * 1168
        fam, ow, oh, lw, lh, scratch, n = read("7I", v + 16)
        if fam not in (0, 1) or n != 13 + fam or not scratch:
            raise ValueError("variant header")
        pairs.add((fam, ow, oh, lw, lh))
        variants.append("{%s,%s,%d,%d,%d,%d,%d,%d,%d,{" % (label(v), label(v + 8), fam, ow, oh, lw, lh, scratch, n))
        for j in range(n):
            k = v + 48 + j * 80
            words, x, y, count = read("4I", k + 16)
            if not x * y or not 1 <= count <= 12:
                raise ValueError("pass header")
            raw = blob(k + 8, words * 4)
            if raw[:4] != bytes.fromhex("03022307"):
                raise ValueError("shader header")
            if nt == "1" and not verify_only and fam == 1 and j == n - 1:
                raw = patch(raw, mask)
                words = len(raw) // 4
            if raw not in shaders:
                ident = f"f8_spv_{len(shaders)}"
                emit(ident, raw)
                ids = set()
                pos = 5
                while pos < words:
                    ins = struct.unpack_from("<I", raw, 4 * pos)[0]
                    length = ins >> 16
                    if not length or pos + length > words:
                        raise ValueError("invalid instruction")
                    if (ins & 65535) == 71 and length >= 4 and struct.unpack_from("<I", raw, 4 * pos + 8)[0] == 33:
                        ids.add(struct.unpack_from("<I", raw, 4 * pos + 12)[0])
                    pos += length
                shaders[raw] = (ident, ids)
            ident, ids = shaders[raw]
            if nt == "1" and not verify_only and (ident in POST_IDS) != (fam == 1 and j == n - 1):
                raise ValueError("Full post variant mismatch")
            members[fam].add(ident)
            bindings = [read("HBB", k + 32 + 4 * t) for t in range(count)]
            if len(ids) != count or ids != {slot for slot, _, _ in bindings}:
                raise ValueError("binding mismatch")
            for _, kind, r in bindings:
                if kind >= 5 or r >= 98:
                    raise ValueError("descriptor role")
                if r >= 11:
                    used.add(r - 11)
                    members[fam].add(f"f8_w_{r - 11}")
            entries = ",".join("{%d,%d,%d}" % a for a in bindings)
            variants.append("{%s,%s,%du,%du,%du,%du,{%s}}," % (label(k), ident, words, x, y, count, entries))
        variants.append("}},")

    if len(pairs) != 24 or len(shaders) != 65 or used != set(range(87)):
        raise ValueError("incomplete F8 table set")
    if verify_only:
        print("Verified F8 ELF: 24 variants, 65 shaders, 87 weights")
        return

    assert out_dir is not None
    dest = out_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    write_packs(dest, output, payloads, members)

    if write_header:
        spv_ready = all((dest / f"f4_{s}.spv").is_file() for s in ("exp", "rcas", "hist"))
        if spv_ready:
            for suffix in ("exp", "rcas", "hist"):
                emit("f4_spv_" + suffix, (dest / f"f4_{suffix}.spv").read_bytes())
            output.extend([
                '#define F4_WEIGHTS "F8 SOLIZ Lite"',
                '#define F4_TEACHER "F8 Full"',
                "#define F4_TEACHER_NATIVE_N 1",
                "#define F4_TEACHER_ULTRA_4U 1",
                "#define F4_STU_NATIVE 1",
                "#define F4_NW 87",
                "#define F4_MAXK 14",
                "#define F4_NVAR 24",
                "static const f4_blob f4_w_tab[F4_NW]={", *weights, "};",
                "static const f4_variant f4_var_tab[F4_NVAR]={", *variants, "};",
            ])
            atomic_write(dest / "fsr4_f4_data.h", ("\n".join(output) + "\n").encode("ascii"))
            print(f"Wrote {dest / 'fsr4_f4_data.h'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--f8-elf", type=Path, required=True, help="Path to your local upstream vicefx-f8.elf")
    ap.add_argument("-o", "--out-dir", type=Path, default=Path("out/fsr4"), help="Output directory for .f4bin files")
    ap.add_argument("--verify-only", action="store_true", help="Verify the F8 ELF without writing output files")
    ap.add_argument("--no-header", action="store_true", help="Write only fsr4-f8-lite.f4bin and fsr4-f8-full.f4bin")
    args = ap.parse_args()
    generate_f8(args.f8_elf, out_dir=args.out_dir, verify_only=args.verify_only, write_header=(not args.no_header))


if __name__ == "__main__":
    main()
