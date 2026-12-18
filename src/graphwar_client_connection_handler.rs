//! Client-side TCP connection state machine and frame forwarder.
//! Manages asynchronous socket connection attempts, forwards outbound request events, and drains inbound server frames into `GraphwarRemoteEventHandler`.

use std::cell::RefCell;
use std::io::{self, Write};
use std::net::{SocketAddr, TcpStream};
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_event::{self as ge, ConnectionRemovedEvent, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
#[cfg(all(test, not(feature = "player-build")))]
use crate::graphwar_remote_event_handler::ModuleContainerRemoteHost;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_client_connection_handler::*;

/// Four-state client transport lifecycle stored inside `Arc<Mutex<ConnectionState>>`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum ConnectionState {
    /// No active connection (initial state and post-`disconnect` state).
    Disconnected = 0,
    /// `connect()` has launched the background TCP connection thread.
    Connecting = 1,
    /// TCP connection succeeded and non-blocking mode is active.
    Connected = 2,
    /// Background TCP connection attempt timed out or failed.
    Failed = 3,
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

/// TCP connection attempt timeout in seconds.
pub const CONNECT_TIMEOUT_SECS: u64 = 30;

/// Panic message emitted if configuring non-blocking mode on the client stream fails.
pub const MSG_SET_NONBLOCKING: &str = "Cannot set client tpc stream non-blocking";

/// Panic message emitted if spawning the background connection thread fails.
pub const MSG_SPAWN_FAILED: &str = "failed to spawn thread";

/// Panic message emitted if joining the background connection thread fails.
pub const MSG_JOIN_FAILED: &str = "Failed to join connection thread.";

/// Protocol major version sent in `NewConnectionRequestEvent`.
pub const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0";
/// Protocol minor version sent in `NewConnectionRequestEvent`.
pub const NEW_CONNECTION_REQUEST_MINOR: &str = "60";

/// `io::ErrorKind::WouldBlock` discriminant ignored during non-blocking frame reads.
pub const ERROR_KIND_WOULD_BLOCK: u8 = 13;

/// Event name driving per-tick state checks and non-blocking socket reads.
pub const EVENT_TICK: &str = "tick_event";

/// Event name delivering the server-assigned `connection_id` after handshake.
pub const EVENT_CONNECTED_TO_SERVER_NAME: &str = "connected_to_server_event";

/// Outbound client request event names forwarded verbatim to the server stream.
pub const FORWARDED_REQUEST_EVENTS: [&str; 24] = [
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

/// Total number of event subscriptions registered by `GraphwarClientConnectionHandler::new`.
pub const SUBSCRIBED_EVENT_COUNT: usize = FORWARDED_REQUEST_EVENTS.len() + 2;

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

/// Environment captured by the background connection thread spawned in `connect()`.
#[repr(C)]
pub struct ConnectThreadEnv<S> {
    /// Target server socket address.
    pub addr: SocketAddr,
    /// Shared framed stream slot populated on success.
    pub stream: Arc<Mutex<Option<GraphwarStreamBuffer<S>>>>,
    /// Shared connection state updated by the connect worker.
    pub state: Arc<Mutex<ConnectionState>>,
}

/// Manages client TCP connectivity, handshake dispatch, outbound request forwarding, and inbound frame polling.
#[repr(C)]
pub struct GraphwarClientConnectionHandler<S: Send> {
    /// Assigned server `connection_id` once `ConnectedToServer` is received.
    pub connection_id: Option<u32>,
    /// Target server socket address.
    pub addr: SocketAddr,
    /// Weak self-reference captured by event handler callbacks.
    pub weak_self: Weak<RefCell<Self>>,
    /// Framed transport buffer (`None` while disconnected).
    pub stream: Arc<Mutex<Option<GraphwarStreamBuffer<S>>>>,
    /// Shared outbound/local event queue.
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    /// Weak handle to the client module container.
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    /// Shared connection state updated by the background connection thread.
    pub state: Arc<Mutex<ConnectionState>>,
    /// Join handle for the active background connection thread, if any.
    pub join_handle: Option<JoinHandle<()>>,
    /// One-shot latch ensuring post-connect transition logic runs at most once per `connect()`.
    pub latched: bool,
}

impl<S: Transport + Send + 'static> GraphwarClientConnectionHandler<S> {
    /// Initializes a disconnected client connection handler and registers all 26 event subscriptions.
    pub fn new(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        addr: SocketAddr,
    ) -> Rc<RefCell<Self>> {
        let handler = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                weak_self: weak.clone(),
                connection_id: None,
                addr,
                stream: Arc::new(Mutex::new(None)),
                event_queue,
                modules,
                state: Arc::new(Mutex::new(ConnectionState::Disconnected)),
                join_handle: None,
                latched: false,
            })
        });
        handler
            .borrow_mut()
            .subscribe_to_events_event_handler(event_handler);
        handler
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let connected = self.weak_self.clone();
        handler.subscribe_to_event(
            EVENT_CONNECTED_TO_SERVER_NAME,
            Box::new(move |event| {
                WeakCaller::call(connected.clone(), Self::handle_connected_to_server, event);
            }),
        );
        let tick = self.weak_self.clone();
        handler.subscribe_to_event(
            EVENT_TICK,
            Box::new(move |_| {
                WeakCaller::call_0(tick.clone(), Self::tick);
            }),
        );
        for name in FORWARDED_REQUEST_EVENTS {
            let caller = self.weak_self.clone();
            handler.subscribe_to_event(
                name,
                Box::new(move |event| {
                    WeakCaller::call(caller.clone(), Self::forward_event, event);
                }),
            );
        }
    }

    /// Marks the state as `Connecting`, clears the transition latch, and spawns the TCP connect worker.
    pub fn connect(&mut self) {
        *self.state.lock().unwrap() = ConnectionState::Connecting;
        self.latched = false;
        let env = ConnectThreadEnv {
            addr: self.addr,
            stream: Arc::clone(&self.stream),
            state: Arc::clone(&self.state),
        };
        let handle = std::thread::spawn(Self::connect_thread(env));
        self.join_handle = Some(handle);
    }

    /// Closure executed on the background thread to establish a non-blocking TCP connection.
    fn connect_thread(env: ConnectThreadEnv<S>) -> impl FnOnce() + Send {
        move || match S::connect_timeout(&env.addr, Duration::new(CONNECT_TIMEOUT_SECS, 0)) {
            Ok(mut stream) => {
                stream.set_nonblocking(true).expect(MSG_SET_NONBLOCKING);
                *env.stream.lock().unwrap() = Some(GraphwarStreamBuffer::new(stream));
                *env.state.lock().unwrap() = ConnectionState::Connected;
            }
            Err(_) => {
                *env.state.lock().unwrap() = ConnectionState::Failed;
            }
        }
    }

    /// Sends a best-effort `ConnectionRemoved` frame if shook hands, drops the stream, and resets state to `Disconnected`.
    pub fn disconnect(&mut self) {
        if let Some(connection_id) = self.connection_id {
            if let Some(buffer) = self.stream.lock().unwrap().as_mut() {
                let _ = buffer.write_event(&Self::connection_removed(connection_id));
            }
        }
        *self.stream.lock().unwrap() = None;
        *self.state.lock().unwrap() = ConnectionState::Disconnected;
    }

    /// Serializes and writes an outbound request event to the stream, dispatching a local disconnect event on I/O failure.
    fn forward_event(&mut self, event: &GraphwarEvent) {
        let mut guard = self.stream.lock().unwrap();
        let Some(buffer) = guard.as_mut() else { return };
        if buffer.write_event(event).is_err() {
            if let Some(connection_id) = self.connection_id {
                self.dispatch(Self::connection_removed(connection_id));
            }
        }
    }

    fn connection_removed(connection_id: u32) -> GraphwarEvent {
        GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
            connection_id,
            reason: None,
        })
    }

    /// Reads the current `ConnectionState`.
    pub fn get_connection_state(&self) -> ConnectionState {
        *self.state.lock().unwrap()
    }

    /// Records the server-assigned `connection_id` from `ConnectedToServer`.
    pub fn handle_connected_to_server(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) = *event
        else {
            panic!("explicit panic");
        };
        self.connection_id = Some(connection_id);
    }

    /// Handles post-connection state transitions once per attempt and drains all available inbound frames.
    pub fn tick(&mut self) {
        if !self.latched {
            match self.get_connection_state() {
                ConnectionState::Disconnected | ConnectionState::Connecting => {}
                ConnectionState::Connected => {
                    self.latched = true;
                    self.join_thread();
                    self.event_queue
                        .borrow_mut()
                        .add_event(GraphwarEvent::make_new_connection_request_event());
                }
                ConnectionState::Failed => {
                    self.latched = true;
                    self.join_thread();
                    let manager =
                        GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(
                            &self.modules,
                        )
                        .unwrap();
                    manager.borrow_mut().set_state(GameState::Disconnected);
                }
            }
        }
        // Skip reading this tick if the stream mutex is currently contended.
        let Ok(mut guard) = self.stream.try_lock() else {
            return;
        };
        let Some(buffer) = guard.as_mut() else { return };
        loop {
            match buffer.read_event() {
                Ok(Some(event)) => self.dispatch(event),
                Ok(None) => break,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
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

    fn join_thread(&mut self) {
        if let Some(handle) = self.join_handle.take() {
            handle.join().expect(MSG_JOIN_FAILED);
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_client_connection_handler__function_bodies_tests.rs"]
mod function_bodies_tests;
