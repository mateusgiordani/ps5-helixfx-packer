# SPDX-License-Identifier: GPL-3.0-only
"""Give Model K's static weight table its own read-only binding (14).

Runs on the user's own local kernels. Contains hashes and structure checks
only, never shader code or weights.

The eight large encoder/decoder stages read weights and write scratch through
one SSBO, so a compiler has to assume that a store can change a weight. Every
access chain whose index is derived from the weight-table push offset, and from
no other push offset, moves to a second NonWritable + Restrict variable. The
runtime binds the same buffer and range at 12 and 14. Arithmetic is untouched.

Everything here fails closed: an unknown module, opcode, pointer use, layout or
overlap raises instead of producing a partly rewritten kernel.
"""
import hashlib
import struct

FLAG = 16  # HXK_FLAG_RO_WEIGHTS
BINDING = 14
# network stage: (push slot, static role, sha256 of the source kernel, access chains that move)
STAGES = {
    0: (5, 0, '090535f99e65197788e5142237858266c1b0beca42c49c51cae312d22be47488', 140),
    1: (5, 0, '077c7f630a3feb9e09a31f577b62eaef3624c2dc8ddc0190a938f5330570dfc3', 160),
    2: (5, 0, '0815dfd19cfe75d675afa4cc40ddd4f4b2363c3703d4480650e022ff31b89b65', 214),
    3: (5, 1, '7861c0443b314b2f8353fd9b137b05c5853254c386a6d5c1857752e4bcee695d', 375),
    23: (6, 13, '5eac85ba4f3af2e736706b48bf19b323495643b504ea320cca75bb9f677f523d', 367),
    24: (6, 0, '78d8c1ded7fec83f118396007537ef0ac0ec40e9dc108efeff22d78ac9ee3ce9', 192),
    25: (6, 0, '8ff0758e0a0a6b2627cfe3d29b50d5c1c219dd078274b5bbab8e95c0f21ddefa', 192),
    26: (6, 0, '721d79075e6424b225cae58256b1b03937f75e33a1658b910283806fd18e6d50', 110),
}
STATIC = (0, 1, 13)
PARAMS = 4  # rewritten every frame by the parameter copy

NAME, ENTRY, CONSTANT, FUNCTION, CALL = 5, 15, 43, 54, 57
VARIABLE, LOAD, STORE, CHAIN, INBOUNDS, DECORATE = 59, 61, 62, 65, 66, 71
EXTINST, EXTRACT, SHUFFLE, PHI = 12, 81, 79, 245
PUSH, SSBO = 9, 12
# Result-producing instructions whose operands after the result are all ids.
VALUES = {80, 113, 114, 115, 124, 169, *range(126, 149), *range(164, 192), *range(194, 201)}
# Neither produce a value nor touch a pointer that matters here.
CONTROL = {224, 246, 247, 248, 249, 250, 251, 252, 253, 255, 56}


class Reject(ValueError):
    pass


def need(ok, why):
    if not ok:
        raise Reject('read-only weights: ' + why)


def parse(blob):
    need(len(blob) >= 20 and not len(blob) % 4, 'truncated module')
    w = struct.unpack('<%dI' % (len(blob)//4), blob)
    need(w[0] == 0x07230203 and w[1] == 0x10500 and w[4] == 0, 'unexpected SPIR-V header')
    out, at = [], 5
    while at < len(w):
        n = w[at] >> 16
        need(n and at+n <= len(w), 'bad instruction length')
        out.append((w[at] & 0xffff, list(w[at+1:at+n])))
        at += n
    return list(w[:5]), out


def one(items, why):
    items = list(items)
    need(len(items) == 1, why)
    return items[0]


def analyse(ins):
    """Return (ssbo id, {chain id: provenance}, [(op, chain id)] uses).

    Provenance is the set of push words an index depends on, as ('offset', n)
    or ('bytes', n), plus 'memory' for anything read back from an SSBO. It is
    a monotone fixed point over every value, phi and local/shared variable.
    """
    first = next((i for i, (op, _) in enumerate(ins) if op == FUNCTION), None)
    need(first is not None and sum(op == FUNCTION for op, _ in ins) == 1, 'expected one function')
    head, body = ins[:first], ins[first+1:]
    var = {x[1]: x[2] for op, x in ins if op == VARIABLE}
    const = {x[1]: x[2] for op, x in head if op == CONSTANT and len(x) == 3}
    push = one((v for v, c in var.items() if c == PUSH), 'expected one push block')
    ssbo = one((v for v, c in var.items() if c == SSBO), 'expected one storage buffer')
    need(set(var.values()) <= {1, 4, 6, 7, PUSH, SSBO}, 'unexpected storage class')
    deco = [x for op, x in head if op == DECORATE and len(x) == 3 and x[1] in (33, 34)]
    need(sorted(deco) == sorted([[ssbo, 33, 12], [ssbo, 34, 0]]), 'expected only set 0 binding 12')
    # Pointers: chain id -> (root variable, provenance ids or push word)
    root, taint, held = {}, {}, {}
    uses = []
    get = lambda v: taint.get(v, frozenset())
    base = lambda p: root.get(p, p)
    # A pointer may only be the base of a chain, or the address of a load or store.
    for op, x in body:
        if op in (CHAIN, INBOUNDS):
            need(x[2] in var, 'chain of a chain')
            root[x[1]] = x[2]
            if x[2] == push:
                need(len(x) == 5 and x[3] in const and x[4] in const and const[x[3]] < 2 and const[x[4]] < 8,
                     'dynamic push access')
            if x[2] == ssbo:
                need(len(x) == 5 and const.get(x[3]) == 0, 'unexpected storage buffer shape')
    pointers = set(var) | set(root)
    flows = []
    for op, x in body:
        if op == VARIABLE:
            need(len(x) == 3, 'initialised variable')
            continue
        if op in CONTROL:
            continue
        if op in (CHAIN, INBOUNDS):
            need(not pointers & set(x[3:]), 'pointer used as an index')
            flows.append((x[1], x[3:], None))
        elif op == LOAD:
            need(x[2] in pointers, 'load of an unknown pointer')
            if base(x[2]) == ssbo:
                uses.append((op, x[2]))
            flows.append((x[1], [x[2]], base(x[2])))
        elif op == STORE:
            need(x[0] in pointers and x[1] not in pointers, 'store of an unknown pointer')
            need(var[base(x[0])] in (4, 6, 7, SSBO), 'store to a read-only class')
            if base(x[0]) == ssbo:
                uses.append((op, x[0]))
            else:
                flows.append((('held', base(x[0])), [x[1], x[0]], None))
        else:
            if op == EXTINST:
                ids = x[4:]
            elif op == EXTRACT:
                ids = x[2:3]
            elif op == SHUFFLE:
                ids = x[2:4]
            elif op == PHI:
                ids = x[2::2]
            else:
                need(op in VALUES, f'unhandled opcode {op}')
                ids = x[2:]
            need(not pointers & set(ids), 'pointer escapes into a value')
            flows.append((x[1], ids, None))
    where = {x[1]: x for op, x in body if op in (CHAIN, INBOUNDS)}
    changed = True
    while changed:
        changed = False
        for dst, src, loaded in flows:
            t = frozenset().union(*map(get, src)) if src else frozenset()
            if loaded == push:
                need(src[0] in where, 'whole push block load')
                x = where[src[0]]
                t = frozenset([(('offset', 'bytes')[const[x[3]]], const[x[4]])])
            elif loaded == ssbo:
                t = frozenset(['memory'])
            elif loaded is not None:
                t |= get(('held', loaded))
            if not t <= get(dst):
                taint[dst] = get(dst) | t
                changed = True
    return ssbo, {c: get(c) for c, r in root.items() if r == ssbo}, uses


def rewrite(blob, stage):
    """Return the kernel with its weight reads on binding 14."""
    slot, _, digest, expected = STAGES[stage]
    need(hashlib.sha256(blob).hexdigest() == digest, f'unknown kernel for stage {stage}')
    return split(blob, slot, expected)


def split(blob, slot, expected):
    w, ins = parse(blob)
    ssbo, chains, uses = analyse(ins)
    moved = set()
    for c, t in chains.items():
        offsets = {x for x in t if x[0] == 'offset'}
        need(offsets, 'chain without a push offset')
        if ('offset', slot) not in t:
            continue
        # No second base and no data-dependent address.
        need(t <= {('offset', slot), ('bytes', slot)}, 'weight chain with mixed provenance')
        moved.add(c)
    need(not any(op == STORE and c in moved for op, c in uses), 'store through the weight table')
    need(len(moved) == expected and all(any(op == LOAD and u == c for op, u in uses) for c in moved),
         f'{len(moved)} weight chains, expected {expected}')
    new = w[3]
    w[3] += 1
    out = []
    for op, x in ins:
        if op == ENTRY:
            x = x + [new]
        elif op in (CHAIN, INBOUNDS) and x[1] in moved:
            x = x[:2] + [new] + x[3:]
        out.append((op, x))
        if op == VARIABLE and x[1] == ssbo:
            out.append((VARIABLE, [x[0], new, SSBO]))
        elif op == DECORATE and x[0] == ssbo and x[1] == 33:
            out += [(DECORATE, [new, 33, BINDING]), (DECORATE, [new, 34, 0]),
                    (DECORATE, [new, 24]), (DECORATE, [new, 19])]  # NonWritable, Restrict
    words = list(w)
    for op, x in out:
        words += [(len(x)+1) << 16 | op] + x
    result = struct.pack('<%dI' % len(words), *words)
    verify(result, ssbo, new, moved)
    return result


def verify(blob, ssbo, new, moved):
    """Independent check of the emitted module."""
    _, ins = parse(blob)
    deco = [x for op, x in ins if op == DECORATE]
    need([x for x in deco if len(x) == 3 and x[1] == 33 and x[2] == BINDING] == [[new, 33, BINDING]] and
         [new, 24] in deco and [new, 19] in deco and [new, 34, 0] in deco, 'binding 14 decorations')
    chains = {x[1]: x[2] for op, x in ins if op in (CHAIN, INBOUNDS)}
    need({c for c, b in chains.items() if b == new} == moved, 'redirected chains')
    for op, x in ins:
        if op in (ENTRY, NAME, DECORATE, CHAIN, INBOUNDS, CONSTANT) or (op == VARIABLE and x[1] == new):
            continue
        if op == STORE:
            need(chains.get(x[0], x[0]) != new, 'store through binding 14')
        elif op == LOAD:
            need(x[2] != new, 'whole buffer load')


def check_layout(layout, spans, tables):
    """Prove that binding 14 can only alias memory no dispatch ever writes.

    layout: the 2376-byte KLY1 block. spans: 28 x 8 packed (u64 offset, u32 bytes).
    tables: the packed upload list, u32 count then (u64 offset, u32 bytes, data).
    """
    need(len(layout) == 2376 and len(spans) == 28*8*12, 'layout size')
    win = struct.unpack_from('<4Q', layout, 40)
    roles = [struct.unpack_from('<2Q', layout, 72+16*i) for i in range(14)]
    hit = lambda a, b: a[0] < b[0]+b[1] and b[0] < a[0]+a[1]
    inside = lambda a, b: b[0] <= a[0] and a[0]+a[1] <= b[0]+b[1]
    for i in range(14):
        need(roles[i][1] and roles[i][0]+roles[i][1] <= win[3], f'role {i} bounds')
        for j in range(i):
            need(not hit(roles[i], roles[j]), f'roles {j} and {i} overlap')
    uploads, at = [], 4
    for _ in range(struct.unpack_from('<I', tables)[0]):
        need(at+12 <= len(tables), 'table bounds')
        uploads.append(struct.unpack_from('<QI', tables, at))
        at += 12 + uploads[-1][1]
    need(at == len(tables), 'table bounds')
    for s in range(28):
        slots = [struct.unpack_from('<QI', spans, (s*8+i)*12) for i in range(8)]
        weight = STAGES[s][0] if s in STAGES else None
        window = win[2:] if 11 <= s < 24 else win[:2]
        if weight is not None:
            mine, role = slots[weight], roles[STAGES[s][1]]
            need(STAGES[s][1] in STATIC and mine[1] and inside(mine, role), f'stage {s}: weights outside their role')
            need(window[0] <= mine[0] and mine[0]+mine[1] <= window[1], f'stage {s}: weights outside the window')
            need(not hit(mine, roles[PARAMS]), f'stage {s}: weights overlap the parameters')
            need(any(inside(u, mine) for u in uploads) and
                 all(inside(u, mine) for u in uploads if hit(u, mine)), f'stage {s}: weights not uploaded whole')
        for i, slot in enumerate(slots):
            if not slot[1] or i == weight:
                continue
            need(weight is None or not hit(slot, slots[weight]), f'stage {s}: slot {i} overlaps the weights')
            # Nobody else, in any dispatch, may even address a static table.
            need(not any(hit(slot, roles[r]) for r in STATIC), f'stage {s}: slot {i} reaches a static role')
