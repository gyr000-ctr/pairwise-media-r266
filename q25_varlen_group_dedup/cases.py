# -*- coding: utf-8 -*-
"""变长组语料：种子生成，相邻重复与切块边界都由种子决定。"""
import random
import struct

BENCH = dict(seed=6701, records=30000, ngroups=6, chunk=577, dup=0.85)
PUBLIC = [
    dict(seed=81, records=60, ngroups=3, chunk=5, dup=0.40),
    dict(seed=82, records=500, ngroups=5, chunk=61, dup=0.30),
    dict(seed=83, records=2000, ngroups=8, chunk=1024, dup=0.20),
]
HIDDEN = dict(seed=9821, records=24000, ngroups=6, chunk=577, dup=0.85)


def split(data, seed, size):
    rnd = random.Random(seed ^ 0x6A17)
    chunks = [b""]
    i = 0
    ln = len(data)
    while i < ln:
        step = rnd.randrange(1, size + 1)
        chunks.append(data[i:i + step])
        i += step
    chunks.append(b"")
    return chunks


def build(seed, records, ngroups, chunk, dup):
    rnd = random.Random(seed)
    body = bytearray()
    prev = {}
    for _ in range(records):
        gid = rnd.randrange(ngroups)
        if gid in prev and rnd.random() < dup:
            payload = prev[gid]
        else:
            ln = rnd.randrange(96, 258)
            payload = bytes(rnd.randrange(256) for _ in range(ln))
            prev[gid] = payload
        body += struct.pack("<IH", gid, len(payload))
        body += payload
    return split(bytes(body), seed, chunk), ngroups, records


def public_cases():
    out = []
    for spec in PUBLIC:
        chunks, g, n = build(spec["seed"], spec["records"], spec["ngroups"],
                             spec["chunk"], spec["dup"])
        out.append(dict(chunks=chunks, ngroups=g, rows=n + 4))
    return out


def hidden_case():
    spec = HIDDEN
    return build(spec["seed"], spec["records"], spec["ngroups"], spec["chunk"],
                 spec["dup"])


def illegal_samples():
    good = struct.pack("<IH", 0, 3) + b"abc" + struct.pack("<IH", 1, 2) + b"de"
    return [
        dict(chunks=[good], ngroups=0, rows=8),
        dict(chunks=[good], ngroups=1, rows=8),
        dict(chunks=[good + b"\x00\x00"], ngroups=2, rows=8),
        dict(chunks=[struct.pack("<IH", 0, 0)], ngroups=2, rows=8),
        dict(chunks=[good], ngroups=2, rows=1),
        dict(chunks=[good], ngroups=2, rows=8, buf=4),
    ]
