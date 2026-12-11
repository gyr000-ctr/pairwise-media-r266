# -*- coding: utf-8 -*-
"""打印吞吐、加速比与峰值内存。"""
from array import array
import time
import tracemalloc

import cases
from core import dedup_varlen_groups
from core.gold import dedup_varlen_groups as gold_dedup


def measure(fn, chunks, ngroups, rows, bufcap, reps=3):
    n = 0
    best = 1e9
    for _ in range(reps):
        gid = array('q', [0]) * rows
        off = array('q', [0]) * rows
        ln = array('q', [0]) * rows
        buf = bytearray(bufcap)
        t0 = time.perf_counter()
        n = fn(chunks, ngroups, gid, off, ln, buf)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best, n


def main():
    spec = cases.BENCH
    chunks, ngroups, records = cases.build(spec["seed"], spec["records"], spec["ngroups"],
                                           spec["chunk"], spec["dup"])
    rows = records + 4
    bufcap = sum(len(c) for c in chunks) + 8
    try:
        t_cand, n = measure(dedup_varlen_groups, chunks, ngroups, rows, bufcap)
    except NotImplementedError:
        print("stub: dedup_varlen_groups 尚未实现")
        return
    t_gold, _ = measure(gold_dedup, chunks, ngroups, rows, bufcap)
    gid = array('q', [0]) * rows
    off = array('q', [0]) * rows
    ln = array('q', [0]) * rows
    buf = bytearray(bufcap)
    tracemalloc.start()
    dedup_varlen_groups(chunks, ngroups, gid, off, ln, buf)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print("kept         : %d" % n)
    print("records      : %d" % records)
    print("peak_scratch : %d B" % peak)
    print("candidate    : %.0f rec/s" % (records / t_cand))
    print("reference    : %.0f rec/s" % (records / t_gold))
    print("speedup      : %.2fx" % (t_gold / t_cand))


main()
