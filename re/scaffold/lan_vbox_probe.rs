//! Detached Godot scene checks. Supply explicit iteration order without a socket.
use std::net::SocketAddr;

use godot::obj::Gd;

use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_vbox::GraphwarLanVBox;
use crate::graphwar_root_node::GraphwarRootNode;

pub(crate) fn project(list: &mut GraphwarLanVBox, root: Gd<GraphwarRootNode>, json: &str) -> bool {
    let Ok(rooms) = serde_json::from_str::<Vec<(SocketAddr, GameInfo)>>(json) else {
        return false;
    };
    let backend = root.bind().get_graphwar_backend();
    let mut directory = backend.borrow_mut();
    let broker = directory.broker.get_or_insert_with(Default::default);
    if broker.is_live_connected() {
        return false;
    }
    broker.rooms.clear();
    broker.rooms.extend(rooms.iter().cloned());
    list.update_game_list(rooms.iter().map(|(address, info)| (address, info)), root);
    list.retain_rooms(|key| broker.get_game_info(key).is_some());
    true
}
