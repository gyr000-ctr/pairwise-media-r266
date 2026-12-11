# -*- coding: utf-8 -*-
"""分片更新语料：种子生成，含重复提交、迟到版本与跨量级分量。"""
import random
import struct

BENCH = dict(seed=4407, dim=192, shards=96, dup=15)
PUBLIC = [
    dict(seed=61, dim=8, shards=8, dup=2),
    dict(seed=62, dim=32, shards=24, dup=5),
    dict(seed=63, dim=64, shards=40, dup=8),
]
HIDDEN = dict(seed=9621, dim=192, shards=96, dup=15)

BIG = 1.0e30


def _pack(dim, sid, big, salt=0):
    vals = []
    if big:
        for j in range(dim):
            vals.append(BIG if ((j + sid) & 1) == 0 else -BIG)
    else:
        for j in range(dim):
            vals.append(0.5 + ((j * 7 + sid * 3 + salt) % 41) * 0.25)
    return struct.pack("<%df" % dim, *vals)


def _junk(dim, salt):
    return struct.pack("<%df" % dim, *[float(salt) + 1.5] * dim)


def build(seed, dim, shards, dup):
    rnd = random.Random(seed)
    half = (shards // 2) & ~1
    recs = []
    accepted = {}
    for sid in range(shards):
        ver = rnd.randrange(1, 6)
        payload = _pack(dim, sid, sid < half, 0)
        recs.append((sid, ver, payload))
        accepted[sid] = (ver, payload)
    for t in range(dup):
        sid = rnd.randrange(shards)
        mode = t % 3
        ver, payload = accepted[sid]
        if mode == 0:
            if ver > 0:
                recs.append((sid, ver - 1, _junk(dim, t)))
        elif mode == 1:
            recs.append((sid, ver, payload))
        else:
            nv = ver + rnd.randrange(1, 4)
            fresh = _pack(dim, sid, sid < half, t)
            recs.append((sid, nv, fresh))
            accepted[sid] = (nv, fresh)
    rnd.shuffle(recs)
    return recs, dim


def public_cases():
    out = []
    for spec in PUBLIC:
        recs, dim = build(spec["seed"], spec["dim"], spec["shards"], spec["dup"])
        out.append(dict(shards=recs, dim=dim))
    return out


def hidden_case():
    spec = HIDDEN
    return build(spec["seed"], spec["dim"], spec["shards"], spec["dup"])


def illegal_cases(dim):
    good = struct.pack("<%df" % dim, *([1.0] * dim))
    other = struct.pack("<%df" % dim, *([2.0] * dim))
    return [
        [(0, 1, good[:-4])],
        [(0, 1, good), (0, 1, other)],
        [(-1, 1, good)],
        [(0, -1, good)],
        [(0, 1, good), (1, 1, good[:4 * (dim - 1)])],
    ]
