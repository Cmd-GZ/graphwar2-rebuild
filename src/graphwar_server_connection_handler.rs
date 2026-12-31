//! Server-side TCP connection manager handling client accept, event framing, broadcasts,
//! IP bans, and idle timeouts.

use std::cell::RefCell;
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::rc::{Rc, Weak};

use crate::graphwar_ban_list::GraphwarBanList;
use crate::graphwar_event::{self as ge, ConnectionRemovedEvent, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

/// Maximum number of server ticks allowed without receiving a frame before disconnecting a client.
pub const CONNECTION_TIMEOUT: u32 = 600;

/// Listener abstraction defaulting to [`TcpListener`] and supporting deterministic test streams.
pub trait ServerListener: 'static {
    #[cfg(not(feature = "player-build"))]
    type Stream: ServerStream;

    fn local_addr(&self) -> io::Result<SocketAddr>;
    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()>;
    #[cfg(feature = "player-build")]
    fn accept(&self) -> io::Result<(TcpStream, SocketAddr)>;
    #[cfg(not(feature = "player-build"))]
    fn accept(&self) -> io::Result<(Self::Stream, SocketAddr)>;
}

/// Stream abstraction supporting non-blocking peek reads, framed event writes, and shutdown.
pub trait ServerStream: PeekRead + Write {
    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()>;
    fn shutdown(&self, how: Shutdown) -> io::Result<()>;
}

impl ServerListener for TcpListener {
    #[cfg(not(feature = "player-build"))]
    type Stream = TcpStream;

    fn local_addr(&self) -> io::Result<SocketAddr> {
        TcpListener::local_addr(self)
    }

    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()> {
        TcpListener::set_nonblocking(self, nonblocking)
    }

    fn accept(&self) -> io::Result<(TcpStream, SocketAddr)> {
        TcpListener::accept(self)
    }
}

impl ServerStream for TcpStream {
    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()> {
        TcpStream::set_nonblocking(self, nonblocking)
    }

    fn shutdown(&self, how: Shutdown) -> io::Result<()> {
        TcpStream::shutdown(self, how)
    }
}

/// Peer address and active stream stored per connected client ID.
#[repr(C)]
pub struct ConnectionInfo<S = TcpStream> {
    pub address: SocketAddr,
    pub stream: S,
}

/// Server module managing active client connections, inbound/outbound event streams, and timeouts.
pub struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener> {
    pub weak_self: Weak<RefCell<Self>>,
    pub listener: L,
    /// Active client streams keyed by connection ID.
    #[cfg(feature = "player-build")]
    pub connections: HashMap<u32, ConnectionInfo>,
    #[cfg(not(feature = "player-build"))]
    pub connections: HashMap<u32, ConnectionInfo<L::Stream>>,
    /// Tick timestamp of the most recently received complete frame per connection ID.
    pub last_received: HashMap<u32, u32>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub local_port: u16,
    pub check_single_connection: bool,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type Handler = GraphwarServerConnectionHandler<TcpListener>;

    let extra = if cfg!(windows) { 8 } else { 0 };
    assert!(size_of::<Handler>() == 128 + extra);
    assert!(offset_of!(Handler, weak_self) == 0);
    assert!(offset_of!(Handler, listener) == if cfg!(windows) { 8 } else { 120 });
    assert!(offset_of!(Handler, connections) == 8 + extra);
    assert!(offset_of!(Handler, last_received) == 56 + extra);
    assert!(offset_of!(Handler, event_queue) == 104 + extra);
    assert!(offset_of!(Handler, modules) == 112 + extra);
    assert!(offset_of!(Handler, local_port) == if cfg!(windows) { 128 } else { 124 });
    assert!(offset_of!(Handler, check_single_connection) == if cfg!(windows) { 130 } else { 126 });
};

impl<L: ServerListener> GraphwarServerConnectionHandler<L> {
    /// Bind the listener, record its port and subscribe to server events.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        bind: impl FnOnce() -> io::Result<L>,
        check_single_connection: bool,
    ) -> Result<(Rc<RefCell<Self>>, SocketAddr), String> {
        let listener = bind().map_err(|e| e.to_string())?;
        let local_addr = listener.local_addr().unwrap();
        let local_port = local_addr.port();
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                weak_self: weak.clone(),
                connections: HashMap::new(),
                last_received: HashMap::new(),
                event_queue,
                modules,
                listener,
                local_port,
                check_single_connection,
            })
        });
        manager
            .borrow_mut()
            .listener
            .set_nonblocking(true)
            .expect(crate::graphwar_game_server::SERVER_NONBLOCKING_ERR_MSG);

        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        Ok((manager, local_addr))
    }

    /// Registers all 43 event subscriptions through `WeakCaller` closures.
    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let tick = self.weak_self.clone();
        handler.subscribe_to_event(
            "tick_event",
            Box::new(move |_| WeakCaller::call_0(tick.clone(), Self::tick)),
        );
        macro_rules! subscribe {
            ($name:expr, $method:ident) => {{
                let caller = self.weak_self.clone();
                handler.subscribe_to_event(
                    $name,
                    Box::new(move |event| WeakCaller::call(caller.clone(), Self::$method, event)),
                );
            }};
        }
        subscribe!("connection_removed_event", handle_connection_removed_event);
        subscribe!(
            "ban_connection_request_event",
            handle_ban_connection_request_event
        );
        subscribe!("clear_bans_request_event", handle_clear_bans_request_event);
        subscribe!("new_connection_event", forward_connection_specific_event);
        subscribe!("bot_added_event", forward_connection_specific_event);
        for name in [
            "player_info_event",
            "entity_removed_event",
            "soldier_info_event",
            "target_info_event",
            "team_info_event",
            "remove_team_event",
            "pos_info_event",
            "life_info_event",
            "life_queued_death_event",
            "game_state_info_event",
            "function_fire_event",
            "function_info_event",
            "function_active_event",
            "function_points_event",
            "clear_obstacles_event",
            "add_obstacle_event",
            "destroy_obstacle_event",
            "queue_destroy_obstacle_event",
            "turn_info_event",
            "effect_info_event",
            "axis_mode_info_event",
            "function_mode_info_event",
            "turn_mode_info_event",
            "time_mode_info_event",
            "end_of_turn_info_event",
            "game_name_info_event",
            "skin_graphics_info_event",
            "face_graphics_info_event",
            "hat_graphics_info_event",
            "entity_effect_info_event",
            "turn_limit_info_event",
            "turn_count_info_event",
            "name_info_event",
            "color_info_event",
            "rank_info_event",
            "lock_info_event",
            "chat_message_event",
        ] {
            subscribe!(name, forward_event);
        }
    }

    /// Returns the first connection ID in map iteration order, or `None` if no client is connected.
    pub fn get_client_id(&self) -> Option<u32> {
        self.connections.keys().next().copied()
    }

    fn queue_removal(&self, connection_id: u32) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id,
                reason: None,
            }));
    }

    /// Accepts pending connections, drains complete inbound event frames, and disconnects timed-out peers.
    pub fn tick(&mut self) {
        loop {
            match self.listener.accept() {
                Ok((stream, address)) => {
                    let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                    stream.set_nonblocking(true).expect("Cannot set non-blocking");
                    let list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
                    list.borrow_mut().register_connection(id, address.ip());
                    self.connections.insert(id, ConnectionInfo { address, stream });
                    #[cfg(not(feature = "player-build"))]
                    crate::_scaffold::server_scope::record_accept(&self.event_queue);
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => {
                    println!(
                        "[{}] src/graphwar_server_connection_handler.rs:196 - {}",
                        chrono::Utc::now(),
                        format!("IO error: {e}"),
                    );
                    break;
                }
            }
        }
        for (&id, info) in &mut self.connections {
            // Sample the current tick before reading frames, releasing the RefCell borrow immediately.
            let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
                .unwrap();
            let now = clock.borrow().current_tick();
            let stream = &mut info.stream;
            loop {
                let event = match GraphwarStreamBuffer::read_event(stream) {
                    Ok(Some(event)) => event,
                    Ok(None) => break,
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                    Err(_) => {
                        // Dispatch synthetic ConnectionRemoved on stream error without refreshing last_received.
                        let removal = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                            connection_id: id,
                            reason: None,
                        });
                        GraphwarRemoteEventHandler::handle_client_remote_event(
                            id, removal, stream, &self.event_queue, &self.modules,
                        );
                        break;
                    }
                };
                GraphwarRemoteEventHandler::handle_client_remote_event(
                    id, event, stream, &self.event_queue, &self.modules,
                );
                self.last_received.insert(id, now);
            }
        }
        let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
            .unwrap();
        let now = clock.borrow().current_tick();
        if self.connections.len() > 1 || self.check_single_connection {
            for (&id, &last) in &self.last_received {
                if now > last.wrapping_add(CONNECTION_TIMEOUT) {
                    self.queue_removal(id);
                }
            }
        }
    }

    /// Forwards the removal notice to the client, shuts down its socket, and clears per-connection state.
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::ConnectionRemoved(removed) = event else {
            panic!("explicit panic")
        };
        let id = removed.connection_id;
        let removed = removed.clone();
        // The preliminary lookup does not gate forwarding.
        let _ = self.connections.get(&id);
        let notice = GraphwarEvent::ConnectionRemoved(removed);
        self.forward_connection_specific_event(&notice);
        if let Some(info) = self.connections.remove(&id) {
            let _ = info.stream.shutdown(Shutdown::Both);
        }
        self.last_received.remove(&id);
        let list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        list.borrow_mut().deregister_connection(id);
    }

    /// Adds the target connection's IP address to the ban list unless it matches the leader's IP.
    pub fn handle_ban_connection_request_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::BanConnectionRequest(ge::BanConnectionRequestEvent {
            player_connection_id,
            leader_connection_id,
        }) = event
        else {
            panic!("explicit panic")
        };
        let list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        let player = list.borrow().get_connection_ip(*player_connection_id);
        let leader = list.borrow().get_connection_ip(*leader_connection_id);
        if let Some(ip) = player {
            if leader != Some(ip) {
                list.borrow_mut().ban_ip(ip);
            }
        }
    }

    /// Clears the banned IP set while keeping active `connection_id -> IpAddr` mappings intact.
    pub fn handle_clear_bans_request_event(&mut self, _event: &GraphwarEvent) {
        let list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        list.borrow_mut().clear_bans();
    }

    /// Sends a connection-targeted event (`NewConnection`, `BotAdded`, or `ConnectionRemoved`)
    /// only to the specified recipient if still connected.
    pub fn forward_connection_specific_event(&mut self, event: &GraphwarEvent) {
        let id = match *event {
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id })
            | GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id, .. })
            | GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent { connection_id, .. }) => connection_id,
            _ => panic!("explicit panic"),
        };
        let Some(info) = self.connections.get_mut(&id) else {
            return;
        };
        if let Err(_error) = GraphwarStreamBuffer::write_event(&mut info.stream, event) {
            self.queue_removal(id);
        }
    }

    /// Broadcasts `event` to every active connection, queueing [`ConnectionRemovedEvent`] on write failure.
    pub fn forward_event(&mut self, event: &GraphwarEvent) {
        for (&connection_id, info) in &mut self.connections {
            if let Err(_error) = GraphwarStreamBuffer::write_event(&mut info.stream, event) {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    }));
            }
        }
    }
}
