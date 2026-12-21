# SPDX-License-Identifier: GPL-3.0-only
"""Rebuild k_frame inputs from one local package, without per-frame recordings."""
import argparse
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from pack_hxkbin import names, fnv

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('package',type=Path)
p.add_argument('layout',type=Path)
p.add_argument('--wave',type=int,choices=(32,64),required=True)
a = p.parse_args()
src = a.layout.resolve()
blob = a.package.read_bytes()
if blob[:8]!=b'HXPS5K01' or len(blob)!=struct.unpack_from('<I',blob,8)[0] or fnv(blob[:2832])!=struct.unpack_from('<I',blob,2832)[0]:
    raise ValueError('Bad header')
parts = []
for i in range(35):
    offset, size, digest = struct.unpack_from('<III',blob,36+i*12)
    data = blob[offset:offset+size]
    if len(data)!=size or fnv(data)!=digest:
        raise ValueError(i)
    parts.append(data)
with tempfile.TemporaryDirectory() as t:
    d = Path(t)
    for name,data in zip(names(src),parts[2:]):
        (d/name).write_bytes(data)
    (d/'arena.bin').write_bytes(parts[1])
    # K_RULES derives all bindings and per-frame parameters from frame 0.
    (d/'frames.bin').write_bytes(blob[456:2832]+struct.pack('<I',480)+parts[0][4768:]+(bytes(80)+parts[0][:4768])*480)
    env = {k:v for k,v in os.environ.items() if not k.startswith('K_')}
    env.update(K_DUMPED='riek',K_RULES='1')
    r = subprocess.run([src/'k_frame','480',str(a.wave)],cwd=d,env=env,text=True,stdout=subprocess.PIPE,check=True)
    result = [' '.join(row.split()[:3]) for row in r.stdout.splitlines()]
    if len(result)!=480 or result!=(src/'reference.txt').read_text().splitlines()[:480]:
        raise ValueError('Mismatch')
    print(a.package, 'CRC_OK 480')
