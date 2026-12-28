#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build or verify a private LS1 Performance pack (HXLS1001) offline. The DLL is parsed, never loaded.

Reader and format notes: native/m3b3/fsr4/ls1_byof.h. Little endian:
  0  char[8] "HXLS1001"    8 u16 header 96, u16 row 24    12 u16 family 1 (Performance), u16 zero
 16  u32 count 5          20 u32 ABI 1    24 u64 file size
 32  SHA-256 of the source DLL            64 SHA-256 of this file with bytes 64..95 zero
 96  5 rows of u32 sharpness 0..4, RCDATA ID 141..145, offset, words, CRC32, flags (bit 0: R8_SNORM output as R16F)
216  SPIR-V in row order, no gaps
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

from pack_lsfg import HEADER, ROW, digest, read, require, resources

ROOT = Path(__file__).resolve().parent / "lsfg4_data"
IDS = range(141, 146)
START = HEADER.size + len(IDS)*ROW.size
CAP = 4 << 20
MAX_WORDS = 131072
R16F_OUTPUT = 1
# SHA-256 of each DXBC resource. Equal in both DLLs checked: Lossless_ps5.dll and Steam 3.3.0.0.
RESOURCES = {
    141: "d82efb0cff85c01c43b3d6f192993732f47cfeb04d2fb9727d8b7e88b60e2130",
    142: "827add1e6cd0e5bd9a3d0ccf994225f152860a522f331643ac4f243cfa516035",
    143: "001829fd14faca2248e4ccd3c2aab5f0811e78cf75f22b1900a8cbb15953ea16",
    144: "922f7fe23c875ffea97507f155a99f97126e289f44340db20906bc8ec05ffee6",
    145: "68e6527d3b34f39fa5ba0131929873d2d0d382f0649855f47b4ac64d627ec9e1",
}


def shader(code, validator=None):
    """Accept only the LS1 Performance interface. ls1_byof.h spirv_ok applies the same rules."""
    require(20 < len(code) <= 4*MAX_WORDS and len(code) % 4 == 0, "invalid shader size")
    w = struct.unpack(f"<{len(code)//4}I", code)
    require(w[0] == 0x07230203 and 0x10000 <= w[1] <= 0x10300 and w[3] and not w[4], "invalid SPIR-V header")
    entry, local, function = None, None, False
    slots, sets, types, variables = {}, {}, {}, {}
    pos = 5
    while pos < len(w):
        n, op = divmod(w[pos], 65536)
        require(0 < n <= len(w)-pos, "invalid instruction")
        a = w[pos+1:pos+n]
        if op == 17:
            require(n == 2 and a[0] in (1, 49, 50), "unsupported capability")
        elif op == 10:
            raise ValueError("unexpected SPIR-V extension")
        elif op == 15:
            require(entry is None and n >= 5 and a[0] == 5 and a[2:4] == (0x6e69616d, 0), "invalid entry point")
            entry = a[1]
        elif op == 16:
            require(local is None and n == 6 and a[1:] == (17, 16, 16, 1), "workgroup is not 16x16x1")
            local = a[0]
        elif op == 71 and n >= 3:
            require(a[1] != 3, "unexpected storage buffer")
            if a[1] == 33:
                require(n == 4 and a[2] < 3 and a[2] not in slots, "invalid binding")
                slots[a[2]] = a[0]
            elif a[1] == 34:
                require(n == 4 and a[2] == 0, "invalid descriptor set")
                sets[a[0]] = True
        elif op in (25, 27, 30, 32) and n >= 2:
            types[a[0]] = (op, a[1:])
        elif op == 59:
            require(n >= 4 and a[2] in (0, 1, 2, 6, 7), "unexpected storage class")
            variables[a[1]] = (a[0], a[2])
        elif op == 54:
            require(n == 5, "invalid function")
            function = True
        pos += n
    require(function and entry and entry == local, "missing compute function")
    require(len(slots) == 3, "expected bindings 0, 1 and 2")
    for slot, (storage, kind) in enumerate(((2, 30), (0, 27), (0, 25))):
        pointer, used = variables.get(slots[slot], (0, None))
        op, args = types.get(pointer, (0, ()))
        require(slots[slot] in sets and used == storage and op == 32 and len(args) == 2, "invalid resource")
        op, args = types.get(args[1], (0, ()))
        require(op == kind, "unexpected resource type")
        if slot == 2:
            require(len(args) >= 7 and args[1] == 1 and args[5] == 2 and args[6] == 9,
                    "output is not a 2D R16F storage image")
    if validator:
        subprocess.run([validator, "--target-env", "vulkan1.1", "-"], input=code, check=True)


def pack(shaders, source):
    require(len(shaders) == len(IDS), "shader count")
    out = bytearray(START)
    for i, code in enumerate(shaders):
        shader(code)
        ROW.pack_into(out, 96+24*i, i, IDS[i], len(out), len(code)//4, zlib.crc32(code), R16F_OUTPUT)
        out += code
    HEADER.pack_into(out, 0, b"HXLS1001", 96, 24, 1, 0, len(IDS), 1, len(out), source, bytes(32))
    out[64:96] = digest(out)
    require(len(out) <= CAP, "pack too large")
    return out


def inspect(data, validator=None):
    require(START < len(data) <= CAP, "invalid size")
    *fields, _, sha = HEADER.unpack_from(data)
    require(fields == [b"HXLS1001", 96, 24, 1, 0, 5, 1, len(data)], "invalid header")
    require(sha == digest(data), "pack SHA-256 mismatch")
    end = START
    for i, rid in enumerate(IDS):
        sharp, resource, offset, words, crc, flags = ROW.unpack_from(data, 96+24*i)
        require((sharp, resource, offset, flags) == (i, rid, end, R16F_OUTPUT) and
                6 <= words <= MAX_WORDS and 4*words <= len(data)-end, "invalid row")
        end += 4*words
        code = bytes(data[offset:end])
        require(zlib.crc32(code) == crc, "shader CRC mismatch")
        shader(code, validator)
    require(end == len(data), "trailing bytes")
    return f"HXLS1001 LS1 Performance ABI 1, sharpness 0..4, {end} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}, spirv-val={'passed' if validator else 'skipped'}"


def compile_all(dll, optimize):
    inputs = dict(resources(dll, IDS, 0))
    for rid, code in inputs.items():
        require(hashlib.sha256(code).hexdigest() == RESOURCES[rid], f"resource {rid} is not the known LS1 shader")
    node = shutil.which("node") or shutil.which("node.exe")
    require(node, "Node.js required")
    shaders = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"shader.spv"
        for rid in IDS:
            # The original output is R8_SNORM, which ps5vk cannot store to. R16F holds the same residual.
            glsl = subprocess.run([node, "-e",
                "const dx=require('./dxbc2glsl.js');"
                "const asm=dx.asmOfDxbc(new Uint8Array(require('fs').readFileSync(0)));"
                "process.stdout.write(dx.translate(asm,{input:'in',output:'out',uavFormat:'u0=r16f'}));"],
                cwd=ROOT, input=inputs[rid], stdout=subprocess.PIPE, check=True).stdout
            subprocess.run(["glslangValidator", "--stdin", "-S", "comp", "-V", "--target-env", "vulkan1.1",
                            "-o", path], input=glsl, stdout=subprocess.PIPE, check=True)
            if optimize:
                subprocess.run(["spirv-opt", "--target-env=vulkan1.1", "-O", path, "-o", path], check=True)
            shaders.append(read(path, 4*MAX_WORDS))
    return pack(shaders, hashlib.sha256(dll).digest())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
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
