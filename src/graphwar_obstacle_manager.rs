//! Obstacle bitmap and destruction queue manager.
//! Maintains the shared 1000-by-600 obstacle grid, rasterizes circles and craters, and processes scheduled obstacle destructions on tick events.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_plane::to_pixel;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[allow(unused_imports)]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_obstacle_manager::*;

// Re-exported for standalone headless probes and regression tests.
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::obstacle_probe::ObstacleTable;

/// Shared 1000-by-600 obstacle byte grid (`255` = empty, any other byte = solid).
#[repr(transparent)]
#[derive(Debug, Clone)]
pub struct GraphwarObstacleData {
    /// Row-major grid indexed by `y * GRID_COLS + x`.
    pub cells: Vec<u8>,
}

/// Grid width in pixel columns.
pub const GRID_COLS: usize = 1000;
/// Grid height in pixel rows.
pub const GRID_ROWS: usize = 600;
/// Empty cell sentinel value.
pub const CELL_EMPTY: u8 = 0xff;

impl GraphwarObstacleData {
    /// Allocates a 1000-by-600 grid initialized to `CELL_EMPTY`.
    pub fn new() -> Self {
        Self {
            cells: vec![CELL_EMPTY; GRID_COLS * GRID_ROWS],
        }
    }

    /// Maps board coordinates `(x, y)` to a flat grid index if inside `[0, 1000) x [0, 600)`.
    pub fn index_of(x: f64, y: f64) -> Option<usize> {
        let (px, py) = to_pixel(x, y);
        if (px as u32) < GRID_COLS as u32 && (py as u32) < GRID_ROWS as u32 {
            Some(py as usize * GRID_COLS + px as usize)
        } else {
            None
        }
    }

    /// Rasterizes a filled circle with a 1-pixel antialiased outer ring into `mask`.
    pub fn draw_circle(mask: &mut [u8], x: f64, y: f64, radius: f64, fill: u8) {
        let (px, py) = to_pixel(x, y);
        let r = (radius * 1000.0 / 50.0) as i32;
        if r < 0 {
            return;
        }
        let inner_sq = r.wrapping_mul(r);
        let outer = r.wrapping_add(1);
        let outer_sq = outer.wrapping_mul(outer);
        let max_x = GRID_COLS as i32 - 1;
        // Clamp row iteration to visible canvas bounds.
        let first = (-r).max(py.saturating_neg());
        let last = r.min((GRID_ROWS as i32 - 1).saturating_sub(py));
        for dy in first..=last {
            let row = py.saturating_add(dy);
            if (row as u32) >= GRID_ROWS as u32 {
                continue;
            }
            let base = row as usize * GRID_COLS;
            let dy_sq = dy.wrapping_mul(dy);
            let half = f64::from(inner_sq.wrapping_sub(dy_sq)).sqrt().floor() as i32;
            let edge = f64::from(outer_sq.wrapping_sub(dy_sq)).sqrt().ceil() as i32;
            let left = px.saturating_sub(half).clamp(0, max_x) as usize;
            let right = px.saturating_add(half).clamp(0, max_x) as usize;
            for col in left..=right {
                mask[base + col] = fill;
            }

            // Blend the 1-pixel antialiased ring outside the solid span.
            for dx in (-edge..-half).chain(half + 1..=edge) {
                let col = px.saturating_add(dx);
                if (col as u32) >= GRID_COLS as u32 {
                    continue;
                }
                let squared = dx.wrapping_mul(dx).wrapping_add(dy_sq);
                if squared > outer_sq {
                    continue;
                }
                let old = &mut mask[base + col as usize];
                let distance = (f64::from(squared).sqrt() - f64::from(r)).abs();
                *old = ((1.0 - distance) * f64::from(fill) + distance * f64::from(*old)) as u8;
            }
        }
    }

    /// Rasterizes a solid obstacle circle (`0`) onto the grid.
    pub fn add_obstacle(&mut self, [x, y]: [f64; 2], radius: f64) {
        Self::draw_circle(&mut self.cells, x, y, radius, 0);
    }

    /// Clones the raw obstacle byte buffer for worker threads or network synchronization.
    pub fn get_send_data(&self) -> Vec<u8> {
        self.cells.clone()
    }

    /// Carves an empty circular crater (`CELL_EMPTY`) into the grid.
    pub fn destroy_obstacle(&mut self, [x, y]: [f64; 2], radius: f64) {
        Self::draw_circle(&mut self.cells, x, y, radius, CELL_EMPTY);
    }
}

impl Default for GraphwarObstacleData {
    fn default() -> Self {
        Self::new()
    }
}

/// Manages the shared obstacle bitmap, emits obstacle events, and executes queued destructions.
#[repr(C)]
pub struct GraphwarObstacleManager {
    pub self_weak: Weak<RefCell<GraphwarObstacleManager>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarObstacleData>>,
    /// Crater centers and radii grouped by target tick.
    pub pending_destroy: HashMap<u32, Vec<(vector2d::Vector2D<f64>, f64)>>,
}

const _: () = assert!(std::mem::size_of::<GraphwarObstacleManager>() == 80);
const _: () = assert!(std::mem::size_of::<GraphwarObstacleData>() == 24);

impl GraphwarObstacleManager {
    pub const SIZE: usize = std::mem::size_of::<GraphwarObstacleManager>();

    pub fn get_data(&self) -> Arc<Mutex<GraphwarObstacleData>> {
        Arc::clone(&self.data)
    }

    /// Creates a new obstacle manager and subscribes to `tick_event`.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                data: Arc::new(Mutex::new(GraphwarObstacleData::new())),
                pending_destroy: HashMap::new(),
            })
        });
        let caller = manager.borrow().self_weak.clone();
        handler.subscribe_to_event(
            "tick_event",
            Box::new(move |event| {
                WeakCaller::call(caller.clone(), Self::handle_tick_event, event);
            }),
        );
        manager
    }

    /// Returns a snapshot copy of the obstacle byte grid for texture initialization.
    pub fn get_image(&self) -> Vec<u8> {
        self.data.lock().unwrap().cells.clone()
    }

    /// Returns `true` if `position` lies outside the board or hits a non-empty grid cell.
    pub fn is_obstacle(&self, position: &vector2d::Vector2D<f64>) -> bool {
        let data = self.data.lock().unwrap();
        match GraphwarObstacleData::index_of(position.x, position.y) {
            Some(index) => data.cells[index] != CELL_EMPTY,
            None => true,
        }
    }

    /// Clears the obstacle grid without altering `pending_destroy` and emits `ClearObstacles` while holding the lock.
    pub fn clear_obstacles(&self) {
        let mut data = self.data.lock().unwrap();
        data.cells.fill(CELL_EMPTY);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}));
    }

    /// Rasterizes a new obstacle circle and emits `AddObstacle`.
    pub fn add_obstacle(&self, position: [f64; 2], radius: f64) {
        self.data.lock().unwrap().add_obstacle(position, radius);
        let [x, y] = position;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
                pos_x: x,
                pos_y: y,
                radius,
            }));
    }

    /// Carves a crater into the obstacle grid and emits `DestroyObstacle`.
    pub fn destroy_obstacle(&self, position: [f64; 2], radius: f64) {
        self.data.lock().unwrap().destroy_obstacle(position, radius);
        let [x, y] = position;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
                pos_x: x,
                pos_y: y,
                radius,
            }));
    }

    /// Clears the board and scatters at least `min_count` circular obstacles.
    pub fn generate_obstacles(&self, min_count: i32) {
        #[cfg(feature = "player-build")]
        use rand::thread_rng;
        #[cfg(not(feature = "player-build"))]
        let thread_rng = crate::_scaffold::server_scope::level_stream(&self.event_queue);

        self.clear_obstacles();
        for obstacle in Self::scatter(thread_rng, min_count) {
            self.add_obstacle([obstacle.x, obstacle.y], obstacle.r);
        }
    }

    pub(crate) fn scatter<R: rand::Rng>(
        mut thread_rng: impl FnMut() -> R,
        min_count: i32,
    ) -> impl Iterator<Item = crate::graphwar_level_generator::Obstacle> {
        use crate::graphwar_level_generator::Obstacle;
        use rand_distr::{Distribution, Normal};

        // Each sample owns one handle across all rejection attempts.
        let count = Normal::new(15.0_f64, 7.0).unwrap().sample(&mut thread_rng()) as i32;
        let radius = Normal::new(2.6_f64, 1.6).unwrap();
        (0..count.max(min_count)).map(move |_| {
            let r = radius.sample(&mut thread_rng()).max(0.8);
            let x = (2.0 * r + 25.0) * (2.0 * thread_rng().gen::<f64>() - 1.0);
            let y = (2.0 * r + 15.0) * (2.0 * thread_rng().gen::<f64>() - 1.0);
            Obstacle { x, y, r }
        })
    }

    /// Schedules an obstacle destruction for `tick` and emits `QueueDestroyObstacle`.
    pub fn queue_destroy_obstacle(&mut self, position: [f64; 2], radius: f64, tick: u32) {
        self.pending_destroy
            .entry(tick)
            .or_default()
            .push((position.into(), radius));
        let [x, y] = position;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::QueueDestroyObstacle(
                ge::QueueDestroyObstacleEvent {
                    pos_x: x,
                    pos_y: y,
                    radius,
                    tick,
                },
            ));
    }

    /// Executes and removes all obstacle destructions scheduled for `current_tick`.
    pub fn handle_tick_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = event else {
            panic!();
        };
        if let Some(circles) = self.pending_destroy.remove(current_tick) {
            for (position, radius) in circles {
                self.destroy_obstacle([position.x, position.y], radius);
            }
        }
    }

    /// Checks for a queued destruction at the same center and radius.
    pub fn is_destruction_queued(&self, position: [f64; 2], radius: f64) -> bool {
        let target = (position.into(), radius);
        self.pending_destroy
            .values()
            .any(|entries| entries.contains(&target))
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_obstacle_manager.rs"]
mod tests;
