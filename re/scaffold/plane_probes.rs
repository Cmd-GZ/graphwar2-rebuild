//! GDScript probes address the same two Rust fields as the live plane.
//! These helpers neither register drawer classes nor allocate substitute nodes.

use crate::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
#[cfg(not(feature = "player-build"))]
use crate::graphwar_plane::{GraphwarPlane, FULL_CANVAS_RECT};
use crate::plane::{CANVAS_H, CANVAS_W, EMPTY};
#[cfg(not(feature = "player-build"))]
use godot::classes::{Control, Sprite2D};
#[cfg(not(feature = "player-build"))]
use godot::obj::EngineEnum;
#[cfg(not(feature = "player-build"))]
use godot::prelude::*;
use std::cell::RefCell;
use std::rc::Rc;

fn new_obstacle_manager() -> Rc<RefCell<GraphwarObstacleManager>> {
    use crate::graphwar_event_handler::GraphwarEventHandler;
    use crate::graphwar_event_queue::GraphwarEventQueue;

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    GraphwarObstacleManager::new(&mut handler, queue, std::rc::Weak::new())
}

#[derive(Default)]
pub(crate) struct PlaneProbes {
    pub(crate) manager: Option<Rc<RefCell<GraphwarObstacleManager>>>,
    edits: i64,
    uploads: i64,
    attempts: i64,
    frame_uploads: i64,
    frame_attempts: i64,
    created: i64,
    appended: i64,
    removed: i64,
    transformed: i64,
    faded: i64,
    rejected: i64,
}

impl PlaneProbes {
    pub(crate) fn begin_frame(&mut self) {
        self.frame_attempts = 0;
        self.frame_uploads = 0;
    }

    pub(crate) fn record_upload(&mut self, ok: bool) {
        self.attempts += 1;
        self.frame_attempts += 1;
        self.uploads += i64::from(ok);
        self.frame_uploads += i64::from(ok);
    }

    fn edit(&mut self, change: impl FnOnce(&mut GraphwarObstacleData)) -> i64 {
        let manager = self.manager.get_or_insert_with(new_obstacle_manager).borrow();
        let mut data = manager.data.lock().unwrap();
        change(&mut data);
        self.edits += 1;
        data.cells.iter().filter(|&&cell| cell != EMPTY).count() as i64
    }
}

#[cfg(not(feature = "player-build"))]
#[godot_api(secondary)]
impl GraphwarPlane {
    #[func]
    fn update_function(&mut self, player_id: i64, points: PackedVector2Array, color: i64) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            self.probes.rejected += 1;
            return -1;
        };
        let pts: Vec<_> = points
            .as_slice()
            .iter()
            .map(|p| (f64::from(p.x), f64::from(p.y)))
            .collect();
        self.probes.created += i64::from(self.function_drawer.line(id).is_none());
        let count = self
            .function_drawer
            .update_function(id, &pts, pts.len(), color as u32) as i64;
        self.probes.appended += count;
        count
    }

    #[func]
    fn remove_function(&mut self, player_id: i64) -> bool {
        let removed =
            i32::try_from(player_id).is_ok_and(|id| self.function_drawer.remove_function(id));
        self.probes.rejected += i64::from(!removed);
        self.probes.removed += i64::from(removed);
        removed
    }

    #[func]
    fn update_function_fade(&mut self, player_id: i64, alpha: f64) -> f64 {
        let result = i32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.update_function_fade(id, alpha));
        self.probes.rejected += i64::from(result.is_none());
        self.probes.faded += i64::from(result.is_some());
        result.unwrap_or(-1.0)
    }

    #[func]
    fn update_transform(&mut self, x: f32, y: f32, scale: f32, flip: bool) -> i64 {
        let count = self.function_drawer.update_transform(x, y, scale, flip);
        self.probes.transformed += count;
        count
    }

    #[func]
    fn line_count(&self) -> i64 {
        self.function_drawer.line_count() as i64
    }

    #[func]
    pub(crate) fn point_count(&self, player_id: i64) -> i64 {
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.line(id))
            .map_or(-1, |line| i64::from(line.get_point_count()))
    }

    #[func]
    fn line_instance_id(&self, player_id: i64) -> i64 {
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.line(id))
            .map_or(-1, |line| line.instance_id().to_i64())
    }

    #[func]
    fn written(&self, player_id: i64) -> i64 {
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.written(id))
            .map_or(-1, |n| n as i64)
    }

    #[func]
    fn stored_alpha(&self, player_id: i64) -> f64 {
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.alpha(id))
            .map_or(-1.0, f64::from)
    }

    #[func]
    fn add_point_total(&self) -> i64 {
        self.probes.appended + self.function_point_total()
    }

    #[func]
    fn created_line_total(&self) -> i64 {
        self.probes.created
    }

    #[func]
    fn removed_line_total(&self) -> i64 {
        self.probes.removed
    }

    #[func]
    fn rejected_call_total(&self) -> i64 {
        self.probes.rejected
    }

    #[func]
    fn transform_line_total(&self) -> i64 {
        self.probes.transformed
    }

    #[func]
    fn fade_call_total(&self) -> i64 {
        self.probes.faded
    }

    #[func]
    fn add_obstacle(&mut self, x: f64, y: f64, radius: f64) -> i64 {
        self.probes.edit(|data| data.add_obstacle([x, y], radius))
    }

    #[func]
    fn carve_hole(&mut self, x: f64, y: f64, radius: f64) -> i64 {
        self.probes
            .edit(|data| data.destroy_obstacle([x, y], radius))
    }

    #[func]
    fn clear_obstacles(&mut self) -> i64 {
        self.probes.manager = Some(new_obstacle_manager());
        self.probes.edits += 1;
        0
    }

    #[func]
    fn update_obstacles(&mut self, flip_x: bool) -> bool {
        self.probes.begin_frame();
        let manager = self.probes.manager.get_or_insert_with(new_obstacle_manager).clone();
        let mut parent = self.to_gd().upcast::<Control>();
        let ok = self
            .obstacle_drawer
            .update(&mut parent, &manager.borrow(), FULL_CANVAS_RECT, flip_x);
        self.probes.record_upload(ok);
        ok
    }

    #[func]
    fn mask_value_at(&self, px: i64, py: i64) -> i64 {
        let Some(i) = pixel(px, py) else { return -1 };
        self.obstacle_manager().map_or(i64::from(EMPTY), |manager| {
            i64::from(manager.borrow().data.lock().unwrap().cells[i])
        })
    }

    #[func]
    fn occupied_pixels(&self) -> i64 {
        self.obstacle_manager().map_or(0, |manager| {
            manager.borrow().data.lock()
                .unwrap()
                .cells
                .iter()
                .filter(|&&c| c != EMPTY)
                .count() as i64
        })
    }

    #[func]
    fn obstacle_sprite(&self) -> Option<Gd<Sprite2D>> {
        self.obstacle_drawer.sprite.clone()
    }

    #[func]
    fn sprite_count(&self) -> i64 {
        self.base()
            .get_children()
            .iter_shared()
            .filter(|c| c.is_class("Sprite2D"))
            .count() as i64
    }

    #[func]
    fn texture_is_null(&self) -> bool {
        self.obstacle_drawer.texture.is_none()
    }

    #[func]
    fn image_size(&self) -> Vector2i {
        self.obstacle_drawer.image.get_size()
    }

    #[func]
    fn image_format(&self) -> i64 {
        i64::from(self.obstacle_drawer.image.get_format().ord())
    }

    #[func]
    fn image_instance_id(&self) -> i64 {
        self.obstacle_drawer.image.instance_id().to_i64()
    }

    #[func]
    fn sprite_position(&self) -> Vector2 {
        self.obstacle_drawer
            .sprite
            .as_ref()
            .map_or(Vector2::ZERO, |s| s.get_position())
    }

    #[func]
    fn sprite_scale(&self) -> Vector2 {
        self.obstacle_drawer
            .sprite
            .as_ref()
            .map_or(Vector2::ZERO, |s| s.get_scale())
    }

    #[func]
    fn update_call_count(&self) -> i64 {
        self.probes.attempts
    }

    #[func]
    fn texture_update_count(&self) -> i64 {
        self.probes.uploads
    }

    #[func]
    fn mask_edit_count(&self) -> i64 {
        self.probes.edits
    }

    #[func]
    fn updates_per_frame(&self) -> i64 {
        self.probes.frame_attempts
    }

    #[func]
    fn images_per_frame(&self) -> i64 {
        self.probes.frame_uploads
    }

    #[func]
    fn texture_alpha_at(&self, px: i64, py: i64) -> i64 {
        pixel(px, py)
            .and_then(|i| self.obstacle_drawer.pixels.as_slice().get(2 * i + 1))
            .map_or(-1, |&a| i64::from(a))
    }
}

fn pixel(x: i64, y: i64) -> Option<usize> {
    if (0..i64::from(CANVAS_W)).contains(&x) && (0..i64::from(CANVAS_H)).contains(&y) {
        Some(y as usize * CANVAS_W as usize + x as usize)
    } else {
        None
    }
}
