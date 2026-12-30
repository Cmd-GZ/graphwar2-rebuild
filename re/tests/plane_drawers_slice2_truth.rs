//! Wave 4 Slice 2 外部真值验收测试：
//! 覆盖 Linux `libgraphwarrust.so` + Android 2.0.60 arm64 `.symtab` + Windows 2.0.60 DLL 三平台
//! 逐位验证的 `GraphwarPlane`、5 个 Drawer（`AxisDrawer` / `EntityDrawer` / `FunctionDrawer` /
//! `ObstacleDrawer` / `EffectDrawer`）与 `GraphwarFunctionInput` 活体内核行为。

use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::_scaffold::axis_drawer_model::{AxisDrawerCore, AxisDrawerHost};
use gw2_rebuild::axis_drawer::{self, AxisMode};
use gw2_rebuild::_scaffold::effect_drawer_model::{
    EffectDrawerCore, EffectDrawerHost, EffectGroup, Particle,
};
use gw2_rebuild::effect_drawer::{
    self, Color as FxColor, EffectData, Phase, Transform as FxTransform, Vec2D,
};
use gw2_rebuild::_scaffold::re_meta::entity_drawer::EntityChildNode;
use gw2_rebuild::_scaffold::entity_drawer_model::{
    EntityDrawContext, EntityDrawerCore, EntityDrawerHost, EntityProcessContext,
    NameLabelContent, SPRITE_TEXTURE_FILTER,
};
use gw2_rebuild::entity_drawer::{
    self, Color as EntColor, NameLabelLayout, SpriteTransform, Vec2 as EntVec2, DEATH_FADE_TICKS,
    READY_EVENTS as ENTITY_READY_EVENTS, SPRITE_FLIP_V,
};
use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::_scaffold::function_drawer_model::{
    comet_head_circles, revealed_point_count, unpack_rgb_color, FunctionDrawerCore,
    FunctionDrawerHost, DEFAULT_Z_INDEX, LINE_JOINT_MODE_ROUND,
};
use gw2_rebuild::function_drawer::{
    self, ADD_POINT_INDEX, COMET_ANTIALIASED, COMET_CIRCLE_COUNT, COMET_CIRCLE_RADII, COMET_FILLED,
    COMET_WIDTH, LINE_WIDTH, MISSING_OWNER_COLOR_PACKED,
};
use gw2_rebuild::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_event as ge;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_input::{
    self, format_offset_label, gui_input_key_action, FunctionInputCore,
    FunctionInputForceUpdateContext, FunctionInputHost, FunctionInputProcessContext,
    CIRCUMFLEX_SUPERSCRIPT_FOLDS, HAS_ARROW_KEY_HISTORY_NAVIGATION, KEY_LABEL_CARET,
    OFFSET_EMPTY_TEXT, OFFSET_SCIENTIFIC_THRESHOLD, REFRESH_METHOD,
};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::_scaffold::obstacle_probe::ObstacleTable;
use gw2_rebuild::_scaffold::graphwar_plane_model::{
    GraphwarPlaneCore, PixelRect, PlaneDrawContext, PlaneHost, ENTITY_TAG_A, ENTITY_TAG_B,
};
use gw2_rebuild::graphwar_plane::{
    self, obstacle_partial_update_rect, BOARD_ANTIALIASED, BOARD_COLOR, BOARD_FILLED, BOARD_RECT,
    BOARD_WIDTH, FULL_CANVAS_RECT, PLANE_CHILD_CLASSES,
    PLANE_READY_EVENTS, RESIZED_HANDLER, RESIZED_SIGNAL, Z_OFFSET_AXIS, Z_OFFSET_EFFECT,
    Z_OFFSET_ENTITY, Z_OFFSET_FUNCTION, Z_OFFSET_OBSTACLE,
};
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_texture_loader::TextureCatalog;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::_scaffold::obstacle_drawer_model::{
    IMAGE_BYTES, IMAGE_FORMAT_LA8, ObstacleDrawerCore, ObstacleDrawerHost,
};

// ===========================================================================
// 测试宿主记录器
// ===========================================================================

#[derive(Default)]
struct RecordingFunctionHost {
    next_handle: u64,
    created: Vec<(u64, [f32; 4], i32)>,
    points: Vec<(u64, (f32, f32), i32)>,
    colors: Vec<(u64, [f32; 4])>,
    z_updates: Vec<(u64, i32)>,
    transforms: Vec<(u64, (f32, f32), f32, (f32, f32), i32)>,
    freed: Vec<u64>,
    circles: Vec<((f32, f32), f32, [f32; 4], bool, f32, bool)>,
}

impl FunctionDrawerHost for RecordingFunctionHost {
    fn create_line(&mut self, color: [f32; 4], z_index: i32) -> u64 {
        self.next_handle += 1;
        let h = self.next_handle;
        self.created.push((h, color, z_index));
        h
    }
    fn add_line_point(&mut self, line_handle: u64, pos: (f32, f32), index: i32) {
        self.points.push((line_handle, pos, index));
    }
    fn set_line_default_color(&mut self, line_handle: u64, color: [f32; 4]) {
        self.colors.push((line_handle, color));
    }
    fn set_line_z_index(&mut self, line_handle: u64, z_index: i32) {
        self.z_updates.push((line_handle, z_index));
    }
    fn set_line_transform(
        &mut self,
        line_handle: u64,
        position: (f32, f32),
        width: f32,
        scale: (f32, f32),
        joint_mode: i32,
    ) {
        self.transforms
            .push((line_handle, position, width, scale, joint_mode));
    }
    fn queue_free_line(&mut self, line_handle: u64) {
        self.freed.push(line_handle);
    }
    fn draw_circle(
        &mut self,
        pos: (f32, f32),
        radius: f32,
        color: [f32; 4],
        filled: bool,
        width: f32,
        antialiased: bool,
    ) {
        self.circles
            .push((pos, radius, color, filled, width, antialiased));
    }
}

type Mask = std::sync::Mutex<gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleData>;

#[derive(Default)]
struct RecordingObstacleHost {
    mask: Option<(std::sync::Weak<Mask>, usize)>,
    creates: Vec<(u32, u32, i64, usize)>,
    updates: Vec<(u32, u32, i64, usize, (f32, f32), (f32, f32))>,
}

impl ObstacleDrawerHost for RecordingObstacleHost {
    fn create_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
    ) {
        if let Some((mask, before)) = &self.mask {
            assert_eq!(mask.strong_count(), *before);
            assert!(mask.upgrade().unwrap().try_lock().is_ok());
        }
        self.creates.push((width, height, format_la8, pixels.len()));
    }

    fn update_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
        position: (f32, f32),
        scale: (f32, f32),
    ) {
        if let Some((mask, before)) = &self.mask {
            assert_eq!(mask.strong_count(), before + 1);
            assert!(matches!(
                mask.upgrade().unwrap().try_lock(),
                Err(std::sync::TryLockError::WouldBlock)
            ));
        }
        self.updates
            .push((width, height, format_la8, pixels.len(), position, scale));
    }
}

#[derive(Default)]
struct RecordingPlaneHost {
    next_child: u64,
    children_added: Vec<(&'static str, u64)>,
    clip_contents: Vec<bool>,
    child_z: Vec<(u64, i32)>,
    child_sizes: Vec<(u64, (f32, f32))>,
    signals: Vec<(&'static str, &'static str)>,
    events: Vec<&'static str>,
    queue_redraws: usize,
    transforms: Vec<((f32, f32), f32, (f32, f32))>,
    rects: Vec<((f32, f32, f32, f32), (f32, f32, f32, f32), bool, f32, bool)>,
    entity_dirty_marks: usize,
    effect_clears: usize,
    effects: EffectDrawerCore,
    axis_modes: Vec<AxisMode>,
    obstacle: RecordingObstacleHost,
    function: RecordingFunctionHost,
}

impl PlaneHost for RecordingPlaneHost {
    fn add_child_drawer(&mut self, class_name: &'static str) -> u64 {
        self.next_child += 1;
        let h = self.next_child;
        self.children_added.push((class_name, h));
        h
    }
    fn set_clip_contents(&mut self, clip: bool) {
        self.clip_contents.push(clip);
    }
    fn set_child_z_index(&mut self, child_handle: u64, z_index: i32) {
        self.child_z.push((child_handle, z_index));
    }
    fn set_child_size(&mut self, child_handle: u64, size: (f32, f32)) {
        self.child_sizes.push((child_handle, size));
    }
    fn connect_signal(&mut self, signal: &'static str, handler: &'static str) {
        self.signals.push((signal, handler));
    }
    fn subscribe_event(&mut self, event_name: &'static str) {
        self.events.push(event_name);
    }
    fn queue_redraw(&mut self) {
        self.queue_redraws += 1;
    }
    fn draw_set_transform(&mut self, position: (f32, f32), rotation: f32, scale: (f32, f32)) {
        self.transforms.push((position, rotation, scale));
    }
    fn draw_rect(
        &mut self,
        rect: (f32, f32, f32, f32),
        color: (f32, f32, f32, f32),
        filled: bool,
        width: f32,
        antialiased: bool,
    ) {
        self.rects.push((rect, color, filled, width, antialiased));
    }
    fn obstacle_host(&mut self) -> &mut dyn ObstacleDrawerHost {
        &mut self.obstacle
    }
    fn function_host(&mut self) -> &mut dyn FunctionDrawerHost {
        &mut self.function
    }
    fn mark_entity_drawer_dirty(&mut self) {
        self.entity_dirty_marks += 1;
    }
    fn clear_effect_drawer_effects(&mut self) {
        self.effect_clears += 1;
        self.effects.clear();
    }
    fn set_axis_drawer_mode(&mut self, mode: AxisMode) {
        self.axis_modes.push(mode);
    }
}

#[derive(Default)]
struct RecordingAxisHost {
    transforms: usize,
    rects: usize,
    lines: usize,
}

impl AxisDrawerHost for RecordingAxisHost {
    fn draw_set_transform(
        &mut self,
        _position: axis_drawer::Vec2,
        _rotation: f32,
        _scale: axis_drawer::Vec2,
    ) {
        self.transforms += 1;
    }
    fn draw_rect(
        &mut self,
        _rect: axis_drawer::Rect2,
        _color: axis_drawer::Color,
        _filled: bool,
        _width: f32,
        _antialiased: bool,
    ) {
        self.rects += 1;
    }
    fn draw_line(
        &mut self,
        _from: axis_drawer::Vec2,
        _to: axis_drawer::Vec2,
        _color: axis_drawer::Color,
        _width: f32,
        _antialiased: bool,
    ) {
        self.lines += 1;
    }
}

#[derive(Default)]
struct RecordingEffectHost {
    queue_redraws: usize,
    transforms: Vec<FxTransform>,
    circles: Vec<((f32, f32), f32, FxColor)>,
    lines: Vec<((f32, f32), (f32, f32), FxColor)>,
    polygons: Vec<(Vec<(f32, f32)>, Vec<FxColor>)>,
}

impl EffectDrawerHost for RecordingEffectHost {
    fn queue_redraw(&mut self) {
        self.queue_redraws += 1;
    }
    fn draw_set_transform(&mut self, transform: FxTransform) {
        self.transforms.push(transform);
    }
    fn draw_circle(
        &mut self,
        center: (f32, f32),
        radius: f32,
        color: FxColor,
        _filled: bool,
        _width: f32,
        _antialiased: bool,
    ) {
        self.circles.push((center, radius, color));
    }
    fn draw_line(
        &mut self,
        from: (f32, f32),
        to: (f32, f32),
        color: FxColor,
        _width: f32,
        _antialiased: bool,
    ) {
        self.lines.push((from, to, color));
    }
    fn draw_polygon(&mut self, points: &[(f32, f32)], colors: &[FxColor]) {
        self.polygons.push((points.to_vec(), colors.to_vec()));
    }
}

#[derive(Default)]
struct RecordingEntityHost {
    next_handle: u64,
    queue_redraws: usize,
    sprites_created: Vec<(u64, u32, EntityChildNode, String, i32, bool)>,
    sprite_updates: Vec<(u64, SpriteTransform, bool)>,
    sprite_vis: Vec<(u64, bool)>,
    labels_created: Vec<(u64, u32, NameLabelContent)>,
    label_updates: Vec<(u64, NameLabelLayout, bool)>,
    label_vis: Vec<(u64, bool)>,
    visible_labels: std::collections::HashMap<u64, bool>,
    freed: Vec<u64>,
    transforms: Vec<(EntVec2, f32, EntVec2)>,
    arcs: Vec<(EntVec2, f64, f64, f64, u32, EntColor, f64, bool)>,
    polygons: Vec<(Vec<EntVec2>, Vec<EntColor>)>,
}

impl EntityDrawerHost for RecordingEntityHost {
    fn queue_redraw(&mut self) {
        self.queue_redraws += 1;
    }
    fn create_sprite(
        &mut self,
        entity_id: u32,
        layer: EntityChildNode,
        texture_path: &str,
        texture_filter: i32,
        flip_v: bool,
    ) -> (u64, u32) {
        self.next_handle += 1;
        let h = self.next_handle;
        self.sprites_created.push((
            h,
            entity_id,
            layer,
            texture_path.to_owned(),
            texture_filter,
            flip_v,
        ));
        (h, 128)
    }
    fn update_sprite(&mut self, handle: u64, transform: SpriteTransform, visible: bool) {
        self.sprite_updates.push((handle, transform, visible));
    }
    fn set_sprite_visible(&mut self, handle: u64, visible: bool) {
        self.sprite_vis.push((handle, visible));
    }
    fn create_name_label(
        &mut self,
        entity_id: u32,
        content: &NameLabelContent,
    ) -> (u64, EntVec2) {
        self.next_handle += 1;
        let h = self.next_handle;
        self.labels_created.push((h, entity_id, content.clone()));
        (h, EntVec2::new(60.0, 18.0))
    }
    fn get_name_label_min_size(&self, _handle: u64) -> EntVec2 {
        EntVec2::new(60.0, 18.0)
    }
    fn update_name_label(&mut self, handle: u64, layout: NameLabelLayout, visible: bool) {
        self.visible_labels.insert(handle, visible);
        self.label_updates.push((handle, layout, visible));
    }
    fn name_label_visible(&self, handle: u64) -> bool {
        self.visible_labels.get(&handle).copied().unwrap_or(true)
    }
    fn set_name_label_visible(&mut self, handle: u64, visible: bool) {
        self.visible_labels.insert(handle, visible);
        self.label_vis.push((handle, visible));
    }
    fn queue_free_node(&mut self, handle: u64) {
        self.freed.push(handle);
    }
    fn draw_set_transform(&mut self, position: EntVec2, rotation: f32, scale: EntVec2) {
        self.transforms.push((position, rotation, scale));
    }
    fn draw_arc(
        &mut self,
        center: EntVec2,
        radius: f64,
        start_angle: f64,
        end_angle: f64,
        point_count: u32,
        color: EntColor,
        width: f64,
        antialiased: bool,
    ) {
        self.arcs.push((
            center,
            radius,
            start_angle,
            end_angle,
            point_count,
            color,
            width,
            antialiased,
        ));
    }
    fn draw_polygon(&mut self, points: &[EntVec2], colors: &[EntColor]) {
        self.polygons.push((points.to_vec(), colors.to_vec()));
    }
}

#[derive(Default)]
struct RecordingInputHost {
    text_reads: std::cell::Cell<usize>,
    text_writes: usize,
    key_ops: Vec<serde_json::Value>,
    text: String,
    root_signals: Vec<&'static str>,
    self_signals: Vec<(&'static str, &'static str)>,
    inserted: Vec<String>,
    editable_ops: Vec<bool>,
    focus_grabs: usize,
    caret_ends: usize,
    accepts: usize,
    redraws: usize,
    deferred: Vec<&'static str>,
    font_sizes: Vec<i32>,
    offset_labels: Vec<String>,
    fx_modes: Vec<FunctionMode>,
    update_cbs: Vec<String>,
    button_cbs: Vec<&'static str>,
}

impl FunctionInputHost for RecordingInputHost {
    fn connect_root_size_changed(&mut self, handler: &'static str) {
        self.root_signals.push(handler);
    }
    fn connect_self_signal(&mut self, signal: &'static str, handler: &'static str) {
        self.self_signals.push((signal, handler));
    }
    fn get_text(&self) -> String {
        self.text_reads.set(self.text_reads.get() + 1);
        self.text.clone()
    }
    fn set_text(&mut self, text: &str) {
        self.text_writes += 1;
        self.text = text.to_owned();
    }
    fn insert_text_at_caret(&mut self, text: &str) {
        self.key_ops.push(serde_json::json!(["insert", text]));
        self.text.push_str(text);
        self.inserted.push(text.to_owned());
    }
    fn set_editable(&mut self, editable: bool) {
        self.editable_ops.push(editable);
    }
    fn grab_focus(&mut self) {
        self.focus_grabs += 1;
    }
    fn move_caret_end(&mut self) {
        self.caret_ends += 1;
    }
    fn accept_event(&mut self) {
        self.key_ops.push(serde_json::json!(["accept"]));
        self.accepts += 1;
    }
    fn queue_redraw(&mut self) {
        self.redraws += 1;
    }
    fn call_deferred(&mut self, method: &'static str) {
        self.key_ops.push(serde_json::json!(["defer", method]));
        self.deferred.push(method);
    }
    fn set_font_size_override(&mut self, font_size: i32) {
        self.font_sizes.push(font_size);
    }
    fn set_offset_label_text(&mut self, text: &str) {
        self.offset_labels.push(text.to_owned());
    }
    fn set_fx_button_icon_mode(&mut self, mode: FunctionMode) {
        self.fx_modes.push(mode);
    }
    fn on_update_callback(&mut self, text: &str) {
        self.update_cbs.push(text.to_owned());
    }
    fn on_button_callback(&mut self, command: &'static str) {
        self.button_cbs.push(command);
    }
}

// ===========================================================================
// 1. GraphwarPlane::init 层级与精确 z_index（三平台逐位验证）
// ===========================================================================

#[test]
fn plane_init_hierarchy_clip_and_relative_z_index() {
    assert_eq!(PLANE_CHILD_CLASSES, ["AxisDrawer", "EntityDrawer", "EffectDrawer"]);
    assert_eq!(Z_OFFSET_AXIS, -1);
    assert_eq!(Z_OFFSET_OBSTACLE, 0);
    assert_eq!(Z_OFFSET_FUNCTION, 1);
    assert_eq!(Z_OFFSET_ENTITY, 2);
    assert_eq!(Z_OFFSET_EFFECT, 3);
    assert_eq!(
        FULL_CANVAS_RECT,
        PixelRect {
            min_x: 0,
            min_y: 0,
            max_x: 1000,
            max_y: 600,
        }
    );

    use serde_json::{json, Value};

    // tools/plane_init_oracle.py checks both x86-64 and arm64 before writing.
    let corpus = include_str!("../fixtures/plane_init_truth.jsonl");
    assert_eq!(corpus.lines().count(), 4);
    for raw in corpus.lines() {
        let row: Value = serde_json::from_str(raw).unwrap();
        let base_z = i32::try_from(row["plane_z"].as_i64().unwrap()).unwrap();
        let mut host = RecordingPlaneHost { next_child: 20, ..Default::default() };
        let mut plane = GraphwarPlaneCore::init(base_z, &mut host);
        let ids = [plane.axis_drawer_handle, plane.entity_drawer_handle, plane.effect_drawer_handle];
        assert_eq!(json!(ids), row["fields"]);
        assert_eq!(json!(host.children_added.iter().map(|c| c.0).collect::<Vec<_>>()), row["created"]);
        assert_eq!(json!([10, u8::from(host.clip_contents[0])]), row["clip"]);
        let full = &plane.partial_updates[0];
        assert_eq!(json!([full.min_x, full.min_y, full.max_x, full.max_y]), row["rect"]);
        assert_eq!(json!(plane.function_drawer.z_index()), row["line_z"]);
        assert!(!plane.obstacle_drawer.is_initialized());
        assert!(plane.function_drawer.get_all_functions().is_empty());
        host.function.next_handle = host.next_child;
        let mut stages = Vec::new();
        for prefix in [0, 1] {
            plane.function_drawer.update_function(
                210, &[(1.0, -3.0)], prefix, 0xff00ff, &mut host.function,
            );
            stages.push([host.children_added.len() + host.function.created.len(), host.function.points.len()]);
        }
        assert_eq!(json!(stages), row["line_stages"]);
        assert_eq!(host.function.created.len(), 1);
        let (line, _, z) = host.function.created[0];
        let mut children = ids.map(|id| [10, id]).to_vec();
        children.push([10, line]);
        assert_eq!(json!(children), row["children"]);
        let mut layers = host.child_z.clone();
        layers.push((line, z));
        assert_eq!(json!(layers), row["z"]);
        assert_eq!(json!(host.function.points.iter().map(|p| p.0).collect::<Vec<_>>()), row["points"]);

        assert_eq!(
            host.children_added
                .iter()
                .map(|(cls, _)| *cls)
                .collect::<Vec<_>>(),
            vec!["AxisDrawer", "EntityDrawer", "EffectDrawer"],
            "init 必须按 Axis -> Entity -> Effect 顺序挂载 3 个 Control 子节点"
        );
        assert_eq!(host.clip_contents, vec![true], "init 必须设置 set_clip_contents(true)");
        assert_eq!(
            host.child_z,
            vec![
                (plane.axis_drawer_handle, base_z - 1),
                (plane.entity_drawer_handle, base_z + 2),
                (plane.effect_drawer_handle, base_z + 3),
            ],
            "子控件相对 z_index 必须为 Axis=z-1, Entity=z+2, Effect=z+3"
        );
        assert_eq!(
            plane.function_drawer.z_index(),
            base_z + 1,
            "FunctionDrawer 的 Line2D z_index 必须为 z+1"
        );
        assert_eq!(
            plane.partial_updates,
            vec![FULL_CANVAS_RECT],
            "init 必须预置满幅脏矩形 (0,0,1000,600)"
        );
    }
}

#[test]
fn plane_ready_on_resized_clear_state_and_update_entities() {
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);

    plane.ready((1000.0, 600.0), &mut host);
    assert_eq!(host.signals, vec![(RESIZED_SIGNAL, RESIZED_HANDLER)]);
    assert_eq!(host.events, PLANE_READY_EVENTS);
    assert_eq!(
        host.child_sizes,
        vec![
            (plane.axis_drawer_handle, (1000.0, 600.0)),
            (plane.entity_drawer_handle, (1000.0, 600.0)),
            (plane.effect_drawer_handle, (1000.0, 600.0)),
        ]
    );
    assert_eq!(plane.partial_updates, vec![FULL_CANVAS_RECT]);

    // 推入局部脏矩形后再触发 on_resized：必须重置回满幅 (0,0,1000,600)，而非 (0,0,0,0)
    plane.on_obstacle_partial_update_event(ENTITY_TAG_A, 1.0, 2.0, 0.5);
    assert_eq!(plane.partial_updates.len(), 2);
    plane.on_resized((800.0, 480.0), &mut host);
    assert_eq!(plane.partial_updates, vec![FULL_CANVAS_RECT]);

    // 创建一条曲线后执行 clear_state：置脏实体、清空特效、queue_free 所有曲线、重置满幅脏矩形
    plane.function_drawer.update_function(
        7,
        &[(0.0, 0.0), (1.0, 1.0)],
        2,
        0x0011_2233,
        host.function_host(),
    );
    assert_eq!(plane.function_drawer.line_count(), 1);
    plane.clear_state(&mut host);
    assert_eq!(host.entity_dirty_marks, 1);
    assert_eq!(host.effect_clears, 1);
    assert_eq!(plane.function_drawer.line_count(), 0);
    assert_eq!(host.function.freed, vec![1]);
    assert_eq!(plane.partial_updates, vec![FULL_CANVAS_RECT]);

    // update_entities 只置脏 EntityDrawer，不动其它状态
    plane.partial_updates.clear();
    plane.update_entities(&mut host);
    assert_eq!(host.entity_dirty_marks, 2);
    assert_eq!(host.effect_clears, 1);
    assert!(plane.partial_updates.is_empty());
}

#[test]
fn plane_obstacle_partial_update_uses_size_ceil_and_tag_gate() {
    // Linux 0x4be41f (GOT 0x9bb288 -> libm::ceil) & Windows 0xcc602 (ceil):
    // size=0.5 -> ceil=1.0 -> r=20 -> 宽 40（旧公式不 ceil 得 20）
    let r_half = obstacle_partial_update_rect(0.0, 0.0, 0.5);
    assert_eq!(
        r_half,
        PixelRect {
            min_x: 480,
            min_y: 280,
            max_x: 520,
            max_y: 320,
        }
    );
    assert_eq!((r_half.width(), r_half.height()), (40, 40));

    // size=1.2 -> ceil=2.0 -> r=40 -> 宽 80
    let r_frac = obstacle_partial_update_rect(5.0, -5.0, 1.2);
    assert_eq!(
        r_frac,
        PixelRect {
            min_x: 560,
            min_y: 160,
            max_x: 640,
            max_y: 240,
        }
    );

    // 整数半径 size=2.0 -> ceil=2.0 -> r=40
    let r_int = obstacle_partial_update_rect(5.0, -5.0, 2.0);
    assert_eq!(r_int, r_frac);

    // 合法 tag 0x28 / 0x29 均入队
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);
    plane.partial_updates.clear();
    plane.on_obstacle_partial_update_event(ENTITY_TAG_A, 0.0, 0.0, 0.5);
    plane.on_obstacle_partial_update_event(ENTITY_TAG_B, 5.0, -5.0, 1.2);
    assert_eq!(plane.partial_updates, vec![r_half, r_frac]);
}

#[test]
#[should_panic]
fn plane_obstacle_partial_update_panics_on_invalid_tag() {
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);
    plane.on_obstacle_partial_update_event(0x27, 0.0, 0.0, 1.0);
}

#[test]
fn plane_process_flushes_every_queued_rect_and_always_queues_redraw() {
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);
    let probe = ObstacleTable::new();
    let table = probe.manager.borrow();
    table.add_obstacle([0.0, 0.0], 1.0);

    // 断线时 0x4b8592 → 0x4b8689，重画并丢弃待刷新矩形。
    assert_eq!(plane.process((1000.0, 600.0), 0, None, &mut host), 0);
    assert_eq!(host.queue_redraws, 1);
    assert!(plane.partial_updates.is_empty());

    // 重新进入对局时的清图事件给出一个全幅矩形。
    plane.on_clear_obstacles_event();
    assert_eq!(plane.process((1000.0, 600.0), 0, Some(&table), &mut host), 1);
    assert_eq!(host.queue_redraws, 2);
    assert_eq!(host.obstacle.creates.len(), 1);
    assert_eq!(host.obstacle.updates.len(), 0);
    assert!(plane.partial_updates.is_empty());

    // 空队列时：仍无条件 queue_redraw，不调 ObstacleDrawer::update
    assert_eq!(plane.process((1000.0, 600.0), 0, Some(&table), &mut host), 0);
    assert_eq!(host.queue_redraws, 3);
    assert_eq!(host.obstacle.updates.len(), 0);

    // 队列含 3 个脏矩形：一帧内必须全部冲完（非硬编码 2 次）
    plane.on_obstacle_partial_update_event(ENTITY_TAG_A, 0.0, 0.0, 0.5);
    plane.on_obstacle_partial_update_event(ENTITY_TAG_B, 2.0, 1.0, 1.0);
    plane.on_obstacle_partial_update_event(ENTITY_TAG_A, -3.0, 4.0, 0.8);
    assert_eq!(plane.process((1000.0, 600.0), 0x0000_0100, Some(&table), &mut host), 3);
    assert_eq!(host.obstacle.updates.len(), 3);
    assert!(plane.partial_updates.is_empty());
    // team_overview 0x100 => flip_x = true => scale = (-1.0, -1.0)
    assert_eq!(host.obstacle.updates[0].5, (-1.0, -1.0));
}

#[test]
fn plane_draw_live_functions_comet_fade_axis_mode_and_disconnect_clear() {
    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(5, &mut host);

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = gw2_rebuild::_scaffold::remote::assemble_remote_modules(queue);
    let functions = modules.borrow().get_module::<GraphwarFunctionManager>().unwrap();
    let mut func_mgr = functions.borrow_mut();
    let mut soldiers = SoldierTable::default();
    let mut colors = GraphwarColorManager::default();
    let mut modes = GraphwarModeManager::with_modes(
        AxisMode::EveryFive,
        FunctionMode::NormalFunction,
        TimeMode::Timer1m,
    );
    let mut tick_handler = GraphwarTickHandler::default();
    tick_handler.set_elapsed_time(std::time::Duration::ZERO);
    tick_handler.sync_to_now();

    // 士兵 10 归属玩家 1（绿色 0x0000ff00）；士兵 20 无归属（触发红色兜底 0x000000ff）
    soldiers.add_soldier(10, 1);
    colors.set_color(1, GraphwarColor::new(0, 200, 100));

    let pts_a = (0..100).map(|i| (i as f64 * 0.1, (i as f64).sin()).into()).collect();
    let pts_b = (0..10).map(|i| (-i as f64 * 0.1, 0.5).into()).collect();
    func_mgr.set_function(10, "sin(x)", Some("sin(x)"));
    func_mgr.set_function_points(10, Some(pts_a));
    func_mgr.set_function_active_tick(10, Some(100));
    func_mgr.set_function(20, "0.5", Some("0.5"));
    func_mgr.set_function_points(20, Some(pts_b));
    func_mgr.set_function_active_tick(20, Some(100));

    // tick = 101 => elapsed = 1.0 => revealed = 30（pts_a 揭 30 点，pts_b 封顶 10 点）
    tick_handler.set_tick(101);
    let ctx = PlaneDrawContext {
        functions: &func_mgr,
        soldiers: &soldiers,
        colors: &colors,
        modes: &modes,
        tick_handler: &tick_handler,
    };
    let appended = plane.draw((1000.0, 600.0), 0, Some(&ctx), &mut host);
    assert_eq!(appended, 30 + 10);

    // 棋盘变换 + 空心黑框
    assert_eq!(host.transforms.len(), 1);
    assert_eq!(host.transforms[0], ((500.0, 300.0), 0.0, (20.0, -20.0)));
    assert_eq!(
        host.rects,
        vec![(
            BOARD_RECT,
            BOARD_COLOR,
            BOARD_FILLED,
            BOARD_WIDTH,
            BOARD_ANTIALIASED
        )]
    );

    // 2 条 Line2D 都以 z_index = base_z + 1 = 6 创建；无归属士兵 20 兜底红色 (1,0,0,1)
    assert_eq!(host.function.created.len(), 2);
    assert!(host.function.created.iter().all(|&(_, _, z)| z == 6));
    let c10 = plane.function_drawer.color_of(10).expect("line 10 color");
    assert_eq!(&c10[..3], &unpack_rgb_color(GraphwarColor::new(0, 200, 100).to_u32())[..3]);
    assert_eq!(c10[3], func_mgr.get_function_fade_on_tick(10, 101) as f32);
    let c20 = plane.function_drawer.color_of(20).expect("line 20 color");
    assert_eq!(
        &c20[..3],
        &unpack_rgb_color(MISSING_OWNER_COLOR_PACKED)[..3],
        "无归属士兵 20 必须兜底红色 (255,0,0)"
    );
    assert_eq!(
        c20[3],
        func_mgr.get_function_fade_on_tick(20, 101) as f32,
        "10 点短曲线在 tick 101 已进入 60 tick 淡出窗第 1 刻（59/60）"
    );

    // 彗星头圆（0x4993c0）：30 点的曲线画满 5 个圆，10 点的曲线画 2 个圆（idx=9, 4）
    assert_eq!(host.function.circles.len(), 5 + 2);

    // AxisMode 同步推送到 AxisDrawer
    assert_eq!(host.axis_modes, vec![AxisMode::EveryFive]);
    assert_eq!(plane.axis_drawer.axis_mode(), AxisMode::EveryFive);

    // 切换 AxisMode 并在断线时调用 draw：必须清空曲线、跳过黑框与 AxisMode 推送
    modes.set_axis_mode(AxisMode::EveryUnit);
    host.rects.clear();
    host.function.freed.clear();
    let appended_disc = plane.draw((1000.0, 600.0), 0, None, &mut host);
    assert_eq!(appended_disc, 0);
    assert_eq!(plane.function_drawer.line_count(), 0);
    assert_eq!(host.function.freed.len(), 2);
    assert!(host.rects.is_empty(), "断线分支不画黑框");
    assert_eq!(host.axis_modes.len(), 1, "断线分支不更新 AxisMode");
}

/// The no-client branch runs after the canvas and every line transform.
#[test]
fn plane_draw_without_client_matches_linux_after_clear_and_reuse() {
    use serde_json::{json, Value};

    let mut host = RecordingPlaneHost::default();
    let mut plane = GraphwarPlaneCore::init(0, &mut host);
    host.function.next_handle = 23;
    let corpus = include_str!("../fixtures/plane_disconnect_truth.jsonl");
    assert_eq!(corpus.lines().count(), 4);
    for (frame, raw) in corpus.lines().enumerate() {
        let row: Value = serde_json::from_str(raw).unwrap();
        let additions: &[(u32, usize)] = match frame {
            0 => &[(210, 1)],
            2 => &[(211, 0), (212, 1)],
            _ => &[],
        };
        for &(id, count) in additions {
            plane.function_drawer.update_function(
                id, &[(4.0, 2.0)], count, 0xff00ff, &mut host.function,
            );
        }
        let before = plane.function_drawer.line_count();
        assert_eq!(json!(before), row["before"]);
        plane.draw((712.25, 427.75), 0, None, &mut host);
        assert_eq!(json!(plane.function_drawer.line_count()), row["after"]);
        assert!(host.rects.is_empty() && host.function.circles.is_empty());
        let ((x, y), rotation, (sx, sy)) = host.transforms.pop().unwrap();
        let mut actions = vec![json!(["canvas", x.to_bits(), y.to_bits(), rotation.to_bits(),
                                     sx.to_bits(), sy.to_bits()])];
        // The order within a hash-table traversal depends on its seed.
        host.function.transforms.sort_by_key(|t| t.0);
        host.function.freed.sort_unstable();
        for (h, pos, width, scale, joint) in host.function.transforms.drain(..) {
            actions.push(json!(["position", h, pos.0.to_bits(), pos.1.to_bits()]));
            actions.push(json!(["width", h, width.to_bits()]));
            actions.push(json!(["scale", h, scale.0.to_bits(), scale.1.to_bits()]));
            actions.push(json!(["joint", h, joint]));
        }
        for h in host.function.freed.drain(..) {
            actions.push(json!(["queue_free", h]));
        }
        actions.push(json!(["clear", before]));
        assert_eq!(json!(actions), row["calls"], "frame {frame}");
    }
}

// ===========================================================================
// 2. FunctionDrawer::draw (0x4993c0 / Win 0x15c030 / arm64 0x3911b4) 真值
// ===========================================================================

#[test]
fn line_reconciliation_frees_the_right_handles_in_bucket_order() {
    #[derive(serde::Deserialize)]
    struct Run {
        extra: Vec<u32>,
        active: Vec<u32>,
        frames: Vec<Frame>,
    }
    #[derive(serde::Deserialize)]
    struct Frame {
        tick: u32,
        keys: Vec<u32>,
        removed: Vec<u32>,
        freed: Vec<u64>,
        kept: Vec<u32>,
    }

    let corpus = include_str!("../fixtures/line_collector.jsonl");
    assert_eq!(corpus.lines().count(), 2);
    for line in corpus.lines() {
        let run: Run = serde_json::from_str(line).unwrap();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = gw2_rebuild::_scaffold::remote::assemble_remote_modules(queue);
        let functions = modules.borrow().get_module::<GraphwarFunctionManager>().unwrap();
        let mut manager = functions.borrow_mut();
        let mut drawer = FunctionDrawerCore::new();
        let mut host = RecordingFunctionHost { next_handle: 23, ..Default::default() };
        for &id in std::iter::once(&210).chain(&run.extra) {
            drawer.update_function(id, &[(1., -3.)], usize::from(id == 210), 0xff00ff, &mut host);
        }
        for id in run.active {
            manager.set_function(id, "raw", Some("x"));
            manager.set_function_points(id, Some(vec![(0., 0.).into(); 214]));
            manager.set_function_active_tick(id, Some(100));
        }
        assert_eq!(run.frames.len(), 3);
        for frame in run.frames {
            // Translate the native key-to-handle pairs to this process's RandomState.
            let order = drawer.get_all_functions();
            assert_eq!(order.len(), frame.keys.len());
            assert!(order.iter().all(|key| frame.keys.contains(key)));
            assert_eq!(frame.removed.len(), frame.freed.len());
            let expected: Vec<_> = order.iter().filter_map(|id| {
                frame.removed.iter().position(|key| key == id).map(|i| frame.freed[i])
            }).collect();
            host.freed.clear();
            drawer.sync_from_function_manager(
                &manager, &SoldierTable::default(), &GraphwarColorManager::default(),
                frame.tick, f64::from(frame.tick) + 0.25, &mut host,
            );
            assert_eq!(host.freed, expected);
            assert_eq!(drawer.line_count(), frame.kept.len());
            for id in frame.kept {
                assert_eq!(drawer.written_points(id), Some(37));
            }
        }
    }
}

/// tools/function_drawer_oracle.py 用一个持续存在的原版表记录五个入口的引擎调用。
#[test]
fn function_drawer_matches_linux_engine_calls() {
    use serde_json::{json, Value};

    let mut host = RecordingFunctionHost::default();
    let mut drawer = FunctionDrawerCore::new();
    drawer.set_z_index(7, &mut host);
    let points: Vec<_> = (0..32)
        .map(|i| (f64::from(i + 1) / 7.0, -f64::from(i + 2) / 11.0))
        .collect();
    let corpus = include_str!("../fixtures/function_drawer_truth.jsonl");
    for (n, raw) in corpus.lines().enumerate() {
        let row: Value = serde_json::from_str(raw).unwrap();
        let mut colors = Vec::new();
        if let Some(prefix) = row["prefix"].as_u64() {
            let added = drawer.update_function(
                210, &points, prefix as usize, row["packed"].as_u64().unwrap() as u32, &mut host,
            );
            assert_eq!(added, row["added"].as_array().unwrap().len(), "step {n}");
        } else {
            drawer.remove_function(210, &mut host);
        }
        let created = host.created.pop();
        assert!(host.created.is_empty());
        assert_eq!(json!(created.map(|v| v.0)), row["create"]);
        assert_eq!(json!(created.map(|v| v.2)), row["z"]);
        if let Some((_, rgba, _)) = created {
            colors.push(rgba.map(f32::to_bits));
        }
        assert_eq!(json!(host.freed.pop()), row["freed"]);
        assert!(host.freed.is_empty());
        let added: Vec<_> = host.points.drain(..).map(|(_, (x, y), index)| {
            assert_eq!(index, -1);
            [x.to_bits(), y.to_bits()]
        }).collect();
        assert_eq!(json!(added), row["added"]);
        let count = drawer.written_points(210);
        assert_eq!(json!(count), row["written"]);

        drawer.update_transform(431.25, 289.75, 34.5, row["flip"].as_bool().unwrap(), &mut host);
        let mut transform = Vec::new();
        for (_, (x, y), w, (sx, sy), joint) in host.transforms.drain(..) {
            transform.extend([x, y, w, sx, sy].map(f32::to_bits));
            transform.push(joint as u32);
        }
        assert_eq!(json!(transform), row["transform"]);
        drawer.update_function_fade(210, (n + 1) as f64 / 23.0, &mut host);
        colors.extend(host.colors.drain(..).map(|(_, rgba)| rgba.map(f32::to_bits)));
        assert_eq!(json!(colors), row["colors"]);

        let indices: Vec<_> = function_drawer::comet_head_samples(count.unwrap_or(0))
            .map(|(i, _)| i).collect();
        assert_eq!(json!(indices), row["indices"]);
        drawer.draw(&mut host);
        let circles: Vec<_> = host.circles.drain(..).map(|((x, y), r, rgba, fill, w, aa)| {
            assert!(fill && !aa);
            let [red, green, blue, alpha] = rgba;
            [x, y, r, w, red, green, blue, alpha].map(f32::to_bits)
        }).collect();
        assert_eq!(json!(circles), row["circles"]);
    }
}

#[test]
fn function_drawer_comet_head_indices_radii_short_curves_and_fade() {
    assert_eq!(DEFAULT_Z_INDEX, 1);
    assert_eq!(LINE_WIDTH, 0.125);
    assert_eq!(LINE_JOINT_MODE_ROUND, 2);
    assert_eq!(COMET_CIRCLE_COUNT, 5);
    assert_eq!(COMET_CIRCLE_RADII, [0.13, 0.12, 0.11, 0.10, 0.09]);
    assert!(COMET_FILLED);
    assert_eq!(COMET_WIDTH, -1.0);
    assert!(!COMET_ANTIALIASED);

    // 短曲线边界：0 -> 0, 1..=5 -> 1, 6..=10 -> 2, 11..=15 -> 3, 16..=20 -> 4, 21+ -> 5
    let color = [0.2, 0.4, 0.8, 1.0];
    for (len, expected_count) in [
        (0usize, 0usize),
        (1, 1),
        (5, 1),
        (6, 2),
        (10, 2),
        (11, 3),
        (15, 3),
        (16, 4),
        (20, 4),
        (21, 5),
        (50, 5),
    ] {
        let pts: Vec<(f32, f32)> = (0..len).map(|i| (i as f32, -(i as f32))).collect();
        let circles = comet_head_circles(&pts, color);
        assert_eq!(circles.len(), expected_count, "len={len}");
        for (i, c) in circles.iter().enumerate() {
            let expected_idx = len - 1 - 5 * i;
            assert_eq!(c.pos, pts[expected_idx], "len={len} i={i}");
            assert_eq!(c.radius, COMET_CIRCLE_RADII[i], "len={len} i={i}");
            assert_eq!(c.color, color);
        }
    }

    // 淡出透明度必须由彗星头自动继承 + set_z_index 更新既有线
    let mut host = RecordingFunctionHost::default();
    let mut fd = FunctionDrawerCore::new();
    let pts: Vec<(f64, f64)> = (0..25).map(|i| (i as f64, i as f64 * 2.0)).collect();
    assert_eq!(fd.update_function(1, &pts, 25, 0x00ff_8040, &mut host), 25);
    assert!(host.points.iter().all(|(_, _, idx)| *idx == ADD_POINT_INDEX));

    assert!(fd.update_function_fade(1, 0.35, &mut host));
    fd.set_z_index(9, &mut host);
    assert_eq!(host.z_updates, vec![(1, 9)]);

    fd.update_transform(500.0, 300.0, 20.0, true, &mut host);
    assert_eq!(
        host.transforms,
        vec![(1, (500.0, 300.0), 0.125, (-20.0, -20.0), 2)]
    );

    let drawn = fd.draw(&mut host);
    assert_eq!(drawn, 5);
    assert_eq!(host.circles.len(), 5);
    for (i, &(pos, r, col, filled, w, aa)) in host.circles.iter().enumerate() {
        assert_eq!(pos, ((24 - 5 * i) as f32, ((24 - 5 * i) * 2) as f32));
        assert_eq!(r, COMET_CIRCLE_RADII[i]);
        assert!((col[3] - 0.35_f32).abs() < 1e-6, "彗星头必须继承淡出 alpha");
        assert!(filled);
        assert_eq!(w, -1.0);
        assert!(!aa);
    }

    // revealed_point_count 边界
    assert_eq!(revealed_point_count(10.0, 10, 100), 0);
    assert_eq!(revealed_point_count(12.5, 10, 100), 75);
    assert_eq!(revealed_point_count(20.0, 10, 100), 100);
    assert_eq!(revealed_point_count(f64::NAN, 10, 100), 0);
}

#[test]
#[should_panic]
fn function_drawer_panics_when_new_len_exceeds_points_len() {
    let mut host = RecordingFunctionHost::default();
    let mut fd = FunctionDrawerCore::new();
    fd.update_function(1, &[(0.0, 0.0)], 2, 0x00ff_ffff, &mut host);
}

// ===========================================================================
// 3. ObstacleDrawerCore 首次全量建图 + 后续局部脏矩形仅改矩形内 alpha
// ===========================================================================

#[test]
fn obstacle_first_upload_and_reuse_match_linux_call_arguments() {
    use serde_json::{json, Value};

    let probe = ObstacleTable::new();
    let table = probe.manager.borrow();
    let rows: Vec<Value> = include_str!("../fixtures/obstacle_lifetime_truth.jsonl")
        .lines().map(|raw| serde_json::from_str(raw).unwrap()).collect();
    assert_eq!(rows.len(), 6);
    for group in rows.chunks_exact(3) {
        let mut host = RecordingObstacleHost::default();
        let mut drawer = ObstacleDrawerCore::new();
        for (index, row) in group.iter().enumerate() {
            let initial = !drawer.is_initialized();
            assert_eq!(json!(initial), row["initial"]);
            let rect = PixelRect { min_x: 2, min_y: 0, max_x: 4, max_y: 0 };
            drawer.update_from_table(
                (500.0, 300.0), &table, rect, row["flip"].as_bool().unwrap(), &mut host,
            );
            assert_eq!(host.creates.len(), 1);
            assert_eq!(host.updates.len(), index);
            if initial {
                assert_eq!(drawer.last_transform(), ((0.0, 0.0), (1.0, 1.0)));
                assert_eq!(row["sizes"], 0);
                assert_eq!(row["transform"], json!([]));
                assert_eq!(row["calls"], json!(["create_from_data", "create_from_image",
                                               "sprite", "set_texture", "add_child"]));
            } else {
                let (_, _, _, _, pos, scale) = host.updates[index - 1];
                assert_eq!(drawer.last_transform(), (pos, scale));
                let transform = [pos, scale].map(|(x, y)| [x.to_bits(), y.to_bits()]);
                assert_eq!(json!(transform), row["transform"]);
                assert_eq!(row["sizes"], 2);
                assert_eq!(row["calls"], json!(["position", "scale", "create_from_data", "update"]));
                assert_ne!(row["uploaded"], row["image"]);
            }
            assert_eq!(row["image"], group[0]["uploaded"]);
            assert_eq!(row["sprite"], group[0]["sprite"]);
            assert_eq!(row["texture"], group[0]["texture"]);
        }
    }
}

#[test]
fn obstacle_craters_blend_in_order_and_a_faint_rim_still_blocks() {
    let probe = ObstacleTable::new();
    let manager = probe.manager.borrow();
    let carve = |first, second, radius, index: usize| {
        manager.data.lock().unwrap().cells.fill(0);
        manager.destroy_obstacle(first, radius);
        let before = manager.data.lock().unwrap().cells[index];
        manager.destroy_obstacle(second, radius);
        let image = manager.get_image();
        ((before, image[index]), image)
    };
    let a = [0.0, 0.0];
    let b = [0.0, 0.05];
    let (ab, mask_ab) = carve(a, b, 0.25, 302_505);
    let (ba, mask_ba) = carve(b, a, 0.25, 302_505);
    assert_eq!(ab, (156, 245));
    assert_eq!(ba, (229, 244));
    assert_eq!(mask_ab.iter().zip(&mask_ba).filter(|(x, y)| x != y).count(), 8);

    let (rim, _) = carve(a, [1.5, 0.0], 0.75, 301_515);
    assert_eq!(rim, (246, 254));
    assert!(probe.is_obstacle(0.765625, 0.0625));
    assert!(!probe.is_obstacle(0.765625, 0.0));
    for byte in 0..=255 {
        manager.data.lock().unwrap().cells[301_515] = byte;
        assert_eq!(probe.is_obstacle(0.765625, 0.0625), byte != 255);
    }

    let (normal, cells) = carve(a, [1.0, 0.0], 0.5, 301_510);
    assert_eq!(normal, (242, 254));
    assert_eq!(cells[300_510], 255);
    let data = gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleData { cells };
    for (x, y, open) in [(0.5, 0.0, true), (0.515625, 0.0625, false)] {
        assert_eq!(probe.is_obstacle(x, y), !open);
        assert_eq!(data.is_obstacle(&Vec2D::new(x, y)), !open);
    }
}

#[test]
fn obstacle_outside_left_edge_only_appears_on_the_next_full_refresh() {
    use gw2_rebuild::graphwar_plane::obstacle_partial_update_rect;

    let probe = ObstacleTable::new();
    let manager = probe.manager.borrow();
    let mut drawer = ObstacleDrawerCore::new();
    let mut host = RecordingObstacleHost::default();
    let size = (1000.0, 600.0);
    let mut refresh = |drawer: &mut ObstacleDrawerCore, rect| {
        drawer.update_from_table(size, &manager, rect, false, &mut host)
    };
    assert_eq!(refresh(&mut drawer, FULL_CANVAS_RECT), 600_000);
    manager.add_obstacle([-26.5, 0.0], 1.0);
    let rect = obstacle_partial_update_rect(-26.5, 0.0, 1.0);
    assert_eq!((rect.min_x, rect.min_y, rect.max_x, rect.max_y), (-50, 280, -10, 320));
    assert!(probe.is_obstacle(-25.0, 0.0));
    assert!(!probe.is_obstacle(-24.935, 0.0));
    let mut expected = vec![255; 600_000];
    for row in 280..=320 {
        expected[1000 * row] = 0;
    }
    assert_eq!(manager.get_image(), expected);
    assert_eq!(refresh(&mut drawer, rect), 0);
    assert!(drawer.pixels().iter().all(|&b| b == 0));
    assert_eq!(refresh(&mut drawer, FULL_CANVAS_RECT), 600_000);
    assert_eq!(host.updates.len(), 2);
    assert!(drawer.pixels().chunks_exact(2).zip(expected).all(|(p, v)| p == [0, !v]));
}

#[test]
fn obstacle_drawer_partial_rect_only_updates_pixels_inside_clipped_inclusive_bounds() {
    let mut host = RecordingObstacleHost::default();
    let mut od = ObstacleDrawerCore::new();
    let probe = ObstacleTable::new();
    let table = probe.manager.borrow();

    let original_refs = std::sync::Arc::strong_count(&table.data);
    host.mask = Some((std::sync::Arc::downgrade(&table.data), original_refs));

    // 首次更新：空掩膜全量建 1,200,000 字节 LA8（L=0, A=0）
    let written_init = od.update_from_table((1000.0, 600.0), &table, FULL_CANVAS_RECT, false, &mut host);
    assert_eq!(written_init, 600_000);
    assert!(od.is_initialized());
    assert_eq!(od.pixels().len(), IMAGE_BYTES);
    assert_eq!(host.creates.len(), 1);
    assert_eq!(host.creates[0].2, IMAGE_FORMAT_LA8);
    assert_eq!(od.pixel_alpha(500, 300), Some(0));

    // 在两个位置各加一个障碍：(0,0) -> (500,300) 与 (10,0) -> (700,300)
    table.add_obstacle([0.0, 0.0], 0.5);
    table.add_obstacle([10.0, 0.0], 0.5);

    // 仅刷新覆盖 (500,300) 的脏矩形（不包含 (700,300)）
    let rect_center = obstacle_partial_update_rect(0.0, 0.0, 0.5); // 480..=520 x 280..=320 => 41*41 = 1681
    let written_partial = od.update_from_table((1000.0, 600.0), &table, rect_center, true, &mut host);
    assert_eq!(written_partial, 41 * 41);
    assert_eq!(host.updates.len(), 1);
    assert_eq!(host.updates[0].4, (500.0, 300.0));
    assert_eq!(host.updates[0].5, (-1.0, -1.0));
    assert_eq!(od.pixel_alpha(500, 300), Some(255), "脏矩形内障碍必须变不透明");
    assert_eq!(od.pixel_alpha(700, 300), Some(0), "脏矩形外像素绝不能被改写");

    // 越界负数/超限矩形必须安全裁剪而不 panic
    let oob_rect = PixelRect {
        min_x: -10,
        min_y: -5,
        max_x: 1,
        max_y: 2,
    };
    let written_oob = od.update_from_table((1000.0, 600.0), &table, oob_rect, false, &mut host);
    assert_eq!(std::sync::Arc::strong_count(&table.data), original_refs);
    assert!(table.data.try_lock().is_ok());
    assert_eq!(written_oob, 2 * 3); // x in 0..=1 (2), y in 0..=2 (3)
}

// ===========================================================================
// 4. EffectDrawerCore（C-05 统一 56 B EffectGroup 生命周期、暂停门与绘制）
// ===========================================================================

#[test]
fn effect_drawer_core_pending_spawn_fast_forward_pause_gate_and_draw() {
    let mut host = RecordingEffectHost::default();
    let mut fx = EffectDrawerCore::new();
    let mut mgr = GraphwarEffectManager::default();
    let probe = ObstacleTable::new();
    let table = probe.manager.borrow();
    let mut tick_handler = GraphwarTickHandler::default();

    // 登记一个将在 tick 100 诞生的爆炸组（Explosion: 80 粒子，delay=10，duration=15，过期临界 100+10+15=125）
    mgr.add_effect(42, [2.0, -1.0], EffectType::Explosion, 100);
    fx.on_effect_info_event(Event::EffectInfo.wire_tag(), 42);
    assert_eq!(fx.pending_effects, vec![42]);

    // tick = 99 < 100：留在 pending，不创建组
    tick_handler.set_tick(99);
    fx.process(true, Some(&mgr), Some(&table), Some(&tick_handler), || 0.25, &mut host);
    assert_eq!(fx.pending_effects, vec![42]);
    assert!(fx.effects.is_empty());
    assert_eq!(host.queue_redraws, 1);

    // tick = 105 >= 100：创建 80 粒子 EffectData (= EffectGroup) 并快进 5/60 s
    tick_handler.set_tick(105);
    fx.process(true, Some(&mgr), Some(&table), Some(&tick_handler), || 0.25, &mut host);
    assert!(fx.pending_effects.is_empty());
    assert_eq!(fx.effects.len(), 1);
    let grp: &EffectData = &fx.effects[&42];
    assert_eq!(grp.particles.len(), 80);
    assert_eq!(grp.fade_start_delay(), 10);
    assert_eq!(grp.fade_duration(), 15);
    // 快进后速度非零的粒子已离开中心点 (2.0, -1.0)
    assert_ne!(grp.particles[0].pos, Vec2D::new(2.0, -1.0));

    // draw：64 个 Phase::Polygon 3 顶点三角形 + 16 个 Phase::CircleSmall 圆
    let emitted = fx.draw((1000.0, 600.0), 0x0000_0100, 105, &mut host);
    assert_eq!(emitted, 80);
    assert_eq!(host.transforms.len(), 1);
    assert_eq!(host.transforms[0].scale, (-20.0, -20.0), "team_mirror 翻 x，y 恒负");
    assert_eq!(host.polygons.len(), 64);
    assert_eq!(host.circles.len(), 16);
    assert_eq!(host.polygons[0].0.len(), 3, "爆炸多边形必须有 3 个真实顶点");

    // tick_event 推进 1/60 s
    let before_x = fx.effects[&42].particles[0].pos.x;
    fx.on_tick_event(106, |p| table.is_obstacle(&p));
    assert_ne!(fx.effects[&42].particles[0].pos.x, before_x);

    // 暂停门：tick = 125（已达 start+delay+duration=125，严格大于不成立），但暂停时不回收！
    tick_handler.set_tick(125);
    tick_handler.pause();
    assert!(tick_handler.is_paused());
    fx.process(true, Some(&mgr), Some(&table), Some(&tick_handler), || 0.25, &mut host);
    assert_eq!(fx.effects.len(), 1, "暂停时必须跳过 retain 回收");

    // 恢复运行后：tick = 125 触发严格大于回收（125 > 125 为假）
    tick_handler.toggle_pause();
    assert!(!tick_handler.is_paused());
    fx.process(true, Some(&mgr), Some(&table), Some(&tick_handler), || 0.25, &mut host);
    assert!(fx.effects.is_empty(), "非暂停时 now == start+delay+duration 必须回收");

    // 断线清空活跃组
    fx.effects.insert(
        99,
        EffectGroup::single_particle(
            Vec2D::new(0.0, 0.0),
            Particle::new(Vec2D::new(0.0, 0.0), 125, 60, Phase::CircleSmall),
            125,
            0,
            60,
        ),
    );
    fx.process(false, None, None, None, || 0.25, &mut host);
    assert!(fx.effects.is_empty());
}

#[test]
#[should_panic]
fn effect_drawer_panics_on_non_effect_info_tag() {
    let mut fx = EffectDrawerCore::new();
    fx.on_effect_info_event(43, 1);
}

// ===========================================================================
// 5. EntityDrawerCore 活体管理器读取、dirty 门控、60 tick 死亡淡出与 AI 偏移三角抑制
// ===========================================================================

#[test]
fn entity_drawer_live_process_death_fade_removal_and_local_human_draw() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let pos_mgr = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
    let mut life = LifeState::default();
    let mut graphics = GraphwarGraphicsManager::default();
    let mut names = GraphwarNameManager::default();
    let mut colors = GraphwarColorManager::default();
    let mut soldiers = SoldierTable::default();
    let mut turns = GraphwarTurnManager::default();
    let mut tick_handler = GraphwarTickHandler::default();
    tick_handler.set_elapsed_time(std::time::Duration::ZERO);
    tick_handler.sync_to_now();
    tick_handler.set_tick(200);
    let textures = TextureCatalog::paths();

    // 玩家 1（本地人类，士兵 101）与 玩家 2（AI，士兵 201），玩家 3（远端，士兵 301 死亡中）
    soldiers.add_soldier(101, 1);
    soldiers.add_soldier(201, 2);
    soldiers.add_soldier(301, 3);
    names.set_name(1, "Alice".into());
    names.set_name(2, "Bot".into());
    names.set_name(3, "Bob".into());
    colors.set_color(1, GraphwarColor::new(10, 20, 30));
    colors.set_color(2, GraphwarColor::new(40, 50, 60));
    colors.set_color(3, GraphwarColor::new(70, 80, 90));
    for sid in [101u32, 201, 301] {
        graphics.set_skin_graphics(sid, "yellow".to_owned());
        graphics.set_face_graphics(sid, "regular_eyes".to_owned());
        graphics.set_hat_graphics(sid, "soldier_helmet".to_owned());
    }
    pos_mgr.borrow().set_position(101, [-5.0, 2.0, 0.8].into());
    pos_mgr.borrow().set_position(201, [5.0, 3.0, 0.8].into());
    pos_mgr.borrow().set_position(301, [0.0, -4.0, 0.8].into());
    life.set_alive(101, true, None);
    life.set_alive(201, true, None);
    life.set_alive(301, true, None);

    turns.set_turn_mode(TurnMode::SimultaneousTurns);
    turns.set_turn(1, 101);
    turns.set_turn(2, 201);
    turns.set_turn(3, 301);

    let mut host = RecordingEntityHost::default();
    let mut ed = EntityDrawerCore::new();
    assert!(ed.dirty);

    // 首次 process_live（dirty=true）：为 3 个存活实体各建 3 个 Sprite2D + 1 个 RichTextLabel
    let positions = pos_mgr.borrow();
    let pctx = EntityProcessContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        show_names: true,
        pos_mgr: &positions,
        life: &life,
        graphics: &graphics,
        names: &names,
        colors: &colors,
        soldiers: &soldiers,
        tick_handler: &tick_handler,
        textures: &textures,
    };
    ed.process_live(&pctx, &mut host);
    assert!(!ed.dirty, "process 末尾必须清 dirty");
    assert_eq!(ed.sprite_node_count(), 9);
    assert_eq!(ed.name_label_count(), 3);
    assert_eq!(host.sprites_created.len(), 9);
    assert!(host
        .sprites_created
        .iter()
        .all(|s| s.4 == SPRITE_TEXTURE_FILTER && s.5 == SPRITE_FLIP_V));
    assert!(host
        .labels_created
        .iter()
        .all(|l| l.2.font_size == 20 && l.2.outline_size == 2));

    // 第二帧 dirty=false：存活精灵与名字标签不应重复 update
    let updates_before = host.sprite_updates.len();
    let label_updates_before = host.label_updates.len();
    ed.process_live(&pctx, &mut host);
    assert_eq!(host.sprite_updates.len(), updates_before);
    assert_eq!(host.label_updates.len(), label_updates_before);

    // 士兵 301 在 tick 200 死亡：先触发 life_info_event 置脏隐藏精灵，随后在 dirty=false 下仍持续淡出名字
    life.set_alive(301, false, Some(200));
    assert!(ed.on_backend_event(ENTITY_READY_EVENTS[1]));
    assert!(!ed.on_backend_event("unrelated_event"));
    assert!(ed.dirty);
    let pctx_dead = EntityProcessContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        show_names: true,
        pos_mgr: &positions,
        life: &life,
        graphics: &graphics,
        names: &names,
        colors: &colors,
        soldiers: &soldiers,
        tick_handler: &tick_handler,
        textures: &textures,
    };
    ed.process_live(&pctx_dead, &mut host);
    assert_eq!(host.sprite_vis.len(), 3, "死亡士兵的 3 个精灵必须被隐藏");
    assert!(!ed.dirty);

    // tick 230（已过 30 tick，dirty=false！）：名字标签仍必须无条件更新为 alpha = 0.5
    tick_handler.set_tick(230);
    let pctx_fade = EntityProcessContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        show_names: true,
        pos_mgr: &positions,
        life: &life,
        graphics: &graphics,
        names: &names,
        colors: &colors,
        soldiers: &soldiers,
        tick_handler: &tick_handler,
        textures: &textures,
    };
    ed.process_live(&pctx_fade, &mut host);
    let last_label = host.label_updates.last().expect("death fade label update");
    assert!((last_label.1.modulate.a - 0.5).abs() < 1e-6);
    assert!(last_label.2);

    // tick 260（达到 DEATH_FADE_TICKS = 60）：隐藏死亡名字标签
    tick_handler.set_tick(200 + DEATH_FADE_TICKS);
    let pctx_gone = EntityProcessContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        show_names: true,
        pos_mgr: &positions,
        life: &life,
        graphics: &graphics,
        names: &names,
        colors: &colors,
        soldiers: &soldiers,
        tick_handler: &tick_handler,
        textures: &textures,
    };
    ed.process_live(&pctx_gone, &mut host);
    assert_eq!(host.label_vis.last().copied().map(|(_, v)| v), Some(false));

    // draw_live：101（本地人类，活+当回合）画 3 箭头 + 3 弧；201（AI，即使在 local_players 也禁止画箭头！）只画 3 弧；301（死）不画
    let dctx = EntityDrawContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        pos_mgr: &positions,
        life: &life,
        turns: &turns,
        soldiers: &soldiers,
        colors: &colors,
        local_players: &[1, 2],
        ai_players: &[2],
        pending_fire: &[201],
        tick_handler: &tick_handler,
    };
    let prims = ed.draw_live(&dctx, &mut host);
    assert_eq!(prims, 3 + 3 + 3, "101 画 3 箭头+3 弧，201 画 3 弧，301 死不画");
    assert_eq!(host.polygons.len(), 3, "只有本地人类玩家 101 画 3 个偏移三角");
    assert_eq!(host.arcs.len(), 6, "101 与 201 共 6 段弧");
    assert!(ed.turn_start_tick(101).is_some());

    drop(positions);
    // 移除实体 301：4 个子节点（3 sprite + 1 name label）必须被 queue_free
    let freed_before = host.freed.len();
    pos_mgr.borrow_mut().handle_entity_removed_event(
        &gw2_rebuild::graphwar_event::GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 301,
        }),
    );
    let pctx_rem = EntityProcessContext {
        size: EntVec2::new(1000.0, 600.0),
        team_overview: 0,
        show_names: true,
        pos_mgr: &pos_mgr.borrow(),
        life: &life,
        graphics: &graphics,
        names: &names,
        colors: &colors,
        soldiers: &soldiers,
        tick_handler: &tick_handler,
        textures: &textures,
    };
    ed.process_live(&pctx_rem, &mut host);
    assert_eq!(host.freed.len() - freed_before, 4);
    assert_eq!(ed.sprite_node_count(), 6);
    assert_eq!(ed.name_label_count(), 2);
}

// ===========================================================================
// 6. AxisDrawerCore 活体 ModeManager 读取
// ===========================================================================

#[test]
fn axis_drawer_core_syncs_from_mode_manager_and_draws_exact_counts() {
    let mut modes = GraphwarModeManager::with_modes(
        AxisMode::NoAxis,
        FunctionMode::NormalFunction,
        TimeMode::Timer1m,
    );
    let mut axis = AxisDrawerCore::new();
    assert_eq!(axis.axis_mode(), AxisMode::EveryUnit);

    for (mode, expected_lines) in [
        (AxisMode::NoAxis, 0usize),
        (AxisMode::OnlyMain, 2),
        (AxisMode::EveryFive, 20),
        (AxisMode::EveryUnit, 102),
    ] {
        modes.set_axis_mode(mode);
        assert_eq!(axis.sync_from_mode_manager(&modes), mode);
        let mut host = RecordingAxisHost::default();
        axis.draw(axis_drawer::Vec2::new(1000.0, 600.0), &mut host);
        assert_eq!(host.transforms, 1);
        assert_eq!(host.rects, 1);
        assert_eq!(host.lines, expected_lines);
    }
}

// ===========================================================================
// 7. GraphwarFunctionInput（OffsetLabel / FxTextureButton / editable / gui_input / C-07）
// ===========================================================================

#[test]
fn function_input_offset_label_scientific_threshold_and_trailing_space() {
    assert_eq!(OFFSET_SCIENTIFIC_THRESHOLD, 100_000.0);
    assert_eq!(OFFSET_EMPTY_TEXT, " ");

    // DiffEq / 无坐标 / 无队伍 => 恒返回单空格 " "
    assert_eq!(
        format_offset_label(
            "x",
            Some([1.0, 2.0, 0.8].into()),
            Some(GraphwarTeam::Team1),
            FunctionMode::DiffEqFunction
        ),
        " "
    );
    assert_eq!(
        format_offset_label("x", None, Some(GraphwarTeam::Team1), FunctionMode::NormalFunction),
        " "
    );
    assert_eq!(
        format_offset_label("x", Some([1.0, 2.0, 0.8].into()), None, FunctionMode::NormalFunction),
        " "
    );

    // Normal 模式 Team1 (flip=false): f(x)=x, pos=(1.0, 2.5) => c = 2.5 - 1.0 = +1.5 => " + 1.500 "
    assert_eq!(
        format_offset_label(
            "x",
            Some([1.0, 2.5, 0.8].into()),
            Some(GraphwarTeam::Team1),
            FunctionMode::NormalFunction
        ),
        " + 1.500 "
    );
    // Team2 (flip=true): f(-x) = -1.0, pos=(1.0, 2.5) => c = 2.5 - (-1.0) = +3.5 => " + 3.500 "
    assert_eq!(
        format_offset_label(
            "x",
            Some([1.0, 2.5, 0.8].into()),
            Some(GraphwarTeam::Team2),
            FunctionMode::NormalFunction
        ),
        " + 3.500 "
    );

    // 阈值精确比较（严格大于 100_000.0 才切科学计数法，Windows 0x367be ucomisd + jbe）
    assert_eq!(
        format_offset_label(
            "-100000",
            Some([0.0, 0.0, 0.8].into()),
            Some(GraphwarTeam::Team1),
            FunctionMode::NormalFunction
        ),
        " + 100000.000 "
    );
    assert_eq!(
        format_offset_label(
            "-100001",
            Some([0.0, 0.0, 0.8].into()),
            Some(GraphwarTeam::Team1),
            FunctionMode::NormalFunction
        ),
        " + 1.0e5 "
    );
    assert_eq!(
        format_offset_label(
            "250000",
            Some([0.0, 0.0, 0.8].into()),
            Some(GraphwarTeam::Team1),
            FunctionMode::NormalFunction
        ),
        " - 2.5e5 "
    );
}

#[test]
fn function_input_missing_formula_clears_without_comparing_or_redrawing_first() {
    let mut turns = GraphwarTurnManager::default();
    turns.set_turn_mode(TurnMode::SequentialTurns);
    turns.set_turn(1, 10);
    let mut soldiers = SoldierTable::default();
    soldiers.add_soldier(10, 1);
    let modes = GraphwarModeManager::with_modes(
        AxisMode::EveryFive,
        FunctionMode::NormalFunction,
        TimeMode::Timer1m,
    );
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = gw2_rebuild::_scaffold::remote::assemble_remote_modules(queue);
    let functions = modules.borrow().get_module::<GraphwarFunctionManager>().unwrap();
    for stored in [false, true] {
        if stored {
            functions.borrow_mut().set_function(10, "", None);
        }
        let functions = functions.borrow();
        assert_eq!(functions.get_function_text(10).as_deref(), stored.then_some(""));
        for local in [false, true] {
            let ctx = FunctionInputProcessContext {
                game_state: 2,
                turn_number: 7,
                turns: &turns,
                soldiers: &soldiers,
                functions: &functions,
                modes: &modes,
                local_players: if local { &[1] } else { &[] },
                ai_players: &[],
            };
            for initial in ["", "draft"] {
                let mut host = RecordingInputHost { text: initial.into(), ..Default::default() };
                let mut core = FunctionInputCore::new();
                core.process(&ctx, &mut host);
                assert_eq!(host.text, "");
                assert_eq!(host.text_reads.get(), usize::from(stored));
                assert_eq!(host.text_writes, usize::from(!stored || !initial.is_empty()));
                let first_redraw = stored && !initial.is_empty();
                assert_eq!(host.redraws, usize::from(first_redraw) + usize::from(!local));
                assert_eq!(host.focus_grabs, usize::from(local));
                assert_eq!(host.caret_ends, usize::from(!local));
                assert_eq!(host.deferred, [REFRESH_METHOD]);
                if local {
                    host.text = "draft".into();
                    core.process(&ctx, &mut host);
                    assert_eq!(host.text, "draft");
                    assert_eq!(host.text_reads.get(), usize::from(stored));
                    assert_eq!(host.deferred, [REFRESH_METHOD]);
                }
            }
        }
    }
}

#[test]
fn function_input_ready_submit_process_editable_gating_and_fx_button_sync() {
    let mut core = FunctionInputCore::new();
    let mut host = RecordingInputHost::default();
    host.text = "sin(x)".into();

    // ready：连 root.size_changed + update_sizes + 自连两条文本信号
    core.ready(300.0, 1200.0, &mut host);
    assert_eq!(host.root_signals, vec!["on_size_changed"]);
    assert_eq!(
        host.self_signals,
        vec![
            ("text_changed", "on_text_change"),
            ("text_submitted", "on_text_submitted"),
        ]
    );
    assert_eq!(host.font_sizes, vec![40]); // 1200 / 30 = 40

    // on_text_submitted：原样派发 "fire" 并 grab_focus()
    core.on_text_submitted(" s in ( x ) ", &mut host);
    assert_eq!(host.button_cbs, vec!["fire"]);
    assert_eq!(host.focus_grabs, 1);

    // 搭建活体管理器测 process 与 force_update_cb
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let pos_mgr = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
    pos_mgr.borrow().set_position(10, [1.0, 2.5, 0.8].into());
    let mut soldiers = SoldierTable::default();
    soldiers.add_soldier(10, 1);
    soldiers.add_soldier(20, 2);
    let mut teams = GraphwarTeamManager::default();
    teams.add_to_team(1, GraphwarTeam::Team1);
    teams.add_to_team(2, GraphwarTeam::Team2);
    let mut modes = GraphwarModeManager::with_modes(
        AxisMode::EveryFive,
        FunctionMode::NormalFunction,
        TimeMode::Timer1m,
    );
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = gw2_rebuild::_scaffold::remote::assemble_remote_modules(queue);
    let functions = modules.borrow().get_module::<GraphwarFunctionManager>().unwrap();
    let mut func_mgr = functions.borrow_mut();
    func_mgr.set_function(10, "x+1", None);
    func_mgr.set_function(20, "cos(x)", None);

    let mut turns = GraphwarTurnManager::default();
    turns.set_turn_mode(TurnMode::SequentialTurns);

    // 场景 A：远端/AI 回合（士兵 20）=> 同步对方文本、editable=false、move_caret_end、deferred force_update_cb
    turns.set_turn(2, 20);
    let pctx_remote = FunctionInputProcessContext {
        game_state: 2,
        turn_number: 1,
        turns: &turns,
        soldiers: &soldiers,
        functions: &func_mgr,
        modes: &modes,
        local_players: &[1, 2],
        ai_players: &[2], // 玩家 2 是 AI！
    };
    core.process(&pctx_remote, &mut host);
    assert_eq!(host.fx_modes, vec![FunctionMode::NormalFunction]);
    assert_eq!(host.text, "cos(x)");
    assert_eq!(host.editable_ops, vec![false]);
    assert_eq!(host.caret_ends, 1);
    assert_eq!(host.deferred, vec![REFRESH_METHOD]);

    // 场景 B：本地人类玩家 1 回合，但 game_state != 2（例如等待中）=> 不开放编辑
    turns.set_turn(1, 10);
    let pctx_not_playing = FunctionInputProcessContext {
        game_state: 1,
        turn_number: 2,
        turns: &turns,
        soldiers: &soldiers,
        functions: &func_mgr,
        modes: &modes,
        local_players: &[1],
        ai_players: &[],
    };
    host.editable_ops.clear();
    core.process(&pctx_not_playing, &mut host);
    assert!(host.editable_ops.is_empty());
    assert_eq!(host.fx_modes.len(), 1, "模式未变不应重复刷 FxTextureButton 图标");

    // 场景 C：本地人类玩家 1 进入 Playing(2) 新回合 2 + 模式切 DiffEq => 刷图标、false->true、grab_focus
    modes.set_function_mode(FunctionMode::DiffEqFunction);
    let pctx_local_new = FunctionInputProcessContext {
        game_state: 2,
        turn_number: 2,
        turns: &turns,
        soldiers: &soldiers,
        functions: &func_mgr,
        modes: &modes,
        local_players: &[1],
        ai_players: &[],
    };
    core.process(&pctx_local_new, &mut host);
    assert_eq!(
        host.fx_modes,
        vec![FunctionMode::NormalFunction, FunctionMode::DiffEqFunction]
    );
    assert_eq!(host.text, "x+1");
    assert_eq!(host.editable_ops, vec![false, true]);
    assert_eq!(host.focus_grabs, 2);

    // 同一回合第 2 帧：不再重复重置 editable / focus
    host.editable_ops.clear();
    core.process(&pctx_local_new, &mut host);
    assert!(host.editable_ops.is_empty());
    assert_eq!(host.focus_grabs, 2);

    // 未登记的士兵即使有 TurnInfo 和 FunctionInfo 也不能提供输入框目标。
    turns.set_turn(1, 101);
    func_mgr.set_function(101, "9", None);
    host.deferred.clear();
    core.process(&FunctionInputProcessContext {
        game_state: 2, turn_number: 3, turns: &turns, soldiers: &soldiers,
        functions: &func_mgr, modes: &modes, local_players: &[1], ai_players: &[],
    }, &mut host);
    assert_eq!(host.text, "x+1");
    assert_eq!(host.editable_ops, vec![false]);
    assert!(host.deferred.is_empty());
    assert_eq!(core.last_turn_number, Some(2));

    let refresh = |active_soldier, teams: &GraphwarTeamManager, modes: &GraphwarModeManager,
                   core: &mut FunctionInputCore, host: &mut RecordingInputHost| {
        core.force_update_cb(&FunctionInputForceUpdateContext {
            text: "x",
            input_width: 300.0,
            viewport_width: 1200.0,
            active_soldier,
            pos_mgr: Some(&pos_mgr.borrow()),
            teams: Some(teams),
            modes: Some(modes),
        }, host)
    };
    // 队伍表按士兵编号而非所属玩家编号查询。缺士兵时连标签也不写。
    teams.add_to_team(10, GraphwarTeam::Team2);
    assert_eq!(refresh(Some(10), &teams, &modes, &mut core, &mut host), " ");
    modes.set_function_mode(FunctionMode::NormalFunction);
    assert_eq!(refresh(Some(10), &teams, &modes, &mut core, &mut host), " + 3.500 ");
    let writes = host.offset_labels.len();
    assert_eq!(refresh(None, &teams, &modes, &mut core, &mut host), " + 3.500 ");
    assert_eq!(host.offset_labels.len(), writes);
    teams.add_to_team(10, GraphwarTeam::Team1);
    assert_eq!(refresh(Some(10), &teams, &modes, &mut core, &mut host), " + 1.500 ");
    teams = GraphwarTeamManager::default();
    teams.add_to_team(1, GraphwarTeam::Team1);
    assert_eq!(refresh(Some(10), &teams, &modes, &mut core, &mut host), " ");
    assert_eq!(host.offset_labels.last().map(String::as_str), Some(" "));
}

#[test]
fn function_input_gui_input_all_43_folds_dead_caret_and_c07_arrow_keys() {
    assert_eq!(CIRCUMFLEX_SUPERSCRIPT_FOLDS.len(), 43);
    assert!(!HAS_ARROW_KEY_HISTORY_NAVIGATION);

    // 死键 '^'（key_label = 94, unicode = 0）=> 插入 "^"
    assert_eq!(
        gui_input_key_action(true, false, KEY_LABEL_CARET, 0),
        Some("^".to_owned())
    );
    // 抬起或回声事件一律忽略
    assert_eq!(gui_input_key_action(false, false, KEY_LABEL_CARET, 0), None);
    assert_eq!(gui_input_key_action(true, true, KEY_LABEL_CARET, 0), None);

    // 全 43 项（表 1 的 28 项 + 表 2 的 12 项 + 直接比较 3 项）均按模板 "^{}" 插入
    for &(uni, ascii) in &CIRCUMFLEX_SUPERSCRIPT_FOLDS {
        assert_eq!(
            gui_input_key_action(true, false, 0, uni as u32),
            Some(format!("^{ascii}")),
            "U+{:04X} 应折成 ^{ascii}",
            uni as u32
        );
    }

    // 特别验证旧表漏掉的表 2 上标与 3 项直接比较
    assert_eq!(gui_input_key_action(true, false, 0, '⁰' as u32), Some("^0".into()));
    assert_eq!(gui_input_key_action(true, false, 0, '⁴' as u32), Some("^4".into()));
    assert_eq!(gui_input_key_action(true, false, 0, '⁽' as u32), Some("^(".into()));
    assert_eq!(gui_input_key_action(true, false, 0, '⁾' as u32), Some("^)".into()));
    assert_eq!(gui_input_key_action(true, false, 0, '˙' as u32), Some("^.".into()));
    assert_eq!(gui_input_key_action(true, false, 0, 'Ẑ' as u32), Some("^Z".into()));
    assert_eq!(gui_input_key_action(true, false, 0, 'ẑ' as u32), Some("^z".into()));

    // C-07 上下方向键（Godot KEY_UP=4194320, KEY_DOWN=4194322, unicode=0）：完全不拦截
    let mut core = FunctionInputCore::new();
    let mut host = RecordingInputHost::default();
    assert!(!core.gui_input(true, false, 4_194_320, 0, &mut host));
    assert!(!core.gui_input(true, false, 4_194_322, 0, &mut host));
    assert_eq!(host.accepts, 0);
    assert!(host.inserted.is_empty());

    // 命中 '²' 时插入 "^2"、call_deferred("force_update_cb")、accept_event()
    assert!(core.gui_input(true, false, 0, '²' as u32, &mut host));
    assert_eq!(host.inserted, vec!["^2".to_owned()]);
    assert_eq!(host.deferred, vec![REFRESH_METHOD]);
    assert_eq!(host.accepts, 1);

    // 确认模块导出名称完整
    let _ = (
        entity_drawer::DEATH_FADE_TICKS,
        function_drawer::LINE_WIDTH,
        effect_drawer::TICKS_PER_SECOND,
        graphwar_plane::FULL_CANVAS_RECT,
        graphwar_function_input::OFFSET_SCIENTIFIC_THRESHOLD,
    );
}

/// 0x4fedc0. Observe call order, including the absence of a refresh on misses.
/// The trace also marks the entry to 0x4f4320, one level above the Godot sinks.
#[test]
fn function_input_gui_dispatch_matches_linux_elf() {
    use serde_json::{json, Value};

    let mut core = FunctionInputCore::new();
    for line in include_str!("../fixtures/function_input_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut host = RecordingInputHost::default();
        let accepted = row["key"] == true && core.gui_input(
            row["pressed"].as_bool().unwrap(),
            row["echo"].as_bool().unwrap(),
            row["label"].as_u64().unwrap() as u32,
            row["unicode"].as_u64().unwrap() as u32,
            &mut host,
        );
        let mut ops = row["ops"].as_array().unwrap().clone();
        assert_eq!(accepted, !ops.is_empty(), "{line}");
        if accepted {
            assert_eq!(ops.remove(0), json!(["insert_text_at_caret"]));
        }
        assert_eq!(host.key_ops, ops, "{line}");
        assert_eq!(host.redraws, 0, "{line}");
    }
}

#[path = "support/entity_drawers.rs"]
mod entity_drawers;
