//! Mathematical function input control (`GraphwarFunctionInput`), extending Godot's
//! `LineEdit` with token-aware caret movement and deletion, dead-key and superscript
//! folding, adaptive font sizing, and turn-based editing state synchronization.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_function_input::*;

/// GDExtension class name registered for the function input control.
pub const CLASS: &str = "GraphwarFunctionInput";

/// Signal-to-handler pairs wired during `ready`: root `Window::size_changed` and
/// self `LineEdit::text_changed` / `LineEdit::text_submitted`.
pub const SIGNAL_WIRING: [(&str, &str); 3] = [
    ("size_changed", "on_size_changed"),
    ("text_changed", "on_text_change"),
    ("text_submitted", "on_text_submitted"),
];

/// Returns the registered handler method name for `signal`.
pub fn handler_for_signal(signal: &str) -> Option<&'static str> {
    SIGNAL_WIRING
        .iter()
        .find(|(s, _)| *s == signal)
        .map(|(_, h)| *h)
}

/// Returns the signal name connected to `handler`.
pub fn signal_for_handler(handler: &str) -> Option<&'static str> {
    SIGNAL_WIRING
        .iter()
        .find(|(_, h)| *h == handler)
        .map(|(s, _)| *s)
}

/// Computes the adaptive font size from the UTF-8 byte length of `text`, the input
/// control width, and the viewport width.
pub fn update_sizes(text: &str, input_width: f32, viewport_width: f32) -> i32 {
    let byte_len = text.len();
    let mut font_size = (viewport_width as i32) / FONT_SIZE_VIEWPORT_DIVISOR;
    let estimated_width =
        (byte_len as i32).wrapping_mul(font_size) as f32 * FONT_SIZE_CHAR_WIDTH_FACTOR;
    if estimated_width > input_width {
        font_size = (input_width / (byte_len as f32 * FONT_SIZE_CHAR_WIDTH_FACTOR)) as i32;
    }
    font_size
}

/// Removes all ASCII space characters from `text`, leaving all other characters
/// untouched (lowercase folding and `pi` substitution happen in `MathFunction::new`).
pub fn strip_spaces(text: &str) -> String {
    text.replace(STRIPPED_CHAR, "")
}

/// Character stripped during expression offset evaluation.
pub const STRIPPED_CHAR: char = ' ';

/// Primary 28-entry Latin circumflex and superscript jump-table subset, sorted by code point.
pub const COMPOSED_FOLDS: &[(char, char)] = CIRCUMFLEX_SUPERSCRIPT_FOLDS.split_at(28).0;

/// Looks up `c` in the primary 28-entry composed character fold table.
pub fn fold_composed(c: char) -> Option<char> {
    COMPOSED_FOLDS
        .iter()
        .find(|(from, _)| *from == c)
        .map(|(_, to)| *to)
}

/// Dead-key caret character handled before consulting the superscript fold table.
pub const CARET_CHAR: char = '^';

/// Inclusive Unicode range covered by the primary 28-entry fold jump table.
pub const FOLD_TABLE_RANGE: (char, char) = ('\u{00b2}', '\u{0177}');

/// Base `LineEdit` method queued via `call_deferred` to delete one character before the caret.
pub const BACKSPACE_METHOD: &str = "delete_char_at_caret";

/// Deferred callback method queued after inserting text or switching turns.
pub const REFRESH_METHOD: &str = "force_update_cb";

/// Prefix of [`REFRESH_METHOD`].
pub const REFRESH_PREFIX: &str = "force_update";

/// Builds the sequence of deferred `delete_char_at_caret` calls for deleting `n` characters.
pub fn delete_chars_at_caret_plan(n: usize) -> Vec<&'static str> {
    vec![BACKSPACE_METHOD; n]
}

/// Character-indexed text and caret buffer modeling `LineEdit` token editing operations.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Buffer {
    chars: Vec<char>,
    caret: usize,
}

impl Buffer {
    /// Creates a buffer with the caret positioned at column `0`.
    pub fn new(text: &str) -> Self {
        Self {
            chars: text.chars().collect(),
            caret: 0,
        }
    }

    /// Creates a buffer with the caret positioned at the end of `text`.
    pub fn with_caret_at_end(text: &str) -> Self {
        let chars: Vec<char> = text.chars().collect();
        let caret = chars.len();
        Self { chars, caret }
    }

    /// Returns the buffer contents as a `String`.
    pub fn text(&self) -> String {
        self.chars.iter().collect()
    }

    /// Returns the caret position as a character index.
    pub fn caret(&self) -> usize {
        self.caret
    }

    /// Returns the number of characters in the buffer.
    pub fn len(&self) -> usize {
        self.chars.len()
    }

    /// Returns whether the buffer contains no characters.
    pub fn is_empty(&self) -> bool {
        self.chars.is_empty()
    }

    /// Moves the caret to the end of the buffer.
    pub fn move_caret_end(&mut self) {
        self.caret = self.chars.len();
    }

    /// Moves the caret to the start of the buffer.
    pub fn move_caret_home(&mut self) {
        self.caret = 0;
    }

    /// Moves the caret left by `n` characters, clamping at `0`.
    pub fn move_caret_left(&mut self, n: usize) {
        self.caret = self.caret.saturating_sub(n);
    }

    /// Moves the caret right by `n` characters, clamping at the end of the buffer.
    pub fn move_caret_right(&mut self, n: usize) {
        self.caret = (self.caret + n).min(self.chars.len());
    }

    /// Inserts `text` verbatim at the caret and advances the caret past the inserted characters.
    pub fn insert_text_at_caret(&mut self, text: &str) {
        let ins: Vec<char> = text.chars().collect();
        let n = ins.len();
        self.chars.splice(self.caret..self.caret, ins);
        self.caret += n;
    }

    /// Deletes up to `n` characters immediately before the caret and returns the count removed.
    pub fn delete_chars_at_caret(&mut self, n: usize) -> usize {
        let k = n.min(self.caret);
        let start = self.caret - k;
        self.chars.drain(start..self.caret);
        self.caret = start;
        k
    }

    /// Executes a deferred deletion plan produced by [`delete_chars_at_caret_plan`].
    pub fn run_plan(&mut self, plan: &[&'static str]) -> usize {
        assert!(
            plan.iter().all(|m| *m == BACKSPACE_METHOD),
            "deletion plan must only call delete_char_at_caret"
        );
        self.delete_chars_at_caret(plan.len())
    }
}

/// Returns the native button callback command (`"fire"`) paired with the unmodified input text.
pub fn submit_intent(text: &str) -> (&'static str, &str) {
    ("fire", text)
}

/// Token prefixes matched to the left of the caret by `delete_token_at_caret` and `move_caret_left`,
/// ordered from longest to shortest.
pub const DELETE_TOKEN_TOKENS_AT_CARET: [(usize, &[&str]); 4] = [
    (5, &["sqrt("]),
    (4, &["abs(", "sin(", "cos(", "tan(", "exp(", "sqrt"]),
    (3, &["ln(", "abs", "sin", "cos", "tan", "exp", "sqr"]),
    (2, &["ln", "ab", "si", "co", "ta", "ex", "sq"]),
];

/// Token prefixes and partial suffixes matched to the right of the caret by
/// `delete_token_after_caret` and `move_caret_right`, ordered from longest to shortest.
pub const DELETE_TOKEN_TOKENS_AFTER_CARET: [(usize, &[&str]); 4] = [
    (5, &["sqrt("]),
    (4, &["abs(", "sin(", "cos(", "tan(", "exp(", "sqrt", "qrt("]),
    (
        3,
        &[
            "ln(", "abs", "sin", "cos", "tan", "exp", "qrt", "bs(", "in(", "os(", "an(", "xp(",
            "rt(",
        ],
    ),
    (
        2,
        &["n(", "ln", "bs", "in", "os", "an", "xp", "rt", "s(", "p(", "t("],
    ),
];

#[cfg(not(feature = "gdext-bindings"))]
use FunctionInputCore as GraphwarFunctionInput;

impl GraphwarFunctionInput {
    /// Extracts a character-indexed substring starting at `start`; `count == 0` reads to the end.
    fn substr(text: &str, start: usize, count: usize) -> String {
        let limit = if count == 0 { usize::MAX } else { count };
        text.chars().skip(start).take(limit).collect()
    }
}

/// Computes the number of characters to step or delete to the left of `caret`.
pub fn token_len_at_caret(text: &str, caret: usize) -> usize {
    for (n, tokens) in DELETE_TOKEN_TOKENS_AT_CARET.iter() {
        if caret < *n {
            continue;
        }
        let cand = GraphwarFunctionInput::substr(text, caret - n, *n);
        if tokens.iter().any(|t| *t == cand) {
            return *n;
        }
    }
    1
}

/// Computes the number of characters to step or delete to the right of `caret`.
///
/// The bounds checks compare `caret` against the UTF-8 byte length `text.len()` while
/// candidate slicing counts Unicode scalar values.
pub fn token_len_after_caret(text: &str, caret: usize) -> usize {
    if caret >= text.len() {
        return 0;
    }
    for (n, tokens) in DELETE_TOKEN_TOKENS_AFTER_CARET.iter() {
        if text.len() - caret < *n {
            continue;
        }
        let cand = GraphwarFunctionInput::substr(text, caret, *n);
        if tokens.iter().any(|t| *t == cand) {
            return *n;
        }
    }
    1
}

impl Buffer {
    /// Deletes one function token (or single character) to the left of the caret.
    pub fn delete_token_at_caret(&mut self) -> usize {
        let n = token_len_at_caret(&self.text(), self.caret);
        self.delete_chars_at_caret(n)
    }

    /// Deletes one function token (or single character) to the right of the caret by
    /// advancing the caret by `n` columns and deleting `n` characters backwards.
    pub fn delete_token_after_caret(&mut self) -> usize {
        let n = token_len_after_caret(&self.text(), self.caret);
        if n == 0 {
            return 0;
        }
        self.move_caret_right(n);
        self.delete_chars_at_caret(n)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_input__tests.rs"]
mod tests;

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use godot::classes::{Button, ILineEdit, InputEvent, InputEventKey, Label, LineEdit};
    use godot::prelude::*;

    use crate::graphwar_function_input::{self as finput};
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_team_manager::GraphwarTeamManager;

    /// Godot `LineEdit` subclass handling function entry, token editing, and turn state sync.
    #[repr(C)]
    #[derive(GodotClass)]
    #[class(base = LineEdit)]
    pub struct GraphwarFunctionInput {
        offset_label: Option<Gd<Label>>,
        fx_button: Option<Gd<Button>>,
        active_soldier: Option<u32>,
        last_turn_number: Option<u32>,
        base: Base<LineEdit>,
        update_callback: Option<Box<dyn FnMut(&str)>>,
        button_callback: Option<Box<dyn FnMut(&str)>>,
        last_fx_mode: Option<FunctionMode>,
        #[cfg(not(feature = "player-build"))]
        diagnostics: InputDiagnostics,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        type I = GraphwarFunctionInput;
        let extra = size_of::<Gd<Label>>() - 16;
        assert!(offset_of!(I, offset_label) == 0);
        assert!(offset_of!(I, fx_button) == 0x18 + extra);
        assert!(offset_of!(I, active_soldier) == 0x30 + 2 * extra);
        assert!(offset_of!(I, last_turn_number) == 0x38 + 2 * extra);
        assert!(offset_of!(I, base) == 0x40 + 2 * extra);
        assert!(offset_of!(I, update_callback) == 0x58 + 3 * extra);
        assert!(offset_of!(I, button_callback) == 0x68 + 3 * extra);
        assert!(offset_of!(I, last_fx_mode) == 0x78 + 3 * extra);
        if !cfg!(debug_assertions) {
            assert!(extra == 0);
        }
        if cfg!(feature = "player-build") {
            assert!(size_of::<I>() == 0x80 + 3 * extra);
        }
    };

    impl finput::FunctionInputHost for GraphwarFunctionInput {
        fn connect_root_size_changed(&mut self, handler: &'static str) {
            self.connect_input_signal("size_changed", handler);
        }

        fn connect_self_signal(&mut self, signal: &'static str, handler: &'static str) {
            self.connect_input_signal(signal, handler);
        }

        fn get_text(&self) -> String {
            self.base().get_text().to_string()
        }

        fn set_text(&mut self, text: &str) {
            self.base_mut().set_text(&GString::from(text));
        }

        fn insert_text_at_caret(&mut self, text: &str) {
            self.base_mut().insert_text_at_caret(&GString::from(text));
        }

        fn set_editable(&mut self, editable: bool) {
            self.base_mut().set_editable(editable);
        }

        fn grab_focus(&mut self) {
            self.base_mut().grab_focus();
        }

        fn move_caret_end(&mut self) {
            GraphwarFunctionInput::move_caret_end(self);
        }

        fn accept_event(&mut self) {
            self.base_mut().accept_event();
        }

        fn queue_redraw(&mut self) {
            self.base_mut().queue_redraw();
        }

        fn call_deferred(&mut self, method: &'static str) {
            self.base_mut().call_deferred(method, &[]);
        }

        fn set_font_size_override(&mut self, font_size: i32) {
            self.base_mut()
                .add_theme_font_size_override("font_size", font_size);
        }

        fn set_offset_label_text(&mut self, text: &str) {
            if let Some(label) = self.offset_label.as_mut() {
                label.set_text(&GString::from(text));
            }
        }

        fn set_fx_button_icon_mode(&mut self, mode: FunctionMode) {
            if let Some(root) = self.root_node() {
                self.sync_fx_button(mode, &root.bind());
            }
        }

        fn on_update_callback(&mut self, text: &str) {
            if let Some(update) = self.update_callback.as_mut() {
                update(text);
            }
        }

        fn on_button_callback(&mut self, command: &'static str) {
            if let Some(callback) = self.button_callback.as_mut() {
                callback(command);
            }
        }
    }

    impl GraphwarFunctionInput {
        fn root_node(&self) -> Option<Gd<GraphwarRootNode>> {
            GraphwarNodes::get_node_by_name(self.base().clone().upcast(), "GraphwarRootNode")
        }

        // Lazily looks up `OffsetLabel` and `FxTextureButton` from the root window,
        // recalculating font size once when `OffsetLabel` is first found.
        fn cache_controls(&mut self) {
            if self.offset_label.is_none() {
                self.offset_label = GraphwarNodes::get_node_by_name(
                    self.base().clone().upcast(),
                    finput::OFFSET_LABEL_NODE_NAME,
                );
                self.fx_button = GraphwarNodes::get_node_by_name(
                    self.base().clone().upcast(),
                    finput::FX_BUTTON_NODE_NAME,
                );
                if self.offset_label.is_some() {
                    self.update_sizes();
                }
            }
        }

        // Updates `FxTextureButton`'s icon when the function mode changes.
        fn sync_fx_button(&mut self, mode: FunctionMode, root: &GraphwarRootNode) -> bool {
            let Some(button) = self.fx_button.as_mut() else {
                return false;
            };
            if self.last_fx_mode == Some(mode) {
                return true;
            }
            let texture = root
                .texture_loader()
                .borrow()
                .get_function_mode_texture(mode.as_u8());
            if let Some(texture) = &texture {
                button.set_button_icon(texture);
            }
            self.last_fx_mode = Some(mode);
            texture.is_some()
        }

        fn connect_input_signal(&mut self, signal: &'static str, handler: &'static str) {
            let callable = self.to_gd().callable(handler);
            let err = if signal == "size_changed" {
                let mut root = self
                    .base()
                    .get_tree()
                    .get_root()
                    .expect("GraphwarFunctionInput::ready requires the root Window");
                root.connect(signal, &callable)
            } else {
                self.base_mut().connect(signal, &callable)
            };
            if err == godot::global::Error::OK {
                #[cfg(not(feature = "player-build"))]
                {
                    self.diagnostics.wired += 1;
                }
            } else {
                godot_warn!("GraphwarFunctionInput::ready failed to connect {signal}: {err:?}");
                #[cfg(not(feature = "player-build"))]
                {
                    self.diagnostics
                        .connect_errors
                        .push(format!("{signal}: {err:?}"));
                }
            }
        }
    }


    // Borrows the input exclusively across the eight on-screen keyboard editing actions;
    // deferred calls execute after the mutable `Gd` guard drops.
    impl crate::function_button_manager::FunctionButtonInput for Gd<GraphwarFunctionInput> {
        fn edit(&mut self, operation: crate::function_button_manager::ButtonEdit<'_>) {
            use crate::function_button_manager::ButtonEdit;
            let mut input = self.bind_mut();
            match operation {
                ButtonEdit::Clear => input.clear(),
                ButtonEdit::Insert(text) => input.insert_text_at_caret(text),
                ButtonEdit::DeleteAt => input.delete_token_at_caret(),
                ButtonEdit::DeleteAfter => input.delete_token_after_caret(),
                ButtonEdit::Left => input.move_caret_left(),
                ButtonEdit::Right => input.move_caret_right(),
                ButtonEdit::Home => input.move_caret_home(),
                ButtonEdit::End => input.move_caret_end(),
            }
        }
    }

    impl GraphwarFunctionInput {
        /// Queues a deferred `clear` call on the base `LineEdit`.
        fn clear(&mut self) {
            self.base_mut().call_deferred(finput::CLEAR_METHOD, &[]);
        }

        /// Inserts `text` at the caret and queues a deferred `force_update_cb`.
        fn insert_text_at_caret(&mut self, text: &str) {
            finput::insert_and_refresh(self, text);
        }

        /// Queues `n` deferred `delete_char_at_caret` calls on the base `LineEdit`.
        fn delete_chars_at_caret(&mut self, n: usize) {
            for _ in 0..n {
                self.base_mut().call_deferred(finput::BACKSPACE_METHOD, &[]);
            }
        }

        /// Deletes the function token (or character) immediately before the caret.
        fn delete_token_at_caret(&mut self) {
            let col = self.base().get_caret_column() as usize;
            let n = finput::token_len_at_caret(&self.base().get_text().to_string(), col);
            self.delete_chars_at_caret(n);
        }

        /// Moves the caret one function token (or character) to the right.
        fn move_caret_right(&mut self) {
            let col = self.base().get_caret_column() as usize;
            let n = finput::token_len_after_caret(&self.base().get_text().to_string(), col);
            self.base_mut().set_caret_column((col + n.max(1)) as i32);
        }

        /// Advances the caret past the next token and queues `n` deferred backspace calls.
        fn delete_token_after_caret(&mut self) {
            let col = self.base().get_caret_column() as usize;
            let n = finput::token_len_after_caret(&self.base().get_text().to_string(), col);
            if n != 0 {
                self.base_mut().set_caret_column((col + n) as i32);
                self.delete_chars_at_caret(n);
            }
        }

        /// Moves the caret one function token (or character) to the left.
        fn move_caret_left(&mut self) {
            let col = self.base().get_caret_column() as usize;
            if col != 0 {
                let n = finput::token_len_at_caret(&self.base().get_text().to_string(), col);
                self.base_mut().set_caret_column((col - n) as i32);
            }
        }

        /// Moves the caret to column `0`.
        fn move_caret_home(&mut self) {
            self.base_mut().set_caret_column(0);
        }

        /// Installs or replaces the text-update callback.
        pub fn set_update_callback(&mut self, callback: Box<dyn FnMut(&str)>) {
            self.update_callback = Some(callback);
        }
    }

    #[godot_api]
    impl GraphwarFunctionInput {
        /// Diagnostic signal emitted when the space-stripped expression changes.
        #[cfg(not(feature = "player-build"))]
        #[signal]
        fn expression_changed(expression: GString);

        /// Diagnostic signal emitted with the raw text when the input is submitted.
        #[cfg(not(feature = "player-build"))]
        #[signal]
        fn function_submitted(text: GString);

        /// Handles `LineEdit::text_changed` by running `force_update_cb` on the current text.
        #[func]
        fn on_text_change(&mut self, _text: GString) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.text_change_calls += 1;
            }
            self.force_update_cb();
        }

        /// Handles root `Window::size_changed` by recalculating the adaptive font size.
        #[func]
        pub fn on_size_changed(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.size_changed_calls += 1;
            }
            self.update_sizes();
        }

        /// Installs or replaces the button/submit command callback.
        pub fn set_button_callback(&mut self, callback: Box<dyn FnMut(&str)>) {
            self.button_callback = Some(callback);
        }

        /// Moves the caret to the end of the current text.
        pub fn move_caret_end(&mut self) {
            let end = self.base().get_text().to_string().chars().count() as i32;
            self.base_mut().set_caret_column(end);
        }

        /// Handles `LineEdit::text_submitted` by dispatching `"fire"` and reclaiming focus.
        #[func]
        fn on_text_submitted(&mut self, _text: GString) {
            finput::FunctionInputHost::on_button_callback(self, "fire");
            self.base_mut().grab_focus();
            #[cfg(not(feature = "player-build"))]
            self.observe_submit(_text);
        }

        /// Notifies the update callback with the current text, updates `OffsetLabel`, and
        /// refreshes the adaptive font size.
        #[func]
        fn force_update_cb(&mut self) {
            let text = self.base().get_text().to_string();
            finput::FunctionInputHost::on_update_callback(self, &text);
            self.cache_controls();
            if let Some(root) = self.root_node() {
                self.refresh_offset(&root.bind());
            }
            self.update_sizes();
            #[cfg(not(feature = "player-build"))]
            self.observe_update(&text);
        }

        fn refresh_offset(&mut self, root: &GraphwarRootNode) {
            let text = self.base().get_text().to_string();
            let (Some(_), Some(sid)) = (&self.offset_label, self.active_soldier) else {
                return;
            };
            let backend = root.backend.borrow();
            let Some(client) = backend.client.as_ref() else {
                return;
            };
            let pos = client
                .get_module::<GraphwarPlanePosManager>()
                .borrow()
                .get_position(sid);
            let team = client
                .get_module::<GraphwarTeamManager>()
                .borrow()
                .get_team(sid);
            let mode = client
                .get_module::<GraphwarModeManager>()
                .borrow()
                .function_mode;
            drop(backend);
            let label = finput::format_offset_label(&text, pos, team, mode);
            finput::FunctionInputHost::set_offset_label_text(self, &label);
        }

        /// Computes and applies the `font_size` theme override on this `LineEdit`.
        fn update_sizes(&mut self) {
            let text = self.base().get_text().to_string();
            let input_width = self.base().get_size().x;
            let viewport_width = self.base().get_viewport_rect().size.x;
            let font_size = finput::update_sizes(&text, input_width, viewport_width);
            self.base_mut()
                .add_theme_font_size_override("font_size", font_size);
        }
    }

    #[godot_api]
    impl ILineEdit for GraphwarFunctionInput {
        fn init(base: Base<LineEdit>) -> Self {
            Self {
                base,
                offset_label: None,
                fx_button: None,
                active_soldier: None,
                last_turn_number: None,
                update_callback: None,
                button_callback: None,
                last_fx_mode: None,
                #[cfg(not(feature = "player-build"))]
                diagnostics: InputDiagnostics::default(),
            }
        }

        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.ready_calls += 1;
            }

            self.connect_input_signal("size_changed", "on_size_changed");
            self.update_sizes();
            self.connect_input_signal("text_changed", "on_text_change");
            self.connect_input_signal("text_submitted", "on_text_submitted");
        }

        /// Synchronizes active soldier selection, read-only spectator text, local new-turn focus,
        /// and the function mode icon button each frame.
        fn process(&mut self, _delta: f64) {
            let _probe =
                crate::time_probe::TimeProbe::new("src/graphwar_function_input.rs:519", false);
            #[cfg(not(feature = "player-build"))]
            { self.diagnostics.process_calls += 1; }
            let Some(root) = self.root_node() else {
                return;
            };
            let root = root.bind();
            let backend = &root.backend;
            let (soldier, local, waiting, number, text) = {
                let backend = backend.borrow();
                let Some(client) = backend.client.as_ref() else {
                    return;
                };
                let (soldier, local, waiting, number) = finput::live_input_turn(client);
                let text = if !local || (waiting && self.last_turn_number != Some(number)) {
                    soldier.map(|sid| {
                        client
                            .get_module::<GraphwarFunctionManager>()
                            .borrow()
                            .get_function_text(sid)
                            .unwrap_or_default()
                    })
                } else {
                    None
                };
                (soldier, local, waiting, number, text)
            };
            self.active_soldier = soldier;
            let mut last = self.last_turn_number;
            finput::process_turn(self, &mut last, number, waiting, local, text.as_deref());
            self.last_turn_number = last;
            if self.fx_button.is_none() {
                return;
            }
            let mode = {
                let backend = backend.borrow();
                let Some(client) = backend.client.as_ref() else {
                    return;
                };
                client
                    .get_module::<GraphwarModeManager>()
                    .borrow()
                    .function_mode
            };
            self.sync_fx_button(mode, &root);
        }

        /// Intercepts dead-key carets and 43 composed circumflex/superscript characters,
        /// inserting `^` or `^<ascii>` and accepting the key event.
        fn gui_input(&mut self, event: Gd<InputEvent>) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.gui_input_calls += 1;
            }

            let Ok(key) = event.try_cast::<InputEventKey>() else {
                return;
            };
            if let Some(text) = finput::read_key(
                key.is_pressed(),
                || key.is_echo(),
                || key.get_key_label().ord() as u32,
                || key.get_unicode(),
            ) {
                self.insert_text_at_caret(&text);
                #[cfg(not(feature = "player-build"))]
                {
                    self.diagnostics.insert_count += 1;
                }
                self.base_mut().accept_event();
            }
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/graphwar_function_input_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/graphwar_function_input__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

/// Deferred method name invoked by `GraphwarFunctionInput::clear`.
pub const CLEAR_METHOD: &str = "clear";

/// Returns the deferred clear method name (`"clear"`) invoked on the base `LineEdit`.
pub fn clear() -> &'static str {
    CLEAR_METHOD
}

/// Absolute value threshold above which `OffsetLabel` switches to `{:.1e}` scientific notation.
pub const OFFSET_SCIENTIFIC_THRESHOLD: f64 = 100_000.0;

/// Single-space placeholder displayed in `OffsetLabel` for differential equations or missing state.
pub const OFFSET_EMPTY_TEXT: &str = " ";

/// Scene node name of the vertical offset preview label.
pub const OFFSET_LABEL_NODE_NAME: &str = "OffsetLabel";

/// Scene node name of the function mode icon button.
pub const FX_BUTTON_NODE_NAME: &str = "FxTextureButton";

/// Viewport width divisor used to derive the base font size in [`update_sizes`].
pub const FONT_SIZE_VIEWPORT_DIVISOR: i32 = 30;

/// Estimated character width factor used to shrink overflowing text in [`update_sizes`].
pub const FONT_SIZE_CHAR_WIDTH_FACTOR: f32 = 0.55;

/// Key label code point for the dead-key caret (`'^'`).
pub const KEY_LABEL_CARET: u32 = CARET_CHAR as u32;

/// `GraphwarFunctionInput` does not intercept up/down arrow keys for history navigation.
pub const HAS_ARROW_KEY_HISTORY_NAVIGATION: bool = false;

/// Full 43-entry dead-key circumflex and Unicode superscript folding table.
///
/// Matching characters are formatted as `"^<ascii>"`, inserted at the caret, and accepted.
pub const CIRCUMFLEX_SUPERSCRIPT_FOLDS: [(char, char); 43] = [
    // Table 1 (28 entries)
    ('\u{00b2}', '2'),
    ('\u{00b3}', '3'),
    ('\u{00b7}', '.'),
    ('\u{00b9}', '1'),
    ('\u{00c2}', 'A'),
    ('\u{00ca}', 'E'),
    ('\u{00ce}', 'I'),
    ('\u{00d4}', 'O'),
    ('\u{00db}', 'U'),
    ('\u{00e2}', 'a'),
    ('\u{00ea}', 'e'),
    ('\u{00ee}', 'i'),
    ('\u{00f4}', 'o'),
    ('\u{00fb}', 'u'),
    ('\u{0108}', 'C'),
    ('\u{0109}', 'c'),
    ('\u{011c}', 'G'),
    ('\u{011d}', 'g'),
    ('\u{0124}', 'H'),
    ('\u{0125}', 'h'),
    ('\u{0134}', 'J'),
    ('\u{0135}', 'j'),
    ('\u{015c}', 'S'),
    ('\u{015d}', 's'),
    ('\u{0174}', 'W'),
    ('\u{0175}', 'w'),
    ('\u{0176}', 'Y'),
    ('\u{0177}', 'y'),
    // Table 2 (12 entries)
    ('\u{2070}', '0'),
    ('\u{2074}', '4'),
    ('\u{2075}', '5'),
    ('\u{2076}', '6'),
    ('\u{2077}', '7'),
    ('\u{2078}', '8'),
    ('\u{2079}', '9'),
    ('\u{207a}', '+'),
    ('\u{207b}', '-'),
    ('\u{207c}', '='),
    ('\u{207d}', '('),
    ('\u{207e}', ')'),
    // Direct comparisons (3 entries)
    ('\u{02d9}', '.'),
    ('\u{1e90}', 'Z'),
    ('\u{1e91}', 'z'),
];

/// Looks up `c` in the full 43-entry circumflex and superscript folding table.
pub fn fold_circumflex_or_superscript(c: char) -> Option<char> {
    CIRCUMFLEX_SUPERSCRIPT_FOLDS
        .iter()
        .find(|(from, _)| *from == c)
        .map(|(_, to)| *to)
}

/// Evaluates `gui_input` key interception: ignores releases and key repeats, maps a dead-key
/// caret (`key_label == '^'` with `unicode == 0`) to `"^"`, and folds the 43 composed
/// circumflex/superscript code points to `"^<ascii>"`.
pub fn gui_input_key_action(
    pressed: bool,
    echo: bool,
    key_label: u32,
    unicode: u32,
) -> Option<String> {
    read_key(pressed, || echo, || key_label, || unicode)
}

// Lazily queries key properties in the exact order used by `gui_input`: dead-key `'^'`
// checks `unicode` once and falls through to a second `unicode` read if nonzero.
fn read_key(
    pressed: bool,
    echo: impl FnOnce() -> bool,
    label: impl FnOnce() -> u32,
    mut unicode: impl FnMut() -> u32,
) -> Option<String> {
    if !pressed || echo() {
        return None;
    }
    if label() == KEY_LABEL_CARET && unicode() == 0 {
        return Some("^".to_owned());
    }
    let ch = char::from_u32(unicode())?;
    fold_circumflex_or_superscript(ch).map(|ascii| format!("^{ascii}"))
}

/// Formats the vertical offset string displayed in `OffsetLabel` for the active soldier.
pub fn format_offset_label(
    text: &str,
    pos: Option<crate::graphwar_plane_pos_manager::PosDef>,
    team: Option<crate::graphwar_team_manager::GraphwarTeam>,
    function_mode: crate::graphwar_mode_manager::FunctionMode,
) -> String {
    if function_mode == crate::graphwar_mode_manager::FunctionMode::DiffEqFunction {
        return OFFSET_EMPTY_TEXT.to_owned();
    }
    let (Some(pos), Some(team)) = (pos, team) else {
        return OFFSET_EMPTY_TEXT.to_owned();
    };
    let flip = matches!(team, crate::graphwar_team_manager::GraphwarTeam::Team2);
    let mut offset =
        crate::graphwar_shot_calculator::GraphwarShotCalculator::calculate_function_offset_str(
            text,
            &[pos.pos_x, pos.pos_y],
            flip,
        );
    let cleaned = strip_spaces(&offset);
    if let Ok(v) = cleaned.parse::<f64>() {
        if v.abs() > OFFSET_SCIENTIFIC_THRESHOLD {
            let prefix = if v < 0.0 { " - " } else { " + " };
            offset = format!("{prefix}{:.1e}", v.abs());
        }
    }
    offset.push(' ');
    offset
}

/// Input parameters for [`FunctionInputCore::force_update_cb`].
pub struct FunctionInputForceUpdateContext<'a> {
    pub text: &'a str,
    pub input_width: f32,
    pub viewport_width: f32,
    pub active_soldier: Option<u32>,
    pub pos_mgr: Option<&'a crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>,
    pub teams: Option<&'a crate::graphwar_team_manager::GraphwarTeamManager>,
    pub modes: Option<&'a crate::graphwar_mode_manager::GraphwarModeManager>,
}

/// Manager snapshot passed to [`FunctionInputCore::process`].
pub struct FunctionInputProcessContext<'a> {
    /// Active game state discriminant (`2` = `WaitingForFunctions`).
    pub game_state: u8,
    pub turn_number: u32,
    pub turns: &'a crate::graphwar_turn_manager::GraphwarTurnManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub functions: &'a crate::graphwar_function_manager::GraphwarFunctionManager,
    pub modes: &'a crate::graphwar_mode_manager::GraphwarModeManager,
    pub local_players: &'a [u32],
    pub ai_players: &'a [u32],
}

/// Host abstraction bridging [`FunctionInputCore`] to Godot `LineEdit` or test recorders.
pub trait FunctionInputHost {
    fn connect_root_size_changed(&mut self, handler: &'static str);
    fn connect_self_signal(&mut self, signal: &'static str, handler: &'static str);
    fn get_text(&self) -> String;
    fn set_text(&mut self, text: &str);
    fn insert_text_at_caret(&mut self, text: &str);
    fn set_editable(&mut self, editable: bool);
    fn grab_focus(&mut self);
    fn move_caret_end(&mut self);
    fn accept_event(&mut self);
    fn queue_redraw(&mut self);
    fn call_deferred(&mut self, method: &'static str);
    fn set_font_size_override(&mut self, font_size: i32);
    fn set_offset_label_text(&mut self, text: &str);
    fn set_fx_button_icon_mode(&mut self, mode: crate::graphwar_mode_manager::FunctionMode);
    fn on_update_callback(&mut self, text: &str);
    fn on_button_callback(&mut self, command: &'static str);
}

/// Inserts `text` immediately at the caret and queues a deferred `force_update_cb`.
fn insert_and_refresh(host: &mut dyn FunctionInputHost, text: &str) {
    host.insert_text_at_caret(text);
    host.call_deferred(REFRESH_METHOD);
}

/// Selects the active soldier for the input field: returns the first current-turn soldier
/// owned by a local human player, or falls back to the last owned soldier for spectator view.
fn select_input_soldier(
    turns: &crate::graphwar_turn_manager::GraphwarTurnManager,
    soldiers: &crate::graphwar_soldier_manager::SoldierTable,
    local: &[u32],
    is_bot: impl Fn(u32) -> bool,
) -> (Option<u32>, bool) {
    let mut active = None;
    for sid in turns.get_current_turn_soldiers() {
        let Some(owner) = soldiers.get_soldier_owner(sid) else {
            continue;
        };
        active = Some(sid);
        if local.contains(&owner) && !is_bot(owner) {
            return (active, true);
        }
    }
    (active, false)
}

/// Queries the active input soldier, local human ownership flag, waiting state, and turn count.
pub(crate) fn live_input_turn(
    client: &crate::graphwar_game_client::GraphwarGameClient,
) -> (Option<u32>, bool, bool, u32) {
    let turns = client.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
    let soldiers = client.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
    let local =
        client.get_module::<crate::graphwar_local_player_manager::GraphwarLocalPlayerManager>();
    let bots =
        client.get_module::<crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager>();
    let state =
        client.get_module::<crate::graphwar_game_state_manager::GraphwarGameStateManager>();
    let state = state.borrow();
    let waiting = state.game_state()
        == crate::graphwar_game_state_manager::GraphwarGameState::WaitingForFunctions;
    let (active, human) = select_input_soldier(
        &turns.borrow(),
        &soldiers.borrow(),
        &local.borrow().player_ids,
        |id| bots.borrow().is_computer_player(id),
    );
    (active, human, waiting, state.turn_count_u32())
}

/// Applies per-frame read-only synchronization or local new-turn editable/focus state.
fn process_turn(
    host: &mut dyn FunctionInputHost,
    last_turn: &mut Option<u32>,
    number: u32,
    waiting: bool,
    local: bool,
    target: Option<&str>,
) {
    if !local {
        if let Some(text) = target {
            if host.get_text() != text {
                host.set_text(text);
                host.queue_redraw();
            }
            host.set_editable(false);
            host.move_caret_end();
            host.call_deferred(REFRESH_METHOD);
            host.queue_redraw();
        } else {
            host.set_editable(false);
        }
    } else if waiting && *last_turn != Some(number) {
        *last_turn = Some(number);
        if let Some(text) = target {
            if host.get_text() != text {
                host.set_text(text);
                host.queue_redraw();
            }
        }
        host.set_editable(false);
        host.set_editable(true);
        host.grab_focus();
        host.call_deferred(REFRESH_METHOD);
    }
}

/// Engine-independent core state for `GraphwarFunctionInput`.
#[derive(Clone, Debug, Default)]
pub struct FunctionInputCore {
    pub last_turn_number: Option<u32>,
    pub last_function_mode: Option<crate::graphwar_mode_manager::FunctionMode>,
    pub last_offset_text: String,
    pub last_font_size: i32,
}

impl FunctionInputCore {
    /// Creates an empty [`FunctionInputCore`].
    pub fn new() -> Self {
        Self::default()
    }

    /// Connects `size_changed`, updates font size, and connects `text_changed` and `text_submitted`.
    pub fn ready(
        &mut self,
        input_width: f32,
        viewport_width: f32,
        host: &mut dyn FunctionInputHost,
    ) {
        host.connect_root_size_changed("on_size_changed");
        self.apply_update_sizes(input_width, viewport_width, host);
        host.connect_self_signal("text_changed", "on_text_change");
        host.connect_self_signal("text_submitted", "on_text_submitted");
    }

    /// Recalculates font size when the root window size changes.
    pub fn on_size_changed(
        &mut self,
        input_width: f32,
        viewport_width: f32,
        host: &mut dyn FunctionInputHost,
    ) -> i32 {
        self.apply_update_sizes(input_width, viewport_width, host)
    }

    /// Computes and applies the adaptive `font_size` theme override for the current text.
    pub fn apply_update_sizes(
        &mut self,
        input_width: f32,
        viewport_width: f32,
        host: &mut dyn FunctionInputHost,
    ) -> i32 {
        let text = host.get_text();
        let font_size = update_sizes(&text, input_width, viewport_width);
        self.last_font_size = font_size;
        host.set_font_size_override(font_size);
        font_size
    }

    /// Forwards `text_changed` notifications to [`Self::force_update_cb`].
    pub fn on_text_change(
        &mut self,
        ctx: &FunctionInputForceUpdateContext<'_>,
        host: &mut dyn FunctionInputHost,
    ) -> String {
        self.force_update_cb(ctx, host)
    }

    /// Dispatches the `"fire"` button command and reclaims keyboard focus.
    pub fn on_text_submitted(&mut self, text: &str, host: &mut dyn FunctionInputHost) {
        host.on_button_callback(submit_intent(text).0);
        host.grab_focus();
    }

    /// Invokes the update callback, refreshes `OffsetLabel` for the active soldier, and updates font size.
    pub fn force_update_cb(
        &mut self,
        ctx: &FunctionInputForceUpdateContext<'_>,
        host: &mut dyn FunctionInputHost,
    ) -> String {
        host.on_update_callback(ctx.text);

        let Some(sid) = ctx.active_soldier else {
            self.apply_update_sizes(ctx.input_width, ctx.viewport_width, host);
            return self.last_offset_text.clone();
        };
        let function_mode = ctx
            .modes
            .map(|m| m.function_mode)
            .unwrap_or(crate::graphwar_mode_manager::FunctionMode::NormalFunction);
        let pos = ctx.pos_mgr.and_then(|p| p.get_position(sid));
        let team = ctx.teams.and_then(|t| t.get_team(sid));

        let label = format_offset_label(ctx.text, pos, team, function_mode);
        self.last_offset_text = label.clone();
        host.set_offset_label_text(&label);
        self.apply_update_sizes(ctx.input_width, ctx.viewport_width, host);
        label
    }

    /// Updates active soldier text, editability, focus, and function mode button icon each frame.
    pub fn process(
        &mut self,
        ctx: &FunctionInputProcessContext<'_>,
        host: &mut dyn FunctionInputHost,
    ) {
        let (active_soldier, is_local_human) = select_input_soldier(
            ctx.turns,
            ctx.soldiers,
            ctx.local_players,
            |id| ctx.ai_players.contains(&id),
        );
        let target =
            active_soldier.map(|sid| ctx.functions.get_function_text(sid).unwrap_or_default());
        process_turn(
            host,
            &mut self.last_turn_number,
            ctx.turn_number,
            ctx.game_state == 2,
            is_local_human,
            target.as_deref(),
        );
        let mode = ctx.modes.function_mode;
        if self.last_function_mode != Some(mode) {
            host.set_fx_button_icon_mode(mode);
            self.last_function_mode = Some(mode);
        }
    }

    /// Handles dead-key `'^'` and superscript/circumflex folding, queueing a deferred refresh.
    pub fn gui_input(
        &mut self,
        pressed: bool,
        echo: bool,
        key_label: u32,
        unicode: u32,
        host: &mut dyn FunctionInputHost,
    ) -> bool {
        let Some(inserted) = gui_input_key_action(pressed, echo, key_label, unicode) else {
            return false;
        };
        insert_and_refresh(host, &inserted);
        host.accept_event();
        true
    }
}
