//! `time_probe.rs` —— 作用域计时探针 `TimeProbe`（RAII：离开作用域时按需打印耗时）。
//!
//! 原版这个模块**没有任何自有 `FUNC` 符号、也没有 `panic::Location`**，静态侧只剩一条泛型实例化
//! `core::ptr::drop_in_place<graphwarrust::time_probe::TimeProbe>`（Android 2.0.60 `.text` arm64
//! `0x3eabcc`，208 B，4 个单态化副本）。字段布局与 `Drop` 逻辑都是从这条 drop glue 读出来的。
//!
//! # 证据
//!
//! | 事实 | 来源 | 档位 |
//! |---|---|---|
//! | 字段：`+0x00 name: String`（24 B）、`+0x18 start_time: Instant`（16 B）、`+0x28 always_print: bool` | drop glue 的偏移访问（`String` 释放走 `+0x00`；`Instant::elapsed` 用 `+0x18`；条件分支读 `+0x28`） | **观测** |
//! | 阈值 `0.005`（秒） | arm64 `.rodata` `0x179fa0` 的 8 字节 `7b 14 ae 47 e1 7a 74 3f` = `0.005_f64` | **逐位** |
//! | 打印条件 `always_print \|\| dt > 0.005` | `0x3eac0c..0x3eac1c` 的比较与分支 | **观测** |
//! | 格式串 `"{}: dt:{}\n"`（名字 + `: dt:` + `f64` 秒数） | `.rodata` `0x1918de`：`c0 05 ": dt:" c0 01 "\n"`（`fmt` 的两处实参占位） | **逐位** |
//! | `dt = start_time.elapsed().as_secs_f64()` | `0x3eabe0` 调 `Instant::elapsed`，随后 `subsec_nanos / 1e9 + secs` | **观测** |
//!
//! Linux `EffectDrawer::process` 在 `0x4e2fd0` 开始计时、`0x4e2ff6` 置 false，`0x4e3667` 比较 `0x19fdc0` 的同一阈值。

use std::time::Instant;

/// 打印阈值（秒）：`dt` 严格大于它才打印（除非 `always_print`）。
pub const PRINT_THRESHOLD_SECS: f64 = 0.005;

/// 原版 `TimeProbe`。
pub struct TimeProbe {
    /// `+0x00`：探针名，打印时作前缀。
    pub name: String,
    /// `+0x18`：创建时刻。
    pub start_time: Instant,
    /// `+0x28`：为真则无条件打印。
    pub always_print: bool,
}

impl TimeProbe {
    /// 开始计时。
    pub fn new(name: impl Into<String>, always_print: bool) -> Self {
        Self {
            name: name.into(),
            start_time: Instant::now(),
            always_print,
        }
    }

    /// `Drop` 里的判定：`always_print || dt > 0.005`。
    pub fn should_print(&self, dt_secs: f64) -> bool {
        self.always_print || dt_secs > PRINT_THRESHOLD_SECS
    }

    /// 输出行（不含换行）：`"{name}: dt:{dt}"`，`dt` 按 `f64` 的 `Display`。
    pub fn format_report(&self, dt_secs: f64) -> String {
        format!("{}: dt:{}", self.name, dt_secs)
    }
}

impl Drop for TimeProbe {
    fn drop(&mut self) {
        let dt = self.start_time.elapsed().as_secs_f64();
        if self.should_print(dt) {
            println!("{}", self.format_report(dt));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn threshold_is_the_binary_constant() {
        // .rodata 0x179fa0：7b 14 ae 47 e1 7a 74 3f
        assert_eq!(
            PRINT_THRESHOLD_SECS.to_le_bytes(),
            [0x7b, 0x14, 0xae, 0x47, 0xe1, 0x7a, 0x74, 0x3f]
        );
    }

    #[test]
    fn should_print_is_strictly_greater_than_threshold() {
        let quiet = TimeProbe::new("q", false);
        assert!(!quiet.should_print(0.004));
        assert!(!quiet.should_print(PRINT_THRESHOLD_SECS), "严格大于，等于不打印");
        assert!(quiet.should_print(0.0051));
        let loud = TimeProbe::new("l", true);
        assert!(loud.should_print(0.0));
    }

    #[test]
    fn report_matches_the_format_template() {
        let p = TimeProbe::new("physics", false);
        assert_eq!(p.format_report(0.25), "physics: dt:0.25");
    }
}
