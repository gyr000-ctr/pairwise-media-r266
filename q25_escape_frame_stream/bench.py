# -*- coding: utf-8 -*-
"""打印吞吐、加速比与峰值内存。"""
from array import array
import time
import tracemalloc

import cases
from core import scan_frames
from core.gold import scan_frames as gold_scan


def measure(fn, chunks, cap, bufcap, reps=3):
    n = 0
    best = 1e9
    for _ in range(reps):
        off = array('q', [0]) * cap
        ln = array('q', [0]) * cap
        buf = bytearray(bufcap)
        t0 = time.perf_counter()
        n = fn(chunks, off, ln, buf)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best, n


def main():
    spec = cases.BENCH
    chunks, frames = cases.build(spec["seed"], spec["frames"], spec["chunk"], spec["esc"])
    cap = frames + 4
    bufcap = sum(len(c) for c in chunks) + 8
    try:
        t_cand, n = measure(scan_frames, chunks, cap, bufcap)
    except NotImplementedError:
        print("stub: scan_frames 尚未实现")
        return
    t_gold, _ = measure(gold_scan, chunks, cap, bufcap)
    off = array('q', [0]) * cap
    ln = array('q', [0]) * cap
    buf = bytearray(bufcap)
    tracemalloc.start()
    scan_frames(chunks, off, ln, buf)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("frames       : %d" % n)
    print("bytes        : %d" % sum(len(c) for c in chunks))
    print("peak_scratch : %d B" % peak)
    print("candidate    : %.0f frame/s" % (n / t_cand))
    print("reference    : %.0f frame/s" % (n / t_gold))
    print("speedup      : %.2fx" % (t_gold / t_cand))


main()
