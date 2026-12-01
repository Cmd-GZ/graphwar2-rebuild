//! `graphwar_id_maker.rs` —— 全局唯一 ID 发生器 `GraphwarIdMaker`。
//!
//! 原版这个模块**没有独立的 `FUNC` 符号**：Android 2.0.60 的 `.symtab` 里只剩一个 LOCAL OBJECT
//! `graphwarrust::graphwar_id_maker::GraphwarIdMaker::get_unique_id::CURRENT_ID`
//! （`.data` arm64 `0x8b4378`，4 字节），`get_unique_id` 本体被内联进调用方。
//!
//! # 证据
//!
//! | 事实 | 来源 | 档位 |
//! |---|---|---|
//! | 计数器是 4 字节全局，初值 `1` | arm64 `.data` 初值；Linux x86-64 `.so` 里 `mov ebx,1` + `lock xadd [rip+…],ebx`，计数器槽 `0x9c10c0` | **逐位** |
//! | 取值方式 = 先返回旧值、再 `+1`（`fetch_add(1)`，`lock xadd`） | Linux `0x474b50` 起的那条 `lock xadd` | **逐位** |
//! | 内存序 | `lock xadd` 是全序指令，`SeqCst` 与 `Relaxed` 在 x86 上编出同一条指令，**无法区分** | **未知**（取 `SeqCst`，行为上是安全超集） |
//!
//! 未解：哪些模块调用它（内联点分散）；本仓库不在这里编造调用者清单。

use std::sync::atomic::{AtomicU32, Ordering};

/// 原版 `GraphwarIdMaker`（零大小类型，状态全在函数内静态 `CURRENT_ID` 里）。
pub struct GraphwarIdMaker;

impl GraphwarIdMaker {
    /// 取下一个唯一 ID：第一次调用返回 `1`，之后严格 `+1`。
    pub fn get_unique_id() -> u32 {
        static CURRENT_ID: AtomicU32 = AtomicU32::new(1);
        CURRENT_ID.fetch_add(1, Ordering::SeqCst)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_start_at_one_and_step_by_one() {
        // 计数器是进程全局的，别的测试线程也可能取号，所以只断言：不为 0、且单线程内严格递增。
        let a = GraphwarIdMaker::get_unique_id();
        let b = GraphwarIdMaker::get_unique_id();
        assert!(a >= 1, "初值为 1，永远不会发出 0");
        assert!(b > a);
    }

    #[test]
    fn ids_are_unique_across_threads() {
        let handles: Vec<_> = (0..4)
            .map(|_| {
                std::thread::spawn(|| {
                    (0..100)
                        .map(|_| GraphwarIdMaker::get_unique_id())
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        let mut all: Vec<u32> = handles.into_iter().flat_map(|h| h.join().unwrap()).collect();
        let n = all.len();
        all.sort_unstable();
        all.dedup();
        assert_eq!(all.len(), n, "lock xadd 保证并发下不重号");
    }
}
