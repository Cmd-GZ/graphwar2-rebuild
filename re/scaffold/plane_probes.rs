//! GDScript probes address the same two Rust fields as the live plane.
//! These helpers neither register drawer classes nor allocate substitute nodes.
#![cfg(not(feature = "player-build"))]

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
use crate::obstacle_drawer::ObstacleDrawer;
use crate::graphwar_plane::{GraphwarPlane, FULL_CANVAS_RECT};
use crate::_scaffold::plane::{CANVAS_H, CANVAS_W, EMPTY};
use godot::classes::{Control, Sprite2D};
use godot::obj::EngineEnum;
use godot::prelude::*;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

// The isolated plane uses the same client lookup without subscribing to ticks.
fn obstacle_client() -> Rc<GraphwarGameClient> {
    let event_queue = Rc::default();
    let event_handler = GraphwarEventHandler::new(Rc::clone(&event_queue));
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let manager = Rc::new_cyclic(|weak| {
        RefCell::new(GraphwarObstacleManager {
            self_weak: weak.clone(),
            event_queue: event_queue.clone(),
            container: Rc::downgrade(&modules),
            data: Default::default(),
            pending_destroy: HashMap::new(),
        })
    });
    modules.borrow_mut().add_module(manager);
    Rc::new(GraphwarGameClient { event_queue, event_handler, modules })
}

#[derive(Default)]
struct PlaneProbes {
    client: Option<Rc<GraphwarGameClient>>,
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
    fn begin_frame(&mut self) {
        self.frame_attempts = 0;
        self.frame_uploads = 0;
    }

    fn record_upload(&mut self, ok: bool) {
        self.attempts += 1;
        self.frame_attempts += 1;
        self.uploads += i64::from(ok);
        self.frame_uploads += i64::from(ok);
    }

    fn edit(&mut self, change: impl FnOnce(&mut GraphwarObstacleData)) -> i64 {
        let client = self.client.get_or_insert_with(obstacle_client);
        let manager = client.get_module::<GraphwarObstacleManager>();
        let manager = manager.borrow();
        let mut data = manager.data.lock().unwrap();
        change(&mut data);
        self.edits += 1;
        data.cells.iter().filter(|&&cell| cell != EMPTY).count() as i64
    }
}

thread_local! {
    static PLANE_PROBES: RefCell<HashMap<usize, PlaneProbes>> = RefCell::new(HashMap::new());
}

pub(crate) fn remove(key: usize) {
    let _ = PLANE_PROBES.try_with(|map| {
        map.borrow_mut().remove(&key);
    });
}

pub(crate) fn begin_frame(key: usize) {
    PLANE_PROBES.with(|map| {
        map.borrow_mut().entry(key).or_default().begin_frame();
    });
}

pub(crate) fn record_upload(key: usize, drawer: &ObstacleDrawer) -> bool {
    // Both early returns leave the drawer without a texture.
    let ok = drawer.texture.is_some();
    PLANE_PROBES.with(|map| {
        map.borrow_mut().entry(key).or_default().record_upload(ok);
    });
    ok
}

pub(crate) fn client(key: usize) -> Option<Rc<GraphwarGameClient>> {
    PLANE_PROBES.with(|map| map.borrow().get(&key).and_then(|p| p.client.clone()))
}

#[godot_api(secondary)]
impl GraphwarPlane {
    #[func]
    fn update_function(&mut self, player_id: i64, points: PackedVector2Array, color: i64) -> i64 {
        let key = self.diag_key();
        let Ok(id) = u32::try_from(player_id) else {
            PLANE_PROBES.with(|map| {
                map.borrow_mut().entry(key).or_default().rejected += 1;
            });
            return -1;
        };
        let pts: Vec<_> = points
            .as_slice()
            .iter()
            .map(|p| vector2d::Vector2D::new(f64::from(p.x), f64::from(p.y)))
            .collect();
        let before = self.function_drawer.written(id);
        self.function_drawer
            .update_function(id, &pts, pts.len(), color as u32);
        let count = self.function_drawer.appended_since(id, before) as i64;
        PLANE_PROBES.with(|map| {
            let mut map = map.borrow_mut();
            let probes = map.entry(key).or_default();
            probes.created += i64::from(before.is_none());
            probes.appended += count;
        });
        count
    }

    #[func]
    fn remove_function(&mut self, player_id: i64) -> bool {
        let removed = u32::try_from(player_id).is_ok_and(|id| {
            let present = self.function_drawer.get_all_functions().contains(&id);
            self.function_drawer.remove_function(id);
            present
        });
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            let mut map = map.borrow_mut();
            let probes = map.entry(key).or_default();
            probes.rejected += i64::from(!removed);
            probes.removed += i64::from(removed);
        });
        removed
    }

    #[func]
    fn update_function_fade(&mut self, player_id: i64, alpha: f64) -> f64 {
        let result = u32::try_from(player_id).ok().and_then(|id| {
            self.function_drawer.update_function_fade(id, alpha);
            self.function_drawer.alpha(id).map(f64::from)
        });
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            let mut map = map.borrow_mut();
            let probes = map.entry(key).or_default();
            probes.rejected += i64::from(result.is_none());
            probes.faded += i64::from(result.is_some());
        });
        result.unwrap_or(-1.0)
    }

    #[func]
    fn update_transform(&mut self, x: f32, y: f32, scale: f32, flip: bool) -> i64 {
        self.function_drawer.update_transform(x, y, scale, flip);
        let count = self.line_count();
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            map.borrow_mut().entry(key).or_default().transformed += count;
        });
        count
    }

    #[func]
    fn line_count(&self) -> i64 {
        self.function_drawer.line_count() as i64
    }

    #[func]
    pub(crate) fn point_count(&self, player_id: i64) -> i64 {
        u32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.line(id))
            .map_or(-1, |line| i64::from(line.get_point_count()))
    }

    #[func]
    fn set_curve_z_for_test(&mut self, depth: i32) {
        self.function_drawer.set_z_index(depth);
    }

    #[func]
    fn line_instance_id(&self, player_id: i64) -> i64 {
        u32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.line(id))
            .map_or(-1, |line| line.instance_id().to_i64())
    }

    #[func]
    fn written(&self, player_id: i64) -> i64 {
        u32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.written(id))
            .map_or(-1, |n| n as i64)
    }

    #[func]
    fn stored_alpha(&self, player_id: i64) -> f64 {
        u32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.alpha(id))
            .map_or(-1.0, f64::from)
    }

    #[func]
    fn add_point_total(&self) -> i64 {
        let key = self.diag_key();
        let appended = PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.appended));
        appended + self.function_point_total()
    }

    #[func]
    fn created_line_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.created))
    }

    #[func]
    fn removed_line_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.removed))
    }

    #[func]
    fn rejected_call_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.rejected))
    }

    #[func]
    fn transform_line_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.transformed))
    }

    #[func]
    fn fade_call_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.faded))
    }

    #[func]
    fn add_obstacle(&mut self, x: f64, y: f64, radius: f64) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            map.borrow_mut()
                .entry(key)
                .or_default()
                .edit(|data| data.add_obstacle([x, y], radius))
        })
    }

    #[func]
    fn carve_hole(&mut self, x: f64, y: f64, radius: f64) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            map.borrow_mut()
                .entry(key)
                .or_default()
                .edit(|data| data.destroy_obstacle([x, y], radius))
        })
    }

    #[func]
    fn clear_obstacles(&mut self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| {
            let mut map = map.borrow_mut();
            let probes = map.entry(key).or_default();
            probes.client = Some(obstacle_client());
            probes.edits += 1;
        });
        0
    }

    #[func]
    fn update_obstacles(&mut self, flip_x: bool) -> bool {
        let key = self.diag_key();
        let client = PLANE_PROBES.with(|map| {
            let mut map = map.borrow_mut();
            let probes = map.entry(key).or_default();
            probes.begin_frame();
            probes.client.get_or_insert_with(obstacle_client).clone()
        });
        let parent = self.to_gd().upcast::<Control>();
        self.obstacle_drawer.update(parent, &client, &FULL_CANVAS_RECT, flip_x);
        record_upload(key, &self.obstacle_drawer)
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
            manager
                .borrow()
                .data
                .lock()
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
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.attempts))
    }

    #[func]
    fn texture_update_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.uploads))
    }

    #[func]
    fn mask_edit_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.edits))
    }

    #[func]
    fn updates_per_frame(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.frame_attempts))
    }

    #[func]
    fn images_per_frame(&self) -> i64 {
        let key = self.diag_key();
        PLANE_PROBES.with(|map| map.borrow().get(&key).map_or(0, |p| p.frame_uploads))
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::_scaffold::id_probe::IdProbe;

    #[test]
    fn standalone_obstacles_do_not_subscribe_to_ticks() {
        let ids = IdProbe::install(u32::MAX);
        let mut probes = PlaneProbes::default();
        assert!(probes.edit(|data| data.add_obstacle([0.0, 0.0], 1.0)) > 0);
        assert_eq!(ids.cursor(), u32::MAX);
        let first = probes.client.clone().unwrap();
        let manager = first.get_module::<GraphwarObstacleManager>();
        assert_eq!(first.modules.borrow().len(), 1);
        assert!(first.event_handler.subscribers().is_empty());
        assert!(Rc::ptr_eq(&manager.borrow().event_queue, &first.event_queue));
        assert!(manager.borrow().container.ptr_eq(&Rc::downgrade(&first.modules)));
        probes.client = Some(obstacle_client());
        assert_eq!(probes.edit(|_| {}), 0);
        assert!(!Rc::ptr_eq(
            &manager,
            &probes.client.as_ref().unwrap().get_module::<GraphwarObstacleManager>(),
        ));
        drop(first);
        assert!(manager.borrow().container.upgrade().is_none());
        assert_eq!(ids.cursor(), u32::MAX);
    }
}
