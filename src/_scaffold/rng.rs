//! 运行时沿用原版 rand 0.8.5 的线程随机源。指定种子时改用独立的
//! ChaCha12Rng，供固定输入的对拍和回放使用，耗尽缓冲区后仍沿用原种子。
//! Linux 0x47f400 / 0x47f700 的混合取数和重新播种见 tools/random_stream_oracle.py。

use rand::{RngCore, SeedableRng};
use rand_chacha::ChaCha12Rng;

/// Thread 只标识使用当前线程。第一次取数才初始化该线程的 ThreadRng。
/// 独立流可移到工作线程，不会携带另一个线程的随机句柄。
pub enum ChaCha12 {
    Thread,
    Fixed(Box<ChaCha12Rng>),
}

impl ChaCha12 {
    pub fn from_seed(seed: &[u8; 32]) -> Self {
        Self::Fixed(Box::new(ChaCha12Rng::from_seed(*seed)))
    }

    pub fn next_u32(&mut self) -> u32 {
        match self {
            Self::Thread => rand::thread_rng().next_u32(),
            Self::Fixed(rng) => rng.next_u32(),
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        match self {
            Self::Thread => rand::thread_rng().next_u64(),
            Self::Fixed(rng) => rng.next_u64(),
        }
    }
}

/// 仅供需要可保存种子的离线入口。正常房间由服务线程自行取得熵。
pub fn seed_from_os() -> [u8; 32] {
    let mut seed = [0; 32];
    rand::rngs::OsRng.fill_bytes(&mut seed);
    seed
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_advance_and_differ() {
        let mut r = ChaCha12::from_seed(&[7u8; 32]);
        let a: Vec<u64> = (0..20).map(|_| r.next_u64()).collect();
        let mut r2 = ChaCha12::from_seed(&[7u8; 32]);
        let b: Vec<u64> = (0..20).map(|_| r2.next_u64()).collect();
        assert_eq!(a, b, "同种子必须同序列");
        assert!(a.windows(2).all(|w| w[0] != w[1]), "不应连续重复");
        let mut r3 = ChaCha12::from_seed(&[9u8; 32]);
        let c: Vec<u64> = (0..5).map(|_| r3.next_u64()).collect();
        assert_ne!(&a[..5], &c[..], "不同种子应给出不同序列");
    }

    /// ziggurat/关卡生成只要求"像样的均匀分布"；这里做基本统计检查。
    #[test]
    fn next_u64_is_roughly_uniform() {
        let mut r = ChaCha12::from_seed(&[1u8; 32]);
        let mut buckets = [0usize; 16];
        for _ in 0..16000 {
            let v = r.next_u64() >> 60;
            buckets[v as usize] += 1;
        }
        let avg = 16000 / 16;
        for (i, b) in buckets.iter().enumerate() {
            assert!(
                (*b as f64) > avg as f64 * 0.7 && (*b as f64) < avg as f64 * 1.3,
                "第 {i} 桶 {b} 偏离均值 {avg} 太多"
            );
        }
    }

    #[test]
    fn os_seed_is_available() {
        let s = seed_from_os();
        assert_eq!(s.len(), 32);
        // 不同次调用应当不同（概率上）
        let t = seed_from_os();
        assert_ne!(s, t, "两次种子不应相同");
    }
}
