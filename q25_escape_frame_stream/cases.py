# -*- coding: utf-8 -*-
"""帧流语料：种子生成，切块边界与转义比例都由种子决定。"""
import random

BENCH = dict(seed=7301, frames=20000, chunk=733, esc=0.010)
PUBLIC = [
    dict(seed=21, frames=30, chunk=3, esc=0.30),
    dict(seed=22, frames=200, chunk=37, esc=0.05),
    dict(seed=23, frames=600, chunk=512, esc=0.12),
]
HIDDEN = dict(seed=9521, frames=16000, chunk=733, esc=0.010)


def split(data, seed, size):
    rnd = random.Random(seed ^ 0x51F3)
    chunks = [b""]
    i = 0
    ln = len(data)
    while i < ln:
        step = rnd.randrange(1, size + 1)
        chunks.append(data[i:i + step])
        i += step
    chunks.append(b"")
    return chunks


def build(seed, frames, chunk, esc):
    rnd = random.Random(seed)
    body = bytearray()
    for _ in range(frames):
        ln = rnd.randrange(192, 450)
        body.append(0x7E)
        for _ in range(ln):
            b = rnd.randrange(256)
            if b == 0x7E or b == 0x7D or rnd.random() < esc:
                body.append(0x7D)
                body.append(b ^ 0x20)
            else:
                body.append(b)
        body.append(0x7E)
    return split(bytes(body), seed, chunk), frames


def public_cases():
    out = []
    for spec in PUBLIC:
        chunks, n = build(spec["seed"], spec["frames"], spec["chunk"], spec["esc"])
        out.append(dict(chunks=chunks, frames=n))
    return out


def hidden_case():
    spec = HIDDEN
    return build(spec["seed"], spec["frames"], spec["chunk"], spec["esc"])


def illegal_samples():
    good = b"\x7e" + b"ab" + b"\x7e"
    return [
        dict(chunks=[b"\x7e" + b"abcd"], cap=4, buf=64),
        dict(chunks=[b"\x7e" + b"ab" + b"\x7d"], cap=4, buf=64),
        dict(chunks=[good + good], cap=1, buf=64),
        dict(chunks=[good + good], cap=8, buf=3),
    ]
