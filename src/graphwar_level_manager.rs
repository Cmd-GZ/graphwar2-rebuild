//! Campaign level metadata registry, per-level match setup routines, terrain acceptance
//! predicates, and `user://campaign.save` progress helpers.

use std::cell::RefCell;
use std::rc::Rc;

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_level_generator::{self, GraphwarLevelGenerator, Obstacle};
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_path_calculator::GraphwarPathCalculator;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::TurnManager;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_level_manager::*;

/// Total number of campaign levels (`level_0` through `level_20`).
pub const LEVEL_COUNT: usize = 21;

/// Highest zero-based campaign level index.
pub const MAX_LEVEL_INDEX: u32 = 20;

pub use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
pub use crate::graphwar_turn_manager::TurnMode;

/// Four-byte game mode configuration associated with a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    pub function: FunctionMode,
    pub turns: TurnMode,
    pub axis: AxisMode,
    /// Encoded time-mode discriminant (`5` = `TimerInf` across all 21 campaign levels).
    pub time_byte: u8,
}

/// Time-mode byte used by all 21 campaign levels (`TimeMode::TimerInf`).
pub const TIME_BYTE_ALL_LEVELS: u8 = 0x05;

/// Static UI metadata and mode configuration for a campaign level.
#[derive(Debug, Clone, Copy)]
pub struct LevelInfo {
    /// Zero-based level index.
    pub index: u8,
    /// Save-file and dispatch key (`"level_0"` .. `"level_20"`).
    pub key: &'static str,
    /// Display title (`"Level 0"` .. `"Level 20"`).
    pub title: &'static str,
    /// Level briefing description (preserving original spelling such as `"writting"` in Level 16).
    pub description: &'static str,
    /// Byte length of `description`.
    pub description_len: usize,
    pub modes: LevelModes,
}

const fn modes(function: FunctionMode, turns: TurnMode, axis: AxisMode) -> LevelModes {
    LevelModes {
        function,
        turns,
        axis,
        time_byte: TIME_BYTE_ALL_LEVELS,
    }
}

/// Static metadata for all 21 campaign levels ordered by index.
pub const LEVELS: [LevelInfo; LEVEL_COUNT] = [
    LevelInfo {
        index: 0,
        key: "level_0",
        title: "Level 0",
        description: "Write a function of x to hit the target.",
        description_len: 40,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 1,
        key: "level_1",
        title: "Level 1",
        description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.",
        description_len: 153,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 2,
        key: "level_2",
        title: "Level 2",
        description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.",
        description_len: 129,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 3,
        key: "level_3",
        title: "Level 3",
        description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.",
        description_len: 94,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 4,
        key: "level_4",
        title: "Level 4",
        description: "Try going around a plane with more obstacles.",
        description_len: 45,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 5,
        key: "level_5",
        title: "Level 5",
        description: "Play against an opponent that shoots back.",
        description_len: 42,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 6,
        key: "level_6",
        title: "Level 6",
        description: "You must hit these targets in a single shot to destroy them.",
        description_len: 60,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 7,
        key: "level_7",
        title: "Level 7",
        description: "Destroy your target in your first try.",
        description_len: 38,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 8,
        key: "level_8",
        title: "Level 8",
        description: "Hit all targets in a single shot to destroy them.",
        description_len: 49,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 9,
        key: "level_9",
        title: "Level 9",
        description: "Play against a smarter opponent.",
        description_len: 32,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 10,
        key: "level_10",
        title: "Level 10",
        description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.",
        description_len: 80,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 11,
        key: "level_11",
        title: "Level 11",
        description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.",
        description_len: 111,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 12,
        key: "level_12",
        title: "Level 12",
        description: "Most grid lines are gone. Try hitting a target.",
        description_len: 47,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 13,
        key: "level_13",
        title: "Level 13",
        description: "Destroy two targets in a single shot.",
        description_len: 37,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 14,
        key: "level_14",
        title: "Level 14",
        description: "Play against an opponent with almost no grids.",
        description_len: 46,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 15,
        key: "level_15",
        title: "Level 15",
        description: "The main axes are gone. The opponent is smarter than ever.",
        description_len: 58,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
    LevelInfo {
        index: 16,
        key: "level_16",
        title: "Level 16",
        description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.",
        description_len: 251,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 17,
        key: "level_17",
        title: "Level 17",
        description: "You must hit both targets in a single shot with a differential equation to destroy them.",
        description_len: 88,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 18,
        key: "level_18",
        title: "Level 18",
        description: "Fight an opponent with differential equations.",
        description_len: 46,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 19,
        key: "level_19",
        title: "Level 19",
        description: "Fight an opponent with differential equations with less grid lines.",
        description_len: 67,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 20,
        key: "level_20",
        title: "Level 20",
        description: "Fight an opponent with differential equations and no grid lines.",
        description_len: 64,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
];

/// Returns static UI metadata for campaign level `index`, or `None` if out of bounds.
pub fn level_info(index: usize) -> Option<&'static LevelInfo> {
    LEVELS.get(index)
}

/// Looks up static level metadata by exact key (`"level_0"` .. `"level_20"`).
pub fn level_by_key(key: &str) -> Option<&'static LevelInfo> {
    LEVELS.iter().find(|l| l.key == key)
}

/// Obstacle generation preset used when opening a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstaclePreset {
    /// Clears obstacles and leaves the plane empty.
    None,
    /// Places a single obstacle at `(0.0, 0.0)` with uniform radius in `[3.0, 8.0)`.
    CentreSingle,
    /// Scatters `max(trunc(N(0, 1) * 7.0 + 15.0), min_count)` random obstacles.
    Scatter { min_count: i32 },
}

/// Match setup parameters for a single campaign level.
#[derive(Debug, Clone, Copy)]
pub struct LevelSetup {
    /// Entry or inlined arm address of the level setup routine.
    pub start_fn: u32,
    /// Entry address of the obstacle-generation closure.
    pub preset_fn: u32,
    pub preset: ObstaclePreset,
    /// Entry address of the layout-acceptance predicate closure.
    pub second_fn: u32,
    /// Number of soldiers assigned to each team.
    pub soldiers: u32,
    /// Number of practice targets placed on Team 2.
    pub targets: u32,
    /// Bot difficulty (generation limit), or `None` for target-only levels.
    pub bot: Option<u32>,
    /// Turn limit before loss, or `None` for unlimited turns.
    pub turn_limit: Option<u32>,
    /// Whether surviving targets cause all targets to respawn at turn end.
    pub target_reset: bool,
}

/// Geometric and path-connectivity checks evaluated after each candidate entity placement.
struct CampaignLayout<'a> {
    humans: &'a [u32],
    #[cfg(test)]
    bots: &'a [u32],
    targets: &'a [u32],
}

impl CampaignLayout<'_> {
    /// Checks whether `source` reaches all `goals` in `paths`, returning `None` if `source` has no row.
    fn reaches(
        paths: &std::collections::HashMap<u32, Vec<u32>>,
        source: u32,
        goals: &[u32],
    ) -> Option<bool> {
        paths
            .get(&source)
            .map(|row| goals.iter().all(|target| row.contains(target)))
    }

    /// Steps along the normalized segment from `p` toward `target` in increments of `0.05` (up to
    /// 1000 samples, stopping once `p.x > target.x`) to test whether any obstacle blocks the line of sight.
    fn blocked(
        mut p: [f64; 2],
        target: [f64; 2],
        mut is_obstacle: impl FnMut([f64; 2]) -> bool,
        stop_on_hit: bool,
    ) -> bool {
        let dx = target[0] - p[0];
        let dy = target[1] - p[1];
        let squared = dy * dy + dx * dx;
        let step = |d: f64| {
            let component = if squared == 0.0 {
                d
            } else {
                d / squared.sqrt()
            };
            component * 0.05
        };
        let delta = [step(dx), step(dy)];
        let mut hit = false;
        for _ in 0..1000 {
            p[0] += delta[0];
            p[1] += delta[1];
            hit |= is_obstacle(p);
            if (stop_on_hit && hit) || p[0] > target[0] {
                break;
            }
        }
        hit
    }

    fn slope(&self, mut position: impl FnMut(u32) -> [f64; 2]) -> bool {
        let b = position(self.targets[0]);
        let a = position(self.humans[0]);
        let slope = ((b[1] - a[1]) / (b[0] - a[0])).abs();
        0.1 < slope && slope < 2.0
    }

    fn barrier<P>(
        &self,
        rule: Barrier,
        mut position: impl FnMut(u32) -> [f64; 2],
        is_obstacle: impl FnMut([f64; 2]) -> bool,
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        let shooter = self.humans[0];
        let b = position(self.targets[0]);
        let a = position(shooter);
        if let Barrier::HitOnly = rule {
            return Self::blocked(a, b, is_obstacle, true);
        }
        let blocked = Self::blocked(a, b, is_obstacle, false);
        let reached = paths()(shooter, &self.targets[..1]) == Some(true);
        let separated = match rule {
            Barrier::Beyond(dx) => a[0] < -dx && b[0] > dx,
            _ => true,
        };
        blocked && reached && separated
    }

    fn connected<P>(
        &self,
        leftmost: bool,
        mut position: impl FnMut(u32) -> [f64; 2],
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        let shooter = self.humans[0];
        let x = position(shooter)[0];
        let mut reaches = paths();
        let from_shooter = reaches(shooter, self.targets) != Some(false);
        let from_target = if leftmost {
            // Strict comparison preserves the first-seen target when x-coordinates tie.
            let mut first = self.targets[0];
            let mut left = position(first)[0];
            for &target in &self.targets[1..] {
                let tx = position(target)[0];
                if left > tx {
                    first = target;
                    left = tx;
                }
            }
            reaches(first, self.targets) != Some(false)
        } else {
            reaches(self.targets[0], self.targets) == Some(true)
        };
        x < -10.0 && from_shooter && from_target
    }

    fn versus(
        humans: &[u32],
        mut opponents: impl FnMut() -> Vec<u32>,
        mut reaches: impl FnMut(u32, &[u32]) -> Option<bool>,
    ) -> bool {
        let mut ok = true;
        for &source in humans {
            for target in &opponents() {
                if reaches(source, std::slice::from_ref(target)) == Some(false) {
                    ok = false;
                    break;
                }
            }
        }
        ok
    }

    #[cfg(test)]
    fn accepts<P>(
        &self,
        level: usize,
        position: impl FnMut(u32) -> [f64; 2],
        is_obstacle: impl FnMut([f64; 2]) -> bool,
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        match level {
            0 | 1 | 16 => self.slope(position),
            2 => self.barrier(Barrier::Reachable, position, is_obstacle, paths),
            3 => true,
            4 => self.barrier(Barrier::Beyond(15.0), position, is_obstacle, paths),
            7 => self.barrier(Barrier::Beyond(10.0), position, is_obstacle, paths),
            12 => self.barrier(Barrier::HitOnly, position, is_obstacle, paths),
            6 | 17 => self.connected(true, position, paths),
            8 | 10 | 13 => self.connected(false, position, paths),
            5 | 9 | 11 | 14 | 15 | 18 | 19 | 20 => Self::versus(self.humans, || self.bots.to_vec(), paths()),
            _ => unreachable!("invalid campaign index"),
        }
    }
}

enum Barrier {
    HitOnly,
    Reachable,
    Beyond(f64),
}

type Modules = Rc<RefCell<GraphwarModuleContainer>>;

fn obstacles(modules: &Modules) -> Rc<RefCell<GraphwarObstacleManager>> {
    modules.borrow().get_module().expect("campaign obstacles")
}

fn center_obstacle(modules: &Modules, next: &mut dyn FnMut() -> u64) {
    let handle = obstacles(modules);
    let obstacles = handle.borrow();
    obstacles.clear_obstacles();
    obstacles.add_obstacle([0.0, 0.0], graphwar_level_generator::center_radius(next));
}

fn path_lookup(modules: &Modules) -> impl Fn(u32, &[u32]) -> Option<bool> {
    let paths = GraphwarPathCalculator::calculate_paths(&Rc::downgrade(modules));
    move |id, goals| CampaignLayout::reaches(&paths, id, goals)
}

/// Snapshot of entity IDs and plane positions read on each layout-acceptance attempt.
struct TargetAttempt<'a> {
    shooter: u32,
    targets: Vec<u32>,
    positions: &'a RefCell<GraphwarPlanePosManager>,
}

impl<'a> TargetAttempt<'a> {
    fn read(
        targets: &RefCell<GraphwarTargetManager>,
        soldiers: &RefCell<SoldierTable>,
        positions: &'a RefCell<GraphwarPlanePosManager>,
    ) -> Self {
        Self {
            targets: targets.borrow().get_all_targets().copied().collect(),
            shooter: soldiers.borrow().get_all_soldiers().copied().next().expect("campaign soldier"),
            positions,
        }
    }

    fn layout(&self) -> CampaignLayout<'_> {
        CampaignLayout {
            humans: std::slice::from_ref(&self.shooter),
            #[cfg(test)]
            bots: &[],
            targets: &self.targets,
        }
    }

    fn position(&self, id: u32) -> [f64; 2] {
        let p = self.positions.borrow().get_position(id).expect("placed entity");
        [p.pos_x, p.pos_y]
    }

    fn slope(&self) -> bool {
        self.layout().slope(|id| self.position(id))
    }

    fn barrier(&self, modules: &Modules, rule: Barrier) -> bool {
        let obstacles = obstacles(modules);
        self.layout().barrier(
            rule,
            |id| self.position(id),
            |p| obstacles.borrow().is_obstacle(p),
            || path_lookup(modules),
        )
    }

    fn connected(&self, modules: &Modules, leftmost: bool) -> bool {
        self.layout().connected(leftmost, |id| self.position(id), || path_lookup(modules))
    }
}

fn versus(
    soldiers: &RefCell<SoldierTable>,
    modules: &Modules,
    human: u32,
    bot: u32,
) -> bool {
    let soldiers = soldiers.borrow();
    let paths = path_lookup(modules);
    let humans = soldiers.get_soldiers_from_owner(human);
    CampaignLayout::versus(&humans, || soldiers.get_soldiers_from_owner(bot), paths)
}

/// Server room context shared across the 21 `setup_level_N` campaign openers.
struct CampaignSetup<'a> {
    connection_id: u32,
    modules: &'a Rc<RefCell<GraphwarModuleContainer>>,
    queue: &'a Rc<RefCell<GraphwarEventQueue>>,
    handler: &'a mut GraphwarEventHandler,
}

impl CampaignSetup<'_> {
    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules
            .borrow()
            .get_module()
            .expect("campaign manager")
    }

    /// Configures the human player's room title, Team 1 assignment, and soldier count, flushing events after each step.
    fn prepare_player(&mut self, index: usize) -> Option<u32> {
        let player = *self
            .module::<GraphwarPlayerManager>()
            .borrow()
            .get_players_from_connection(self.connection_id)
            .first()?;
        let gsm = self.module::<GraphwarGameStateManager>();
        gsm.borrow_mut().set_name(LEVELS[index].title.to_owned());
        self.handler.process_events();
        self.module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(player, GraphwarTeam::Team1);
        self.handler.process_events();
        gsm.borrow_mut()
            .set_player_num_soldiers(player, SETUPS[index].soldiers);
        self.handler.process_events();
        Some(player)
    }

    fn add_targets(&mut self, count: u32) {
        let gsm = self.module::<GraphwarGameStateManager>();
        for _ in 0..count {
            gsm.borrow_mut().add_target(GraphwarTeam::Team2);
        }
        self.handler.process_events();
    }

    /// Creates a computer player on Team 2, emits `BotAdded`, and assigns its soldier count.
    fn add_bot(&mut self, config: LevelSetup) -> Option<u32> {
        let gsm = self.module::<GraphwarGameStateManager>();
        let teams = self.module::<GraphwarTeamManager>();
        let bot = gsm.borrow_mut().request_new_player(self.connection_id)?;
        self.handler.process_events();
        teams.borrow_mut().add_to_team(bot, GraphwarTeam::Team2);
        self.handler.process_events();
        self.queue.borrow_mut().add_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
            connection_id: self.connection_id,
            player_id: bot,
            level: config.bot.expect("bot level"),
        }));
        self.handler.process_events();
        gsm.borrow_mut()
            .set_player_num_soldiers(bot, config.soldiers);
        self.handler.process_events();
        Some(bot)
    }

    fn modes(&self) -> Rc<RefCell<GraphwarModeManager>> {
        self.module()
    }

    fn target_tables(&self) -> (
        Rc<RefCell<GraphwarTargetManager>>,
        Rc<RefCell<SoldierTable>>,
        Rc<RefCell<GraphwarPlanePosManager>>,
    ) {
        (self.module(), self.module(), self.module())
    }

    fn generate_and_start(
        &mut self,
        terrain: impl FnMut(&mut dyn FnMut() -> u64),
        accept: impl FnMut() -> bool,
    ) {
        let generator = GraphwarLevelGenerator {
            container: Rc::downgrade(self.modules),
            event_queue: self.queue.clone(),
        };
        let stream = crate::_scaffold::server_scope::generator(self.queue);
        generator.generate_level_custom(
            &mut || stream.borrow_mut().next_u64(),
            Box::new(terrain),
            Box::new(accept),
        );
        self.module::<GraphwarGameStateManager>().borrow_mut().start_game();
    }
}

/// Campaign level metadata table and match-setup dispatcher.
pub struct GraphwarLevelManager {
    levels: std::collections::HashMap<String, LevelData>,
}

impl GraphwarLevelManager {
    /// Dispatches a `"level_0"` .. `"level_20"` command to the corresponding campaign level setup routine.
    pub fn setup_level(
        name: &str,
        connection_id: u32,
        modules: &Rc<RefCell<GraphwarModuleContainer>>,
        queue: &Rc<RefCell<GraphwarEventQueue>>,
        handler: &mut GraphwarEventHandler,
    ) -> bool {
        let mut room = CampaignSetup {
            connection_id,
            modules,
            queue,
            handler,
        };
        match name {
            "level_0" => Self::setup_level_0(&mut room),
            "level_1" => Self::setup_level_1(&mut room),
            "level_2" => Self::setup_level_2(&mut room),
            "level_3" => Self::setup_level_3(&mut room),
            "level_4" => Self::setup_level_4(&mut room),
            "level_5" => Self::setup_level_5(&mut room),
            "level_6" => Self::setup_level_6(&mut room),
            "level_7" => Self::setup_level_7(&mut room),
            "level_8" => Self::setup_level_8(&mut room),
            "level_9" => Self::setup_level_9(&mut room),
            "level_10" => Self::setup_level_10(&mut room),
            "level_11" => Self::setup_level_11(&mut room),
            "level_12" => Self::setup_level_12(&mut room),
            "level_13" => Self::setup_level_13(&mut room),
            "level_14" => Self::setup_level_14(&mut room),
            "level_15" => Self::setup_level_15(&mut room),
            "level_16" => Self::setup_level_16(&mut room),
            "level_17" => Self::setup_level_17(&mut room),
            "level_18" => Self::setup_level_18(&mut room),
            "level_19" => Self::setup_level_19(&mut room),
            "level_20" => Self::setup_level_20(&mut room),
            _ => None,
        }
        .is_some()
    }

    /// Sets up Campaign Level 0 (1 soldier, 1 target, no obstacles, bounded target slope).
    fn setup_level_0(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(0)?;
        room.add_targets(Self::LEVEL_0.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_0: LevelSetup = LevelSetup {
        start_fn: 0x499957,
        preset_fn: 0x49e570,
        preset: ObstaclePreset::None,
        second_fn: 0x49e650,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 1 (1 soldier, 1 target, 5 turns, no obstacles, bounded target slope).
    fn setup_level_1(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(1)?;
        room.add_targets(Self::LEVEL_1.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_1.turn_limit);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_1: LevelSetup = LevelSetup {
        start_fn: 0x49a3f2,
        preset_fn: 0x49eab0,
        preset: ObstaclePreset::None,
        second_fn: 0x49e880,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

    /// Sets up Campaign Level 2 (1 soldier, 1 target, 5 turns, center obstacle blocking direct line).
    fn setup_level_2(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(2)?;
        room.add_targets(Self::LEVEL_2.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_2.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Reachable)
            },
        );
        Some(())
    }

    pub const LEVEL_2: LevelSetup = LevelSetup {
        start_fn: 0x49af3c,
        preset_fn: 0x49f1c0,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x49eb90,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

    /// Sets up Campaign Level 3 (2 soldiers, 3 targets, 10 turns, center obstacle, unconditional layout).
    fn setup_level_3(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        room.prepare_player(3)?;
        room.add_targets(Self::LEVEL_3.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_3.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || true,
        );
        Some(())
    }

    pub const LEVEL_3: LevelSetup = LevelSetup {
        start_fn: 0x49bb63,
        preset_fn: 0x49f370,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x49f360,
        soldiers: 2,
        targets: 3,
        bot: None,
        turn_limit: Some(10),
        target_reset: false,
    };

    /// Sets up Campaign Level 4 (1 soldier, 1 target, 10 turns, scattered obstacles `min_count = 15`).
    fn setup_level_4(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(4)?;
        room.add_targets(Self::LEVEL_4.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_4.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(15.0))
            },
        );
        Some(())
    }

    pub const LEVEL_4: LevelSetup = LevelSetup {
        start_fn: 0x49f510,
        preset_fn: 0x49fe80,
        preset: ObstaclePreset::Scatter { min_count: 15 },
        second_fn: 0x49fea0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(10),
        target_reset: false,
    };

    /// Sets up Campaign Level 5 (2 soldiers vs. difficulty-3 bot, scattered obstacles `min_count = 5`).
    fn setup_level_5(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(5)?;
        let bot = room.add_bot(Self::LEVEL_5)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_5: LevelSetup = LevelSetup {
        start_fn: 0x4a04d0,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a0db0,
        soldiers: 2,
        targets: 0,
        bot: Some(3),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 6 (1 soldier, 2 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_6(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(6)?;
        room.add_targets(Self::LEVEL_6.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_6.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, true),
        );
        Some(())
    }

    pub const LEVEL_6: LevelSetup = LevelSetup {
        start_fn: 0x4a1310,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a1cd0,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

    /// Sets up Campaign Level 7 (1 soldier, 1 target, 1 turn, scattered obstacles `min_count = 6`).
    fn setup_level_7(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(7)?;
        room.add_targets(Self::LEVEL_7.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_7.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 6, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(10.0))
            },
        );
        Some(())
    }

    pub const LEVEL_7: LevelSetup = LevelSetup {
        start_fn: 0x4a2430,
        preset_fn: 0x4a2da0,
        preset: ObstaclePreset::Scatter { min_count: 6 },
        second_fn: 0x4a2dc0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(1),
        target_reset: false,
    };

    /// Sets up Campaign Level 8 (1 soldier, 3 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_8(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(8)?;
        room.add_targets(Self::LEVEL_8.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_8.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_8: LevelSetup = LevelSetup {
        start_fn: 0x4a33f0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a3df0,
        soldiers: 1,
        targets: 3,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

    /// Sets up Campaign Level 9 (3 soldiers vs. difficulty-25 bot, scattered obstacles `min_count = 5`).
    fn setup_level_9(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(9)?;
        let bot = room.add_bot(Self::LEVEL_9)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_9: LevelSetup = LevelSetup {
        start_fn: 0x4a43a0,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a4c80,
        soldiers: 3,
        targets: 0,
        bot: Some(25),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 10 (1 soldier, 2 all-in-one-shot targets, 6 turns, `EveryFive` grid).
    fn setup_level_10(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(10)?;
        room.add_targets(Self::LEVEL_10.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[10].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_10.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_10: LevelSetup = LevelSetup {
        start_fn: 0x499e1e,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a5390,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

    /// Sets up Campaign Level 11 (3 soldiers vs. difficulty-50 bot, `SimultaneousTurns`, `EveryFive` grid).
    fn setup_level_11(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(11)?;
        let bot = room.add_bot(Self::LEVEL_11)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[11].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[11].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_11: LevelSetup = LevelSetup {
        start_fn: 0x49a924,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a5940,
        soldiers: 3,
        targets: 0,
        bot: Some(50),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 12 (1 soldier, 1 target, 5 turns, center obstacle, `OnlyMain` axes).
    fn setup_level_12(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(12)?;
        room.add_targets(Self::LEVEL_12.targets);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[12].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_12.turn_limit);
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::HitOnly)
            },
        );
        Some(())
    }

    pub const LEVEL_12: LevelSetup = LevelSetup {
        start_fn: 0x49b472,
        preset_fn: 0x4a5e80,
        preset: ObstaclePreset::CentreSingle,
        second_fn: 0x4a6020,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        target_reset: false,
    };

    /// Sets up Campaign Level 13 (1 soldier, 2 all-in-one-shot targets, 5 turns, `OnlyMain` axes).
    fn setup_level_13(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(13)?;
        room.add_targets(Self::LEVEL_13.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[13].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_13.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, false),
        );
        Some(())
    }

    pub const LEVEL_13: LevelSetup = LevelSetup {
        start_fn: 0x49bf41,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a63d0,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(5),
        target_reset: true,
    };

    /// Sets up Campaign Level 14 (4 soldiers vs. difficulty-100 bot, `SimultaneousTurns`, `OnlyMain` axes).
    fn setup_level_14(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(14)?;
        let bot = room.add_bot(Self::LEVEL_14)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[14].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[14].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_14: LevelSetup = LevelSetup {
        start_fn: 0x4a6980,
        preset_fn: 0x4a12f0,
        preset: ObstaclePreset::Scatter { min_count: 5 },
        second_fn: 0x4a73b0,
        soldiers: 4,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 15 (5 soldiers vs. difficulty-250 bot, `NoAxis`).
    fn setup_level_15(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(15)?;
        let bot = room.add_bot(Self::LEVEL_15)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[15].modes.axis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(LEVELS[15].modes.turns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_15: LevelSetup = LevelSetup {
        start_fn: 0x4a78f0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a8320,
        soldiers: 5,
        targets: 0,
        bot: Some(250),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 16 (1 soldier, 1 target, `DiffEqFunction`, no obstacles, bounded target slope).
    fn setup_level_16(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(16)?;
        room.add_targets(Self::LEVEL_16.targets);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[16].modes.function);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    pub const LEVEL_16: LevelSetup = LevelSetup {
        start_fn: 0x4a8860,
        preset_fn: 0x4a93e0,
        preset: ObstaclePreset::None,
        second_fn: 0x4a91b0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 17 (1 soldier, 2 all-in-one-shot targets, 6 turns, `DiffEqFunction`).
    fn setup_level_17(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(17)?;
        room.add_targets(Self::LEVEL_17.targets);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[17].modes.function);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Self::LEVEL_17.turn_limit);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || TargetAttempt::read(&targets, &soldiers, &positions).connected(modules, true),
        );
        Some(())
    }

    pub const LEVEL_17: LevelSetup = LevelSetup {
        start_fn: 0x4a94c0,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4a9f00,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        target_reset: true,
    };

    /// Sets up Campaign Level 18 (3 soldiers vs. difficulty-100 bot, `DiffEqFunction`).
    fn setup_level_18(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(18)?;
        let bot = room.add_bot(Self::LEVEL_18)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[18].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_18: LevelSetup = LevelSetup {
        start_fn: 0x4aa640,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4aafc0,
        soldiers: 3,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 19 (4 soldiers vs. difficulty-100 bot, `DiffEqFunction`, `OnlyMain` axes).
    fn setup_level_19(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(19)?;
        let bot = room.add_bot(Self::LEVEL_19)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[19].modes.axis);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[19].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_19: LevelSetup = LevelSetup {
        start_fn: 0x4ab500,
        preset_fn: 0x4a2410,
        preset: ObstaclePreset::Scatter { min_count: 10 },
        second_fn: 0x4abf00,
        soldiers: 4,
        targets: 0,
        bot: Some(100),
        turn_limit: None,
        target_reset: false,
    };

    /// Sets up Campaign Level 20 (5 soldiers vs. difficulty-250 bot, `DiffEqFunction`, `NoAxis`, `min_count = 15`).
    fn setup_level_20(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(20)?;
        let bot = room.add_bot(Self::LEVEL_20)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_axis_mode(LEVELS[20].modes.axis);
        room.modes()
            .borrow_mut()
            .set_function_mode(LEVELS[20].modes.function);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    pub const LEVEL_20: LevelSetup = LevelSetup {
        start_fn: 0x4ac440,
        preset_fn: 0x49fe80,
        preset: ObstaclePreset::Scatter { min_count: 15 },
        second_fn: 0x4ace40,
        soldiers: 5,
        targets: 0,
        bot: Some(250),
        turn_limit: None,
        target_reset: false,
    };

    /// Resolves an exact campaign level key (`"level_0"` .. `"level_20"`) into `(index, LevelSetup)`.
    pub fn setup_level_by_name(level_name: &str) -> Option<(usize, LevelSetup)> {
        let info = level_by_key(level_name)?;
        let index = info.index as usize;
        Some((index, SETUPS[index]))
    }

    /// Returns the combined UI mode configuration and match setup parameters for level `index`.
    pub fn runtime_config(index: usize) -> Option<CampaignLevelRuntimeConfig> {
        let info = level_info(index)?;
        let setup = SETUPS[index];
        let bot_soldiers = if setup.bot.is_some() { setup.soldiers } else { 0 };
        Some(CampaignLevelRuntimeConfig {
            index,
            key: info.key,
            title: info.title,
            preset: setup.preset,
            human_soldiers: setup.soldiers,
            bot_soldiers,
            targets: setup.targets,
            bot_difficulty: setup.bot,
            turn_limit: setup.turn_limit,
            target_reset: setup.target_reset,
            modes: info.modes,
        })
    }

    /// Returns the combined runtime configuration for an exact level key (`"level_0"` .. `"level_20"`).
    pub fn runtime_config_by_name(level_name: &str) -> Option<CampaignLevelRuntimeConfig> {
        let info = level_by_key(level_name)?;
        Self::runtime_config(info.index as usize)
    }
}

/// Combined static UI modes and match setup parameters for a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignLevelRuntimeConfig {
    pub index: usize,
    pub key: &'static str,
    pub title: &'static str,
    pub preset: ObstaclePreset,
    pub human_soldiers: u32,
    pub bot_soldiers: u32,
    pub targets: u32,
    pub bot_difficulty: Option<u32>,
    pub turn_limit: Option<u32>,
    pub target_reset: bool,
    pub modes: LevelModes,
}

/// Static match-setup table for all 21 campaign levels.
pub const SETUPS: [LevelSetup; LEVEL_COUNT] = [
    GraphwarLevelManager::LEVEL_0,
    GraphwarLevelManager::LEVEL_1,
    GraphwarLevelManager::LEVEL_2,
    GraphwarLevelManager::LEVEL_3,
    GraphwarLevelManager::LEVEL_4,
    GraphwarLevelManager::LEVEL_5,
    GraphwarLevelManager::LEVEL_6,
    GraphwarLevelManager::LEVEL_7,
    GraphwarLevelManager::LEVEL_8,
    GraphwarLevelManager::LEVEL_9,
    GraphwarLevelManager::LEVEL_10,
    GraphwarLevelManager::LEVEL_11,
    GraphwarLevelManager::LEVEL_12,
    GraphwarLevelManager::LEVEL_13,
    GraphwarLevelManager::LEVEL_14,
    GraphwarLevelManager::LEVEL_15,
    GraphwarLevelManager::LEVEL_16,
    GraphwarLevelManager::LEVEL_17,
    GraphwarLevelManager::LEVEL_18,
    GraphwarLevelManager::LEVEL_19,
    GraphwarLevelManager::LEVEL_20,
];

/// Returns the static match-setup parameters for campaign level `index`.
pub fn level_setup(index: usize) -> Option<&'static LevelSetup> {
    SETUPS.get(index)
}

/// Generates obstacle placements according to level `index`'s [`ObstaclePreset`].
///
/// Callers are responsible for resetting the obstacle raster mask beforehand.
pub fn generate_obstacles(index: usize, next: &mut dyn FnMut() -> u64) -> Option<Vec<Obstacle>> {
    let setup = level_setup(index)?;
    Some(match setup.preset {
        ObstaclePreset::None => Vec::new(),
        ObstaclePreset::CentreSingle => graphwar_level_generator::generate_center(next),
        ObstaclePreset::Scatter { min_count } => graphwar_level_generator::generate(next, min_count),
    })
}

/// Godot virtual file path storing the player's highest unlocked campaign level.
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// Parses the trailing decimal `u32` after the last `'_'` in `text` without trimming whitespace.
pub fn parse_level_key(text: &str) -> Option<u32> {
    text.rsplit('_').next()?.parse::<u32>().ok()
}

/// Decodes `campaign.save` contents into the unlocked zero-based level index, defaulting to `0` on missing or invalid text.
pub fn decode_save(content: Option<&str>) -> u32 {
    content.and_then(parse_level_key).unwrap_or(0)
}

/// Encodes a zero-based campaign level index as `"level_{level}"` without a trailing newline.
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

/// Decision for whether `campaign.save` should be overwritten.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveAction {
    Write,
    Skip,
}

/// Determines whether `new_text` should overwrite `existing` in `campaign.save`.
///
/// Writes occur monotonically (`new > old`), or whenever `existing` is missing or unparseable;
/// an invalid `new_text` never overwrites a valid `existing` value.
pub fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction {
    let new = parse_level_key(new_text);
    let old = existing.and_then(parse_level_key);
    let skip = match (new, old) {
        (Some(n), Some(o)) => n <= o,
        (None, Some(_)) => true,
        (_, None) => false,
    };
    if skip {
        SaveAction::Skip
    } else {
        SaveAction::Write
    }
}

/// Returns `Some("level_{level}")` when saving `level` advances beyond `existing`, or `None` if skipped.
pub fn save_level(existing: Option<&str>, level: u32) -> Option<String> {
    let text = encode_save(level);
    match save_action(existing, &text) {
        SaveAction::Write => Some(text),
        SaveAction::Skip => None,
    }
}

/// Computes the campaign button unlock cutoff (`min(new_level + 1, MAX_LEVEL_INDEX)`) passed after saving.
pub fn refresh_index(new_level: u32) -> u32 {
    new_level.saturating_add(1).min(MAX_LEVEL_INDEX)
}

/// Returns `true` if zero-based `level` is unlocked when the saved progress index is `saved`.
pub fn is_unlocked(saved: u32, level: usize) -> bool {
    level as u32 <= saved
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_manager.rs"]
mod tests;

/// Byte size of [`LevelData`] in 64-bit builds.
pub const LEVEL_DATA_SIZE: usize = 0x40;

/// Campaign preview popup entry stored inside [`GraphwarLevelManager`].
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelData {
    pub title: String,
    pub description: String,
    pub turn_limit: Option<u32>,
    pub modes: crate::graphwar_campaign_control::LevelModes,
}

impl GraphwarLevelManager {
    /// Populates the 21-entry level preview map from [`crate::graphwar_campaign_control::LEVEL_INFO`].
    pub fn new() -> Self {
        let mut levels = std::collections::HashMap::new();
        for level in &crate::graphwar_campaign_control::LEVEL_INFO {
            levels.insert(
                level.key.to_owned(),
                LevelData {
                    title: level.title.to_owned(),
                    description: level.description.to_owned(),
                    turn_limit: level.popup_turn_limit(),
                    modes: level.modes,
                },
            );
        }
        Self { levels }
    }

    /// Looks up preview popup metadata by level key (`"level_0"` .. `"level_20"`).
    pub fn get_level_data(&self, key: &str) -> Option<&LevelData> {
        let key = key.to_owned();
        self.levels.get(&key)
    }
}
