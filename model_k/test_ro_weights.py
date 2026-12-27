# SPDX-License-Identifier: GPL-3.0-only
"""Read-only weights transform on a synthetic module. No model data needed."""
import struct
import unittest
import ro_weights as R

SLOT = 5
BASE, BYTES, OTHER = 40, 43, 46   # loaded push words: weight offset, weight bytes, output offset


def module(index=(BASE,), store_index=(OTHER,), store_to_weights=False, extra=()):
    """One weight load and one scratch store. Indices are sums of the given ids."""
    I = [(17, [1]), (14, [0, 1]), (15, [5, 1, 0x6e69616d, 0, 30, 31]), (16, [1, 17, 1, 1, 1]),
         (71, [31, 34, 0]), (71, [31, 33, 12]), (72, [12, 0, 35, 0]), (71, [12, 2]), (71, [11, 6, 4]),
         (72, [22, 0, 35, 0]), (72, [22, 1, 35, 32]), (71, [22, 2]), (71, [21, 6, 4]),
         (19, [2]), (33, [3, 2]), (21, [10, 32, 0]), (29, [11, 10]), (30, [12, 11]), (32, [13, 12, 12]),
         (32, [14, 12, 10]), (43, [10, 15, 0]), (43, [10, 16, 1]), (43, [10, 17, SLOT]), (43, [10, 18, 3]),
         (43, [10, 19, 8]), (28, [21, 10, 19]), (30, [22, 21, 21]), (32, [23, 9, 22]), (32, [24, 9, 10]),
         (59, [23, 30, 9]), (59, [13, 31, 12]), (54, [2, 1, 0, 3]), (248, [32]),
         (65, [24, 39, 30, 15, 17]), (61, [10, BASE, 39]), (65, [24, 42, 30, 16, 17]), (61, [10, BYTES, 42]),
         (65, [24, 45, 30, 15, 18]), (61, [10, OTHER, 45])]
    n = [50]

    def total(ids):
        at = ids[0]
        for i in ids[1:]:
            I.append((128, [10, n[0], at, i]))
            at, n[0] = n[0], n[0]+1
        return at
    I += extra
    a = total(index)
    I.extend([(65, [14, 60, 31, 15, a]), (61, [10, 61, 60])])
    b = 60 if store_to_weights else 62
    if not store_to_weights:
        c = total(store_index)
        I.append((65, [14, 62, 31, 15, c]))
    I.extend([(62, [b, 61]), (253, []), (56, [])])
    w = [0x07230203, 0x10500, 0, 80, 0]
    for op, x in I:
        w += [(len(x)+1) << 16 | op] + x
    return struct.pack('<%dI' % len(w), *w)


def layout(slot5=(0, 64), output=(5000, 64), role0=(0, 4096)):
    roles = [role0] + [(4096+i*256, 256) for i in range(13)]
    lay = bytearray(2376)
    struct.pack_into('<4Q', lay, 40, 0, 8192, 0, 8192)
    for i, r in enumerate(roles):
        struct.pack_into('<2Q', lay, 72+16*i, *r)
    spans = bytearray(28*8*12)
    for s in range(28):
        at = lambda i, v: struct.pack_into('<QI', spans, (s*8+i)*12, *v)
        at(1, output)
        if s in R.STAGES:
            slot, role = R.STAGES[s][:2]
            at(slot, slot5 if role == 0 else roles[role])
    tables = struct.pack('<I', 3)
    for r in (0, 1, 13):
        tables += struct.pack('<QI', roles[r][0]+4, 4) + bytes(4)
    return bytes(lay), bytes(spans), tables


class Transform(unittest.TestCase):
    def refuse(self, blob, why, expected=1):
        with self.assertRaisesRegex(R.Reject, why):
            R.split(blob, SLOT, expected)

    def test_moves_only_the_weight_chain(self):
        for index in ((BASE,), (BASE, BYTES, 18)):
            _, ins = R.parse(R.split(module(index), SLOT, 1))
            chains = {x[1]: x[2] for op, x in ins if op == R.CHAIN}
            self.assertEqual((chains[60], chains[62]), (80, 31))
            self.assertIn((71, [80, 33, 14]), ins)
            self.assertIn((71, [80, 24]), ins)
            self.assertIn(80, next(x for op, x in ins if op == R.ENTRY))

    def test_refusals(self):
        self.refuse(module(store_to_weights=True), 'store through')
        self.refuse(module((BASE, OTHER)), 'mixed provenance')
        self.refuse(module(store_index=(BASE, OTHER)), 'mixed provenance')
        self.refuse(module((18,)), 'without a push offset')
        data = [(65, [14, 70, 31, 15, OTHER]), (61, [10, 71, 70])]
        self.refuse(module((BASE, 71), extra=data), 'mixed provenance')
        self.refuse(module(), 'expected 2', 2)
        self.refuse(module(extra=[(83, [14, 70, 31])]), 'unhandled opcode')
        self.refuse(module(extra=[(234, [10, 70, 31, 15, 15, 15])]), 'unhandled opcode')
        self.refuse(module()[:-2], 'truncated')
        self.refuse(module()[:-8] + struct.pack('<2I', 9 << 16 | 253, 0), 'instruction length')
        with self.assertRaisesRegex(R.Reject, 'unknown kernel'):
            R.rewrite(module(), 0)

    def test_layout(self):
        R.check_layout(*layout())
        for kw, why in (({'slot5': (4090, 64)}, 'outside their role'),
                        ({'output': (32, 64)}, 'overlaps the weights'),
                        ({'output': (2048, 64)}, 'static role'),
                        ({'role0': (0, 4097)}, 'overlap'),
                        ({'slot5': (512, 64)}, 'not uploaded'),
                        ({'slot5': (0, 6)}, 'not uploaded')):
            with self.subTest(kw), self.assertRaisesRegex(R.Reject, why):
                R.check_layout(*layout(**kw))
        lay, spans, tables = layout()
        with self.assertRaises(R.Reject):
            R.check_layout(lay, spans, tables + bytes(4))


if __name__ == '__main__':
    unittest.main()
