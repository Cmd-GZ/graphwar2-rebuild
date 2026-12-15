//! Offline observations and shared references for the two remote dispatchers.
//!
//! A live call only borrows the queue and the registry. Offline hosts below can
//! capture manager calls, queued events, replies and diagnostics separately.
use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::events::Event;
use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::{
    ClientRemoteLog, GraphwarRemoteEventHandler, ServerRemoteLog,
};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;
use crate::turnstate::GameState;

type Queue = Rc<RefCell<GraphwarEventQueue>>;
type Registry = Weak<RefCell<GraphwarModuleContainer>>;

pub(crate) trait RemoteModules {
    fn queue(&self) -> &Queue;
    fn registry(&self) -> &Registry;

    fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        GraphwarModuleContainer::get_module_wk::<M>(self.registry())
            .expect("required manager module missing from GraphwarModuleContainer")
    }

    fn game_state_manager(&self) -> Rc<RefCell<crate::game::GraphwarGameStateManager>> {
        self.get_module()
    }
}

pub(crate) struct ServerResponse<'a> {
    pub event_queue: &'a Queue,
    pub modules: &'a Registry,
}

pub(crate) trait ServerResponseContext: RemoteModules {
    fn bot_name_index(&self) -> Option<u64> {
        None
    }

    fn report(&mut self, log: ServerRemoteLog<'_>) {
        println!("{}", log.format_line(&chrono::Utc::now().to_string()));
    }
}

impl RemoteModules for ServerResponse<'_> {
    fn queue(&self) -> &Queue {
        self.event_queue
    }

    fn registry(&self) -> &Registry {
        self.modules
    }
}

impl ServerResponseContext for ServerResponse<'_> {}

impl RemoteModules for ModuleContainerRemoteHost {
    fn queue(&self) -> &Queue {
        &self.event_queue
    }

    fn registry(&self) -> &Registry {
        &self.modules
    }
}

impl ServerResponseContext for ModuleContainerRemoteHost {
    fn bot_name_index(&self) -> Option<u64> {
        self.bot_name_index
    }

    fn report(&mut self, log: ServerRemoteLog<'_>) {
        if let Some(print) = self.diagnostic_output {
            print(&log.format_line(&chrono::Utc::now().to_string()));
            return;
        }
        match log {
            ServerRemoteLog::ConnectionRemoved(reason) => {
                self.connection_removed_logs
                    .push(reason.map(str::to_string));
            }
            ServerRemoteLog::UnhandledEvent(event) => self.unhandled_events.push(event),
        }
    }
}

/// `GraphwarRemoteEventHandler::dispatch_server_response` 所需的模块容器与事件队列接缝。
///
/// 每个方法严格对应原版 `handle_server_remote_event` 中通过 `get_module_wk::<M>()` 或
/// `GraphwarEventQueue` 参数调用的一个操作（不引入原版不存在的旁路）。
pub trait ServerRemoteHost {
    fn push_event(&mut self, event: GraphwarEvent);
    fn log_connection_removed(&mut self, reason: Option<&str>);
    fn log_unhandled_event(&mut self, event: Event);

    fn tick_handler_get_current_tick(&mut self) -> u32;
    fn tick_handler_set_current_tick(&mut self, tick: u32);

    fn gsm_get_state(&mut self) -> GameState;
    fn gsm_set_state(&mut self, state: GameState);
    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>);
    fn gsm_set_name(&mut self, name: String);
    fn gsm_report_fired_function(&mut self, soldier_id: u32);
    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>);
    fn gsm_set_turn_count(&mut self, turn_count: u32);
    fn gsm_set_lock(&mut self, lock: bool);

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    );
    fn player_add(&mut self, player_id: u32, connection_id: u32);
    fn soldier_add(&mut self, soldier_id: u32, player_id: u32);
    fn target_add(&mut self, target_id: u32);

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam);
    fn team_remove(&mut self, entity_id: u32);
    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam>;

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]);

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool;
    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>);
    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32);

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>);
    fn function_get(&mut self, owner_id: u32) -> Option<crate::math_function::MathFunction>;
    fn function_set_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>);
    fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>);

    /// 默认直接调用已逐位复原的 `GraphwarShotCalculator::calculate_function`。
    fn calculate_function(
        &mut self,
        function: &crate::math_function::MathFunction,
        team: GraphwarTeam,
        mode: FunctionMode,
        start_x: f64,
        start_y: f64,
        step: f64,
    ) -> Vec<(f64, f64)> {
        crate::graphwar_shot_calculator::GraphwarShotCalculator::calculate_function(
            function,
            team == GraphwarTeam::Team2,
            mode,
            start_x,
            start_y,
            step,
        )
    }

    fn obstacle_clear(&mut self);
    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64);
    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool;
    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64);
    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32);

    fn turn_set(&mut self, player_id: u32, soldier_id: u32);
    fn turn_set_mode(&mut self, mode: TurnMode);
    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>);

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    );

    fn mode_set_axis(&mut self, mode: AxisMode);
    fn mode_set_function(&mut self, mode: FunctionMode);
    fn mode_get_function(&mut self) -> FunctionMode;
    fn mode_set_time(&mut self, mode: TimeMode);

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String);

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType);
    fn name_set(&mut self, entity_id: u32, name: String);
    fn color_set(&mut self, entity_id: u32, color: GraphwarColor);
    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>);
}

// ---------------------------------------------------------------------------
// 4.8 真实模块容器与事件队列宿主：`ModuleContainerRemoteHost`
// ---------------------------------------------------------------------------

/// 将全部 19 个被下行远端分派访问的真实 Rust 管理器注册进一个 [`GraphwarModuleContainer`]。
///
/// 共享同一份 `Queue`（对齐原版 `GraphwarGameClient::new` 的对象图）；
/// `GraphwarFunctionManager` 持有容器的弱引用以读取 `GraphwarTickHandler::current_tick`。
pub fn assemble_remote_modules(event_queue: Queue) -> Rc<RefCell<GraphwarModuleContainer>> {
    assemble_dispatch_modules(event_queue, false)
}

fn assemble_dispatch_modules(
    event_queue: Queue,
    is_server: bool,
) -> Rc<RefCell<GraphwarModuleContainer>> {
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    let mut handler = crate::graphwar_event_handler::GraphwarEventHandler::new(event_queue.clone());
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    modules
        .borrow_mut()
        .add_module(GraphwarTickHandler::new(&mut handler, event_queue.clone()));
    crate::graphwar_game_client::register_game_modules(
        &modules,
        &mut handler,
        &event_queue,
        true,
        false,
        is_server,
    );
    // 该探针只测分派器，隔离构造器发出的初始 GameStateInfo。
    handler.process_events();
    modules
}

/// 绑定真实 [`GraphwarModuleContainer`] 与
/// [`GraphwarEventQueue`] 的 [`ServerRemoteHost`] 实现。
///
/// 每次分派都通过 `GraphwarModuleContainer::get_module_wk::<M>(&self.modules)` 查找真实管理器，
/// 并把所有直接事件与管理器广播事件以完整 [`GraphwarEvent`] 载荷写入共享事件队列。
pub struct ModuleContainerRemoteHost {
    event_queue: Queue,
    modules: Registry,
    bot_name_index: Option<u64>,
    diagnostic_output: Option<fn(&str)>,
    pub connection_removed_logs: Vec<Option<String>>,
    pub unhandled_events: Vec<Event>,
}

impl ModuleContainerRemoteHost {
    /// 绑定既有共享事件队列与模块容器弱句柄。
    pub fn new(event_queue: Queue, modules: Registry) -> Self {
        Self {
            event_queue,
            modules,
            bot_name_index: None,
            diagnostic_output: None,
            connection_removed_logs: Vec::new(),
            unhandled_events: Vec::new(),
        }
    }

    /// 原版下行两个诊断臂都调 _print。离线探针未接输出时保留结构化记录。
    pub fn with_diagnostic_output(mut self, output: fn(&str)) -> Self {
        self.diagnostic_output = Some(output);
        self
    }

    /// 构造默认共享事件队列 + 装配全部 19 个真实管理器的容器 + 对应的 [`Self`]。
    ///
    /// 返回 `(container, host)`：调用方持有容器强引用，宿主按原版对象图仅持有弱引用。
    pub fn with_default_modules() -> (Rc<RefCell<GraphwarModuleContainer>>, Self) {
        let event_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let container = assemble_remote_modules(Rc::clone(&event_queue));
        let host = Self::new(event_queue, Rc::downgrade(&container));
        (container, host)
    }

    /// 获取共享事件队列引用。
    pub fn event_queue(&self) -> &Queue {
        &self.event_queue
    }

    /// 获取模块容器弱引用。
    pub fn modules(&self) -> &Registry {
        &self.modules
    }

    /// 客户端与服务端都从容器第 7 槽取得状态。
    pub fn game_state_manager(&self) -> Rc<RefCell<crate::game::GraphwarGameStateManager>> {
        self.get_module()
    }

    /// 对拍时指定名字随机字，实际建档默认调用随机数生成器。
    pub fn set_bot_name_index(&mut self, index: u64) {
        self.bot_name_index = Some(index);
    }

    /// 将完整的 [`GraphwarEvent`] 交给
    /// [`GraphwarRemoteEventHandler::dispatch_server_response`] 处理。
    pub fn dispatch_graphwar_event(&mut self, event: GraphwarEvent) {
        GraphwarRemoteEventHandler::dispatch_server_response(event, self);
    }

    pub(crate) fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        RemoteModules::get_module(self)
    }
}

/// `GraphwarRemoteEventHandler::handle_client_remote_event` 所需的服务端流、模块容器与事件队列接缝。
///
/// 每个方法严格对应原版 `handle_client_remote_event` 中通过 `GraphwarStreamBuffer`、
/// `GraphwarEventQueue` 或 `get_module_wk::<M>()` 调用的一个操作（不引入原版不存在的旁路）。
pub trait ClientRemoteHost {
    fn stream_write_tick_reply(&mut self, current_tick: u32);
    fn push_event(&mut self, event: GraphwarEvent);
    fn log_diagnostic(&mut self, log: ClientRemoteLog);

    fn is_leader(&mut self, connection_id: u32) -> bool;

    fn tick_handler_get_current_tick(&mut self) -> u32;
    fn ban_list_is_connection_banned(&mut self, connection_id: u32) -> bool;
    fn player_get_connection(&mut self, player_id: u32) -> Option<u32>;
    fn soldier_get_by_owner(&mut self, owner_id: u32) -> Vec<u32>;

    fn gsm_request_new_player(&mut self, connection_id: u32) -> Option<u32>;
    fn gsm_request_add_soldier(&mut self, player_id: u32);
    fn gsm_request_change_team(&mut self, player_id: u32);
    fn gsm_request_remove_player(&mut self, player_id: u32);
    fn gsm_request_remove_soldier(&mut self, player_id: u32);
    fn gsm_request_axis_mode_change(&mut self);
    fn gsm_request_function_mode_change(&mut self);
    fn gsm_request_turn_mode_change(&mut self);
    fn gsm_request_time_mode_change(&mut self);
    fn gsm_set_name(&mut self, game_name: String);
    fn gsm_request_start_game(&mut self);
    fn gsm_request_fire_function(&mut self, player_id: u32);
    fn gsm_request_update_function(&mut self, player_id: u32, function: &str);
    fn gsm_set_function_calculated(&mut self, connection_id: u32);
    fn gsm_set_lock(&mut self, lock: bool);

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String);
    fn name_set(&mut self, entity_id: u32, name: String);
    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>);
}

/// 装配服务端全部 20 个真实管理器（[`assemble_remote_modules`] 的 19 个 + [`crate::graphwar_ban_list::GraphwarBanList`]）。
pub fn assemble_server_remote_modules(event_queue: Queue) -> Rc<RefCell<GraphwarModuleContainer>> {
    let container = assemble_dispatch_modules(event_queue, true);
    container
        .borrow_mut()
        .add_module(crate::graphwar_ban_list::GraphwarBanList::new());
    container
}

/// 绑定真实 [`GraphwarModuleContainer`] 与
/// [`GraphwarEventQueue`] 的服务端上行 [`ClientRemoteHost`] 实现。
///
/// 全部 25 个上行 C2S 请求均经 `GraphwarModuleContainer::get_module_wk::<M>` 直接驱动真实管理器
/// （包括 `GraphwarGameStateManager` 的 `request_new_player`、`add_soldier_to_player`、
/// `request_update_function`、`execute_results_on_container`、`start_game` 与
/// `fire_functions_on_container`），并将包含 tag 5 / 6 / 10 / 71 在内的完整载荷事件写入共享
/// [`GraphwarEventQueue`]。
///
/// [`Self::with_live_server_modules`] 和 [`Self::set_live_lifecycle`] 可开启自动建图与换图。
/// 两种宿主都由游戏状态管理器自行处理最后一次提交后的结算。
pub struct ModuleContainerClientRemoteHost {
    event_queue: Queue,
    modules: Registry,
    /// 0x464de8 首次选色、关卡地形和首回合共用服务器线程上的随机流。
    level_rng: Rc<RefCell<crate::_scaffold::rng::ChaCha12>>,
    pub(crate) next_new_player_id: Option<u32>,
    pub(crate) live_lifecycle: bool,
    /// 由 `TickRequest` 直接写回发送方流的 `TickReply.current_tick` 记录。
    pub stream_tick_replies: Vec<u32>,
    /// 直接推入服务端队列的 4 类事件（完整载荷拷贝）。
    pub pushed_client_events: Vec<GraphwarEvent>,
    /// 触发的诊断日志记录。
    pub diagnostics: Vec<ClientRemoteLog>,
    /// `request_new_player(connection_id)` 调用记录（同时已直接执行真实 GSM 创建流程）。
    pub pending_new_player_requests: Vec<u32>,
    /// `add_soldier_to_player(player_id)` 调用记录（同时已直接执行真实 GSM 增兵流程）。
    pub pending_add_soldier_requests: Vec<u32>,
    /// `request_update_function(player_id, function)` 调用记录（同时已直接执行真实 GSM 写函数流程）。
    pub pending_function_updates: Vec<(u32, String)>,
    /// `setup_and_start_game` 门控判定结果记录（`true` = 可进入关卡生成与开局）。
    pub setup_and_start_results: Vec<bool>,
    /// `request_fire_function` 返回 `auto_fire == true` 的次数。
    pub auto_fire_triggers: usize,
    /// `FunctionsCalculated` 清空 `sync_waiting` 后触发 `execute_results` 的次数。
    pub execute_results_triggers: usize,
}

impl ModuleContainerClientRemoteHost {
    /// 绑定共享队列与模块容器。默认不自动建图或换图。
    pub fn new(event_queue: Queue, modules: Registry) -> Self {
        Self {
            event_queue,
            modules,
            level_rng: Rc::new(RefCell::new(crate::_scaffold::rng::ChaCha12::from_seed(
                &[1u8; 32],
            ))),
            next_new_player_id: None,
            live_lifecycle: false,
            stream_tick_replies: Vec::new(),
            pushed_client_events: Vec::new(),
            diagnostics: Vec::new(),
            pending_new_player_requests: Vec::new(),
            pending_add_soldier_requests: Vec::new(),
            pending_function_updates: Vec::new(),
            setup_and_start_results: Vec::new(),
            auto_fire_triggers: 0,
            execute_results_triggers: 0,
        }
    }

    /// 构造默认共享事件队列 + 装配全部 20 个服务端真实管理器的容器 + 对应的 [`Self`]。
    pub fn with_default_modules() -> (Rc<RefCell<GraphwarModuleContainer>>, Self) {
        let event_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let container = assemble_server_remote_modules(Rc::clone(&event_queue));
        let host = Self::new(event_queue, Rc::downgrade(&container));
        (container, host)
    }

    /// 构造面向完整对局生命周期的服务端宿主：装配全部 20 个真实管理器、将房间初始状态置于
    /// `GameState::Setup` 并开启 `live_lifecycle = true`（`GameStartRequest` 自动生成地形并开局，
    /// `FunctionFireRequest` 齐射自动计算并进入 `SynchronizingResults`，`FunctionsCalculated`
    /// 清空等待表自动进入 `ExecutingResults`）。
    pub fn with_live_server_modules() -> (Rc<RefCell<GraphwarModuleContainer>>, Self) {
        let (container, mut host) = Self::with_default_modules();
        host.live_lifecycle = true;
        (container, host)
    }

    /// 链式设置是否自动建图和换图。
    pub fn with_live_lifecycle(mut self, enabled: bool) -> Self {
        self.live_lifecycle = enabled;
        self
    }

    /// 切换是否自动建图和换图。
    pub fn set_live_lifecycle(&mut self, enabled: bool) {
        self.live_lifecycle = enabled;
    }

    /// 查询是否自动建图和换图。
    pub fn is_live_lifecycle(&self) -> bool {
        self.live_lifecycle
    }

    /// 设置关卡生成使用的确定性 `ChaCha12` 随机种子。
    pub fn set_level_rng_seed(&mut self, seed: [u8; 32]) {
        *self.level_rng.borrow_mut() = crate::_scaffold::rng::ChaCha12::from_seed(&seed);
    }

    /// 获取共享事件队列引用。
    pub fn event_queue(&self) -> &Queue {
        &self.event_queue
    }

    /// 获取模块容器弱引用。
    pub fn modules(&self) -> &Registry {
        &self.modules
    }

    /// 客户端与服务端都从容器第 7 槽取得状态。
    pub fn game_state_manager(&self) -> Rc<RefCell<crate::game::GraphwarGameStateManager>> {
        self.get_module()
    }

    /// 预设下一次 `gsm_request_new_player` 的外部指定 `player_id`（`None` 时走 GSM 递增计数器）。
    pub fn set_next_new_player_id(&mut self, next_id: Option<u32>) {
        self.next_new_player_id = next_id;
    }

    /// 将完整的 [`GraphwarEvent`] 交给
    /// [`GraphwarRemoteEventHandler::dispatch_client_request`] 处理。
    pub fn dispatch_graphwar_event(&mut self, connection_id: u32, event: GraphwarEvent) {
        GraphwarRemoteEventHandler::dispatch_client_request(connection_id, event, self);
    }

    /// 对拍宿主记录通过请求检查后的开局条件。完整演练沿用指定的随机流。
    pub(crate) fn trace_start_request(&mut self, manager: &mut crate::game::GraphwarGameStateManager) {
        if manager.game_state() != GameState::Setup {
            return;
        }
        self.setup_and_start_results.push(manager.can_start());
        if self.live_lifecycle {
            let scope = crate::_scaffold::server_scope::ServerScope::new(
                &self.event_queue,
                self.level_rng.clone(),
            );
            scope.during(|| manager.request_start_game());
        }
    }

    /// 服务端消费一条 `ChatMessage(entity_id, message)` 事件并驱动 `-skip` 计票。
    /// 若全员投票通过且启用 `live_lifecycle`，立即重新生成关卡并开局。
    pub fn handle_server_chat_message(
        &mut self,
        entity_id: u32,
        message: &str,
    ) -> crate::graphwar_game_state_manager::SkipVote {
        let vote = self
            .game_state_manager()
            .borrow_mut()
            .register_skip_vote(entity_id, message);
        if vote == crate::graphwar_game_state_manager::SkipVote::AllVoted && self.live_lifecycle {
            let ok = self.game_state_manager().borrow_mut()
                .setup_and_start_game(&mut self.level_rng.borrow_mut())
                .is_some();
            self.setup_and_start_results.push(ok);
        }
        vote
    }

    /// 在容器全部真实管理器上执行 [`crate::game::GraphwarGameStateManager::start_game`]，
    /// 并按原版顺序向共享 `GraphwarEventQueue` 发布完整载荷事件流。
    pub fn execute_start_game(&mut self) -> crate::graphwar_game_state_manager::StartGamePlan {
        self.game_state_manager()
            .borrow_mut()
            .start_game(&mut self.level_rng.borrow_mut())
    }

    /// 在容器全部真实管理器上执行 [`crate::game::GraphwarGameStateManager::execute_results`]，
    /// 消费 `gsm.shot_results` 并广播 `FunctionActive`、`EffectInfo`、`QueueDestroyObstacle`、
    /// `LifeQueuedDeath` 与 `GameStateInfo(ExecutingResults)`。
    pub fn execute_results_now(
        &mut self,
    ) -> crate::graphwar_game_state_manager::ExecuteResultsPlan {
        self.game_state_manager().borrow_mut().execute_results()
    }
}

// 与对拍宿主共用管理器调用。实时分派只借用原版的三个引用，不构造事件副本或诊断向量。
pub(crate) struct StreamRequest<'a, S> {
    pub stream: &'a mut crate::graphwar_stream_buffer::GraphwarStreamBuffer<S>,
    pub event_queue: &'a Queue,
    pub modules: &'a Registry,
}

pub(crate) trait ClientRequestContext: RemoteModules {
    fn reply(&mut self, tick: u32);

    fn trace(&mut self) -> Option<&mut ModuleContainerClientRemoteHost> {
        None
    }

    fn generator(&self) -> Rc<RefCell<crate::_scaffold::rng::ChaCha12>> {
        crate::_scaffold::server_scope::generator(self.queue())
    }
}

impl<S> RemoteModules for StreamRequest<'_, S> {
    fn queue(&self) -> &Queue {
        self.event_queue
    }

    fn registry(&self) -> &Registry {
        self.modules
    }
}

impl<S: std::io::Write> ClientRequestContext for StreamRequest<'_, S> {
    fn reply(&mut self, current_tick: u32) {
        use crate::graphwar_event::TickReplyEvent;
        let _ = self
            .stream
            .write_event(&GraphwarEvent::TickReply(TickReplyEvent { current_tick }));
    }
}

impl RemoteModules for ModuleContainerClientRemoteHost {
    fn queue(&self) -> &Queue {
        &self.event_queue
    }

    fn registry(&self) -> &Registry {
        &self.modules
    }
}

impl ClientRequestContext for ModuleContainerClientRemoteHost {
    fn reply(&mut self, tick: u32) {
        self.stream_tick_replies.push(tick);
    }

    fn trace(&mut self) -> Option<&mut ModuleContainerClientRemoteHost> {
        Some(self)
    }

    fn generator(&self) -> Rc<RefCell<crate::_scaffold::rng::ChaCha12>> {
        self.level_rng.clone()
    }
}
