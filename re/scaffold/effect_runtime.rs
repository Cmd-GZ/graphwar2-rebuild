use {super::SUBSCRIBED_EVENTS, crate::graphwar_backend::GraphwarBackend};

impl EffectDrawer {
    /// Caches client modules if connected and registers `effect_info_event` and `tick_event` callbacks.
    pub(super) fn subscribe(
        obstacles: &mut Obstacles,
        clock: &mut Clock,
        backend: &mut GraphwarBackend,
        info: impl FnMut(&GraphwarEvent) + 'static,
        tick: impl FnMut(&GraphwarEvent) + 'static,
    ) {
        if let Some(client) = &backend.client {
            Self::refresh(obstacles, clock, client);
        }
        backend.subscribe_to_event(SUBSCRIBED_EVENTS[0], Box::new(info));
        backend.subscribe_to_event(SUBSCRIBED_EVENTS[1], Box::new(tick));
    }
}

/// Holds the drawer's map and module handles for tests without a Godot node.
#[derive(Default)]
#[repr(C)]
pub struct EffectRuntime {
    pub groups: Groups,
    pub obstacles: Obstacles,
    pub clock: Clock,
}

impl EffectRuntime {
    pub fn subscribe(
        &mut self,
        backend: &mut GraphwarBackend,
        info: impl FnMut(&GraphwarEvent) + 'static,
        tick: impl FnMut(&GraphwarEvent) + 'static,
    ) {
        EffectDrawer::subscribe(&mut self.obstacles, &mut self.clock, backend, info, tick);
    }

    pub fn effect_id(event: &GraphwarEvent) -> u32 {
        EffectDrawer::effect_id(event)
    }

    pub fn now(&self) -> Option<u32> {
        self.clock.as_ref().map(|t| t.borrow().current_tick())
    }

    pub fn on_tick(&mut self) -> Option<usize> {
        EffectDrawer::step_cached_groups(
            &mut self.groups,
            self.obstacles.as_deref()?,
            self.clock.as_deref()?,
        );
        Some(self.groups.len())
    }

    pub fn draw_frame(
        &self,
        client: Option<&GraphwarGameClient>,
        size: impl FnOnce() -> (f32, f32),
        emit: impl FnMut(super::Primitive),
    ) -> Option<u32> {
        EffectDrawer::draw_frame(&self.groups, client, size, emit)
    }

    pub fn process(
        &mut self,
        pending: &mut Vec<u32>,
        client: Option<&GraphwarGameClient>,
        uniform: impl FnMut() -> f64,
    ) -> usize {
        // A group can be replaced or expire in the same frame.
        let queued = pending.len();
        EffectDrawer::process_groups(
            &mut self.groups,
            &mut self.obstacles,
            &mut self.clock,
            pending,
            client,
            uniform,
        );
        queued - pending.len()
    }
}
