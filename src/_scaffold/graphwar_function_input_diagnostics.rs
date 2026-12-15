// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
#[godot_api(secondary)]
impl GraphwarFunctionInput {
    /// 按原版公式刷新同级 `OffsetLabel`（使用当前输入框文本）。
    #[func]
    pub fn sync_offset_label(
        &mut self,
        pos_x: f64,
        pos_y: f64,
        team: i64,
        function_mode: i64,
        has_shooter: bool,
    ) -> GString {
        let expr = self.base().get_text();
        self.sync_offset_label_for_expr(expr, pos_x, pos_y, team, function_mode, has_shooter)
    }

    /// 最近一次去空格之后的表达式。
    #[func]
    fn expression(&self) -> GString {
        self.expression.clone()
    }

    /// **机制 3 的替代方案**：登记一个 `Callable`，返回现在有几个。
    #[func]
    fn subscribe(&mut self, cb: Callable) -> i64 {
        if cb.is_valid() {
            self.fire_callables.push(cb);
        }
        self.fire_callables.len() as i64
    }

    /// **机制 3 的原版形态**：设那个**单个** dyn 回调（原版 `[+0x68]` 就只有一个）。
    #[func]
    fn subscribe_native_probe(&mut self) -> bool {
        let capture = self.native_capture.clone();
        self.fire_native = Some(Box::new(move |text: &str| {
            capture.borrow_mut().push(text.to_owned());
        }));
        self.fire_native.is_some()
    }

    /// `_ready` 成功连接的信号数，包括根窗口的 `size_changed` 和自身的两条文本信号。
    #[func]
    fn wired_count(&self) -> i64 {
        self.wired
    }

    /// `_ready` 里连不上的信号（`信号名: 错误码`，`|` 分隔）。
    ///
    /// 非空就是"原版那条 connect 在本机 Godot 上连不上"的证据。
    #[func]
    fn connect_errors(&self) -> GString {
        GString::from(join_text(&self.connect_errors).as_str())
    }

    /// 引擎对该节点派发 `gui_input` 的次数。
    #[func]
    fn gui_input_call_count(&self) -> i64 {
        self.gui_input_calls
    }

    /// `on_text_change` 被调到几次。
    #[func]
    fn text_change_count(&self) -> i64 {
        self.text_change_calls
    }

    /// `on_text_submitted` 被调到几次。
    #[func]
    fn submit_count(&self) -> i64 {
        self.submit_calls
    }

    /// `on_size_changed` 被调到几次。
    #[func]
    fn size_changed_count(&self) -> i64 {
        self.size_changed_calls
    }

    /// `_ready` 被调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// `_process` 被调到几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `force_update_cb` 被调到几次。
    #[func]
    fn force_update_count(&self) -> i64 {
        self.force_update_calls
    }

    /// 往 `LineEdit` 里插过几次字（`FN_INSERT_TEXT` 的落点）。
    #[func]
    fn insert_count(&self) -> i64 {
        self.insert_count
    }

    /// `expression_changed` 发了几次。
    #[func]
    fn expression_emit_count(&self) -> i64 {
        self.expression_emits
    }

    /// `function_submitted` 发了几次。
    #[func]
    fn submit_emit_count(&self) -> i64 {
        self.submit_emits
    }

    /// 那个单 dyn 回调收到过的文本（`|` 分隔）。
    #[func]
    fn fire_captured(&self) -> GString {
        GString::from(join_text(&self.native_capture.borrow()).as_str())
    }

    /// `Callable` 收到过的文本（`|` 分隔）。
    #[func]
    fn callable_captured(&self) -> GString {
        GString::from(join_text(&self.callable_capture.borrow()).as_str())
    }

    /// emit 失败的记录（`|` 分隔；空 = 一次都没失败）。
    #[func]
    fn emit_errors(&self) -> GString {
        GString::from(join_text(&self.emit_errors).as_str())
    }

    #[func(rename = sync_fx_button)]
    fn inspect_sync_fx_button(&mut self, function_mode: i64) -> bool {
        self.sync_fx_button(function_mode)
    }

    #[func(rename = move_caret_end)]
    fn inspect_move_caret_end(&mut self) {
        self.move_caret_end()
    }

    #[func(rename = set_text_and_sync)]
    fn inspect_set_text_and_sync(&mut self, text: GString, move_end: bool) {
        self.set_text_and_sync(text, move_end)
    }

    #[func(rename = sync_offset_label_for_expr)]
    fn inspect_sync_offset_label_for_expr(
        &mut self,
        expr: GString,
        pos_x: f64,
        pos_y: f64,
        team: i64,
        function_mode: i64,
        has_shooter: bool,
    ) -> GString {
        self.sync_offset_label_for_expr(expr, pos_x, pos_y, team, function_mode, has_shooter)
    }
}
