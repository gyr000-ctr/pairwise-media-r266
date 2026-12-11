# -*- coding: utf-8 -*-
"""转义分隔帧流扫描组件。

流布局：帧与帧首尾相接，每帧以分隔字节 0x7E 起、以分隔字节 0x7E 止，两帧之间
允许夹入任意杂散字节。帧载荷按字节转义后随流传输：原始字节 b 若等于 0x7E 或 0x7D，
则写成 0x7D 紧接 (b ^ 0x20)。转义对是数据，不是分隔符，只有当 0x7E 之前紧邻的
0x7D 连跑个数为偶数时它才是分隔字节。两个分隔字节之间没有载荷时空帧被丢弃。

实现为纯流式状态机：块边界可落在任意字节处（包括转义对两个字节之间）。跨块状态
只有 inframe 一个布尔量加上当前帧的编码副本 cur——cur 跨块保留当前帧【全部】
已收到的编码字节，因此帧尾 0x7D 连跑的奇偶性、悬空转义都直接在 cur 上回溯判定，
不依赖任何"上一块尾字节"之类的易失标志，任意切法得到同一结果。绝不把各块重新
拼回整条流，常驻内存只与单帧大小有关、与流总长度无关。帧边界用 C 级 bytes.find
定位，去转义在整帧上做 C 级批量搬运，直接写入调用方预分配的 out_buf。
函数不持有任何模块级可变状态，多线程各自传入各自的输出数组与缓冲时互不干扰。
"""

ESC = 0x7D
DELIM = 0x7E
FLIP = 0x20


def scan_frames(chunks, out_off, out_len, out_buf):
    """把转义分隔帧流拆成帧，载荷去转义后写进调用方预分配的缓冲区。

    chunks  -- 字节块序列，块边界可落在任意字节处
    out_off -- 预分配的帧起始偏移数组，长度即帧容量
    out_len -- 预分配的帧长度数组，长度即帧容量
    out_buf -- 预分配的载荷缓冲区
    返回写出的帧数；输入非法时以 ValueError 拒绝。函数无全局状态，
    拒绝后再次调用即可继续使用。
    """
    cap = len(out_off)
    if len(out_len) < cap:
        cap = len(out_len)
    if cap <= 0:
        raise ValueError("no frame capacity")
    bufcap = len(out_buf)

    n = 0              # 已写出帧数
    pos = 0            # out_buf 中的下一个写入位置
    frame_start = 0    # 当前帧在 out_buf 中的起点
    inframe = False

    cur = bytearray()  # 当前帧的编码载荷，跨块保留，帧结束即 clear 复用容量
    bfind = bytes.find
    bbuf = out_buf

    for chunk in chunks:
        clo = len(chunk)
        i = 0
        while i < clo:
            if not inframe:
                # 帧外：跳过一切杂散字节，只认帧起始分隔字节
                j = bfind(chunk, DELIM, i)
                if j < 0:
                    break
                inframe = True
                frame_start = pos
                cur.clear()
                i = j + 1
                continue

            # 帧内：找候选分隔字节，先把它之前的编码字节收进 cur
            j = bfind(chunk, DELIM, i)
            end = clo if j < 0 else j
            cur.extend(chunk[i:end])

            if j < 0:
                # 本块再无 0x7E，剩余部分全部属于当前帧，等下一块
                break

            # 在当前帧的完整编码内容上回溯 0x7D 连跑。cur 已含历史各块，
            # 所以这里的奇偶性天然跨块正确；帧起始 0x7E 不是 0x7D，会自然
            # 终止回溯，不会越界到帧外杂散字节
            run = 0
            r = len(cur) - 1
            while r >= 0 and cur[r] == ESC:
                run += 1
                r -= 1

            if run & 1:
                # 奇数个 0x7D：该 0x7E 被转义。只摘掉最后一个与它配对的
                # 0x7D（前面偶数个是自配对转义对，保留），放入解码后的
                # 载荷字节 0x5E，继续等真正的帧尾
                cur.pop()
                cur.append(DELIM ^ FLIP)
                i = j + 1
                continue

            # 偶数个 0x7D：真正的帧尾。解码时按实际写入增量做容量检查，
            # 无需单独一趟 count，也绝不越界
            L = len(cur)

            # 整帧批量去转义，直接落盘到调用方缓冲
            p = 0
            w = pos
            cfind = cur.find
            while p < L:
                k = cfind(ESC, p)
                if k < 0:
                    cnt = L - p
                    if w + cnt > bufcap:
                        raise ValueError("output too small")
                    bbuf[w:w + cnt] = cur[p:L]
                    w += cnt
                    break
                cnt = k - p
                if w + cnt + 1 > bufcap:
                    raise ValueError("output too small")
                if cnt:
                    bbuf[w:w + cnt] = cur[p:k]
                    w += cnt
                bbuf[w] = cur[k + 1] ^ FLIP
                w += 1
                p = k + 2

            payload_len = w - frame_start
            pos = w

            if payload_len == 0:
                # 空帧丢弃，不占帧容量（与参照一致）
                inframe = False
                i = j + 1
                continue

            if n >= cap:
                raise ValueError("output too small")
            out_off[n] = frame_start
            out_len[n] = payload_len
            n += 1

            inframe = False
            i = j + 1

    # 流在帧中途结束：cur 非空说明有未闭合载荷（含悬空 0x7D），算截断；
    # 帧已开但零载荷（cur 为空，等价空帧）不算非法
    if inframe and len(cur) > 0:
        raise ValueError("truncated frame")

    return n
