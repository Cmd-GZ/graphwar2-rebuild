// In-memory controller host and per-frame observations for the offline oracle.
/// Host interface required by [`GraphwarAudioControl::process_with_host`] and mute synchronization helpers.
pub trait AudioControlHost<P = SoundSlot> {
    /// Returns `true` if an active `GraphwarGameClient` session is present.
    fn has_game_client(&self) -> bool;
    /// Returns the current integer game tick.
    fn now_tick(&self) -> u32;
    /// Returns the tick-override nanosecond sentinel (`1_000_000_000` when unpaused).
    fn tick_override_nanos(&self) -> u32;

    /// Queries `GraphwarFunctionManager::get_active_functions_on_tick_no_fade(now_tick)`.
    fn active_functions_no_fade(&self, now_tick: u32) -> Vec<u32>;
    /// Returns `true` if a `humm` stream player already exists for trajectory `id`.
    fn has_humm_player(&self, id: u32) -> bool;
    /// Returns all currently active `humm` player IDs.
    fn humm_player_ids(&self) -> Vec<u32>;
    /// Spawns and starts a `16000 Hz` / `0.1 s` `AudioStreamGenerator` player for trajectory `id`.
    fn spawn_humm_player(&mut self, id: u32, base_tick: f32);
    /// Frees the `humm` player associated with trajectory `id`.
    fn free_humm_player(&mut self, id: u32);
    /// Retains `humm` players matching `keep`, freeing all others.
    fn retain_humm_players(&mut self, keep: &mut dyn FnMut(u32) -> bool) {
        for id in self.humm_player_ids() {
            if !keep(id) {
                self.free_humm_player(id);
            }
        }
    }
    /// Synthesizes and pushes available stereo `humm` frames for trajectory `id`.
    fn pump_humm_frames(&mut self, id: u32) -> usize;

    /// Returns `true` if the queued one-shot player at `index` is currently playing.
    fn is_effect_playing(&self, index: usize, slot: &P) -> bool;
    /// Starts playback of the queued one-shot effect at `index`.
    fn play_effect(&mut self, index: usize, data: &mut EffectAudioData<P>);
    /// Frees the queued one-shot player at `index`.
    fn free_effect(&mut self, index: usize, slot: &mut P);

    /// Sets the mute state of the Godot `"Master"` audio bus.
    fn set_master_bus_mute(&mut self, muted: bool);
    /// Updates the `MuteButton` icon texture.
    fn set_mute_button_icon(&mut self, muted: bool);
}

/// Per-frame execution summary returned by [`GraphwarAudioControl::process_with_host`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct AudioProcessReport {
    /// Whether processing ran past the active-client check.
    pub ran: bool,
    /// Trajectory IDs for which new `humm` players were spawned this frame.
    pub humm_spawned: Vec<u32>,
    /// Trajectory IDs whose `humm` players were freed this frame.
    pub humm_freed: Vec<u32>,
    /// Total stereo frames pushed across all active `humm` generators this frame.
    pub humm_frames_pushed: usize,
    /// Number of queued one-shot effects started this frame.
    pub effects_started: usize,
    /// Number of finished or unplayable one-shot effects removed and freed this frame.
    pub effects_freed: usize,
}

struct RecordingPlayers<'a, H: ?Sized> {
    host: &'a mut H,
    report: &'a mut AudioProcessReport,
}

impl<P, H: AudioControlHost<P> + ?Sized> AudioPlayers<P> for RecordingPlayers<'_, H> {
    fn has_humm_player(&self, id: u32) -> bool {
        self.host.has_humm_player(id)
    }

    fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
        self.host.spawn_humm_player(id, base_tick);
        self.report.humm_spawned.push(id);
    }

    fn retain_humm_players(&mut self, active: &[u32]) {
        self.host.retain_humm_players(&mut |id| {
            if active.contains(&id) {
                return true;
            }
            self.report.humm_freed.push(id);
            false
        });
    }

    fn is_effect_playing(&self, index: usize, slot: &P) -> bool {
        self.host.is_effect_playing(index, slot)
    }

    fn play_effect(&mut self, index: usize, data: &mut EffectAudioData<P>, _: u32) {
        self.host.play_effect(index, data);
        self.report.effects_started += 1;
    }

    fn free_effect(&mut self, index: usize, slot: &mut P) {
        self.host.free_effect(index, slot);
        self.report.effects_freed += 1;
    }
}

impl<P, R> GraphwarAudioControl<P, R> {
    pub fn process_with_host<H: AudioControlHost<P> + ?Sized>(
        &mut self,
        host: &mut H,
    ) -> AudioProcessReport {
        let mut report = AudioProcessReport::default();
        if !host.has_game_client() {
            return report;
        }
        report.ran = true;
        let mut players = RecordingPlayers {
            host,
            report: &mut report,
        };
        let now = players.host.now_tick();
        let active = players.host.active_functions_no_fade(now);
        Self::create_new_function_audios(&mut players, &active, now);
        if players.host.tick_override_nanos() == HUMM_RUNNING_NANOS {
            for id in players.host.humm_player_ids() {
                players.report.humm_frames_pushed += players.host.pump_humm_frames(id);
            }
        }
        let now = players.host.now_tick();
        Self::process_effect_audio(&mut self.queue, &mut players, now);
        report
    }
}

impl GraphwarAudioControl {
    /// Updates user mute state and synchronizes both the mute button icon and Master bus on `host`.
    pub fn set_muted_with_host<H>(&mut self, mute: bool, host: &mut H) -> bool
    where
        H: AudioControlHost + ?Sized,
    {
        let effective = self.set_muted(mute);
        host.set_mute_button_icon(mute);
        host.set_master_bus_mute(effective);
        effective
    }

    /// Updates hidden mute state and synchronizes only the Master bus on `host`.
    pub fn set_hidden_muted_with_host<H>(&mut self, hidden: bool, host: &mut H) -> bool
    where
        H: AudioControlHost + ?Sized,
    {
        let effective = self.set_hidden_muted(hidden);
        host.set_master_bus_mute(effective);
        effective
    }
}

impl GraphwarAudioControl {
    /// Headless convenience constructor.
    #[cfg(not(feature = "gdext-bindings"))]
    pub fn new() -> Self {
        Self::default()
    }

    pub fn process<H: AudioControlHost + ?Sized>(&mut self, host: &mut H) -> AudioProcessReport {
        self.process_with_host(host)
    }
}
