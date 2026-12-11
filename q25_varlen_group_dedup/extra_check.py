# -*- coding: utf-8 -*-
"""扩展验证（不改动验收脚本）：差分模糊、畸形流语义对齐、并发、五类场景与内存。"""
import random
import struct
import threading
import tracemalloc
from array import array

import cases
from core import dedup_varlen_groups
from core.gold import dedup_varlen_groups as gold


def call(fn, chunks, ngroups, rows, bufcap):
    gid = array('q', [0]) * rows
    off = array('q', [0]) * rows
    ln = array('q', [0]) * rows
    buf = bytearray(bufcap)
    n = fn(chunks, ngroups, gid, off, ln, buf)
    return n, gid[:n], off[:n], ln[:n], bytes(buf[:sum(ln[:n])])


def assert_equal(chunks, ngroups, rows, bufcap, tag):
    a = call(gold, chunks, ngroups, rows, bufcap)
    b = call(dedup_varlen_groups, chunks, ngroups, rows, bufcap)
    assert a == b, tag


def split_any(data, rnd, minstep=1, maxstep=None):
    maxstep = maxstep or max(1, len(data))
    chunks = []
    i = 0
    while i < len(data):
        step = rnd.randrange(minstep, maxstep + 1)
        chunks.append(data[i:i + step])
        i += step
    # 随机插入空块
    out = []
    for c in chunks:
        if rnd.random() < 0.2:
            out.append(b'')
        out.append(c)
    out.append(b'')
    return out


def test_fuzz_valid():
    rnd = random.Random(20261212)
    for it in range(400):
        ngroups = rnd.randrange(1, 12)
        nrec = rnd.randrange(0, 120)
        body = bytearray()
        prev = {}
        for _ in range(nrec):
            gid = rnd.randrange(ngroups)
            if gid in prev and rnd.random() < 0.6:
                payload = prev[gid]
            else:
                plen = rnd.randrange(1, 300)
                payload = bytes(rnd.randrange(256) for _ in range(plen))
                prev[gid] = payload
            body += struct.pack('<IH', gid, len(payload)) + payload
        data = bytes(body)
        # 切块步长覆盖 1（逐字节）到大块
        maxstep = rnd.choice([1, 2, 3, 5, 7, 64, 1024, len(data) + 1])
        chunks = split_any(data, rnd, 1, maxstep)
        rows = max(nrec + 4, 1)
        bufcap = len(data) + 8
        assert_equal(chunks, ngroups, rows, bufcap, 'fuzz valid #%d' % it)
    print('fuzz valid: OK (400 cases, chunk steps incl. byte-at-a-time)')


def test_five_categories():
    rnd = random.Random(77)
    # 1) 单条记录
    single = struct.pack('<IH', 0, 5) + b'hello'
    # 2) 相邻重复
    adj = (struct.pack('<IH', 1, 3) + b'abc') * 4
    # 3) 跨批重复（同一组相同载荷隔很多条后再次出现）
    cross = bytearray()
    cross += struct.pack('<IH', 2, 4) + b'wxyz'
    for k in range(50):
        cross += struct.pack('<IH', (k % 3), 2) + bytes([k, k + 1])
    cross += struct.pack('<IH', 2, 4) + b'wxyz'   # 与第 0 条同组同载荷 -> 丢弃
    cross += struct.pack('<IH', 2, 4) + b'wxy0'   # 同组不同载荷 -> 保留
    # 4) 满长载荷（65535）
    full = struct.pack('<IH', 0, 65535) + bytes(range(256)) * 255 + bytes(255)
    full += struct.pack('<IH', 0, 65535) + bytes(range(256)) * 255 + bytes(255)  # 重复
    # 5) 跨块记录：一条记录被从每个可能的字节位置切开
    rec = struct.pack('<IH', 3, 7) + b'0123456'
    for cut in range(1, len(rec)):
        chunks = [rec[:cut], b'', rec[cut:]]
        assert_equal(chunks, 5, 8, len(rec) + 8, 'cross-block cut=%d' % cut)
    for data, ng, tag in [(single, 1, 'single'), (bytes(adj), 2, 'adjacent'),
                          (bytes(cross), 4, 'cross-batch'), (full, 1, 'full-length')]:
        chunks = split_any(data, rnd, 1, 7)
        assert_equal(chunks, ng, len(data) + 8, len(data) + 8, tag)
    print('five categories: OK (single / adjacent / cross-batch / full 65535 / cross-block)')


def test_malformed_semantics():
    """畸形流：必须抛异常（不退出、不越界），且与 gold 抛同一类异常。"""
    rnd = random.Random(9)
    good = struct.pack('<IH', 0, 3) + b'abc' + struct.pack('<IH', 1, 2) + b'de'

    def expect_error(fn, chunks, ng, rows, bufcap, tag):
        try:
            call(fn, chunks, ng, rows, bufcap)
        except Exception as e:
            return type(e).__name__
        raise AssertionError('%s: 未拒绝非法输入' % tag)

    samples = [
        ([good], 0, 8, 64),                 # bad group count
        ([good], 1, 8, 64),                 # gid 越界（第二组 gid=1）
        ([good + b'\x00\x00'], 2, 8, 64),   # 流尾 2 字节残头
        ([struct.pack('<IH', 0, 0)], 2, 8, 64),  # 空载荷
        ([good], 2, 1, 64),                 # 输出行数不足
        ([good], 2, 8, 4),                  # 输出缓冲不足
    ]
    # 长度前缀与实际不符 / 载荷截断（各种残留长度 0..5 头 + 半载荷）
    samples.append(([struct.pack('<IH', 0, 10) + b'short'], 2, 8, 64))
    for tail in range(0, 6):
        samples.append(([good[:len(good) - tail] if tail else good + b'\x00'], 2, 8, 64))
    # 组号 32 位越界（高位）
    samples.append(([struct.pack('<IH', 2 ** 32 - 1, 3) + b'abc'], 2, 8, 64))
    # 越界组号 / 零长度 与“载荷截断”同时出现，且头部本身被切开：
    # gold 先报组号/空载荷，候选必须同序；遍历所有切分点
    priority_cases = [
        struct.pack('<IH', 5, 10) + b'x',       # gid 越界 + 载荷截断
        struct.pack('<IH', 0, 0) + b'xx',       # 空载荷（后面是残字节）
        struct.pack('<IH', 9, 0),               # 越界且空，gold 先报越界
    ]
    for data in priority_cases:
        for cut in range(1, len(data) + 1):
            samples.append(([data[:cut], data[cut:]], 2, 8, 64))
    # 畸形流再被任意切块
    extra = []
    for chunks, ng, rows, bc in samples:
        data = b''.join(chunks)
        for step in (1, 2, 3, 7):
            extra.append((split_any(data, rnd, 1, step), ng, rows, bc))
    samples.extend(extra)

    for idx, (chunks, ng, rows, bc) in enumerate(samples):
        e1 = expect_error(gold, chunks, ng, rows, bc, 'gold #%d' % idx)
        e2 = expect_error(dedup_varlen_groups, chunks, ng, rows, bc, 'cand #%d' % idx)
        assert e1 == e2, 'sample #%d 异常类型不一致 %s != %s' % (idx, e2, e1)
    print('malformed: OK (%d samples incl. all cut points, exception types match gold)'
          % len(samples))

    # 拒绝之后入口仍可继续使用（同一函数再次调用正常）
    sc, sg, sn = cases.build(84, 200, 4, 37, 0.3)
    n = call(dedup_varlen_groups, sc, sg, sn + 4, sum(map(len, sc)) + 8)[0]
    assert n > 0
    print('reuse after reject: OK')


def test_concurrency():
    spec = cases.BENCH
    chunks, ngroups, records = cases.build(spec['seed'], spec['records'], spec['ngroups'],
                                           spec['chunk'], spec['dup'])
    rows = records + 4
    bufcap = sum(map(len, chunks)) + 8
    expected = call(gold, chunks, ngroups, rows, bufcap)
    results = [None] * 8
    errors = []

    def worker(idx):
        try:
            # 每线程独立输出数组、独立多次调用
            for _ in range(3):
                results[idx] = call(dedup_varlen_groups, chunks, ngroups, rows, bufcap)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    for r in results:
        assert r == expected
    print('concurrency: OK (8 threads x 3 calls, all match single-thread gold)')


def test_memory_and_speed():
    chunks, ngroups, records = cases.hidden_case()
    rows = records + 4
    bufcap = sum(map(len, chunks)) + 8
    gid = array('q', [0]) * rows
    off = array('q', [0]) * rows
    ln = array('q', [0]) * rows
    buf = bytearray(bufcap)
    tracemalloc.start()
    dedup_varlen_groups(chunks, ngroups, gid, off, ln, buf)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak <= 24576, peak
    print('peak scratch on hidden case: %d B (limit 24576)' % peak)

    # 满长载荷场景下峰值仍应是小常数级（carry 至多一条记录 + dict 条目）
    big = (struct.pack('<IH', 0, 65535) + b'x' * 65535) * 3
    chunks = [big[i:i + 577] for i in range(0, len(big), 577)]
    gid = array('q', [0]) * 8
    off = array('q', [0]) * 8
    ln = array('q', [0]) * 8
    buf = bytearray(len(big) + 8)
    tracemalloc.start()
    n = dedup_varlen_groups(chunks, 1, gid, off, ln, buf)
    _, peak_big = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert n == 1
    print('peak scratch with 65535-byte records: %d B, kept=%d' % (peak_big, n))


if __name__ == '__main__':
    test_fuzz_valid()
    test_five_categories()
    test_malformed_semantics()
    test_concurrency()
    test_memory_and_speed()
    print('ALL EXTENDED TESTS PASSED')
