#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build or inspect a private HXLSFG01 Performance pack. Never load the DLL."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

IDS = (255, 256, *range(280, 303))
HEADER = struct.Struct("<8sHHHHIIQ32s32s")
ROW = struct.Struct("<6I")
START = HEADER.size + len(IDS) * ROW.size
CAP = 16 << 20
# lsfg_translate.cpp SpirvCapabilityName and the Performance LsfgPass layouts.
# Counts are upper bounds (a shader may not statically use all slots).
CAPABILITIES = {1, 9, 22, 39, 49, 50, 55, 56, 61, 4433, 4434, 4435, 4436, 4448, 5301, 5345, 5346}
MAX_BINDINGS = dict(zip(IDS, (10, 9, 11, 10, 6, 5, 5, 8, 6, 5, 5, 8,
                              3, 3, 4, 5, 3, 3, 3, 6, 9, 5, 5, 5, 10)))
VERSIONS = ("3.1", "3.2", "3.3")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path, limit):
    with path.open("rb") as f:
        size = os.fstat(f.fileno()).st_size
        require(0 < size <= limit, "invalid input size")
        data = f.read(size + 1)
        require(len(data) == size, "input size changed")
        return data


def resources(data, ids_wanted=IDS, delta=49):
    def unpack(fmt, pos):
        return struct.unpack_from("<" + fmt, data, pos)[0]

    require(len(data) >= 64, "short PE header")
    pe = unpack("I", 60)
    require(data[:2] == b"MZ" and 64 <= pe <= len(data)-26 and data[pe:pe+4] == b"PE\0\0", "invalid PE")
    count, opt_size = unpack("H", pe+6), unpack("H", pe+20)
    opt = pe + 24
    require(opt + opt_size + count * 40 <= len(data), "truncated PE tables")
    dirs = {0x10b: 96, 0x20b: 112}.get(unpack("H", opt))
    require(dirs and opt_size >= dirs+24 and unpack("I", opt+dirs-4) >= 3, "no PE resources")
    root, size = struct.unpack_from("<II", data, opt+dirs+16)
    require(root and 1 <= count <= 96, "invalid PE section count or RVA")
    sections = []
    for i in range(count):
        va, span, start = struct.unpack_from("<III", data, opt+opt_size+i*40+12)
        require(start+span <= len(data), "truncated section")
        sections.append((va, span, start))

    def resolve(rva, length):
        matches = [start+rva-va for va, span, start in sections
                   if va <= rva and rva+length <= va+span]
        require(len(matches) == 1 and rva+length <= 2**32, "invalid or ambiguous RVA")
        return matches[0]

    base = resolve(root, size)

    def directory(ptr):
        off = ptr & 0x7fffffff
        require(ptr >> 31 and off+16 <= size, "bad resource directory")
        n = sum(struct.unpack_from("<HH", data, base+off+12))
        require(n <= 65536 and off+16+8*n <= size, "truncated resource directory")
        entries = {}
        for i in range(n):
            key, val = struct.unpack_from("<II", data, base+off+16+i*8)
            require(key not in entries, "duplicate resource")
            entries[key] = val
        return entries

    ids = directory(directory(0x80000000).get(10, 0))
    if delta == 49 and not ids.keys() & set(range(304, 352)) and all(
            rid in ids for rid in range(401, 433)):
        raise ValueError("Steam 3.3 has LSFG 4.0 resources 401..432 and no native SPIR-V. "
                         "Use pack_lsfg4.py for LSFG 4.0 or a Lossless 3.1/3.2 DLL for LSFG 3.1.")
    for logical in ids_wanted:
        rid = logical + delta
        require(rid in ids, f"missing resource {rid}")
        langs = directory(ids[rid])
        require(len(langs) == 1, "ambiguous language")
        leaf = next(iter(langs.values()))
        require(leaf < 0x80000000 and leaf+16 <= size, "bad resource leaf")
        rva, length = struct.unpack_from("<II", data, base+leaf)
        require(20 <= length <= 524288 and length % 4 == 0, "bad shader length")
        pos = resolve(rva, length)
        yield logical, data[pos:pos+length]


def shader(blob, validator, adopt, logical):
    require(blob[:4] == b"\x03\x02\x23\x07", "native SPIR-V required (no DXBC/DXIL)")
    words = list(struct.unpack(f"<{len(blob)//4}I", blob))
    slots, sets, caps = [], {}, set()
    entry = local = None
    function = False
    i = 5
    while i < len(words):
        n, op = divmod(words[i], 65536)
        require(n and i+n <= len(words), "bad instruction length")
        function |= op == 54
        if not function:
            if op == 17:
                require(n == 2 and words[i+1] in CAPABILITIES, "unsupported capability")
                caps.add(words[i+1])
            elif op == 15:
                require(n >= 4 and words[i+1] == 5 and entry is None, "expected one compute entry")
                name, sep, _ = blob[(i+3)*4:(i+n)*4].partition(b"\0")
                require(sep and 0 < len(name) <= 255, "invalid entry name")
                name.decode("utf-8")
                entry = words[i+2]
            elif op == 16 and n >= 3 and words[i+2] == 17:
                require(n == 6 and all(words[i+3:i+6]) and local is None, "invalid LocalSize")
                x, y, z = words[i+3:i+6]
                require(z == 1 and x*y <= 1024, "unsupported compute workgroup")
                local = words[i+1]
            elif op == 71 and n >= 4:
                if words[i+2] == 34:
                    sets[words[i+1]] = words[i+3]
                elif words[i+2] == 33:
                    slots.append(i+3)
        i += n
    require(1 in caps and 0 < len(slots) <= MAX_BINDINGS[logical],
            f"unexpected capability or descriptor count for {logical}")
    require(function and entry and entry == local, "missing compute function or LocalSize")

    def validate(code):
        if validator:
            subprocess.run([validator, "--target-env", "vulkan1.1", "-"], input=code, check=True)

    validate(blob)
    # RenumberBindingsInOrder resolves sets after collecting all slots. Ties stay stable.
    slots.sort(key=lambda j: (sets.get(words[j-2], 0), words[j]))
    for index, j in enumerate(slots):
        require(adopt or words[j] == index, "non-dense binding")
        words[j] = index
    if adopt:
        blob = struct.pack(f"<{len(words)}I", *words)
        validate(blob)
    return blob


def digest(data):
    h = hashlib.sha256(data[:64])
    h.update(bytes(32))
    h.update(memoryview(data)[96:])
    return h.digest()


def build(data, version, validator=None):
    result = bytearray(START)
    for i, (logical, blob) in enumerate(resources(data)):
        blob = shader(blob, validator, True, logical)
        ROW.pack_into(result, 96+i*24, logical, logical+49, len(result), len(blob)//4,
                      zlib.crc32(blob), 0)
        result.extend(blob)
    HEADER.pack_into(result, 0, b"HXLSFG01", 96, 24, 3, int(version[-1]), 25, 1,
                     len(result), hashlib.sha256(data).digest(), bytes(32))
    result[64:96] = digest(result)
    return result


def inspect(data, validator=None):
    magic, h, r, major, minor, count, abi, length, _, sha = HEADER.unpack_from(data)
    require((magic, h, r, major, count, abi) == (b"HXLSFG01", 96, 24, 3, 25, 1)
            and minor in (1, 2, 3), "bad header or ABI")
    require(length == len(data) <= CAP and sha == digest(data), "size or SHA-256 mismatch")
    end = START
    for i, logical in enumerate(IDS):
        key, rid, offset, words, crc, reserved = ROW.unpack_from(data, 96+i*24)
        require((key, rid, offset, reserved) == (logical, logical+49, end, 0)
                and 5 <= words <= 131072, "invalid row")
        end += words*4
        blob = data[offset:end]
        require(end <= length and zlib.crc32(blob) == crc, "row CRC mismatch")
        shader(blob, validator, False, logical)
    require(end == length, "trailing bytes")
    return f"HXLSFG01 LS 3.{minor} ABI 1, 25 shaders, {length} bytes, spirv-val={'passed' if validator else 'skipped'}"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dll", type=Path)
    mode.add_argument("--inspect", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--ls-version", choices=VERSIONS)
    p.add_argument("--no-spirv-val", action="store_true")
    a = p.parse_args()
    validator = None if a.no_spirv_val else shutil.which("spirv-val")
    try:
        if a.inspect:
            if a.out or a.ls_version:
                p.error("--inspect takes no output or version")
            print(inspect(read(a.inspect, CAP), validator))
            return
        if not a.out or not a.ls_version:
            p.error("--dll requires --out and --ls-version")
        require(a.dll.resolve() != a.out.resolve(), "cannot overwrite input")
        result = build(read(a.dll, 512 << 20), a.ls_version, validator)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=a.out.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(result)
            check = read(tmp, CAP)
            require(check == result, "read-back mismatch")
            summary = inspect(check)
            os.replace(tmp, a.out)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        print(summary)
    except (ValueError, OSError, struct.error, subprocess.CalledProcessError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
