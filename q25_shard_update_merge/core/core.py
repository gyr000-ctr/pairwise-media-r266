# -*- coding: utf-8 -*-
"""分片更新归并组件（桩）。

每个分片更新是一条 (shard_id, version, payload)：shard_id 为非负整数，
version 为非负整数，payload 是 4 * dim 个字节的小端 float32 载荷（dim 为参数个数，
等于 out_params 的长度）。

同一分片号可能被提交多次：只有 version 最大的那条参与归并，version 更小的重复提交
一律不计，version 相同且 payload 也相同视为同一次提交的重放。任一参与归并的更新
都要叠加进 out_params，归并结果不能随到达顺序变化。

返回参与归并的分片数。分片号或版本号非法、载荷长度与参数个数不符、同一分片号同一
版本出现两份不同载荷，都视为非法输入并拒绝，且拒绝后组件仍可继续使用。
"""


def merge_shard_updates(shards, out_params):
    """把各分片更新归并进调用方预分配的 float64 参数数组。

    shards     -- [(shard_id, version, payload)]，到达顺序任意，同一分片可能重复提交
    out_params -- 预分配的 float64 数组，长度即参数个数
    返回参与归并的分片数；输入非法时拒绝。
    """
    raise NotImplementedError
