//! Client connection lifecycle, handshake and framed events.

use std::cell::RefCell;
use std::io::{self, Write};
use std::net::{SocketAddr, TcpStream};
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

use crate::graphwar_event::{self as ge, ConnectionRemovedEvent, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::{GraphwarGameState as GameState, GraphwarGameStateManager};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::weak_caller::WeakCaller;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ConnectionState {
    Disconnected = 0,
    Connecting = 1,
    Connected = 2,
    Failed = 3,
}

#[repr(C)]
pub struct GraphwarClientConnectionHandler<S: Send = TcpStream> {
    pub connection_id: Option<u32>,
    pub addr: SocketAddr,
    pub weak_self: Weak<RefCell<Self>>,
    pub tcp_stream: Arc<Mutex<Option<S>>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub connection_state: Arc<Mutex<ConnectionState>>,
    pub join_handle: Option<JoinHandle<()>>,
    /// Only the first tick after the worker finishes performs the transition.
    pub latched: bool,
}

impl<#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] Stream: Transport + Send + 'static> GraphwarClientConnectionHandler<Stream> {
    pub fn new(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        addr: SocketAddr,
    ) -> Rc<RefCell<Self>> {
        let connection_handler = Rc::new_cyclic(|weak| {
            let handler = Self {
                weak_self: weak.clone(),
                connection_id: None,
                addr,
                tcp_stream: Arc::new(Mutex::new(None)),
                event_queue,
                modules,
                connection_state: Arc::new(Mutex::new(ConnectionState::Disconnected)),
                join_handle: None,
                latched: false,
            };
            RefCell::new(handler)
        });

        connection_handler.borrow_mut().subscribe_to_events_event_handler(event_handler);
        connection_handler
    }

    const REQUESTS: [&str; 24] = [
        "tick_request_event",
        "new_connection_request_event",
        "new_player_request_event",
        "game_start_request_event",
        "function_fire_request_event",
        "function_update_request_event",
        "change_team_request_event",
        "remove_player_request_event",
        "add_soldier_request_event",
        "remove_soldier_request_event",
        "axis_mode_change_request_event",
        "function_mode_change_request_event",
        "turn_mode_change_request_event",
        "time_mode_change_request_event",
        "game_name_request_event",
        "new_bot_request_event",
        "name_request_event",
        "skin_graphics_request_event",
        "face_graphics_request_event",
        "hat_graphics_request_event",
        "functions_calculated_event",
        "rank_request_event",
        "lock_request_event",
        "chat_message_request_event",
    ];

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            EVENT_CONNECTED_TO_SERVER_NAME,
            Box::new(move |event| {
                WeakCaller::call(owner.clone(), Self::handle_connected_to_server, event)
            }),
        );

        let owner = self.weak_self.clone();
        handler.subscribe_to_event(
            EVENT_TICK,
            Box::new(move |_| WeakCaller::call_0(owner.clone(), Self::tick)),
        );

        for name in Self::REQUESTS {
            let owner = self.weak_self.clone();
            handler.subscribe_to_event(
                name,
                Box::new(move |event| {
                    WeakCaller::call(owner.clone(), Self::forward_event, event)
                }),
            );
        }
    }

    /// Publish the stream before making the connected state visible.
    pub fn connect(&mut self) {
        *self.connection_state.lock().unwrap() = ConnectionState::Connecting;
        self.latched = false;

        let addr = self.addr;
        let tcp_stream = self.tcp_stream.clone();
        let connection_state = self.connection_state.clone();

        self.join_handle = Some(std::thread::spawn(move || {
            let timeout = Duration::from_secs(CONNECT_TIMEOUT_SECS);
            match Stream::connect_timeout(&addr, timeout) {
                Ok(mut client_tcp_stream) => {
                    Transport::set_nonblocking(&mut client_tcp_stream, true).expect(MSG_SET_NONBLOCKING);
                    *tcp_stream.lock().unwrap() = Some(client_tcp_stream);
                    *connection_state.lock().unwrap() = ConnectionState::Connected;
                }
                Err(_) => {
                    *connection_state.lock().unwrap() = ConnectionState::Failed;
                }
            }
        }));
    }

    /// Tell the server only if it has already assigned this connection an ID.
    pub fn disconnect(&mut self) {
        if let Some(connection_id) = self.connection_id {
            // A failed write must not prevent the local disconnect.
            if let Some(ref mut tcp_stream) = *self.tcp_stream.lock().unwrap() {
                let event = Self::connection_removed(connection_id);
                let _ = GraphwarStreamBuffer::write_event(tcp_stream, &event);
            }
        }

        *self.tcp_stream.lock().unwrap() = None;
        *self.connection_state.lock().unwrap() = ConnectionState::Disconnected;
    }

    pub fn get_connection_state(&self) -> ConnectionState {
        *self.connection_state.lock().unwrap()
    }

    /// A pending worker does not prevent reading a stream it has already published.
    pub fn tick(&mut self) {
        if !self.latched {
            self.check_connection();
        }

        // A busy or poisoned stream is skipped for this tick.
        let Ok(mut guard) = self.tcp_stream.try_lock() else {
            return;
        };

        if let Some(ref mut tcp_stream) = *guard {
            self.receive_events(tcp_stream);
        }
    }

    /// Join only after the worker publishes a terminal state.
    fn check_connection(&mut self) {
        match self.get_connection_state() {
            ConnectionState::Disconnected | ConnectionState::Connecting => {}

            ConnectionState::Connected => {
                self.latched = true;
                self.join_thread();

                // Acquire the queue before constructing the version strings.
                self.event_queue.borrow_mut()
                    .add_event(GraphwarEvent::make_new_connection_request_event());
            }

            ConnectionState::Failed => {
                self.latched = true;
                self.join_thread();

                let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(&self.modules).unwrap();
                state_manager.borrow_mut().set_state(GameState::Disconnected);
            }
        }
    }

    fn join_thread(&mut self) {
        if let Some(join_handle) = self.join_handle.take() {
            join_handle.join().expect(MSG_JOIN_FAILED);
        }
    }

    fn receive_events(&self, tcp_stream: &mut Stream) {
        loop {
            match GraphwarStreamBuffer::read_event(tcp_stream) {
                Ok(Some(event)) => self.dispatch(event),
                Ok(None) => break,
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                Err(_) => {
                    if let Some(connection_id) = self.connection_id {
                        self.dispatch(Self::connection_removed(connection_id));
                    }
                    break;
                }
            }
        }
    }

    fn dispatch(&self, event: GraphwarEvent) {
        #[cfg(not(feature = "player-build"))]
        crate::_scaffold::receive_probe::record(&self.event_queue, &event);
        GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &self.event_queue,
            &self.modules,
        );
    }

    fn connection_removed(connection_id: u32) -> GraphwarEvent {
        GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
            connection_id,
            reason: None,
        })
    }

    /// The connection ID arrives after the transport starts accepting requests.
    pub fn handle_connected_to_server(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) => {
                self.connection_id = Some(connection_id);
            }
            _ => panic!(),
        }
    }

    /// Keep the lock until the local notification has been dispatched.
    fn forward_event(&mut self, event: &GraphwarEvent) {
        if let Some(ref mut tcp_stream) = *self.tcp_stream.lock().unwrap() {
            if let Err(_error) = GraphwarStreamBuffer::write_event(tcp_stream, event) {
                if let Some(connection_id) = self.connection_id {
                    self.dispatch(Self::connection_removed(connection_id));
                }
            }
        }
    }
}

impl ConnectionState {
    /// Number of valid `ConnectionState` discriminants.
    pub const COUNT: u8 = 4;

    /// Converts a raw state byte (`0..=3`) into a `ConnectionState`.
    pub const fn from_u8(v: u8) -> Option<Self> {
        match v {
            0 => Some(ConnectionState::Disconnected),
            1 => Some(ConnectionState::Connecting),
            2 => Some(ConnectionState::Connected),
            3 => Some(ConnectionState::Failed),
            _ => None,
        }
    }

    /// Returns the raw discriminant byte (`0..=3`).
    pub const fn as_u8(self) -> u8 {
        self as u8
    }
}

pub const CONNECT_TIMEOUT_SECS: u64 = 30;
pub const MSG_SET_NONBLOCKING: &str = "Cannot set client tpc stream non-blocking";
pub const MSG_SPAWN_FAILED: &str = "failed to spawn thread";
pub const MSG_JOIN_FAILED: &str = "Failed to join connection thread.";
pub const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0";
pub const NEW_CONNECTION_REQUEST_MINOR: &str = "60";
pub const ERROR_KIND_WOULD_BLOCK: u8 = 13;
pub const EVENT_TICK: &str = "tick_event";
pub const EVENT_CONNECTED_TO_SERVER_NAME: &str = "connected_to_server_event";

pub const FORWARDED_REQUEST_EVENTS: [&str; 24] = GraphwarClientConnectionHandler::<TcpStream>::REQUESTS;
pub const SUBSCRIBED_EVENT_COUNT: usize = FORWARDED_REQUEST_EVENTS.len() + 2;

#[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
type Stream = TcpStream;

/// Stream abstraction supporting timed connection establishment and non-blocking reads/writes.
pub trait Transport: PeekRead + Write {
    /// Connects to `addr` with a bounded timeout.
    fn connect_timeout(addr: &SocketAddr, timeout: Duration) -> io::Result<Self>
    where
        Self: Sized;
    /// Configures non-blocking I/O mode on the stream.
    fn set_nonblocking(&mut self, nonblocking: bool) -> io::Result<()>;
}

impl Transport for TcpStream {
    fn connect_timeout(addr: &SocketAddr, timeout: Duration) -> io::Result<Self> {
        TcpStream::connect_timeout(addr, timeout)
    }

    fn set_nonblocking(&mut self, nonblocking: bool) -> io::Result<()> {
        TcpStream::set_nonblocking(self, nonblocking)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_client_connection_handler__function_bodies_tests.rs"]
mod function_bodies_tests;
