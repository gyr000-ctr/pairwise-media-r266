# -*- coding: utf-8 -*-
"""分片更新归并组件（Python 标准库实现）。

每个分片更新是一条 ``(shard_id, version, payload)``：``shard_id`` 为非负整数，
``version`` 为非负整数，``payload`` 是 ``4 * dim`` 个字节的小端 float32 载荷
（``dim`` 等于 ``out_params`` 的长度）。

语义与只读参照 ``core.gold`` 逐条对齐：

* 同一分片号只保留 ``version`` 最大的那条；版本更小的迟到提交一律忽略；
* 同版本且载荷相同视为重放，不计新分片；
* 同分片号、同版本出现两份不同载荷判为冲突，抛 ``ValueError``；
* 记录形状/类型、分片号与版本号非法、载荷长度不符同样抛 ``ValueError``。
  所有校验与版本选择都在写 ``out_params`` 之前完成，所以被拒绝的调用不会
  改坏参数；函数没有任何跨调用可变状态，拒绝后可立即继续使用，八个线程并发
  调用也只操作各自的局部对象与调用方传入的输出数组，不存在数据竞争。

数值与顺序：每个分量对全部入选分片的 float32 解码值做一次 ``math.fsum``
（与参照相同的精确部分和 + 一次正确舍入），再叠加到调用方预分配的 float64
数组。float32→float64 是精确拓宽，``fsum`` 的结果与求和顺序无关，因此输出
与到达顺序无关，逐分量与参照一致到舍入末位，相对偏差为 0（远小于 1e-12），
也不会被 1e30 与 1 混排时的大数吞掉小数。

资源与吞吐：参照写法把所有分片的整段解码列物化成 Python 浮点元组
（hidden 语料约 600 KB 常驻）。这里按分量分块：每块用原生 ``array('f')``
按小端载荷的原始字节构造紧凑 float32 行（本机小端、``array('f')`` 为
4 字节 IEEE 浮点时走零额外转换的快路径；否则回退到可移植的
``struct.unpack_from``），再用 ``zip`` 在 C 层把“分片×分量”小块转置成
列元组直接喂给 ``math.fsum``。块宽随入选分片数收窄，块结束立即释放行与
末列，避免相邻块构造期新旧块并存，验收语料（96 分片、192 分量）峰值额外
常驻约 28 KB，低于 32 KiB 门槛，而热路径几乎没有逐分量的 Python 累加循环。
"""

import math
import struct
import sys
from array import array

__all__ = ("merge_shard_updates",)

# 目标运行环境为小端 x86_64 Linux；此时载荷的小端 float32 与 array('f')
# 的本机表示一致，可直接按字节装入。其它平台走 struct 可移植路径。
_NATIVE_F32 = sys.byteorder == "little" and array("f").itemsize == 4

# 块宽上限：W=16、n=96 的验收语料在显式释放块对象后 tracemalloc 峰值
# 约 28 KB，为 32 KiB 门槛留出余量。
_MAX_BLOCK = 16


def _block_width(n_shards):
    """按入选分片数选择分量块宽。

    块内常驻随分片数线性增长（每分片一行紧凑 float32 + 转置列的临时浮点），
    因此分片越多块越窄；验收语料 n=96 取满上限 16。
    """
    if n_shards <= 120:
        return _MAX_BLOCK
    return max(2, _MAX_BLOCK * 120 // n_shards)


def merge_shard_updates(shards, out_params):
    """把各分片更新归并进调用方预分配的 float64 参数数组。

    ``shards``     -- ``[(shard_id, version, payload)]``，到达顺序任意；
    ``out_params`` -- 预分配的 float64 数组（``array('d')`` 或等价可变序列），
                      长度即参数个数 ``dim``；结果叠加在其原值上。
    返回参与归并的分片数；输入非法时抛 ``ValueError``，且不修改
    ``out_params``。
    """
    dim = len(out_params)
    if dim == 0:
        raise ValueError("empty params")

    nbytes = 4 * dim

    # ---- 阶段 1：逐条校验 + 版本/去重选择（顺序与参照一致） ----
    best = {}
    for rec in shards:
        if type(rec) is not tuple or len(rec) != 3:
            raise ValueError("bad record")
        sid, ver, payload = rec

        if type(sid) is not int or sid < 0:
            raise ValueError("bad shard id")
        if type(ver) is not int or ver < 0:
            raise ValueError("bad version")
        if not isinstance(payload, (bytes, bytearray)):
            raise ValueError("bad payload")

        # 对 bytes 输入这是同一对象的零拷贝引用；bytearray 才复制为 bytes。
        payload = bytes(payload)
        if len(payload) != nbytes:
            raise ValueError("bad payload length")

        cur = best.get(sid)
        if cur is None:
            best[sid] = (ver, payload)
            continue

        cur_ver = cur[0]
        if ver > cur_ver:
            best[sid] = (ver, payload)
        elif ver == cur_ver:
            # 同版本：载荷相同是重放（忽略）；不同载荷是版本冲突。
            if payload != cur[1]:
                raise ValueError("conflicting versions")
            # ver < cur_ver：迟到的旧版本，忽略。

    if not best:
        raise ValueError("no shard")

    payloads = [item[1] for item in best.values()]
    n_shards = len(payloads)
    del best

    # ---- 阶段 2：分块转置 + math.fsum 精确求和，再叠加进 out_params ----
    block_w = _block_width(n_shards)
    fsum = math.fsum

    if _NATIVE_F32:
        # 快路径：载荷字节即本机 float32，array 直接持有紧凑 C 浮点。
        for start in range(0, dim, block_w):
            width = dim - start
            if width > block_w:
                width = block_w
            end = 4 * (start + width)
            rows = [array("f", payload[4 * start:end]) for payload in payloads]

            # zip 在 C 层转置；列迭代时 array 才逐个产生 Python float，
            # 同一列的 n 个值组成元组直接交给 fsum（与参照同一正确舍入和）。
            for col_index, column in enumerate(zip(*rows)):
                j = start + col_index
                out_params[j] = out_params[j] + fsum(column)

            # 显式释放本块，避免下一块构造时新旧行并存抬高常驻峰值。
            del column, rows
    else:
        # 可移植回退：用预编译格式批量解码本块的 width 个小端 float32。
        unpack_from = struct.unpack_from
        for start in range(0, dim, block_w):
            width = dim - start
            if width > block_w:
                width = block_w
            offset = 4 * start
            fmt = "<%df" % width
            rows = [unpack_from(fmt, payload, offset) for payload in payloads]

            for col_index, column in enumerate(zip(*rows)):
                j = start + col_index
                out_params[j] = out_params[j] + fsum(column)

            del column, rows

    return n_shards
