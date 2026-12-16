// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::_scaffold::api::join_text;
use crate::graphwar_setup_control::SetupAction;

#[godot_api(secondary)]
impl GraphwarSetupControl {
    /// 为独立信号测试建 3 个替身子节点。
    ///
    /// 幂等：已经有了就跳过。返回当前"名字对得上"的替身个数。
    ///
    /// ⚠️ 这是**替代**：原版这些节点在 `.tscn` 里，本类只 `get_node` 不建。
    #[func]
    fn build_stub_children(&mut self) -> i64 {
        // `RoomNameLineEdit`：原版是个 `LineEdit`（`text_changed → on_text_change`）。
        if self.base().find_child_ex("RoomNameLineEdit").owned(false).done().is_none() {
            let mut edit = LineEdit::new_alloc();
            edit.set_name("RoomNameLineEdit");
            let node = edit.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
        }
        // `ChatPopUp`：测试用的聊天容器 `Control`，
        // 底下挂 `ChatLineEdit`（原版树是 `…/ChatContainer2/ChatLineEdit`）。
        if self.base().find_child_ex("ChatPopUp").owned(false).done().is_none() {
            let mut popup = Control::new_alloc();
            popup.set_name("ChatPopUp");
            popup.set_visible(false);
            let node = popup.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
        }
        if self.base().find_child_ex("ChatLineEdit").owned(false).done().is_none() {
            let mut edit = LineEdit::new_alloc();
            edit.set_name("ChatLineEdit");
            let node = edit.clone().upcast::<Node>();
            if let Some(mut popup) = self.base().find_child_ex("ChatPopUp").owned(false).done() {
                popup.add_child(&node);
            } else {
                self.base_mut().add_child(&node);
            }
        }
        let mut found = 0;
        for name in STUB_NODE_NAMES {
            if self.base().find_child_ex(name).owned(false).done().is_some() {
                found += 1;
            }
        }
        found
    }

    /// `_ready` 里真连上了几条（期望 3；缺节点时更小）。
    #[func]
    fn wired_count(&self) -> i64 {
        self.wired
    }

    /// 没找到 / 没连上的节点名（`|` 分隔）。
    #[func]
    fn missing_nodes(&self) -> GString {
        GString::from(join_text(&self.missing.borrow()).as_str())
    }

    /// 标题字符串（`force_title_update` 的产物）。
    #[func]
    fn title_text(&self) -> GString {
        self.title.clone()
    }

    /// 房间名（`on_text_change` 收到的最新文本）。
    #[func]
    fn room_name(&self) -> GString {
        self.room_name.clone()
    }

    /// 聊天记录（`|` 分隔）。
    #[func]
    fn chat_log(&self) -> GString {
        GString::from(join_text(&self.chat_log).as_str())
    }

    /// 轴模式循环到下一档（**推断**的点击循环；原版没给这个按钮连 `pressed`）。
    #[func]
    fn cycle_axis_mode(&mut self) -> i64 {
        self.options.axis = self.options.axis.next();
        self.after_options_changed()
    }

    /// 函数模式切换另一档。
    #[func]
    fn cycle_function_mode(&mut self) -> i64 {
        self.options.function = self.options.function.next();
        self.after_options_changed()
    }

    /// 回合模式切换另一档。
    #[func]
    fn cycle_turns_mode(&mut self) -> i64 {
        self.options.turns = self.options.turns.next();
        self.after_options_changed()
    }

    /// 回合时限循环到下一档（六档循环；原版观测到按 1 次 → `01:59`、按 2 次 → `02:59`）。
    #[func]
    fn cycle_time_mode(&mut self) -> i64 {
        self.options.time = self.options.time.next();
        self.after_options_changed()
    }

    /// 轴模式判别值。
    #[func]
    fn axis_mode(&self) -> i64 {
        self.options.axis.as_u8() as i64
    }

    /// 函数模式判别值。
    #[func]
    fn function_mode(&self) -> i64 {
        self.options.function.as_u8() as i64
    }

    /// 回合模式判别值。
    #[func]
    fn turns_mode(&self) -> i64 {
        self.options.turns.as_u8() as i64
    }

    /// 回合时限判别值。
    #[func]
    fn time_mode(&self) -> i64 {
        self.options.time.as_u8() as i64
    }

    /// 四格的线上名字（`|` 分隔，顺序 axis / function / turn / time）。
    #[func]
    fn options_names(&self) -> GString {
        GString::from(self.options.names().join("|").as_str())
    }

    /// 四格的图标路径（`|` 分隔，同样四格顺序）。
    #[func]
    fn options_icons(&self) -> GString {
        GString::from(self.options.icons().join("|").as_str())
    }

    /// 回合时限的计时器标签（`02:59` 等）；无限档返回 `"inf"`（原版显示什么**未知**）。
    #[func]
    fn timer_label(&self) -> GString {
        match self.options.timer_label() {
            Some(label) => GString::from(label.as_str()),
            None => GString::from("inf"),
        }
    }

    /// 这一屏显示不显示倒计时。
    #[func]
    fn has_turn_clock(&self) -> bool {
        self.options.has_turn_clock()
    }

    /// 加一个人类玩家，返回新的条目数。
    #[func]
    fn add_human(&mut self, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        self.entries.push(PlayerEntry::human(name.to_string(), team, soldiers));
        self.entries.len() as i64
    }

    /// 加一个 Bot（难度档 `0..=5`），返回新的条目数。
    #[func]
    fn add_bot(&mut self, level: i64, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        let level = level.clamp(0, 5) as u8;
        self.entries
            .push(PlayerEntry::bot(level, name.to_string(), team, soldiers));
        self.entries.len() as i64
    }

    /// `AddSoldierButton`：给第 `index` 行加一个士兵（饱和在 5）。
    #[func]
    fn add_soldier(&mut self, index: i64) -> bool {
        match self.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.add_soldier(),
            None => false,
        }
    }

    /// `RemoveSoldierButton`：给第 `index` 行减一个士兵（饱和在 0）。
    #[func]
    fn remove_soldier(&mut self, index: i64) -> bool {
        match self.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.remove_soldier(),
            None => false,
        }
    }

    /// `ChangeTeamButton`：第 `index` 行换队。
    #[func]
    fn change_team(&mut self, index: i64) -> bool {
        match self.entries.get_mut(index.max(0) as usize) {
            Some(entry) => {
                entry.change_team();
                true
            }
            None => false,
        }
    }

    /// 现在有几行玩家。
    #[func]
    fn entry_count(&self) -> i64 {
        self.entries.len() as i64
    }

    /// 每行 `name:team:soldiers[:botN]`，`|` 分隔。
    #[func]
    fn entries_text(&self) -> GString {
        let rows: Vec<String> = self
            .entries
            .iter()
            .map(|entry| {
                let team = match entry.team {
                    Team::One => "1",
                    Team::Two => "2",
                };
                match entry.bot_level {
                    Some(level) => format!("{}:{}:{}:bot{}", entry.name, team, entry.soldiers, level),
                    None => format!("{}:{}:{}", entry.name, team, entry.soldiers),
                }
            })
            .collect();
        GString::from(rows.join("|").as_str())
    }

    /// ` Start `：有对手 → 发 `start_requested` 并返回 `true`；没对手 → **纯静默**，返回 `false`。
    ///
    /// 判据是 [`setup::start_action`]（`can_start` = 两队都有人），原版观测：
    /// 不加 Bot 直接 Start 是**静默无操作**（`docs/16` §2.1.5）。
    #[func]
    fn start(&mut self) -> bool {
        match setup::start_action(&self.entries) {
            SetupAction::StartMatch => {
                self.emit_start_requested();
                true
            }
            SetupAction::SilentNoOp => false,
            // `start_action` 只会返回上面两种；`Back` 分支留着是为了 match 穷尽。
            SetupAction::Back(_) => false,
        }
    }

    /// 返回键：发 `exit_requested`（去向 [`setup::exit_action`] = `LanLobby`，**推断**）。
    #[func]
    fn exit(&mut self) -> bool {
        self.emit_exit_requested();
        true
    }

    /// `_ready` 被调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// `on_text_change` 被调到几次。
    #[func]
    fn text_change_count(&self) -> i64 {
        self.text_change_calls
    }

    /// `on_visibility_change` 被调到几次。
    #[func]
    fn visibility_change_count(&self) -> i64 {
        self.visibility_change_calls
    }

    /// `on_chat_submitted` 被调到几次。
    #[func]
    fn chat_submitted_count(&self) -> i64 {
        self.chat_submitted_calls
    }

    /// `force_title_update` 被调到几次。
    #[func]
    fn title_update_count(&self) -> i64 {
        self.title_update_calls
    }

    /// `options_changed` 发了几次。
    #[func]
    fn options_changed_count(&self) -> i64 {
        self.options_changed_calls
    }
}
