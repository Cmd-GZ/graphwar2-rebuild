//! Bind the recorder and its state only while a command is dispatched.
use super::buttons::{self, ButtonCommand, CommandBusHost, RootControlState};

pub(super) struct Model<'a, H> {
    pub(super) state: &'a mut RootControlState,
    pub(super) recorder: &'a mut H,
}

pub(super) fn process_button_pressed<'a, H>(
    state: &mut RootControlState,
    recorder: &mut H,
    cmd: &'a str,
) -> ButtonCommand<'a>
where
    for<'s> Model<'s, H>: CommandBusHost,
{
    buttons::process_button_pressed(&mut Model { state, recorder }, cmd)
}

impl<H> std::ops::Deref for Model<'_, H> {
    type Target = H;

    fn deref(&self) -> &H {
        self.recorder
    }
}

impl<H> std::ops::DerefMut for Model<'_, H> {
    fn deref_mut(&mut self) -> &mut H {
        self.recorder
    }
}

pub(super) trait ModelHooks {
    fn start_video(&mut self, _summary: bool) -> Option<()> {
        Some(())
    }
    fn on_start_server(&mut self, _level: Option<&str>) {}
    fn on_start_client_to_local_server(&mut self) {}
    fn on_setup_level(&mut self, _level_key: &str) {}
    fn on_save_game(&mut self) {}
    fn has_play_screen_control(&self) -> bool {
        true
    }
    fn with_video_target(&mut self, _summary: bool, apply: impl FnOnce(&mut Self, Option<u32>)) {
        apply(self, None);
    }
    fn on_drop_video_writer(&mut self) {}
}

macro_rules! model_fields {
    () => {
        type VideoFrame = ();

        fn on_start_video(&mut self, summary: bool) -> Option<Self::VideoFrame> {
            self.start_video(summary)?;
            if !summary {
                self.on_disable_replay_buttons();
                self.on_play_screen_queue_redraw();
            }
            Some(())
        }
        fn app_mode_mut(&mut self) -> &mut buttons::AppMode {
            &mut self.state.app_mode
        }
        fn selected_level_mut(&mut self) -> &mut Option<String> {
            &mut self.state.selected_level
        }
        fn arm_capture(&mut self) {
            self.state.capture_active = true;
            self.state.capture_countdown = 1;
        }
        fn summary_mut(&mut self) -> &mut bool {
            &mut self.state.is_saving_summary
        }
        fn on_video_target(&mut self, summary: bool) {
            self.with_video_target(summary, |host, target| {
                host.state.video_end_tick = target;
                if target.is_none() {
                    host.on_drop_video_writer();
                    if !summary || host.has_play_screen_control() {
                        host.on_enable_replay_buttons();
                        if summary {
                            host.state.is_saving_summary = false;
                        } else {
                            host.on_set_hidden_muted(false);
                        }
                    }
                }
            });
        }
        fn permission_wait_mut(&mut self) -> &mut bool {
            &mut self.state.waiting_for_permissions
        }
        fn on_create_game(&mut self) {
            self.on_start_server(None);
            self.on_start_client_to_local_server();
        }
        fn on_start_level(&mut self) {
            if let Some(key) = self.state.selected_level.clone() {
                let campaign = self.state.app_mode == buttons::AppMode::Campaign;
                self.on_start_server(campaign.then_some(&key));
                self.on_start_client_to_local_server();
                self.on_setup_level(&key);
            }
        }
        fn on_finish_play(&mut self, save_if_playing: bool) {
            use buttons::AppMode;
            let playable = matches!(self.state.app_mode, AppMode::Campaign | AppMode::Multiplayer);
            if save_if_playing && playable {
                ModelHooks::on_save_game(self);
            }
            self.on_set_hidden_muted(false);
            self.state.selected_level = None;
            CommandBusHost::on_stop_client(self);
            CommandBusHost::on_stop_server(self);
            self.on_drop_video_writer();
        }
    };
}
pub(super) use model_fields;
