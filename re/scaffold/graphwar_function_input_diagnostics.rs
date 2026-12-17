// 开发版 Godot 自测接口。通过 include! 与节点共用模块，诊断状态存于侧挂表不占节点布局。
use crate::_scaffold::api::join_text;
use crate::graphwar_team_manager::GraphwarTeam;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

#[derive(Default)]
struct InputDiagnostics {
    expression: GString,
    native_capture: Rc<RefCell<Vec<String>>>,
    fire_callables: Vec<Callable>,
    callable_capture: Rc<RefCell<Vec<String>>>,
    ready_calls: i64,
    process_calls: i64,
    text_change_calls: i64,
    submit_calls: i64,
    size_changed_calls: i64,
    force_update_calls: i64,
    gui_input_calls: i64,
    insert_count: i64,
    expression_emits: i64,
    submit_emits: i64,
    emit_errors: Vec<String>,
    connect_errors: Vec<String>,
    wired: i64,
}

thread_local! {
    static INPUT_DIAGNOSTICS: RefCell<HashMap<usize, InputDiagnostics>> =
        RefCell::new(HashMap::new());
}

fn reset_input_diagnostics(key: usize) {
    let _ = INPUT_DIAGNOSTICS.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

impl Drop for GraphwarFunctionInput {
    fn drop(&mut self) {
        reset_input_diagnostics(self.base.obj_sys() as usize);
    }
}

impl GraphwarFunctionInput {
    fn diag_key(&self) -> usize {
        self.base.obj_sys() as usize
    }

    fn with_diag<R>(&self, f: impl FnOnce(&InputDiagnostics) -> R) -> R {
        let key = self.diag_key();
        INPUT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn with_diag_mut<R>(&self, f: impl FnOnce(&mut InputDiagnostics) -> R) -> R {
        let key = self.diag_key();
        INPUT_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn diag_inc_wired(&self) {
        self.with_diag_mut(|d| d.wired += 1);
    }

    fn diag_push_connect_error(&self, entry: String) {
        self.with_diag_mut(|d| d.connect_errors.push(entry));
    }

    fn diag_inc_text_change(&self) {
        self.with_diag_mut(|d| d.text_change_calls += 1);
    }

    fn diag_inc_size_changed(&self) {
        self.with_diag_mut(|d| d.size_changed_calls += 1);
    }

    fn diag_inc_ready(&self) {
        self.with_diag_mut(|d| d.ready_calls += 1);
    }

    fn diag_inc_process(&self) {
        self.with_diag_mut(|d| d.process_calls += 1);
    }

    fn diag_inc_gui_input(&self) {
        self.with_diag_mut(|d| d.gui_input_calls += 1);
    }

    fn diag_inc_insert(&self) {
        self.with_diag_mut(|d| d.insert_count += 1);
    }

    fn observe_submit(&mut self, text: GString) {
        let callables = self.with_diag_mut(|d| {
            d.submit_calls += 1;
            d.fire_callables.clone()
        });
        let arg = text.to_variant();
        for callable in &callables {
            callable.call(std::slice::from_ref(&arg));
        }
        self.with_diag_mut(|d| d.submit_emits += 1);
        let err = self.base_mut().emit_signal("function_submitted", &[arg]);
        if err != godot::global::Error::OK {
            self.with_diag_mut(|d| {
                d.emit_errors.push(format!("function_submitted: {err:?}"));
            });
        }
    }

    fn observe_update(&mut self, raw: &str) {
        let stripped = GString::from(finput::strip_spaces(raw).as_str());
        let changed = self.with_diag_mut(|d| {
            d.force_update_calls += 1;
            if d.expression != stripped {
                d.expression = stripped.clone();
                d.expression_emits += 1;
                true
            } else {
                false
            }
        });
        if changed {
            let err = self
                .base_mut()
                .emit_signal("expression_changed", &[stripped.to_variant()]);
            if err != godot::global::Error::OK {
                self.with_diag_mut(|d| {
                    d.emit_errors.push(format!("expression_changed: {err:?}"));
                });
            }
        }
    }

    /// live_fire_expression 已经独占了根节点，沿用这一份借用。
    pub(crate) fn set_text_from_root(&mut self, root: &GraphwarRootNode, text: GString) {
        self.base_mut().set_text(&text);
        self.move_caret_end();
        let raw = self.base().get_text().to_string();
        finput::FunctionInputHost::on_update_callback(self, &raw);
        self.cache_controls();
        self.refresh_offset(root);
        self.update_sizes();
        self.observe_update(&raw);
    }

    /// 编程式更新输入框文本并同步光标、表达式缓存与自适应字号。
    pub fn set_text_and_sync(&mut self, text: GString, move_end: bool) {
        if self.base().get_text() != text {
            self.base_mut().set_text(&text);
        }
        if move_end {
            self.move_caret_end();
        }
        self.force_update_cb();
    }

    /// 按原版 `format_offset_label` 公式刷新缓存的 `OffsetLabel`（可指定表达式文本，供回放同步用）。
    pub fn sync_offset_label_for_expr(
        &mut self,
        expr: GString,
        pos_x: f64,
        pos_y: f64,
        team: i64,
        function_mode: i64,
        has_shooter: bool,
    ) -> GString {
        let mode = if function_mode == 1 {
            FunctionMode::DiffEqFunction
        } else {
            FunctionMode::NormalFunction
        };
        let pos = if has_shooter {
            Some([pos_x, pos_y, 0.0].into())
        } else {
            None
        };
        let team_opt = if !has_shooter {
            None
        } else if team == 1 {
            Some(GraphwarTeam::Team2)
        } else {
            Some(GraphwarTeam::Team1)
        };
        let formatted = finput::format_offset_label(&expr.to_string(), pos, team_opt, mode);
        let out = GString::from(formatted.as_str());
        self.cache_controls();
        if let Some(label) = self.offset_label.as_mut() {
            label.set_text(&out);
        }
        out
    }
}

#[godot_api(secondary)]
impl GraphwarFunctionInput {
    /// 按原版公式刷新缓存的 `OffsetLabel`（使用当前输入框文本）。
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
        self.with_diag(|d| d.expression.clone())
    }

    /// **机制 3 的替代方案**：登记一个 `Callable`，返回现在有几个。
    #[func]
    fn subscribe(&mut self, cb: Callable) -> i64 {
        self.with_diag_mut(|d| {
            if cb.is_valid() {
                d.fire_callables.push(cb);
            }
            d.fire_callables.len() as i64
        })
    }

    /// **机制 3 的原版形态**：设那个**单个** dyn 回调（原版 `[+0x68]` 就只有一个）。
    #[func]
    fn subscribe_native_probe(&mut self) -> bool {
        let capture = self.with_diag(|d| d.native_capture.clone());
        self.set_button_callback(Box::new(move |text: &str| {
            capture.borrow_mut().push(text.to_owned());
        }));
        self.button_callback.is_some()
    }

    /// `_ready` 成功连接的信号数，包括根窗口的 `size_changed` 和自身的两条文本信号。
    #[func]
    fn wired_count(&self) -> i64 {
        self.with_diag(|d| d.wired)
    }

    /// `_ready` 里连不上的信号（`信号名: 错误码`，`|` 分隔）。
    ///
    /// 非空就是"原版那条 connect 在本机 Godot 上连不上"的证据。
    #[func]
    fn connect_errors(&self) -> GString {
        self.with_diag(|d| GString::from(join_text(&d.connect_errors).as_str()))
    }

    /// 引擎对该节点派发 `gui_input` 的次数。
    #[func]
    fn gui_input_call_count(&self) -> i64 {
        self.with_diag(|d| d.gui_input_calls)
    }

    /// `on_text_change` 被调到几次。
    #[func]
    fn text_change_count(&self) -> i64 {
        self.with_diag(|d| d.text_change_calls)
    }

    /// `on_text_submitted` 被调到几次。
    #[func]
    fn submit_count(&self) -> i64 {
        self.with_diag(|d| d.submit_calls)
    }

    /// `on_size_changed` 被调到几次。
    #[func]
    fn size_changed_count(&self) -> i64 {
        self.with_diag(|d| d.size_changed_calls)
    }

    /// `_ready` 被调到几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.with_diag(|d| d.ready_calls)
    }

    /// `_process` 被调到几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.with_diag(|d| d.process_calls)
    }

    /// `force_update_cb` 被调到几次。
    #[func]
    fn force_update_count(&self) -> i64 {
        self.with_diag(|d| d.force_update_calls)
    }

    /// 往 `LineEdit` 里插过几次字（`FN_INSERT_TEXT` 的落点）。
    #[func]
    fn insert_count(&self) -> i64 {
        self.with_diag(|d| d.insert_count)
    }

    /// `expression_changed` 发了几次。
    #[func]
    fn expression_emit_count(&self) -> i64 {
        self.with_diag(|d| d.expression_emits)
    }

    /// `function_submitted` 发了几次。
    #[func]
    fn submit_emit_count(&self) -> i64 {
        self.with_diag(|d| d.submit_emits)
    }

    /// 那个单 dyn 回调收到过的文本（`|` 分隔）。
    #[func]
    fn fire_captured(&self) -> GString {
        let capture = self.with_diag(|d| d.native_capture.clone());
        let text = join_text(&capture.borrow());
        GString::from(text.as_str())
    }

    /// `Callable` 收到过的文本（`|` 分隔）。
    #[func]
    fn callable_captured(&self) -> GString {
        let capture = self.with_diag(|d| d.callable_capture.clone());
        let text = join_text(&capture.borrow());
        GString::from(text.as_str())
    }

    /// emit 失败的记录（`|` 分隔；空 = 一次都没失败）。
    #[func]
    fn emit_errors(&self) -> GString {
        self.with_diag(|d| GString::from(join_text(&d.emit_errors).as_str()))
    }

    #[func(rename = sync_fx_button)]
    fn inspect_sync_fx_button(&mut self, function_mode: i64) -> bool {
        self.cache_controls();
        let Some(root) = self.root_node() else { return false };
        let mode = if function_mode == 1 { FunctionMode::DiffEqFunction } else { FunctionMode::NormalFunction };
        let root = root.bind();
        self.sync_fx_button(mode, &root)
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
