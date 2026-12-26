// Engine-free input state for tests and the development keypad.

#[cfg(not(feature = "gdext-bindings"))]
use FunctionInputCore as GraphwarFunctionInput;

include!("graphwar_function_input_buffer.rs");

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
        insert_and_refresh(host, &inserted);
        host.accept_event();
        true
    }
}
