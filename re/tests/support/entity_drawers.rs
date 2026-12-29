//! Linux ELF calls captured by tools/entity_{ring,layout}_oracle.py.
//! Each step enters through the server event decoder, with the same previous
//! frame's modules and drawer. No expected visibility or timer is injected.
use super::*;
use gw2_rebuild::_scaffold::offline_match::GraphwarGameStateManager;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::_scaffold::remote::ModuleContainerRemoteHost;
use serde_json::{json, Value};
use std::time::Duration;

struct Scene {
    game: GraphwarGameClient,
    remote: ModuleContainerRemoteHost,
    drawer: EntityDrawerCore,
    host: RecordingEntityHost,
}

impl Scene {
    fn new() -> Self {
        let game = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let remote =
            ModuleContainerRemoteHost::new(game.event_queue.clone(), Rc::downgrade(&game.modules));
        Self {
            game,
            remote,
            drawer: EntityDrawerCore::new(),
            host: RecordingEntityHost::default(),
        }
    }

    fn module<T: 'static>(&self) -> Rc<RefCell<T>> {
        self.game.modules.borrow().get_module::<T>().unwrap()
    }

    fn step(&mut self, tick: f64, events: &Value) {
        let clock = self.module::<GraphwarTickHandler>();
        let extra = if tick.fract() == 0.5 { 8_333_333 } else { 0 };
        clock.borrow_mut().set_tick(tick as u32);
        clock
            .borrow_mut()
            .set_elapsed_time(Duration::from_nanos(extra));
        assert_eq!(clock.borrow().get_fractional_tick(), tick);
        for event in events.as_array().unwrap() {
            let raw = serde_json::to_vec(event).unwrap();
            self.remote
                .dispatch_graphwar_event(GraphwarEvent::deserialize(&raw).unwrap());
        }
        self.game.event_handler.process_events();
    }
}

fn bits(p: EntVec2) -> [u32; 2] {
    [p.x, p.y].map(|x| (x as f32).to_bits())
}

fn rgba(c: EntColor) -> [u32; 4] {
    [c.r, c.g, c.b, c.a].map(f32::to_bits)
}

#[test]
fn pending_fire_and_local_arrows_match_linux_draw() {
    let mut scene = Scene::new();
    for line in include_str!("../../fixtures/entity_ring_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        if row["step"] == 0 {
            scene = Scene::new();
        }
        let t = row["tick"].as_f64().unwrap();
        scene.step(t, &row["events"]);
        let gsm = scene.module::<GraphwarGameStateManager>();
        let local: Vec<u32> = serde_json::from_value(row["local"].clone()).unwrap();
        let bots: Vec<u32> = serde_json::from_value(row["bots"].clone()).unwrap();
        let pos_mgr = scene.module::<GraphwarPlanePosManager>();
        let life = scene.module::<LifeState>();
        let turns = scene.module::<GraphwarTurnManager>();
        let soldiers = scene.module::<SoldierTable>();
        let colors = scene.module::<GraphwarColorManager>();
        let tick_handler = scene.module::<GraphwarTickHandler>();
        let ctx = EntityDrawContext {
            size: EntVec2::new(1000., 600.),
            team_overview: 0,
            pos_mgr: &pos_mgr.borrow(),
            life: &life.borrow(),
            turns: &turns.borrow(),
            soldiers: &soldiers.borrow(),
            colors: &colors.borrow(),
            local_players: &local,
            ai_players: &bots,
            pending_fire: &gsm.borrow().pending_fire,
            tick_handler: &tick_handler.borrow(),
        };
        let mut pending = ctx.pending_fire.to_vec();
        pending.sort_unstable();
        assert_eq!(json!(pending), row["pending"], "{} tick={t}", row["mode"]);
        let mut host = RecordingEntityHost::default();
        scene.drawer.draw_live(&ctx, &mut host);
        let timers: Vec<_> = [107, 111]
            .into_iter()
            .filter_map(|id| scene.drawer.turn_start_tick(id).map(|start| (id, start)))
            .collect();
        assert_eq!(json!(timers), row["timers"], "tick={t}");
        // Compare whole per-entity runs. HashMap bucket order is not stable.
        let mut arcs = Vec::new();
        for (c, r, a, b, n, col, width, aa) in host.arcs {
            assert_eq!((n, aa), (10, false));
            let mut call = bits(c).to_vec();
            call.extend([r, a, b, width].map(|v| (v as f32).to_bits()));
            call.extend(rgba(col));
            arcs.push(call);
        }
        let mut expected: Vec<Vec<u32>> = serde_json::from_value(row["arcs"].clone()).unwrap();
        expected.sort_by_key(|v| v[0]);
        arcs.sort_by_key(|v| v[0]);
        assert_eq!(arcs, expected, "{} tick={t}", row["mode"]);
        assert_eq!(host.polygons.len(), row["arrows"].as_array().unwrap().len());
        for ((vertices, colors), expected) in
            host.polygons.iter().zip(row["arrows"].as_array().unwrap())
        {
            let points = vertices.iter().copied().map(bits).collect::<Vec<_>>();
            assert_eq!(json!(points), expected["points"], "tick={t}");
            assert_eq!(colors.len(), 3);
            for &c in colors {
                assert_eq!(json!(rgba(c)), expected["rgba"]);
            }
            let args: Vec<u64> = serde_json::from_value(expected["args"].clone()).unwrap();
            let v = args.into_iter().map(f64::from_bits).collect::<Vec<_>>();
            assert_eq!(
                json!(entity_drawer::arrow_head(EntVec2::new(v[0], v[1]), v[2], v[3]).map(bits)),
                expected["points"]
            );
        }
    }
}

impl RecordingEntityHost {
    fn layout_calls(&mut self) -> Vec<Value> {
        let mut out = Vec::new();
        let sprites = &self.sprites_created;
        let labels = &self.labels_created;
        let sprite = |h| {
            let s = sprites.iter().find(|s| s.0 == h).unwrap();
            (s.1, s.2.sprite_index().unwrap())
        };
        let label = |h| labels.iter().find(|l| l.0 == h).unwrap().1;
        for (handle, transform, visible) in self.sprite_updates.drain(..) {
            let (id, i) = sprite(handle);
            let [sx, sy] = bits(transform.scale);
            let [x, y] = bits(transform.position);
            out.extend([
                json!([id, i, "scale", sx, sy]),
                json!([id, i, "sprite", x, y]),
                json!([id, i, "visible", visible as u8]),
                json!([id, i, "flip", transform.flip_h as u8]),
            ]);
        }
        for (handle, visible) in self.sprite_vis.drain(..) {
            let (id, i) = sprite(handle);
            out.push(json!([id, i, "visible", visible as u8]));
        }
        for (handle, layout, visible) in self.label_updates.drain(..) {
            let id = label(handle);
            let [r, g, b, a] = rgba(layout.modulate);
            let [x, y] = bits(layout.position);
            out.extend([
                json!([id, 3, "modulate", r, g, b, a]),
                json!([id, 3, "label", x, y]),
                json!([id, 3, "visible", visible as u8]),
            ]);
        }
        for (handle, visible) in self.label_vis.drain(..) {
            out.push(json!([label(handle), 3, "visible", visible as u8]));
        }
        out
    }
}

#[test]
fn layers_hide_at_death_and_reappear_at_revival_like_linux_process() {
    let mut scene = Scene::new();
    let pos = scene.module::<GraphwarPlanePosManager>();
    let life = scene.module::<LifeState>();
    let colors = scene.module::<GraphwarColorManager>();
    let soldiers = scene.module::<SoldierTable>();
    let clock = scene.module::<GraphwarTickHandler>();
    let textures = TextureCatalog::paths();
    let mut gfx = GraphwarGraphicsManager::default();
    let mut names = GraphwarNameManager::default();
    // The ELF's four child getters are supplied handles. Match that boundary
    // using the recording host with 128px textures and 60x18 text bounds.
    for id in [107, 111] {
        names.set_name(id - 100, "E".into());
        gfx.set_skin_graphics(id, "yellow".to_owned());
        gfx.set_face_graphics(id, "regular_eyes".to_owned());
        gfx.set_hat_graphics(id, "soldier_helmet".to_owned());
    }
    for line in include_str!("../../fixtures/entity_layout_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let t = row["tick"].as_f64().unwrap();
        scene.step(t, &row["input"]);
        let [w, h, mw, mh]: [f64; 4] = serde_json::from_value(row["size"].clone()).unwrap();
        assert_eq!((mw, mh), (60., 18.));
        if row["dirty"] == true {
            scene.drawer.mark_dirty();
        }
        let ctx = EntityProcessContext {
            size: EntVec2::new(w, h),
            team_overview: row["overview"].as_u64().unwrap() as u32,
            show_names: row["names"].as_bool().unwrap(),
            pos_mgr: &pos.borrow(),
            life: &life.borrow(),
            graphics: &gfx,
            names: &names,
            colors: &colors.borrow(),
            soldiers: &soldiers.borrow(),
            tick_handler: &clock.borrow(),
            textures: &textures,
        };
        scene.drawer.process_live(&ctx, &mut scene.host);
        assert!(!scene.drawer.dirty);
        assert_eq!(row["labels"], scene.host.label_updates.len(), "tick={t}");
        assert_eq!(row["sprites"], scene.host.sprite_updates.len(), "tick={t}");
        let mut actual = scene.host.layout_calls();
        let mut expected = row["events"].as_array().unwrap().clone();
        for calls in [&mut actual, &mut expected] {
            calls.sort_by_key(|e| (e[0].as_u64(), e[1].as_u64()));
        }
        assert_eq!(actual.len(), expected.len(), "tick={t}");
        for (a, b) in actual.iter().zip(expected) {
            assert_eq!(*a, b, "tick={t}");
        }
    }
    assert_eq!(scene.host.sprites_created.len(), 6);
    assert_eq!(scene.drawer.name_label_count(), 2);
}

fn rects(row: &Value) -> Vec<PixelRect> {
    let rects: Vec<[i32; 4]> = serde_json::from_value(row.clone()).unwrap();
    rects
        .into_iter()
        .map(|[min_x, min_y, max_x, max_y]| PixelRect {
            min_x,
            min_y,
            max_x,
            max_y,
        })
        .collect()
}

#[test]
fn plane_dirty_clear_and_repeated_clear_match_both_elfs() {
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);
    for line in include_str!("../../fixtures/plane_state_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        if row["step"] == 0 {
            host = RecordingPlaneHost::default();
            plane = GraphwarPlaneCore::init(0, &mut host);
            plane.partial_updates = rects(&row["initial"]);
            for slot in row["slots"].as_array().unwrap() {
                plane.function_drawer.update_function(
                    slot.as_u64().unwrap() as u32,
                    &[(0., 0.), (1., 1.)],
                    2,
                    0x0011_2233,
                    host.function_host(),
                );
            }
            host.effects.pending_effects = vec![91, 2, 91, u32::MAX];
            for (id, n) in row["particles"].as_array().unwrap().iter().enumerate() {
                let center = Vec2D::new(0., 0.);
                let particle = Particle::new(center, 1, 8, Phase::CircleSmall);
                host.effects.effects.insert(
                    id as u32,
                    EffectData {
                        particles: vec![particle; n.as_u64().unwrap() as usize],
                        center,
                        source_start_tick: 1,
                        raw_group_2c: 2,
                        raw_group_30: 3,
                    },
                );
            }
        }
        host.function.freed.clear();
        host.effect_clears = 0;
        host.entity_dirty_marks = 0;
        match row["action"].as_str().unwrap() {
            "clear_state" => plane.clear_state(&mut host),
            "update_entities" => plane.update_entities(&mut host),
            _ => unreachable!(),
        }
        let calls = row["events"].as_array().unwrap();
        let frees = calls
            .iter()
            .filter(|v| v.as_str().unwrap().starts_with("free:"))
            .count();
        assert_eq!(row["dirty"], host.entity_dirty_marks);
        assert_eq!(
            host.effect_clears,
            usize::from(calls.contains(&json!("replace")))
        );
        assert_eq!(host.function.freed.len(), frees);
        if frees > 0 {
            // The two original calls used the same explicit bucket slots.
            // Rust RandomState can give our handles a different traversal order.
            let mut handles: Vec<u64> = host.function.created.iter().map(|e| e.0).collect();
            handles.sort_unstable();
            host.function.freed.sort_unstable();
            assert_eq!(host.function.freed, handles);
        }
        assert_eq!(row["line_count"], plane.function_drawer.line_count());
        assert_eq!(row["group_count"], host.effects.effects.len());
        if row["group_mask"] == 0 {
            assert_eq!(host.effects.effects.capacity(), 0);
        }
        assert_eq!(row["pending"], json!(host.effects.pending_effects));
        assert_eq!(rects(&row["rects"]), plane.partial_updates);
        assert_eq!(row["capacity"], plane.partial_updates.capacity());
    }
}

#[test]
fn name_lookup_style_cache_and_retain_match_linux_getter() {
    let mut scene = Scene::new();
    scene.host.next_handle = 1000;
    let pos = scene.module::<GraphwarPlanePosManager>();
    let life = scene.module::<LifeState>();
    let colors = scene.module::<GraphwarColorManager>();
    let soldiers = scene.module::<SoldierTable>();
    let names = scene.module::<GraphwarNameManager>();
    let clock = scene.module::<GraphwarTickHandler>();
    let gfx = scene.module::<GraphwarGraphicsManager>();
    let textures = TextureCatalog::paths();
    for line in include_str!("../../fixtures/entity_label_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        scene.step(row["process"].as_f64().unwrap_or(0.), &row["events"]);
        let ctx = EntityProcessContext {
            size: EntVec2::new(row["width"].as_f64().unwrap_or(1000.), 600.),
            team_overview: 0,
            show_names: true,
            pos_mgr: &pos.borrow(),
            life: &life.borrow(),
            graphics: &gfx.borrow(),
            names: &names.borrow(),
            colors: &colors.borrow(),
            soldiers: &soldiers.borrow(),
            tick_handler: &clock.borrow(),
            textures: &textures,
        };
        scene.drawer.dirty = row["dirty"] == true;
        if let Some(id) = row["id"].as_u64() {
            let handle = scene
                .drawer
                .label_for(id as u32, &ctx, &mut scene.host)
                .map(|h| h.0);
            assert_eq!(row["handle"], json!(handle));
        } else {
            scene.drawer.process_live(&ctx, &mut scene.host);
        }
        assert_eq!(row["count"], scene.drawer.name_label_count());
        let mut args: Vec<_> = scene
            .host
            .freed
            .drain(..)
            .map(|h| json!(["queue_free", h]))
            .collect();
        for (handle, _, content) in scene.host.labels_created.drain(..) {
            let [r, g, b, a] = rgba(content.color);
            let [or, og, ob, oa] = rgba(content.outline_color);
            args.extend([
                json!(["load", entity_drawer::NAME_LABEL_SCENE]),
                json!(["instantiate", handle]),
                json!(["push_color", r, g, b, a]),
                json!(["push_font_size", content.font_size]),
                json!(["push_outline_size", content.outline_size]),
                json!(["push_outline_color", or, og, ob, oa]),
                json!(["append_text", content.text]),
            ]);
        }
        // Ignore engine stack housekeeping, which the host doesn't expose.
        let expected: Vec<_> = row["calls"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|c| c[0] != "pop" && c[0] != "add_child")
            .cloned()
            .collect();
        assert_eq!(args, expected);
    }
}

#[test]
fn original_sprite_cache_and_four_retain_passes() {
    let mut scene = Scene::new();
    let pos = scene.module::<GraphwarPlanePosManager>();
    let life = scene.module::<LifeState>();
    let gfx = scene.module::<GraphwarGraphicsManager>();
    let names = scene.module::<GraphwarNameManager>();
    let colors = scene.module::<GraphwarColorManager>();
    let soldiers = scene.module::<SoldierTable>();
    let clock = scene.module::<GraphwarTickHandler>();
    let textures = TextureCatalog::paths();
    let mut nodes = std::collections::HashMap::new();
    for line in include_str!("../../fixtures/entity_sprite_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let tick = row["tick"].as_u64().unwrap();
        scene.step(tick as f64, &row["input"]);
        if row["dirty"] == true {
            scene.drawer.mark_dirty();
        }
        let ctx = EntityProcessContext {
            size: EntVec2::new(712.25, 427.75),
            team_overview: 0,
            show_names: true,
            pos_mgr: &pos.borrow(),
            life: &life.borrow(),
            graphics: &gfx.borrow(),
            names: &names.borrow(),
            colors: &colors.borrow(),
            soldiers: &soldiers.borrow(),
            tick_handler: &clock.borrow(),
            textures: &textures,
        };
        let host = &mut scene.host;
        scene.drawer.process_live(&ctx, host);
        for (h, id, layer, path, filter, flip) in host.sprites_created.drain(..) {
            assert_eq!((filter, flip), (4, true));
            let key = std::path::Path::new(&path).file_stem().unwrap().to_str().unwrap();
            nodes.insert(h, (id, layer.sprite_index().unwrap(), tick, Some(key.to_owned()), true));
        }
        for (h, id, _) in host.labels_created.drain(..) {
            nodes.insert(h, (id, 3, tick, None, true));
        }
        for (h, _, shown) in host.sprite_updates.drain(..) {
            nodes.get_mut(&h).unwrap().4 = shown;
        }
        for (h, shown) in host.sprite_vis.drain(..) {
            nodes.get_mut(&h).unwrap().4 = shown;
        }
        for (h, shown) in &host.visible_labels {
            if let Some(n) = nodes.get_mut(h) {
                n.4 = *shown;
            }
        }
        let mut freed = Vec::new();
        for h in host.freed.drain(..) {
            let (id, index, ..) = nodes.remove(&h).expect("freed a missing node");
            freed.push((id, index));
        }
        // The fixture removes at most one entry from each table. No claim
        // about bucket order for several removals from the same HashMap.
        assert_eq!(json!(freed), row["freed"], "tick {tick}");
        let mut live: Vec<_> = nodes.values().collect();
        live.sort_unstable();
        assert_eq!(json!(live), row["nodes"], "tick {tick}");
    }
    assert!(nodes.is_empty());
}
