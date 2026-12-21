# SPDX-License-Identifier: GPL-3.0-only
"""Restricted to the Full post and RCAS image stores. No arithmetic changes."""
import argparse
from pathlib import Path
import struct

MASKS = {"38": (38,), "38,34": (38,34), "33,34,38": (33,34,38)}
POST_IDS = ("f8_spv_34", "f8_spv_49", "f8_spv_64")


def patch(raw, bindings="33,34,38", *, rcas=False):
    if len(raw) < 20 or len(raw) % 4:
        raise ValueError("bad length")
    w = struct.unpack(f"<{len(raw)//4}I", raw)
    if w[:2] != (0x07230203, 0x10600) or w[4]:
        raise ValueError("expected SPIR-V 1.6")
    wanted = (2,) if rcas else MASKS[bindings]
    slots, sets, loads = {}, {}, {}
    seen = []
    out = list(w[:5])
    i = 5
    while i < len(w):
        n, op = divmod(w[i], 65536)
        if n == 0 or i+n > len(w):
            raise ValueError("invalid instruction")
        ins = w[i:i+n]
        if op == 71 and n >= 3 and ins[2] in (33,34):
            table = slots if ins[2] == 33 else sets
            if n != 4 or ins[1] in table:
                raise ValueError("ambiguous decoration")
            table[ins[1]] = ins[3]
        if op == 61 and n >= 4:
            loads[ins[2]] = ins[3]
        if op == 99:
            if n != 4:
                raise ValueError("unexpected image operands")
            var = loads.get(ins[1])
            if sets.get(var) != 0 or var not in slots:
                raise ValueError("unresolved image")
            slot = slots[var]
            seen.append(slot)
            if slot in wanted:
                ins = (5 << 16 | 99, *ins[1:], 0x4000)
        out.extend(ins)
        i += n
    if sorted(seen) != ([2] if rcas else [33,34,38]):
        raise ValueError(f"unexpected stores {seen}")
    return struct.pack(f"<{len(out)}I", *out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--bindings", choices=MASKS, default="33,34,38")
    p.add_argument("--rcas", action="store_true")
    a = p.parse_args()
    a.output.write_bytes(patch(a.source.read_bytes(), a.bindings, rcas=a.rcas))
