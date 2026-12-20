//! Client audio controller managing event-triggered one-shot sound effects, pitch-modulated
//! `humm.wav` trajectory streaming, and Master bus mute state.

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_game_state_manager::GraphwarGameState;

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

/// Godot audio bus name controlled by mute toggles.
pub const MASTER_BUS: &str = "Master";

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

impl<P, R> GraphwarAudioControl<P, R> {
    pub fn with_resources(resources: R) -> Self {
        Self {
            queue: Vec::new(),
            resources,
            muted: false,
            hidden_muted: false,
        }
    }

    /// Returns `true` when either user mute or hidden mute is active.
    pub fn effective_mute(&self) -> bool {
        self.muted | self.hidden_muted
    }
}

impl GraphwarAudioControl {
    /// Total `Rc<RefCell<GraphwarAudioControl>>` allocation size in bytes in the 64-bit live build.
    pub const RC_SIZE: usize = 0xf0;
    /// Size in bytes of the live `GraphwarAudioControl` struct payload.
    pub const SIZE: usize = Self::RC_SIZE - 0x18;
}

impl GraphwarAudioControl {
    /// Returns the number of stereo frames in a single `humm` generator buffer.
    pub const fn hum_frames_per_buffer() -> usize {
        HUM_FRAMES_PER_BUFFER
    }

    /// Scale signed PCM by [`PCM_FULL_SCALE`].
    pub fn normalize_pcm(sample: i16) -> f32 {
        f32::from(sample) / PCM_FULL_SCALE
    }
}

trait AudioPlayers<P> {
    fn has_humm_player(&self, id: u32) -> bool;
    fn spawn_humm_player(&mut self, id: u32, base_tick: f32);
    fn retain_humm_players(&mut self, active: &[u32]);
    fn is_effect_playing(&self, index: usize, slot: &P) -> bool;
    fn play_effect(&mut self, index: usize, data: &mut EffectAudioData<P>, now: u32);
    fn free_effect(&mut self, _index: usize, _slot: &mut P) {}
}

impl<P, R> GraphwarAudioControl<P, R> {
    /// Keep generators in sync with moving trajectories, including while paused.
    fn create_new_function_audios(players: &mut impl AudioPlayers<P>, active: &[u32], now: u32) {
        for &id in active {
            if !players.has_humm_player(id) {
                players.spawn_humm_player(id, now as f32);
            }
        }
        players.retain_humm_players(active);
    }

    /// Start one due effect and discard the rest unless already playing.
    fn process_effect_audio(
        queue: &mut Vec<EffectAudioData<P>>,
        players: &mut impl AudioPlayers<P>,
        now: u32,
    ) {
        for (index, item) in queue.iter_mut().enumerate() {
            if now < item.value || players.is_effect_playing(index, &item.slot) || item.started {
                continue;
            }
            players.play_effect(index, item, now);
            item.started = true;
            break;
        }

        let mut kept = 0;
        queue.retain_mut(|item| {
            if now < item.value || players.is_effect_playing(kept, &item.slot) {
                kept += 1;
                true
            } else {
                players.free_effect(kept, &mut item.slot);
                false
            }
        });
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

fn humm_sample(
    samples: &[i16],
    phase: &mut f32,
    t: f32,
    points: &[(f64, f64)],
    active_tick: u32,
) -> Option<f32> {
    let end = (((t - active_tick as f32) * HUM_POINTS_PER_TICK) as usize).min(points.len());
    if end < 2 {
        return None;
    }
    *phase += humm_phase_step(points[end - 2], points[end - 1]);
    Some(sample_humm_pcm_i16(samples, *phase))
}

/// Expands a `res://sounds/<file>` path into `[res_path, "{assets_root}/sounds/<file>"]` fallback candidates.
pub fn audio_asset_candidates(assets_root: &str, res_path: &str) -> Vec<String> {
    let rel = res_path.strip_prefix("res://").unwrap_or(res_path);
    vec![res_path.to_string(), format!("{assets_root}/{rel}")]
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/audio_control_host.rs");

/// Live Godot audio integration backing [`GraphwarAudioControl`].
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    use godot::classes::{
        AudioServer, AudioStreamGenerator, AudioStreamGeneratorPlayback, AudioStreamMp3,
        AudioStreamPlayer, Button, FileAccess, Node,
    };
    use godot::obj::Singleton;
    use godot::prelude::*;

    use super::{
        audio_asset_candidates, humm_sample, AudioOutput, AudioPlayers, EffectAudioData,
        GraphwarAudioControl, SoundSlot, HUM_BUFFER_LENGTH, HUM_MIX_RATE, HUM_TICKS_PER_SAMPLE,
        MASTER_BUS, MUTE_BUTTON_NODE, SFX_HUMM,
    };
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_texture_loader::GodotTextureLoader;

    const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    fn sound_path(path: &str) -> String {
        // Extracted projects keep the original sound paths under assets/.
        audio_asset_candidates(DEFAULT_ASSETS_ROOT, path)
            .into_iter()
            .find(|candidate| FileAccess::file_exists(candidate))
            .unwrap_or_else(|| path.to_owned())
    }

    #[inline]
    fn read_humm(bytes: &[u8]) -> Vec<i16> {
        let reader = hound::WavReader::new(bytes);
        if let Err(ref e) = reader {
            dbg!("{:?}", e);
        }
        reader
            .unwrap()
            .samples::<i16>()
            .map(Result::unwrap)
            .collect()
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/audio_wav.rs");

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
    pub(super) struct FunctionAudioData {
        pcm: Rc<Vec<i16>>,
        phase: f32,
        pub(super) player: Gd<AudioStreamPlayer>,
        base_tick: f32,
        sample_tick_offset: f32,
    }

    impl FunctionAudioData {
        pub(super) fn push<'a>(
            &mut self,
            playback: &mut Gd<AudioStreamGeneratorPlayback>,
            trajectory: impl Fn() -> Option<(&'a [(f64, f64)], u32)>,
        ) {
            let mut packed = PackedVector2Array::new();
            let available = usize::try_from(playback.get_frames_available()).unwrap();
            for _ in 0..available {
                self.sample_tick_offset += HUM_TICKS_PER_SAMPLE;
                let t = self.base_tick + self.sample_tick_offset;
                let Some((points, tick)) = trajectory() else {
                    continue;
                };
                if let Some(v) = humm_sample(&self.pcm, &mut self.phase, t, points, tick) {
                    packed.push(Vector2::new(v, v));
                }
            }
            playback.push_buffer(&packed);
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
        fn new(parent: &mut Gd<Node>, stream: Gd<AudioStreamMp3>, gain: f32, value: u32) -> Self {
            let mut slot = AudioStreamPlayer::new_alloc();
            parent.add_child(&slot);
            slot.set_stream(&stream);
            slot.set_volume_db(gain);
            Self {
                slot: Player(slot),
                value,
                started: false,
            }
        }
    }

    /// Godot handles and loaded audio streams stored inline inside [`GodotAudioControl`].
    #[repr(C)]
    pub struct AudioResources {
        weak_self: std::rc::Weak<RefCell<GodotAudioControl>>,
        loader: Rc<RefCell<GodotTextureLoader>>,
        pub(super) humm_players: HashMap<u32, FunctionAudioData>,
        humm_pcm: Rc<Vec<i16>>,
        parent: Gd<Node>,
        mute_button: Gd<Button>,
        slot_streams: [Gd<AudioStreamMp3>; 5],
    }

    impl AudioOutput<Player> for AudioResources {
        fn create_effect(&mut self, slot: SoundSlot, value: u32) -> EffectAudioData<Player> {
            let index = GodotAudioControl::slot_index(slot);
            EffectAudioData::<Player>::new(
                &mut self.parent,
                self.slot_streams[index].clone(),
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
            if let Some(icon) = loader.get_mute_button_texture(&muted) {
                self.mute_button.set_button_icon(&icon);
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
        /// Loads the effect streams and PCM before registering the four backend listeners.
        pub fn new(
            parent: Gd<Node>,
            backend: &mut GraphwarBackend,
            loader: Rc<RefCell<GodotTextureLoader>>,
        ) -> Rc<RefCell<Self>> {
            let slot_streams =
                SoundSlot::ALL.map(|slot| load::<AudioStreamMp3>(&sound_path(slot.path())));
            let wav = FileAccess::get_file_as_bytes(&sound_path(SFX_HUMM));
            let humm_pcm = Rc::new(read_humm(wav.as_slice()));
            let control = Rc::new_cyclic(|this| {
                let resources = AudioResources {
                    weak_self: this.clone(),
                    loader,
                    parent: parent.clone(),
                    mute_button: GraphwarNodes::get_node_by_name::<Button>(
                        parent.clone(),
                        MUTE_BUTTON_NODE,
                    )
                    .unwrap(),
                    humm_players: HashMap::new(),
                    humm_pcm,
                    slot_streams,
                };
                RefCell::new(Self::with_resources(resources))
            });
            Self::subscribe_to_events(&control.borrow_mut().resources.weak_self, backend);
            control
        }

        fn slot_index(slot: SoundSlot) -> usize {
            (slot.offset() - 0x80) / 0x10
        }

        fn apply_master_bus_mute(muted: bool) {
            let mut server = AudioServer::singleton();
            let bus = server.get_bus_index(MASTER_BUS);
            server.set_bus_mute(bus, muted);
        }
    }

    impl AudioPlayers<Player> for AudioResources {
        fn has_humm_player(&self, id: u32) -> bool {
            self.humm_players.contains_key(&id)
        }

        fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
            let mut player = AudioStreamPlayer::new_alloc();
            self.parent.add_child(&player);
            let mut gen = AudioStreamGenerator::new_gd();
            gen.set_mix_rate(HUM_MIX_RATE);
            gen.set_buffer_length(HUM_BUFFER_LENGTH);
            player.set_stream(&gen);
            player.play();
            self.humm_players.insert(
                id,
                FunctionAudioData {
                    pcm: self.humm_pcm.clone(),
                    phase: 0.0,
                    player,
                    base_tick,
                    sample_tick_offset: 0.0,
                },
            );
        }

        fn retain_humm_players(&mut self, active: &[u32]) {
            self.humm_players.retain(|id, _| active.contains(id));
        }

        fn is_effect_playing(&self, _: usize, slot: &Player) -> bool {
            slot.0.is_playing()
        }

        fn play_effect(&mut self, _: usize, data: &mut EffectAudioData<Player>, _now: u32) {
            data.slot.0.play();
            #[cfg(not(feature = "player-build"))]
            self.record_effect(data, _now);
        }
    }
}

impl<P: 'static, R: AudioOutput<P> + 'static> GraphwarAudioControl<P, R> {
    /// Subscribe the four weak callbacks in registration order.
    pub fn subscribe_to_events(
        weak: &std::rc::Weak<std::cell::RefCell<Self>>,
        backend: &mut GraphwarBackend,
    ) {
        use crate::weak_caller::WeakCaller;

        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[0].name, move |event| {
            WeakCaller::call(caller.clone(), Self::effect_info_event, event);
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[1].name, move |event| {
            WeakCaller::call(caller.clone(), Self::soldier_info_event, event);
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[2].name, move |event| {
            WeakCaller::call(caller.clone(), Self::entity_removed_event, event);
        });
        let caller = weak.clone();
        backend.subscribe_to_event(SUBSCRIPTIONS[3].name, move |event| {
            WeakCaller::call(caller.clone(), Self::game_state_event, event);
        });
    }
}

impl<P, R: AudioOutput<P>> GraphwarAudioControl<P, R> {
    pub fn effect_info_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EffectInfo(effect) = event else {
            panic!()
        };
        let slot = slot_for_effect_kind(effect.effect_type.code());
        self.queue
            .push(self.resources.create_effect(slot, effect.start_tick));
    }

    pub fn soldier_info_event(&mut self, _event: &GraphwarEvent) {
        self.queue
            .push(self.resources.create_effect(SoundSlot::Pop, 0));
    }

    pub fn entity_removed_event(&mut self, _event: &GraphwarEvent) {
        self.queue
            .push(self.resources.create_effect(SoundSlot::Unpop, 0));
    }

    pub fn game_state_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::GameStateInfo(state) = event else {
            panic!()
        };
        if state.game_state == GraphwarGameState::Setup {
            self.queue.clear();
        }
    }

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

#[cfg(feature = "gdext-bindings")]
impl GraphwarAudioControl<godot_host::Player, godot_host::AudioResources> {
    /// Synchronize players, fill running generators, then start due effects.
    pub fn process(&mut self, backend: &GraphwarBackend) {
        use crate::graphwar_function_manager::GraphwarFunctionManager;
        use crate::graphwar_tick_handler::GraphwarTickHandler;
        use godot::classes::AudioStreamGeneratorPlayback;
        let Some(client) = &backend.client else {
            return;
        };
        {
            let functions = client.get_module::<GraphwarFunctionManager>();
            let functions = functions.borrow();
            let clock = client.get_module::<GraphwarTickHandler>();
            let clock = clock.borrow();
            let now = clock.current_tick();
            let active = functions.get_active_functions_on_tick_no_fade(now);
            Self::create_new_function_audios(&mut self.resources, &active, now);
        }
        {
            let functions = client.get_module::<GraphwarFunctionManager>();
            let functions = functions.borrow();
            let clock = client.get_module::<GraphwarTickHandler>();
            if !clock.borrow().is_paused() {
                for (&id, entry) in &mut self.resources.humm_players {
                    let Some(playback) = entry.player.get_stream_playback() else {
                        continue;
                    };
                    let mut playback = playback.cast::<AudioStreamGeneratorPlayback>();
                    let data = functions.get_data();
                    let data = data.lock().unwrap();
                    entry.push(&mut playback, || {
                        Some((
                            data.get_function_points(id)?,
                            data.get_function_active_tick(id)?,
                        ))
                    });
                }
            }
        }
        let clock = client.get_module::<GraphwarTickHandler>();
        let clock = clock.borrow();
        Self::process_effect_audio(&mut self.queue, &mut self.resources, clock.current_tick());
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_audio_control__inline_tests.rs"]
mod inline_tests;
