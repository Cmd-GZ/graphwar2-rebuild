//! Standalone debug harness for turn_shuffle.py. Only the marked call is sampled.
use gw2_rebuild::{
    graphwar_event_handler::GraphwarEventHandler,
    graphwar_event_queue::GraphwarEventQueue,
    graphwar_module_container::GraphwarModuleContainer,
    graphwar_player_manager::GraphwarPlayerManager,
    graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager},
    graphwar_turn_manager::GraphwarTurnManager,
};
use std::{cell::RefCell, rc::Rc};

#[no_mangle]
#[inline(never)]
pub extern "C" fn start_sample(n: usize) {
    std::hint::black_box(n);
}
#[no_mangle]
#[inline(never)]
pub extern "C" fn end_sample(n: usize) {
    std::hint::black_box(n + 1);
}
fn main() {
    for n in [0usize, 1, 2, 3, 4, 5, 7, 9, 12, 20] {
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut events = GraphwarEventHandler::new(queue.clone());
        let turns = GraphwarTurnManager::new(&mut events, queue, Rc::downgrade(&modules));
        let mut pm = GraphwarPlayerManager::default();
        let mut teams = GraphwarTeamManager::default();
        for i in 1..=n as u32 {
            pm.players.insert(i, i);
            teams.add_to_team(
                i,
                if i % 2 == 1 {
                    GraphwarTeam::Team1
                } else {
                    GraphwarTeam::Team2
                },
            );
        }
        modules.borrow_mut().add_module(Rc::new(RefCell::new(pm)));
        modules
            .borrow_mut()
            .add_module(Rc::new(RefCell::new(teams)));
        let mut manager = turns.borrow_mut();
        start_sample(n);
        manager.initialize_players_turns();
        end_sample(n);
        assert_eq!(manager.data.lock().unwrap().order.len(), n);
    }
}
