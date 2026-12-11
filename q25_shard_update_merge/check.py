# -*- coding: utf-8 -*-
"""行为验收：等价、去重、精度、非法拒绝、内存。"""
from array import array
import tracemalloc

import cases
from core import merge_shard_updates
from core.gold import merge_shard_updates as gold_merge

MAX_PEAK = 32768
MAX_REL = 1e-12


def compare(shards, dim):
    base = array('d', [0.0]) * dim
    n1 = gold_merge(shards, base)
    out = array('d', [0.0]) * dim
    n2 = merge_shard_updates(shards, out)
    assert n1 == n2, "参与归并的分片数 %d != %d" % (n2, n1)
    worst = 0.0
    for i in range(dim):
        scale = abs(base[i])
        if scale < 1.0:
            scale = 1.0
        e = abs(out[i] - base[i]) / scale
        if e > worst:
            worst = e
    assert worst <= MAX_REL, "相对偏差 %.3e 超过上限" % worst
    return worst


for spec in cases.public_cases():
    compare(spec["shards"], spec["dim"])

shards, dim = cases.hidden_case()
worst = compare(shards, dim)

probe = array('d', [0.0]) * dim
tracemalloc.start()
merge_shard_updates(shards, probe)
_, peak = tracemalloc.get_traced_memory()
tracemalloc.stop()
print("peak=%d rel=%.3e" % (peak, worst))

assert peak <= MAX_PEAK, "峰值额外常驻内存 %d B 超过上限 %d B" % (peak, MAX_PEAK)

for bad in cases.illegal_cases(16):
    try:
        merge_shard_updates(bad, array('d', [0.0]) * 16)
    except Exception:
        pass
    else:
        raise AssertionError("非法输入未被拒绝")

small, small_dim = cases.build(64, 8, 6, 2)
compare(small, small_dim)
print("OK peak=%d rel=%.3e" % (peak, worst))
