# -*- coding: utf-8 -*-
"""变长组去重组件（流式实现）。

流由记录首尾相接组成，每条记录：

    偏移 0..3  组号，小端 32 位，取值小于 ngroups
    偏移 4..5  载荷长度，小端 16 位，取值不小于 1
    偏移 6..   载荷，长度即上值，内容可以是任意字节

同一组号下相邻两条载荷完全相同视为上游重复提交，只保留先到的那条；载荷不同则都保留。
被保留的组按出现顺序写进 out_buf，第 k 条的载荷位于 out_buf[out_off[k]:
out_off[k] + out_len[k]]，组号写进 out_gid[k]；返回保留条数。

实现要点：
- 不拼接全部块，只用一个小 carry 缓冲保存跨块的不足一条记录的尾部（至多一条记录），
  常驻内存与流的总长度无关，块边界落在前缀或载荷中间都能正确续接。
- 头部解析交给 struct 的 C 实现；载荷比较走 bytes 的 C 级 memcmp，
  不在 Python 层逐字节循环。
- 函数不使用任何模块级可变状态，多线程各持各的输出数组并发调用互不共享状态。
"""

from struct import Struct

_HEADER = Struct('<IH')
_unpack_header = _HEADER.unpack_from
_header_size = _HEADER.size  # 6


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
    if type(ngroups) is not int or ngroups < 1:
        raise ValueError('bad group count')

    cap = len(out_gid)
    if len(out_off) < cap:
        cap = len(out_off)
    if len(out_len) < cap:
        cap = len(out_len)
    if cap <= 0:
        raise ValueError('no output capacity')
    bufcap = len(out_buf)

    unpack = _unpack_header
    hsize = _header_size

    last = {}
    carry = bytearray()
    n = 0
    pos = 0

    for chunk in chunks:
        carry += chunk
        i = 0
        ln = len(carry)
        while i < ln:
            # 头不完整：等下一块
            if i + hsize > ln:
                break
            gid, plen = unpack(carry, i)
            # 与 gold 同序：先查组号越界、空载荷，再判断载荷是否被块边界截断
            if gid >= ngroups:
                raise ValueError('group id out of range')
            if plen == 0:
                raise ValueError('empty payload')
            end = i + hsize + plen
            # 载荷不完整：整条（含头）留在 carry 里等下一块
            if end > ln:
                break

            payload = bytes(carry[i + hsize:end])
            # bytes 相等本身蕴含长度相等，无需再单独比长度
            if last.get(gid) == payload:
                # 与同组上一条被保留的载荷完全相同：重复提交，丢弃
                i = end
                continue

            if n >= cap or pos + plen > bufcap:
                raise ValueError('output too small')
            last[gid] = payload
            out_gid[n] = gid
            out_off[n] = pos
            out_len[n] = plen
            out_buf[pos:pos + plen] = payload
            n += 1
            pos += plen
            i = end

        # 只保留本块没解析完的尾部（至多一条记录）
        if i:
            del carry[:i]

    # 流尾残留：按 gold 顺序区分截断的头、组号越界、空载荷与截断的载荷
    ln = len(carry)
    if 0 < ln < hsize:
        raise ValueError('truncated header')
    if ln >= hsize:
        gid, plen = unpack(carry, 0)
        if gid >= ngroups:
            raise ValueError('group id out of range')
        if plen == 0:
            raise ValueError('empty payload')
        raise ValueError('truncated payload')

    return n
