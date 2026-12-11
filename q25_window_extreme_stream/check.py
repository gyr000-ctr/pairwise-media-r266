# -*- coding: utf-8 -*-
"""行为验收：切块等价、非法拒绝、内存与吞吐。"""
from array import array
import time
import tracemalloc

import cases
from core import window_extremes
from core.gold import window_extremes as gold_extremes

MAX_PEAK = 32768
MIN_RATE = 500000.0


def run(fn, chunks, window, lateness, rows):
    ts = array('q', [0]) * rows
    mx = array('q', [0]) * rows
    mn = array('q', [0]) * rows
    n = fn(chunks, window, lateness, ts, mx, mn)
    return n, ts, mx, mn


def same(chunks, window, lateness, rows):
    n1, t1, x1, m1 = run(gold_extremes, chunks, window, lateness, rows)
    n2, t2, x2, m2 = run(window_extremes, chunks, window, lateness, rows)
    assert n1 == n2, "行数 %d != %d" % (n2, n1)
    assert t1[:n1] == t2[:n2], "时间戳序列与参照不一致"
    assert x1[:n1] == x2[:n2], "极大值与参照不一致"
    assert m1[:n1] == m2[:n2], "极小值与参照不一致"


def timed(fn, chunks, window, lateness, rows, reps=3):
    best = 1e9
    for _ in range(reps):
        ts = array('q', [0]) * rows
        mx = array('q', [0]) * rows
        mn = array('q', [0]) * rows
        t0 = time.perf_counter()
        fn(chunks, window, lateness, ts, mx, mn)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


for spec in cases.public_cases():
    same(spec["chunks"], spec["window"], spec["lateness"], spec["rows"])

chunks, window, lateness, records = cases.hidden_case()
rows = records + 8
same(chunks, window, lateness, rows)

t_gold = timed(gold_extremes, chunks, window, lateness, rows)
t_cand = timed(window_extremes, chunks, window, lateness, rows)
rate = records / t_cand

ts = array('q', [0]) * rows
mx = array('q', [0]) * rows
mn = array('q', [0]) * rows
tracemalloc.start()
window_extremes(chunks, window, lateness, ts, mx, mn)
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
print("peak=%d rate=%.0f gold=%.0f" % (peak, rate, records / t_gold))

assert peak <= MAX_PEAK, "峰值常驻内存 %d B 超过上限 %d B" % (peak, MAX_PEAK)
assert rate >= MIN_RATE, "吞吐仅每秒 %.0f 条" % rate

for bad in cases.illegal_samples():
    try:
        window_extremes(bad["chunks"], bad["window"], bad["lateness"],
                        array('q', [0]) * bad["rows"], array('q', [0]) * bad["rows"],
                        array('q', [0]) * bad["rows"])
    except Exception:
        pass
    else:
        raise AssertionError("非法输入未被拒绝")

small_chunks, sw, sl, sn = cases.build(74, 200, 8, 2, 37)
n3, _, _, _ = run(window_extremes, small_chunks, sw, sl, sn + 8)
assert n3 > 0, "拒绝之后入口不可用"
print("OK peak=%d rate=%.0f" % (peak, rate))
