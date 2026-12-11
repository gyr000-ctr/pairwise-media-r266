# -*- coding: utf-8 -*-
"""采样语料：种子生成，时间戳带小幅倒退，切块边界由种子决定。"""
import random
import struct

BENCH = dict(seed=8801, records=24000, window=64, lateness=8, chunk=517)
PUBLIC = [
    dict(seed=71, records=120, window=4, lateness=2, chunk=11),
    dict(seed=72, records=400, window=16, lateness=3, chunk=64),
    dict(seed=73, records=900, window=32, lateness=5, chunk=4096),
]
HIDDEN = dict(seed=9721, records=20000, window=64, lateness=8, chunk=333)


def split(data, seed, size):
    rnd = random.Random(seed ^ 0x2C71)
    chunks = [b""]
    i = 0
    ln = len(data)
    while i < ln:
        step = rnd.randrange(1, size + 1)
        chunks.append(data[i:i + step])
        i += step
    return chunks


def build(seed, records, window, lateness, chunk):
    rnd = random.Random(seed)
    body = bytearray()
    ts = 0
    maxts = 0
    for _ in range(records):
        if rnd.random() < 0.15:
            t = maxts - rnd.randrange(0, lateness + 1)
            if t < 0:
                t = 0
        else:
            ts += rnd.choice([1, 1, 1, 2])
            t = ts
            if t > maxts:
                maxts = t
        v = rnd.randrange(-(1 << 30), 1 << 30)
        body += struct.pack("<Ii", t, v)
    return split(bytes(body), seed, chunk), window, lateness, records


def public_cases():
    out = []
    for spec in PUBLIC:
        chunks, w, lat, n = build(spec["seed"], spec["records"], spec["window"],
                                 spec["lateness"], spec["chunk"])
        out.append(dict(chunks=chunks, window=w, lateness=lat, rows=n + 4))
    return out


def hidden_case():
    spec = HIDDEN
    return build(spec["seed"], spec["records"], spec["window"], spec["lateness"],
                 spec["chunk"])


def illegal_samples():
    body = struct.pack("<Ii", 10, 5) + struct.pack("<Ii", 9, 7) + struct.pack("<Ii", 30, 1)
    late = struct.pack("<Ii", 40, 3) + struct.pack("<Ii", 30, 4)
    return [
        dict(chunks=[body], window=0, lateness=2, rows=8),
        dict(chunks=[body], window=4, lateness=-1, rows=8),
        dict(chunks=[body + b"\x01\x02"], window=4, lateness=2, rows=8),
        dict(chunks=[late], window=4, lateness=3, rows=8),
        dict(chunks=[struct.pack("<Ii", 5, 1)], window=4, lateness=0, rows=0),
    ]
