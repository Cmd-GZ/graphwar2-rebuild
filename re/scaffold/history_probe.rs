//! 旧装配探针。实际客户端使用 `FunctionHistoryRecorder` 和共享事件处理器。

use crate::_scaffold::re_meta::function_history_recorder::EVENT_FUNCTION_INFO_TAG;
use crate::function_history_recorder::{FunctionData, SUBSCRIPTION_NAME};

/// 本模块**会发**的事件种类 —— **一个都没有**（"发 0 条"是正面证据，见模块文档）。
///
/// 空枚举在 Rust 里**不可构造**，所以 `Vec<FunctionRecorderEvent>` 恒空：
/// 这把"本模块不发事件"从注释升级成了编译期不变量。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FunctionRecorderEvent {}

/// 旧装配探针的独立模型。活体客户端使用 [`crate::function_history_recorder::FunctionHistoryRecorder`]。
///
/// `push` 只追加。去重和条数限制见 [`DEDUP`](crate::_scaffold::re_meta::function_history_recorder::DEDUP) 和 [`MAX_ENTRIES`](crate::_scaffold::re_meta::function_history_recorder::MAX_ENTRIES)。
///
/// # 事件流（任务 77 补，`wired` 的第二件；见模块文档）
///
/// `new`（x86 `0x3f10a0`）订阅 **1 条**：`function_info_event`（35）@`0x3f115a` →
/// 闭包槽 `0x955050`（`+0x20` = `0x3f1080`）→ 处理器 `0x3f0e40`。
/// **发 0 条**：`0x3f0e40` 体内**没有** `add_event`（`0x9bac80` 零命中）——这是"发方向"的
/// 正面证据（无事件可发），所以本模块的发件箱**恒空**，`outbox` 只用来让验收能断言"确实 0 条"。
#[derive(Debug, Default, Clone)]
pub struct History {
    entries: Vec<FunctionData>,
    /// 订阅名（`new` 的那一条 `subscribe`；顺序 = 调用序，`观测`）。
    pub subscribed: Vec<&'static str>,
    /// 发件箱：原版**不发**事件 ⇒ 恒空（见上）。
    ///
    /// 元素类型是**空枚举** [`FunctionRecorderEvent`]（在 Rust 里不可构造）⇒
    /// "本模块不发事件"这条不是注释，而是**类型系统**钉住的：任何 `push` 都编译不过。
    pub outbox: Vec<FunctionRecorderEvent>,
}

impl History {
    /// 空历史 + 那一条订阅（原版 `new` 做的同一件事）。
    pub fn new() -> Self {
        Self {
            entries: Vec::new(),
            subscribed: vec![SUBSCRIPTION_NAME],
            outbox: Vec::new(),
        }
    }

    /// 探针已解析归属与修正文本后追加一条。
    ///
    /// 返回 `true` 表示真的加进去了（本模型永远 `true` —— 这正是"没有去重"的意思）。
    /// 旧名 `on_function_fire` 保留为别名（[`Self::on_function_fire`]）。
    pub fn on_function_info(
        &mut self,
        text: impl Into<String>,
        player_id: u32,
        soldier_id: u32,
    ) -> bool {
        self.entries
            .push(FunctionData::new(text, player_id, soldier_id));
        true
    }

    /// 旧方法名；两个 ID 的契约与 [`Self::on_function_info`] 相同。
    pub fn on_function_fire(
        &mut self,
        text: impl Into<String>,
        player_id: u32,
        soldier_id: u32,
    ) -> bool {
        self.on_function_info(text, player_id, soldier_id)
    }

    /// `handle_function_fire_event`（Windows `0x180102230`）的事件接线。
    ///
    /// `soldier_id` 是 `FunctionInfo.owner_id`；`owner_of` 由实际 `SoldierManager` 提供。
    /// 先判 `corrected_function` 是否为 `Some`，再查 owner；缺归属直接返回，不把士兵 ID 当玩家。
    /// `Some("")` 是可记录的空文本。原版错误 tag 会 panic，本接线保留返回 `false` 的既有差异。
    pub fn handle_function_info_event(
        &mut self,
        soldier_id: u32,
        corrected_function: Option<String>,
        owner_of: impl FnOnce(u32) -> Option<u32>,
        tag: u64,
    ) -> bool {
        if tag != EVENT_FUNCTION_INFO_TAG {
            return false;
        }
        let Some(text) = corrected_function else {
            return false;
        };
        let Some(player_id) = owner_of(soldier_id) else {
            return false;
        };
        self.on_function_info(text, player_id, soldier_id)
    }

    /// **我方探针的幂等口**（原版没有）：`interaction_selftest` 每次从头开始。
    ///
    /// 原版这条 `Vec` 只写不删（模块文档"容量与去重"一节），所以这个 `clear` **不是**复原行为，
    /// 只是验收侧的重置；它不出现在任何原版路径上。
    pub fn clear_for_probe(&mut self) {
        self.entries.clear();
    }

    /// 取走发件箱（原版不发事件 ⇒ 恒空；这个口只为验收"确实 0 条"）。
    pub fn take_outbox(&mut self) -> Vec<FunctionRecorderEvent> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里有几条（恒 0）。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }

    /// 条数。
    pub fn len(&self) -> usize {
        self.entries.len()
    }

    /// 空。
    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// 按追加顺序读取完整历史；原版 UI 反向遍历同一份表，名字与颜色实时查询。
    pub fn entries(&self) -> &[FunctionData] {
        &self.entries
    }

    /// 某个文本出现了几次 —— 用来说明"不去重"。
    pub fn count_of(&self, text: &str) -> usize {
        self.entries.iter().filter(|e| e.text == text).count()
    }
}
