//! 外部真值验收测试：`GraphwarLanVBox`、`GraphwarLobbyControl` 与 `GraphwarReplayScreenControl`。
//!
//! 每一条测试均对齐 Linux `.so`、Windows 2.0.60 DLL 与 Android 2.0.60 arm64 `.symtab`
//! 的逐指令反汇编真值，并在注释中注明对应地址与证据档位（`逐位` / `观测`）。

use std::collections::HashMap;
use std::net::{Ipv4Addr, Ipv6Addr, SocketAddr, SocketAddrV4, SocketAddrV6};
use std::sync::mpsc::Sender;

use gw2_rebuild::events::GameInfo;
use gw2_rebuild::graphwar_game_recorder::{EventInfo, GraphwarEvent};
use gw2_rebuild::graphwar_lan_vbox::{
    format_player_count, LanVBox, LanVBoxCore, LanVBoxHost, RoomRowView, RoomSnapshot, RowId,
    Source,
};
use gw2_rebuild::graphwar_lobby_control::{GraphwarLobbyControl, LobbyButtons, LobbyControlHost};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_replay_control::{
    extract_replay_entry_info, format_replay_timestamp, GraphwarReplayScreenControl, LoadedGame,
    ReplayEntryInfo, ReplayFiles, ReplayProcessStep, ReplayRowId, ReplayScreenHost, ReplaySelection,
    DEFAULT_AXIS_MODE,
    DEFAULT_FUNCTION_MODE, DEFAULT_TIME_MODE, DEFAULT_TURN_MODE, ENTRY_INFO_SIZE, RC_INNER_SIZE,
    STRUCT_SIZE,
};
use gw2_rebuild::graphwar_replay_reader::parse_event_lines;
use gw2_rebuild::graphwar_turn_manager::TurnMode;

// ===========================================================================
// 测试桩：GraphwarLanVBox
// ===========================================================================

fn addr_v4(last: u8, port: u16) -> SocketAddr {
    SocketAddr::V4(SocketAddrV4::new(Ipv4Addr::new(192, 168, 1, last), port))
}

fn addr_v6(port: u16) -> SocketAddr {
    SocketAddr::V6(SocketAddrV6::new(Ipv6Addr::LOCALHOST, port, 0, 0))
}

fn snap(
    name: &str,
    players: u32,
    address: Option<SocketAddr>,
    locked: bool,
    axis: AxisMode,
    func: FunctionMode,
    turn: TurnMode,
    time: TimeMode,
) -> RoomSnapshot {
    RoomSnapshot {
        room_name: name.to_string(),
        current_player_count: players,
        address,
        axis_mode: axis,
        function_mode: func,
        turn_mode: turn,
        time_mode: time,
        locked,
    }
}

#[derive(Default)]
struct RecordingLanHost {
    visible: bool,
    lan_table: Option<Vec<(SocketAddr, RoomSnapshot)>>,
    broker_table: Option<Vec<(SocketAddr, RoomSnapshot)>>,
    connected_addrs: Vec<SocketAddr>,
    next_row: RowId,
    created_rows: Vec<(RowId, SocketAddr)>,
    join_senders: HashMap<RowId, (SocketAddr, Sender<SocketAddr>)>,
    row_views: HashMap<RowId, RoomRowView>,
    update_calls: Vec<(RowId, RoomRowView)>,
    freed_rows: Vec<RowId>,
}

impl RecordingLanHost {
    fn new_visible() -> Self {
        Self {
            visible: true,
            next_row: 1,
            ..Default::default()
        }
    }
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

// ===========================================================================
// 1. GraphwarLanVBox::set_room_source & GraphwarLobbyControl 联动（逐位）
// ===========================================================================

/// 证据（逐位）：Windows `GraphwarLanVBox::set_room_source` (`0x180032950`)、
/// Linux 内联体 (`0x3ef675`/`0x3ef845`) 与 arm64 (`0x4237e0`/`0x423ae0`)：
/// 比较 `self.show_global` (`+0x68`) 与参数 `show_global`；相等时直接返回不清空，
/// 仅在源变化时更新标志并对所有行 `queue_free` 后清空。
#[test]
fn lan_vbox_set_room_source_clears_only_when_source_changes() {
    let mut host = RecordingLanHost::new_visible();
    let mut core: LanVBoxCore<RowId> = LanVBoxCore::new();
    let a = addr_v4(10, 35245);
    let b = addr_v4(11, 35245);

    host.lan_table = Some(vec![
        (
            a,
            snap(
                "LAN A",
                2,
                Some(a),
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        ),
        (
            b,
            snap(
                "LAN B",
                4,
                Some(b),
                true,
                AxisMode::NoAxis,
                FunctionMode::DiffEqFunction,
                TurnMode::SimultaneousTurns,
                TimeMode::Timer30s,
            ),
        ),
    ]);
    core.process(&mut host);
    assert_eq!(core.row_count(), 2);
    assert_eq!(core.source(), Source::Lan);

    // 重复切到 Local（false == false）：不得释放或清空任何行！
    assert!(!core.set_room_source(false, &mut host));
    assert_eq!(core.row_count(), 2);
    assert!(host.freed_rows.is_empty());

    // 切到 Global（false -> true）：更新标志并 queue_free 全部 2 行
    assert!(core.set_room_source(true, &mut host));
    assert!(core.show_global());
    assert_eq!(core.source(), Source::Broker);
    assert_eq!(core.row_count(), 0);
    assert_eq!(host.freed_rows.len(), 2);

    // 在 Global 源下建 1 行
    let c = addr_v6(46868);
    host.broker_table = Some(vec![(
        c,
        snap(
            "Global C",
            3,
            Some(c),
            false,
            AxisMode::OnlyMain,
            FunctionMode::NormalFunction,
            TurnMode::SequentialTurns,
            TimeMode::TimerInf,
        ),
    )]);
    core.process(&mut host);
    assert_eq!(core.row_count(), 1);

    // 重复切到 Global（true == true）：保持行不动
    let freed_before = host.freed_rows.len();
    assert!(!core.set_room_source(true, &mut host));
    assert_eq!(core.row_count(), 1);
    assert_eq!(host.freed_rows.len(), freed_before);

    // 切回 Local（true -> false）：释放 Global 行
    assert!(core.set_room_source(false, &mut host));
    assert_eq!(core.row_count(), 0);
    assert_eq!(host.freed_rows.len(), freed_before + 1);

    // 纯模型 LanVBox::set_room_source 具有完全相同的同源不清空 / 异源清空语义
    let mut pure = LanVBox::new();
    pure.sync_rows(&[a, b]);
    assert!(pure.set_room_source(false).is_empty());
    assert_eq!(pure.row_count(), 2);
    let mut freed = pure.set_room_source(true);
    freed.sort_unstable();
    assert_eq!(freed, vec![1, 2]);
    assert_eq!(pure.row_count(), 0);
    assert!(pure.set_room_source(true).is_empty());
}

#[derive(Debug, PartialEq, Eq)]
enum LobbyCall {
    RegLocal,
    RegGlobal,
    SetLocal(bool),
    SetGlobal(bool),
    SetRoomSource(bool),
}

struct CombinedLobbyHost<'a> {
    log: Vec<LobbyCall>,
    lan_core: &'a mut LanVBoxCore<RowId>,
    lan_host: &'a mut RecordingLanHost,
}

impl LobbyControlHost for CombinedLobbyHost<'_> {
    fn register_show_local_callback(&mut self) {
        self.log.push(LobbyCall::RegLocal);
    }

    fn register_show_global_callback(&mut self) {
        self.log.push(LobbyCall::RegGlobal);
    }

    fn set_show_local_pressed(&mut self, pressed: bool) {
        self.log.push(LobbyCall::SetLocal(pressed));
    }

    fn set_show_global_pressed(&mut self, pressed: bool) {
        self.log.push(LobbyCall::SetGlobal(pressed));
    }

    fn set_lan_vbox_room_source(&mut self, show_global: bool) {
        self.log.push(LobbyCall::SetRoomSource(show_global));
        self.lan_core.set_room_source(show_global, self.lan_host);
    }
}

/// 证据（逐位）：Linux `0x3ef990`/`0x3ef5f0`/`0x3ef7c0`、Win `0x180101a90`/`0x1801016b0`/`0x1801018a0`、
/// arm64 `0x423de4`/`0x4237e0`/`0x423ae0`：
/// `new` 先挂两个按钮回调再立刻执行 `show_local_button`；每次按钮点击按精确顺序调用
/// `ShowLocalButton.set_pressed` -> `ShowGlobalButton.set_pressed` -> `lan_vbox.set_room_source`。
#[test]
fn lobby_control_toggles_buttons_in_order_and_propagates_set_room_source() {
    let mut lan_core = LanVBoxCore::new();
    let mut lan_host = RecordingLanHost::new_visible();
    let a = addr_v4(1, 35245);
    lan_host.lan_table = Some(vec![(
        a,
        snap(
            "Local 1",
            1,
            Some(a),
            false,
            AxisMode::EveryUnit,
            FunctionMode::NormalFunction,
            TurnMode::SequentialTurns,
            TimeMode::Timer1m,
        ),
    )]);

    let mut lobby = {
        let mut h = CombinedLobbyHost {
            log: Vec::new(),
            lan_core: &mut lan_core,
            lan_host: &mut lan_host,
        };
        let lobby = GraphwarLobbyControl::new_with_host(&mut h);
        assert_eq!(
            h.log,
            vec![
                LobbyCall::RegLocal,
                LobbyCall::RegGlobal,
                LobbyCall::SetLocal(true),
                LobbyCall::SetGlobal(false),
                LobbyCall::SetRoomSource(false),
            ]
        );
        lobby
    };
    assert_eq!(
        lobby.buttons,
        LobbyButtons {
            show_local_pressed: true,
            show_global_pressed: false,
        }
    );
    assert!(!lobby.show_global());

    // 在 Local 下渲染出 1 行
    lan_core.process(&mut lan_host);
    assert_eq!(lan_core.row_count(), 1);

    // 再次点击 Local：按钮状态照常设置，但 lan_vbox 源未变 ⇒ 0 行释放
    {
        let mut h = CombinedLobbyHost {
            log: Vec::new(),
            lan_core: &mut lan_core,
            lan_host: &mut lan_host,
        };
        lobby.show_local_button_with_host(&mut h);
        assert_eq!(
            h.log,
            vec![
                LobbyCall::SetLocal(true),
                LobbyCall::SetGlobal(false),
                LobbyCall::SetRoomSource(false),
            ]
        );
    }
    assert_eq!(lan_core.row_count(), 1);
    assert!(lan_host.freed_rows.is_empty());

    // 点击 Global：ShowLocal=false -> ShowGlobal=true -> set_room_source(true) ⇒ 清空 Local 行
    {
        let mut h = CombinedLobbyHost {
            log: Vec::new(),
            lan_core: &mut lan_core,
            lan_host: &mut lan_host,
        };
        lobby.show_global_button_with_host(&mut h);
        assert_eq!(
            h.log,
            vec![
                LobbyCall::SetLocal(false),
                LobbyCall::SetGlobal(true),
                LobbyCall::SetRoomSource(true),
            ]
        );
    }
    assert_eq!(
        lobby.buttons,
        LobbyButtons {
            show_local_pressed: false,
            show_global_pressed: true,
        }
    );
    assert!(lobby.show_global());
    assert_eq!(lan_core.row_count(), 0);
    assert_eq!(lan_host.freed_rows.len(), 1);
}

// ===========================================================================
// 2. GraphwarLanVBox::process 五步语义、格式与 JoinButton 闭包（逐位）
// ===========================================================================

/// 证据（逐位）：Linux `0x4f90b0` / Win `0x18003d820` / arm64 `0x450c20`：
/// 第 ① 步 `try_recv` 排空 Join 通道位于第 ② 步 `is_visible_in_tree()` 闸门**之前**，
/// 因此即使列表不可见，已入队的 Join 请求仍会在本帧派发到 `start_client_to_remote_server`。
#[test]
fn lan_vbox_process_drains_join_channel_even_when_invisible() {
    let mut host = RecordingLanHost {
        visible: false,
        lan_table: Some(vec![(
            addr_v4(2, 35245),
            snap(
                "Hidden Room",
                1,
                Some(addr_v4(2, 35245)),
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        )]),
        ..Default::default()
    };
    let mut core = LanVBoxCore::new();
    let tx = core.join_sender();
    let j1 = addr_v4(2, 35245);
    let j2 = addr_v6(46868);
    tx.send(j1).unwrap();
    tx.send(j2).unwrap();

    let summary = core.process(&mut host);
    assert_eq!(summary.drained_joins, vec![j1, j2]);
    assert_eq!(host.connected_addrs, vec![j1, j2]);
    assert!(!summary.visible);
    assert!(!summary.source_present);
    assert_eq!(core.row_count(), 0);
    assert!(host.created_rows.is_empty());
}

/// 证据（逐位）：Linux `0x4f9faa`/`0x4f9fe4` & Win `0x18003e6af`/`0x18003e7bb`（`"  {n}  "`）；
/// arm64 `0x4515a4` (`locked -> JoinButton.set_disabled`)；`hashbrown::rustc_entry` 按键复用且不排序。
#[test]
fn lan_vbox_process_projects_seven_fields_formats_player_count_and_reuses_rows() {
    assert_eq!(format_player_count(0), "  0  ");
    assert_eq!(format_player_count(1), "  1  ");
    assert_eq!(format_player_count(9), "  9  ");
    assert_eq!(format_player_count(10), "  10  ");
    assert_eq!(format_player_count(99), "  99  ");

    let mut host = RecordingLanHost::new_visible();
    let mut core = LanVBoxCore::new();
    let a = addr_v4(5, 35245);
    let b = addr_v4(2, 35245);

    // 故意按 [b, a] 无序提供；第 1 帧全部新建
    host.lan_table = Some(vec![
        (
            b,
            snap(
                "Beta Locked",
                12,
                Some(b),
                true,
                AxisMode::EveryFive,
                FunctionMode::DiffEqFunction,
                TurnMode::SimultaneousTurns,
                TimeMode::Timer5m,
            ),
        ),
        (
            a,
            snap(
                "Alpha Open",
                1,
                Some(a),
                false,
                AxisMode::OnlyMain,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer30s,
            ),
        ),
    ]);
    let s1 = core.process(&mut host);
    assert!(s1.visible && s1.source_present);
    assert_eq!(s1.created, vec![b, a], "按源表顺序建行，绝不排序");
    assert!(s1.refreshed.is_empty());
    assert!(s1.removed.is_empty());
    assert_eq!(host.created_rows.len(), 2);

    let row_b = *core.row(&b).unwrap();
    let row_a = *core.row(&a).unwrap();
    assert_eq!(
        host.row_views[&row_b],
        RoomRowView {
            join_disabled: true,
            room_name: "Beta Locked".into(),
            player_count_text: "  12  ".into(),
            axis_mode: AxisMode::EveryFive,
            function_mode: FunctionMode::DiffEqFunction,
            turn_mode: TurnMode::SimultaneousTurns,
            time_mode: TimeMode::Timer5m,
        }
    );
    assert_eq!(
        host.row_views[&row_a],
        RoomRowView {
            join_disabled: false,
            room_name: "Alpha Open".into(),
            player_count_text: "  1  ".into(),
            axis_mode: AxisMode::OnlyMain,
            function_mode: FunctionMode::NormalFunction,
            turn_mode: TurnMode::SequentialTurns,
            time_mode: TimeMode::Timer30s,
        }
    );

    // 第 2 帧：同一地址更新全部字段 ⇒ 复用行节点（不重建），但 7 字段无条件刷新
    host.lan_table = Some(vec![
        (
            b,
            snap(
                "Beta Unlocked",
                0,
                Some(b),
                false,
                AxisMode::NoAxis,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::TimerInf,
            ),
        ),
        (
            a,
            snap(
                "Alpha Full",
                8,
                Some(a),
                true,
                AxisMode::EveryUnit,
                FunctionMode::DiffEqFunction,
                TurnMode::SimultaneousTurns,
                TimeMode::Timer2m,
            ),
        ),
    ]);
    let s2 = core.process(&mut host);
    assert!(s2.created.is_empty());
    assert_eq!(s2.refreshed, vec![b, a]);
    assert_eq!(host.created_rows.len(), 2, "已有行不重建");
    assert_eq!(core.row(&b), Some(&row_b));
    assert_eq!(core.row(&a), Some(&row_a));
    assert_eq!(host.row_views[&row_b].join_disabled, false);
    assert_eq!(host.row_views[&row_b].room_name, "Beta Unlocked");
    assert_eq!(host.row_views[&row_b].player_count_text, "  0  ");
    assert_eq!(host.row_views[&row_b].time_mode, TimeMode::TimerInf);
    assert_eq!(host.row_views[&row_a].join_disabled, true);
    assert_eq!(host.row_views[&row_a].player_count_text, "  8  ");

    // 第 3 帧：b 从 LAN 表消失 ⇒ 第 ⑤ 步 get_lan_game_info 返回 None ⇒ queue_free(row_b)
    host.lan_table = Some(vec![host.lan_table.as_ref().unwrap()[1].clone()]);
    let s3 = core.process(&mut host);
    assert_eq!(s3.removed, vec![b]);
    assert_eq!(host.freed_rows, vec![row_b]);
    assert_eq!(core.row_count(), 1);
    assert!(!core.contains_row(&b));
    assert!(core.contains_row(&a));

    // 验证 From<&GameInfo> 转换与 RoomSnapshot 对齐
    let gi = GameInfo {
        room_name: "FromGameInfo".into(),
        current_player_count: 3,
        address: "[::1]:35245".parse().unwrap(),
        axis_mode: AxisMode::EveryUnit,
        function_mode: FunctionMode::DiffEqFunction,
        turn_mode: TurnMode::SimultaneousTurns,
        time_mode: TimeMode::Timer3m,
        locked: true,
        ..GameInfo::default()
    };
    let converted = RoomSnapshot::from(&gi);
    assert_eq!(converted.address, Some(addr_v6(35245)));
    assert_eq!(converted.player_count_text(), "  3  ");
    assert!(converted.locked);
}

/// 证据（逐位）：Linux `0x4f90b0` / Win `0x18003d820` + `0x1800f86d0`/`0x1800f88b0`：
/// 当活动源处理器本身为 `None` 时，`process` 直接提前返回、不触碰也不清理现有行；
/// 而当处理器为 `Some(空表)` 时，第 ⑤ 步 `retain` 会把全部过期行 `queue_free`。
#[test]
fn lan_vbox_process_absent_handler_vs_empty_table_and_broker_projection() {
    let mut host = RecordingLanHost::new_visible();
    let mut core = LanVBoxCore::new();
    let a = addr_v4(20, 35245);
    host.lan_table = Some(vec![(
        a,
        snap(
            "LAN Room",
            2,
            Some(a),
            false,
            AxisMode::EveryUnit,
            FunctionMode::NormalFunction,
            TurnMode::SequentialTurns,
            TimeMode::Timer1m,
        ),
    )]);
    core.process(&mut host);
    assert_eq!(core.row_count(), 1);

    // LAN 广播器变为 None：直接返回，现有行保留
    host.lan_table = None;
    let s_none = core.process(&mut host);
    assert!(s_none.visible && !s_none.source_present);
    assert_eq!(core.row_count(), 1);
    assert!(host.freed_rows.is_empty());

    // LAN 广播器为 Some(空表)：第 ⑤ 步清理掉过期行
    host.lan_table = Some(vec![]);
    let s_empty = core.process(&mut host);
    assert!(s_empty.visible && s_empty.source_present);
    assert_eq!(s_empty.removed, vec![a]);
    assert_eq!(core.row_count(), 0);
    assert_eq!(host.freed_rows.len(), 1);

    // 切到 Broker 源：投影 Broker 表 + 验证 None 不清理 vs Some(空) 清理
    assert!(core.set_room_source(true, &mut host));
    let g = addr_v6(46868);
    host.broker_table = Some(vec![(
        g,
        snap(
            "Broker Room",
            5,
            Some(g),
            true,
            AxisMode::NoAxis,
            FunctionMode::DiffEqFunction,
            TurnMode::SimultaneousTurns,
            TimeMode::TimerInf,
        ),
    )]);
    let sb1 = core.process(&mut host);
    assert_eq!(sb1.created, vec![g]);
    let row_g = *core.row(&g).unwrap();
    assert_eq!(host.row_views[&row_g].room_name, "Broker Room");
    assert_eq!(host.row_views[&row_g].player_count_text, "  5  ");
    assert!(host.row_views[&row_g].join_disabled);

    host.broker_table = None;
    let sb_none = core.process(&mut host);
    assert!(!sb_none.source_present);
    assert_eq!(core.row_count(), 1);

    host.broker_table = Some(vec![]);
    let sb_empty = core.process(&mut host);
    assert_eq!(sb_empty.removed, vec![g]);
    assert_eq!(core.row_count(), 0);
}

/// 证据（逐位）：Win `update_game_list::{{closure}}::{{closure}}` (`0x180032970`) / arm64 `0x449124`：
/// 点击 JoinButton 时先查 `lan_broadcaster.get_game_info(&addr)`，未命中再查
/// `server_broker_handler.get_game_info(&addr)`；仅当命中且 `info.address` 为 `Some(target)` 时
/// 才向内部通道发送 `target`（`address == None` 或房间消失均不投递），下一帧 `process` 再发起连接。
#[test]
fn lan_vbox_join_button_closure_checks_lan_then_broker_and_requires_some_address() {
    let mut host = RecordingLanHost::new_visible();
    let mut core = LanVBoxCore::new();
    let tx = core.join_sender();

    let key_both = addr_v4(1, 35245);
    let lan_target = addr_v4(1, 40001);
    let broker_override_target = addr_v4(1, 40002);

    let key_broker_only = addr_v4(2, 35245);
    let broker_target = addr_v6(40003);

    let key_no_addr = addr_v4(3, 35245);
    let key_missing = addr_v4(4, 35245);

    host.lan_table = Some(vec![
        (
            key_both,
            snap(
                "Both-LAN",
                1,
                Some(lan_target),
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        ),
        (
            key_no_addr,
            snap(
                "NoAddr",
                1,
                None,
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        ),
    ]);
    host.broker_table = Some(vec![
        (
            key_both,
            snap(
                "Both-Broker",
                1,
                Some(broker_override_target),
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        ),
        (
            key_broker_only,
            snap(
                "BrokerOnly",
                2,
                Some(broker_target),
                false,
                AxisMode::EveryUnit,
                FunctionMode::NormalFunction,
                TurnMode::SequentialTurns,
                TimeMode::Timer1m,
            ),
        ),
    ]);

    // 1. 两张表都有时优先取 LAN 表里的 address
    assert_eq!(
        LanVBoxCore::<RowId>::handle_join_button_click(key_both, &tx, &host),
        Some(lan_target)
    );
    // 2. 只有 Broker 有时回退查 Broker
    assert_eq!(
        LanVBoxCore::<RowId>::handle_join_button_click(key_broker_only, &tx, &host),
        Some(broker_target)
    );
    // 3. 房间存在但 address == None（原版 discriminant == 2）⇒ 不投递
    assert_eq!(
        LanVBoxCore::<RowId>::handle_join_button_click(key_no_addr, &tx, &host),
        None
    );
    // 4. 房间已从两张表消失 ⇒ 不投递
    assert_eq!(
        LanVBoxCore::<RowId>::handle_join_button_click(key_missing, &tx, &host),
        None
    );

    // 投递时尚未直连；下一帧 process 第 ① 步按序发起连接
    assert!(host.connected_addrs.is_empty());
    let summary = core.process(&mut host);
    assert_eq!(summary.drained_joins, vec![lan_target, broker_target]);
    assert_eq!(host.connected_addrs, vec![lan_target, broker_target]);
}

// ===========================================================================
// 3. GraphwarReplayScreenControl（逐位）
// ===========================================================================

#[derive(Debug, Default, Clone, PartialEq, Eq)]
struct RecordedReplayRow {
    file_name: String,
    replay_name: String,
    game_name: String,
    axis_mode: Option<AxisMode>,
    function_mode: Option<FunctionMode>,
    turn_mode: Option<TurnMode>,
    time_mode_icon: Option<TimeMode>,
    time_mode_text: String,
    time_icon_cleared_count: usize,
    ops: Vec<&'static str>,
}

#[derive(Default)]
struct RecordingReplayHost {
    container_exists: bool,
    find_container_calls: usize,
    games: Vec<String>,
    files: HashMap<String, LoadedGame>,
    initial_time_button_text: String,
    time_button_lookups: usize,
    icon_before_limit: Option<TimeMode>,
    load_games_calls: usize,
    load_game_calls: Vec<String>,
    rows: HashMap<ReplayRowId, RecordedReplayRow>,
    callbacks: HashMap<String, ReplaySelection>,
    freed_rows: Vec<ReplayRowId>,
}

impl RecordingReplayHost {
    fn new(games: Vec<String>, files: HashMap<String, LoadedGame>) -> Self {
        Self {
            container_exists: true,
            games,
            files,
            ..Default::default()
        }
    }
}

impl ReplayFiles for RecordingReplayHost {
    fn load_games(&mut self) -> Vec<String> {
        self.load_games_calls += 1;
        self.games.clone()
    }

    fn load_game(
        &mut self,
        reader: &gw2_rebuild::graphwar_replay_reader::GraphwarReplayReader,
        file_name: &str,
    ) -> LoadedGame {
        assert_eq!(reader.games, self.games);
        self.load_game_calls.push(file_name.to_string());
        self.files.get(file_name).cloned().unwrap_or_default()
    }
}

impl ReplayScreenHost for RecordingReplayHost {
    type Node = ReplayRowId;
    type Container = ReplayRowId;
    type Button = ReplayRowId;

    fn find_replays_container(&mut self, _root: &ReplayRowId) -> Option<ReplayRowId> {
        self.find_container_calls += 1;
        self.container_exists.then_some([3, 4])
    }

    fn time_mode_button(&mut self, row: &ReplayRowId) -> ReplayRowId {
        self.time_button_lookups += 1;
        *row
    }

    fn queue_free_row(&mut self, &mut row_id: &mut ReplayRowId) {
        self.freed_rows.push(row_id);
        self.rows.remove(&row_id);
    }

    fn instantiate_replay_row(
        &mut self,
        container: &mut ReplayRowId,
        selection: ReplaySelection,
    ) -> ReplayRowId {
        assert_eq!(*container, [3, 4]);
        let row_id = [self.callbacks.len() as u64 + 10, 11];
        let file_name = selection.file_name.clone();
        self.callbacks.insert(file_name.clone(), selection);
        self.rows.insert(
            row_id,
            RecordedReplayRow {
                file_name: file_name.to_string(),
                time_mode_text: self.initial_time_button_text.clone(),
                ops: vec!["instantiate"],
                ..Default::default()
            },
        );
        row_id
    }

    fn set_replay_name(&mut self, row_id: &ReplayRowId, text: &str) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.replay_name = text.to_string();
        row.ops.push("ReplayName");
    }

    fn set_game_name(&mut self, row_id: &ReplayRowId, text: &str) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.game_name = text.to_string();
        row.ops.push("GameName");
    }

    fn set_axis_mode_icon(&mut self, row_id: &ReplayRowId, mode: AxisMode) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.axis_mode = Some(mode);
        row.ops.push("AxisModeButton");
    }

    fn set_function_mode_icon(&mut self, row_id: &ReplayRowId, mode: FunctionMode) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.function_mode = Some(mode);
        row.ops.push("FunctionModeButton");
    }

    fn set_turn_mode_icon(&mut self, row_id: &ReplayRowId, mode: TurnMode) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.turn_mode = Some(mode);
        row.ops.push("TurnModeButton");
    }

    fn time_mode_button_text(&self, row_id: &ReplayRowId) -> String {
        self.rows[row_id].time_mode_text.clone()
    }

    fn set_time_mode_icon(&mut self, row_id: &mut ReplayRowId, mode: TimeMode) {
        let row = self.rows.get_mut(row_id).unwrap();
        self.icon_before_limit = Some(mode);
        row.time_mode_icon = Some(mode);
        row.ops.push("TimeModeButton.icon");
    }

    fn clear_time_mode_icon_and_set_text(&mut self, row_id: &mut ReplayRowId, text: &str) {
        let row = self.rows.get_mut(row_id).unwrap();
        row.time_mode_icon = None;
        row.time_icon_cleared_count += 1;
        row.time_mode_text = text.to_string();
        row.ops.push("TimeModeButton.turn_limit");
    }
}

fn ev(name: &str, body: &str, tick: u32) -> EventInfo {
    EventInfo {
        event: GraphwarEvent::deserialize(format!(r#"{{"{name}":{{{body}}}}}"#).as_bytes())
            .expect("typed lobby event"),
        tick,
    }
}

/// 证据（逐位）：Win `new` (`0x180175db0`)、`update` (`0x180175f30`)、`process` (`0x180176190`)；
/// Linux `0x4c6cc0`/`0x4c6f40`；arm64 `0x4cadfc`/`0x4caeec`/`0x4cb138`：
/// `update` 释放旧行、清空并按 `games.iter().rev()` 逆序填入 `VecDeque`；
/// `process` 在主线程每帧只弹出 1 份回放。
#[test]
fn replay_control_new_update_reverses_queue_and_drains_one_per_frame() {
    assert_eq!(STRUCT_SIZE, 0xa0);
    assert_eq!(RC_INNER_SIZE, 0xb8);
    assert_eq!(ENTRY_INFO_SIZE, 0x58);

    let files = HashMap::from([
        (
            "1700000001".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"Oldest\"", 2)],
        ),
        (
            "1700000002".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"Middle\"", 2)],
        ),
        (
            "1700000003".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"Newest\"", 2)],
        ),
    ]);
    let mut host = RecordingReplayHost::new(
        vec![
            "1700000001".into(),
            "1700000002".into(),
            "1700000003".into(),
        ],
        files,
    );

    let (handle, _rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
    let mut ctrl = handle.borrow_mut();
    assert_eq!(host.find_container_calls, 1);
    assert_eq!(ctrl.reader().games.len(), 0);
    assert_eq!(ctrl.process(&mut host), ReplayProcessStep::Idle);

    // update 逆序压入 pending_replays
    assert_eq!(ctrl.update(&mut host), 0);
    let queued: Vec<&str> = ctrl.pending_replays().iter().map(|s| s.as_str()).collect();
    assert_eq!(queued, vec!["1700000003", "1700000002", "1700000001"]);
    assert_eq!(ctrl.entry_count(), 0);

    // 帧 1：只加载 1 份（Newest）
    let step1 = ctrl.process(&mut host);
    assert!(matches!(
        step1,
        ReplayProcessStep::Added { ref info, .. } if info.file_name == "1700000003" && info.game_name == "Newest"
    ));
    assert_eq!(host.load_game_calls, vec!["1700000003"]);
    assert_eq!(ctrl.pending_replays().len(), 2);
    assert_eq!(ctrl.entry_count(), 1);

    // 帧 2：只加载 1 份（Middle）
    let step2 = ctrl.process(&mut host);
    assert!(matches!(
        step2,
        ReplayProcessStep::Added { ref info, .. } if info.file_name == "1700000002" && info.game_name == "Middle"
    ));
    assert_eq!(host.load_game_calls, vec!["1700000003", "1700000002"]);
    assert_eq!(ctrl.pending_replays().len(), 1);
    assert_eq!(ctrl.entry_count(), 2);

    // 帧 3：只加载 1 份（Oldest）
    let step3 = ctrl.process(&mut host);
    assert!(matches!(
        step3,
        ReplayProcessStep::Added { ref info, .. } if info.file_name == "1700000001" && info.game_name == "Oldest"
    ));
    assert_eq!(ctrl.pending_replays().len(), 0);
    assert_eq!(ctrl.entry_count(), 3);

    // 帧 4：队空返回 Idle，不再读盘
    assert_eq!(ctrl.process(&mut host), ReplayProcessStep::Idle);
    assert_eq!(host.load_game_calls.len(), 3);

    // 再次 update：queue_free 全部 3 个旧行并重新逆序入队
    let freed = ctrl.update(&mut host);
    assert_eq!(freed, 3);
    assert_eq!(host.freed_rows.len(), 3);
    assert!(host.rows.is_empty());
    assert_eq!(ctrl.entry_count(), 0);
    assert_eq!(ctrl.pending_replays().len(), 3);
}

/// 证据（逐位）：Win `0x180176365..0x180176730` / Linux `0x4c7140..0x4c7530`：
/// 按 `i64::from_str` 解析文件名（支持可选 `+`/`-`、溢出检查），经 `DateTime::from_timestamp(secs, 0)`
/// 输出 UTC `"%Y-%m-%d %H:%M:%S"`；任何解析失败或日期越界均回退为空串 `""`（不回退文件名）。
#[test]
fn replay_control_timestamp_formatting_and_error_fallbacks() {
    assert_eq!(format_replay_timestamp("0"), "1970-01-01 00:00:00");
    assert_eq!(format_replay_timestamp("+0"), "1970-01-01 00:00:00");
    assert_eq!(format_replay_timestamp("-1"), "1969-12-31 23:59:59");
    // docs/16-client.md 真机帧实测时间戳
    assert_eq!(format_replay_timestamp("1793897298"), "2026-11-05 16:48:18");
    assert_eq!(
        format_replay_timestamp("+1782640359"),
        "2026-06-28 09:52:39"
    );

    // 各类非法或越界输入一律返回 ""
    for bad in [
        "",
        "+",
        "-",
        "not_a_timestamp",
        "1782640359.gz",
        " 1782640359",
        "999999999999999999999999",
        "9223372036854775807",  // i64::MAX，超出 chrono NaiveDate 范围
        "-9223372036854775808", // i64::MIN，超出 chrono NaiveDate 范围
    ] {
        assert_eq!(
            format_replay_timestamp(bad),
            "",
            "非法时间戳 {bad:?} 应回退空串"
        );
    }

    // 非数字文件名只要有非空 GameNameInfo 仍然照常建行，ReplayName 为 ""
    let mut host = RecordingReplayHost::new(
        vec!["custom_named_replay".into()],
        HashMap::from([(
            "custom_named_replay".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"Custom Match\"", 2)],
        )]),
    );
    let (handle, _rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
    let mut ctrl = handle.borrow_mut();
    ctrl.update(&mut host);
    match ctrl.process(&mut host) {
        ReplayProcessStep::Added { row_id, info } => {
            assert_eq!(info.file_name, "custom_named_replay");
            assert_eq!(info.replay_name, "");
            assert_eq!(info.game_name, "Custom Match");
            assert_eq!(host.rows[&row_id].replay_name, "");
            assert_eq!(host.rows[&row_id].game_name, "Custom Match");
        }
        other => panic!("expected Added, got {other:?}"),
    }
}

/// 证据（逐位）：
/// * 默认模式字面量 `movl $0x01030000`（Linux `0x4c7078` / Win `0x1801762e9`）：
///   `FunctionMode::NormalFunction(0)`, `TurnMode::SequentialTurns(0)`,
///   `AxisMode::EveryUnit(3)`, `TimeMode::Timer1m(1)`, `turn_limit = None`；
/// * 扫描 6 类事件时后出现的覆盖先出现的；
/// * 两条跳过守卫：空 `game_name`（Win `0x1801769f5`）与重复 `file_name`（Win `0x180176a04`）。
#[test]
fn replay_control_defaults_event_scanning_latest_wins_and_skip_guards() {
    assert_eq!(DEFAULT_AXIS_MODE, AxisMode::EveryUnit);
    assert_eq!(DEFAULT_FUNCTION_MODE, FunctionMode::NormalFunction);
    assert_eq!(DEFAULT_TURN_MODE, TurnMode::SequentialTurns);
    assert_eq!(DEFAULT_TIME_MODE, TimeMode::Timer1m);

    // 1. 仅含 GameNameInfo 时四个模式必须等于二进制初值 0x01030000
    let default_info = extract_replay_entry_info(
        "1782640359",
        &[ev("GameNameInfo", "\"game_name\":\"Default Modes\"", 2)],
    );
    assert_eq!(
        default_info,
        ReplayEntryInfo {
            file_name: "1782640359".into(),
            replay_name: "2026-06-28 09:52:39".into(),
            game_name: "Default Modes".into(),
            axis_mode: AxisMode::EveryUnit,
            function_mode: FunctionMode::NormalFunction,
            turn_mode: TurnMode::SequentialTurns,
            time_mode: TimeMode::Timer1m,
            turn_limit: None,
        }
    );

    // 2. 同类事件多次出现：以最后一条为准（包括 TurnLimitInfo 从 Some 回到 None）
    let latest_wins = extract_replay_entry_info(
        "1782640433",
        &[
            ev("GameNameInfo", "\"game_name\":\"Graphwar Game\"", 2),
            ev("AxisModeInfo", "\"axis_mode\":\"NoAxis\"", 2),
            ev(
                "FunctionModeInfo",
                "\"function_mode\":\"DiffEqFunction\"",
                2,
            ),
            ev("TurnModeInfo", "\"turn_mode\":\"SimultaneousTurns\"", 2),
            ev("TimeModeInfo", "\"time_mode\":\"Timer30s\"", 2),
            ev("TurnLimitInfo", "\"turn_limit\":5", 5),
            ev("GameNameInfo", "\"game_name\":\"Final Arena\"", 10),
            ev("AxisModeInfo", "\"axis_mode\":\"EveryFive\"", 10),
            ev(
                "FunctionModeInfo",
                "\"function_mode\":\"NormalFunction\"",
                10,
            ),
            ev("TurnModeInfo", "\"turn_mode\":\"SequentialTurns\"", 10),
            ev("TimeModeInfo", "\"time_mode\":\"TimerInf\"", 10),
            ev("TurnLimitInfo", "\"turn_limit\":null", 12),
        ],
    );
    assert_eq!(latest_wins.game_name, "Final Arena");
    assert_eq!(latest_wins.axis_mode, AxisMode::EveryFive);
    assert_eq!(latest_wins.function_mode, FunctionMode::NormalFunction);
    assert_eq!(latest_wins.turn_mode, TurnMode::SequentialTurns);
    assert_eq!(latest_wins.time_mode, TimeMode::TimerInf);
    assert_eq!(latest_wins.turn_limit, None);

    // 3. 守卫 ①（空 game_name）与守卫 ②（重复 file_name）
    let files = HashMap::from([
        ("1700000010".into(), vec![]), // 无 GameNameInfo
        (
            "1700000011".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"\"", 2)], // 空串 game_name
        ),
        (
            "1700000012".into(),
            vec![ev("GameNameInfo", "\"game_name\":\"Valid\"", 2)],
        ),
    ]);
    // 注意 update 会逆序压入：按处理顺序为 1700000012 -> 1700000012(重复) -> 1700000011 -> 1700000010
    let mut host = RecordingReplayHost::new(
        vec![
            "1700000010".into(),
            "1700000011".into(),
            "1700000012".into(),
            "1700000012".into(),
        ],
        files,
    );
    let (handle, _rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
    let mut ctrl = handle.borrow_mut();
    ctrl.update(&mut host);

    assert!(matches!(
        ctrl.process(&mut host),
        ReplayProcessStep::Added { ref info, .. } if info.file_name == "1700000012"
    ));
    assert_eq!(
        ctrl.process(&mut host),
        ReplayProcessStep::SkippedDuplicate {
            file_name: "1700000012".into()
        }
    );
    assert_eq!(
        ctrl.process(&mut host),
        ReplayProcessStep::SkippedEmptyGameName {
            file_name: "1700000011".into()
        }
    );
    assert_eq!(
        ctrl.process(&mut host),
        ReplayProcessStep::SkippedEmptyGameName {
            file_name: "1700000010".into()
        }
    );
    assert_eq!(ctrl.entry_count(), 1);
    assert_eq!(host.rows.len(), 1);
}

/// 证据（逐位）：Win `0x1801777a0..0x180177b83` / Linux `0x4c8540..0x4c8900` &
/// `update_replay_list::{{closure}}`（Win `0x180175c20` / Linux `0x4c69a0` / arm64 `0x4cac88`）：
/// * `TimeModeButton` 先判 `get_text() == ""` 才设时间图标；
/// * 若存在 `TurnLimitInfo(Some(n))`，再调 `set_button_icon(nil)` 清空图标并 `set_text(n.to_string())`；
/// * 点击 `PlayReplayButton` 回调调用 `load_games()` + `load_game(file_name)` 并把事件流发往 `Receiver`。
#[test]
fn replay_control_time_mode_button_and_turn_limit_override_and_play_callback() {
    let files = HashMap::from([
        (
            "1782640359".into(),
            vec![
                ev("GameNameInfo", "\"game_name\":\"Timed Match\"", 2),
                ev("TimeModeInfo", "\"time_mode\":\"TimerInf\"", 15),
            ],
        ),
        (
            "1782640433".into(),
            vec![
                ev("GameNameInfo", "\"game_name\":\"Turn Limited\"", 2),
                ev("TimeModeInfo", "\"time_mode\":\"Timer1m\"", 2),
                ev("TurnLimitInfo", "\"turn_limit\":5", 14),
            ],
        ),
    ]);
    let mut host = RecordingReplayHost::new(vec!["1782640359".into(), "1782640433".into()], files);
    let (handle, rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
    let mut ctrl = handle.borrow_mut();
    ctrl.update(&mut host);

    // 第 1 帧：1782640433（含 TurnLimitInfo = Some(5)）
    let row_limited = match ctrl.process(&mut host) {
        ReplayProcessStep::Added { row_id, info } => {
            assert_eq!(info.turn_limit, Some(5));
            row_id
        }
        other => panic!("expected Added, got {other:?}"),
    };
    let r_lim = &host.rows[&row_limited];
    assert_eq!(
        r_lim.ops,
        vec![
            "instantiate",
            "ReplayName",
            "GameName",
            "AxisModeButton",
            "FunctionModeButton",
            "TurnModeButton",
            "TimeModeButton.icon",
            "TimeModeButton.turn_limit",
        ],
        "必须按原版精确节点顺序写入"
    );
    assert_eq!(
        r_lim.time_mode_icon, None,
        "TurnLimitInfo 必须清空 TimeModeButton 图标"
    );
    assert_eq!(r_lim.time_icon_cleared_count, 1);
    assert_eq!(r_lim.time_mode_text, "5");

    // 第 2 帧：1782640359（无 TurnLimitInfo）
    let row_timed = match ctrl.process(&mut host) {
        ReplayProcessStep::Added { row_id, info } => {
            assert_eq!(info.turn_limit, None);
            row_id
        }
        other => panic!("expected Added, got {other:?}"),
    };
    let r_timed = &host.rows[&row_timed];
    assert_eq!(r_timed.time_mode_icon, Some(TimeMode::TimerInf));
    assert_eq!(r_timed.time_icon_cleared_count, 0);
    assert_eq!(r_timed.time_mode_text, "");

    // 子用例：若 TimeModeButton 初始文本非空，原版 `get_text() == ""` 守卫会跳过设置时间图标
    let mut preset_host = RecordingReplayHost::new(
        vec!["1782640359".into()],
        HashMap::from([(
            "1782640359".into(),
            vec![
                ev("GameNameInfo", "\"game_name\":\"Preset\"", 2),
                ev("TimeModeInfo", "\"time_mode\":\"Timer5m\"", 2),
            ],
        )]),
    );
    preset_host.initial_time_button_text = "PRESET".into();
    let (handle, _rx) = GraphwarReplayScreenControl::new([1, 2], &mut preset_host).unwrap();
    let mut preset_ctrl = handle.borrow_mut();
    preset_ctrl.update(&mut preset_host);
    let row_preset = match preset_ctrl.process(&mut preset_host) {
        ReplayProcessStep::Added { row_id, .. } => row_id,
        other => panic!("expected Added, got {other:?}"),
    };
    assert_eq!(preset_host.rows[&row_preset].time_mode_icon, None);
    assert_eq!(preset_host.rows[&row_preset].time_mode_text, "PRESET");

    // 子用例：点击 PlayReplayButton 回调
    let tx = host.callbacks.get("1782640433").unwrap().clone();
    let lg_before = host.load_games_calls;
    assert!(tx.play_replay_clicked(&mut host));
    assert_eq!(host.load_games_calls, lg_before + 1);
    let sent = rx.try_recv().expect("通道应收到完整的 Vec<EventInfo>");
    assert_eq!(sent.len(), 3);
    assert!(matches!(sent[2].event, GraphwarEvent::TurnLimitInfo(_)));
}

/// 证据（观测）：使用从冻结真实回放语料抽样的原样 JSONL 行，端到端验证
/// `graphwar_replay_reader::parse_event_lines` -> `GraphwarReplayScreenControl::process`。
#[test]
fn replay_control_parses_real_replay_jsonl_end_to_end() {
    let raw_1782640359 = "\
{\"event\":{\"GameNameInfo\":{\"game_name\":\"Graphwar Game\"}},\"tick\":2}\n\
{\"event\":{\"AxisModeInfo\":{\"axis_mode\":\"EveryUnit\"}},\"tick\":2}\n\
{\"event\":{\"FunctionModeInfo\":{\"function_mode\":\"NormalFunction\"}},\"tick\":2}\n\
{\"event\":{\"TurnModeInfo\":{\"turn_mode\":\"SequentialTurns\"}},\"tick\":2}\n\
{\"event\":{\"TimeModeInfo\":{\"time_mode\":\"Timer1m\"}},\"tick\":2}\n\
{\"event\":{\"GameNameInfo\":{\"game_name\":\"Level 0\"}},\"tick\":12}\n\
{\"event\":{\"TimeModeInfo\":{\"time_mode\":\"TimerInf\"}},\"tick\":15}\n";

    let raw_1782640433 = "\
{\"event\":{\"GameNameInfo\":{\"game_name\":\"Graphwar Game\"}},\"tick\":2}\n\
{\"event\":{\"AxisModeInfo\":{\"axis_mode\":\"EveryUnit\"}},\"tick\":2}\n\
{\"event\":{\"FunctionModeInfo\":{\"function_mode\":\"NormalFunction\"}},\"tick\":2}\n\
{\"event\":{\"TurnModeInfo\":{\"turn_mode\":\"SequentialTurns\"}},\"tick\":2}\n\
{\"event\":{\"TimeModeInfo\":{\"time_mode\":\"Timer1m\"}},\"tick\":2}\n\
{\"event\":{\"TurnLimitInfo\":{\"turn_limit\":5}},\"tick\":14}\n";

    let files = HashMap::from([
        ("1782640359".into(), parse_event_lines(raw_1782640359)),
        ("1782640433".into(), parse_event_lines(raw_1782640433)),
    ]);
    let mut host = RecordingReplayHost::new(vec!["1782640359".into(), "1782640433".into()], files);
    let (handle, _rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
    let mut ctrl = handle.borrow_mut();
    ctrl.update(&mut host);

    // 帧 1：1782640433（较新）
    let r1 = match ctrl.process(&mut host) {
        ReplayProcessStep::Added { row_id, info } => {
            assert_eq!(info.replay_name, "2026-06-28 09:53:53");
            assert_eq!(info.game_name, "Graphwar Game");
            assert_eq!(info.turn_limit, Some(5));
            row_id
        }
        other => panic!("expected Added, got {other:?}"),
    };
    assert_eq!(host.rows[&r1].time_mode_icon, None);
    assert_eq!(host.rows[&r1].time_mode_text, "5");

    // 帧 2：1782640359（较旧）
    let r2 = match ctrl.process(&mut host) {
        ReplayProcessStep::Added { row_id, info } => {
            assert_eq!(info.replay_name, "2026-06-28 09:52:39");
            assert_eq!(info.game_name, "Level 0");
            assert_eq!(info.time_mode, TimeMode::TimerInf);
            assert_eq!(info.turn_limit, None);
            row_id
        }
        other => panic!("expected Added, got {other:?}"),
    };
    assert_eq!(host.rows[&r2].time_mode_icon, Some(TimeMode::TimerInf));
    assert_eq!(host.rows[&r2].time_mode_text, "");
}

/// Linux 0x4c6b40 / 0x4c6cc0 / 0x4c6f40 and installed callback 0x4c69a0.
/// The original sees labelled texture handles for every valid mode, including
/// the icon briefly installed before a turn limit overwrites the button.
#[test]
fn replay_list_and_clicks_match_supplied_controller() {
    use gw2_rebuild::graphwar_replay_reader::load_game;
    use serde::Deserialize;
    use std::path::Path;
    use std::rc::Rc;

    #[derive(Deserialize)]
    struct Directory {
        source: String,
        names: Vec<String>,
        inputs: Option<HashMap<String, serde_json::Value>>,
        steps: Vec<Row>,
        clicked: Option<String>,
        replacements: Option<Vec<Option<LoadedGame>>>,
        order: Option<Vec<serde_json::Value>>,
        freed: usize,
    }

    #[derive(Deserialize)]
    struct Row {
        file: String,
        replay: String,
        game: String,
        turn_limit: Option<u32>,
        modes: [u8; 4],
        preset: String,
        result: String,
        icons: [Option<u8>; 4],
        text: Option<String>,
    }

    let base = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(".reference/replays/gw2-replays-snapshot/replays");
    let mut checked = 0;
    let mut added = 0;
    for line in include_str!("../fixtures/replay_control_truth.jsonl").lines() {
        let sample: Directory = serde_json::from_str(line).unwrap();
        let mut files = HashMap::new();
        if let Some(inputs) = sample.inputs {
            for (name, input) in inputs {
                let events = match input {
                    serde_json::Value::Null => continue,
                    serde_json::Value::String(bad) => load_game(&name, bad.as_bytes()),
                    rows => serde_json::from_value(rows).unwrap(),
                };
                files.insert(name, events);
            }
        } else {
            assert_eq!(sample.source, "snapshot");
            if !base.is_dir() {
                continue;
            }
            for name in &sample.names {
                files.insert(
                    name.clone(),
                    load_game(name, &std::fs::read(base.join(name)).unwrap()),
                );
            }
        }
        let mut host = RecordingReplayHost::new(sample.names.clone(), files);
        let (control, rx) = GraphwarReplayScreenControl::new([1, 2], &mut host).unwrap();
        assert_eq!(Rc::strong_count(&control), 1);
        assert_eq!(Rc::weak_count(&control), 1);
        let weak = Rc::downgrade(&control);
        let mut c = control.borrow_mut();
        assert_eq!(c.process(&mut host), ReplayProcessStep::Idle);
        if sample.clicked.is_some() {
            host.games = vec!["discarded".into(), "unfinished".into()];
            c.update(&mut host);
            host.games.clone_from(&sample.names);
        }
        assert_eq!(c.update(&mut host), 0);
        assert_eq!(c.reader().games, sample.names);
        assert!(c.pending_replays().iter().eq(sample.names.iter().rev()));
        assert_eq!(sample.steps.len(), sample.names.len());

        for step in sample.steps {
            host.initial_time_button_text = step.preset;
            host.icon_before_limit = None;
            let before = host.time_button_lookups;
            let name = step.file;
            let info = extract_replay_entry_info(
                &name,
                host.files.get(&name).map(Vec::as_slice).unwrap_or_default(),
            );
            assert_eq!(info.game_name, step.game, "{name}");
            assert_eq!(info.replay_name, step.replay, "{name}");
            assert_eq!(info.turn_limit, step.turn_limit, "{name}");
            assert_eq!(
                [
                    info.axis_mode as u8,
                    info.function_mode as u8,
                    info.turn_mode as u8,
                    info.time_mode as u8
                ],
                step.modes,
                "{name}"
            );

            match c.process(&mut host) {
                ReplayProcessStep::Added {
                    row_id,
                    info: actual,
                } => {
                    assert_eq!(step.result, "added", "{name}");
                    assert_eq!(actual, info, "{name}");
                    assert_eq!(c.row_id_of(&name), Some(&row_id));
                    let row = &host.rows[&row_id];
                    assert_eq!(host.time_button_lookups - before, 2);
                    assert_eq!(row.file_name, name);
                    assert_eq!(row.game_name, step.game);
                    assert_eq!(row.replay_name, step.replay);
                    assert_eq!(
                        [
                            row.axis_mode.map(|x| x as u8),
                            row.function_mode.map(|x| x as u8),
                            row.turn_mode.map(|x| x as u8),
                            host.icon_before_limit.map(|x| x as u8)
                        ],
                        step.icons,
                        "{name}"
                    );
                    assert_eq!(
                        row.time_mode_text,
                        step.text
                            .as_ref()
                            .unwrap_or(&host.initial_time_button_text)
                            .as_str()
                    );
                    assert_eq!(
                        row.time_icon_cleared_count,
                        usize::from(step.text.is_some())
                    );
                    if step.text.is_some() {
                        assert_eq!(row.time_mode_icon, None);
                    }
                    added += 1;
                }
                ReplayProcessStep::SkippedEmptyGameName { file_name } => {
                    assert_eq!(step.result, "empty");
                    assert_eq!(name, file_name);
                }
                ReplayProcessStep::SkippedDuplicate { file_name } => {
                    assert_eq!(step.result, "duplicate");
                    assert_eq!(name, file_name);
                }
                ReplayProcessStep::Idle => panic!("missing frame for {name}"),
            }
            assert_eq!(host.load_game_calls.last(), Some(&name));
            checked += 1;
        }
        assert_eq!(c.process(&mut host), ReplayProcessStep::Idle);
        assert!(host.load_game_calls.iter().eq(sample.names.iter().rev()));
        if let Some(name) = sample.clicked {
            let action = host.callbacks[&name].clone();
            let selections = sample.replacements.unwrap();
            host.games = vec!["other".into()];
            for input in &selections {
                if let Some(rows) = input {
                    host.files.insert(name.clone(), rows.clone());
                } else {
                    host.files.remove(&name);
                }
                let before = host.load_games_calls;
                assert!(action.play_replay_clicked(&mut host));
                assert_eq!(host.load_games_calls, before + 1);
                assert_eq!(host.load_game_calls.last(), Some(&name));
                assert_eq!(c.reader().games, sample.names);
            }
            let order = sample.order.unwrap();
            for (i, input) in selections.into_iter().enumerate() {
                let actual = rx.try_recv().unwrap();
                assert_eq!(order[i], serde_json::json!(["start", actual.len()]));
                assert_eq!(actual, input.unwrap_or_default());
            }
            assert!(rx.try_recv().is_err());
            drop(rx);
            assert!(!action.play_replay_clicked(&mut host));
        }

        host.games.clear();
        assert_eq!(c.update(&mut host), sample.freed);
        assert_eq!(host.freed_rows.len(), sample.freed);
        assert!(c.reader().games.is_empty() && c.pending_replays().is_empty());
        assert_eq!(c.entry_count(), 0);
        assert!(host.rows.is_empty());
        drop(c);
        drop(control);
        assert!(weak.upgrade().is_none());
    }
    assert_eq!(checked, if base.is_dir() { 429 } else { 28 });
    eprintln!("replay controller: {checked} files, {added} rows");
}
