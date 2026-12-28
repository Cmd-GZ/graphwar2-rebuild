//! Observe a replay on its own event queue without adding a subscription to the client.
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_replay_player::GraphwarReplayPlayer;
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::{Rc, Weak};

pub(crate) fn deliver(player: &GraphwarReplayPlayer, client: &GraphwarGameClient, index: usize) {
    if let Some(probe) = observer(client) {
        #[cfg(test)]
        probe.before_delivery(player, client);
        probe.delivery(&player.events[index]);
    }
}

pub(crate) trait Observer {
    #[cfg(test)]
    fn before_delivery(&self, _player: &GraphwarReplayPlayer, _client: &GraphwarGameClient) {}
    fn delivery(&self, entry: &EventInfo);
    fn step(&self);
    fn dispatched(&self, _modules: &RefCell<GraphwarModuleContainer>, _event: &GraphwarEvent) {}
    #[cfg(test)]
    fn pumped(&self, _client: &GraphwarGameClient) {}
    #[cfg(test)]
    fn clock(&self, _op: ClockOp) {}
}

type Queue = RefCell<GraphwarEventQueue>;

thread_local! {
    static WATCH: RefCell<BTreeMap<usize, Rc<dyn Observer>>> = const {RefCell::new(BTreeMap::new())};
}

// Keep the allocation address unique until the registration is removed.
pub(crate) struct Subscription(Weak<Queue>);

impl Subscription {
    pub fn new(client: &GraphwarGameClient, observer: impl Observer + 'static) -> Self {
        let queue = Rc::downgrade(&client.event_queue);
        WATCH.with(|watch| {
            let mut watch = watch.borrow_mut();
            let id = queue.as_ptr() as usize;
            assert!(!watch.contains_key(&id), "replay already observed");
            watch.insert(id, Rc::new(observer));
        });
        Self(queue)
    }
}

impl Drop for Subscription {
    fn drop(&mut self) {
        let _ = WATCH.try_with(|watch| watch.borrow_mut().remove(&(self.0.as_ptr() as usize)));
    }
}

fn lookup(queue: &Rc<Queue>) -> Option<Rc<dyn Observer>> {
    let id = Rc::as_ptr(queue) as usize;
    WATCH.with(|watch| watch.borrow().get(&id).cloned())
}

pub(crate) fn observer(client: &GraphwarGameClient) -> Option<Rc<dyn Observer>> {
    lookup(&client.event_queue)
}

#[cfg(test)]
#[derive(Debug, Copy, Clone, PartialEq, Eq)]
pub(crate) enum ClockOp {
    Read,
    SetTick(u32),
    Sync(u32),
    Freeze,
    Toggle,
}

#[cfg(test)]
pub(crate) fn observe_clock(queue: &Rc<Queue>, op: ClockOp) {
    if let Some(observer) = lookup(queue) {
        observer.clock(op);
    }
}
