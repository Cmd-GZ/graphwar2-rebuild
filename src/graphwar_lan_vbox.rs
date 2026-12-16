//! Lobby room list container (`GraphwarLanVBox`) that synchronizes cached `game_room_entry.tscn`
//! rows against the active LAN multicast or global broker room table and queues join requests.

use std::collections::{HashMap, VecDeque};
use std::net::SocketAddr;
use std::sync::mpsc::{self, Receiver, Sender};

use crate::events::GameInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarLanVBox";

/// Godot base class name.
pub const BASE_CLASS: &str = "VBoxContainer";

/// Scene resource path instantiated for each discovered room entry.
pub const ROW_SCENE: &str = "res://game_room_entry.tscn";

/// Scene-tree name of the root application node searched from this container.
pub const ROOT_NODE_NAME: &str = "GraphwarRootNode";

/// Child node names and byte lengths looked up inside each instantiated `game_room_entry.tscn` row.
pub const ROW_NODE_NAMES: [(&str, u32); 7] = [
    ("JoinButton", 10),
    ("RoomName", 8),
    ("PlayerCount", 11),
    ("AxisModeButton", 14),
    ("FunctionModeButton", 18),
    ("TurnModeButton", 14),
    ("TimeModeButton", 14),
];

/// Number of ASCII spaces padded on each side of the formatted player count label.
pub const PLAYER_COUNT_PAD: usize = 2;

/// Byte offset of `Sender<SocketAddr>` inside `GraphwarLanVBox`.
pub const SENDER_OFFSET: usize = 0x00;

/// Byte offset of `Receiver<SocketAddr>` inside `GraphwarLanVBox`.
pub const RECEIVER_OFFSET: usize = 0x10;

/// Byte offset of `Base<VBoxContainer>` inside `GraphwarLanVBox`.
pub const BASE_OFFSET: usize = 0x20;

/// Byte offset of the cached row `HashMap<SocketAddr, Gd<Node>>` inside `GraphwarLanVBox`.
pub const ROWS_OFFSET: usize = 0x38;

/// Byte offset of `show_global` inside `GraphwarLanVBox`.
pub const SHOW_GLOBAL_OFFSET: usize = 0x68;

/// Total size in bytes of `GraphwarLanVBox` on 64-bit release builds.
pub const INSTANCE_SIZE: usize = 0x70;

/// Initial value of `show_global` (`false` selects the local LAN tab).
pub const DEFAULT_SHOW_GLOBAL: bool = false;

/// Byte stride of each `(SocketAddr, Gd<Node>)` bucket in the row cache.
pub const ROW_BUCKET_BYTES: usize = 48;

/// Byte stride of each bucket in the LAN broadcaster room table.
pub const LAN_BUCKET_BYTES: usize = 0x78;

/// Byte offset of the module/backend container field on `GraphwarRootNode`.
pub const ROOT_MODULE_CONTAINER_OFFSET: usize = 0x1668;

/// Byte offset of `GraphwarTextureLoader` on `GraphwarRootNode`.
pub const ROOT_TEXTURE_LOADER_OFFSET: usize = 0x16a0;

/// Byte offset of the LAN broadcaster slot inside the backend container.
pub const CONTAINER_LAN_SLOT: usize = 0x128;

/// Byte offset of the LAN room table relative to the backend container.
pub const LAN_TABLE_OFFSET: usize = 0x1a0;

/// Byte offset of the broker handler slot inside the backend container.
pub const CONTAINER_BROKER_SLOT: usize = 0x240;

/// Byte offset of the broker room table relative to the backend container.
pub const BROKER_TABLE_OFFSET: usize = 0x248;

/// Number of `GameInfo` fields rendered into a room row (name, player count, locked, and 4 modes).
pub const CONSUMED_FIELDS: usize = 7;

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

/// Formats a room player count as `"  {count}  "` with two spaces on each side.
pub fn format_player_count(count: u32) -> String {
    let pad = " ".repeat(PLAYER_COUNT_PAD);
    format!("{pad}{count}{pad}")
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
    let mut stale: Vec<SocketAddr> = rows.keys().filter(|a| !order.contains(a)).copied().collect();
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

/// Typed room snapshot read by `GraphwarLanVBox::process` and `JoinButton` callbacks.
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

impl RoomSnapshot {
    /// Projects this room snapshot into the 7 UI fields written to `game_room_entry.tscn`.
    pub fn to_row_view(&self) -> RoomRowView {
        RoomRowView {
            join_disabled: self.locked,
            room_name: self.room_name.clone(),
            player_count_text: format_player_count(self.current_player_count),
            axis_mode: self.axis_mode,
            function_mode: self.function_mode,
            turn_mode: self.turn_mode,
            time_mode: self.time_mode,
        }
    }

    /// Formats `current_player_count` as `"  {n}  "`.
    pub fn player_count_text(&self) -> String {
        format_player_count(self.current_player_count)
    }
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

/// Host bridge allowing [`LanVBoxCore`] to drive either headless test fixtures or a live Godot tree.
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

/// Pure controller core for `GraphwarLanVBox`, owning the join channel, row cache, and `show_global` tab state.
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
            let view = snapshot.to_row_view();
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

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_lan_vbox::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_vbox.rs"]
mod tests;

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_backend::GraphwarBackend,
    crate::graphwar_button::GraphwarButton,
    crate::graphwar_nodes::GraphwarNodes,
    crate::graphwar_root_node::GraphwarRootNode,
    crate::graphwar_texture_loader::GodotTextureLoader,
    godot::classes::{
        Button, IVBoxContainer, Label, Node, PackedScene, ResourceLoader, VBoxContainer,
    },
    godot::prelude::*,
    std::{cell::RefCell, rc::Rc},
};

/// Godot `VBoxContainer` node driving the LAN and Global room browser list.
#[cfg(feature = "gdext-bindings")]
#[derive(GodotClass)]
#[class(base = VBoxContainer)]
#[repr(C)]
pub struct GraphwarLanVBox {
    sender: Sender<SocketAddr>,
    receiver: Receiver<SocketAddr>,
    base: Base<VBoxContainer>,
    rows: HashMap<SocketAddr, Gd<Node>>,
    #[cfg_attr(not(feature = "player-build"), var(get = get_show_global, set = set_show_global))]
    show_global: bool,
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IVBoxContainer for GraphwarLanVBox {
    fn init(base: Base<VBoxContainer>) -> Self {
        let (sender, receiver) = mpsc::channel();
        Self {
            sender,
            receiver,
            base,
            rows: HashMap::new(),
            show_global: false,
        }
    }

    fn process(&mut self, _delta: f64) {
        // Deliver every queued join address even if the room list has already been hidden.
        while let Ok(addr) = self.receiver.try_recv() {
            if let Some(mut root) = self.root_node() {
                root.bind_mut().process_join_button_pressed(addr);
            }
        }
        if !self.base().is_visible_in_tree() {
            return;
        }
        let Some(root) = self.root_node() else { return };
        let (backend, textures) = {
            let node = root.bind();
            (node.backend.clone(), node.texture_loader())
        };
        let directory = backend.borrow();
        if self.show_global {
            // Skip row retention if the broker handler is not currently active.
            if let Some(broker) = &directory.broker {
                self.update_game_list(broker.get_all_games(), &backend, &textures);
                self.retain_rooms(|addr| broker.get_game_info(addr).is_some());
            }
        } else if let Some(lan) = &directory.lan_broadcaster {
            // LAN iteration strips receive timestamps while keeping the sender address as the row key.
            self.update_game_list(lan.get_all_games(), &backend, &textures);
            self.retain_rooms(|addr| lan.get_game_info(addr).is_some());
        }
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarLanVBox {
    fn root_node(&self) -> Option<Gd<GraphwarRootNode>> {
        GraphwarNodes::get_node_by_name(self.base().clone().upcast(), ROOT_NODE_NAME)
    }

    pub fn get_join_address(
        backend: &Rc<RefCell<GraphwarBackend>>,
        addr: &SocketAddr,
    ) -> Option<SocketAddr> {
        let b = backend.borrow();
        b.lan_broadcaster
            .as_ref()
            .and_then(|lan| lan.get_game_info(addr))
            .or_else(|| {
                b.broker
                    .as_ref()
                    .and_then(|broker| broker.get_game_info(addr))
            })
            .map(|entry| entry.address)
    }

    pub fn clear_live_rows(&mut self) {
        for (_, mut row) in self.rows.drain() {
            row.queue_free();
        }
    }

    pub(crate) fn retain_rooms(&mut self, present: impl Fn(&SocketAddr) -> bool) {
        self.rows.retain(|addr, row| {
            if present(addr) {
                true
            } else {
                row.queue_free();
                false
            }
        });
    }

    /// Instantiates missing room rows, wires `JoinButton` callbacks, and refreshes row labels and icons.
    pub(crate) fn update_game_list<'a, I>(
        &mut self,
        games: I,
        backend: &Rc<RefCell<GraphwarBackend>>,
        textures: &Rc<RefCell<GodotTextureLoader>>,
    ) where
        I: Iterator<Item = (&'a SocketAddr, &'a GameInfo)>,
    {
        use GraphwarNodes as Nodes;
        for (&addr, info) in games {
            let mut owner = self.base().clone();
            let sender = self.sender.clone();
            let row = self.rows.entry(addr).or_insert_with(|| {
                let scene = ResourceLoader::singleton()
                    .load(ROW_SCENE)
                    .unwrap()
                    .cast::<PackedScene>();
                let row = scene.instantiate().unwrap();
                owner.add_child(&row);
                let mut join = Nodes::get_child_node_by_name::<GraphwarButton>(
                    row.clone(),
                    ROW_NODE_NAMES[0].0,
                )
                .unwrap();
                let backend = backend.clone();
                join.bind_mut().add_pressed_callback(Box::new(move |_| {
                    // Resolve the live room address at click time and release the borrow before sending.
                    let target = {
                        let b = backend.borrow();
                        b.lan_broadcaster
                            .as_ref()
                            .and_then(|lan| lan.get_game_info(&addr))
                            .or_else(|| {
                                b.broker
                                    .as_ref()
                                    .and_then(|broker| broker.get_game_info(&addr))
                            })
                            .map(|current| current.address)
                    };
                    if let Some(target) = target {
                        let _ = sender.send(target);
                    }
                }));
                row
            });
            let mut join =
                Nodes::get_child_node_by_name::<GraphwarButton>(row.clone(), ROW_NODE_NAMES[0].0)
                    .unwrap();
            join.set_disabled(info.locked);
            // Exposed for headless inspection scripts; join callbacks always re-query the directory.
            join.set_meta(
                "room_address",
                &GString::from(info.address.to_string().as_str()).to_variant(),
            );
            Nodes::get_node_by_name_rec::<Label>(row.clone(), ROW_NODE_NAMES[1].0)
                .unwrap()
                .set_text(&GString::from(info.room_name.as_str()));
            Nodes::get_node_by_name_rec::<Label>(row.clone(), ROW_NODE_NAMES[2].0)
                .unwrap()
                .set_text(&GString::from(
                    format_player_count(info.current_player_count).as_str(),
                ));
            let textures = textures.borrow();
            for (name, icon) in ROW_NODE_NAMES[3..].iter().zip([
                textures.get_axis_mode_texture(info.axis_mode as u8),
                textures.get_function_mode_texture(info.function_mode as u8),
                textures.get_turn_mode_texture(info.turn_mode as u8),
                textures.get_time_mode_texture(info.time_mode as u8),
            ]) {
                let mut button =
                    Nodes::get_node_by_name_rec::<Button>(row.clone(), name.0).unwrap();
                if let Some(texture) = icon {
                    button.set_button_icon(&texture);
                }
            }
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl GraphwarLanVBox {
    pub fn set_room_source(&mut self, global: bool) -> bool {
        if self.show_global == global {
            return false;
        }
        self.show_global = global;
        self.clear_live_rows();
        true
    }

    pub fn show_global(&self) -> bool {
        self.show_global
    }

    #[cfg(not(feature = "player-build"))]
    #[func]
    fn get_show_global(&self) -> bool {
        self.show_global()
    }

    #[cfg(not(feature = "player-build"))]
    #[func]
    fn set_show_global(&mut self, global: bool) {
        self.set_room_source(global);
    }
}

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_lan_vbox_diagnostics.rs");

#[cfg(all(
    test,
    not(feature = "player-build"),
    feature = "gdext-bindings",
    target_pointer_width = "64"
))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_vbox__layout.rs"]
mod layout;
