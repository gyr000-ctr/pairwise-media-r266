# -*- coding: utf-8 -*-
"""行为验收：切块等价、去重、非法拒绝、内存与吞吐。"""
from array import array
import time
import tracemalloc

import cases
from core import dedup_varlen_groups
from core.gold import dedup_varlen_groups as gold_dedup

MAX_PEAK = 24576
MIN_SPEEDUP = 3.5


def run(fn, chunks, ngroups, rows, bufcap):
    gid = array('q', [0]) * rows
    off = array('q', [0]) * rows
    ln = array('q', [0]) * rows
    buf = bytearray(bufcap)
    n = fn(chunks, ngroups, gid, off, ln, buf)
    return n, gid, off, ln, buf


def same(chunks, ngroups, rows, bufcap):
    n1, g1, o1, l1, b1 = run(gold_dedup, chunks, ngroups, rows, bufcap)
    n2, g2, o2, l2, b2 = run(dedup_varlen_groups, chunks, ngroups, rows, bufcap)
    assert n1 == n2, "保留条数 %d != %d" % (n2, n1)
    assert g1[:n1] == g2[:n2], "组号序列与参照不一致"
    assert o1[:n1] == o2[:n2], "载荷起始与参照不一致"
    assert l1[:n1] == l2[:n2], "载荷长度与参照不一致"
    total = 0
    for k in range(n1):
        total += l1[k]
    assert bytes(b1[:total]) == bytes(b2[:total]), "载荷内容与参照不一致"


for spec in cases.public_cases():
    same(spec["chunks"], spec["ngroups"], spec["rows"],
         sum(len(c) for c in spec["chunks"]) + 8)

chunks, ngroups, records = cases.hidden_case()
rows = records + 4
bufcap = sum(len(c) for c in chunks) + 8
same(chunks, ngroups, rows, bufcap)


def timed(fn, chunks, ngroups, rows, bufcap, reps=3):
    best = 1e9
    for _ in range(reps):
        gid = array('q', [0]) * rows
        off = array('q', [0]) * rows
        ln = array('q', [0]) * rows
        buf = bytearray(bufcap)
        t0 = time.perf_counter()
        fn(chunks, ngroups, gid, off, ln, buf)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


t_gold = timed(gold_dedup, chunks, ngroups, rows, bufcap)
t_cand = timed(dedup_varlen_groups, chunks, ngroups, rows, bufcap)
speedup = t_gold / t_cand

gid = array('q', [0]) * rows
off = array('q', [0]) * rows
ln = array('q', [0]) * rows
buf = bytearray(bufcap)
tracemalloc.start()
dedup_varlen_groups(chunks, ngroups, gid, off, ln, buf)
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
print("peak=%d speedup=%.2f rows=%d" % (peak, speedup, rows))

assert peak <= MAX_PEAK, "峰值常驻内存 %d B 超过上限 %d B" % (peak, MAX_PEAK)
assert speedup >= MIN_SPEEDUP, "吞吐仅参照的 %.2f 倍" % speedup

for bad in cases.illegal_samples():
    size = bad["rows"]
    try:
        dedup_varlen_groups(bad["chunks"], bad["ngroups"], array('q', [0]) * size,
                           array('q', [0]) * size, array('q', [0]) * size,
                           bytearray(bad.get("buf", 64)))
    except Exception:
        pass
    else:
        raise AssertionError("非法输入未被拒绝")

small_chunks, sg, sn = cases.build(84, 200, 4, 37, 0.3)
n3, _, _, _, _ = run(dedup_varlen_groups, small_chunks, sg, sn + 4,
                     sum(len(c) for c in small_chunks) + 8)
assert n3 > 0, "拒绝之后入口不可用"
print("OK peak=%d speedup=%.2f" % (peak, speedup))
