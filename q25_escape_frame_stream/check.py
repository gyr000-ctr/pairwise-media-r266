# -*- coding: utf-8 -*-
"""行为验收：切块等价、非法拒绝、内存与吞吐。"""
from array import array
import time
import tracemalloc

import cases
from core import scan_frames
from core.gold import scan_frames as gold_scan

MAX_PEAK = 16384
MIN_SPEEDUP = 3.0


def run(fn, chunks, cap, bufcap):
    off = array('q', [0]) * cap
    ln = array('q', [0]) * cap
    buf = bytearray(bufcap)
    n = fn(chunks, off, ln, buf)
    return n, off, ln, buf


def same(chunks, cap, bufcap):
    n1, o1, l1, b1 = run(gold_scan, chunks, cap, bufcap)
    n2, o2, l2, b2 = run(scan_frames, chunks, cap, bufcap)
    assert n1 == n2, "帧数 %d != %d" % (n2, n1)
    assert o1[:n1] == o2[:n2], "帧起始与参照不一致"
    assert l1[:n1] == l2[:n2], "帧长度与参照不一致"
    total = 0
    for k in range(n1):
        total += l1[k]
    assert bytes(b1[:total]) == bytes(b2[:total]), "帧载荷与参照不一致"


def timed(fn, chunks, cap, bufcap, reps=3):
    best = 1e9
    for _ in range(reps):
        off = array('q', [0]) * cap
        ln = array('q', [0]) * cap
        buf = bytearray(bufcap)
        t0 = time.perf_counter()
        fn(chunks, off, ln, buf)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


for spec in cases.public_cases():
    same(spec["chunks"], spec["frames"] + 4, sum(len(c) for c in spec["chunks"]) + 8)

chunks, frames = cases.hidden_case()
cap = frames + 4
bufcap = sum(len(c) for c in chunks) + 8
same(chunks, cap, bufcap)

t_gold = timed(gold_scan, chunks, cap, bufcap)
t_cand = timed(scan_frames, chunks, cap, bufcap)
speedup = t_gold / t_cand

off = array('q', [0]) * cap
ln = array('q', [0]) * cap
buf = bytearray(bufcap)
tracemalloc.start()
scan_frames(chunks, off, ln, buf)
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
print("peak=%d speedup=%.2f" % (peak, speedup))

assert peak <= MAX_PEAK, "峰值常驻内存 %d B 超过上限 %d B" % (peak, MAX_PEAK)
assert speedup >= MIN_SPEEDUP, "吞吐仅参照的 %.2f 倍" % speedup

for bad in cases.illegal_samples():
    try:
        scan_frames(bad["chunks"], array('q', [0]) * bad["cap"], array('q', [0]) * bad["cap"],
                    bytearray(bad["buf"]))
    except Exception:
        pass
    else:
        raise AssertionError("非法输入未被拒绝")

small, small_n = cases.build(24, 20, 9, 0.1)
n3, _, _, _ = run(scan_frames, small, small_n + 4, sum(len(c) for c in small) + 8)
assert n3 == small_n, "拒绝之后入口不可用"
print("OK peak=%d speedup=%.2f" % (peak, speedup))
