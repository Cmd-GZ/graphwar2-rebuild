// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::_scaffold::api::join_text;

use std::cell::RefCell;
use std::rc::Rc;

const DISPATCH_LOG_LIMIT: usize = 32;

#[derive(Default)]
struct ButtonDiagnostics {
    native_capture: Rc<RefCell<Vec<String>>>,
    callables: Vec<Callable>,
    callable_capture: Vec<String>,
    dispatch_log: Vec<String>,
    ready_calls: i64,
    process_calls: i64,
    pressed_calls: i64,
    button_down_calls: i64,
    button_up_calls: i64,
    long_press_emits: i64,
    input_selected_emits: i64,
}

impl ButtonDiagnostics {
    fn dispatch(&mut self, text: &GString) {
        if self.dispatch_log.len() >= DISPATCH_LOG_LIMIT {
            self.dispatch_log.remove(0);
        }
        self.dispatch_log.push(text.to_string());
        let arg = text.to_variant();
        for callable in &self.callables {
            if self.callable_capture.len() >= DISPATCH_LOG_LIMIT {
                self.callable_capture.remove(0);
            }
            self.callable_capture.push(text.to_string());
            callable.call(std::slice::from_ref(&arg));
        }
    }
}

fn panic_text(payload: &(dyn std::any::Any + Send)) -> String {
    if let Some(s) = payload.downcast_ref::<&'static str>() {
        (*s).to_owned()
    } else if let Some(s) = payload.downcast_ref::<String>() {
        s.clone()
    } else {
        "<non-string panic payload>".to_owned()
    }
}

#[godot_api(secondary)]
impl GraphwarButton {
    /// **机制 3 的替代方案**：把 GDScript 的 `Callable` 注册进来，返回新的订阅者个数。
    ///
    /// 原版的表装的是 `Box<dyn FnMut(&str)>`；`Variant` 的类型表里**没有**这一项
    /// （见 `docs/16-client.md` §35.4），所以 GDScript 只能给 `Callable`。
    #[func]
    fn subscribe(&mut self, cb: Callable) -> i64 {
        if cb.is_valid() {
            self.diagnostics.callables.push(cb);
        }
        (self.subscribers.len() + self.diagnostics.callables.len()) as i64
    }

    /// **机制 3 的原版形态**：在 Rust 侧往 `Vec<Box<dyn FnMut(&str)>>` 里 push 一个探针闭包。
    ///
    /// 闭包捕获的是 [`ButtonDiagnostics::native_capture`]（`Rc<RefCell<Vec<String>>>`），
    /// **不是** `self` —— 见文件头 §坑 3。
    #[func]
    fn subscribe_native_probe(&mut self) -> i64 {
        let capture = self.diagnostics.native_capture.clone();
        self.subscribers.push(Box::new(move |text: &str| {
            capture.borrow_mut().push(text.to_owned());
        }));
        (self.subscribers.len() + self.diagnostics.callables.len()) as i64
    }

    /// 清空两张表（`Vec<Box<dyn FnMut>>` 与 `Vec<Callable>`）。
    #[func]
    fn unsubscribe_all(&mut self) {
        self.subscribers.clear();
        self.diagnostics.callables.clear();
    }

    /// `pressed` 被调用过几次。
    #[func]
    fn pressed_call_count(&self) -> i64 {
        self.diagnostics.pressed_calls
    }

    /// `button_down` 被调用过几次。
    #[func]
    fn button_down_call_count(&self) -> i64 {
        self.diagnostics.button_down_calls
    }

    /// `button_up` 被调用过几次。
    #[func]
    fn button_up_call_count(&self) -> i64 {
        self.diagnostics.button_up_calls
    }

    /// `_ready` 被调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.diagnostics.ready_calls
    }

    /// `_process` 被调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.diagnostics.process_calls
    }

    /// `long_press_finished` 发了几次（**我们发**的次数，不是别人收到的次数）。
    #[func]
    fn long_press_emit_count(&self) -> i64 {
        self.diagnostics.long_press_emits
    }

    /// `input_selected` 发了几次。
    #[func]
    fn input_selected_emit_count(&self) -> i64 {
        self.diagnostics.input_selected_emits
    }

    /// `Vec<Box<dyn FnMut(&str)>>` 里有几个（原版 `[self+0x48]` 那个长度）。
    #[func]
    fn subscriber_count(&self) -> i64 {
        self.subscribers.len() as i64
    }

    /// `Vec<Callable>` 里有几个。
    #[func]
    fn callable_count(&self) -> i64 {
        self.diagnostics.callables.len() as i64
    }

    /// 探针闭包收到过的文本（`|` 分隔）—— **非空就证明 `Box<dyn FnMut(&str)>` 真的被调到了**。
    #[func]
    fn native_captured(&self) -> GString {
        GString::from(join_text(&self.diagnostics.native_capture.borrow()).as_str())
    }

    /// GDScript 的 `Callable` 收到过的文本（`|` 分隔）。
    #[func]
    fn callable_captured(&self) -> GString {
        GString::from(join_text(&self.diagnostics.callable_capture).as_str())
    }

    /// 派发流水（`|` 分隔，最多 [`DISPATCH_LOG_LIMIT`] 条）。
    #[func]
    fn dispatch_log(&self) -> GString {
        GString::from(join_text(&self.diagnostics.dispatch_log).as_str())
    }

    /// 状态机现在认为"按着"吗（`cmp dword [r+0x68],0x3b9aca00` 的否定）。
    #[func]
    fn press_stamp_is_pressed(&self) -> bool {
        self.pressed_at.is_some()
    }

    /// 只观测 +0x00 的 ColorRect。句柄释放后不再访问它。
    #[func]
    fn animation_rect_linked(&self) -> bool {
        self.animation_rect.as_ref().is_some_and(Gd::is_instance_valid)
    }

    /// **把"闭包捕获 `Gd<Self>` 会怎样"抓成返回值**（§坑 3）。
    ///
    /// 这里**故意**在 `#[func](&mut self)` 里对同一个实例再要一次 `bind_mut()`；
    /// gdext 的 balanced safeguard 会 panic。`catch_unwind` 把它接住，于是
    /// 验收脚本能拿到一条字符串证据，而不是让整个 headless 进程卡死。
    ///
    /// 返回 `"no panic: …"` 或 `"panic: …"`。
    #[func]
    fn reentrancy_probe(&mut self) -> GString {
        let mut myself = self.to_gd();
        let caught = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || {
            let _second = myself.bind_mut();
        }));
        match caught {
            Ok(()) => GString::from("no panic: second bind_mut() succeeded"),
            Err(payload) => {
                let text = panic_text(payload.as_ref());
                GString::from(format!("panic: {text}").as_str())
            }
        }
    }

    #[func(rename = animation_linked)]
    fn inspect_animation_linked(&self) -> bool {
        self.long_press_animation.as_ref().is_some_and(Gd::is_instance_valid)
    }
}
