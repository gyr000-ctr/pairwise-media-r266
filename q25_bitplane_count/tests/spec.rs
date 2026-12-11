//! 性质测试：切块不变性、逐位慢解一致、非法输入拒绝、零堆分配、吞吐下限。
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::time::Instant;

use q25_bitplane_count::plane_counts;

struct Counting;

thread_local! {
    static ARMED: Cell<bool> = const { Cell::new(false) };
    static COUNT: Cell<u64> = const { Cell::new(0) };
}

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if ARMED.try_with(|a| a.get()).unwrap_or(false) {
            let _ = COUNT.try_with(|c| c.set(c.get() + 1));
        }
        System.alloc(layout)
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout)
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        if ARMED.try_with(|a| a.get()).unwrap_or(false) {
            let _ = COUNT.try_with(|c| c.set(c.get() + 1));
        }
        System.realloc(ptr, layout, new_size)
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;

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
fn chunk_boundaries_do_not_change_counts() {
    for &(seed, n) in &[(11u64, 400usize), (29, 1234), (77, 5000)] {
        let data = words_of(seed, n);
        let (want, want_words) = naive(&data);
        for limit in [1usize, 3, 7, 8, 9, 64, 1000, data.len().max(1)] {
            let chunks = split_at(&data, seed ^ (limit as u64), limit);
            let mut got = [0u64; 64];
            let words = plane_counts(&chunks, &mut got).expect("合法输入被拒绝");
            assert_eq!(words, want_words, "seed={} limit={} 总字数不一致", seed, limit);
            assert_eq!(got, want, "seed={} limit={} 位平面计数表不一致", seed, limit);
        }
    }
}

#[test]
fn overwrites_and_rejects_partial_word() {
    let data = words_of(5, 64);
    let mut out = [0u64; 64];
    let words = plane_counts(&[&data], &mut out).expect("合法输入被拒绝");
    assert_eq!(words, 64);
    let first = out;

    // 覆盖而不是累加：连续两次调用结果必须相同
    let again = plane_counts(&[&data], &mut out).expect("合法输入被拒绝");
    assert_eq!(again, words);
    assert_eq!(out, first, "连续两次调用发生了累加");

    // 半字被拒绝
    for cut in [1usize, 7, 33] {
        let mut probe = [0u64; 64];
        assert!(
            plane_counts(&[&data[..data.len() - cut]], &mut probe).is_err(),
            "残缺字节流未被拒绝（cut={}）",
            cut
        );
    }
    let mixed = split_at(&data, 3, 5);
    let mut joined: Vec<u8> = Vec::new();
    for c in &mixed {
        joined.extend_from_slice(c);
    }
    joined.push(0);
    let mut probe = [7u64; 64];
    assert!(plane_counts(&[&joined], &mut probe).is_err(), "多余尾字节未被拒绝");
    assert_eq!(probe, [7u64; 64], "被拒绝的调用不得改动输出");

    // 拒绝之后入口仍可用
    let words = plane_counts(&[&data], &mut probe).expect("拒绝之后入口不可用");
    assert_eq!(words, 64);
    assert_eq!(probe, first, "拒绝之后的统计结果不一致");
}

#[test]
fn call_allocates_nothing_on_heap() {
    let data = words_of(9, 4096);
    let head = &data[..13];
    let mid = &data[13..4021];
    let tail = &data[4021..];
    let mut out = [0u64; 64];
    COUNT.with(|c| c.set(0));
    ARMED.with(|a| a.set(true));
    let result = plane_counts(&[head, mid, tail], &mut out);
    ARMED.with(|a| a.set(false));
    let allocs = COUNT.with(|c| c.get());
    assert!(result.is_ok(), "合法输入被拒绝");
    assert_eq!(allocs, 0, "调用期间发生 {} 次堆分配", allocs);
}

#[test]
fn throughput_meets_floor() {
    let n = 4_000_000usize;
    let data = words_of(0x5EED, n);
    let mut out = [0u64; 64];
    let start = Instant::now();
    let words = plane_counts(&[&data], &mut out).expect("合法输入被拒绝");
    let elapsed = start.elapsed();
    let rate = words as f64 / elapsed.as_secs_f64().max(1e-9);
    assert_eq!(words as usize, n);
    assert!(rate >= 2.5e8, "吞吐仅 {:.3e} 字/秒", rate);
}
