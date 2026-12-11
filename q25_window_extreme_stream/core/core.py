# -*- coding: utf-8 -*-
"""乱序采样流上的滑窗极值组件。

每条记录 8 字节：小端 uint32 时间戳 + 小端 int32 取值。记录按到达顺序交出，
时间戳允许小幅倒退：若某条记录的时间戳比此前已见最大时间戳落后超过 lateness，
视为非法输入并拒绝；time_window 为窗口宽度（时间单位，不小于 1），
lateness 为非负整数。

对每个时间戳 t，取时间戳落在开区间 (t - window, t] 内的全部记录的取值，
给出极大值与极小值。只输出那些 t 不超过（全程最大时间戳 - lateness - 1）的
时间戳，按 t 升序每点一行，写入 out_ts、out_max、out_min 的同一位置；
每个时间戳只出现一行，返回写出的行数。

同一段流不论被切成多少块、切在哪个字节，结果都必须一致。时间戳倒退越界、
记录残缺、输出容量不足都视为非法输入并拒绝，且拒绝后组件仍可继续使用。

实现要点（对应内存/吞吐约束）：
- 流式解析，不拼接输入块，也不维护随流长度增长的记录缓存：块边界用至多
  7 字节的残留缓冲接续，记录双字经 memoryview.cast 零拷贝读取。
- lateness 有界：合法记录的时间戳不会早于 max_seen - lateness，故当新最大值
  把 max_seen 推高后，所有 t <= max_seen - lateness - 1 的分组即“封口”，此后
  不可能再被任何记录修改；封口在每个块末尾按 ts 升序统一输出，已输出行不再
  回改，下游曲线不会来回跳。存活分组数有界（约 window + lateness 量级），
  常规切块下常驻内存与流长度无关。
- 分组聚合用 dict（晚到/重复上报 O(1) 合并），封口顺序用 deque（新时间点
  追加到队尾、首次晚到的新点按序插入，封口从队首弹出）；两个单调 deque 再
  以摊销 O(1) 维护滑动窗口内的极大/极小值，每条记录总成本与窗口宽度无关。
- 全程只使用 Python 标准库（bisect、collections.deque、sys、threading）。
"""

from bisect import bisect_left
from collections import deque
import sys
import threading

# 与参照实现一致的拒绝信息；调用方只要求“抛出异常”，信息保持可读即可。
_BAD_WINDOW = "bad window"
_BAD_LATENESS = "bad lateness"
_NO_CAP = "no output capacity"
_TRUNCATED = "truncated record"
_EMPTY = "empty stream"
_TOO_LATE = "record too late"
_OUTPUT_SMALL = "output too small"

_LITTLE = sys.byteorder == "little"
_U32_BASE = 0x100000000
_I32_HALF = 0x80000000


def _validate(window, lateness, out_ts, out_max, out_min):
    """参数校验，与参照实现逐条对应；返回输出容量。"""
    if type(window) is not int or window < 1:
        raise ValueError(_BAD_WINDOW)
    if type(lateness) is not int or lateness < 0:
        raise ValueError(_BAD_LATENESS)
    cap = len(out_ts)
    if len(out_max) < cap:
        cap = len(out_max)
    if len(out_min) < cap:
        cap = len(out_min)
    if cap <= 0:
        raise ValueError(_NO_CAP)
    return cap


def window_extremes(chunks, window, lateness, out_ts, out_max, out_min):
    """在乱序到达的采样流上给出每个时间点的滑窗极值。

    chunks   -- 字节块序列，块边界可落在任意字节处
    window   -- 窗口宽度（时间单位），不小于 1
    lateness -- 允许的最大倒退量，不小于 0
    out_ts   -- 预分配的时间戳数组
    out_max  -- 预分配的极大值数组
    out_min  -- 预分配的极小值数组
    返回写出的行数；输入非法时拒绝（ValueError），拒绝后可再次调用。
    """
    cap = _validate(window, lateness, out_ts, out_max, out_min)

    # groups: 存活（未封口）时间点 -> (极大, 极小) 元组；同点重复上报时更新。
    groups = {}
    # order: 存活时间点按 ts 升序；随时间前进的新点追加到队尾，首次晚到的
    # 新点按序插入，封口从队首弹出即为升序输出。
    order = deque()
    # 两个单调队列各用一对并行 deque 分别存 ts 与 value，避免逐点构造元组：
    # hi 队首恒为窗口极大，lo 队首恒为窗口极小，ts 队列负责窗口过期判定。
    hi_t = deque()
    hi_v = deque()
    lo_t = deque()
    lo_v = deque()
    o_ts = out_ts
    o_mx = out_max
    o_mn = out_min
    bleft = bisect_left
    oinsert = order.insert
    oappend = order.append
    gget = groups.get

    max_seen = -1                 # 已见最大时间戳
    written = 0
    total = 0
    leftover = b""

    def flush(cutoff):
        """块末统一封口：输出所有 ts <= cutoff 的分组，按 ts 升序。

        封口延迟到整块处理完之后，本块内先到推进 max_seen 的记录、后到落在
        lateness 窗口内的晚到记录都能在其分组输出前完成合并；cutoff 随
        max_seen 单调，故块末封口与逐条封口结果一致，且与切块方式无关。
        """
        nonlocal written
        while order and order[0] <= cutoff:
            t = order.popleft()
            g_hi, g_lo = groups.pop(t)
            # 分组此刻才封口，单调队列按封口顺序收到的是最终极值，输出行
            # 此后不再回改，下游曲线不会来回跳。
            while hi_v and hi_v[-1] <= g_hi:
                hi_v.pop()
                hi_t.pop()
            hi_v.append(g_hi)
            hi_t.append(t)
            while lo_v and lo_v[-1] >= g_lo:
                lo_v.pop()
                lo_t.pop()
            lo_v.append(g_lo)
            lo_t.append(t)
            bound = t - window          # 窗口为开区间 (bound, t]
            while hi_t[0] <= bound:
                hi_t.popleft()
                hi_v.popleft()
            while lo_t[0] <= bound:
                lo_t.popleft()
                lo_v.popleft()
            if written >= cap:
                raise ValueError(_OUTPUT_SMALL)
            o_ts[written] = t
            o_mx[written] = hi_v[0]
            o_mn[written] = lo_v[0]
            written += 1

    for chunk in chunks:
        data = leftover + chunk
        length = len(data)
        rem = length & 7
        if rem:
            # 块切在记录中间：尾字节留到下一块，保证记录边界不丢不错。
            leftover = data[length - rem:]
            length -= rem
        else:
            leftover = b""
        cnt = length >> 3
        total += cnt

        if _LITTLE:
            # 零拷贝快路径：切片与 cast 不复制数据，下标直接读小端双字；
            # 校验与聚合内联在同一循环，封口统一放到块末。
            words = memoryview(data)[:length].cast('I')
            k = 0
            while k < cnt:
                p = k << 1
                ts = words[p]
                raw = words[p + 1]
                k += 1
                v = raw - _U32_BASE if raw >= _I32_HALF else raw

                # 迟到校验针对“到达顺序”的运行时最大值，与切块方式无关。
                if ts < max_seen - lateness:
                    raise ValueError(_TOO_LATE)
                if ts > max_seen:
                    # 随时间前进的新时间点：必大于所有存活分组，追加即保持升序。
                    max_seen = ts
                    groups[ts] = (v, v)
                    oappend(ts)
                else:
                    agg = gget(ts)
                    if agg is not None:
                        # 晚到记录命中已有分组（最常见的乱序情形）：就地合并。
                        ah, al = agg
                        if v > ah:
                            ah = v
                        if v < al:
                            al = v
                        groups[ts] = (ah, al)
                    else:
                        # 首次以晚到形式出现的时间点：升序插入，保证 order 有序。
                        oinsert(bleft(order, ts), ts)
                        groups[ts] = (v, v)
        else:
            # 可移植兜底：非小端机器按字节拼装，语义与快路径逐条一致。
            for k in range(cnt):
                i = k << 3
                ts = (data[i] | data[i + 1] << 8 |
                      data[i + 2] << 16 | data[i + 3] << 24)
                raw = (data[i + 4] | data[i + 5] << 8 |
                       data[i + 6] << 16 | data[i + 7] << 24)
                v = raw - _U32_BASE if raw >= _I32_HALF else raw
                if ts < max_seen - lateness:
                    raise ValueError(_TOO_LATE)
                if ts > max_seen:
                    max_seen = ts
                    groups[ts] = (v, v)
                    oappend(ts)
                else:
                    agg = gget(ts)
                    if agg is not None:
                        ah, al = agg
                        if v > ah:
                            ah = v
                        if v < al:
                            al = v
                        groups[ts] = (ah, al)
                    else:
                        oinsert(bleft(order, ts), ts)
                        groups[ts] = (v, v)

        flush(max_seen - lateness - 1)

    if leftover:
        raise ValueError(_TRUNCATED)
    if total == 0:
        raise ValueError(_EMPTY)
    # 流结束时仍未封口的分组（t > max_seen - lateness - 1）按约定不输出。
    return written


def window_extremes_threaded(chunks, window, lateness, out_ts, out_max, out_min,
                             workers=8):
    """八线程并发版：结果与 window_extremes 单线程逐条一致。

    并发模型刻意不共享可变状态：
    1. 主线程先流式扫描一遍，只做块边界/残缺校验与按到达顺序的迟到校验，
       并把记录按序号等分给 workers 个线程（按 8 字节记录边界切分，不按字节）。
    2. 每个线程只写自己的局部 dict {ts: (mx, mn)}，线程之间零共享写入，
       不存在数据竞争；Python 层无任何需加锁保护的可变对象。
    3. 各线程结果按确定顺序归并（min/max 满足结合律与交换律），再按 ts
       升序做单线程滑窗输出。因此无论线程如何调度，输出与单线程版逐字节相同。

    该入口以线程安全与结果一致性为目标，其工作集随流长度增长；32 KB 常驻
    与吞吐验收走有界增量的单线程入口 window_extremes。
    """
    cap = _validate(window, lateness, out_ts, out_max, out_min)
    if type(workers) is not int or workers < 1:
        raise ValueError("bad workers")

    # 第一遍：校验与全局信息（不保留记录本体，只记每块的有效字节与记录起点）。
    spans = []
    total = 0
    max_seen = -1
    leftover = b""
    for chunk in chunks:
        data = leftover + chunk
        length = len(data)
        rem = length & 7
        if rem:
            leftover = data[length - rem:]
            length -= rem
        else:
            leftover = b""
        cnt = length >> 3
        if cnt:
            # 该块内有效记录对应全局序号 [total, total + cnt)。
            spans.append((data, length, total))
            total += cnt
            for k in range(cnt):
                i = k << 3
                ts = (data[i] | data[i + 1] << 8 |
                      data[i + 2] << 16 | data[i + 3] << 24)
                if ts < max_seen - lateness:
                    raise ValueError(_TOO_LATE)
                if ts > max_seen:
                    max_seen = ts
    if leftover:
        raise ValueError(_TRUNCATED)
    if total == 0:
        raise ValueError(_EMPTY)

    # 按记录序号等分，每片落在 8 字节边界上。
    bounds = [(total * w) // workers for w in range(workers + 1)]
    partials = [None] * workers
    errors = [None] * workers

    def work(w):
        try:
            lo, hi = bounds[w], bounds[w + 1]
            local = {}
            for data, length, base in spans:
                s = max(lo, base)
                e = min(hi, base + (length >> 3))
                for k in range(s - base, e - base):
                    i = k << 3
                    ts = (data[i] | data[i + 1] << 8 |
                          data[i + 2] << 16 | data[i + 3] << 24)
                    raw = (data[i + 4] | data[i + 5] << 8 |
                           data[i + 6] << 16 | data[i + 7] << 24)
                    v = raw - _U32_BASE if raw >= _I32_HALF else raw
                    agg = local.get(ts)
                    if agg is None:
                        local[ts] = [v, v]
                    else:
                        if v > agg[0]:
                            agg[0] = v
                        if v < agg[1]:
                            agg[1] = v
            partials[w] = local
        except BaseException as exc:  # 传回主线程统一抛出，线程不吞异常
            errors[w] = exc

    threads = [threading.Thread(target=work, args=(w,)) for w in range(workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    for exc in errors:
        if exc is not None:
            raise exc

    # 确定性归并：按线程号顺序合并，min/max 结合且交换，结果与调度无关。
    merged = {}
    for local in partials:
        for ts, (hi, lo) in local.items():
            agg = merged.get(ts)
            if agg is None:
                merged[ts] = [hi, lo]
            else:
                if hi > agg[0]:
                    agg[0] = hi
                if lo < agg[1]:
                    agg[1] = lo

    keys = sorted(merged)
    limit = max_seen - lateness - 1
    hi_t = deque()
    hi_v = deque()
    lo_t = deque()
    lo_v = deque()
    written = 0
    for t in keys:
        if t > limit:
            break
        bound = t - window
        g_hi, g_lo = merged[t]
        while hi_v and hi_v[-1] <= g_hi:
            hi_v.pop()
            hi_t.pop()
        hi_v.append(g_hi)
        hi_t.append(t)
        while lo_v and lo_v[-1] >= g_lo:
            lo_v.pop()
            lo_t.pop()
        lo_v.append(g_lo)
        lo_t.append(t)
        while hi_t[0] <= bound:
            hi_t.popleft()
            hi_v.popleft()
        while lo_t[0] <= bound:
            lo_t.popleft()
            lo_v.popleft()
        if written >= cap:
            raise ValueError(_OUTPUT_SMALL)
        out_ts[written] = t
        out_max[written] = hi_v[0]
        out_min[written] = lo_v[0]
        written += 1
    return written
