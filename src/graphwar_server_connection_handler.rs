//! Server connections, incoming requests and event forwarding.

use std::cell::RefCell;
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::rc::{Rc, Weak};

use crate::graphwar_ban_list::GraphwarBanList;
use crate::graphwar_event::{self as ge, ConnectionRemovedEvent, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_server::SERVER_NONBLOCKING_ERR_MSG;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

pub struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener> {
    pub weak_self: Weak<RefCell<Self>>,
    pub tcp_listener: L,
    #[cfg(feature = "player-build")]
    pub connections: HashMap<u32, ConnectionInfo>,
    #[cfg(not(feature = "player-build"))]
    pub connections: HashMap<u32, ConnectionInfo<L::Stream>>,
    pub last_received: HashMap<u32, u32>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub local_port: u16,
    pub check_single_connection: bool,
}

impl<#[cfg(not(feature = "player-build"))] L: ServerListener> GraphwarServerConnectionHandler<L> {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        #[cfg(feature = "player-build")] requested_port: Option<u16>,
        #[cfg(not(feature = "player-build"))] bind: impl FnOnce() -> io::Result<L>,
        check_single_connection: bool,
    ) -> io::Result<BoundServer<Self>> {
        #[cfg(feature = "player-build")]
        let tcp_listener = match requested_port {
            Some(port) => L::bind("[::]:".to_owned() + &port.to_string()),
            None => L::bind(crate::graphwar_game_server::SERVER_DEFAULT_BIND_ADDR),
        }?;
        #[cfg(not(feature = "player-build"))]
        let tcp_listener = bind()?;
        let listening_address = tcp_listener.local_addr().unwrap();
        let local_port = listening_address.port();

        let connection_handler = Rc::new_cyclic(|weak| {
            let handler = Self {
                weak_self: weak.clone(),
                tcp_listener,
                connections: HashMap::new(),
                last_received: HashMap::new(),
                event_queue,
                modules,
                local_port,
                check_single_connection,
            };
            RefCell::new(handler)
        });

        // Configure the socket and subscribe in separate borrows.
        connection_handler.borrow_mut().tcp_listener.set_nonblocking(true).expect(SERVER_NONBLOCKING_ERR_MSG);

        connection_handler.borrow_mut().subscribe_to_events_event_handler(handler);
        #[cfg(not(feature = "player-build"))]
        let connection_handler = (connection_handler, listening_address);
        Ok(connection_handler)
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "tick_event",
            Box::new(move |_| WeakCaller::call_0(owner.clone(), Self::tick)),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "connection_removed_event",
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::handle_connection_removed_event, event)
            }),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "ban_connection_request_event",
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::handle_ban_connection_request_event, event)
            }),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "clear_bans_request_event",
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::handle_clear_bans_request_event, event)
            }),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "new_connection_event",
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::forward_connection_specific_event, event)
            }),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            "bot_added_event",
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::forward_connection_specific_event, event)
            }),
        );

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
            let owner = self.weak_self.clone();
            handler.subscribe_to_event(
                name,
                Box::new(move |event| {
                    WeakCaller::call(owner.clone(), Self::forward_event, event)
                }),
            );
        }
    }

    /// Return the first client in map iteration order.
    pub fn get_client_id(&self) -> Option<u32> {
        self.connections.keys().next().copied()
    }

    /// Read pending events before applying the inactivity limit.
    pub fn tick(&mut self) {
        self.accept_connections();
        self.receive_events();
        self.check_timeouts();
    }

    fn accept_connections(&mut self) {
        let error = loop {
            match self.tcp_listener.accept() {
                Ok((tcp_stream, address)) => {
                    self.add_connection(tcp_stream, address);
                }
                Err(error) => break error,
            }
        };
        if error.kind() != io::ErrorKind::WouldBlock {
            let now = chrono::Utc::now();
            let message = format!("IO error: {error}");
            println!(concat!("[{}] src/graphwar_server_connection_handler.rs:", line!(), " - {}"), now, message);
        }
    }

    fn add_connection(&mut self,
        #[cfg(feature = "player-build")] tcp_stream: TcpStream,
        #[cfg(not(feature = "player-build"))] tcp_stream: L::Stream,
        address: SocketAddr,
    ) {
        let connection_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        tcp_stream.set_nonblocking(true).expect("Cannot set non-blocking");
        let ban_list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        ban_list.borrow_mut().register_connection(connection_id, address.ip());
        self.connections.insert(connection_id, ConnectionInfo { address, stream: tcp_stream });
        #[cfg(not(feature = "player-build"))]
        crate::_scaffold::server_scope::record_accept(&self.event_queue);
    }

    fn remove_connection(&mut self, removed: ConnectionRemovedEvent) {
        let connection_id = removed.connection_id;
        let _ = self.connections.get(&connection_id);
        let notice = GraphwarEvent::ConnectionRemoved(removed);
        self.forward_connection_specific_event(&notice);

        if let Some(info) = self.connections.remove(&connection_id) {
            let _ = info.stream.shutdown(Shutdown::Both);
        }
        self.last_received.remove(&connection_id);
        let ban_list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        ban_list.borrow_mut().deregister_connection(connection_id);
    }

    /// Skip players sharing the room leader's address.
    /// Both lookups run even if the first misses.
    pub fn handle_ban_connection_request_event(&mut self, event: &GraphwarEvent) {
        match event {
            GraphwarEvent::BanConnectionRequest(request) => {
                let ban_list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
                let player_ip = ban_list.borrow().get_connection_ip(request.player_connection_id);
                let leader_ip = ban_list.borrow().get_connection_ip(request.leader_connection_id);
                if let Some(ip) = player_ip {
                    if leader_ip != Some(ip) {
                        ban_list.borrow_mut().ban_ip(ip);
                    }
                }
            }
            _ => panic!("explicit panic"),
        }
    }

    pub fn handle_clear_bans_request_event(&mut self, _event: &GraphwarEvent) {
        let ban_list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(&self.modules).unwrap();
        ban_list.borrow_mut().clear_bans();
    }

    fn receive_from(connection_id: u32,
        #[cfg(feature = "player-build")] stream: &mut TcpStream,
        #[cfg(not(feature = "player-build"))] stream: &mut impl ServerStream,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
        last_received: &mut HashMap<u32, u32>,
    ) {
        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(modules).unwrap();
        let current_tick = tick_handler.borrow().current_tick();
        loop {
            let event = match GraphwarStreamBuffer::read_event(stream) {
                Ok(Some(event)) => event,
                Ok(None) => break,
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                Err(_) => {
                    let event = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    });
                    GraphwarRemoteEventHandler::handle_client_remote_event(
                        connection_id, event, stream, event_queue, modules,
                    );
                    break;
                }
            };

            GraphwarRemoteEventHandler::handle_client_remote_event(
                connection_id, event, stream, event_queue, modules,
            );
            last_received.insert(connection_id, current_tick);
        }
    }

    fn receive_events(&mut self) {
        for (&id, info) in &mut self.connections {
            Self::receive_from(id, &mut info.stream, &self.event_queue, &self.modules, &mut self.last_received);
        }
    }

    fn check_timeouts(&mut self) {
        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules).unwrap();
        let current_tick = tick_handler.borrow().current_tick();

        if self.connections.len() > 1 || self.check_single_connection {
            for (&connection_id, &last_tick) in &self.last_received {
                let deadline = last_tick.wrapping_add(CONNECTION_TIMEOUT);
                if current_tick > deadline {
                    let event = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    });

                    self.event_queue.borrow_mut().add_event(event);
                }
            }
        }
    }

    /// Keep the reason alive while notifying and removing the peer.
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        match event {
            GraphwarEvent::ConnectionRemoved(removed) => {
                let removed = removed.clone();
                self.remove_connection(removed);
            }
            _ => panic!("explicit panic"),
        }
    }

    /// Forward the three targeted notifications to their recipient only.
    pub fn forward_connection_specific_event(&mut self, event: &GraphwarEvent) {
        let connection_id = match *event {
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id })
            | GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id, .. })
            | GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent { connection_id, .. }) => connection_id,
            _ => panic!("explicit panic"),
        };

        if let Some(info) = self.connections.get_mut(&connection_id) {
            match GraphwarStreamBuffer::write_event(&mut info.stream, event) {
                Err(_error) => {
                    let removal = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    });
                    self.event_queue.borrow_mut().add_event(removal);
                }
                Ok(()) => {}
            }
        }
    }

    pub fn forward_event(&mut self, event: &GraphwarEvent) {
        for (&connection_id, info) in &mut self.connections {
            match GraphwarStreamBuffer::write_event(&mut info.stream, event) {
                Err(_error) => {
                    let removal = GraphwarEvent::ConnectionRemoved(
                        ConnectionRemovedEvent { connection_id, reason: None },
                    );
                    self.event_queue.borrow_mut().add_event(removal);
                }
                Ok(()) => {}
            }
        }
    }
}

/// Disconnect after more than this many ticks without a complete frame.
pub const CONNECTION_TIMEOUT: u32 = 600;

/// A peer and its stream remain paired until the connection is removed.
#[repr(C)]
pub struct ConnectionInfo<S = TcpStream> {
    pub address: SocketAddr,
    pub stream: S,
}

#[cfg(feature = "player-build")]
type L = TcpListener;

// Keep the complete bound address for scripted clocks only.
#[cfg(feature = "player-build")]
type BoundServer<T> = Rc<RefCell<T>>;
#[cfg(not(feature = "player-build"))]
type BoundServer<T> = (Rc<RefCell<T>>, SocketAddr);

/// Listener abstraction defaulting to [`TcpListener`] and supporting deterministic test streams.
pub trait ServerListener: 'static {
    #[cfg(feature = "player-build")]
    fn bind(address: impl std::net::ToSocketAddrs) -> io::Result<Self> where Self: Sized;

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
    #[inline(always)]
    #[cfg(feature = "player-build")]
    fn bind(address: impl std::net::ToSocketAddrs) -> io::Result<Self> {
        TcpListener::bind(address)
    }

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

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type Handler = GraphwarServerConnectionHandler<TcpListener>;

    let extra = if cfg!(windows) { 8 } else { 0 };
    assert!(size_of::<Handler>() == 128 + extra);
    assert!(offset_of!(Handler, weak_self) == 0);
    assert!(offset_of!(Handler, tcp_listener) == if cfg!(windows) { 8 } else { 120 });
    assert!(offset_of!(Handler, connections) == 8 + extra);
    assert!(offset_of!(Handler, last_received) == 56 + extra);
    assert!(offset_of!(Handler, event_queue) == 104 + extra);
    assert!(offset_of!(Handler, modules) == 112 + extra);
    assert!(offset_of!(Handler, local_port) == if cfg!(windows) { 128 } else { 124 });
    assert!(offset_of!(Handler, check_single_connection) == if cfg!(windows) { 130 } else { 126 });
};
