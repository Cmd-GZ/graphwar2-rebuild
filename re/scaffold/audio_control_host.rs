// In-memory controller host and per-frame observations for the offline oracle.
use crate::graphwar_event as ge;

/// Byte offset of the `u8` effect kind field within `effect_info_event`.
pub const EFFECT_INFO_KIND_OFFSET: usize = 0x20;
/// Byte offset of the `u32` scheduled tick field within `effect_info_event`.
pub const EFFECT_INFO_VALUE_OFFSET: usize = 0x1c;
/// Byte offset of the `u8` state field within `game_state_info_event`.
pub const GAME_STATE_OFFSET: usize = 0x08;
/// Setup clears the pending effect queue.
pub const GAME_STATE_CLEAR: u8 = GraphwarGameState::Setup.as_u8();

/// Byte offset of `queue` capacity within [`GraphwarAudioControl`].
pub const QUEUE_CAP_OFFSET: usize = 0x00;
/// Byte offset of `queue` pointer within [`GraphwarAudioControl`].
pub const QUEUE_PTR_OFFSET: usize = 0x08;
/// Byte offset of `queue` length within [`GraphwarAudioControl`].
pub const QUEUE_LEN_OFFSET: usize = 0x10;

/// Byte offset of the user `muted` flag within the live controller struct.
pub const MUTED_OFFSET: usize = 0xd0;
/// Byte offset of the implicit `hidden_muted` flag within the live controller struct.
pub const HIDDEN_MUTED_OFFSET: usize = 0xd1;

/// Byte offset of the `GraphwarTextureLoader` handle within the live controller struct.
pub const TEXTURE_LOADER_OFFSET: usize = 0x20;
/// Byte offset of the parent `Node` for dynamically spawned `AudioStreamPlayer` instances.
pub const SOUND_PARENT_OFFSET: usize = 0x60;
/// Byte offset of the `MuteButton` handle within the live controller struct.
pub const MUTE_BUTTON_OFFSET: usize = 0x70;
/// Sentinel nanosecond value indicating that [`crate::graphwar_tick_handler::GraphwarTickHandler`] is unpaused.
pub const HUMM_RUNNING_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND;

impl EffectAudioData {
    /// Element size in bytes in the 64-bit live build.
    pub const SIZE: usize = 0x18;
    /// Byte offset of `value` in the 64-bit live build.
    pub const VALUE_OFFSET: usize = 0x10;
    /// Byte offset of `started` in the 64-bit live build.
    pub const STARTED_OFFSET: usize = 0x14;

    /// Constructs a pure-logic queue entry for `slot` scheduled at `value`.
    pub const fn from_slot(slot: SoundSlot, value: u32) -> Self {
        Self {
            slot,
            value,
            started: false,
        }
    }

    /// Returns the sound resource path associated with this entry's slot.
    pub const fn path(&self) -> &'static str {
        self.slot.path()
    }

    /// Returns the playback volume in dB associated with this entry's slot.
    pub const fn volume_db(&self) -> f32 {
        self.slot.volume_db()
    }
}

impl AudioOutput<SoundSlot> for () {
    fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData {
        EffectAudioData::from_slot(slot, value)
    }
}

impl Default for GraphwarAudioControl {
    fn default() -> Self {
        Self::with_resources(())
    }
}

/// Phase and tick cursor state for a single active trajectory's `humm` generator stream.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HummStreamState {
    /// Floating-point read cursor into the `humm.wav` PCM sample buffer (wrapped modulo length).
    pub phase: f32,
    /// Integer game tick converted to `f32` when the player was spawned.
    pub base_tick: f32,
    /// Cumulative sample tick offset advanced by [`HUM_TICKS_PER_SAMPLE`] per generated frame.
    pub sample_tick_offset: f32,
}

impl HummStreamState {
    /// Initializes a stream state anchored at `base_tick`.
    pub const fn new(base_tick: f32) -> Self {
        Self {
            phase: 0.0,
            base_tick,
            sample_tick_offset: 0.0,
        }
    }
}

/// Linearly interpolates pre-normalized `f32` PCM samples with wrap-around.
pub fn sample_humm_pcm_f32(samples: &[f32], phase: f32) -> f32 {
    let len = samples.len();
    if len == 0 {
        return 0.0;
    }
    let idx = (phase.max(0.0) as usize) % len;
    let frac = (phase - phase.trunc()).abs();
    let next = if idx + 1 == len { 0 } else { idx + 1 };
    (1.0_f32 - frac) * samples[idx] + frac * samples[next]
}

/// Synthesizes up to `frames_available` stereo `(v, v)` samples for an active trajectory from `i16` PCM data.
pub fn synthesize_humm_frames_i16(
    samples: &[i16],
    points: &[(f64, f64)],
    active_tick: u32,
    state: &mut HummStreamState,
    frames_available: usize,
) -> Vec<(f32, f32)> {
    let mut out = Vec::with_capacity(frames_available);
    if samples.is_empty() || points.len() < 2 {
        return out;
    }
    for _ in 0..frames_available {
        state.sample_tick_offset += HUM_TICKS_PER_SAMPLE;
        let t = state.base_tick + state.sample_tick_offset;
        if let Some(v) = humm_sample(samples, &mut state.phase, t, points, active_tick) {
            out.push((v, v));
        }
    }
    out
}

/// Synthesizes up to `frames_available` stereo `(v, v)` samples for an active trajectory from normalized `f32` PCM data.
pub fn synthesize_humm_frames_f32(
    samples: &[f32],
    points: &[(f64, f64)],
    active_tick: u32,
    state: &mut HummStreamState,
    frames_available: usize,
) -> Vec<(f32, f32)> {
    let mut out = Vec::with_capacity(frames_available);
    if samples.is_empty() || points.len() < 2 {
        return out;
    }
    for _ in 0..frames_available {
        state.sample_tick_offset += HUM_TICKS_PER_SAMPLE;
        let t = state.base_tick + state.sample_tick_offset;
        let pt_idx =
            (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize).min(points.len());
        if pt_idx < 2 {
            continue;
        }
        let step = humm_phase_step(points[pt_idx - 2], points[pt_idx - 1]);
        state.phase += step;
        let v = sample_humm_pcm_f32(samples, state.phase);
        out.push((v, v));
    }
    out
}

impl<P, R> GraphwarAudioControl<P, R> {
    pub fn pending(&self) -> usize {
        self.queue.len()
    }
}

// Synthetic payloads for headless callers and scene probes.
impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    pub fn on_effect_info(&mut self, kind: u8, value: u32) -> EffectAudioData {
        use crate::graphwar_effect_manager::EffectType;
        self.effect_info_event(&GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 0,
            effect_type: EffectType::from_code(kind).unwrap_or(EffectType::Spark),
            start_tick: value,
            pos_x: 0.0,
            pos_y: 0.0,
        }));
        EffectAudioData::from_slot(slot_for_effect_kind(kind), value)
    }

    pub fn on_soldier_info(&mut self) -> EffectAudioData {
        self.soldier_info_event(&GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: 0,
            player_id: 0,
        }));
        EffectAudioData::from_slot(SoundSlot::Pop, 0)
    }

    pub fn on_entity_removed(&mut self) -> EffectAudioData {
        self.entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 0,
        }));
        EffectAudioData::from_slot(SoundSlot::Unpop, 0)
    }

    pub fn on_game_state_info(&mut self, state: u8) -> usize {
        let Some(game_state) = GraphwarGameState::from_u8(state) else {
            return 0;
        };
        let before = self.pending();
        self.game_state_event(&GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state,
        }));
        before - self.pending()
    }
}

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
