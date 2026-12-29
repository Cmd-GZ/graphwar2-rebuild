// Offline room list models for tests and loopback fixtures.
use std::collections::VecDeque;

use crate::_scaffold::re_meta::graphwar_lan_vbox::{
    BROKER_TABLE_OFFSET, CONTAINER_BROKER_SLOT, CONTAINER_LAN_SLOT, DEFAULT_SHOW_GLOBAL,
    LAN_TABLE_OFFSET,
};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

/// Formats a room player count as `"  {count}  "` with two spaces on each side.
pub fn format_player_count(count: u32) -> String {
    "  ".to_owned() + &count.to_string() + "  "
}

/// Owned room data returned by the backend snapshot APIs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoomSnapshot {
    pub room_name: String,
    pub current_player_count: u32,
    pub address: Option<SocketAddr>,
    pub axis_mode: AxisMode,
    pub function_mode: FunctionMode,
    pub turn_mode: TurnMode,
    pub time_mode: TimeMode,
    pub locked: bool,
}

impl From<&GameInfo> for RoomSnapshot {
    fn from(info: &GameInfo) -> Self {
        Self {
            room_name: info.room_name.clone(),
            current_player_count: info.current_player_count,
            address: Some(info.address),
            axis_mode: info.axis_mode,
            function_mode: info.function_mode,
            turn_mode: info.turn_mode,
            time_mode: info.time_mode,
            locked: info.locked,
        }
    }
}

impl crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6 {
    pub fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(addr).map(RoomSnapshot::from)
    }

    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.get_all_games()
            .map(|(addr, room)| (*addr, RoomSnapshot::from(room)))
            .collect()
    }
}

impl crate::graphwar_server_broker_handler::GraphwarServerBrokerHandler {
    pub fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(addr).map(RoomSnapshot::from)
    }

    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.get_all_games()
            .map(|(addr, room)| (*addr, RoomSnapshot::from(room)))
            .collect()
    }
}

impl crate::graphwar_backend::GraphwarBackend {
    /// Returns a snapshot of discovered LAN rooms, or `None` if the LAN broadcaster is not installed.
    pub fn lan_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        Some(self.lan_broadcaster.as_ref()?.get_games())
    }

    /// Returns a snapshot of discovered global broker rooms, or `None` if the broker handler is not installed.
    pub fn broker_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        Some(self.broker.as_ref()?.get_games())
    }

    /// Looks up a discovered LAN room snapshot by `addr`.
    pub fn get_lan_game_info(
        &self,
        addr: &SocketAddr,
    ) -> Option<RoomSnapshot> {
        self.lan_broadcaster.as_ref()?.get_room_snapshot(addr)
    }

    /// Looks up a discovered broker room snapshot by `addr`.
    pub fn get_broker_game_info(
        &self,
        addr: &SocketAddr,
    ) -> Option<RoomSnapshot> {
        self.broker.as_ref()?.get_room_snapshot(addr)
    }
}

/// Projection of the 7 wire `GameInfo` fields displayed by a lobby room row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoomEntry {
    pub room_name: String,
    pub player_count: u32,
    pub locked: bool,
    pub axis_mode: &'static str,
    pub function_mode: &'static str,
    pub turn_mode: &'static str,
    pub time_mode: &'static str,
}

impl RoomEntry {
    /// Formats `player_count` for the `PlayerCount` label (`"  {n}  "`).
    pub fn player_count_text(&self) -> String {
        format_player_count(self.player_count)
    }

    /// Returns `true` when the row's `JoinButton` should be enabled (`!self.locked`).
    pub fn join_enabled(&self) -> bool {
        !self.locked
    }

    /// Returns the four wire mode keys in button order (`[axis, function, turn, time]`).
    pub fn mode_keys(&self) -> [&'static str; 4] {
        [
            self.axis_mode,
            self.function_mode,
            self.turn_mode,
            self.time_mode,
        ]
    }
}

/// Per-row synchronization action for a single frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RowAction {
    /// Instantiate `ROW_SCENE`, attach it to the container, and bind its join callback.
    Create,
    /// Reuse the existing row node and refresh its 7 display fields in place.
    Refresh,
}

/// Planned row updates and removals for a single synchronization pass.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FramePlan {
    /// Addresses in their original source iteration order (never sorted).
    pub order: Vec<SocketAddr>,
    /// Action (`Create` or `Refresh`) corresponding to each address in `order`.
    pub actions: Vec<RowAction>,
    /// Cached row addresses no longer present in the active room table, scheduled for `queue_free`.
    pub stale: Vec<SocketAddr>,
}

/// Computes the per-frame row synchronization plan from `source_order` and `rows` without sorting `order`.
pub fn plan_frame<'a, I>(source_order: I, rows: &HashMap<SocketAddr, u64>) -> FramePlan
where
    I: IntoIterator<Item = &'a SocketAddr>,
{
    let mut order = Vec::new();
    let mut actions = Vec::new();
    for addr in source_order {
        order.push(*addr);
        actions.push(if rows.contains_key(addr) {
            RowAction::Refresh
        } else {
            RowAction::Create
        });
    }
    let mut stale: Vec<SocketAddr> = rows
        .keys()
        .filter(|a| !order.contains(a))
        .copied()
        .collect();
    // Sort `stale` only for deterministic removal order in pure tests; display order uses `order`.
    stale.sort_unstable();
    FramePlan {
        order,
        actions,
        stale,
    }
}

/// Active room directory source selected by `show_global`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    /// Local IPv6 multicast room table (`show_global == false`).
    Lan,
    /// Global room broker directory (`show_global == true`).
    Broker,
}

impl Source {
    /// Maps `show_global` to the active directory source.
    pub const fn from_show_global(show_global: bool) -> Self {
        if show_global {
            Source::Broker
        } else {
            Source::Lan
        }
    }

    /// Returns the byte offset of this handler's slot inside the backend container.
    pub const fn slot_offset(self) -> usize {
        match self {
            Source::Lan => CONTAINER_LAN_SLOT,
            Source::Broker => CONTAINER_BROKER_SLOT,
        }
    }

    /// Returns the byte offset of this handler's room table relative to the backend container.
    pub const fn table_offset(self) -> usize {
        match self {
            Source::Lan => LAN_TABLE_OFFSET,
            Source::Broker => BROKER_TABLE_OFFSET,
        }
    }
}

/// Opaque handle representing an instantiated room row in headless models.
pub type RowId = u64;

/// Standalone state model of `GraphwarLanVBox` without Godot engine dependencies.
#[derive(Debug, Default)]
pub struct LanVBox {
    show_global: bool,
    visible: bool,
    join_queue: VecDeque<SocketAddr>,
    rows: HashMap<SocketAddr, RowId>,
    next_row: RowId,
}

impl LanVBox {
    /// Creates a model initialized to the local tab (`show_global = false`) with empty rows and join queue.
    pub fn new() -> Self {
        Self {
            show_global: DEFAULT_SHOW_GLOBAL,
            visible: true,
            join_queue: VecDeque::new(),
            rows: HashMap::new(),
            next_row: 1,
        }
    }

    /// Returns the current `show_global` flag.
    pub fn show_global(&self) -> bool {
        self.show_global
    }

    /// Updates `show_global` directly without clearing cached rows (low-level test helper).
    pub fn set_show_global(&mut self, v: bool) {
        self.show_global = v;
    }

    /// Switches between LAN and Broker sources, draining and returning existing rows only when the source changes.
    pub fn set_room_source(&mut self, show_global: bool) -> Vec<RowId> {
        if self.show_global == show_global {
            return Vec::new();
        }
        self.show_global = show_global;
        self.rows.drain().map(|(_, id)| id).collect()
    }

    /// Returns the active [`Source`] corresponding to `show_global`.
    pub fn source(&self) -> Source {
        Source::from_show_global(self.show_global)
    }

    /// Sets whether the container is currently visible in the scene tree.
    pub fn set_visible(&mut self, v: bool) {
        self.visible = v;
    }

    /// Returns whether the container is marked visible.
    pub fn visible(&self) -> bool {
        self.visible
    }

    /// Enqueues a join target address onto the internal channel for processing on the next frame.
    pub fn press_join(&mut self, addr: SocketAddr) {
        self.join_queue.push_back(addr);
    }

    /// Drains all queued join target addresses in FIFO order.
    pub fn drain_join_requests(&mut self) -> Vec<SocketAddr> {
        self.join_queue.drain(..).collect()
    }

    /// Returns the number of queued join requests awaiting the next `process` tick.
    pub fn pending_join_requests(&self) -> usize {
        self.join_queue.len()
    }

    /// Synchronizes cached rows against `source_order`, returning an empty plan when hidden.
    pub fn sync_rows(&mut self, source_order: &[SocketAddr]) -> FramePlan {
        if !self.visible {
            return FramePlan {
                order: Vec::new(),
                actions: Vec::new(),
                stale: Vec::new(),
            };
        }
        let plan = plan_frame(source_order.iter(), &self.rows);
        for (addr, action) in plan.order.iter().zip(plan.actions.iter()) {
            if *action == RowAction::Create {
                let id = self.next_row;
                self.next_row += 1;
                self.rows.insert(*addr, id);
            }
        }
        for addr in plan.stale.iter() {
            self.rows.remove(addr);
        }
        plan
    }

    /// Returns the number of currently cached rows.
    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    /// Returns the cached `RowId` for `addr`, if present.
    pub fn row_of(&self, addr: &SocketAddr) -> Option<RowId> {
        self.rows.get(addr).copied()
    }
}

impl From<&RoomSnapshot> for RoomRowView {
    fn from(snapshot: &RoomSnapshot) -> Self {
        Self {
            join_disabled: snapshot.locked,
            room_name: snapshot.room_name.clone(),
            player_count_text: format_player_count(snapshot.current_player_count),
            axis_mode: snapshot.axis_mode,
            function_mode: snapshot.function_mode,
            turn_mode: snapshot.turn_mode,
            time_mode: snapshot.time_mode,
        }
    }
}

#[cfg(not(feature = "player-build"))]
impl RoomSnapshot {
    /// Projects this snapshot into the seven fields of a room row.
    pub fn to_row_view(&self) -> RoomRowView {
        self.into()
    }

    /// Formats `current_player_count` as `"  {n}  "`.
    pub fn player_count_text(&self) -> String {
        format_player_count(self.current_player_count)
    }
}

/// Values written each frame to the 7 child controls of `res://game_room_entry.tscn`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoomRowView {
    pub join_disabled: bool,
    pub room_name: String,
    pub player_count_text: String,
    pub axis_mode: AxisMode,
    pub function_mode: FunctionMode,
    pub turn_mode: TurnMode,
    pub time_mode: TimeMode,
}

/// Observable per-frame summary produced by [`LanVBoxCore::process`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LanVBoxFrameSummary {
    /// Target addresses drained from the join channel and forwarded to `start_client_to_remote_server`.
    pub drained_joins: Vec<SocketAddr>,
    /// Whether `is_visible_in_tree()` passed on this frame.
    pub visible: bool,
    /// Whether the selected directory handler (`lan_broadcaster` or `broker`) was present.
    pub source_present: bool,
    /// Addresses for which a new row was instantiated this frame.
    pub created: Vec<SocketAddr>,
    /// Addresses whose existing cached row was refreshed in place this frame.
    pub refreshed: Vec<SocketAddr>,
    /// Cached row addresses removed and freed because they disappeared from the active directory.
    pub removed: Vec<SocketAddr>,
}

/// Room directory and row operations provided by the test host.
pub trait LanVBoxHost {
    type RowHandle;

    fn is_visible_in_tree(&self) -> bool;

    fn start_client_to_remote_server(&mut self, addr: SocketAddr);

    /// Returns the LAN broadcaster's room entries in raw iteration order, or `None` if stopped.
    fn lan_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>>;

    /// Returns the broker handler's room entries in raw iteration order, or `None` if stopped.
    fn broker_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>>;

    fn get_lan_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot>;

    fn get_broker_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot>;

    /// Instantiates `res://game_room_entry.tscn`, attaches it as a child, and wires its `JoinButton`.
    fn instantiate_room_row(
        &mut self,
        addr: SocketAddr,
        join_tx: Sender<SocketAddr>,
    ) -> Self::RowHandle;

    /// Refreshes all 7 child controls on `row` (`JoinButton`, `RoomName`, `PlayerCount`, and 4 mode icons).
    fn update_room_row(&mut self, row: &mut Self::RowHandle, view: &RoomRowView);

    /// Schedules `row` for deletion via `Node::queue_free()`.
    fn queue_free_row(&mut self, row: Self::RowHandle);
}

/// Headless model with a join channel, a row cache, and a selected tab.
pub struct LanVBoxCore<R = RowId> {
    join_tx: Sender<SocketAddr>,
    join_rx: Receiver<SocketAddr>,
    rows: HashMap<SocketAddr, R>,
    show_global: bool,
}

/// Resolves the live target address at click time (querying LAN first, then Broker) and posts it to `join_tx`.
fn post_join(
    join_tx: &Sender<SocketAddr>,
    lan: Option<RoomSnapshot>,
    broker: impl FnOnce() -> Option<RoomSnapshot>,
) -> Option<SocketAddr> {
    let target = lan.or_else(broker)?.address?;
    let _ = join_tx.send(target);
    Some(target)
}

impl<R> Default for LanVBoxCore<R> {
    fn default() -> Self {
        Self::new()
    }
}

impl<R> LanVBoxCore<R> {
    /// Creates a new `LanVBoxCore` with an empty row cache, fresh join channel, and `show_global = false`.
    pub fn new() -> Self {
        let (join_tx, join_rx) = mpsc::channel();
        Self {
            join_tx,
            join_rx,
            rows: HashMap::new(),
            show_global: DEFAULT_SHOW_GLOBAL,
        }
    }

    pub fn show_global(&self) -> bool {
        self.show_global
    }

    pub fn source(&self) -> Source {
        Source::from_show_global(self.show_global)
    }

    pub fn join_sender(&self) -> Sender<SocketAddr> {
        self.join_tx.clone()
    }

    pub fn row_count(&self) -> usize {
        self.rows.len()
    }

    pub fn contains_row(&self, addr: &SocketAddr) -> bool {
        self.rows.contains_key(addr)
    }

    pub fn row(&self, addr: &SocketAddr) -> Option<&R> {
        self.rows.get(addr)
    }

    /// Switches between LAN (`false`) and Broker (`true`), freeing all cached rows only when the flag changes.
    pub fn set_room_source<H>(&mut self, show_global: bool, host: &mut H) -> bool
    where
        H: LanVBoxHost<RowHandle = R>,
    {
        if self.show_global == show_global {
            return false;
        }
        self.show_global = show_global;
        self.clear_rows(host);
        true
    }

    fn clear_rows<H: LanVBoxHost<RowHandle = R>>(&mut self, host: &mut H) {
        for (_, row) in self.rows.drain() {
            host.queue_free_row(row);
        }
    }

    /// Handles a `JoinButton` press by re-querying LAN then Broker for `addr` and queuing its current address.
    pub fn handle_join_button_click<H>(
        addr: SocketAddr,
        join_tx: &Sender<SocketAddr>,
        host: &H,
    ) -> Option<SocketAddr>
    where
        H: LanVBoxHost,
    {
        post_join(join_tx, host.get_lan_game_info(&addr), || {
            host.get_broker_game_info(&addr)
        })
    }

    /// Runs one frame of `GraphwarLanVBox::process`:
    /// drains pending join requests unconditionally, checks visibility, updates/creates rows from
    /// the active directory, and frees rows whose keys are no longer present.
    pub fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary
    where
        H: LanVBoxHost<RowHandle = R>,
    {
        let mut summary = LanVBoxFrameSummary::default();

        // 1. Drain pending join requests even when the list is hidden.
        while let Ok(addr) = self.join_rx.try_recv() {
            host.start_client_to_remote_server(addr);
            summary.drained_joins.push(addr);
        }

        // 2. Skip UI synchronization when not visible in the scene tree.
        if !host.is_visible_in_tree() {
            return summary;
        }
        summary.visible = true;

        // 3. Select active room source; return without clearing existing rows if the handler is absent.
        let rooms = if self.show_global {
            host.broker_rooms()
        } else {
            host.lan_rooms()
        };
        let Some(rooms) = rooms else {
            return summary;
        };
        summary.source_present = true;

        // 4. Create or reuse rows in source iteration order and refresh all 7 child controls.
        for (addr, snapshot) in rooms {
            let view = RoomRowView::from(&snapshot);
            let join_tx = self.join_tx.clone();
            let mut is_new = false;
            let row = self.rows.entry(addr).or_insert_with(|| {
                is_new = true;
                host.instantiate_room_row(addr, join_tx)
            });
            if is_new {
                summary.created.push(addr);
            } else {
                summary.refreshed.push(addr);
            }
            host.update_room_row(row, &view);
        }

        // 5. Re-query the active directory and free any cached rows that have disappeared.
        let stale_addrs: Vec<SocketAddr> = self
            .rows
            .keys()
            .copied()
            .filter(|addr| {
                let present = if self.show_global {
                    host.get_broker_game_info(addr).is_some()
                } else {
                    host.get_lan_game_info(addr).is_some()
                };
                !present
            })
            .collect();
        for addr in stale_addrs {
            if let Some(row) = self.rows.remove(&addr) {
                host.queue_free_row(row);
                summary.removed.push(addr);
            }
        }

        summary
    }
}
