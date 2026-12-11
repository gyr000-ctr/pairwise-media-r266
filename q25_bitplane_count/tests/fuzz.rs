//! 对抗性 fuzz：随机字数、随机切块（含大量零长度块）、随机残字节注入。
use q25_bitplane_count::{plane_counts, PlaneError};

fn naive(data: &[u8]) -> [u64; 64] {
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
    acc
}

fn rng(seed: &mut u64) -> u64 {
    *seed = seed
        .wrapping_mul(6364136223846793005)
        .wrapping_add(1442695040888963407);
    *seed
}

#[test]
fn randomized_chunk_fuzz() {
    let mut seed = 0x1234_ABCDu64;
    for _ in 0..300 {
        let nwords = (rng(&mut seed) % 500) as usize;
        let mut data = Vec::with_capacity(nwords * 8);
        let mut st = rng(&mut seed) | 1;
        for _ in 0..nwords {
            st = st
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            data.extend_from_slice(&st.to_le_bytes());
        }

        // 随机切块，且随机插入零长度块。
        let mut chunks: Vec<Vec<u8>> = Vec::new();
        let mut i = 0usize;
        while i < data.len() {
            if rng(&mut seed) % 5 == 0 {
                chunks.push(Vec::new()); // 零长度块
            }
            let step = (rng(&mut seed) % 17) as usize; // 0..16，含 0
            let end = (i + step).min(data.len());
            chunks.push(data[i..end].to_vec());
            i = end;
        }
        let views: Vec<&[u8]> = chunks.iter().map(|v| v.as_slice()).collect();

        let mut got = [0u64; 64];
        let result = plane_counts(&views, &mut got);
        assert_eq!(result, Ok(nwords as u64), "字数返回错误");
        assert_eq!(got, naive(&data), "计数与参照不符");

        // 同一数据末尾追加 1..7 个残字节，必须全部拒绝且输出不变。
        for extra in 1..8usize {
            let mut malformed = data.clone();
            for e in 0..extra {
                malformed.push((e as u8).wrapping_mul(7).wrapping_add(1));
            }
            let mut probe = [0xDEAD_BEEFu64; 64];
            let r = plane_counts(&[malformed.as_slice()], &mut probe);
            assert_eq!(r, Err(PlaneError), "残字节 {} 未被拒绝", extra);
            assert_eq!(probe, [0xDEAD_BEEFu64; 64], "拒绝时改动了输出");
        }
    }
}

#[test]
fn large_input_count_exact() {
    // 300 万个字，单块提交，校验总字数与若干位平面的期望值。
    let n = 3_000_000usize;
    let mut data = Vec::with_capacity(n * 8);
    let mut st = 0x9999u64 | 1;
    for _ in 0..n {
        st = st
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        data.extend_from_slice(&st.to_le_bytes());
    }
    let want = naive(&data);
    let mut got = [0u64; 64];
    let words = plane_counts(&[data.as_slice()], &mut got).unwrap();
    assert_eq!(words as usize, n);
    assert_eq!(got, want);
}
