// 开发版 Godot 自测接口。通过 include! 与节点共用模块，诊断状态存于侧挂表不占节点布局。
use crate::_scaffold::api::join_text;
use crate::graphwar_setup_control::SetupAction;

struct SetupControlDiagnostics {
    options: SetupOptions,
    entries: Vec<PlayerEntry>,
    room_name: GString,
    title: GString,
    chat_log: Vec<GString>,
    live: bool,
    wired: i64,
    missing: Rc<RefCell<Vec<String>>>,
    ready_calls: i64,
    text_change_calls: i64,
    visibility_change_calls: i64,
    chat_submitted_calls: i64,
    title_update_calls: i64,
    options_changed_calls: i64,
}

impl Default for SetupControlDiagnostics {
    fn default() -> Self {
        Self {
            options: ROOM_DEFAULT_OPTIONS,
            entries: Vec::new(),
            room_name: GString::new(),
            title: GString::new(),
            chat_log: Vec::new(),
            live: false,
            wired: 0,
            missing: Rc::new(RefCell::new(Vec::new())),
            ready_calls: 0,
            text_change_calls: 0,
            visibility_change_calls: 0,
            chat_submitted_calls: 0,
            title_update_calls: 0,
            options_changed_calls: 0,
        }
    }
}

thread_local! {
    static SETUP_DIAGNOSTICS: RefCell<HashMap<usize, SetupControlDiagnostics>> =
        RefCell::new(HashMap::new());
}

fn reset_setup_diagnostics(key: usize) {
    let _ = SETUP_DIAGNOSTICS.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

impl Drop for GraphwarSetupControl {
    fn drop(&mut self) {
        reset_setup_diagnostics(self.base.obj_sys() as usize);
    }
}

impl GraphwarSetupControl {
    /// Returns `true` when at least one of the 11 scene control handles has been bound.
    pub(crate) fn has_bound_live_nodes(&self) -> bool {
        self.room_name_line_edit.is_some()
            || self.axis_mode_button.is_some()
            || self.function_mode_button.is_some()
            || self.turn_mode_button.is_some()
            || self.turn_time_button.is_some()
            || self.lock_button.is_some()
            || self.chat_button_setup.is_some()
            || self.chat_button_play.is_some()
            || self.chat_pop_up.is_some()
            || self.chat_box.is_some()
            || self.chat_line_edit.is_some()
    }

    fn live_root(&self) -> Option<Gd<GraphwarRootNode>> {
        GraphwarNodes::get_node_by_name(self.to_gd().upcast(), "GraphwarRootNode")
    }

    fn live_root_handles(
        &self,
    ) -> Option<(Rc<RefCell<GraphwarBackend>>, Rc<RefCell<GodotTextureLoader>>)> {
        let root = self.live_root()?;
        let root = root.bind();
        Some((root.get_graphwar_backend(), root.get_texture_loader()))
    }

    fn live_root_player_config(&self) -> Option<Rc<RefCell<GraphwarPlayerConfig>>> {
        let root = self.live_root()?;
        let root = root.bind();
        Some(root.get_player_config())
    }

    fn diag_standalone(&self) -> bool {
        self.with_diag(|d| !d.live)
    }

    fn diag_wire_standalone(&mut self, myself: &Gd<GraphwarSetupControl>) {
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        self.with_diag_mut(|d| d.live = false);
        for (source, signal, handler) in setup::READY_SIGNAL_WIRINGS {
            let (name, target) = match source {
                SelfNode => ("self", Some(myself.clone().upcast::<Node>())),
                Child(name) | ParentDescendant(name) => {
                    let entry = crate::graphwar_nodes::GraphwarNodes::get_node_by_name::<LineEdit>(
                        myself.clone().upcast::<Node>(),
                        name,
                    );
                    (name, entry.map(|edit| edit.upcast::<Node>()))
                }
            };
            let Some(mut node) = target else {
                self.diag_push_missing(name.to_owned());
                continue;
            };
            let callable = myself.callable(handler);
            let err = node.connect(signal, &callable);
            if err == godot::global::Error::OK {
                self.diag_inc_wired();
            } else {
                self.diag_push_missing(format!("{name}.{signal}: {err:?}"));
            }
        }
    }

    /// A click changes the selected button only.
    pub(crate) fn on_chat_button_pressed_live(
        &mut self,
        slot: setup::ChatButtonSlot,
        texture_loader: &RefCell<GodotTextureLoader>,
    ) {
        let new_open = self.chat_icon_state.toggled_open();
        let next_state = self.chat_icon_state.toggled_state();
        let target = match slot {
            setup::ChatButtonSlot::Setup => self.chat_button_setup.as_mut(),
            setup::ChatButtonSlot::Play => self.chat_button_play.as_mut(),
        };
        if let Some(btn) = target {
            btn.set_button_icon(&texture_loader.borrow().get_chat_texture(next_state));
        }
        self.chat_icon_state = next_state;
        if let Some(popup) = self.chat_pop_up.as_mut() {
            popup.set_visible(new_open);
        }
    }

    /// The first unread message updates both buttons.
    pub(crate) fn push_chat_message_live(
        &mut self,
        sender_connection_id: u32,
        message: String,
        texture_loader: &RefCell<GodotTextureLoader>,
    ) {
        self.chat_messages.push(setup::ChatMessageEntry {
            sender_connection_id,
            cached_sender_name: None,
            text: message,
        });
        self.chat_dirty = true;
        if self.chat_icon_state == setup::ChatIconState::ClosedNoUnread {
            let unread = setup::ChatIconState::ClosedUnread;
            if let Some(btn) = self.chat_button_setup.as_mut() {
                btn.set_button_icon(&texture_loader.borrow().get_chat_texture(unread));
            }
            if let Some(btn) = self.chat_button_play.as_mut() {
                btn.set_button_icon(&texture_loader.borrow().get_chat_texture(unread));
            }
            self.chat_icon_state = unread;
        }
    }

    fn diag_key(&self) -> usize {
        self.base.obj_sys() as usize
    }

    fn with_diag<R>(&self, f: impl FnOnce(&SetupControlDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SETUP_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn with_diag_mut<R>(&self, f: impl FnOnce(&mut SetupControlDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SETUP_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn diag_begin_ready(&self, root: Option<&Gd<GraphwarRootNode>>) -> bool {
        self.with_diag_mut(|d| d.ready_calls += 1);
        root.is_none_or(|r| r.bind().is_demo_wired())
    }

    fn diag_inc_wired(&self) {
        self.with_diag_mut(|d| d.wired += 1);
    }

    fn diag_push_missing(&self, entry: String) {
        self.with_diag_mut(|d| d.missing.borrow_mut().push(entry));
    }

    fn diag_record_connected(&self, connected: [bool; 3]) {
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        self.with_diag_mut(|d| {
            d.live = true;
            for ((source, _, _), ok) in setup::READY_SIGNAL_WIRINGS.into_iter().zip(connected) {
                if ok {
                    d.wired += 1;
                } else {
                    let name = match source {
                        SelfNode => "self",
                        Child(name) | ParentDescendant(name) => name,
                    };
                    d.missing.borrow_mut().push(name.to_owned());
                }
            }
        });
    }

    fn diag_inc_visibility_change(&self) {
        self.with_diag_mut(|d| d.visibility_change_calls += 1);
    }

    fn diag_on_text_change(&self, text: GString) {
        self.with_diag_mut(|d| {
            d.text_change_calls += 1;
            d.room_name = text;
        });
    }

    fn diag_on_force_title_update(&self) {
        self.with_diag_mut(|d| {
            d.title_update_calls += 1;
            let names = d.options.names();
            d.title = GString::from(names.join(" ").as_str());
        });
    }

    /// Discard team widgets when explicitly replacing a diagnostic scene.
    pub(crate) fn free_all_entry_rows(&mut self) {
        for team in [&mut self.team1_entries, &mut self.team2_entries] {
            for (_, mut row) in team.drain() {
                if row.is_instance_valid() {
                    row.queue_free();
                }
            }
        }
        self.prev_is_leader_local = None;
    }

    fn diag_on_chat_submitted(&self, text: &GString) {
        self.with_diag_mut(|d| {
            d.chat_submitted_calls += 1;
            if d.chat_log.len() >= 8 {
                d.chat_log.remove(0);
            }
            d.chat_log.push(text.clone());
        });
    }

    fn diag_bump_options_changed(&self) -> (i64, i64, i64, i64) {
        self.with_diag_mut(|d| {
            d.options_changed_calls += 1;
            (
                d.options.axis.as_u8() as i64,
                d.options.function.as_u8() as i64,
                d.options.turns.as_u8() as i64,
                d.options.time.as_u8() as i64,
            )
        })
    }

    /// Contract 1 dev-only probe: reports whether live setup widgets are bound on this node.
    #[allow(dead_code)]
    pub(crate) fn is_live_mounted(&self) -> bool {
        self.has_bound_live_nodes()
    }

    /// Contract 1 dev-only probe: exports the live setup state dictionary directly from `self`.
    #[allow(dead_code)]
    pub(crate) fn diag_snapshot_dict(&self) -> VarDictionary {
        if let Some((backend, _)) = self.live_root_handles() {
            return self.snapshot_dict_with_backend(&backend.borrow());
        }
        VarDictionary::new()
    }

    /// Contract 1 dev-only probe: creates a standalone local room directly on `backend.client`.
    #[allow(dead_code)]
    pub(crate) fn diag_create_local_room(&mut self, server_port: u16) {
        if let (Some((backend, _)), Some(cfg)) =
            (self.live_root_handles(), self.live_root_player_config())
        {
            self.create_local_room_with_handles(server_port, &backend, &cfg);
        }
    }

    /// Contract 1 dev-only probe: injects a chat message directly onto `GraphwarSetupControl`.
    #[allow(dead_code)]
    pub(crate) fn diag_push_chat_message(&mut self, connection_id: u32, text: String) {
        if let Some((_, loader)) = self.live_root_handles() {
            self.push_chat_message_live(connection_id, text, &loader);
        }
    }

    /// Contract 1 dev-only probe: toggles the chat popup and button icon directly on `GraphwarSetupControl`.
    #[allow(dead_code)]
    pub(crate) fn diag_toggle_chat(&mut self, slot: setup::ChatButtonSlot) {
        if let Some((_, loader)) = self.live_root_handles() {
            self.on_chat_button_pressed_live(slot, &loader);
        }
    }

    /// Contract 1 dev-only probe: requests a room lock toggle when the local client is leader.
    #[allow(dead_code)]
    pub(crate) fn diag_toggle_lock(&mut self) {
        if let Some((backend, _)) = self.live_root_handles() {
            let is_leader = backend
                .borrow()
                .client
                .as_ref()
                .is_some_and(GraphwarSetupControl::is_leader_local);
            if is_leader {
                backend.borrow_mut().request_lock_change();
            }
        }
    }
}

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
        self.with_diag(|d| d.wired)
    }

    /// 没找到 / 没连上的节点名（`|` 分隔）。
    #[func]
    fn missing_nodes(&self) -> GString {
        self.with_diag(|d| GString::from(join_text(&d.missing.borrow()).as_str()))
    }

    /// 标题字符串（`force_title_update` 的产物）。
    #[func]
    fn title_text(&self) -> GString {
        self.with_diag(|d| d.title.clone())
    }

    /// 房间名（`on_text_change` 收到的最新文本）。
    #[func]
    fn room_name(&self) -> GString {
        self.with_diag(|d| d.room_name.clone())
    }

    /// 聊天记录（`|` 分隔）。
    #[func]
    fn chat_log(&self) -> GString {
        self.with_diag(|d| {
            let messages: Vec<_> = d.chat_log.iter().map(ToString::to_string).collect();
            GString::from(join_text(&messages).as_str())
        })
    }

    /// 轴模式循环到下一档（**推断**的点击循环；原版没给这个按钮连 `pressed`）。
    #[func]
    fn cycle_axis_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.axis = d.options.axis.next());
        self.after_options_changed()
    }

    /// 函数模式切换另一档。
    #[func]
    fn cycle_function_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.function = d.options.function.next());
        self.after_options_changed()
    }

    /// 回合模式切换另一档。
    #[func]
    fn cycle_turns_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.turns = d.options.turns.next());
        self.after_options_changed()
    }

    /// 回合时限循环到下一档（六档循环；原版观测到按 1 次 → `01:59`、按 2 次 → `02:59`）。
    #[func]
    fn cycle_time_mode(&mut self) -> i64 {
        self.with_diag_mut(|d| d.options.time = d.options.time.next());
        self.after_options_changed()
    }

    /// 轴模式判别值。
    #[func]
    fn axis_mode(&self) -> i64 {
        self.with_diag(|d| d.options.axis.as_u8() as i64)
    }

    /// 函数模式判别值。
    #[func]
    fn function_mode(&self) -> i64 {
        self.with_diag(|d| d.options.function.as_u8() as i64)
    }

    /// 回合模式判别值。
    #[func]
    fn turns_mode(&self) -> i64 {
        self.with_diag(|d| d.options.turns.as_u8() as i64)
    }

    /// 回合时限判别值。
    #[func]
    fn time_mode(&self) -> i64 {
        self.with_diag(|d| d.options.time.as_u8() as i64)
    }

    /// 四格的线上名字（`|` 分隔，顺序 axis / function / turn / time）。
    #[func]
    fn options_names(&self) -> GString {
        self.with_diag(|d| GString::from(d.options.names().join("|").as_str()))
    }

    /// 四格的图标路径（`|` 分隔，同样四格顺序）。
    #[func]
    fn options_icons(&self) -> GString {
        self.with_diag(|d| GString::from(d.options.icons().join("|").as_str()))
    }

    /// 回合时限的计时器标签（`02:59` 等）；无限档返回 `"inf"`（原版显示什么**未知**）。
    #[func]
    fn timer_label(&self) -> GString {
        self.with_diag(|d| match d.options.timer_label() {
            Some(label) => GString::from(label.as_str()),
            None => GString::from("inf"),
        })
    }

    /// 这一屏显示不显示倒计时。
    #[func]
    fn has_turn_clock(&self) -> bool {
        self.with_diag(|d| d.options.has_turn_clock())
    }

    /// 加一个人类玩家，返回新的条目数。
    #[func]
    fn add_human(&mut self, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        self.with_diag_mut(|d| {
            d.entries.push(PlayerEntry::human(name.to_string(), team, soldiers));
            d.entries.len() as i64
        })
    }

    /// 加一个 Bot（难度档 `0..=5`），返回新的条目数。
    #[func]
    fn add_bot(&mut self, level: i64, name: GString, team: i64, soldiers: i64) -> i64 {
        let team = team_of(team);
        let soldiers = soldiers.clamp(0, setup::MAX_SOLDIERS_PER_PLAYER as i64) as u8;
        let level = level.clamp(0, 5) as u8;
        self.with_diag_mut(|d| {
            d.entries
                .push(PlayerEntry::bot(level, name.to_string(), team, soldiers));
            d.entries.len() as i64
        })
    }

    /// `AddSoldierButton`：给第 `index` 行加一个士兵（饱和在 5）。
    #[func]
    fn add_soldier(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.add_soldier(),
            None => false,
        })
    }

    /// `RemoveSoldierButton`：给第 `index` 行减一个士兵（饱和在 0）。
    #[func]
    fn remove_soldier(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => entry.remove_soldier(),
            None => false,
        })
    }

    /// `ChangeTeamButton`：第 `index` 行换队。
    #[func]
    fn change_team(&mut self, index: i64) -> bool {
        self.with_diag_mut(|d| match d.entries.get_mut(index.max(0) as usize) {
            Some(entry) => {
                entry.change_team();
                true
            }
            None => false,
        })
    }

    /// 现在有几行玩家。
    #[func]
    fn entry_count(&self) -> i64 {
        self.with_diag(|d| d.entries.len() as i64)
    }

    /// 每行 `name:team:soldiers[:botN]`，`|` 分隔。
    #[func]
    fn entries_text(&self) -> GString {
        self.with_diag(|d| {
            let rows: Vec<String> = d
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
        })
    }

    /// ` Start `：有对手 → 发 `start_requested` 并返回 `true`；没对手 → **纯静默**，返回 `false`。
    ///
    /// 判据是 [`setup::start_action`]（`can_start` = 两队都有人），原版观测：
    /// 不加 Bot 直接 Start 是**静默无操作**（`docs/16` §2.1.5）。
    #[func]
    fn start(&mut self) -> bool {
        let action = self.with_diag(|d| setup::start_action(&d.entries));
        match action {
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
        self.with_diag(|d| d.ready_calls)
    }

    /// `on_text_change` 被调到几次。
    #[func]
    fn text_change_count(&self) -> i64 {
        self.with_diag(|d| d.text_change_calls)
    }

    /// `on_visibility_change` 被调到几次。
    #[func]
    fn visibility_change_count(&self) -> i64 {
        self.with_diag(|d| d.visibility_change_calls)
    }

    /// `on_chat_submitted` 被调到几次。
    #[func]
    fn chat_submitted_count(&self) -> i64 {
        self.with_diag(|d| d.chat_submitted_calls)
    }

    /// `force_title_update` 被调到几次。
    #[func]
    fn title_update_count(&self) -> i64 {
        self.with_diag(|d| d.title_update_calls)
    }

    /// `options_changed` 发了几次。
    #[func]
    fn options_changed_count(&self) -> i64 {
        self.with_diag(|d| d.options_changed_calls)
    }
}
