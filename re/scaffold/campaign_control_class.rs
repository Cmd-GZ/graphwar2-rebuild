//! Development bridge for comparing campaign previews and match parameters.
//!
//! The player looks up previews in GraphwarLevelManager and dispatches each
//! match separately. Only this diagnostic view joins the two data sets.
//! See campaign_level_diagnostics.rs and re/docs/10-campaign.md.
//!
//! | 字段 | 内核取值 | 档位 |
//! |---|---|---|
//! | `title` | `CampaignLevel::title`（`.rodata` 21 段，`Level 0`..`Level 20`） | 逐位 |
//! | `description` | `description`（`.rodata` 21 段原文，含原版拼写 `writting`） | 逐位 |
//! | `axis`/`function`/`turn`/`time` | `LevelModes::{axis,function,turn,time}()`（21 条 `mov dword [rsp+0x58], imm32` 的小端四字节） | 逐位（`time` 观测） |
//! | `soldiers` | `0x476320(mgr, player, N)` 的 `edx` 立即数 | 逐位 + 运行时 |
//! | `targets` | `0x46f310(team)` 的调用次数 | 逐位 + 运行时 |
//! | `bot_tier` | 运行时 `SkinGraphicsInfo` 的 `bot_N` 皮肤号（`R` 列） | 运行时 |
//! | `turn_limit` | `turn_limit_info`(tag 57) 载荷的 `N`；`None` ⇒ 本类给 **0**（= 无上限） | 逐位 + 运行时 |
//! | `obstacles` | `enum ObstacleMode` 的判别值（`None=0` / `Center=1` / `Scatter=2`） | 观测 |
//! | `obstacle_min` | 散布式的个数下界 `min_count` | 逐位 |
//!
//! # 接口
//!
//! ```gdscript
//! GwCampaignControl.level_count()      # 21
//! GwCampaignControl.level(i)           # 一关的 12 字段字典（越界 ⇒ {}）
//! GwCampaignControl.levels()           # 21 条
//! GwCampaignControl.obstacle_modes()   # ["None","Center","Scatter"]（索引 = 判别值）
//! GwCampaignControl.provenance()       # 出处/证据/函数地址（自检与文档复核用）
//! ```

use godot::classes::RefCounted;
use godot::prelude::*;

use crate::_scaffold::campaign_model::{level_info, CampaignLevel, ObstacleMode, LEVEL_INFO};
use crate::graphwar_campaign_control as cc;

/// 21 关参数表的**只读取值口**（scaffold；原版没有这个类）。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwCampaignControl {
    base: Base<RefCounted>,
}

#[godot_api]
impl IRefCounted for GwCampaignControl {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base }
    }
}

/// Stable seed for tests of the retired campaign view.
fn deterministic_level_seed(index: i64) -> i64 {
    let clamped = index.clamp(0, (LEVEL_INFO.len() as i64) - 1) as u64;
    (0x9E37_79B9u64.wrapping_mul(clamped + 1) & 0xFFFF_FFFF) as i64
}

/// 一关 → GDScript `Dictionary`。
///
/// 键名与改前 `campaign.gd` 的 `LEVELS` 行**逐字一致**（调用方零改动）：
/// `index / key / seed / title / description / axis / function / turn / time / soldiers /
///  targets / bot_tier / turn_limit / popup_turn_limit / obstacles / obstacle_min`。
fn level_dict(l: &CampaignLevel) -> VarDictionary {
    let mut d = VarDictionary::new();
    d.set("index", l.index as i64);
    d.set("key", &GString::from(l.key));
    d.set("seed", deterministic_level_seed(l.index as i64));
    d.set("title", &GString::from(l.title));
    d.set("description", &GString::from(l.description));
    d.set("axis", l.modes.axis() as i64);
    d.set("function", l.modes.function() as i64);
    d.set("turn", l.modes.turn() as i64);
    d.set("time", l.modes.time() as i64);
    d.set("soldiers", l.soldiers as i64);
    d.set("targets", l.targets as i64);
    // 改前 `.gd` 用 `-1` 表示"该关没有对手"；内核是 `Option<BotOpponent>`。
    d.set("bot_tier", l.bot.map(|b| b.tier as i64).unwrap_or(-1));
    // 改前 `.gd` 用 `0` 表示"无回合上限"；内核是 `Option<u32>`。
    d.set("turn_limit", l.turn_limit.map(|n| n as i64).unwrap_or(0));
    d.set(
        "popup_turn_limit",
        l.popup_turn_limit().map(|n| n as i64).unwrap_or(0),
    );
    d.set("obstacles", obstacle_code(l.obstacles));
    d.set("obstacle_min", l.min_count as i64);
    d
}

/// `ObstacleMode` 的判别值（**没有** `#[repr]`，所以用 `match` 显式给，不靠 `as`）。
///
/// 与改前 `campaign.gd` 的 `enum Obstacles { NONE, CENTER, SCATTER }` 编码相同
/// （0/1/2）—— 所以本行是"把编码钉到 Rust 的判别值上"，**不改变** `.gd` 的语义。
/// `match` 是穷尽式的：内核将来加第 4 种模式时这里**编译不过**，不会静默漂移。
fn obstacle_code(m: ObstacleMode) -> i64 {
    match m {
        ObstacleMode::None => 0,
        ObstacleMode::Center => 1,
        ObstacleMode::Scatter => 2,
    }
}

/// 判别值 → 名字（`obstacle_modes()` 的顺序依据；同样穷尽）。
fn obstacle_name(m: ObstacleMode) -> &'static str {
    match m {
        ObstacleMode::None => "None",
        ObstacleMode::Center => "Center",
        ObstacleMode::Scatter => "Scatter",
    }
}

#[godot_api]
impl GwCampaignControl {
    /// 关卡数：`LEVEL_INFO` 的**类型长度**（`[CampaignLevel; 21]`），不是另写一个 21。
    ///
    /// 改前 `campaign.gd:30` 是 `const LEVEL_COUNT := 21` —— 与内核的 21 是**两份**，
    /// 内核真的加了 22 关时 `.gd` 不会跟着变。
    #[func]
    fn level_count() -> i64 {
        LEVEL_INFO.len() as i64
    }

    /// 第 `index` 关（0 基，`0..=20`）。越界返回 `{}`。
    #[func]
    fn level(index: i64) -> VarDictionary {
        let Ok(i) = usize::try_from(index) else {
            return VarDictionary::new();
        };
        match level_info(i) {
            Some(l) => level_dict(l),
            None => VarDictionary::new(),
        }
    }

    /// 第 `index` 关（自动夹取到 `0..=20`，供退役 `client/src/app/campaign.gd` 后的过渡调用方使用）。
    #[func]
    fn clamped_level(index: i64) -> VarDictionary {
        let clamped = index.clamp(0, (LEVEL_INFO.len() as i64) - 1) as usize;
        match level_info(clamped) {
            Some(l) => level_dict(l),
            None => VarDictionary::new(),
        }
    }

    /// 关卡确定性种子（非原版；供尚未切入 Wave 4 嵌入服务端的本地 `play_screen.gd` 使用）。
    #[func]
    fn level_seed(index: i64) -> i64 {
        deterministic_level_seed(index)
    }

    /// 21 关全表（顺序 = `level_0` … `level_20`）。
    #[func]
    fn levels() -> VarArray {
        let mut out = VarArray::new();
        for l in LEVEL_INFO.iter() {
            out.push(&level_dict(l));
        }
        out
    }

    /// Parse the final field using the same method as the save reader.
    /// The diagnostic binding exposes `None` as `-1`.
    #[func]
    fn parse_level_key(text: GString) -> i64 {
        match cc::GraphwarCampaignControl::get_level_as_int(text.to_string().as_str()) {
            Some(n) => n as i64,
            None => -1,
        }
    }

    /// `enum ObstacleMode` 的名字表，**索引 = 判别值**（`obstacle_modes()[row.obstacles]`）。
    ///
    /// 名字取自原版 `.data.rel.ro` 那一族闭包记录的行为分类（`docs/10` §1：A 侧 `+0x20`
    /// 只有 6 种本体、3 种行为）——**观测**。
    #[func]
    fn obstacle_modes() -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for m in [
            ObstacleMode::None,
            ObstacleMode::Center,
            ObstacleMode::Scatter,
        ] {
            out.push(&GString::from(obstacle_name(m)));
        }
        out
    }

    /// Report the preview constructor and lengths from the diagnostic table.
    #[func]
    fn provenance() -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("level_count", LEVEL_INFO.len() as i64);
        d.set("kernel_const", &GString::from("_scaffold::campaign_model::LEVEL_INFO"));
        d.set(
            "kernel_func",
            &GString::from("graphwar_level_manager::GraphwarLevelManager::new"),
        );
        d.set(
            "kernel_func_vaddr",
            &GString::from("0x4ad380（ELF vaddr；Ghidra/REA = 0x5ad380）"),
        );
        d.set(
            "evidence",
            &GString::from(
                "预览标题、描述和模式字 = 21 项构造与查询，见 re/tools/level_preview_sites.py。\
                 士兵/靶子/回合上限 = 立即数 + 385 份 replay 运行时；bot_tier = SkinGraphicsInfo bot_N",
            ),
        );
        let mut lens = VarArray::new();
        for l in LEVEL_INFO.iter() {
            lens.push(l.description_len() as i64);
        }
        d.set("description_lens", &lens);
        d.set("evidence_grade", &GString::from("逐位（+ 运行时 21/21）"));
        d
    }
}
