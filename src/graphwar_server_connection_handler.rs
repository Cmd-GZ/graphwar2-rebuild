//! 服务端第 3 槽。Linux `0x4500c0` 依次安装 20 个管理器，`0x5229d0` 为本类型
//! 分配 152 B（计数及借用位 24 B + 数据 128 B）。`0x450810..0x450f29` 登记 43 项。
//! 连接表保存完整 SocketAddr 和流，第二张表只在收到消息后写入 tick。
//! 〔观测〕`tools/server_connection_oracle.py` 从线程入口运行到端口通知前，
//! 继续执行队列、原版帧读写和回调。地址为 Linux ELF vaddr。
//! 〔推断〕测试用传输抽象与回调持有的随机流、统计量是复原适配，原始字段拼写未知。

use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::rc::{Rc, Weak};

use crate::events::Event;
use crate::graphwar_ban_list::GraphwarBanList;
use crate::graphwar_event::{ConnectionRemovedEvent, GraphwarEvent, TickReplyEvent};
use crate::graphwar_event_handler::{GraphwarEventHandler, dispatch_name};
use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::{
    ModuleContainerClientRemoteHost, queued_event_to_graphwar_event,
};
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead, ReadError, StreamRead};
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

/// Linux 0x5229d0。下列偏移从 RefCell 数据区算，RcInner 地址再加 24。
#[repr(C)]
pub struct GraphwarServerConnectionHandler<L: ServerListener = TcpListener> {
    pub weak_self: Weak<RefCell<Self>>,
    /// +8，0x45a5ee 每桶 40 B，键在 +0，流在 +36。
    pub connections: HashMap<u32, (SocketAddr, L::Stream)>,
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
    /// 仅 tick 回调捕获复原端的持久随机流和累计接入统计，均不占用实例字段。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        listener: L,
        check_single_connection: bool,
        rng: Rc<RefCell<crate::_scaffold::rng::ChaCha12>>,
        accepted: Rc<Cell<u32>>,
    ) -> Rc<RefCell<Self>> {
        let local_port = listener.local_addr().expect("bound listener").port();
        let mut host = ModuleContainerClientRemoteHost::new(event_queue.clone(), modules.clone())
            .with_live_lifecycle(true);
        host.level_rng = rng;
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

        manager
            .borrow()
            .subscribe_to_events_event_handler(handler, host, accepted);
        manager
    }

    /// Android 0x48c210..0x48c32c 有六个订阅闭包入口，Linux 六个虚表调用点
    /// 为 0x45ac70、0x45ac90、0x45acb0、0x45acd0、0x45acf0、0x45ad10。
    fn subscribe_to_events_event_handler(
        &self,
        handler: &mut GraphwarEventHandler,
        mut host: ModuleContainerClientRemoteHost,
        accepted: Rc<Cell<u32>>,
    ) {
        let tick = WeakCaller::new(self.weak_self.clone());
        assert!(handler.subscribe_to_payload(
            dispatch_name(SUBSCRIPTIONS[0]).unwrap(),
            move |_| {
                tick.clone().call(
                    |server, ()| {
                        let count = server.tick(&mut host);
                        accepted.set(accepted.get().wrapping_add(count));
                    },
                    (),
                );
            }
        ));
        for &tag in &SUBSCRIPTIONS[1..] {
            let caller = WeakCaller::new(self.weak_self.clone());
            let callback: fn(&mut Self, &QueuedEvent) = match tag {
                Event::ConnectionRemoved => Self::handle_connection_removed_event,
                Event::BanConnectionRequest => Self::handle_ban_connection_request_event,
                Event::ClearBansRequest => |server, _| server.handle_clear_bans_request_event(),
                Event::NewConnection | Event::BotAdded => |server, event| {
                    server.forward_connection_specific_event(event);
                },
                _ => Self::forward_event,
            };
            assert!(
                handler.subscribe_to_payload(dispatch_name(tag).unwrap(), move |event| {
                    caller.clone().call(callback, event);
                })
            );
        }
    }

    fn ban_list(&self) -> Rc<RefCell<GraphwarBanList>> {
        GraphwarModuleContainer::get_module_wk(&self.modules).expect("GraphwarBanList")
    }

    fn send(stream: &mut L::Stream, event: &GraphwarEvent) -> bool {
        event
            .serialize()
            .is_ok_and(|raw| GraphwarStreamBuffer::new(stream).write_event(&raw).is_ok())
    }

    fn queue_removal(&self, connection_id: u32) {
        self.event_queue
            .borrow_mut()
            .add_event(QueuedEvent::ConnectionRemoved {
                connection_id,
                reason: None,
            });
    }

    /// 0x45a560。每个流都尝试写一次。失败只向同一队列追加 6，不在遍历中删表。
    pub fn forward_event(&mut self, event: &QueuedEvent) {
        let Some(wire) = queued_event_to_graphwar_event(event) else {
            return;
        };
        for (&connection_id, (_, stream)) in &mut self.connections {
            if !Self::send(stream, &wire) {
                self.event_queue
                    .borrow_mut()
                    .add_event(QueuedEvent::ConnectionRemoved {
                        connection_id,
                        reason: None,
                    });
            }
        }
    }

    /// 0x45aab0。5 / 10 取事件 +8 的连接号，6 取 +32。查不到时不写也不排入断线。
    pub fn forward_connection_specific_event(&mut self, event: &QueuedEvent) -> bool {
        let id = match *event {
            QueuedEvent::NewConnection { connection_id }
            | QueuedEvent::BotAdded { connection_id, .. }
            | QueuedEvent::ConnectionRemoved { connection_id, .. } => connection_id,
            _ => panic!("explicit panic"),
        };
        let Some((_, stream)) = self.connections.get_mut(&id) else {
            return false;
        };
        if !Self::send(stream, &queued_event_to_graphwar_event(event).unwrap()) {
            self.queue_removal(id);
        }
        true
    }

    /// 0x45a7b0。先发带原始原因的 6，再关闭流，删除时间和地址记录。地址封禁保留。
    pub fn handle_connection_removed_event(&mut self, event: &QueuedEvent) {
        let QueuedEvent::ConnectionRemoved {
            connection_id: id, ..
        } = *event
        else {
            panic!("explicit panic")
        };
        self.forward_connection_specific_event(event);
        if let Some((_, stream)) = self.connections.remove(&id) {
            let _ = stream.shutdown(Shutdown::Both);
        }
        self.last_received.remove(&id);
        self.ban_list().borrow_mut().by_connection.remove(&id);
    }

    /// 0x45a6b0。只清地址集合，保留连接到地址的映射。
    pub fn handle_clear_bans_request_event(&mut self) {
        self.ban_list().borrow_mut().banned.clear();
    }

    /// 0x45ad30。两枚 u32 都是连接号。先查玩家，再查房主。缺少房主时仍插入。
    pub fn handle_ban_connection_request_event(&mut self, event: &QueuedEvent) {
        let QueuedEvent::BanConnectionRequest {
            player_connection_id,
            leader_connection_id,
        } = event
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
    pub fn tick(&mut self, host: &mut ModuleContainerClientRemoteHost) -> u32 {
        let mut accepted = 0;
        loop {
            match self.listener.accept() {
                Ok((stream, addr)) => {
                    let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
                    stream
                        .set_nonblocking(true)
                        .expect("non-blocking server stream");
                    self.ban_list()
                        .borrow_mut()
                        .by_connection
                        .insert(id, addr.ip());
                    self.connections.insert(id, (addr, stream));
                    accepted += 1;
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => {
                    eprintln!("accept: {e}");
                    break;
                }
            }
        }
        let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
            .expect("GraphwarTickHandler");
        for (&id, (_, stream)) in &mut self.connections {
            let now = clock.borrow().current_tick();
            loop {
                let event = match GraphwarStreamBuffer::new(&mut *stream).read_event() {
                    StreamRead::Event(data) => match GraphwarEvent::deserialize(&data) {
                        Ok(event) => event,
                        Err(_) => break,
                    },
                    StreamRead::Pending | StreamRead::Failed(ReadError::WouldBlock) => break,
                    StreamRead::Failed(_) => {
                        // 0x45b4b8..0x45b4fd。读错误经同一上行分派入口，不刷新时间。
                        let removal = GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                            connection_id: i64::from(id),
                            reason: None,
                        });
                        let _ = host.dispatch_graphwar_event(id, removal);
                        break;
                    }
                };
                let _ = host.dispatch_graphwar_event(id, event);
                if let Some(tick) = host.stream_tick_replies.pop() {
                    // 0x3dee00 的直接回复不走广播，也不因写失败追加断线。
                    Self::send(
                        stream,
                        &GraphwarEvent::TickReply(TickReplyEvent {
                            current_tick: i64::from(tick),
                        }),
                    );
                }
                self.last_received.insert(id, now);
            }
        }
        host.clear_frame_trace();

        // 0x45b579 比较连接表长度，0x45b62e..0x45b632 用 32 位加法和无符号严格大于。
        let now = clock.borrow().current_tick();
        if self.connections.len() > 1 || self.check_single_connection {
            for (&id, &last) in &self.last_received {
                if now > last.wrapping_add(CONNECTION_TIMEOUT) {
                    self.queue_removal(id);
                }
            }
        }
        accepted
    }
}
