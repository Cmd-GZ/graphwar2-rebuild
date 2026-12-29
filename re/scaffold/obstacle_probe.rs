//! Old standalone inspection interface over a real subscribed obstacle manager.
//! Live worlds register the manager itself and read its grid through the mutex.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::_scaffold::events::Event;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;

pub struct ObstacleTable {
    pub manager: Rc<RefCell<GraphwarObstacleManager>>,
    handler: GraphwarEventHandler,
}

impl Default for ObstacleTable {
    fn default() -> Self {
        Self::new()
    }
}

impl ObstacleTable {
    pub fn new() -> Self {
        Self::with_queue(Rc::default())
    }

    pub fn with_queue(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarObstacleManager::new(&mut handler, queue, Weak::new());
        Self { manager, handler }
    }

    pub fn subscriber_count(&self) -> usize {
        self.handler.subscriber_count("tick_event")
    }

    pub fn mask(&self) -> Vec<u8> {
        self.manager.borrow().data.lock().unwrap().get_send_data()
    }

    pub fn add_obstacle(&mut self, x: f64, y: f64, radius: f64) {
        self.manager.borrow().add_obstacle([x, y], radius);
    }

    pub fn destroy_obstacle(&mut self, x: f64, y: f64, radius: f64) {
        self.manager.borrow().destroy_obstacle([x, y], radius);
    }

    pub fn clear_obstacles(&mut self) {
        self.manager.borrow().clear_obstacles();
    }

    pub fn is_obstacle(&self, x: f64, y: f64) -> bool {
        self.manager.borrow().is_obstacle(&[x, y].into())
    }

    pub fn queue_destroy_obstacle(&mut self, tick: u32, x: f64, y: f64, radius: f64) {
        self.manager
            .borrow_mut()
            .queue_destroy_obstacle([x, y], radius, tick);
    }

    pub fn pending_ticks(&self) -> Vec<u32> {
        let mut ticks: Vec<_> = self
            .manager
            .borrow()
            .pending_destroy
            .keys()
            .copied()
            .collect();
        ticks.sort_unstable();
        ticks
    }

    pub fn pending_len(&self) -> usize {
        self.manager
            .borrow()
            .pending_destroy
            .values()
            .map(Vec::len)
            .sum()
    }

    /// Drive the real subscriber. Only this legacy probe returns points and
    /// treats a bad tag as Err rather than entering the original panic path.
    pub fn handle_tick_event(&mut self, tag: u16, tick: u32) -> Result<Vec<(f64, f64)>, ()> {
        if tag != Event::TickEvent.wire_tag() {
            return Err(());
        }
        let queue = self.manager.borrow().event_queue.clone();
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: tick }));
        let mut seen_tick = false;
        let mut points = Vec::new();
        while let Some((entry, _)) = self.handler.process_next_event() {
            match entry {
                GraphwarEvent::Tick(_) => seen_tick = true,
                GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
                    pos_x, pos_y, ..
                }) if seen_tick => {
                    points.push((pos_x, pos_y));
                }
                _ => {}
            }
        }
        Ok(points)
    }

    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.manager.borrow().event_queue.borrow_mut().drain_tags()
    }
}
