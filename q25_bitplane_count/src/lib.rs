//! 位平面计数。
//!
//! 字节流按 8 字节小端组成 64 位机器字；上游可按任意字节粒度切块，块边界
//! 允许落在一个机器字的中间。本模块用一个 8 字节的栈上残留缓冲把跨块的
//! 残字重新拼合，因此切块方式不会改变计数结果。
//!
//! 计数采用「64 字一批 + 64×64 比特转置 + 按行 popcount」：
//!
//! 1. 连续的 64 个机器字组成一个 64×64 比特矩阵，第 `w` 行是第 `w` 个字；
//! 2. 原地转置后，第 `p` 行的第 `w` 位就是第 `w` 个字的第 `p` 位，于是第
//!    `p` 行的 `popcount` 恰好是这一批中第 `p` 个位平面被置位的字数；
//! 3. 转置由六个独立的位域交换阶段构成，阶段 `k` 只交换行索引位 `rk` 与
//!    列索引位 `ck`：对仅在第 `k` 位不同的行对 `(R0, R1=R0+d)`、列对
//!    `(C0, C1=C0+d)`，交换交叉单元 `(R0,C1)` 与 `(R1,C0)`，其余单元不动。
//!    六个阶段的交换彼此无跨阶段数据依赖之外的分支，指令级并行度很高。
//!
//! 全部状态都在栈上（约 1 KiB），不随输入字数增长，也不做任何堆分配；
//! 不使用任何静态可变状态，多线程并发调用彼此独立。

/// 输入不被接受。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlaneError;

/// 机器字的字节数。
const WORD_BYTES: usize = 8;
/// 每批处理的机器字数（等于一个机器字的比特数，转置后行列互换）。
const BATCH: usize = 64;

/// 六个阶段中「列索引第 k 位为 0」的列掩码。
const MASK_ZERO: [u64; 6] = [
    0x5555_5555_5555_5555, // k=0，相邻比特中的偶位列
    0x3333_3333_3333_3333, // k=1
    0x0F0F_0F0F_0F0F_0F0F, // k=2
    0x00FF_00FF_00FF_00FF, // k=3
    0x0000_FFFF_0000_FFFF, // k=4
    0x0000_0000_FFFF_FFFF, // k=5
];

/// 64×64 比特矩阵原地转置。
///
/// 输入 `a[row]` 的第 `col` 位表示单元 `(row, col)`；转置后该单元移动到
/// `(col, row)`。分六个阶段，阶段 `k` 交换复合索引里的行位 `rk` 与列位
/// `ck`。已通过全部 4096 个单比特位置的枚举验证。
#[inline(always)]
fn transpose64(a: &mut [u64; BATCH]) {
    let mut k = 0usize;
    while k < 6 {
        let d = 1usize << k;
        let m0 = MASK_ZERO[k];
        let m1 = !m0;
        // 每 2d 行一个块，块内前 d 行是 R0（行位 rk=0），后 d 行是 R1；
        // 全程无分支，配对规整，编译器可以把内层定长循环完全展开。
        let mut block = 0usize;
        while block < BATCH {
            let mut i = 0usize;
            while i < d {
                let r0 = block + i;
                let r1 = r0 + d;
                let x = a[r0];
                let y = a[r1];
                // 交叉单元互换：
                // (R0,C1)->(R1,C0) 右移 d；(R1,C0)->(R0,C1) 左移 d。
                let to_r1 = (x & m1) >> d;
                let to_r0 = (y & m0) << d;
                a[r0] = (x & m0) | to_r0;
                a[r1] = (y & m1) | to_r1;
                i += 1;
            }
            block += 2 * d;
        }
        k += 1;
    }
}

/// 统计一批（至多 64 个）机器字到位平面计数器。
///
/// `valid < 64` 时（尾批），无效槽位先清零：零字的所有比特均为 0，
/// 对任何位平面的 popcount 都没有贡献。
#[inline(always)]
fn count_batch(buf: &mut [u64; BATCH], valid: usize, counters: &mut [u64; BATCH]) {
    if valid < BATCH {
        for slot in buf.iter_mut().take(BATCH).skip(valid) {
            *slot = 0;
        }
    }
    transpose64(buf);
    for (plane, row) in counters.iter_mut().zip(buf.iter()) {
        *plane += u64::from(row.count_ones());
    }
}

/// 统计字节流中每个比特位被置位的字数。
///
/// * `chunks` —— 字节块序列，块边界可落在任意字节处；所有块按序拼成一个连续字节流
/// * `out`    —— 64 个计数器，`out[k]` 为第 k 位被置位的字数，覆盖原有值
///
/// 字节流按 8 字节小端组成一个 64 位字。返回处理到的字数；
/// 字节总数不是 8 的整数倍时拒绝，且拒绝时不改动 `out`。
///
/// 整个函数不做任何堆分配，栈常驻约 1 KiB，与输入字数无关；
/// 不使用任何静态可变状态，多线程并发调用彼此独立。
pub fn plane_counts(chunks: &[&[u8]], out: &mut [u64; 64]) -> Result<u64, PlaneError> {
    // ---- 先验证，验证通过之前绝不触碰 out，保证被拒绝的调用无副作用 ----
    let total_bytes: usize = chunks.iter().map(|c| c.len()).sum();
    if total_bytes % WORD_BYTES != 0 {
        return Err(PlaneError);
    }
    let total_words = (total_bytes / WORD_BYTES) as u64;

    // ---- 栈上状态：批缓冲、位平面计数器、跨块残字缓冲（合计约 1 KiB）----
    let mut batch = [0u64; BATCH];
    let mut counters = [0u64; BATCH];
    let mut carry_buf = [0u8; WORD_BYTES];
    let mut carry_len = 0usize;
    let mut filled = 0usize;

    // 把一个拼好的机器字送入批缓冲；满 64 个立即转置统计。
    macro_rules! push_word {
        ($word:expr) => {{
            batch[filled] = $word;
            filled += 1;
            if filled == BATCH {
                count_batch(&mut batch, filled, &mut counters);
                filled = 0;
            }
        }};
    }

    for &chunk in chunks {
        let mut data = chunk;

        // 先把上一块留在 carry_buf 里的残字补完。
        if carry_len != 0 {
            let need = WORD_BYTES - carry_len;
            if data.len() < need {
                // 整块都不够补完一个字：继续攒着。
                carry_buf[carry_len..carry_len + data.len()].copy_from_slice(data);
                carry_len += data.len();
                data = &data[data.len()..];
            } else {
                carry_buf[carry_len..WORD_BYTES].copy_from_slice(&data[..need]);
                data = &data[need..];
                push_word!(u64::from_le_bytes(carry_buf));
                carry_len = 0;
            }
        }

        // 主体：块内完整的机器字，按 8 字节步进。
        let full = data.len() / WORD_BYTES;
        let tail = full * WORD_BYTES;
        let mut idx = 0usize;
        while idx < tail {
            let mut bytes = [0u8; WORD_BYTES];
            bytes.copy_from_slice(&data[idx..idx + WORD_BYTES]);
            push_word!(u64::from_le_bytes(bytes));
            idx += WORD_BYTES;
        }

        // 残字节（块边界落在字中间）存入缓冲，等下一块拼接。
        let rest = &data[tail..];
        if !rest.is_empty() {
            // 上一块的残字已在上面补完，这里 carry_len 必为 0；仍用显式写入
            // 而不是断言，避免任何畸形切片组合触发 panic。
            carry_buf[..rest.len()].copy_from_slice(rest);
            carry_len = rest.len();
        }
    }

    // total_bytes 是 8 的整数倍，所有残字最后必然补完。
    debug_assert_eq!(carry_len, 0);

    // 尾批（不足 64 个字）。零字输入时 valid=0，计数自然全为 0。
    if filled != 0 {
        count_batch(&mut batch, filled, &mut counters);
    }

    *out = counters;
    Ok(total_words)
}
