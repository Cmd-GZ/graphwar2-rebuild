//! Windows 2.0.60 的独立房间提供端。只在显式构造、轮询后创建房间。
//! 具名入口 0xe8250 / 0xe8700，机器码对照见 `tools/room_provider_oracle.py`。

use super::server_broker_provider_connection::ServerBrokerProviderConnectionClient;
use crate::graphwar_event::{GameHeartbeatEvent, GameInfoEvent, GameRemovedEvent, GraphwarEvent};
use crate::graphwar_game_server::GraphwarGameServer;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_server_connection_handler::ServerStream;
use crate::graphwar_turn_manager::TurnMode;
use std::io::{self, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

/// 〔观测〕PE x64 共 136 B。字段名和构造参数的源类型按各使用点推断。
#[repr(C)]
pub struct RoomServerRoomProvider<S = TcpStream> {
    pub rooms: Vec<GraphwarGameServer>,
    pub base_name: String,
    pub last_heartbeat: Instant,
    pub connection: ServerBrokerProviderConnectionClient<S>,
    pub first_port: Option<u16>,
    pub max_rooms: u32,
    pub target_empty: u32,
    pub advertised_ip: Option<IpAddr>,
}

impl<S> Drop for RoomServerRoomProvider<S> {
    fn drop(&mut self) {
        for room in &mut self.rooms {
            room.stop();
        }
    }
}

impl RoomServerRoomProvider {
    /// 0xe8332。连接超时由调用者给出，失败时原样返回连接错误。
    pub fn new(
        max_rooms: u32,
        target_empty: u32,
        broker: SocketAddr,
        timeout: Duration,
        advertised_ip: Option<IpAddr>,
        base_name: String,
        first_port: Option<u16>,
    ) -> io::Result<Self> {
        Self::connect_with(
            max_rooms,
            target_empty,
            broker,
            |addr| TcpStream::connect_timeout(addr, timeout),
            advertised_ip,
            base_name,
            first_port,
        )
    }
}

impl<S: ServerStream> RoomServerRoomProvider<S> {
    /// 对拍时只替换连接系统调用。成功后才设置非阻塞并记录初始时钟。
    #[doc(hidden)]
    pub fn connect_with(
        max_rooms: u32,
        target_empty: u32,
        broker: SocketAddr,
        connect: impl FnOnce(&SocketAddr) -> io::Result<S>,
        advertised_ip: Option<IpAddr>,
        base_name: String,
        first_port: Option<u16>,
    ) -> io::Result<Self> {
        println!(
            "[{}] src/room_server_room_provider.rs:48 - Connecting to {broker}",
            chrono::Utc::now()
        );
        let stream = connect(&broker).inspect_err(|_| {
            println!(
                "[{}] src/room_server_room_provider.rs:53 - Connection failed",
                chrono::Utc::now()
            );
        })?;
        println!(
            "[{}] src/room_server_room_provider.rs:52 - Connection successful",
            chrono::Utc::now()
        );
        let connection = ServerBrokerProviderConnectionClient::new(stream, broker);
        Ok(Self {
            rooms: Vec::new(),
            base_name,
            last_heartbeat: Instant::now(),
            connection,
            first_port,
            max_rooms,
            target_empty,
            advertised_ip,
        })
    }
}

impl<S: Write> RoomServerRoomProvider<S> {
    pub fn process(&mut self) -> io::Result<()> {
        self.process_with(Instant::now, |room| {
            room.start()
        })
    }

    /// 0xe8700。允许测试替换读钟与房间工作线程，保留所有快照和通道操作。
    #[doc(hidden)]
    pub fn process_with(
        &mut self,
        now: impl Fn() -> Instant,
        mut start: impl FnMut(&mut GraphwarGameServer),
    ) -> io::Result<()> {
        // 0xe8763..0xe87df。只按人数统计空房，不要求已进入 Setup。
        let empty = self
            .rooms
            .iter()
            .filter(|r| r.get_game_info(true).current_player_count == 0)
            .count() as u32;
        let free = self.max_rooms.saturating_sub(self.rooms.len() as u32);
        for _ in 0..self.target_empty.saturating_sub(empty).min(free) {
            let index = self.rooms.len();
            let port = self.first_port.map(|p| p.wrapping_add(index as u16));
            let mut room = GraphwarGameServer::new(port, true);
            start(&mut room);
            room.set_name(&format!("{} {}", self.base_name, index + 1));
            self.rooms.push(room);
        }

        // 0xe8b1e..0xe8cac。只能从末尾收房。先完成通告，写失败时保留该房间。
        for _ in 0..empty.saturating_sub(self.target_empty) {
            let Some(room) = self.rooms.last_mut() else {
                break;
            };
            let info = room.get_game_info(true);
            if info.current_player_count != 0 {
                break;
            }
            let mut game_address = info.address;
            if let Some(ip) = self.advertised_ip {
                game_address.set_ip(ip);
            }
            self.connection
                .send_event(&GraphwarEvent::GameRemoved(GameRemovedEvent {
                    game_address,
                }))?;
            room.stop();
            self.rooms.pop();
        }

        // 0xe8db3..0xe8e27。所有重置命令都早于第一条 GameInfo。
        for room in &self.rooms {
            let info = room.get_game_info(true);
            if info.current_player_count == 0
                && (info.axis_mode != AxisMode::EveryUnit
                    || info.function_mode != FunctionMode::NormalFunction
                    || info.turn_mode != TurnMode::SequentialTurns
                    || info.time_mode != TimeMode::Timer1m
                    || info.locked
                    || info.room_name != room.name)
            {
                room.reset_modes();
            }
        }

        for room in &self.rooms {
            if room.is_game_info_updated() {
                // 0xe8e71..0xe910f。写前消费当前标志，地址覆盖仅作用于副本。
                let mut game_info = room.get_game_info(false);
                if let Some(ip) = self.advertised_ip {
                    game_info.address.set_ip(ip);
                }
                println!(
                    "[{}] src/room_server_room_provider.rs:151 - {game_info:?}",
                    chrono::Utc::now()
                );
                self.connection
                    .send_event(&GraphwarEvent::GameInfo(GameInfoEvent { game_info }))?;
            }
        }

        // 0xe911b..0xe9167。恰好十秒不发，第二次读钟在写入前。
        if now().duration_since(self.last_heartbeat) > Duration::from_secs(10) {
            self.last_heartbeat = now();
            self.connection
                .send_event(&GraphwarEvent::GameHeartbeat(GameHeartbeatEvent {}))?;
        }
        Ok(())
    }
}
