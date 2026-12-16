//! 服务端第 3 槽。Linux `0x4500c0` 依次安装 20 个管理器，`0x5229d0` 为本类型
//! 分配 152 B（计数及借用位 24 B + 数据 128 B）。`0x450810..0x450f29` 登记 43 项。
//! 连接表保存完整 SocketAddr 和流，第二张表只在收到消息后写入 tick。
//! 〔观测〕`tools/server_connection_oracle.py` 从线程入口运行到端口通知前，
//! 继续执行队列、原版帧读写和回调。地址为 Linux ELF vaddr。
//! 〔观测〕Mac 两架构给出 ConnectionInfo 类型名。其字段拼写未知，测试传输与对拍辅助见 _scaffold。

use std::cell::RefCell;
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::rc::{Rc, Weak};

use crate::events::Event;
use crate::graphwar_ban_list::GraphwarBanList;
use crate::graphwar_event::{self as ge, ConnectionRemovedEvent, GraphwarEvent};
use crate::graphwar_event_handler::{GraphwarEventHandler, dispatch_name};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

pub use crate::_scaffold::offline_handshake::{RoomState, on_new_connection, to_wire};

/// 原版模块名（arm64 `.symtab` 里的 `graphwarrust::graphwar_server_connection_handler`）。
pub const MODULE: &str = "graphwar_server_connection_handler";

/// `panic::Location` 里逐字节出现的源文件名 —— 与 `MODULE` 同名，就是 §1 那六条的证据侧。
pub const SOURCE_FILE: &str = "src/graphwar_server_connection_handler.rs";

/// 与真二进制对照的锚定强度（判据同 `fixtures/name_to_addr.tsv`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    /// 双向唯一 `(file,line,col)` 锚。
    Unique,
    /// 无直接一对一锚，但按「一个名字只对应一个地址」消去后只剩一个候选。
    DeducedByElimination,
    /// 该函数不引用任何 `Location`，名字无法落地（纯胶水/纯内联）。
    NoAnchor,
}

/// 一个已归属的函数（**证据行**，不是行为实现）。
///
/// arm64 一列取自 Android 2.0.60 的 .symtab，地址均为 ELF vaddr。
#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    /// x86 steam 2026-08-28 构建的 ELF vaddr（RVA）。
    pub x86: u64,
    pub arm64: u64,
    /// `fixtures/name_to_addr_v2.tsv` 记的第一个 `(line, col)` 锚。
    pub loc_first: (u32, u32),
    /// `fixtures/boundary_audit.tsv` 里该函数落在本文件的锚点行数。
    pub loc_lines: u32,
    pub link: Link,
}

/// 有 Linux panic::Location 锚的六个入口。构造还包括 0x5229d0 和调用侧的订阅登记。
pub const FUNCTIONS: &[Func] = &[
    Func {
        name: "GraphwarServerConnectionHandler::forward_event",
        x86: 0x45_a560,
        arm64: 0x48_badc,
        loc_first: (350, 38),
        loc_lines: 1,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_clear_bans_request_event",
        x86: 0x45_a6b0,
        arm64: 0x48_bc28,
        loc_first: (247, 97),
        loc_lines: 2,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_connection_removed_event",
        x86: 0x45_a7b0,
        arm64: 0x48_bd30,
        loc_first: (224, 97),
        loc_lines: 3,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::forward_connection_specific_event",
        x86: 0x45_aab0,
        arm64: 0x48_c02c,
        loc_first: (326, 18),
        loc_lines: 2,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_ban_connection_request_event",
        x86: 0x45_ad30,
        arm64: 0x48_c32c,
        loc_first: (233, 105),
        loc_lines: 4,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::tick",
        x86: 0x45_b020,
        arm64: 0x48_c644,
        loc_first: (206, 42),
        loc_lines: 8,
        link: Link::Unique,
    },
];

/// 登记顺序来自 0x450810..0x450f29。第 7 项起共用 0x45ac90。
pub const SUBSCRIPTIONS: [Event; 43] = [
    Event::TickEvent,
    Event::ConnectionRemoved,
    Event::BanConnectionRequest,
    Event::ClearBansRequest,
    Event::NewConnection,
    Event::BotAdded,
    Event::PlayerInfo,
    Event::EntityRemoved,
    Event::SoldierInfo,
    Event::TargetInfo,
    Event::TeamInfo,
    Event::RemoveTeam,
    Event::PosInfo,
    Event::LifeInfo,
    Event::LifeQueuedDeath,
    Event::GameStateInfo,
    Event::FunctionFire,
    Event::FunctionInfo,
    Event::FunctionActive,
    Event::FunctionPoints,
    Event::ClearObstacles,
    Event::AddObstacle,
    Event::DestroyObstacle,
    Event::QueueDestroyObstacle,
    Event::TurnInfo,
    Event::EffectInfo,
    Event::AxisModeInfo,
    Event::FunctionModeInfo,
    Event::TurnModeInfo,
    Event::TimeModeInfo,
    Event::EndOfTurnInfo,
    Event::GameNameInfo,
    Event::SkinGraphicsInfo,
    Event::FaceGraphicsInfo,
    Event::HatGraphicsInfo,
    Event::EntityEffectInfo,
    Event::TurnLimitInfo,
    Event::TurnCountInfo,
    Event::NameInfo,
    Event::ColorInfo,
    Event::RankInfo,
    Event::LockInfo,
    Event::ChatMessage,
];

/// 0x45b5b0。与时钟模块 +64 的 u32 tick 使用相同单位。
pub const CONNECTION_TIMEOUT: u32 = 600;

/// 保持实际传输为标准库类型。集成测试可在相同读写循环下注入分段字节流。
pub trait ServerListener: 'static {
    type Stream: ServerStream;

    fn local_addr(&self) -> io::Result<SocketAddr>;
    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()>;
    fn accept(&self) -> io::Result<(Self::Stream, SocketAddr)>;
}

pub trait ServerStream: PeekRead + Write {
    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()>;
    fn shutdown(&self, how: Shutdown) -> io::Result<()>;
}

impl ServerListener for TcpListener {
    type Stream = TcpStream;

    fn local_addr(&self) -> io::Result<SocketAddr> {
        TcpListener::local_addr(self)
    }

    fn set_nonblocking(&self, nonblocking: bool) -> io::Result<()> {
        TcpListener::set_nonblocking(self, nonblocking)
    }

    fn accept(&self) -> io::Result<(Self::Stream, SocketAddr)> {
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

/// Mac HashMap<u32, graphwar_server_connection_handler::ConnectionInfo>。
/// Linux 0x45b1a9..0x45b1e6 将完整 SocketAddr 和流一起传给 insert。
#[repr(C)]
pub struct ConnectionInfo<S = TcpStream> {
    pub address: SocketAddr,
    pub stream: S,
}

/// Linux 0x5229d0。下列偏移从 RefCell 数据区算，RcInner 地址再加 24。
#[repr(C)]
pub struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener> {
    pub weak_self: Weak<RefCell<Self>>,
    /// +8，0x45a5ee 每桶 40 B，键在 +0，流在 +36。
    pub connections: HashMap<u32, ConnectionInfo<L::Stream>>,
    /// +56，0x45b48f 收到完整帧后写键值各 4 B。
    pub last_received: HashMap<u32, u32>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub listener: L,
    pub local_port: u16,
    pub check_single_connection: bool,
}

impl<L: ServerListener> GraphwarServerConnectionHandler<L> {
    /// 0x450727..0x4507f2 读监听端口，创建循环弱引用，再设置非阻塞。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        listener: L,
        check_single_connection: bool,
    ) -> Rc<RefCell<Self>> {
        let local_port = listener.local_addr().expect("bound listener").port();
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
            .borrow()
            .listener
            .set_nonblocking(true)
            .expect(crate::graphwar_game_server::SERVER_NONBLOCKING_ERR_MSG);

        manager.borrow().subscribe_to_events_event_handler(handler);
        manager
    }

    /// Android 0x48c210..0x48c32c 有六个订阅闭包入口，Linux 六个虚表调用点
    /// 为 0x45ac70、0x45ac90、0x45acb0、0x45acd0、0x45acf0、0x45ad10。
    fn subscribe_to_events_event_handler(&self, handler: &mut GraphwarEventHandler) {
        let tick = self.weak_self.clone();
        handler.subscribe_to_event(
            dispatch_name(SUBSCRIPTIONS[0]).unwrap(),
            Box::new(move |_| WeakCaller::call_0(tick.clone(), Self::tick)),
        );
        // 0x956f50..0x957018。每张表只捕获自身 Weak，方法地址写在闭包体内。
        // 两个定向转发槽同码，最后一张表供余下 37 条注册共用。
        macro_rules! subscribe {
            ($tag:expr, $method:ident) => {{
                let caller = self.weak_self.clone();
                handler.subscribe_to_event(
                    dispatch_name($tag).unwrap(),
                    Box::new(move |event| WeakCaller::call(caller.clone(), Self::$method, event)),
                );
            }};
        }
        subscribe!(Event::ConnectionRemoved, handle_connection_removed_event);
        subscribe!(Event::BanConnectionRequest, handle_ban_connection_request_event);
        subscribe!(Event::ClearBansRequest, handle_clear_bans_request_event);
        subscribe!(Event::NewConnection, forward_connection_specific_event);
        subscribe!(Event::BotAdded, forward_connection_specific_event);
        for &tag in &SUBSCRIPTIONS[6..] {
            subscribe!(tag, forward_event);
        }
    }

    /// PE 0x19f6b0，Linux 0x4523a5..0x4523f8 内联到关卡命令。
    /// 按哈希表迭代顺序取首个占用桶的键。连接表为空时返回 None。
    pub fn get_client_id(&self) -> Option<u32> {
        self.connections.keys().next().copied()
    }

    fn ban_list(&self) -> Rc<RefCell<GraphwarBanList>> {
        GraphwarModuleContainer::get_module_wk(&self.modules).expect("GraphwarBanList")
    }

    fn send(stream: &mut L::Stream, event: &GraphwarEvent) -> bool {
        GraphwarStreamBuffer::new(stream).write_event(event).is_ok()
    }

    fn queue_removal(&self, connection_id: u32) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id,
                reason: None,
            }));
    }

    /// 0x45a560。每个流都尝试写一次。失败只向同一队列追加 6，不在遍历中删表。
    pub fn forward_event(&mut self, event: &GraphwarEvent) {
        for (&connection_id, info) in &mut self.connections {
            if !Self::send(&mut info.stream, event) {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    }));
            }
        }
    }

    /// 0x45aab0。5 / 10 取事件 +8 的连接号，6 取 +32。查不到时不写也不排入断线。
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
        if !Self::send(&mut info.stream, event) {
            self.queue_removal(id);
        }
    }

    /// 0x45a7b0。先发带原始原因的 6，再关闭流，删除时间和地址记录。地址封禁保留。
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
            connection_id: id, ..
        }) = *event
        else {
            panic!("explicit panic")
        };
        self.forward_connection_specific_event(event);
        if let Some(info) = self.connections.remove(&id) {
            let _ = info.stream.shutdown(Shutdown::Both);
        }
        self.last_received.remove(&id);
        self.ban_list().borrow_mut().by_connection.remove(&id);
    }

    /// 0x45a6b0。只清地址集合，保留连接到地址的映射。
    /// 0x45ad10 经 0x3d21b0 传入事件。此方法不读载荷，也不校验标签。
    pub fn handle_clear_bans_request_event(&mut self, _event: &GraphwarEvent) {
        self.ban_list().borrow_mut().banned.clear();
    }

    /// 0x45ad30。两枚 u32 都是连接号。先查玩家，再查房主。缺少房主时仍插入。
    pub fn handle_ban_connection_request_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::BanConnectionRequest(ge::BanConnectionRequestEvent {
            player_connection_id,
            leader_connection_id,
        }) = event
        else {
            panic!("explicit panic")
        };
        let list = self.ban_list();
        let mut list = list.borrow_mut();
        if let Some(&address) = list.by_connection.get(player_connection_id) {
            if list.by_connection.get(leader_connection_id) != Some(&address) {
                list.banned.insert(address);
            }
        }
    }

    /// 0x45b020。同一轮先接收新连接，再逐流读到帧不完整或 WouldBlock，最后扫描超时。
    /// 使用时钟模块的读数。帧中即便没有可执行的请求，只要成功读入事件也会刷新时间。
    pub fn tick(&mut self) {
        loop {
            match self.listener.accept() {
                Ok((stream, address)) => {
                    let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                    stream.set_nonblocking(true).expect("Cannot set non-blocking");
                    let list = self.ban_list();
                    list.borrow_mut().by_connection.insert(id, address.ip());
                    self.connections.insert(id, ConnectionInfo { address, stream });
                    crate::_scaffold::server_scope::record_accept(&self.event_queue);
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => {
                    println!("[{}] src/graphwar_server_connection_handler.rs:196 - IO error: {e}", chrono::Utc::now());
                    break;
                }
            }
        }
        for (&id, info) in &mut self.connections {
            // 0x45b3a1..0x45b3ed。保留 Rc 到本流读完，取完刻立刻释放 Ref。
            let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
                .expect("GraphwarTickHandler");
            let now = clock.borrow().current_tick();
            let mut buffer = GraphwarStreamBuffer::new(&mut info.stream);
            loop {
                let event = match buffer.read_event() {
                    Ok(Some(event)) => event,
                    Ok(None) => break,
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                    Err(_) => {
                        // 0x45b4b8..0x45b4fd。读错误经同一上行分派入口，不刷新时间。
                        let removal = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                            connection_id: id,
                            reason: None,
                        });
                        GraphwarRemoteEventHandler::handle_client_remote_event(
                            id, removal, &mut buffer, &self.event_queue, &self.modules,
                        );
                        break;
                    }
                };
                GraphwarRemoteEventHandler::handle_client_remote_event(
                    id, event, &mut buffer, &self.event_queue, &self.modules,
                );
                self.last_received.insert(id, now);
            }
        }
        // 0x45b541。即使本轮一个连接也没有，仍查一次时钟。
        let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
            .expect("GraphwarTickHandler");
        // 0x45b579 比较连接表长度，0x45b62e..0x45b632 用 32 位加法和无符号严格大于。
        let now = clock.borrow().current_tick();
        if self.connections.len() > 1 || self.check_single_connection {
            for (&id, &last) in &self.last_received {
                if now > last.wrapping_add(CONNECTION_TIMEOUT) {
                    self.queue_removal(id);
                }
            }
        }
    }
}
