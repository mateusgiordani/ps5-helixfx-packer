# SPDX-License-Identifier: GPL-3.0-only
from collections import Counter


def compact(rows):
    images = {a[0] for op,a in rows if op == "image"}
    views = {a[0]:a[1] for op,a in rows if op == "view"}
    used = {views.get(a[4]) for op,a in rows if op == "img" and a[3] != 0}
    dead = images - used
    if any(a[1] in dead for op,a in rows if op == "external"):
        raise ValueError("external image in internal set")
    sizes = {a[0]:a[1] for op,a in rows if op == "buffer"}
    mem = {a[0]:a[1] for op,a in rows if op == "memory"}
    if len(set(mem.values())) != len(mem):
        raise ValueError("shared capture memory")
    uploads = {a[0] for op,a in rows if op == "upload"}
    patches = {a[0] for op,a in rows if op == "patch"}
    bound = {a[4] for op,a in rows if op == "buf"}
    filled = {a[0] for op,a in rows if op == "fill"}
    copies = Counter(k for op,a in rows if op == "copy" for k in a[:2])
    fold = {}
    for op,a in rows:
        if op in ("dispatch","next"):
            break
        if op != "copy":
            continue
        src,dst,so,do,n = a
        if (so or do or sizes[src] != n or sizes[dst] != n or
                src in bound or src in filled or dst in filled or
                copies[src] != 1 or copies[dst] != 1 or
                mem[src] not in uploads or mem[src] in patches or
                mem[dst] in uploads or mem[dst] in patches):
            continue
        fold[src] = dst
    redirect = {mem[s]:mem[t] for s,t in fold.items()}
    omit = fold.keys()
    result = []
    for op,values in rows:
        a = values.copy()
        if ((op in ("image","clear") and a[0] in dead) or
                (op == "view" and a[1] in dead) or
                (op in ("buffer","memory","fill") and a[0] in omit) or
                (op == "copy" and a[0] in fold)):
            continue
        if op == "upload":
            a[0] = redirect.get(a[0],a[0])
        result.append((op,a))
    print(f"Removed {len(dead)} images, folded {len(fold)} transfers, "
          f"saved {sum(sizes[i] for i in omit)/2**20:.2f} buffer MiB")
    return result
