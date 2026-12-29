//! Dev-only pure-observation diagnostics sidecar for `LiveGameClient`, excluded from `player-build`.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};

use crate::_scaffold::plane_events::PlaneEvents;
use crate::_scaffold::receive_probe::ReceiveProbe;
use crate::_scaffold::live_runtime::{
    flush_receive_summary, observe_dispatched_event, LiveEffectSpawn, ReceiveSummary,
};
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_recorder::EventInfo;
use crate::_scaffold::replay::probe::{Observer, Subscription};
use std::rc::Rc;

#[derive(Default)]
pub(crate) struct LiveClientDiagnostics {
    pub(crate) frames_received: u64,
    pub(crate) frames_sent: u64,
    pub(crate) ticks_processed: u64,
    pub(crate) state_sync_seen: HashSet<u16>,
    pub(crate) event_counts: HashMap<String, u32>,
    pub(crate) last_function_points: Option<(u32, f64, f64, f64)>,
    pub(crate) last_corrected_function: String,
    pub(crate) effect_spawn_counts: HashMap<String, u32>,
    pub(crate) last_effect_pos: Option<(f64, f64)>,
    pub(crate) last_fired_expression: String,
    pub(crate) last_fired_soldier: Option<u32>,
    pub(crate) current_obstacles: Vec<(f64, f64, f64)>,
    pub(crate) pending_effect_spawns: Vec<LiveEffectSpawn>,
    pub(crate) pending_chat_messages: Vec<(u32, String)>,
    pub(crate) dead_since_tick: HashMap<u32, u32>,
    pub(crate) replay_probe: Option<Subscription>,
    #[cfg(test)]
    pub(crate) replay_deliveries: Vec<crate::_scaffold::replay::player_truth::Delivery>,
    pub(crate) receive_probe: Option<ReceiveProbe>,
    pub(crate) plane_events: Option<PlaneEvents>,
}

struct ReplayStats(Rc<RefCell<ReceiveSummary>>);

impl ReplayStats {
    fn key(&self) -> usize {
        Rc::as_ptr(&self.0) as usize
    }
}

impl Observer for ReplayStats {
    #[cfg(test)]
    fn before_delivery(&self, player: &crate::graphwar_replay_player::GraphwarReplayPlayer, client: &GraphwarGameClient) {
        if let Some(row) = crate::_scaffold::replay::player_truth::sample(player, client) {
            with_mut(self.key(), |diag| diag.replay_deliveries.push(row));
        }
    }

    fn delivery(&self, entry: &EventInfo) {
        let mut received = self.0.borrow_mut();
        received.observe(&entry.event);
        with_mut(self.key(), |diag| flush_receive_summary(&mut received, diag, false));
    }

    fn step(&self) {
        with_mut(self.key(), |diag| diag.ticks_processed = diag.ticks_processed.wrapping_add(1));
    }

    fn dispatched(
        &self,
        modules: &RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
        event: &crate::graphwar_event::GraphwarEvent,
    ) {
        with_mut(self.key(), |diag| observe_dispatched_event(modules, event, true, diag));
    }
}

impl LiveClientDiagnostics {
    pub(crate) fn observe_replay(
        &mut self,
        core: &GraphwarGameClient,
        received: &Rc<RefCell<ReceiveSummary>>,
    ) {
        self.replay_probe = Some(Subscription::new(core, ReplayStats(received.clone())));
    }

    /// Clears per-shot, obstacle, effect, chat, and death caches on replay rewind while
    /// keeping cumulative frame, tick, event, and state-sync counters intact.
    pub(crate) fn reset_for_replay_rewind(&mut self) {
        self.last_fired_expression.clear();
        self.last_fired_soldier = None;
        self.last_function_points = None;
        self.last_corrected_function.clear();
        self.effect_spawn_counts.clear();
        self.last_effect_pos = None;
        self.current_obstacles.clear();
        self.pending_effect_spawns.clear();
        self.pending_chat_messages.clear();
        self.dead_since_tick.clear();
    }
}

thread_local! {
    static LIVE_CLIENT_DIAG: RefCell<HashMap<usize, LiveClientDiagnostics>> =
        RefCell::new(HashMap::new());
}

pub(crate) fn init(key: usize) {
    LIVE_CLIENT_DIAG.with(|map| {
        map.borrow_mut().insert(key, LiveClientDiagnostics::default());
    });
}

pub(crate) fn remove(key: usize) {
    let _ = LIVE_CLIENT_DIAG.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

pub(crate) fn with<R>(key: usize, f: impl FnOnce(&LiveClientDiagnostics) -> R) -> Option<R> {
    LIVE_CLIENT_DIAG.with(|map| map.borrow().get(&key).map(f))
}

pub(crate) fn with_mut<R>(key: usize, f: impl FnOnce(&mut LiveClientDiagnostics) -> R) -> R {
    LIVE_CLIENT_DIAG.with(|map| {
        let mut guard = map.borrow_mut();
        let entry = guard.entry(key).or_default();
        f(entry)
    })
}

pub(crate) fn entry_count() -> usize {
    LIVE_CLIENT_DIAG.with(|map| map.borrow().len())
}

/// Sample the active input without touching a Godot node.
pub(crate) fn function_input_turn_info(
    client: &crate::graphwar_game_client::GraphwarGameClient,
) -> (Option<u32>, bool, String) {
    use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
    use crate::graphwar_function_input::select_input_soldier;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
    use crate::graphwar_soldier_manager::GraphwarSoldierManager;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    let turns = client.get_module::<GraphwarTurnManager>();
    let soldiers = client.get_module::<GraphwarSoldierManager>();
    let local = client.get_module::<GraphwarLocalPlayerManager>();
    let bots = client.get_module::<GraphwarComputerPlayerManager>();
    let mut active = None;
    let human = select_input_soldier(&mut active, &turns.borrow(), &soldiers.borrow(), |owner| {
        let ours = local.borrow().is_local_player(owner);
        ours && !bots.borrow().is_computer_player(owner)
    });
    let text = active
        .and_then(|sid| {
            client
                .get_module::<GraphwarFunctionManager>()
                .borrow()
                .get_function_text(sid)
        })
        .unwrap_or_default();
    (active, human, text)
}
