//! 打印位平面计数的吞吐指标。
use std::time::Instant;

use q25_bitplane_count::plane_counts;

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

fn main() {
    let n = 4_000_000usize;
    let data = words_of(0x1234_5678, n);
    let mut out = [0u64; 64];

    let start = Instant::now();
    let words = plane_counts(&[&data], &mut out).expect("合法输入被拒绝");
    let elapsed = start.elapsed();

    println!("bytes        : {}", data.len());
    println!("words        : {}", words);
    println!("plane[0..8]  : {:?}", &out[..8]);
    println!("plane[56..]  : {:?}", &out[56..]);
    println!("seconds      : {:.6}", elapsed.as_secs_f64());
    println!(
        "words/sec    : {:.0}",
        words as f64 / elapsed.as_secs_f64().max(1e-9)
    );
}
