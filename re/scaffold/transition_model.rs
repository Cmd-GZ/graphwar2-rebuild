//! Bind the same recorder and control state used by the button tests.
use super::{button_model::Model, buttons};
use buttons::{GameStateTransitionHost, GraphwarGameState, RootControlState};

pub(super) fn process_game_state_transition<H>(
    state: &mut RootControlState,
    recorder: &mut H,
    current: Option<GraphwarGameState>,
) -> bool
where
    for<'s> Model<'s, H>: GameStateTransitionHost,
{
    buttons::process_game_state_transition(&mut Model { state, recorder }, current)
}

macro_rules! transition_fields {
    () => {
        fn current_app_mode(&self) -> buttons::AppMode {
            self.state.app_mode
        }
        fn previous_game_state_mut(&mut self) -> &mut Option<buttons::GraphwarGameState> {
            &mut self.state.previous_game_state
        }
    };
}
pub(super) use transition_fields;
