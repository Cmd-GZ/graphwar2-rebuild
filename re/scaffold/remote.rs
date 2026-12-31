//! Offline observations and shared references for the two remote dispatchers.
//!
//! A live call only borrows the queue and the registry. Offline hosts below can
//! capture manager calls, queued events, replies and diagnostics separately.
use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::_scaffold::events::Event;
use crate::graphwar_computer_player_manager::{GraphwarComputerPlayerManager, NewBot};
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::_scaffold::re_meta::graphwar_game_state_manager::SkipVote;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler;

/// Diagnostic log kinds emitted by `handle_server_remote_event`.
pub enum ServerRemoteLog<'a> {
    ConnectionRemoved(Option<&'a str>),
    UnhandledEvent(Event),
}

impl ServerRemoteLog<'_> {
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs");
        match self {
            Self::ConnectionRemoved(reason) => format!("{prefix}:465 - {reason:?}"),
            Self::UnhandledEvent(event) => format!(
                r#"{prefix}:129 - Server event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
        }
    }
}

/// Diagnostic log kinds emitted by `handle_client_remote_event`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientRemoteLog {
    /// Unhandled inbound event discriminant (line 77).
    UnhandledEvent { event: Event },
    /// Client `NewConnectionRequest` major version mismatch (line 155).
    IncompatibleVersion,
    /// Mismatched connection ID in `NewPlayerRequest`, `NewBotRequest`, or `ChatMessageRequest`.
    IncorrectId {
        event: Event,
        connection_id: u32,
        requested_id: u32,
    },
    /// Request targeting a player not owned by `connection_id`.
    IncorrectPlayerId {
        event: Event,
        connection_id: u32,
        player_id: u32,
    },
}

impl ClientRemoteLog {
    /// Format a diagnostic line matching the original stdout log template.
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs:{}", self.source_line());
        match self {
            Self::IncompatibleVersion => prefix,
            Self::UnhandledEvent { event } => format!(
                r#"{prefix} - Client event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
            Self::IncorrectId { connection_id, requested_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect id "{requested_id}"."#,
            ),
            Self::IncorrectPlayerId { connection_id, player_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect player id "{player_id}"."#,
            ),
        }
    }

    /// Original source line number in `src/graphwar_remote_event_handler.rs` for each log site.
    pub const fn source_line(&self) -> u32 {
        match self {
            ClientRemoteLog::UnhandledEvent { .. } => 77,
            ClientRemoteLog::IncompatibleVersion => 155,
            ClientRemoteLog::IncorrectId { event, .. } => match event {
                Event::NewPlayerRequest => 175,
                Event::NewBotRequest => 193,
                Event::ChatMessageRequest => 437,
                _ => 0,
            },
            ClientRemoteLog::IncorrectPlayerId { event, .. } => match event {
                Event::FunctionFireRequest => 216,
                Event::FunctionUpdateRequest => 233,
                Event::NameRequest => 326,
                Event::SkinGraphicsRequest => 349,
                Event::FaceGraphicsRequest => 372,
                Event::HatGraphicsRequest => 395,
                Event::RankRequest => 417,
                _ => 0,
            },
        }
    }
}

type Queue = Rc<RefCell<GraphwarEventQueue>>;
type Registry = Weak<RefCell<GraphwarModuleContainer>>;

impl GraphwarGameStateManager {
    /// Record the vote without starting a new round in the offline driver.
    pub(crate) fn register_skip_vote(&mut self, entity_id: u32, message: &str) -> SkipVote {
        if message != "-skip" || !self.is_server {
            SkipVote::Ignored
        } else if self.vote_to_skip(entity_id) {
            SkipVote::AllVoted
        } else {
            SkipVote::Recorded
        }
    }
}

impl GraphwarComputerPlayerManager {
    /// Keep the real registration and queue writes with a chosen name word.
    pub fn add_with_name_word(&mut self, bot: NewBot, word: u64) {
        let trace = server_probe::Trace {
            name_word: Some(word),
            ..Default::default()
        };
        server_probe::observe(trace, || {
            self.add_computer_player(
                bot.player_id,
                bot.level,
                bot.elite_count,
                bot.per_slot_individuals,
                bot.limit,
            );
        });
    }
}

/// Observe one synchronous C2S handler, including any emitted diagnostics.
pub fn observe_requests(run: impl FnOnce()) -> (Vec<&'static str>, Vec<ClientRemoteLog>) {
    let trace = server_probe::observe(Default::default(), run);
    (trace.lookups, trace.client_logs)
}

pub(crate) mod server_probe {
    use super::*;

    /// Observe only lookups made by the dispatcher, not the ones inside managers.
    pub(crate) struct ObservedModules;

    impl ObservedModules {
        pub(crate) fn get_module_wk<M: 'static>(modules: &Registry) -> Option<Rc<RefCell<M>>> {
            let name = std::any::type_name::<M>();
            lookup(name.rsplit("::").next().unwrap_or(name));
            GraphwarModuleContainer::get_module_wk::<M>(modules)
        }
    }

    #[derive(Default)]
    pub(super) struct Trace {
        pub name_word: Option<u64>,
        pub samples: Option<Vec<(f64, f64)>>,
        pub lookups: Vec<&'static str>,
        pub disconnects: Vec<Option<String>>,
        pub unhandled: Vec<Event>,
        pub client_logs: Vec<ClientRemoteLog>,
        pub output: Option<fn(&str)>,
    }

    thread_local! {
        static ACTIVE: RefCell<Option<Trace>> = const { RefCell::new(None) };
    }

    struct Restore(Option<Trace>);
    impl Drop for Restore {
        fn drop(&mut self) {
            ACTIVE.set(self.0.take());
        }
    }

    // Scope the test inputs to one synchronous delivery, also on panic or re-entry.
    pub(super) fn observe(trace: Trace, run: impl FnOnce()) -> Trace {
        let _previous = Restore(ACTIVE.replace(Some(trace)));
        run();
        ACTIVE.take().unwrap()
    }

    pub(crate) fn lookup(name: &'static str) {
        ACTIVE.with_borrow_mut(|slot| {
            if let Some(t) = slot {
                t.lookups.push(name);
            }
        });
    }

    pub(crate) fn name_word() -> Option<usize> {
        ACTIVE.with_borrow(|slot| slot.as_ref()?.name_word.map(|word| word as usize))
    }

    pub(crate) fn sampled(points: &mut Vec<vector2d::Vector2D<f64>>) {
        if let Some(input) = ACTIVE.with_borrow_mut(|slot| slot.as_mut()?.samples.take()) {
            *points = input.into_iter().map(Into::into).collect();
        }
    }

    pub(crate) fn capture_client(log: &ClientRemoteLog) -> bool {
        ACTIVE.with_borrow_mut(|slot| {
            let Some(t) = slot else { return false };
            t.client_logs.push(log.clone());
            true
        })
    }

    pub(crate) fn capture(log: &ServerRemoteLog<'_>) -> bool {
        let output = ACTIVE.with_borrow_mut(|slot| {
            let t = slot.as_mut()?;
            if t.output.is_none() {
                match log {
                    ServerRemoteLog::ConnectionRemoved(reason) => {
                        t.disconnects.push(reason.map(str::to_owned))
                    }
                    ServerRemoteLog::UnhandledEvent(event) => t.unhandled.push(*event),
                }
            }
            Some(t.output)
        });
        if let Some(Some(print)) = output {
            print(&log.format_line(&chrono::Utc::now().to_string()));
        }
        output.is_some()
    }

    #[test]
    fn a_nested_or_panicking_observer_restores_the_outer_dispatch() {
        let outer = Trace {
            name_word: Some(29),
            samples: Some(vec![(1.0, -1.0)]),
            ..Default::default()
        };
        let result = observe(outer, || {
            lookup("before");
            let nested = observe(Trace::default(), || {
                lookup("nested");
                assert_eq!(name_word(), None);
            });
            assert_eq!(nested.lookups, ["nested"]);
            let failure = std::panic::catch_unwind(|| {
                observe(Trace::default(), || panic!("inner abort"));
            });
            assert!(failure.is_err());
            assert_eq!(name_word(), Some(29));
            let mut points = Vec::new();
            sampled(&mut points);
            assert_eq!(points, [vector2d::Vector2D::new(1.0, -1.0)]);
            points.clear();
            sampled(&mut points);
            assert!(points.is_empty());
            lookup("after");
        });
        assert_eq!(result.lookups, ["before", "after"]);
        assert_eq!(name_word(), None);
        assert!(!capture(&ServerRemoteLog::ConnectionRemoved(None)));
    }
}

/// 将全部 19 个被下行远端分派访问的真实 Rust 管理器注册进一个 [`GraphwarModuleContainer`]。
///
/// 只装配分派用的子集，共享同一份 `Queue`。不安装连接处理器、本机玩家管理器或函数历史记录器。
/// `GraphwarFunctionManager` 持有容器的弱引用以读取 `GraphwarTickHandler::current_tick`。
pub fn assemble_remote_modules(event_queue: Queue) -> Rc<RefCell<GraphwarModuleContainer>> {
    assemble_dispatch_modules(event_queue, false)
}

fn assemble_dispatch_modules(
    event_queue: Queue,
    is_server: bool,
) -> Rc<RefCell<GraphwarModuleContainer>> {
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_life_manager::GraphwarLifeManager;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::GraphwarTeamManager;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    let mut handler = crate::graphwar_event_handler::GraphwarEventHandler::new(event_queue.clone());
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    modules
        .borrow_mut()
        .add_module(GraphwarTickHandler::new(&mut handler, event_queue.clone()));
    // The dispatcher fixture has no connection, local player or history recorder.
    macro_rules! add {
        ($manager:ident) => {
            modules.borrow_mut().add_module($manager::new(
                &mut handler, event_queue.clone(), Rc::downgrade(&modules),
            ))
        };
    }
    add!(GraphwarPlayerManager);
    add!(SoldierTable);
    modules.borrow_mut().add_module(GraphwarPlanePosManager::new(&mut handler, event_queue.clone()));
    modules.borrow_mut().add_module(GraphwarGameStateManager::new(
        &mut handler, event_queue.clone(), Rc::downgrade(&modules), is_server,
    ));
    modules.borrow_mut().add_module(GraphwarFunctionManager::new(
        event_queue.clone(), Rc::downgrade(&modules),
    ));
    add!(GraphwarTargetManager);
    add!(GraphwarTeamManager);
    modules.borrow_mut().add_module(GraphwarLifeManager::new(&mut handler, event_queue.clone()));
    add!(GraphwarObstacleManager);
    add!(GraphwarTurnManager);
    add!(GraphwarEffectManager);
    add!(GraphwarModeManager);
    add!(GraphwarGraphicsManager);
    add!(GraphwarEntityEffectManager);
    add!(GraphwarComputerPlayerManager);
    add!(GraphwarNameManager);
    add!(GraphwarColorManager);
    add!(GraphwarRankManager);
    // 该探针只测分派器，隔离构造器发出的初始 GameStateInfo。
    handler.process_events();
    modules
}

/// 将观测限定在单次下行分派，沿用真实接收入口及模块表。
pub struct ModuleContainerRemoteHost {
    event_queue: Queue,
    modules: Registry,
    bot_name_index: Option<u64>,
    samples: Option<Vec<(f64, f64)>>,
    pub lookups: Vec<&'static str>,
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
            samples: None,
            lookups: Vec::new(),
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
    pub fn game_state_manager(&self) -> Rc<RefCell<crate::_scaffold::offline_match::GraphwarGameStateManager>> {
        GraphwarModuleContainer::get_module_wk(&self.modules).unwrap()
    }

    /// 对拍时指定名字随机字，实际建档默认调用随机数生成器。
    pub fn set_bot_name_index(&mut self, index: u64) {
        self.bot_name_index = Some(index);
    }

    /// 用指定点列验证裁剪。仅在下一次分派生效。
    pub fn supply_samples(&mut self, points: Vec<(f64, f64)>) {
        self.samples = Some(points);
    }

    pub fn dispatch_graphwar_event(&mut self, event: GraphwarEvent) {
        let trace = server_probe::Trace {
            name_word: self.bot_name_index,
            samples: self.samples.take(),
            output: self.diagnostic_output,
            ..Default::default()
        };
        let result = server_probe::observe(trace, || {
            GraphwarRemoteEventHandler::handle_server_remote_event(
                event,
                &self.event_queue,
                &self.modules,
            );
        });
        self.lookups = result.lookups;
        self.connection_removed_logs.extend(result.disconnects);
        self.unhandled_events.extend(result.unhandled);
    }
}

/// 装配分派所需的管理器（[`assemble_remote_modules`] 的 19 个 + [`crate::graphwar_ban_list::GraphwarBanList`]）。
pub fn assemble_server_remote_modules(event_queue: Queue) -> Rc<RefCell<GraphwarModuleContainer>> {
    let container = assemble_dispatch_modules(event_queue, true);
    container
        .borrow_mut()
        .add_module(crate::graphwar_ban_list::GraphwarBanList::new());
    container
}

/// C2S test room. Delivery goes through the server's normal codec and dispatcher.
pub struct ModuleContainerClientRemoteHost {
    event_queue: Queue,
    modules: Registry,
    /// 0x464de8 首次选色、关卡地形和首回合共用服务器线程上的随机流。
    level_rng: Rc<RefCell<crate::_scaffold::rng::ChaCha12>>,
    pub(crate) live_lifecycle: bool,
    pub reply_bytes: Vec<u8>,
    pub lookups: Vec<&'static str>,
    pub diagnostics: Vec<ClientRemoteLog>,
    /// Start eligibility at a unanimous chat skip.
    pub setup_and_start_results: Vec<bool>,
}

impl ModuleContainerClientRemoteHost {
    /// 绑定共享队列与模块容器。默认不自动响应换图投票。
    pub fn new(event_queue: Queue, modules: Registry) -> Self {
        Self {
            event_queue,
            modules,
            level_rng: Rc::new(RefCell::new(crate::_scaffold::rng::ChaCha12::from_seed(
                &[1u8; 32],
            ))),
            live_lifecycle: false,
            reply_bytes: Vec::new(),
            lookups: Vec::new(),
            diagnostics: Vec::new(),
            setup_and_start_results: Vec::new(),
        }
    }

    /// 构造默认共享事件队列 + 装配上行分派所需管理器的容器 + 对应的 [`Self`]。
    pub fn with_default_modules() -> (Rc<RefCell<GraphwarModuleContainer>>, Self) {
        let event_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let container = assemble_server_remote_modules(Rc::clone(&event_queue));
        let host = Self::new(event_queue, Rc::downgrade(&container));
        (container, host)
    }

    /// 开启聊天换图投票。正常开局请求始终经过真实状态管理器。
    pub fn with_live_server_modules() -> (Rc<RefCell<GraphwarModuleContainer>>, Self) {
        let (container, mut host) = Self::with_default_modules();
        host.live_lifecycle = true;
        (container, host)
    }

    /// 链式设置是否响应换图投票。
    pub fn with_live_lifecycle(mut self, enabled: bool) -> Self {
        self.live_lifecycle = enabled;
        self
    }

    /// 切换是否响应换图投票。
    pub fn set_live_lifecycle(&mut self, enabled: bool) {
        self.live_lifecycle = enabled;
    }

    /// 查询是否响应换图投票。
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
    pub fn game_state_manager(&self) -> Rc<RefCell<crate::_scaffold::offline_match::GraphwarGameStateManager>> {
        GraphwarModuleContainer::get_module_wk(&self.modules).unwrap()
    }

    pub fn dispatch_graphwar_event(&mut self, connection_id: u32, event: GraphwarEvent) {

        let scope = crate::_scaffold::server_scope::ServerScope::new(
            &self.event_queue,
            self.level_rng.clone(),
        );
        let (lookups, logs) = observe_requests(|| {
            scope.during(|| {
                GraphwarRemoteEventHandler::handle_client_remote_event(
                    connection_id,
                    event,
                    &mut self.reply_bytes,
                    &self.event_queue,
                    &self.modules,
                )
            })
        });
        self.lookups = lookups;
        self.diagnostics.extend(logs);
    }

    /// 服务端消费一条 `ChatMessage(entity_id, message)` 事件并驱动 `-skip` 计票。
    /// 若全员投票通过且启用 `live_lifecycle`，立即重新生成关卡并开局。
    pub fn handle_server_chat_message(
        &mut self,
        entity_id: u32,
        message: &str,
    ) -> SkipVote {
        let vote = self
            .game_state_manager()
            .borrow_mut()
            .register_skip_vote(entity_id, message);
        if vote == SkipVote::AllVoted && self.live_lifecycle {
            let manager = self.game_state_manager();
            let mut manager = manager.borrow_mut();
            self.setup_and_start_results.push(manager.can_start());
            let scope = crate::_scaffold::server_scope::ServerScope::new(
                &self.event_queue,
                self.level_rng.clone(),
            );
            scope.during(|| manager.setup_and_start_game());
        }
        vote
    }

    /// 在容器全部真实管理器上执行 [`crate::_scaffold::offline_match::GraphwarGameStateManager::start_game`]，
    /// 并按原版顺序向共享 `GraphwarEventQueue` 发布完整载荷事件流。
    pub fn execute_start_game(&mut self) {
        let scope = crate::_scaffold::server_scope::ServerScope::new(
            &self.event_queue,
            self.level_rng.clone(),
        );
        scope.during(|| self.game_state_manager().borrow_mut().start_game());
    }
}
