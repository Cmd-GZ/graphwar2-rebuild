// Drive the control from synthetic snapshots in the development client.

impl GraphwarPlayScreenControl {
    /// Start a synthetic match with a clean label and a forced first refresh.
    pub fn reset_for_match(&mut self) {
        self.refresh_tick = None;
        self.view_functions_toggle_dirty = false;
        self.function_event_dirty = true;
        self.last_game_state = INITIAL_LAST_GAME_STATE;
        self.clear_state();
    }

    /// Returns whether `YButton` is currently disabled.
    pub fn y_button_is_disabled(&self) -> bool {
        self.y_button.is_disabled()
    }

    /// Returns the optional scheduled refresh tick.
    pub fn refresh_tick(&self) -> Option<u32> {
        self.refresh_tick
    }

    /// Updates the optional scheduled refresh tick.
    pub fn set_refresh_tick(&mut self, tick: Option<u32>) {
        self.refresh_tick = tick;
    }

    /// Returns the game state discriminant observed during the last overlay refresh.
    pub fn last_game_state(&self) -> u8 {
        self.last_game_state
    }

    /// Snapshots `backend` according to this controller's dirty state so callers can drop backend borrows before Godot FFI.
    pub fn snapshot_for_backend(&self, backend: &GraphwarBackend) -> PlayScreenFrameSnapshot {
        snapshot_from_backend(
            backend,
            self.view_functions(),
            self.view_functions_toggle_dirty,
            self.function_event_dirty,
            self.last_game_state,
            self.refresh_tick,
        )
    }

    /// Drives all four sections of [`PlayScreenState::process`] from a pre-extracted frame snapshot.
    pub fn process_snapshot(&mut self, snapshot: &PlayScreenFrameSnapshot) -> ProcessReport {
        let mut state = PlayScreenState {
            weak_self: Weak::new(),
            refresh_tick: self.refresh_tick,
            view_functions: self.view_functions(),
            show_names: self.show_names,
            view_functions_toggle_dirty: self.view_functions_toggle_dirty,
            function_event_dirty: self.function_event_dirty,
            last_game_state: self.last_game_state,
        };
        let report = {
            let mut adapter = LiveControlProcessAdapter {
                control: self,
                snapshot,
            };
            state.process(&mut adapter)
        };
        self.refresh_tick = state.refresh_tick;
        self.view_functions = if state.view_functions {
            ViewFunctionMode::All
        } else {
            ViewFunctionMode::Recent
        };
        self.show_names = state.show_names;
        self.view_functions_toggle_dirty = state.view_functions_toggle_dirty;
        self.function_event_dirty = state.function_event_dirty;
        self.last_game_state = state.last_game_state;
        report
    }

    fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon) {
        let target = {
            let loader = self.texture_loader.borrow();
            match icon {
                PlayPauseIcon::Play => loader.get_play_option_texture(),
                PlayPauseIcon::Pause => loader.get_pause_option_texture(),
            }
        };
        if self.play_pause_button.get_button_icon() != Some(target.clone()) {
            self.play_pause_button.set_button_icon(&target);
        }
    }

    fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
        let (pause_tex, play_tex) = {
            let loader = self.texture_loader.borrow();
            (loader.get_pause_option_texture(), loader.get_play_option_texture())
        };
        let cur_id = self.play_pause_button.get_button_icon()?.instance_id();
        if play_tex.instance_id() == cur_id {
            Some(PlayPauseIcon::Play)
        } else if pause_tex.instance_id() == cur_id {
            Some(PlayPauseIcon::Pause)
        } else {
            None
        }
    }
}

struct LiveControlProcessAdapter<'a> {
    control: &'a mut GraphwarPlayScreenControl,
    snapshot: &'a PlayScreenFrameSnapshot,
}

impl PlayScreenProcessHost for LiveControlProcessAdapter<'_> {
    type Label = ();

    fn has_game_client(&self) -> bool {
        self.snapshot.has_game_client
    }

    fn now_tick(&self) -> u32 {
        self.snapshot.now_tick
    }

    fn end_of_turn_tick(&self) -> Option<u32> {
        self.snapshot.end_of_turn_tick
    }

    fn turn_limit(&self) -> Option<u32> {
        self.snapshot.turn_limit
    }

    fn turn_count(&self) -> u32 {
        self.snapshot.turn_count
    }

    fn set_timer_text(&mut self, text: &str) {
        self.control.timer_label.set_text(text);
    }

    fn game_state(&self) -> u8 {
        self.snapshot.game_state
    }

    fn function_mode(&self) -> u8 {
        self.snapshot.function_mode
    }

    fn current_turn_soldiers(&self) -> Vec<u32> {
        self.snapshot.pending.iter().map(|p| p.soldier_id).collect()
    }

    fn soldier_owner(&self, soldier_id: u32) -> Option<u32> {
        self.snapshot
            .pending
            .iter()
            .find(|p| p.soldier_id == soldier_id)
            .map(|p| p.player_id)
    }

    fn function_text(&self, soldier_id: u32) -> Option<String> {
        self.snapshot
            .pending
            .iter()
            .find(|p| p.soldier_id == soldier_id)
            .map(|p| p.text.clone())
    }

    fn player_name(&self, player_id: u32) -> Option<String> {
        self.snapshot.player_names.get(&player_id).cloned()
    }

    fn player_color(&self, player_id: u32) -> Option<[u8; 3]> {
        self.snapshot.player_colors.get(&player_id).copied()
    }

    fn function_history(&self) -> &[crate::function_history_recorder::FunctionData] {
        &self.snapshot.history
    }

    fn view_functions_label(&mut self) -> () {}

    fn rich_text_clear(&mut self, _label: ()) {
        self.control.view_functions_label.clear();
    }

    fn rich_text_push_color(&mut self, _label: (), color: [f32; 4]) {
        self.control
            .view_functions_label
            .push_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
    }

    fn rich_text_get_size(&mut self, _label: ()) -> (f32, f32) {
        let sz = self.control.view_functions_label.get_size();
        (sz.x, sz.y)
    }

    fn rich_text_push_font_size(&mut self, _label: (), size: i32) {
        self.control.view_functions_label.push_font_size(size);
    }

    fn rich_text_push_outline_size(&mut self, _label: (), size: i32) {
        self.control.view_functions_label.push_outline_size(size);
    }

    fn rich_text_push_outline_color(&mut self, _label: (), color: [f32; 4]) {
        self.control
            .view_functions_label
            .push_outline_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
    }

    fn rich_text_append_text(&mut self, _label: (), text: &str) {
        self.control.view_functions_label.append_text(text);
    }

    fn rich_text_pop(&mut self, _label: ()) {
        self.control.view_functions_label.pop();
    }

    fn tick_override_nanos(&self) -> u32 {
        self.snapshot.tick_override_nanos
    }

    fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
        self.control.current_play_pause_icon()
    }

    fn set_play_pause_icon(&mut self, icon: PlayPauseIcon) {
        self.control.sync_play_pause_icon(icon);
    }

    fn y_button_is_disabled(&self) -> bool {
        self.control.y_button.is_disabled()
    }

    fn set_y_button_disabled(&mut self, disabled: bool) {
        self.control.y_button.set_disabled(disabled);
    }
}
