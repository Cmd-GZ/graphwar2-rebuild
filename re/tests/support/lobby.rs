//! Godot call recorder backed by the real LanVBoxCore and button subscriptions.
use gw2_rebuild::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::collections::HashMap;
use std::net::SocketAddr;
use std::rc::{Rc, Weak};
use std::sync::mpsc::Sender;

use gw2_rebuild::graphwar_game_info::GameInfo;
use gw2_rebuild::graphwar_lan_vbox::RoomSnapshot;
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::graphwar_lan_vbox as rooms;
#[cfg(feature = "player-build")]
#[allow(dead_code)]
mod rooms {
    use super::{HashMap, Sender, SocketAddr};
    use std::sync::mpsc::{self, Receiver};
    use gw2_rebuild::graphwar_lan_vbox::*;
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    include!("../../scaffold/graphwar_lan_vbox_model.rs");
}
use rooms::{LanVBoxCore, LanVBoxHost, RoomRowView, RowId};
use gw2_rebuild::graphwar_lobby_control::{NODE_LAN_VBOX, NODE_SHOW_GLOBAL, NODE_SHOW_LOCAL};
use serde_json::{json, Value};

#[derive(Default)]
pub struct RecordingLanHost {
    pub visible: bool,
    pub lan_table: Option<Vec<(SocketAddr, RoomSnapshot)>>,
    pub broker_table: Option<Vec<(SocketAddr, RoomSnapshot)>>,
    pub connected_addrs: Vec<SocketAddr>,
    pub next_row: RowId,
    pub created_rows: Vec<(RowId, SocketAddr)>,
    pub join_senders: HashMap<RowId, (SocketAddr, Sender<SocketAddr>)>,
    pub row_views: HashMap<RowId, RoomRowView>,
    pub update_calls: Vec<(RowId, RoomRowView)>,
    pub freed_rows: Vec<RowId>,
}

impl LanVBoxHost for RecordingLanHost {
    type RowHandle = RowId;

    fn is_visible_in_tree(&self) -> bool {
        self.visible
    }

    fn start_client_to_remote_server(&mut self, addr: SocketAddr) {
        self.connected_addrs.push(addr);
    }

    fn lan_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        self.lan_table.clone()
    }

    fn broker_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        self.broker_table.clone()
    }

    fn get_lan_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.lan_table
            .as_ref()?
            .iter()
            .find(|(k, _)| k == addr)
            .map(|(_, v)| v.clone())
    }

    fn get_broker_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.broker_table
            .as_ref()?
            .iter()
            .find(|(k, _)| k == addr)
            .map(|(_, v)| v.clone())
    }

    fn instantiate_room_row(
        &mut self,
        addr: SocketAddr,
        join_tx: Sender<SocketAddr>,
    ) -> Self::RowHandle {
        let id = self.next_row;
        self.next_row += 1;
        self.created_rows.push((id, addr));
        self.join_senders.insert(id, (addr, join_tx));
        id
    }

    fn update_room_row(&mut self, row: &mut Self::RowHandle, view: &RoomRowView) {
        self.row_views.insert(*row, view.clone());
        self.update_calls.push((*row, view.clone()));
    }

    fn queue_free_row(&mut self, row: Self::RowHandle) {
        self.freed_rows.push(row);
        self.row_views.remove(&row);
        self.join_senders.remove(&row);
    }
}

type Callbacks = Vec<Box<dyn FnMut(&str)>>;

#[derive(Default)]
pub struct Objects {
    pub list: LanVBoxCore<RowId>,
    pub host: RecordingLanHost,
    pub calls: Vec<Value>,
    pub pressed: [bool; 2],
    pub registered: Vec<usize>,
    pub lookups: Vec<String>,
}

#[derive(Clone, Default)]
pub struct Scene {
    pub objects: Rc<RefCell<Objects>>,
    pub buttons: Rc<[RefCell<Callbacks>; 2]>,
}

const BUTTONS: [&str; 2] = [NODE_SHOW_LOCAL, NODE_SHOW_GLOBAL];

impl Scene {
    pub fn click(&self, global: bool) {
        for callback in self.buttons[global as usize].borrow_mut().iter_mut() {
            callback("test");
        }
    }

    /// Use the last octet as the stable slot ID, independent of Rust HashMap order.
    pub fn populate(&self, slots: &[u8]) {
        let mut objects = self.objects.borrow_mut();
        let Objects {
            list, host, calls, ..
        } = &mut *objects;
        let rooms = slots
            .iter()
            .map(|&n| {
                let address = ([127, 0, 0, n], 35245).into();
                let info = GameInfo {
                    address,
                    room_name: n.to_string(),
                    ..GameInfo::default()
                };
                (address, RoomSnapshot::from(&info))
            })
            .collect();
        host.visible = true;
        if list.show_global() {
            host.broker_table = Some(rooms);
        } else {
            host.lan_table = Some(rooms);
        }
        list.process(host);
        assert_eq!(list.row_count(), slots.len());
        calls.clear();
        host.freed_rows.clear();
    }
}

/// Engine-free trace driver. Check real node and button lifetimes with lobby_owner.py.
pub struct RecordingLobby {
    owner: Weak<RefCell<Self>>,
    local: (Scene, usize),
    global: (Scene, usize),
    list: Scene,
}

impl RecordingLobby {
    fn activate(&mut self, global: bool) {
        Scene::set_pressed(&mut self.local, !global);
        Scene::set_pressed(&mut self.global, global);
        self.list.set_room_source(global);
    }

    pub fn show_global(&self) -> bool {
        self.lan_vbox().show_global()
    }

    pub fn lan_vbox(&self) -> Scene {
        self.list.clone()
    }
}

impl Scene {
    pub fn bind_tabs(&self) -> Rc<RefCell<RecordingLobby>> {
        let local = self.find_button(NODE_SHOW_LOCAL).unwrap();
        let global = self.find_button(NODE_SHOW_GLOBAL).unwrap();
        let list = self.find_list(NODE_LAN_VBOX).unwrap();
        let owner = Rc::new_cyclic(|weak| {
            RefCell::new(RecordingLobby {
                owner: weak.clone(),
                local,
                global,
                list,
            })
        });
        let actions: [fn(&mut RecordingLobby); 2] = [|r| r.activate(false), |r| r.activate(true)];
        for (index, action) in actions.into_iter().enumerate() {
            let weak = owner.borrow().owner.clone();
            self.objects.borrow_mut().registered.push(index);
            self.buttons[index].borrow_mut().push(Box::new(move |_| {
                WeakCaller::call_0(weak.clone(), action);
            }));
        }
        owner.borrow_mut().activate(false);
        owner
    }

    fn find_button(&self, name: &str) -> Option<(Self, usize)> {
        self.objects.borrow_mut().lookups.push(name.to_owned());
        Some((
            self.clone(),
            BUTTONS.iter().position(|&button| button == name)?,
        ))
    }

    fn find_list(&self, name: &str) -> Option<Self> {
        self.objects.borrow_mut().lookups.push(name.to_owned());
        (name == NODE_LAN_VBOX).then(|| self.clone())
    }

    fn set_pressed((scene, index): &mut (Self, usize), pressed: bool) {
        let mut objects = scene.objects.borrow_mut();
        objects.pressed[*index] = pressed;
        objects.calls.push(json!([BUTTONS[*index], pressed as u8]));
    }

    pub fn set_room_source(&mut self, global: bool) {
        let mut objects = self.objects.borrow_mut();
        let Objects {
            list, host, calls, ..
        } = &mut *objects;
        calls.push(json!(["source", list.show_global() as u8]));
        let before = host.freed_rows.len();
        list.set_room_source(global, host);
        let mut freed = host.freed_rows[before..]
            .iter()
            .map(|row| {
                let (_, addr) = host.created_rows.iter().find(|(id, _)| row == id).unwrap();
                match addr.ip() {
                    std::net::IpAddr::V4(ip) => ip.octets()[3],
                    _ => unreachable!(),
                }
            })
            .collect::<Vec<_>>();
        freed.sort_unstable();
        calls.extend(
            freed
                .into_iter()
                .map(|n| json!(["free", n, list.show_global() as u8])),
        );
    }

    pub fn show_global(&self) -> bool {
        self.objects.borrow().list.show_global()
    }
}
