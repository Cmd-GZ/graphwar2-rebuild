// Engine-free input state for tests and the development keypad.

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

/// Primary 28-entry Latin circumflex and superscript jump-table subset, sorted by code point.
pub const COMPOSED_FOLDS: &[(char, char)] = CIRCUMFLEX_SUPERSCRIPT_FOLDS.split_at(28).0;

/// Looks up `c` in the primary 28-entry composed character fold table.
pub fn fold_composed(c: char) -> Option<char> {
    COMPOSED_FOLDS
        .iter()
        .find(|(from, _)| *from == c)
        .map(|(_, to)| *to)
}

/// Inclusive Unicode range covered by the primary 28-entry fold jump table.
pub const FOLD_TABLE_RANGE: (char, char) = ('\u{00b2}', '\u{0177}');

/// Prefix of [`REFRESH_METHOD`].
pub const REFRESH_PREFIX: &str = "force_update";

/// Builds the sequence of deferred `delete_char_at_caret` calls for deleting `n` characters.
pub fn delete_chars_at_caret_plan(n: usize) -> Vec<&'static str> {
    vec![BACKSPACE_METHOD; n]
}

/// Test projection of the command and the independent signal payload.
pub fn submit_intent(text: &str) -> (&'static str, &str) {
    (SUBMIT_COMMAND, text)
}

/// Computes the number of characters to step or delete to the left of `caret`.
pub fn token_len_at_caret(text: &str, caret: usize) -> usize {
    token_at_caret(text, caret).0
}

/// Computes the number of characters to step or delete to the right of `caret`.
///
/// The bounds checks compare `caret` against the UTF-8 byte length `text.len()` while
/// candidate slicing counts Unicode scalar values.
pub fn token_len_after_caret(text: &str, caret: usize) -> usize {
    token_after_caret(text, caret).0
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
    read_key(pressed, || echo, || key_label, || unicode).map(Cow::into_owned)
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
            &pos,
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

#[cfg(not(feature = "gdext-bindings"))]
use FunctionInputCore as GraphwarFunctionInput;

include!("graphwar_function_input_buffer.rs");

pub fn update_sizes(text: &str, input_width: f32, viewport_width: f32) -> i32 {
    font_size_for_len(text.len(), input_width, viewport_width)
}

/// Operations exposed to engine-free tests and development tools.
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

#[cfg(feature = "gdext-bindings")]
impl FunctionInputHost for GraphwarFunctionInput {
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
        self.base_mut().insert_text_at_caret(text);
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
            self.sync_fx_button(mode, &root);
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
        let byte_len = host.get_text().len();
        let font_size = font_size_for_len(byte_len, input_width, viewport_width);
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
    pub fn on_text_submitted(&mut self, _text: &str, host: &mut dyn FunctionInputHost) {
        host.on_button_callback(SUBMIT_COMMAND);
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
        let mut active = None;
        let local = select_input_soldier(&mut active, ctx.turns, ctx.soldiers, |id| {
            ctx.local_players.contains(&id) && !ctx.ai_players.contains(&id)
        });
        let text = turn_text(
            ctx.functions,
            active,
            local,
            (ctx.game_state == 2).then_some(ctx.turn_number),
            &mut self.last_turn_number,
        );
        process_turn(host, local, text);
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
        host.insert_text_at_caret(&inserted);
        host.call_deferred(REFRESH_METHOD);
        host.accept_event();
        true
    }
}

fn process_turn(host: &mut dyn FunctionInputHost, local: bool, target: Option<Option<String>>) {
    let Some(text) = target else {
        if !local {
            host.set_editable(false);
        }
        return;
    };
    match text {
        None => host.set_text(""),
        Some(text) if host.get_text() != text => {
            host.set_text(&text);
            host.queue_redraw();
        }
        Some(_) => {}
    }
    host.set_editable(false);
    if local {
        host.set_editable(true);
        host.grab_focus();
    } else {
        host.move_caret_end();
    }
    host.call_deferred(REFRESH_METHOD);
    if !local {
        host.queue_redraw();
    }
}

/// Returns the signal name connected to `handler`.
pub fn signal_for_handler(handler: &str) -> Option<&'static str> {
    SIGNAL_WIRING
        .iter()
        .find(|(_, h)| *h == handler)
        .map(|(s, _)| *s)
}

/// Returns the deferred clear method name (`"clear"`) invoked on the base `LineEdit`.
pub fn clear() -> &'static str {
    CLEAR_METHOD
}

/// `GraphwarFunctionInput` does not intercept up/down arrow keys for history navigation.
pub const HAS_ARROW_KEY_HISTORY_NAVIGATION: bool = false;
