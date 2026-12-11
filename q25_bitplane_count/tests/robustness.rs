//! 补充测试：畸形输入的健壮性、八线程并发一致性、尾批与全零形态。
//!
//! 这些用例只调用库的公开 API，覆盖题目要求但 spec.rs 未直接断言的场景。
use std::thread;

use q25_bitplane_count::{plane_counts, PlaneError};

fn words_of(seed: u64, n: usize) -> Vec<u8> {
    let mut state = seed | 1;
    let mut out = Vec::with_capacity(n * 8);
    for _ in 0..n {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        out.extend_from_slice(&state.to_le_bytes());
    }
    out
}

fn naive(data: &[u8]) -> ([u64; 64], u64) {
    let mut acc = [0u64; 64];
    let n = data.len() / 8;
    for k in 0..n {
        let mut w = 0u64;
        for b in 0..8 {
            w |= (data[k * 8 + b] as u64) << (8 * b);
        }
        for bit in 0..64 {
            if (w >> bit) & 1 == 1 {
                acc[bit] += 1;
            }
        }
    }
    (acc, n as u64)
}

/// 用固定种子的伪随机步长把数据切成块，步长范围 1..=limit。
fn split_at(data: &[u8], seed: u64, limit: usize) -> Vec<&[u8]> {
    let mut chunks = Vec::new();
    let mut state = seed | 1;
    let mut i = 0usize;
    while i < data.len() {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        let step = ((state >> 33) as usize % limit) + 1;
        let end = (i + step).min(data.len());
        chunks.push(&data[i..end]);
        i = end;
    }
    if chunks.is_empty() {
        chunks.push(&data[0..0]);
    }
    chunks
}

#[test]
fn rejects_all_misaligned_lengths_without_touching_output() {
    // 0..200 个字节的每一种非 8 整数倍长度都必须被拒绝，且输出保持哨兵值。
    let data = words_of(3, 25);
    let sentinel = [0xAB_CD_EF_01_23_45_67_89u64; 64];
    for len in 0..=200usize {
        let mut probe = sentinel;
        let result = plane_counts(&[&data[..len]], &mut probe);
        if len % 8 == 0 {
            assert!(result.is_ok(), "长度 {} 本应被接受", len);
        } else {
            assert_eq!(result, Err(PlaneError), "长度 {} 未被拒绝", len);
            assert_eq!(probe, sentinel, "拒绝长度 {} 时改动了输出", len);
        }
    }
}

#[test]
fn handles_zero_length_chunks_and_empty_input() {
    let data = words_of(11, 100);
    let mut out = [0u64; 64];

    // 夹在中间的零长度块。
    let chunks: [&[u8]; 5] = [&data[..80], &[], &data[80..160], &[], &data[160..]];
    let words = plane_counts(&chunks, &mut out).expect("含空块的合法输入被拒绝");
    let (want, want_words) = naive(&data);
    assert_eq!(words, want_words);
    assert_eq!(out, want);

    // 完全没有块、以及只有空块：字数 0，计数全 0，不报错。
    let mut zero = [9u64; 64];
    let words = plane_counts(&[], &mut zero).expect("空块序列被拒绝");
    assert_eq!(words, 0);
    assert_eq!(zero, [0u64; 64]);

    let mut zero2 = [9u64; 64];
    let words = plane_counts(&[&[], &[], &[]], &mut zero2).expect("全空块被拒绝");
    assert_eq!(words, 0);
    assert_eq!(zero2, [0u64; 64]);
}

#[test]
fn every_chunk_split_matches_reference_including_tails() {
    // 各种字数（含 63/64/65 这种尾批边界）× 各种切块粒度都与参照一致。
    for &n in &[
        1usize, 2, 7, 8, 31, 32, 33, 63, 64, 65, 100, 127, 128, 129, 257, 1000,
    ] {
        let data = words_of(n as u64 ^ 0x9E37, n);
        let (want, want_words) = naive(&data);
        for limit in [1usize, 2, 3, 5, 7, 8, 9, 13, 64, 127, data.len().max(1)] {
            let chunks = split_at(&data, (n as u64) ^ (limit as u64), limit);
            let mut got = [0u64; 64];
            let words = plane_counts(&chunks, &mut got).expect("合法输入被拒绝");
            assert_eq!(words, want_words, "n={} limit={} 字数不符", n, limit);
            assert_eq!(got, want, "n={} limit={} 计数不符", n, limit);
        }
    }
}

#[test]
fn single_byte_chunks_assemble_correctly() {
    // 最极端的切法：每个块只有 1 个字节，每个字都跨 8 个块拼成。
    let data = words_of(77, 333);
    let chunks: Vec<&[u8]> = data.chunks(1).collect();
    let mut got = [0u64; 64];
    let words = plane_counts(&chunks, &mut got).expect("单字节切块被拒绝");
    let (want, want_words) = naive(&data);
    assert_eq!(words, want_words);
    assert_eq!(got, want);
}

#[test]
fn eight_threads_agree_with_single_thread() {
    // 八个线程各自用不同的随机切块方式统计同一份数据，结果必须彼此一致，
    // 且与单线程逐位参照相同（不出现数据竞争或共享状态污染）。
    let n = 200_000usize;
    let data = words_of(0xBADC_0FFE, n);
    let (want, want_words) = naive(&data);

    // scoped 线程可以直接借用本栈上的 data / want，无需 'static。
    let data_ref: &[u8] = data.as_slice();
    let results: Vec<[u64; 64]> = thread::scope(|scope| {
        let handles: Vec<_> = (0..8)
            .map(|t| {
                scope.spawn(move || {
                    let limit = 1 + t * 7; // 每个线程不同的切块粒度
                    let chunks = split_at(data_ref, 0x1000 + t as u64, limit);
                    let mut got = [0u64; 64];
                    let words =
                        plane_counts(&chunks, &mut got).expect("合法输入被拒绝");
                    assert_eq!(words, want_words, "线程 {} 字数不符", t);
                    assert_eq!(got, want, "线程 {} 计数与参照不一致", t);
                    got
                })
            })
            .collect();
        handles
            .into_iter()
            .enumerate()
            .map(|(t, h)| h.join().unwrap_or_else(|_| panic!("线程 {} 异常退出", t)))
            .collect()
    });

    for got in &results {
        assert_eq!(*got, want, "线程结果与参照不一致");
    }
    for pair in results.windows(2) {
        assert_eq!(pair[0], pair[1], "线程间结果不一致");
    }
}

#[test]
fn repeated_calls_overwrite_not_accumulate() {
    let data = words_of(5, 64);
    let mut out = [0u64; 64];
    plane_counts(&[&data], &mut out).unwrap();
    let first = out;
    for _ in 0..5 {
        let words = plane_counts(&[&data], &mut out).unwrap();
        assert_eq!(words, 64);
        assert_eq!(out, first, "重复调用发生了累加或漂移");
    }
}

#[test]
fn all_zero_and_all_one_streams() {
    // 全零流：64 路计数全为 0。
    let zeros = vec![0u8; 8 * 1000];
    let mut out = [1u64; 64];
    let words = plane_counts(&[&zeros], &mut out).unwrap();
    assert_eq!(words, 1000);
    assert_eq!(out, [0u64; 64]);

    // 全一流：每个字的每一位都置位，64 路计数都等于字数。
    let ones = vec![0xFFu8; 8 * 1001];
    let mut out = [0u64; 64];
    let words = plane_counts(&[&ones], &mut out).unwrap();
    assert_eq!(words, 1001);
    assert_eq!(out, [1001u64; 64]);
}
