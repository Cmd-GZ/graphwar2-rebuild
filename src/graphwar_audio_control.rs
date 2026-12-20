//! Client audio controller managing event-triggered one-shot sound effects, pitch-modulated
//! `humm.wav` trajectory streaming, and Master bus mute state.

use crate::graphwar_event as ge;

/// Resource path for the explosion effect sound.
pub const SFX_EXPLOSION: &str = "res://sounds/explosion.mp3";
/// Resource path for the squash effect sound.
pub const SFX_SQUASH: &str = "res://sounds/squash.mp3";
/// Resource path for the spark effect sound.
pub const SFX_SPARK: &str = "res://sounds/spark.mp3";
/// Resource path for the soldier spawn sound.
pub const SFX_POP: &str = "res://sounds/pop.mp3";
/// Resource path for the entity removal sound.
pub const SFX_UNPOP: &str = "res://sounds/unpop.mp3";
/// Resource path for the looped trajectory hum waveform.
pub const SFX_HUMM: &str = "res://sounds/humm.wav";

/// One-shot sound effect slots and their byte offsets within the live controller struct.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(usize)]
pub enum SoundSlot {
    /// `effect_info_event` with `kind == 0`.
    Explosion = 0x80,
    /// `effect_info_event` with `kind == 1`.
    Squash = 0x90,
    /// `effect_info_event` with `kind >= 2`.
    Spark = 0xa0,
    /// `soldier_info_event`.
    Pop = 0xb0,
    /// `entity_removed_event`.
    Unpop = 0xc0,
}

impl SoundSlot {
    /// Byte offset of this resource handle slot within the live controller struct.
    pub const fn offset(self) -> usize {
        self as usize
    }

    /// Resource path loaded into this slot.
    pub const fn path(self) -> &'static str {
        match self {
            SoundSlot::Explosion => SFX_EXPLOSION,
            SoundSlot::Squash => SFX_SQUASH,
            SoundSlot::Spark => SFX_SPARK,
            SoundSlot::Pop => SFX_POP,
            SoundSlot::Unpop => SFX_UNPOP,
        }
    }

    /// Playback gain in dB configured when enqueueing this slot.
    pub const fn volume_db(self) -> f32 {
        match self {
            SoundSlot::Explosion | SoundSlot::Squash | SoundSlot::Spark => EFFECT_VOLUME_DB,
            SoundSlot::Pop => SOLDIER_VOLUME_DB,
            SoundSlot::Unpop => UNPOP_VOLUME_DB,
        }
    }

    /// All five slots in initialization and resource-load order.
    pub const ALL: [SoundSlot; 5] = [
        SoundSlot::Explosion,
        SoundSlot::Squash,
        SoundSlot::Spark,
        SoundSlot::Pop,
        SoundSlot::Unpop,
    ];

    /// Byte stride between consecutive stream handle slots.
    pub const STRIDE: usize = 0x10;
}

/// Playback gain in dB for the three hit-effect sound slots.
pub const EFFECT_VOLUME_DB: f32 = -15.0;
/// Playback gain in dB for `soldier_info_event`.
pub const SOLDIER_VOLUME_DB: f32 = 0.0;
/// Playback gain in dB for `entity_removed_event`.
pub const UNPOP_VOLUME_DB: f32 = -5.0;

/// Sample rate in Hz configured on `AudioStreamGenerator` for trajectory hum streams.
pub const HUM_MIX_RATE: f32 = 16000.0;
/// Buffer duration in seconds configured on `AudioStreamGenerator` for trajectory hum streams.
pub const HUM_BUFFER_LENGTH: f32 = 0.1;
/// Full-scale `i16` divisor used when normalizing WAV PCM samples to `[-1.0, 1.0]`.
pub const PCM_FULL_SCALE: f32 = 32767.0;
/// Frame capacity of one `AudioStreamGenerator` buffer (`HUM_MIX_RATE * HUM_BUFFER_LENGTH`).
pub const HUM_FRAMES_PER_BUFFER: usize = 1600;

/// Event discriminant for `effect_info_event`.
pub const EVENT_EFFECT_INFO: u16 = 44;
/// Event discriminant for `soldier_info_event`.
pub const EVENT_SOLDIER_INFO: u16 = 15;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;
/// Event discriminant for `game_state_info_event`.
pub const EVENT_GAME_STATE_INFO: u16 = 30;

/// Event subscription descriptor.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Subscribed event dispatch name.
    pub name: &'static str,
    /// Wire/internal event discriminant.
    pub tag: u16,
    /// Handler method name on [`GraphwarAudioControl`].
    pub handler: &'static str,
}

/// Four event subscriptions registered during controller initialization.
pub const SUBSCRIPTIONS: [Subscription; 4] = [
    Subscription {
        name: "effect_info_event",
        tag: EVENT_EFFECT_INFO,
        handler: "effect_info_event",
    },
    Subscription {
        name: "soldier_info_event",
        tag: EVENT_SOLDIER_INFO,
        handler: "soldier_info_event",
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "entity_removed_event",
    },
    Subscription {
        name: "game_state_info_event",
        tag: EVENT_GAME_STATE_INFO,
        handler: "game_state_event",
    },
];

/// Byte offset of the `u8` effect kind field within `effect_info_event`.
pub const EFFECT_INFO_KIND_OFFSET: usize = 0x20;
/// Byte offset of the `u32` scheduled tick field within `effect_info_event`.
pub const EFFECT_INFO_VALUE_OFFSET: usize = 0x1c;
/// Byte offset of the `u8` state field within `game_state_info_event`.
pub const GAME_STATE_OFFSET: usize = 0x08;
/// Game state value (`InGame` transition / setup clear) that flushes the pending effect queue.
pub const GAME_STATE_CLEAR: u8 = 1;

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

/// Godot audio bus name controlled by mute toggles.
pub const MASTER_BUS: &str = "Master";

/// Byte offset of the `GraphwarTextureLoader` handle within the live controller struct.
pub const TEXTURE_LOADER_OFFSET: usize = 0x20;
/// Byte offset of the parent `Node` for dynamically spawned `AudioStreamPlayer` instances.
pub const SOUND_PARENT_OFFSET: usize = 0x60;
/// Byte offset of the `MuteButton` handle within the live controller struct.
pub const MUTE_BUTTON_OFFSET: usize = 0x70;
/// Scene node name of the mute toggle button.
pub const MUTE_BUTTON_NODE: &str = "MuteButton";
/// Icon resource path displayed when audio is muted.
pub const MUTE_ICON_PATH: &str = "res://mute.svg";
/// Icon resource path displayed when audio is unmuted.
pub const UNMUTE_ICON_PATH: &str = "res://unmute.svg";

/// Game ticks elapsed per synthesized `humm` audio sample (`60.0 / 16000.0`).
pub const HUM_TICKS_PER_SAMPLE: f32 = 0.00375;
/// Slope scaling factor inside the `humm` pitch-modulation sigmoid.
pub const HUM_SLOPE_SCALE: f32 = -0.5;
/// Half-board height divisor normalizing `y` coordinates for `humm` pitch modulation.
pub const HUM_HEIGHT_DIVISOR: f32 = 15.0;
/// Pitch-modulation depth applied to the combined height and slope terms.
pub const HUM_MOD_DEPTH: f32 = 0.2;
/// Trajectory sample points per game tick used to index active function points.
pub const HUM_POINTS_PER_TICK: f32 = 30.0;
/// Sentinel nanosecond value indicating that [`crate::graphwar_tick_handler::GraphwarTickHandler`] is unpaused.
pub const HUMM_RUNNING_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND;

/// Queued one-shot sound effect entry awaiting its scheduled start tick or completion.
#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EffectAudioData<P = SoundSlot> {
    /// Live `Gd<AudioStreamPlayer>` handle, or [`SoundSlot`] in headless hosts.
    pub slot: P,
    /// Scheduled game tick at which playback may start (`0` for immediate events).
    pub value: u32,
    /// Whether `play` has already been triggered for this entry.
    pub started: bool,
}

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

/// Maps an `effect_info_event` kind byte to its corresponding [`SoundSlot`].
///
/// `0` selects [`SoundSlot::Explosion`], `1` selects [`SoundSlot::Squash`], and `2` or higher
/// selects [`SoundSlot::Spark`].
pub const fn slot_for_effect_kind(kind: u8) -> SoundSlot {
    match kind {
        0 => SoundSlot::Explosion,
        1 => SoundSlot::Squash,
        _ => SoundSlot::Spark,
    }
}

/// Audio controller holding the pending one-shot effect queue, engine resources, and mute flags.
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GraphwarAudioControl<P = SoundSlot, R = ()> {
    /// Pending and currently playing one-shot sound effects.
    pub queue: Vec<EffectAudioData<P>>,
    resources: R,
    /// User-toggled mute state.
    pub muted: bool,
    /// Implicit mute state (such as fast-forwarding or backgrounded playback).
    pub hidden_muted: bool,
}

/// Resource factory and output hooks used by audio event callbacks and mute setters.
pub trait AudioOutput<P> {
    fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData<P>;
    fn mute_icon(&mut self, _: bool) {}
    fn master_mute(&mut self, _: bool) {}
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

impl<P, R> GraphwarAudioControl<P, R> {
    pub fn with_resources(resources: R) -> Self {
        Self {
            queue: Vec::new(),
            resources,
            muted: false,
            hidden_muted: false,
        }
    }

    pub fn pending(&self) -> usize {
        self.queue.len()
    }

    /// Returns `true` when either user mute or hidden mute is active.
    pub fn effective_mute(&self) -> bool {
        self.muted | self.hidden_muted
    }
}

impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    /// Updates the user mute flag, refreshes the mute button icon, and syncs the Master bus.
    pub fn set_muted(&mut self, mute: bool) -> bool {
        self.muted = mute;
        self.resources.mute_icon(mute);
        self.update_muted()
    }

    /// Updates the hidden mute flag and syncs the Master bus without altering the mute button icon.
    pub fn set_hidden_muted(&mut self, hidden: bool) -> bool {
        self.hidden_muted = hidden;
        self.update_muted()
    }

    /// Applies `self.muted | self.hidden_muted` to the Master audio bus.
    fn update_muted(&mut self) -> bool {
        let effective = self.effective_mute();
        self.resources.master_mute(effective);
        effective
    }
}

impl GraphwarAudioControl {
    /// Total `Rc<RefCell<GraphwarAudioControl>>` allocation size in bytes in the 64-bit live build.
    pub const RC_SIZE: usize = 0xf0;
    /// Size in bytes of the live `GraphwarAudioControl` struct payload.
    pub const SIZE: usize = Self::RC_SIZE - 0x18;
}

impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    fn enqueue(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData {
        self.queue.push(self.resources.create_effect(slot, value));
        EffectAudioData::from_slot(slot, value)
    }

    /// Enqueues an explosion, squash, or spark sound effect scheduled for `value` (`start_tick`).
    pub fn effect_info_event(&mut self, kind: u8, value: u32) -> EffectAudioData {
        let slot = slot_for_effect_kind(kind);
        self.enqueue(slot, value)
    }

    /// Alias for [`Self::effect_info_event`].
    pub fn on_effect_info(&mut self, kind: u8, value: u32) -> EffectAudioData {
        self.effect_info_event(kind, value)
    }

    /// Enqueues `pop.mp3` at `0.0 dB` with scheduled tick `0`.
    pub fn soldier_info_event(&mut self) -> EffectAudioData {
        self.enqueue(SoundSlot::Pop, 0)
    }

    /// Alias for [`Self::soldier_info_event`].
    pub fn on_soldier_info(&mut self) -> EffectAudioData {
        self.soldier_info_event()
    }

    /// Enqueues `unpop.mp3` at `-5.0 dB` with scheduled tick `0`.
    pub fn entity_removed_event(&mut self) -> EffectAudioData {
        self.enqueue(SoundSlot::Unpop, 0)
    }

    /// Alias for [`Self::entity_removed_event`].
    pub fn on_entity_removed(&mut self) -> EffectAudioData {
        self.entity_removed_event()
    }
}

impl<P, R> GraphwarAudioControl<P, R> {
    /// Clears all pending one-shot sound effects when `state == GAME_STATE_CLEAR`, returning the dropped count.
    pub fn game_state_event(&mut self, state: u8) -> usize {
        if state != GAME_STATE_CLEAR {
            return 0;
        }
        let dropped = self.queue.len();
        self.queue.clear();
        dropped
    }

    /// Alias for [`Self::game_state_event`].
    pub fn on_game_state_info(&mut self, state: u8) -> usize {
        self.game_state_event(state)
    }
}

impl<P: 'static, R: AudioOutput<P> + 'static> GraphwarAudioControl<P, R> {
    /// Registers the four audio event listeners on `backend` via `WeakCaller`.
    pub fn subscribe_to_events(
        weak: std::rc::Weak<std::cell::RefCell<Self>>,
        backend: &mut crate::graphwar_backend::GraphwarBackend,
    ) {
        use crate::weak_caller::WeakCaller;
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[0].name, move |ev| {
            WeakCaller::call(caller.clone(), Self::dispatch_effect_info, ev);
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[1].name, move |ev| {
            WeakCaller::call(
                caller.clone(),
                |audio, _| {
                    audio.soldier_info_event();
                },
                ev,
            );
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[2].name, move |ev| {
            WeakCaller::call(
                caller.clone(),
                |audio, _| {
                    audio.entity_removed_event();
                },
                ev,
            );
        });
        let caller = weak;
        backend.subscribe_to_event(SUBSCRIPTIONS[3].name, move |ev| {
            WeakCaller::call(caller.clone(), Self::on_game_state, ev);
        });
    }

    fn dispatch_effect_info(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
        let crate::graphwar_event::GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_type,
            start_tick,
            ..
        }) = event
        else {
            panic!()
        };
        self.effect_info_event(effect_type.code(), *start_tick);
    }

    fn on_game_state(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
        let crate::graphwar_event::GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state,
        }) = event
        else {
            panic!()
        };
        self.game_state_event(game_state.index());
    }
}

impl GraphwarAudioControl {
    /// Returns the number of stereo frames in a single `humm` generator buffer.
    pub const fn hum_frames_per_buffer() -> usize {
        HUM_FRAMES_PER_BUFFER
    }

    /// Normalizes a 16-bit signed PCM sample into `[-1.0, 1.0]` using [`PCM_FULL_SCALE`].
    pub fn normalize_pcm(sample: i16) -> f32 {
        f32::from(sample) / PCM_FULL_SCALE
    }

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

impl<P, R> GraphwarAudioControl<P, R> {
    /// Drives one frame of trajectory `humm` player synchronization, PCM synthesis, and one-shot playback.
    pub fn process_with_host<H: AudioControlHost<P> + ?Sized>(
        &mut self,
        host: &mut H,
    ) -> AudioProcessReport {
        let mut report = AudioProcessReport::default();
        if !host.has_game_client() {
            return report;
        }
        report.ran = true;
        Self::create_new_function_audios(host, &mut report);
        Self::pump_functions(host, &mut report);
        Self::process_effect_audio(&mut self.queue, host, &mut report);
        report
    }

    /// Spawns `humm` stream players for newly active trajectories and frees finished ones, even while paused.
    fn create_new_function_audios<H: AudioControlHost<P> + ?Sized>(
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        let now = host.now_tick();
        let active = host.active_functions_no_fade(now);
        for &id in &active {
            if !host.has_humm_player(id) {
                host.spawn_humm_player(id, now as f32);
                report.humm_spawned.push(id);
            }
        }
        host.retain_humm_players(&mut |id| {
            if active.contains(&id) {
                true
            } else {
                report.humm_freed.push(id);
                false
            }
        });
    }

    fn pump_functions<H: AudioControlHost<P> + ?Sized>(
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        if host.tick_override_nanos() == HUMM_RUNNING_NANOS {
            for id in host.humm_player_ids() {
                report.humm_frames_pushed += host.pump_humm_frames(id);
            }
        }
    }

    /// Starts at most one due one-shot effect per frame, then retains only future or still-playing entries.
    fn process_effect_audio<H: AudioControlHost<P> + ?Sized>(
        queue: &mut Vec<EffectAudioData<P>>,
        host: &mut H,
        report: &mut AudioProcessReport,
    ) {
        let now = host.now_tick();
        for (index, item) in queue.iter_mut().enumerate() {
            if now < item.value || host.is_effect_playing(index, &item.slot) || item.started {
                continue;
            }
            host.play_effect(index, item);
            item.started = true;
            report.effects_started += 1;
            break;
        }

        let mut kept = 0;
        queue.retain_mut(|item| {
            if now < item.value || host.is_effect_playing(kept, &item.slot) {
                kept += 1;
                true
            } else {
                host.free_effect(kept, &mut item.slot);
                report.effects_freed += 1;
                false
            }
        });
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

/// Computes the pitch-modulated `humm.wav` phase step from two consecutive trajectory points:
/// `((cur.y / 15.0) + (2.0 / (exp(-0.5 * slope) + 1.0) - 1.0)) * 0.2 + 1.0`.
pub fn humm_phase_step(prev: (f64, f64), cur: (f64, f64)) -> f32 {
    let slope = ((cur.1 - prev.1) / (cur.0 - prev.0)) as f32;
    let sigmoid = 2.0_f32 / ((HUM_SLOPE_SCALE * slope).exp() + 1.0_f32) - 1.0_f32;
    ((cur.1 as f32 / HUM_HEIGHT_DIVISOR) + sigmoid) * HUM_MOD_DEPTH + 1.0_f32
}

/// Linearly interpolates `i16` PCM samples with wrap-around and normalizes by [`PCM_FULL_SCALE`].
pub fn sample_humm_pcm_i16(samples: &[i16], phase: f32) -> f32 {
    let len = samples.len();
    if len == 0 {
        return 0.0;
    }
    let idx = (phase.max(0.0) as usize) % len;
    let frac = (phase - phase.trunc()).abs();
    let next = if idx + 1 == len { 0 } else { idx + 1 };
    let s0 = GraphwarAudioControl::normalize_pcm(samples[idx]);
    let s1 = GraphwarAudioControl::normalize_pcm(samples[next]);
    (1.0_f32 - frac) * s0 + frac * s1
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
        let pt_idx =
            (((t - active_tick as f32).max(0.0) * HUM_POINTS_PER_TICK) as usize).min(points.len());
        if pt_idx < 2 {
            continue;
        }
        let step = humm_phase_step(points[pt_idx - 2], points[pt_idx - 1]);
        state.phase += step;
        let v = sample_humm_pcm_i16(samples, state.phase);
        out.push((v, v));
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

/// Expands a `res://sounds/<file>` path into `[res_path, "{assets_root}/sounds/<file>"]` fallback candidates.
pub fn audio_asset_candidates(assets_root: &str, res_path: &str) -> Vec<String> {
    let rel = res_path.strip_prefix("res://").unwrap_or(res_path);
    vec![res_path.to_string(), format!("{assets_root}/{rel}")]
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

/// Live Godot audio integration backing [`GraphwarAudioControl`].
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    use godot::classes::{
        AudioServer, AudioStream, AudioStreamGenerator, AudioStreamGeneratorPlayback,
        AudioStreamPlayer, Button, FileAccess, Node, ResourceLoader,
    };
    use godot::meta::GodotType;
    use godot::obj::Singleton;
    use godot::prelude::*;

    use super::{
        audio_asset_candidates, synthesize_humm_frames_i16, AudioControlHost, AudioOutput,
        AudioProcessReport, EffectAudioData, GraphwarAudioControl, HummStreamState, SoundSlot,
        HUMM_RUNNING_NANOS, HUM_BUFFER_LENGTH, HUM_MIX_RATE, MASTER_BUS, SFX_HUMM,
    };
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    const DEFAULT_ASSETS_ROOT: &str = "res://assets";
    // Store nullable FFI handles directly so Option<Gd<T>> does not add an extra discriminant word.
    type Stream = <Option<Gd<AudioStream>> as GodotType>::Ffi;
    type MuteButton = <Option<Gd<Button>> as GodotType>::Ffi;

    /// Owned wrapper around `Gd<AudioStreamPlayer>` that calls `queue_free()` on drop.
    #[repr(transparent)]
    pub struct Player(Gd<AudioStreamPlayer>);

    impl Drop for Player {
        fn drop(&mut self) {
            if self.0.is_instance_valid() {
                self.0.queue_free();
            }
        }
    }

    pub type GodotAudioControl = GraphwarAudioControl<Player, AudioResources>;

    /// Per-trajectory `AudioStreamGenerator` player and phase state.
    #[repr(C)]
    struct FunctionAudioData {
        pcm: Rc<Vec<i16>>,
        phase: f32,
        player: Gd<AudioStreamPlayer>,
        base_tick: f32,
        sample_tick_offset: f32,
    }

    impl FunctionAudioData {
        fn push(&mut self, active_tick: u32, points: &[(f64, f64)]) -> usize {
            let Some(pb) = self.player.get_stream_playback() else {
                return 0;
            };
            let Ok(mut pb) = pb.try_cast::<AudioStreamGeneratorPlayback>() else {
                return 0;
            };
            let mut state = HummStreamState {
                phase: self.phase,
                base_tick: self.base_tick,
                sample_tick_offset: self.sample_tick_offset,
            };
            let available = pb.get_frames_available().max(0) as usize;
            let frames =
                synthesize_humm_frames_i16(&self.pcm, points, active_tick, &mut state, available);
            self.phase = state.phase;
            self.sample_tick_offset = state.sample_tick_offset;
            let mut packed = PackedVector2Array::new();
            packed.resize(frames.len());
            for (i, (l, r)) in frames.iter().enumerate() {
                packed[i] = Vector2::new(*l, *r);
            }
            // push_buffer is invoked unconditionally, even when zero frames are available.
            pb.push_buffer(&packed);
            frames.len()
        }
    }

    impl Drop for FunctionAudioData {
        fn drop(&mut self) {
            if self.player.is_instance_valid() {
                self.player.queue_free();
            }
        }
    }

    impl EffectAudioData<Player> {
        /// Allocates an `AudioStreamPlayer`, attaches it to `parent`, assigns `stream`, and sets `gain`.
        fn new(
            parent: &mut Gd<Node>,
            stream: Option<&Gd<AudioStream>>,
            gain: f32,
            value: u32,
        ) -> Self {
            let mut slot = AudioStreamPlayer::new_alloc();
            parent.add_child(&slot);
            if let Some(stream) = stream {
                slot.set_stream(stream);
            }
            slot.set_volume_db(gain);
            Self {
                slot: Player(slot),
                value,
                started: false,
            }
        }
    }

    /// Trajectory snapshot used by standalone audio verification probes.
    #[derive(Debug, Clone)]
    pub struct ActiveFunctionSnapshot {
        pub id: u32,
        pub active_tick: u32,
        pub points: Vec<(f64, f64)>,
    }

    /// Diagnostic record emitted when a queued one-shot `AudioStreamPlayer` begins playing.
    #[derive(Debug, Clone, Copy, PartialEq)]
    pub struct AudioPlayedRecord {
        pub slot: SoundSlot,
        pub event: &'static str,
        pub start_tick: u32,
        pub played_tick: u32,
        pub volume_db: f32,
    }

    /// Godot handles and loaded audio streams stored inline inside [`GodotAudioControl`].
    #[repr(C)]
    pub struct AudioResources {
        weak_self: std::rc::Weak<RefCell<GodotAudioControl>>,
        loader: Rc<RefCell<GodotTextureLoader>>,
        humm_players: HashMap<u32, FunctionAudioData>,
        humm_pcm: Rc<Vec<i16>>,
        parent: Gd<Node>,
        mute_button: MuteButton,
        slot_streams: [Stream; 5],
    }

    impl AudioResources {
        fn slot_of(&self, player: &Gd<AudioStreamPlayer>) -> Option<SoundSlot> {
            let stream = player.get_stream()?;
            let i = self
                .slot_streams
                .iter()
                .position(|s| GodotAudioControl::stream_handle(s).as_ref() == Some(&stream))?;
            Some(SoundSlot::ALL[i])
        }
    }

    impl AudioOutput<Player> for AudioResources {
        fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData<Player> {
            let index = GodotAudioControl::slot_index(slot);
            let stream = GodotAudioControl::stream_handle(&self.slot_streams[index]);
            EffectAudioData::<Player>::new(
                &mut self.parent,
                stream.as_ref(),
                slot.volume_db(),
                value,
            )
        }

        fn master_mute(&mut self, muted: bool) {
            GodotAudioControl::apply_master_bus_mute(muted);
        }

        fn mute_icon(&mut self, muted: bool) {
            // Keep the texture loader borrow alive until set_button_icon finishes.
            let loader = self.loader.borrow();
            let icon = loader.get_mute_button_texture(&muted);
            if let (Some(mut button), Some(icon)) = (
                Option::<Gd<Button>>::from_ffi(self.mute_button.clone()),
                icon,
            ) {
                if button.is_instance_valid() {
                    button.set_button_icon(&icon);
                }
            }
        }
    }

    // Debug gdext bindings may add tracking fields to Gd<T>; release layout assumes 16-byte handles.
    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let handle = size_of::<Gd<AudioStreamPlayer>>();
        let start = offset_of!(GodotAudioControl, resources);
        assert!(start == 0x18);
        assert!(start + offset_of!(AudioResources, loader) == 0x20);
        assert!(start + offset_of!(AudioResources, humm_players) == 0x28);
        assert!(start + offset_of!(AudioResources, humm_pcm) == 0x58);
        assert!(start + offset_of!(AudioResources, parent) == 0x60);
        assert!(offset_of!(EffectAudioData<Player>, value) == handle);
        assert!(offset_of!(EffectAudioData<Player>, started) == handle + 4);
        assert!(size_of::<EffectAudioData<Player>>() == handle + 8);
        assert!(offset_of!(FunctionAudioData, phase) == 8);
        assert!(offset_of!(FunctionAudioData, player) == 16);
        assert!(offset_of!(FunctionAudioData, base_tick) == 16 + handle);
        assert!(size_of::<FunctionAudioData>() == 24 + handle);
        assert!(start + offset_of!(AudioResources, mute_button) == 0x60 + handle);
        assert!(start + offset_of!(AudioResources, slot_streams) == 0x60 + 2 * handle);
        assert!(offset_of!(GodotAudioControl, muted) == 0x60 + 7 * handle);
        assert!(offset_of!(GodotAudioControl, hidden_muted) == 0x61 + 7 * handle);
        if !cfg!(debug_assertions) || handle == 16 {
            assert!(handle == 16);
            assert!(size_of::<GodotAudioControl>() == GraphwarAudioControl::SIZE);
        }
    };

    impl GraphwarAudioControl<Player, AudioResources> {
        /// Returns `(field_name, byte_offset, byte_size)` for all 10 flattened controller fields.
        pub const fn field_layout() -> [(&'static str, usize, usize); 10] {
            use std::mem::{offset_of, size_of};
            let res = offset_of!(Self, resources);
            [
                (
                    "queue",
                    offset_of!(Self, queue),
                    size_of::<Vec<EffectAudioData<Player>>>(),
                ),
                (
                    "weak_self",
                    res + offset_of!(AudioResources, weak_self),
                    size_of::<std::rc::Weak<RefCell<Self>>>(),
                ),
                (
                    "loader",
                    res + offset_of!(AudioResources, loader),
                    size_of::<Rc<RefCell<GodotTextureLoader>>>(),
                ),
                (
                    "humm_players",
                    res + offset_of!(AudioResources, humm_players),
                    size_of::<HashMap<u32, FunctionAudioData>>(),
                ),
                (
                    "humm_pcm",
                    res + offset_of!(AudioResources, humm_pcm),
                    size_of::<Rc<Vec<i16>>>(),
                ),
                (
                    "parent",
                    res + offset_of!(AudioResources, parent),
                    size_of::<Gd<Node>>(),
                ),
                (
                    "mute_button",
                    res + offset_of!(AudioResources, mute_button),
                    size_of::<MuteButton>(),
                ),
                (
                    "slot_streams",
                    res + offset_of!(AudioResources, slot_streams),
                    size_of::<[Stream; 5]>(),
                ),
                ("muted", offset_of!(Self, muted), size_of::<bool>()),
                (
                    "hidden_muted",
                    offset_of!(Self, hidden_muted),
                    size_of::<bool>(),
                ),
            ]
        }

        /// Loads all six audio assets, constructs the live controller, and subscribes to `backend` events.
        pub fn new(
            backend: Option<&mut GraphwarBackend>,
            parent: Gd<Node>,
            loader: Rc<RefCell<GodotTextureLoader>>,
            mute_button: Option<Gd<Button>>,
            assets_root: Option<&str>,
        ) -> Rc<RefCell<Self>> {
            let root = assets_root.unwrap_or(DEFAULT_ASSETS_ROOT);
            let mut resources = ResourceLoader::singleton();
            let slot_streams = SoundSlot::ALL.map(|slot| {
                audio_asset_candidates(root, slot.path())
                    .into_iter()
                    .find_map(|path| {
                        if !FileAccess::file_exists(&path) || !resources.exists(&path) {
                            return None;
                        }
                        resources.load(&path)?.try_cast::<AudioStream>().ok()
                    })
            });
            let mut samples = Vec::new();
            for path in audio_asset_candidates(root, SFX_HUMM) {
                if FileAccess::file_exists(&path) {
                    let bytes = FileAccess::get_file_as_bytes(&path);
                    if let Ok(pcm) = crate::_scaffold::audio_wav::decode_wav_i16(bytes.as_slice()) {
                        samples = pcm.samples;
                        break;
                    }
                }
            }
            let control = Rc::new_cyclic(|this| {
                let resources = AudioResources {
                    weak_self: this.clone(),
                    loader,
                    humm_players: HashMap::new(),
                    humm_pcm: Rc::new(samples),
                    parent,
                    mute_button: mute_button.into_ffi(),
                    slot_streams: slot_streams.map(GodotType::into_ffi),
                };
                RefCell::new(Self::with_resources(resources))
            });
            if let Some(backend) = backend {
                Self::subscribe_to_events(control.borrow().resources.weak_self.clone(), backend);
            }
            control
        }

        pub fn missing_assets(&self) -> Vec<String> {
            let mut paths: Vec<_> = SoundSlot::ALL
                .into_iter()
                .filter(|s| !self.slot_loaded(*s))
                .map(|s| s.path().to_owned())
                .collect();
            if !self.humm_loaded() {
                paths.push(SFX_HUMM.to_owned());
            }
            paths
        }

        fn stream(&self, slot: SoundSlot) -> Option<Gd<AudioStream>> {
            Self::stream_handle(&self.resources.slot_streams[Self::slot_index(slot)])
        }

        fn stream_handle(stream: &Stream) -> Option<Gd<AudioStream>> {
            Option::<Gd<AudioStream>>::from_ffi(stream.clone())
        }

        pub fn slot_loaded(&self, slot: SoundSlot) -> bool {
            self.stream(slot).is_some()
        }

        pub fn humm_loaded(&self) -> bool {
            !self.resources.humm_pcm.is_empty()
        }

        pub fn humm_sample_count(&self) -> usize {
            self.resources.humm_pcm.len()
        }

        pub fn loaded_asset_count(&self) -> usize {
            SoundSlot::ALL
                .iter()
                .filter(|s| self.slot_loaded(**s))
                .count()
                + usize::from(self.humm_loaded())
        }

        pub fn has_active_humm_players(&self) -> bool {
            !self.resources.humm_players.is_empty()
        }

        pub fn active_effect_player_volumes(&self) -> Vec<(SoundSlot, f32)> {
            self.queue
                .iter()
                .filter_map(|data| {
                    let p = &data.slot.0;
                    if !p.is_instance_valid() {
                        return None;
                    }
                    Some((self.resources.slot_of(p)?, p.get_volume_db()))
                })
                .collect()
        }

        pub fn stop_all(&mut self) {
            for mut item in self.queue.drain(..) {
                if item.slot.0.is_instance_valid() {
                    item.slot.0.stop();
                }
            }
            for entry in self.resources.humm_players.values_mut() {
                if entry.player.is_instance_valid() {
                    entry.player.stop();
                }
            }
            self.resources.humm_players.clear();
        }

        fn slot_index(slot: SoundSlot) -> usize {
            (slot.offset() - 0x80) / 0x10
        }

        fn apply_master_bus_mute(muted: bool) {
            let mut server = AudioServer::singleton();
            let bus = server.get_bus_index(MASTER_BUS);
            if bus >= 0 {
                server.set_bus_mute(bus, muted);
            }
        }

        /// Runs one frame of audio updates with staged `RefCell` borrows matching the client module container.
        pub fn process(
            &mut self,
            backend: &GraphwarBackend,
            manual_tick: Option<u32>,
            manual: &[ActiveFunctionSnapshot],
            played: &mut Vec<AudioPlayedRecord>,
        ) -> AudioProcessReport {
            let mut report = AudioProcessReport::default();
            let client = backend.client.as_ref();
            if client.is_none() && manual_tick.is_none() {
                return report;
            }
            report.ran = true;
            let functions = || client.map(|c| c.get_module::<GraphwarFunctionManager>());
            let clock = || client.map(|c| c.get_module::<GraphwarTickHandler>());

            // Hold shared borrows of FunctionManager and TickHandler through player creation and cleanup.
            {
                let fm = functions();
                let fm = fm.as_ref().map(|m| m.borrow());
                let th = clock();
                let time = th.as_ref().map(|t| t.borrow());
                let mut host = LiveAudioHostAdapter {
                    resources: &mut self.resources,
                    functions: fm.as_deref(),
                    now: manual_tick.unwrap_or_else(|| time.as_ref().unwrap().current_tick()),
                    nanos: HUMM_RUNNING_NANOS,
                    manual,
                    played,
                };
                Self::create_new_function_audios(&mut host, &mut report);
            }

            // Release the TickHandler Ref borrow immediately after reading pause state.
            {
                let fm = functions();
                let fm = fm.as_ref().map(|m| m.borrow());
                let th = clock();
                let paused = manual_tick.is_none() && th.as_ref().unwrap().borrow().is_paused();
                let mut host = LiveAudioHostAdapter {
                    resources: &mut self.resources,
                    functions: fm.as_deref(),
                    now: 0,
                    nanos: if paused { 0 } else { HUMM_RUNNING_NANOS },
                    manual,
                    played,
                };
                Self::pump_functions(&mut host, &mut report);
            }

            // Re-query the current tick for one-shot effect scheduling without borrowing FunctionManager.
            let th = clock();
            let time = th.as_ref().map(|t| t.borrow());
            let mut host = LiveAudioHostAdapter {
                resources: &mut self.resources,
                functions: None,
                now: manual_tick.unwrap_or_else(|| time.as_ref().unwrap().current_tick()),
                nanos: HUMM_RUNNING_NANOS,
                manual,
                played,
            };
            Self::process_effect_audio(&mut self.queue, &mut host, &mut report);
            report
        }
    }

    struct LiveAudioHostAdapter<'a> {
        resources: &'a mut AudioResources,
        now: u32,
        nanos: u32,
        functions: Option<&'a GraphwarFunctionManager>,
        manual: &'a [ActiveFunctionSnapshot],
        played: &'a mut Vec<AudioPlayedRecord>,
    }

    impl AudioControlHost<Player> for LiveAudioHostAdapter<'_> {
        fn has_game_client(&self) -> bool {
            true
        }

        fn now_tick(&self) -> u32 {
            self.now
        }

        fn tick_override_nanos(&self) -> u32 {
            self.nanos
        }

        fn active_functions_no_fade(&self, now_tick: u32) -> Vec<u32> {
            let mut ids = self
                .functions
                .as_ref()
                .map(|f| f.get_active_functions_on_tick_no_fade(now_tick))
                .unwrap_or_default();
            for f in self.manual {
                if !ids.contains(&f.id) {
                    ids.push(f.id);
                }
            }
            ids
        }

        fn has_humm_player(&self, id: u32) -> bool {
            self.resources.humm_players.contains_key(&id)
        }

        fn humm_player_ids(&self) -> Vec<u32> {
            self.resources.humm_players.keys().copied().collect()
        }

        fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
            let mut player = AudioStreamPlayer::new_alloc();
            self.resources.parent.add_child(&player);
            let mut gen = AudioStreamGenerator::new_gd();
            gen.set_mix_rate(HUM_MIX_RATE);
            gen.set_buffer_length(HUM_BUFFER_LENGTH);
            player.set_stream(&gen);
            player.play();
            self.resources.humm_players.insert(
                id,
                FunctionAudioData {
                    pcm: self.resources.humm_pcm.clone(),
                    phase: 0.0,
                    player,
                    base_tick,
                    sample_tick_offset: 0.0,
                },
            );
        }

        fn free_humm_player(&mut self, id: u32) {
            self.resources.humm_players.remove(&id);
        }

        fn retain_humm_players(&mut self, keep: &mut dyn FnMut(u32) -> bool) {
            self.resources.humm_players.retain(|&id, _| keep(id));
        }

        fn pump_humm_frames(&mut self, id: u32) -> usize {
            let Some(entry) = self.resources.humm_players.get_mut(&id) else {
                return 0;
            };
            if let Some(f) = self.manual.iter().find(|f| f.id == id) {
                return entry.push(f.active_tick, &f.points);
            }
            let Some(fm) = &self.functions else { return 0 };
            let data = fm.data.lock().unwrap();
            let Some(tick) = data.get_function_active_tick(id) else {
                return 0;
            };
            let Some(points) = data.get_function_points(id) else {
                return 0;
            };
            entry.push(tick, points)
        }

        fn is_effect_playing(&self, _: usize, slot: &Player) -> bool {
            slot.0.is_instance_valid() && slot.0.is_playing()
        }

        fn play_effect(&mut self, _: usize, data: &mut EffectAudioData<Player>) {
            let p = &mut data.slot.0;
            if !p.is_instance_valid() || p.get_stream().is_none() {
                return;
            }
            p.play();
            if let Some(slot) = self.resources.slot_of(p) {
                let event = match slot {
                    SoundSlot::Pop => "soldier_info_event",
                    SoundSlot::Unpop => "entity_removed_event",
                    _ => "effect_info_event",
                };
                self.played.push(AudioPlayedRecord {
                    slot,
                    event,
                    start_tick: data.value,
                    played_tick: self.now,
                    volume_db: p.get_volume_db(),
                });
            }
        }

        fn free_effect(&mut self, _: usize, _: &mut Player) {
            // Player's Drop implementation calls queue_free() when retain_mut removes the entry.
        }

        fn set_master_bus_mute(&mut self, muted: bool) {
            GodotAudioControl::apply_master_bus_mute(muted);
        }

        fn set_mute_button_icon(&mut self, muted: bool) {
            self.resources.mute_icon(muted);
        }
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_audio_control__inline_tests.rs"]
mod inline_tests;
