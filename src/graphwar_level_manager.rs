//! Campaign level preview metadata table, per-level match setup routines, and terrain acceptance
//! predicates (`GraphwarLevelManager`).

use std::cell::{Ref, RefCell};
use std::rc::Rc;

use crate::graphwar_campaign_control::LEVEL_INFO;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_level_generator::{self, GraphwarLevelGenerator};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_path_calculator::GraphwarPathCalculator;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::{TurnManager, TurnMode};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_level_manager::*;

/// Total number of campaign levels (`level_0` through `level_20`).
pub const LEVEL_COUNT: usize = 21;

/// Highest zero-based campaign level index.
pub const MAX_LEVEL_INDEX: u32 = 20;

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
            5 | 9 | 11 | 14 | 15 | 18 | 19 | 20 => {
                Self::versus(self.humans, || self.bots.to_vec(), paths())
            }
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

/// Manager borrows held for one layout check, in release order.
struct TargetAttempt<'a> {
    positions: Ref<'a, GraphwarPlanePosManager>,
    soldiers: Ref<'a, SoldierTable>,
    targets: Ref<'a, GraphwarTargetManager>,
}

impl<'a> TargetAttempt<'a> {
    fn read(
        targets: &'a RefCell<GraphwarTargetManager>,
        soldiers: &'a RefCell<SoldierTable>,
        positions: &'a RefCell<GraphwarPlanePosManager>,
    ) -> Self {
        Self {
            targets: targets.borrow(),
            soldiers: soldiers.borrow(),
            positions: positions.borrow(),
        }
    }

    fn layout<'b>(&'b self, targets: &'b [u32]) -> CampaignLayout<'b> {
        let shooter = self.soldiers.get_all_soldiers().next().expect("campaign soldier");
        CampaignLayout {
            humans: std::slice::from_ref(shooter),
            #[cfg(test)]
            bots: &[],
            targets,
        }
    }

    fn single(&self) -> CampaignLayout<'_> {
        let target = self.targets.get_all_targets().next().expect("campaign target");
        self.layout(std::slice::from_ref(target))
    }

    fn position(&self, id: u32) -> [f64; 2] {
        let p = self.positions.get_position(id).expect("placed entity");
        [p.pos_x, p.pos_y]
    }

    fn slope(&self) -> bool {
        self.single().slope(|id| self.position(id))
    }

    fn barrier(&self, modules: &Modules, rule: Barrier) -> bool {
        let obstacles = obstacles(modules);
        self.single().barrier(
            rule,
            |id| self.position(id),
            |p| obstacles.borrow().is_obstacle(p),
            || path_lookup(modules),
        )
    }

    fn connected(&self, modules: &Modules, targets: &[u32], leftmost: bool) -> bool {
        self.layout(targets)
            .connected(leftmost, |id| self.position(id), || path_lookup(modules))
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
        let info = &LEVEL_INFO[index];
        let player = *self
            .module::<GraphwarPlayerManager>()
            .borrow()
            .get_players_from_connection(self.connection_id)
            .first()?;
        let gsm = self.module::<GraphwarGameStateManager>();
        gsm.borrow_mut().set_name(info.title.to_owned());
        self.handler.process_events();
        self.module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(player, GraphwarTeam::Team1);
        self.handler.process_events();
        gsm.borrow_mut()
            .set_player_num_soldiers(player, info.soldiers);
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
    fn add_bot(&mut self, level: u32, soldiers: u32) -> Option<u32> {
        let gsm = self.module::<GraphwarGameStateManager>();
        let teams = self.module::<GraphwarTeamManager>();
        let bot = gsm.borrow_mut().request_new_player(self.connection_id)?;
        self.handler.process_events();
        teams.borrow_mut().add_to_team(bot, GraphwarTeam::Team2);
        self.handler.process_events();
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
                connection_id: self.connection_id,
                player_id: bot,
                level,
            }));
        self.handler.process_events();
        gsm.borrow_mut().set_player_num_soldiers(bot, soldiers);
        self.handler.process_events();
        Some(bot)
    }

    fn modes(&self) -> Rc<RefCell<GraphwarModeManager>> {
        self.module()
    }

    fn target_tables(
        &self,
    ) -> (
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
        #[cfg(not(feature = "player-build"))]
        let stream = crate::_scaffold::server_scope::generator(self.queue);
        generator.generate_level_custom(
            &mut || {
                #[cfg(not(feature = "player-build"))]
                if let Some(rng) = &stream {
                    return rng.borrow_mut().next_u64();
                }
                rand::random()
            },
            Box::new(terrain),
            Box::new(accept),
        );
        self.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .start_game();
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
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    /// Sets up Campaign Level 1 (1 soldier, 1 target, 5 turns, no obstacles, bounded target slope).
    fn setup_level_1(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(1)?;
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(5));
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    /// Sets up Campaign Level 2 (1 soldier, 1 target, 5 turns, center obstacle blocking direct line).
    fn setup_level_2(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(2)?;
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(5));
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Reachable)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 3 (2 soldiers, 3 targets, 10 turns, center obstacle, unconditional layout).
    fn setup_level_3(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        room.prepare_player(3)?;
        room.add_targets(3);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(10));
        room.generate_and_start(|next| center_obstacle(modules, next), || true);
        Some(())
    }

    /// Sets up Campaign Level 4 (1 soldier, 1 target, 10 turns, scattered obstacles `min_count = 15`).
    fn setup_level_4(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(4)?;
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(10));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(15.0))
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 5 (2 soldiers vs. difficulty-3 bot, scattered obstacles `min_count = 5`).
    fn setup_level_5(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(5)?;
        let bot = room.add_bot(3, 2)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 6 (1 soldier, 2 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_6(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(6)?;
        room.add_targets(2);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(6));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || {
                let attempt = TargetAttempt::read(&targets, &soldiers, &positions);
                let ids: Vec<_> = attempt.targets.get_all_targets().map(|target| *target).collect();
                attempt.connected(modules, &ids, true)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 7 (1 soldier, 1 target, 1 turn, scattered obstacles `min_count = 6`).
    fn setup_level_7(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(7)?;
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(1));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 6, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::Beyond(10.0))
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 8 (1 soldier, 3 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_8(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(8)?;
        room.add_targets(3);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(6));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || {
                let attempt = TargetAttempt::read(&targets, &soldiers, &positions);
                let ids: Vec<_> = attempt.targets.get_all_targets().map(|target| *target).collect();
                attempt.connected(modules, &ids, false)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 9 (3 soldiers vs. difficulty-25 bot, scattered obstacles `min_count = 5`).
    fn setup_level_9(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(9)?;
        let bot = room.add_bot(25, 3)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 10 (1 soldier, 2 all-in-one-shot targets, 6 turns, `EveryFive` grid).
    fn setup_level_10(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(10)?;
        room.add_targets(2);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::EveryFive);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(6));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || {
                let attempt = TargetAttempt::read(&targets, &soldiers, &positions);
                let ids: Vec<_> = attempt.targets.get_all_targets().map(|target| *target).collect();
                attempt.connected(modules, &ids, false)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 11 (3 soldiers vs. difficulty-50 bot, `SimultaneousTurns`, `EveryFive` grid).
    fn setup_level_11(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(11)?;
        let bot = room.add_bot(50, 3)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::EveryFive);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 12 (1 soldier, 1 target, 5 turns, center obstacle, `OnlyMain` axes).
    fn setup_level_12(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(12)?;
        room.add_targets(1);
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::OnlyMain);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(5));
        room.generate_and_start(
            |next| center_obstacle(modules, next),
            || {
                TargetAttempt::read(&targets, &soldiers, &positions)
                    .barrier(modules, Barrier::HitOnly)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 13 (1 soldier, 2 all-in-one-shot targets, 5 turns, `OnlyMain` axes).
    fn setup_level_13(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(13)?;
        room.add_targets(2);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::OnlyMain);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(5));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || {
                let attempt = TargetAttempt::read(&targets, &soldiers, &positions);
                let ids: Vec<_> = attempt.targets.get_all_targets().map(|target| *target).collect();
                attempt.connected(modules, &ids, false)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 14 (4 soldiers vs. difficulty-100 bot, `SimultaneousTurns`, `OnlyMain` axes).
    fn setup_level_14(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(14)?;
        let bot = room.add_bot(100, 4)?;
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::OnlyMain);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 15 (5 soldiers vs. difficulty-250 bot, `NoAxis`).
    fn setup_level_15(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(15)?;
        let bot = room.add_bot(250, 5)?;
        room.modes().borrow_mut().set_axis_mode(AxisMode::NoAxis);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<TurnManager>()
            .borrow_mut()
            .set_turn_mode(TurnMode::SequentialTurns);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 16 (1 soldier, 1 target, `DiffEqFunction`, no obstacles, bounded target slope).
    fn setup_level_16(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(16)?;
        room.add_targets(1);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
        room.generate_and_start(
            |_| obstacles(modules).borrow().clear_obstacles(),
            || TargetAttempt::read(&targets, &soldiers, &positions).slope(),
        );
        Some(())
    }

    /// Sets up Campaign Level 17 (1 soldier, 2 all-in-one-shot targets, 6 turns, `DiffEqFunction`).
    fn setup_level_17(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let (targets, soldiers, positions) = room.target_tables();
        room.prepare_player(17)?;
        room.add_targets(2);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .reset_targets_on_partial_hit = true;
        room.modes()
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.module::<GraphwarGameStateManager>()
            .borrow_mut()
            .set_turn_limit(Some(6));
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || {
                let attempt = TargetAttempt::read(&targets, &soldiers, &positions);
                let ids: Vec<_> = attempt.targets.get_all_targets().map(|target| *target).collect();
                attempt.connected(modules, &ids, true)
            },
        );
        Some(())
    }

    /// Sets up Campaign Level 18 (3 soldiers vs. difficulty-100 bot, `DiffEqFunction`).
    fn setup_level_18(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(18)?;
        let bot = room.add_bot(100, 3)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 19 (4 soldiers vs. difficulty-100 bot, `DiffEqFunction`, `OnlyMain` axes).
    fn setup_level_19(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(19)?;
        let bot = room.add_bot(100, 4)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes()
            .borrow_mut()
            .set_axis_mode(AxisMode::OnlyMain);
        room.modes()
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }

    /// Sets up Campaign Level 20 (5 soldiers vs. difficulty-250 bot, `DiffEqFunction`, `NoAxis`, `min_count = 15`).
    fn setup_level_20(room: &mut CampaignSetup) -> Option<()> {
        let modules = room.modules;
        let soldiers = room.module::<SoldierTable>();
        let human = room.prepare_player(20)?;
        let bot = room.add_bot(250, 5)?;
        room.modes().borrow_mut().set_time_mode(TimeMode::TimerInf);
        room.modes().borrow_mut().set_axis_mode(AxisMode::NoAxis);
        room.modes()
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
        room.generate_and_start(
            |next| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15, next),
            || versus(&soldiers, modules, human, bot),
        );
        Some(())
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_manager.rs"]
mod tests;

/// Byte size of [`LevelData`] in 64-bit builds.
pub const LEVEL_DATA_SIZE: usize = 64;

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
        for level in &LEVEL_INFO {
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
