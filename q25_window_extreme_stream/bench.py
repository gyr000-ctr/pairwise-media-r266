# -*- coding: utf-8 -*-
"""打印吞吐、加速比与峰值内存。"""
from array import array
import time
import tracemalloc

import cases
from core import window_extremes
from core.gold import window_extremes as gold_extremes


def measure(fn, chunks, window, lateness, rows, reps=3):
    n = 0
    best = 1e9
    for _ in range(reps):
        ts = array('q', [0]) * rows
        mx = array('q', [0]) * rows
        mn = array('q', [0]) * rows
        t0 = time.perf_counter()
        n = fn(chunks, window, lateness, ts, mx, mn)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best, n


def main():
    spec = cases.BENCH
    chunks, window, lateness, records = cases.build(
        spec["seed"], spec["records"], spec["window"], spec["lateness"], spec["chunk"])
    rows = records + 8
    try:
        t_cand, n = measure(window_extremes, chunks, window, lateness, rows)
    except NotImplementedError:
        print("stub: window_extremes 尚未实现")
        return
    t_gold, _ = measure(gold_extremes, chunks, window, lateness, rows)
    ts = array('q', [0]) * rows
    mx = array('q', [0]) * rows
    mn = array('q', [0]) * rows
    tracemalloc.start()
    window_extremes(chunks, window, lateness, ts, mx, mn)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("rows         : %d" % n)
    print("records      : %d" % records)
    print("peak_scratch : %d B" % peak)
    print("candidate    : %.0f rec/s" % (records / t_cand))
    print("reference    : %.0f rec/s" % (records / t_gold))


main()
