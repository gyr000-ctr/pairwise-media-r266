//! 位平面计数（待实现）。

/// 输入不被接受。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlaneError;

/// 统计字节流中每个比特位被置位的字数。
///
/// * `chunks` —— 字节块序列，块边界可落在任意字节处；所有块按序拼成一个连续字节流
/// * `out`    —— 64 个计数器，`out[k]` 为第 k 位被置位的字数，覆盖原有值
///
/// 字节流按 8 字节小端组成一个 64 位字。返回处理到的字数；
/// 字节总数不是 8 的整数倍时拒绝。
pub fn plane_counts(chunks: &[&[u8]], out: &mut [u64; 64]) -> Result<u64, PlaneError> {
    let _ = (chunks, out);
    todo!()
}
