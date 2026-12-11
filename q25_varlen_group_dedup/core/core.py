# -*- coding: utf-8 -*-
"""变长组去重组件（桩）。

流由记录首尾相接组成，每条记录：

    偏移 0..3  组号，小端 32 位，取值小于 ngroups
    偏移 4..5  载荷长度，小端 16 位，取值不小于 1
    偏移 6..   载荷，长度即上值，内容可以是任意字节

同一组号下相邻两条载荷完全相同视为上游重复提交，只保留先到的那条；载荷不同则都保留。
被保留的组按出现顺序写进 out_buf，第 k 条的载荷位于 out_buf[out_off[k]:
out_off[k] + out_len[k]]，组号写进 out_gid[k]；返回保留条数。

同一段流不论被切成多少块、切在哪个字节，结果都必须一致。组号越界、载荷长度为 0、
记录残缺、输出容量不足都视为非法输入并拒绝，且拒绝后组件仍可继续使用。
"""


def dedup_varlen_groups(chunks, ngroups, out_gid, out_off, out_len, out_buf):
    """对变长记录流做相邻去重。

    chunks   -- 字节块序列，块边界可落在任意字节处
    ngroups  -- 组号上界，不小于 1
    out_gid  -- 预分配的组号数组
    out_off  -- 预分配的载荷起始偏移数组
    out_len  -- 预分配的载荷长度数组
    out_buf  -- 预分配的载荷缓冲区
    返回保留条数；输入非法时拒绝。
    """
    raise NotImplementedError
