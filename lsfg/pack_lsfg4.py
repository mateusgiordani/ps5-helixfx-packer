#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build or verify a private LSFG 4.0 pack offline. See lsfg4_abi.h."""
import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

from pack_lsfg import CAP, HEADER, ROW, digest, read, require, resources

ROOT = Path(__file__).resolve().parent / "lsfg4_data"
DATA = json.loads((ROOT / "graphs.json").read_text(encoding="utf8"))
IDS = (*range(401, 433), 404)
DIR = 96 + 24*len(IDS)
SECTION = struct.Struct("<4sIII")
GRAPH = struct.Struct("<HHI4HI")
IMAGE = struct.Struct("<4BHHII")
PASS = struct.Struct("<4HIHH")
BIND = struct.Struct("<BBH")
FORMATS = {"rgba8": 1, "rg16f": 2, "r16f": 3, "r8": 3}
ROLES = ("work", "newer", "older", "scratch", "added")


def plan(images, passes):
    # Inclusive lifetimes across real + added. A read before any write in
    # either state requires dedicated, initially cleared history storage.
    life = [{}, {}]
    written = [set(), set()]
    persistent = set()
    for t, (_, which, _, _, binds) in enumerate(passes):
        state = which // 2
        for kind, _, i in binds:
            if kind == 0:
                continue
            if kind == 1 and i not in written[state]:
                persistent.add(i)
            life[state].setdefault(i, [t, t])[1] = t
        written[state].update(i for kind, _, i in binds if kind == 2)

    def conflict(i, j):
        return any(i in m and j in m and m[i][0] <= m[j][1] and m[j][0] <= m[i][1]
                   for m in life)

    work = [i for i, im in enumerate(images) if not im[1]]
    sizes = [((w*(2 if fmt == 3 else 4)+255) & ~255)*h for fmt, _, w, h in images]
    offsets = {}
    base = 0
    for i in work:
        if i in persistent:
            offsets[i] = base
            base += sizes[i]
    placed = []
    for i in sorted(set(work)-persistent, key=lambda i: (-sizes[i], i)):
        start = base
        for j in placed:
            if start + sizes[i] <= offsets[j]:
                break
            if conflict(i, j):
                start = max(start, offsets[j]+sizes[j])
        offsets[i] = start
        placed.append(i)
        placed.sort(key=offsets.get)
    records = bytearray()
    for i, (fmt, role, w, h) in enumerate(images):
        records += IMAGE.pack(fmt, role, 3 if not role and i in persistent else 0, 0,
                              w, h, offsets.get(i, 0), 0 if role else sizes[i])
    return records, max(offsets[i]+sizes[i] for i in work)


def graph(key):
    src = DATA["packs"][key]
    raw = gzip.decompress(base64.b64decode(src["gz"]))
    require(hashlib.sha256(raw).hexdigest() == src["sha256"], "graph source checksum")
    images, names, passes = [], {}, []
    scale = int(key.split("@")[1])
    for line in raw.decode().splitlines():
        a = line.split("#")[0].split()
        if not a:
            continue
        if a[0] == "frame":
            width, height = map(int, a[1:])
        elif a[0] == "image":
            names[a[1]] = len(images)
            images.append((FORMATS[a[2]], ROLES.index(a[5]), int(a[3]), int(a[4])))
        elif a[0] == "list":
            which = int(a[2])*2 + (a[1] == "added")
        elif a[0] == "pass":
            rid = int(a[1][1:])
            slot = int(rid not in (401, 404))
            binds = []
            passes.append((rid-401, which, int(a[2]), int(a[3]), binds))
        elif a[0] == "bind":
            require(int(a[1]) == slot+len(binds), "non-contiguous bindings")
            kind = ("block", "read", "write").index(a[2])
            sampler = {"zero": 1, "clamp": 2}[a[4]] if kind == 1 else 0
            binds.append((kind, sampler, names[a[3]] if kind else 65535))
    records, heap = plan(images, passes)
    ops, slots = bytearray(), bytearray()
    for t, (shader, which, x, y, binds) in enumerate(passes):
        ops += PASS.pack(shader, which, x, y, len(slots)//4, len(binds), t)
        for b in binds:
            slots += BIND.pack(*b)
    return GRAPH.pack(width, height, (scale*65536+50)//100, 2, len(images),
                      len(passes), len(slots)//4, heap) + records + ops + slots


def flags(i):
    return 2 if i == 32 else int(IDS[i] == 431)


def pack(shaders, source):
    require(len(shaders) == len(IDS), "shader count")
    sections = [(b"SHDR", b"".join(shaders))]
    sections.extend((b"GRPH", graph(k)) for k in DATA["packs"])
    out = bytearray(DIR+8+16*len(sections))
    struct.pack_into("<II", out, DIR, len(sections), 0)
    pos = len(out)
    for i, code in enumerate(shaders):
        require(len(code) % 4 == 0, "word alignment")
        ROW.pack_into(out, 96+24*i, IDS[i], IDS[i], pos, len(code)//4, zlib.crc32(code), flags(i))
        pos += len(code)
    for i, (tag, blob) in enumerate(sections):
        SECTION.pack_into(out, DIR+8+16*i, tag, len(out), len(blob), zlib.crc32(blob))
        out.extend(blob)
    HEADER.pack_into(out, 0, b"HXLSFG01", 96, 24, 4, 0, len(IDS), 2, len(out), source, bytes(32))
    out[64:96] = digest(out)
    return out


def storage_format(index):
    if index == 32:
        return 11  # Rgb10A2
    if IDS[index] in (410, 415):
        return 7  # Rg16f
    return 9 if IDS[index] in (403, 426, 431) else 4  # R16f / Rgba8


def validate(code, validator, index):
    words = struct.unpack(f"<{len(code)//4}I", code)
    require(words[0] == 0x07230203 and 0x10000 <= words[1] <= 0x10300 and words[3] and not words[4],
            "invalid SPIR-V header")
    pos, entry, function, storage = 5, False, False, False
    while pos < len(words):
        n, op = divmod(words[pos], 65536)
        require(0 < n <= len(words)-pos, "invalid instruction")
        if op == 15:
            require(not entry and not function and n >= 5 and words[pos+1] == 5
                    and words[pos+3:pos+5] == (0x6e69616d, 0), "invalid entry")
            entry = True
        if op == 17:
            require(n == 2 and words[pos+1] in (1, 49, 50), "unsupported capability")
        if op == 25:
            require(n >= 9, "invalid image type")
            if words[pos+7] == 2:
                require(words[pos+8] == storage_format(index), "incorrect storage format")
                storage = True
        if op == 54:
            require(n == 5, "invalid function")
            function = True
        pos += n
    require(entry and function and storage, "missing compute entry or storage image")
    if validator:
        subprocess.run([validator, "--target-env", "vulkan1.1", "-"], input=code, check=True)


def inspect(data, validator=None):
    require(DIR+88 <= len(data) <= CAP, "invalid size")
    *fields, _, sha = HEADER.unpack_from(data)
    require(fields == [b"HXLSFG01", 96, 24, 4, 0, 33, 2, len(data)], "invalid header")
    require(sha == digest(data), "pack SHA-256 mismatch")
    require(struct.unpack_from("<II", data, DIR) == (5, 0), "directory")
    end = DIR+88
    for i, key in enumerate([None, *DATA["packs"]]):
        tag, start, size, crc = SECTION.unpack_from(data, DIR+8+16*i)
        require(tag == (b"GRPH" if i else b"SHDR") and start == end and
                0 < size <= len(data)-start, "bad section")
        end += size
        blob = data[start:end]
        require(zlib.crc32(blob) == crc, "section CRC mismatch")
        if i:
            # This profile has fixed graphs. Rebuild all metadata, including
            # lifetimes and offsets, independently of the input file.
            require(blob == graph(key), f"invalid graph {key}")
            continue
        for j, rid in enumerate(IDS):
            logical, resource, offset, words, check, bits = ROW.unpack_from(data, 96+j*24)
            require((logical, resource, offset, bits) == (rid, rid, start, flags(j))
                    and 5 <= words <= 131072 and start+4*words <= end, "bad shader row")
            start += 4*words
            code = data[offset:start]
            require(zlib.crc32(code) == check, "shader CRC mismatch")
            validate(code, validator, j)
        require(start == end, "shader section length")
    require(end == len(data), "trailing bytes")
    return f"HXLSFG01 LSFG 4.0 ABI 2, 33 shaders, 4 graphs, {end} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}, spirv-val={'passed' if validator else 'skipped'}"


def compile_all(dll, optimize):
    source = hashlib.sha256(dll)
    require(source.hexdigest() == DATA["dllSha256"], "expected Steam 3.3.0.0 DLL")
    inputs = dict(resources(dll, range(401, 433), 0))
    for rid, code in inputs.items():
        require(hashlib.sha256(code).hexdigest() == DATA["resources"][str(rid)],
                f"unexpected resource {rid}")
    node = shutil.which("node") or shutil.which("node.exe")
    require(node, "Node.js required")
    shaders = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"shader.spv"
        for i, rid in enumerate(IDS):
            fmt = DATA["shaders"][rid-401][2]
            if rid == 431:
                fmt = fmt.replace("u0=r8,", "u0=r16f,")
            if i == 32:
                fmt = "u0=rgb10_a2"
            glsl = subprocess.run([node, "-e",
                "const dx=require('./dxbc2glsl.js');"
                "const asm=dx.asmOfDxbc(new Uint8Array(require('fs').readFileSync(0)));"
                "process.stdout.write(dx.translate(asm,{input:'in',output:'out',uavFormat:process.argv[1]}));",
                fmt], cwd=ROOT, input=inputs[rid], stdout=subprocess.PIPE, check=True).stdout
            subprocess.run(["glslangValidator", "--stdin", "-S", "comp", "-V", "--target-env",
                            "vulkan1.1", "-o", path], input=glsl, stdout=subprocess.PIPE, check=True)
            if optimize:
                subprocess.run(["spirv-opt", "--target-env=vulkan1.1", "-O", path, "-o", path], check=True)
            shaders.append(read(path, 524288))
    return pack(shaders, source.digest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dll", type=Path)
    mode.add_argument("--inspect", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--no-opt", action="store_true", help="skip spirv-opt")
    args = parser.parse_args()
    try:
        if args.inspect:
            require(not args.out, "--inspect takes no output")
            print(inspect(read(args.inspect, CAP), "spirv-val"))
            return
        require(args.out and args.out.resolve() != args.dll.resolve(), "provide a separate --out")
        result = compile_all(read(args.dll, 512 << 20), not args.no_opt)
        with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
            path = Path(tmp)/"pack"
            path.write_bytes(result)
            check = read(path, CAP)
            require(check == result, "read-back mismatch")
            summary = inspect(check, "spirv-val")
            os.replace(path, args.out)
        print(summary)
    except (ValueError, OSError, struct.error, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
