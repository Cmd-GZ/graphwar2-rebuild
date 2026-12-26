//! Wave 3 Batch 3A 真值回归测试：
//! 1. 10 份退役仿制 GDScript（含 `.uid` 存根）已删除且不再留于 `client/src/`；
//! 2. `GraphwarCampaignControl` 五方法、`CanvasItem::set_visible` 解锁语义、`campaign.save`
//!    无尾换行单调落盘，以及 `level_10` 弹窗回合上限 `Some(4)` vs 对局 `Some(6)` 特异点；
//! 3. `GraphwarRootNode` 完整 39 + 2 命令总线（主菜单 / 战役 / JoinLevelPopUp / JoinIp /
//!    Connecting / Disconnected / AddBot / ConfirmPlayExit / AppMode 切屏 / toggle_mute / unlock_skins）；
//! 4. `show_pop_up` 叠层与 `apply_show_screen` 广告闸门（`PlayScreen` + `ads_slot`）；
//! 5. `ButtonManager` DFS 先序遍历收集规则。

use std::collections::BTreeMap;
use std::net::SocketAddr;

#[path = "support/button_tree.rs"]
mod button_tree;
use button_tree::Node as ButtonTreeNode;
#[path = "support/campaign_model.rs"]
mod campaign;
use campaign::{join_level_time_display, JoinLevelTimeDisplay, CAMPAIGN_LEVEL_COUNT, LEVEL_INFO};
#[cfg(not(feature = "player-build"))]
use campaign as harness;
#[cfg(feature = "player-build")]
use campaign::{save_action, GraphwarCampaignControl, SaveAction, CAMPAIGN_SAVE_PATH};
#[cfg(feature = "player-build")]
use gw2_rebuild::graphwar_backend;
#[cfg(feature = "player-build")]
#[path = "../scaffold/campaign_control_harness.rs"]
pub mod harness;
use harness::{CampaignControlHarness, CampaignFileAccess, CampaignFileMode, CampaignLevelNodes};
#[path = "support/root_model.rs"]
pub mod graphwar_root_node;
use graphwar_root_node::{
    apply_show_screen, show_pop_up, AppMode, ButtonCommand,
    CommandBusHost, PopUpHost, RootControlState, Screen, ScreenHost, ADD_BOT_STRENGTHS,
};

// ---------------------------------------------------------------------------
// 1. 退役仿制 GDScript 审计
// ---------------------------------------------------------------------------

#[test]
fn all_ten_retired_imitation_gdscripts_and_uids_are_deleted() {
    let root = gw2_re::repo_root();
    let retired = [
        "client/src/screens/campaign.gd",
        "client/src/screens/join_level_pop_up.gd",
        "client/src/app/campaign.gd",
        "client/src/screens/main_menu.gd",
        "client/src/screens/add_bot_pop_up.gd",
        "client/src/screens/confirm_exit_pop_up.gd",
        "client/src/screens/connect_popups.gd",
        "client/src/screens/connecting_pop_up.gd",
        "client/src/screens/disconnected_pop_up.gd",
        "client/src/screens/join_ip_pop_up.gd",
    ];
    for rel in retired {
        assert!(
            !root.join(rel).exists(),
            "Wave 3 Batch 3A 退役脚本仍存在：{rel}"
        );
        let uid = format!("{rel}.uid");
        assert!(
            !root.join(&uid).exists(),
            "Wave 3 Batch 3A 退役脚本的 .uid 仍存在：{uid}"
        );
    }
}

#[test]
fn store_and_app_imitation_shells_are_retired() {
    let root = gw2_re::repo_root();
    for rel in ["client/src/app/store.gd", "client/src/app/app.gd"] {
        assert!(
            !root.join(rel).exists(),
            "Wave 4 Slice 3B 最终壳切换后不应保留仿制脚本：{rel}"
        );
    }
}

// ---------------------------------------------------------------------------
// 2. GraphwarCampaignControl + level_10 弹窗特异点
// ---------------------------------------------------------------------------

struct MemCampaignFs {
    content: Option<String>,
    writes: Vec<String>,
    open_mode: Option<CampaignFileMode>,
}

impl MemCampaignFs {
    fn empty() -> Self {
        Self {
            content: None,
            writes: Vec::new(),
            open_mode: None,
        }
    }

    fn with_text(text: &str) -> Self {
        Self {
            content: Some(text.to_owned()),
            writes: Vec::new(),
            open_mode: None,
        }
    }
}

impl CampaignFileAccess for MemCampaignFs {
    fn open(&mut self, _path: &str, mode: CampaignFileMode) -> bool {
        match mode {
            CampaignFileMode::Read => {
                if self.content.is_some() {
                    self.open_mode = Some(mode);
                    true
                } else {
                    false
                }
            }
            CampaignFileMode::Write => {
                self.open_mode = Some(mode);
                true
            }
        }
    }

    fn get_as_text(&mut self) -> String {
        assert_eq!(self.open_mode, Some(CampaignFileMode::Read));
        self.content.clone().unwrap_or_default()
    }

    fn store_string(&mut self, content: &str) {
        assert_eq!(self.open_mode, Some(CampaignFileMode::Write));
        self.content = Some(content.to_owned());
        self.writes.push(content.to_owned());
    }

    fn close(&mut self) {
        self.open_mode = None;
    }
}

#[derive(Default)]
struct MapCampaignNodes {
    visible: BTreeMap<String, bool>,
}

impl CampaignLevelNodes for MapCampaignNodes {
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
        self.visible.insert(node_name.to_owned(), visible);
        Some(())
    }
}

#[test]
fn level_10_popup_turn_limit_quirk_and_all_21_time_displays() {
    assert_eq!(LEVEL_INFO.len(), CAMPAIGN_LEVEL_COUNT as usize);
    let lv10 = &LEVEL_INFO[10];
    assert_eq!(lv10.key, "level_10");
    assert_eq!(lv10.turn_limit, Some(6), "对局内 level_10 回合上限为 6");
    assert_eq!(
        lv10.popup_turn_limit(),
        Some(4),
        "JoinLevelPopUp 中 level_10 显示特异点 4"
    );
    assert_eq!(
        join_level_time_display(lv10),
        JoinLevelTimeDisplay::TurnLimit(4)
    );

    let lv0 = &LEVEL_INFO[0];
    assert_eq!(lv0.popup_turn_limit(), None);
    assert_eq!(
        join_level_time_display(lv0),
        JoinLevelTimeDisplay::TimeIcon(lv0.modes.time())
    );

    for lv in &LEVEL_INFO {
        match lv.popup_turn_limit() {
            Some(n) => assert_eq!(
                join_level_time_display(lv),
                JoinLevelTimeDisplay::TurnLimit(n),
                "{} 应显示回合数字 {}",
                lv.key,
                n
            ),
            None => assert_eq!(
                join_level_time_display(lv),
                JoinLevelTimeDisplay::TimeIcon(lv.modes.time()),
                "{} 应显示时间模式图标",
                lv.key
            ),
        }
    }
}

#[test]
fn campaign_control_visibility_monotonic_save_and_strict_parse() {
    // 1) 无存档：只显示 level_0，其余 level_1..=20 隐藏，且不创建存档
    let mut fs = MemCampaignFs::empty();
    let mut ctrl = CampaignControlHarness::new(MapCampaignNodes::default());
    ctrl.load_current_level(&mut fs);
    assert!(fs.writes.is_empty());
    assert_eq!(ctrl.root_node.visible.get("level_0"), Some(&true));
    for i in 1..CAMPAIGN_LEVEL_COUNT {
        assert_eq!(
            ctrl.root_node.visible.get(&format!("level_{i}")),
            Some(&false),
            "无存档时 level_{i} 应隐藏"
        );
    }

    // 2) 写 level_9：无尾换行，level_0..=10 可见，level_11..=20 隐藏
    ctrl.save_current_level("level_9", &mut fs);
    assert_eq!(fs.content.as_deref(), Some("level_9"));
    assert_eq!(fs.writes, vec!["level_9".to_owned()]);
    for i in 0..CAMPAIGN_LEVEL_COUNT {
        assert_eq!(
            ctrl.root_node.visible.get(&format!("level_{i}")),
            Some(&(i <= 10)),
            "写 level_9 后 level_{i} 可见性"
        );
    }

    // 3) 单调跳过：level_5 不会覆盖 level_9
    ctrl.save_current_level("level_5", &mut fs);
    assert_eq!(fs.content.as_deref(), Some("level_9"));
    assert_eq!(fs.writes.len(), 1);

    // 4) 尾换行解析失败 -> 仅 level_0 可见
    let mut bad_fs = MemCampaignFs::with_text("level_9\n");
    ctrl.load_current_level(&mut bad_fs);
    assert_eq!(ctrl.root_node.visible.get("level_0"), Some(&true));
    assert_eq!(ctrl.root_node.visible.get("level_1"), Some(&false));
}

// ---------------------------------------------------------------------------
// 3. GraphwarRootNode 39 + 2 命令总线 + show_pop_up + show_screen 广告闸门
// ---------------------------------------------------------------------------

#[derive(Default)]
struct RecordingCommandHost {
    events: Vec<String>,
    is_leader_local: bool,
    join_ip_text: String,
    remote_addrs: Vec<SocketAddr>,
    bot_strengths: Vec<u32>,
    populated_levels: Vec<String>,
    setup_levels: Vec<String>,
}

use graphwar_root_node as buttons;
#[path = "../scaffold/button_model.rs"]
mod button_model;
use button_model::{process_button_pressed, ModelHooks};

impl ModelHooks for button_model::Model<'_, RecordingCommandHost> {
    fn on_setup_level(&mut self, level_key: &str) {
        self.setup_levels.push(level_key.to_owned());
        self.events.push(format!("setup_level:{level_key}"));
    }
}

impl CommandBusHost for button_model::Model<'_, RecordingCommandHost> {
    button_model::model_fields!();

    fn on_show_screen(&mut self, screen: Screen) {
        self.events.push(format!("screen:{}", screen.name()));
    }
    fn on_show_pop_up(&mut self, popup: Screen) {
        self.events.push(format!("popup:{}", popup.name()));
    }
    fn on_populate_join_level_popup(&mut self, level_key: &str) {
        self.populated_levels.push(level_key.to_owned());
        self.events.push(format!("populate:{level_key}"));
    }
    fn on_open_add_bot_popup(&mut self) {
        if self.is_leader_local {
            self.on_show_pop_up(Screen::AddBotPopUp);
        }
    }
    fn on_start_server(&mut self, _: Option<&str>) {
        self.events.push("start_server".to_owned());
    }
    fn on_stop_server(&mut self) {
        self.events.push("stop_server".to_owned());
    }
    fn on_start_client_to_local_server(&mut self) {
        self.events.push("start_client_local".to_owned());
    }
    fn on_start_client_to_remote_server(&mut self, addr: SocketAddr) {
        self.remote_addrs.push(addr);
        self.events.push(format!("connect:{addr}"));
    }
    fn on_stop_client(&mut self) {
        self.events.push("stop_client".to_owned());
    }
    fn on_join_address(&mut self) -> Option<std::net::SocketAddr> {
        self.join_ip_text.parse().ok()
    }
    fn on_request_add_bot(&mut self, strength: u32) {
        self.bot_strengths.push(strength);
        self.events.push(format!("add_bot:{strength}"));
    }
    fn on_toggle_mute(&mut self) {
        self.events.push("toggle_mute".to_owned());
    }
    fn on_iap_unlock_skins(&mut self) {
        self.events.push("unlock_skins".to_owned());
    }
    fn on_backend_button_pressed(&mut self, cmd: &str) {
        self.events.push(format!("backend:{cmd}"));
    }
}

#[test]
fn command_bus_campaign_join_ip_add_bot_and_app_mode_exit_flows() {
    let mut state = RootControlState::new();
    let mut host = RecordingCommandHost::default();

    // MainMenu -> Campaign -> level_10 -> start_level -> ask_exit_play -> cancel_exit_play -> exit_play
    assert_eq!(
        process_button_pressed(&mut state, &mut host, "campaign"),
        ButtonCommand::Campaign
    );
    assert_eq!(state.app_mode, AppMode::Campaign);
    assert_eq!(host.events.last().map(String::as_str), Some("screen:Campaign"));

    assert_eq!(
        process_button_pressed(&mut state, &mut host, "level_10"),
        ButtonCommand::Level("level_10")
    );
    assert_eq!(state.selected_level.as_deref(), Some("level_10"));
    assert_eq!(host.populated_levels, vec!["level_10".to_owned()]);
    assert_eq!(
        host.events.last().map(String::as_str),
        Some("popup:JoinLevelPopUp")
    );

    assert_eq!(
        process_button_pressed(&mut state, &mut host, "start_level"),
        ButtonCommand::StartLevel
    );
    assert_eq!(host.setup_levels, vec!["level_10".to_owned()]);

    // Campaign 模式下 ask_exit_play 弹 ConfirmPlayExitPopUp；cancel_exit_play 回 PlayScreen；exit_play 回 Campaign
    assert_eq!(
        process_button_pressed(&mut state, &mut host, "ask_exit_play"),
        ButtonCommand::AskExitPlay
    );
    assert_eq!(
        host.events.last().map(String::as_str),
        Some("popup:ConfirmPlayExitPopUp")
    );
    assert_eq!(
        process_button_pressed(&mut state, &mut host, "cancel_exit_play"),
        ButtonCommand::CancelExitPlay
    );
    assert_eq!(
        host.events.last().map(String::as_str),
        Some("screen:PlayScreen")
    );
    assert_eq!(
        process_button_pressed(&mut state, &mut host, "exit_play"),
        ButtonCommand::ExitPlay
    );
    assert!(host.events.iter().any(|e| e == "screen:Campaign"));
    assert_eq!(state.selected_level, None);

    // cancel_level & exit_campaign
    process_button_pressed(&mut state, &mut host, "level_0");
    process_button_pressed(&mut state, &mut host, "cancel_level");
    assert_eq!(state.selected_level, None);
    assert_eq!(host.events.last().map(String::as_str), Some("screen:Campaign"));
    process_button_pressed(&mut state, &mut host, "exit_campaign");
    assert_eq!(state.app_mode, AppMode::MainMenu);
    assert_eq!(host.events.last().map(String::as_str), Some("screen:MainMenu"));

    // Multiplayer -> JoinIp -> invalid SocketAddr 静默 -> valid SocketAddr 连接 -> ok_disconnected 回 LanLobby
    process_button_pressed(&mut state, &mut host, "multiplayer");
    assert_eq!(state.app_mode, AppMode::Multiplayer);
    process_button_pressed(&mut state, &mut host, "join_ip");
    assert_eq!(
        host.events.last().map(String::as_str),
        Some("popup:JoinIpPopUp")
    );

    for bad in ["", "127.0.0.1", "localhost:42969", "999.0.0.1:42969"] {
        host.join_ip_text = bad.to_owned();
        process_button_pressed(&mut state, &mut host, "join_join_ip");
    }
    assert!(host.remote_addrs.is_empty(), "非法 SocketAddr 应静默忽略");

    host.join_ip_text = "127.0.0.1:42969".to_owned();
    process_button_pressed(&mut state, &mut host, "join_join_ip");
    assert_eq!(
        host.remote_addrs,
        vec!["127.0.0.1:42969".parse::<SocketAddr>().unwrap()]
    );

    process_button_pressed(&mut state, &mut host, "ok_disconnected");
    assert_eq!(host.events.last().map(String::as_str), Some("screen:LanLobby"));

    // AddBot：非房主静默，房主开窗，6 档强度逐位匹配 [3, 10, 25, 100, 250, 1000]
    host.is_leader_local = false;
    let before = host.events.len();
    process_button_pressed(&mut state, &mut host, "add_bot");
    assert_eq!(host.events.len(), before);

    host.is_leader_local = true;
    process_button_pressed(&mut state, &mut host, "add_bot");
    assert_eq!(
        host.events.last().map(String::as_str),
        Some("popup:AddBotPopUp")
    );
    for (tier, &expected_strength) in ADD_BOT_STRENGTHS.iter().enumerate() {
        let cmd = format!("add_bot_{tier}");
        process_button_pressed(&mut state, &mut host, &cmd);
        assert_eq!(host.bot_strengths.last(), Some(&expected_strength));
        assert_eq!(
            host.events.last().map(String::as_str),
            Some("screen:GameSetup")
        );
    }

    // Replay 模式下 ask_exit_play 跳过确认框直接回到 ReplayLobby
    process_button_pressed(&mut state, &mut host, "replay");
    assert_eq!(state.app_mode, AppMode::Replay);
    host.events.clear();
    process_button_pressed(&mut state, &mut host, "ask_exit_play");
    assert!(
        !host.events.iter().any(|e| e == "popup:ConfirmPlayExitPopUp"),
        "Replay 模式不应弹出 ConfirmPlayExitPopUp"
    );
    assert!(host.events.iter().any(|e| e == "screen:ReplayLobby"));

    // toggle_mute & unlock_skins
    host.events.clear();
    process_button_pressed(&mut state, &mut host, "toggle_mute");
    process_button_pressed(&mut state, &mut host, "unlock_skins");
    assert_eq!(host.events, vec!["toggle_mute", "unlock_skins"]);
}

struct MockScreenAndPopupHost {
    visible: BTreeMap<String, bool>,
    deferred: Vec<String>,
}

impl MockScreenAndPopupHost {
    fn new(names: &[&str]) -> Self {
        let mut visible = BTreeMap::new();
        for &n in names {
            visible.insert(n.to_owned(), false);
        }
        Self {
            visible,
            deferred: Vec::new(),
        }
    }
}

impl ScreenHost for MockScreenAndPopupHost {
    fn set_visible(&mut self, screen: &str, visible: bool) {
        if let Some(v) = self.visible.get_mut(screen) {
            *v = visible;
        }
    }
    fn call_deferred(&mut self, method: &str) {
        self.deferred.push(method.to_owned());
    }
    fn play_screen_visible(&self) -> bool {
        *self.visible.get("PlayScreen").unwrap_or(&false)
    }
}

impl PopUpHost for MockScreenAndPopupHost {
    type Node = usize;
    fn popup_by_name(&mut self, name: &str) -> Option<Self::Node> {
        self.visible.keys().position(|k| k == name)
    }
    fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node {
        node
    }
    fn set_visible(&mut self, node: Self::Node, visible: bool) {
        if let Some((_, v)) = self.visible.iter_mut().nth(node) {
            *v = visible;
        }
    }
}

#[test]
fn show_pop_up_stacks_and_show_screen_drives_ad_gate() {
    let entries = ["MainMenu", "Campaign", "PlayScreen", "JoinLevelPopUp"];
    let mut host = MockScreenAndPopupHost::new(&entries);

    apply_show_screen(&mut host, &entries, "Campaign", true);
    assert_eq!(host.visible["Campaign"], true);
    assert_eq!(host.visible["JoinLevelPopUp"], false);

    assert!(show_pop_up(&mut host, "JoinLevelPopUp"));
    assert_eq!(host.visible["Campaign"], true, "show_pop_up 不隐藏底层基础屏");
    assert_eq!(host.visible["JoinLevelPopUp"], true);

    apply_show_screen(&mut host, &entries, "PlayScreen", true);
    assert_eq!(host.visible["PlayScreen"], true);
    assert_eq!(host.visible["Campaign"], false);
    assert_eq!(host.visible["JoinLevelPopUp"], false);
    assert_eq!(host.deferred, vec!["destroy_ad_view"]);

    apply_show_screen(&mut host, &entries, "Campaign", true);
    assert_eq!(host.visible["PlayScreen"], false);
    assert_eq!(host.visible["Campaign"], true);
    assert_eq!(host.deferred, vec!["destroy_ad_view", "create_ad_view"]);
}

// ---------------------------------------------------------------------------
// 4. ButtonManager DFS 先序收集规则
// ---------------------------------------------------------------------------

#[test]
fn button_manager_dfs_preorder_collects_buttons() {
    let tree = ButtonTreeNode::branch(
        "GraphwarRootNode",
        vec![
            ButtonTreeNode::branch(
                "MainMenu",
                vec![
                    ButtonTreeNode::leaf("PlayButton", true),
                    ButtonTreeNode::leaf("CharacterButton", true),
                ],
            ),
            ButtonTreeNode::branch(
                "Campaign",
                vec![
                    ButtonTreeNode::leaf("Background", false),
                    ButtonTreeNode::leaf("level_0", true),
                ],
            ),
        ],
    );
    tree.check_both(&["PlayButton", "CharacterButton", "level_0"]);
}
