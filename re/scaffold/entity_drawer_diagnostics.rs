use crate::_scaffold::entity_drawer_model::ENTITY_CHILD_NODES;
use crate::_scaffold::re_meta::entity_drawer::EntityChildNode;
// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use {
    crate::graphwar_event_queue::GraphwarEventQueue,
    crate::graphwar_texture_loader::{TextureCatalog, TextureKind},
    crate::graphwar_turn_manager::GraphwarTurnManager,
    crate::_scaffold::re_meta::player_showcase::{DEFAULT_FACE, DEFAULT_HAT, DEFAULT_SKIN},
    godot::classes::image::Format,
    godot::classes::{FileAccess, Image, ImageTexture, ResourceLoader, Texture2D},
    std::cell::RefCell,
    std::collections::BTreeMap,
    std::rc::Rc,
};

use crate::_scaffold::re_meta::graphwar_graphics_manager::GraphicsKind;
use crate::graphwar_event as ge;
use crate::_scaffold::live_runtime::{get_all_positions_sorted, positions_sorted};
use crate::_scaffold::re_meta::graphwar_life_manager::MISSING_STATE;
use crate::graphwar_plane_pos_manager::PosDef;
use crate::graphwar_turn_manager::{TurnHolder, TurnMode};

/// Edge length in pixels for generated solid-color fallback textures when asset files are absent.
pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

/// Default directory containing extracted texture assets.
pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

/// Asset manifest filename checked by `assets_available`.
pub const ASSETS_MANIFEST: &str = "MANIFEST.tsv";

/// Total primitive count emitted per local human on-turn soldier (3 arcs + 3 arrows).
pub const RING_PRIMITIVES_PER_ENTITY: usize = 6;

/// Projects board coordinates into control pixels using [`entity_drawer::sprite_transform`].
pub fn ring_center_px(size: BoardVec2, packed: u32, board: BoardVec2) -> BoardVec2 {
    entity_drawer::sprite_transform(size, packed, 1, board.x, board.y).position
}

/// Returns pixels per board unit (`size.x / 50.0`).
pub fn ring_canvas_scale(size: BoardVec2) -> f64 {
    (size.x as f32 / entity_drawer::PIXELS_PER_UNIT_DIVISOR) as f64
}

/// Default packed RGB color (opaque red) used by standalone ring previews when no entity color is bound.
pub const DEFAULT_TEAM_COLOR: i64 = 0x0000_00ff;

/// Cosmetic texture names (`skin`, `face`, `hat`) for standalone preview entities.
#[derive(Clone, Debug, PartialEq, Eq)]
struct EntityLook {
    skin: String,
    face: String,
    hat: String,
}

impl EntityLook {
    fn default_look() -> Self {
        Self {
            skin: DEFAULT_SKIN.to_string(),
            face: DEFAULT_FACE.to_string(),
            hat: DEFAULT_HAT.to_string(),
        }
    }

    fn name_for(&self, kind: EntityChildNode) -> Option<&str> {
        match kind {
            EntityChildNode::SkinSprite => Some(&self.skin),
            EntityChildNode::FaceSprite => Some(&self.face),
            EntityChildNode::HatSprite => Some(&self.hat),
            EntityChildNode::NameLabel => None,
        }
    }
}

fn texture_kind(kind: EntityChildNode) -> Option<TextureKind> {
    match kind {
        EntityChildNode::SkinSprite => Some(TextureKind::Skin),
        EntityChildNode::FaceSprite => Some(TextureKind::Face),
        EntityChildNode::HatSprite => Some(TextureKind::Hat),
        EntityChildNode::NameLabel => None,
    }
}

/// Solid RGBA fallback colors for `[Skin, Face, Hat]` layers when unpacked assets are unavailable.
const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
    (0.93, 0.76, 0.62, 1.0),
    (1.00, 1.00, 1.00, 1.0),
    (0.20, 0.32, 0.62, 1.0),
];

/// Builds an `edge x edge` solid-color `ImageTexture` from normalized RGBA components.
fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>> {
    let edge = edge.max(1);
    let bytes_per_pixel = 4usize;
    let pixel_count = (edge as usize) * (edge as usize);

    let channel = |v: f32| -> u8 { (v.clamp(0.0, 1.0) * 255.0 + 0.5) as u8 };
    let pixel = [
        channel(rgba.0),
        channel(rgba.1),
        channel(rgba.2),
        channel(rgba.3),
    ];

    let mut data = PackedByteArray::new();
    data.resize(pixel_count * bytes_per_pixel);
    for i in 0..pixel_count {
        for (k, &b) in pixel.iter().enumerate() {
            data[i * bytes_per_pixel + k] = b;
        }
    }

    let image = Image::create_from_data(edge, edge, false, Format::RGBA8, &data)?;
    let texture = ImageTexture::create_from_image(&image)?;
    Some(texture.upcast::<Texture2D>())
}

fn layer_color(texture_method: &str) -> (f32, f32, f32, f32) {
    let index = ENTITY_CHILD_NODES
        .iter()
        .filter(|k| k.is_sprite())
        .position(|k| k.texture_method() == Some(texture_method));
    let index = match index {
        Some(i) if i < LAYER_COLORS.len() => i,
        _ => 0,
    };
    LAYER_COLORS[index]
}

/// Loads a `Texture2D` from `assets_root` if any candidate file exists, avoiding engine error logs on missing assets.
fn load_asset_texture(assets_root: &str, res_path: &str) -> Option<(String, Gd<Texture2D>)> {
    if assets_root.is_empty() {
        return None;
    }
    for candidate in asset_candidates(assets_root, res_path) {
        let path = GString::from(candidate.as_str());
        if !FileAccess::file_exists(&path) {
            continue;
        }
        let mut loader = ResourceLoader::singleton();
        let Some(resource) = loader.load(&path) else {
            continue;
        };
        if let Ok(texture) = resource.try_cast::<Texture2D>() {
            return Some((candidate, texture));
        }
    }
    None
}

/// Standalone display state for headless/preview checks when no live backend is attached.
struct EntityDisplay {
    ring_color: Option<entity_drawer::Color>,
    look: EntityLook,
    board: BoardVec2,
    name: GString,
    dead_ticks: Option<u32>,
}

/// Explicit ring parameters used by standalone diagnostic nodes without a live client.
#[derive(Clone, Copy, Debug)]
struct PrepRing {
    board: BoardVec2,
    pos_radius: f64,
    v: f64,
    base: Option<f64>,
}

/// Cached `LifeManager` and `TurnManager` handles for standalone draw-gate verification.
#[derive(Clone)]
struct GateManagers {
    life: Rc<RefCell<LifeState>>,
    turn: Rc<RefCell<GraphwarTurnManager>>,
    sequential_fallback: bool,
}

impl GateManagers {
    fn use_sequential_fallback(&self, data: &crate::graphwar_turn_manager::GraphwarTurnData) -> bool {
        self.sequential_fallback && data.mode.is_sequential() && data.rotation.0.is_empty()
    }

    fn current_players(&self) -> Vec<u32> {
        let turn = self.turn.borrow();
        let data = turn.data.lock().unwrap();
        if self.use_sequential_fallback(&data) {
            return data.players.keys().copied().collect();
        }
        data.get_current_turn_players()
    }

    fn current_soldiers(&self) -> Vec<u32> {
        let turn = self.turn.borrow();
        let data = turn.data.lock().unwrap();
        if self.use_sequential_fallback(&data) {
            return data
                .players
                .values()
                .filter_map(|holder| holder.soldiers.get(holder.current).copied())
                .collect();
        }
        data.get_current_turn_soldiers()
    }

    fn is_on_turn(&self, entity_id: i64) -> bool {
        let Ok(id) = u32::try_from(entity_id) else {
            return false;
        };
        if self.current_soldiers().contains(&id) {
            return true;
        }
        self.current_players().contains(&id)
    }

    fn passes(&self, entity_id: i64) -> bool {
        let Ok(id) = u32::try_from(entity_id) else {
            return false;
        };
        if self.life.borrow().get_alive(id) == Some(false) {
            return false;
        }
        self.is_on_turn(entity_id)
    }
}

/// Recorded single-precision `draw_arc` arguments captured for diagnostic assertions.
#[derive(Clone, Copy, Debug)]
struct ArcRecord {
    center: (f32, f32),
    radius: f32,
    start_angle: f32,
    end_angle: f32,
    point_count: i32,
    width: f32,
    antialiased: bool,
    color: (f32, f32, f32, f32),
}

struct EntityDiagnostics {
    show_names: bool,
    team_color: i64,
    team_overview: i64,
    texture_size: i64,
    assets_root: GString,
    pos_table_enabled: bool,
    gate_query_enabled: bool,
    show_ring_arrows: bool,
    entities: BTreeMap<i64, EntityDisplay>,
    loader: TextureCatalog,
    textures: BTreeMap<(u8, String), Gd<Texture2D>>,
    loaded_textures: i64,
    fallback_textures: i64,
    missing_assets: Vec<String>,
    prep: BTreeMap<i64, PrepRing>,
    pos_manager: Rc<RefCell<GraphwarPlanePosManager>>,
    gate_managers: Option<GateManagers>,
    gate_source: &'static str,
    gate_queried: i64,
    last_drawn_ids: Vec<i64>,
    draw_calls: i64,
    arc_total: i64,
    polygon_total: i64,
    last_arcs: Vec<ArcRecord>,
    last_polys: Vec<Vec<Vector2>>,
    last_transform: [f64; 4],
    ready_calls: i64,
    process_calls: i64,
    resized_calls: i64,
    kernel_subscriptions: i64,
    kernel_pumps: i64,
    kernel_events: i64,
    kernel_pulls: i64,
    kernel_pulled: i64,
    kernel_graphics_applied: i64,
    kernel_last_tags: Vec<i64>,
}

impl Default for EntityDiagnostics {
    fn default() -> Self {
        Self {
            show_names: true,
            team_color: DEFAULT_TEAM_COLOR,
            team_overview: 0,
            texture_size: DEFAULT_TEXTURE_SIZE as i64,
            assets_root: GString::from(DEFAULT_ASSETS_ROOT),
            pos_table_enabled: true,
            gate_query_enabled: true,
            show_ring_arrows: true,
            entities: BTreeMap::new(),
            loader: TextureCatalog::paths(),
            textures: BTreeMap::new(),
            loaded_textures: 0,
            fallback_textures: 0,
            missing_assets: Vec::new(),
            prep: BTreeMap::new(),
            pos_manager: GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(
                GraphwarEventQueue::new(),
            ))),
            gate_managers: None,
            gate_source: "prep",
            gate_queried: 0,
            last_drawn_ids: Vec::new(),
            draw_calls: 0,
            arc_total: 0,
            polygon_total: 0,
            last_arcs: Vec::new(),
            last_polys: Vec::new(),
            last_transform: [0.0; 4],
            ready_calls: 0,
            process_calls: 0,
            resized_calls: 0,
            kernel_subscriptions: 0,
            kernel_pumps: 0,
            kernel_events: 0,
            kernel_pulls: 0,
            kernel_pulled: 0,
            kernel_graphics_applied: 0,
            kernel_last_tags: Vec::new(),
        }
    }
}

thread_local! {
    static ENTITY_DIAG: RefCell<HashMap<usize, EntityDiagnostics>> = RefCell::new(HashMap::new());
}

impl Drop for EntityDrawer {
    fn drop(&mut self) {
        let key = self.diag_key();
        let _ = ENTITY_DIAG.try_with(|map| {
            map.borrow_mut().remove(&key);
        });
    }
}

impl EntityDrawer {
    fn scene_root(&self) -> Option<Gd<GraphwarRootNode>> {
        let node = self.to_gd().upcast::<godot::classes::Node>();
        if !node.is_inside_tree() {
            return None;
        }
        GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node, "GraphwarRootNode")
    }

    fn live_backend(&self) -> Option<Rc<RefCell<crate::graphwar_backend::GraphwarBackend>>> {
        let root = self.scene_root()?;
        let backend = root.bind().get_graphwar_backend();
        Some(backend)
    }

    fn begin_rings(&mut self, size: Vector2, packed: u32) {
        let (tx, ty, sx, sy) = ring_transform(size, packed);
        self.diag_begin_draw_record([tx as f64, ty as f64, sx as f64, sy as f64]);
        self.base_mut()
            .draw_set_transform_ex(Vector2::new(tx, ty))
            .rotation(0.0)
            .scale(Vector2::new(sx, sy))
            .done();
    }

    fn diag_draw_standalone(&mut self) {
        let (packed, rings) = self.diag_standalone_rings();
        self.begin_rings(self.base().get_size(), packed);
        for (id, input, arrows) in rings {
            self.draw_arcs(id, input);
            if arrows {
                self.draw_arrows(input);
            }
        }
    }

    fn diag_key(&self) -> usize {
        self as *const Self as usize
    }

    fn diag_inc_ready_calls(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().ready_calls += 1;
        });
    }

    fn diag_inc_process_calls(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().process_calls += 1;
        });
    }

    fn diag_inc_draw_calls(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().draw_calls += 1;
        });
    }

    fn diag_inc_resized_calls(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().resized_calls += 1;
        });
    }

    fn diag_inc_kernel_subscriptions(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().kernel_subscriptions += 1;
        });
    }

    fn diag_sync_show_names(&self, show_names: bool) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().show_names = show_names;
        });
    }

    fn diag_clear_last_draw(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(diag) = map.borrow_mut().get_mut(&key) {
                diag.last_drawn_ids.clear();
                diag.last_arcs.clear();
                diag.last_polys.clear();
            }
        });
    }

    fn diag_begin_draw_record(&self, transform: [f64; 4]) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.last_transform = transform;
            diag.last_arcs.clear();
            diag.last_polys.clear();
            diag.last_drawn_ids.clear();
        });
    }

    fn diag_push_drawn_id(&self, id: i64) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().last_drawn_ids.push(id);
        });
    }

    fn diag_push_arc(&self, arc: ArcRecord) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().last_arcs.push(arc);
        });
    }

    fn diag_push_poly(&self, points: Vec<Vector2>) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().last_polys.push(points);
        });
    }

    fn diag_finish_draw_record(&self) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.arc_total += diag.last_arcs.len() as i64;
            diag.polygon_total += diag.last_polys.len() as i64;
        });
    }

    fn diag_create_name_label(&mut self, id: u32) -> Option<Gd<RichTextLabel>> {
        let key = self.diag_key();
        let name = ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.entities.get(&i64::from(id)).map(|e| e.name.clone()))
        })?;
        let mut label = load::<PackedScene>(entity_drawer::NAME_LABEL_SCENE)
            .instantiate_as::<RichTextLabel>();
        label.set_text(&name);
        self.base_mut().add_child(&label);
        self.name_labels.insert(id, label.clone());
        Some(label)
    }

    fn diag_entity_look_name(&self, id: i64, kind: EntityChildNode) -> Option<String> {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.entities.get(&id)?.look.name_for(kind).map(str::to_owned))
        })
    }

    fn diag_pos_manager(&self) -> Rc<RefCell<GraphwarPlanePosManager>> {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| Rc::clone(&map.borrow_mut().entry(key).or_default().pos_manager))
    }

    fn diag_standalone_rings(&mut self) -> (u32, Vec<(i64, entity_drawer::EntityRingInput, bool)>) {
        let key = self.diag_key();
        let (packed, team_color, show_ring_arrows) = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            (
                diag.team_overview as u32,
                diag.team_color as u32,
                diag.show_ring_arrows,
            )
        });
        let fallback = entity_drawer::Color::from_packed_rgb(team_color);
        let frame_rings = self.rings_for_frame();
        let rings = ENTITY_DIAG.with(|map| {
            let map = map.borrow();
            let diag = map.get(&key);
            frame_rings
                .into_iter()
                .map(|(id, prep)| {
                    let color = diag
                        .and_then(|d| d.entities.get(&id))
                        .and_then(|e| e.ring_color)
                        .unwrap_or(fallback);
                    let input = entity_drawer::EntityRingInput {
                        center: prep.board,
                        pos_radius: prep.pos_radius,
                        v: prep.v,
                        base: prep.base,
                        color,
                    };
                    (id, input, show_ring_arrows)
                })
                .collect()
        });
        (packed, rings)
    }

    /// Immediately repositions all standalone preview entities without waiting for `_process`.
    fn relayout(&mut self) {
        self.layout_entities(true);
    }

    fn layout_entities(&mut self, dirty: bool) {
        let live_attached = self.scene_root().is_some();
        if live_attached {
            self.kernel_dirty = dirty;
        }
        let key = self.diag_key();
        let (pos_table_enabled, pos_manager, show_names, snapshot) =
            ENTITY_DIAG.with(|map| {
                let mut map = map.borrow_mut();
                let diag = map.entry(key).or_default();
                let snapshot: Vec<(i64, BoardVec2, Option<u32>)> = diag
                    .entities
                    .iter()
                    .map(|(&id, e)| (id, e.board, e.dead_ticks))
                    .collect();
                (
                    diag.pos_table_enabled,
                    Rc::clone(&diag.pos_manager),
                    diag.show_names,
                    snapshot,
                )
            });
        let table = if !live_attached && pos_table_enabled {
            positions_sorted(&pos_manager.borrow())
        } else {
            Vec::new()
        };
        for (id, entity_board, dead_ticks) in snapshot {
            let Ok(id) = u32::try_from(id) else { continue };
            let board = table
                .iter()
                .find(|(key, _)| *key == id)
                .map(|(_, pos)| BoardVec2::new(pos[0], pos[1]))
                .unwrap_or(entity_board);
            self.layout_entity(id, board, dirty, dead_ticks.is_none(), show_names, None, || dead_ticks);
        }
    }

    /// Resolves active ring inputs for standalone diagnostic nodes from either `pos_manager` or `prep`.
    fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)> {
        let key = self.diag_key();
        let (pos_table_enabled, gate_query_enabled, pos_manager, gate_managers) =
            ENTITY_DIAG.with(|map| {
                let mut map = map.borrow_mut();
                let diag = map.entry(key).or_default();
                (
                    diag.pos_table_enabled,
                    diag.gate_query_enabled,
                    Rc::clone(&diag.pos_manager),
                    diag.gate_managers.clone(),
                )
            });
        if pos_table_enabled {
            let table = positions_sorted(&pos_manager.borrow());
            if !table.is_empty() {
                let gating = if gate_query_enabled {
                    gate_managers
                } else {
                    None
                };
                let clock = if gating.is_some() {
                    self.kernel_clock()
                } else {
                    0.0
                };
                let mut queried = 0i64;
                let source = if gating.is_some() { "managers" } else { "prep" };
                let out = ENTITY_DIAG.with(|map| {
                    let map = map.borrow();
                    let diag = map.get(&key);
                    let mut out = Vec::with_capacity(table.len());
                    for (id, pos) in table {
                        let id = i64::from(id);
                        let prep = diag.and_then(|d| d.prep.get(&id).copied());
                        let (visible, v) = match &gating {
                            Some(gate) => {
                                queried += 1;
                                (gate.passes(id), clock)
                            }
                            None => {
                                let Some(known) = prep else {
                                    continue;
                                };
                                (true, known.v)
                            }
                        };
                        if !visible {
                            continue;
                        }
                        out.push((
                            id,
                            PrepRing {
                                board: BoardVec2::new(pos[0], pos[1]),
                                pos_radius: pos[2],
                                v,
                                base: prep.and_then(|p| p.base),
                            },
                        ));
                    }
                    out
                });
                ENTITY_DIAG.with(|map| {
                    let mut map = map.borrow_mut();
                    let diag = map.entry(key).or_default();
                    diag.gate_source = source;
                    diag.gate_queried += queried;
                });
                return out;
            }
        }
        let gating = if gate_query_enabled {
            gate_managers
        } else {
            None
        };
        let prep_snapshot: Vec<(i64, PrepRing)> = ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map(|d| d.prep.iter().map(|(&id, &prep)| (id, prep)).collect())
                .unwrap_or_default()
        });
        let Some(gate) = gating else {
            ENTITY_DIAG.with(|map| {
                map.borrow_mut().entry(key).or_default().gate_source = "prep";
            });
            return prep_snapshot;
        };
        let mut queried = 0i64;
        let mut out = Vec::with_capacity(prep_snapshot.len());
        for (id, prep) in prep_snapshot {
            queried += 1;
            if gate.passes(id) {
                out.push((id, prep));
            }
        }
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.gate_source = "managers/prep";
            diag.gate_queried += queried;
        });
        out
    }

    fn kernel_clock(&self) -> f64 {
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().fractional_tick(),
            None => 0.0,
        }
    }

    fn apply_look(&mut self, id: i64, look: EntityLook) -> bool {
        let key = self.diag_key();
        let found = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(diag) = map.get_mut(&key) else {
                return false;
            };
            let Some(entity) = diag.entities.get_mut(&id) else {
                return false;
            };
            entity.look = look;
            true
        });
        if !found {
            return false;
        }
        self.refresh_textures(id);
        self.relayout();
        true
    }

    fn refresh_textures(&mut self, id: i64) {
        let Ok(key_id) = u32::try_from(id) else {
            return;
        };
        for kind in ENTITY_CHILD_NODES {
            let Some(i) = kind.sprite_index() else {
                continue;
            };
            let Some(mut sprite) = self.sprites[i].get(&key_id).cloned() else {
                continue;
            };
            let Some(name) = self.diag_entity_look_name(id, kind) else {
                continue;
            };
            if let Some(texture) = self.texture_for(kind, &name) {
                sprite.set_texture(&texture);
            }
        }
    }

    /// Loads and caches a texture for `(kind, name)`, falling back to a generated solid-color texture if missing.
    fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>> {
        let texture_kind = texture_kind(kind)?;
        let cache_key = (texture_kind as u8, name.to_string());
        let key = self.diag_key();
        let (cached, res_path, assets_root, texture_size) = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            if let Some(texture) = diag.textures.get(&cache_key) {
                return (
                    Some(texture.clone()),
                    None,
                    String::new(),
                    diag.texture_size,
                );
            }
            let res_path = match texture_kind {
                TextureKind::Skin => diag.loader.get_skin_texture(name),
                TextureKind::Face => diag.loader.get_face_texture(name),
                TextureKind::Hat => diag.loader.get_hat_texture(name),
            };
            (None, res_path, diag.assets_root.to_string(), diag.texture_size)
        });
        if let Some(texture) = cached {
            return Some(texture);
        }

        let mut texture = None;
        if let Some(res_path) = res_path {
            if let Some((_path, loaded)) = load_asset_texture(&assets_root, &res_path) {
                ENTITY_DIAG.with(|map| {
                    map.borrow_mut().entry(key).or_default().loaded_textures += 1;
                });
                texture = Some(loaded);
            } else {
                self.note_missing(&res_path);
            }
        } else {
            self.note_missing_unknown(texture_kind, name);
        }

        let texture = texture.unwrap_or_else(|| {
            ENTITY_DIAG.with(|map| {
                map.borrow_mut().entry(key).or_default().fallback_textures += 1;
            });
            solid_texture(
                texture_size as i32,
                layer_color(kind.texture_method().unwrap_or("")),
            )
            .unwrap_or_else(|| {
                godot_error!(
                    "EntityDrawer: failed to create fallback solid ImageTexture (texture_size = {})",
                    texture_size
                );
                ImageTexture::new_gd().upcast::<Texture2D>()
            })
        });

        ENTITY_DIAG.with(|map| {
            map.borrow_mut()
                .entry(key)
                .or_default()
                .textures
                .insert(cache_key, texture.clone());
        });
        Some(texture)
    }

    /// Records a missing asset stem once and logs a single warning.
    fn note_missing(&mut self, res_path: &str) {
        let rel = res_path
            .strip_prefix("res://")
            .unwrap_or(res_path)
            .strip_suffix(".svg")
            .unwrap_or(res_path.strip_prefix("res://").unwrap_or(res_path));
        let key = self.diag_key();
        let root_str = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            if diag.missing_assets.iter().any(|m| m == rel) {
                return None;
            }
            diag.missing_assets.push(rel.to_string());
            Some(diag.assets_root.to_string())
        });
        if let Some(assets_root) = root_str {
            if assets_root.is_empty() {
                godot_warn!(
                    "EntityDrawer: assets_root is empty; using solid fallback for {rel} (restore \"{DEFAULT_ASSETS_ROOT}\" after extracting assets)"
                );
            } else {
                godot_warn!(
                    "EntityDrawer: missing texture asset {rel} under {assets_root}; using solid fallback"
                );
            }
        }
    }

    /// Records an unrecognized texture name not registered in `GraphwarTextureLoader`.
    fn note_missing_unknown(&mut self, kind: TextureKind, name: &str) {
        let dir = match kind {
            TextureKind::Skin => "skins",
            TextureKind::Face => "faces",
            TextureKind::Hat => "hats",
        };
        let rel = format!("{dir}/{name}");
        let key = self.diag_key();
        let added = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            if diag.missing_assets.iter().any(|m| m == &rel) {
                return false;
            }
            diag.missing_assets.push(rel);
            true
        });
        if added {
            godot_warn!(
                "EntityDrawer: unknown {dir} texture name {name:?}; using solid fallback"
            );
        }
    }

    fn is_kernel_event(tag: u16) -> bool {
        entity_drawer::READY_EVENTS.iter().any(|name| {
            crate::_scaffold::events::Event::from_dispatch_name(name)
                .is_some_and(|event| event.wire_tag() == tag)
        })
    }
    fn diag_read_team_color(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(DEFAULT_TEAM_COLOR, |d| d.team_color)
        })
    }

    fn diag_write_team_color(&mut self, value: i64) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().team_color = value;
        });
    }

    fn diag_read_team_overview(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.team_overview))
    }

    fn diag_write_team_overview(&self, value: i64) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().team_overview = value;
        });
    }

    fn diag_read_texture_size(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(DEFAULT_TEXTURE_SIZE as i64, |d| d.texture_size)
        })
    }

    fn diag_write_texture_size(&mut self, value: i64) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().texture_size = value;
        });
    }

    fn diag_read_assets_root(&self) -> GString {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or_else(|| GString::from(DEFAULT_ASSETS_ROOT), |d| d.assets_root.clone())
        })
    }

    fn diag_write_assets_root(&mut self, value: GString) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().assets_root = value;
        });
    }

    fn diag_read_pos_table_enabled(&self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(true, |d| d.pos_table_enabled))
    }

    fn diag_write_pos_table_enabled(&mut self, value: bool) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().pos_table_enabled = value;
        });
    }

    fn diag_read_gate_query_enabled(&self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(true, |d| d.gate_query_enabled))
    }

    fn diag_write_gate_query_enabled(&mut self, value: bool) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().gate_query_enabled = value;
        });
    }

    fn diag_read_show_ring_arrows(&self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(true, |d| d.show_ring_arrows))
    }

    fn diag_write_show_ring_arrows(&mut self, value: bool) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().show_ring_arrows = value;
        });
    }
}

#[godot_api(secondary)]
impl EntityDrawer {

    /// 给一个实体建 **4 个子节点**（3 个 `Sprite2D` + 1 个 `RichTextLabel`）并摆好位置。
    ///
    /// 幂等：同一个 `id` 再调一次不会重复建节点（原版也是"懒建 + 复用"，见
    /// `entity_drawer::get_entity_*_sprite`），只会用新的坐标重摆。
    ///
    /// 返回：这个实体现在有**几个子节点**（恒 `4`，即 `ENTITY_CHILD_NODES.len()`）。
    #[func]
    fn spawn_entity(&mut self, id: i64, x: f64, y: f64) -> i64 {
        if u32::try_from(id).is_err() {
            return 0;
        }
        let board = BoardVec2::new(x, y);
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.entities
                .entry(id)
                .and_modify(|existing| existing.board = board)
                .or_insert_with(|| EntityDisplay {
                    ring_color: None,
                    look: EntityLook::default_look(),
                    board,
                    name: GString::new(),
                    dead_ticks: None,
                });
        });
        self.relayout();
        4
    }

    /// 移除三张精灵表和标签表中存在的句柄。原版 retain 逐 id 查询位置
    /// （0x444468、0x444658 → 0x3c62b0），queue_free 在帧末释放节点。
    #[func]
    fn remove_entity(&mut self, id: i64) -> bool {
        let Ok(key_id) = u32::try_from(id) else {
            return false;
        };
        let key = self.diag_key();
        let (removed, prep_removed) = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(diag) = map.get_mut(&key) else {
                return (false, false);
            };
            if diag.entities.remove(&id).is_none() {
                return (false, false);
            }
            (true, diag.prep.remove(&id).is_some())
        });
        if !removed {
            return false;
        }
        for table in &mut self.sprites {
            if let Some(mut sprite) = table.remove(&key_id) {
                sprite.queue_free();
            }
        }
        if let Some(mut label) = self.name_labels.remove(&key_id) {
            label.queue_free();
        }
        if prep_removed {
            self.base_mut().queue_redraw();
        }
        true
    }

    /// 当前持有几个实体。
    #[func]
    fn entity_count(&self) -> i64 {
        if let Some(backend) = self.live_backend() {
            return backend.borrow().client.as_ref().map_or(0, |client| {
                client
                    .get_module::<GraphwarPlanePosManager>()
                    .borrow()
                    .get_all_positions()
                    .len() as i64
            });
        }
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.entities.len() as i64))
    }

    /// 独立检查显式给名字，文本变化后立即重排。
    #[func]
    fn set_entity_name(&mut self, id: i64, name: GString) {
        let key = self.diag_key();
        let found = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(entity) = map.get_mut(&key).and_then(|d| d.entities.get_mut(&id)) else {
                return false;
            };
            entity.name = name.clone();
            true
        });
        if !found {
            return;
        }
        if let Some(mut label) = u32::try_from(id)
            .ok()
            .and_then(|id| self.get_entity_name_label(id, None))
        {
            label.set_text(&name);
        }
        self.relayout();
    }

    /// 独立检查的队色设置。实机由 0x4baa8c 对应的 push_color 传入。
    #[func]
    fn set_entity_name_color(&mut self, id: i64, color: godot::builtin::Color) {
        let key = self.diag_key();
        let found = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(entity) = map.get_mut(&key).and_then(|d| d.entities.get_mut(&id)) else {
                return false;
            };
            entity.ring_color = Some(entity_drawer::Color::new(color.r, color.g, color.b, 1.0));
            true
        });
        if !found {
            return;
        }
        if let Some(mut label) = u32::try_from(id)
            .ok()
            .and_then(|id| self.get_entity_name_label(id, None))
        {
            label.add_theme_color_override(&StringName::from("default_color"), color);
        }
    }

    /// 设置"死了多少刻"（`None` 等价 = 还活着），返回这一帧的名字标签不透明度。
    ///
    /// 算术是 `entity_drawer::death_alpha`（`1 + ticks/(−60)`，封底 0；`ticks >= 60` ⇒ 0）。
    /// 负的 `ticks` 表示"复活"。
    #[func]
    fn set_entity_dead_ticks(&mut self, id: i64, ticks: i64) -> f64 {
        let dead_ticks = if ticks < 0 { None } else { Some(ticks as u32) };
        let key = self.diag_key();
        let found = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(entity) = map.get_mut(&key).and_then(|d| d.entities.get_mut(&id)) else {
                return false;
            };
            entity.dead_ticks = dead_ticks;
            true
        });
        if !found {
            return 1.0;
        }
        self.relayout();
        match dead_ticks {
            None => 1.0,
            Some(t) => entity_drawer::death_alpha(t),
        }
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.ready_calls))
    }

    /// 往位置表写一格：`set_position(id, (x, y, radius))`（原版 x86 `0x3c64c0`）。
    ///
    /// 三份 f64 的语义与线格式 `PosInfo` 的 `pos_x` / `pos_y` / `radius` 对齐
    /// （`PosDef` 见 `graphwar_plane_pos_manager` 模块 §四）。
    /// 副作用与原版一致：**同时发一条 `PosInfo`(tag 26)** 到本表的事件队列
    /// （[`Self::pos_event_count`] 数得到）。
    ///
    /// 返回 `false` = `id` 超出 `u32`（原版的键就是 `u32`）。
    #[func]
    fn pos_set_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let pos = PosDef { pos_x: x, pos_y: y, radius };
        let pos_manager = self.diag_pos_manager();
        pos_manager.borrow().set_position(id, pos);
        self.base_mut().queue_redraw();
        true
    }

    /// 从位置表删一格：`handle_entity_removed_event`（原版 x86 `0x3c6b40`，只认 tag 14）。
    ///
    /// 返回"原来有没有"（原版这条路径**不发事件**）。
    #[func]
    fn pos_remove(&mut self, id: i64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let pos_manager = self.diag_pos_manager();
        let removed = pos_manager.borrow().get_position(id).is_some();
        pos_manager.borrow_mut().handle_entity_removed_event(
            &crate::graphwar_event::GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: id,
            }),
        );
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 位置表里有几个实体（= `get_all_positions().len()`）。
    #[func]
    fn pos_count(&self) -> i64 {
        let pos_manager = self.diag_pos_manager();
        let count = pos_manager.borrow().get_all_positions().len() as i64;
        count
    }

    /// `get_all_positions()` 的**原序**（散列序，`未知`）—— 只用于**观测**"原版那个顺序"，
    /// 绘制顺序**不许**依赖它。
    #[func]
    fn pos_ids_raw(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let pos_manager = self.diag_pos_manager();
        for id in pos_manager.borrow().get_all_positions() {
            out.push(id as i64);
        }
        out
    }

    /// `get_all_positions_sorted`：id 升序，用于诊断。实机 _draw 读取原表顺序。
    #[func]
    fn pos_ids_sorted(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let pos_manager = self.diag_pos_manager();
        for id in get_all_positions_sorted(&pos_manager.borrow()) {
            out.push(id as i64);
        }
        out
    }

    /// 表里某个 id 的三份 f64：`[pos_x, pos_y, radius]`；没有这一格 ⇒ 空数组。
    #[func]
    fn pos_get_position(&self, id: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(id) = u32::try_from(id) else {
            return out;
        };
        let pos_manager = self.diag_pos_manager();
        if let Some(pos) = pos_manager.borrow().get_position(id) {
            for v in [pos.pos_x, pos.pos_y, pos.radius] {
                out.push(v);
            }
        }
        out
    }

    /// 最近一次 `_draw` **实际画的实体 id 顺序**（观测点：排序有没有生效）。
    #[func]
    fn pos_drawn_ids(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(diag) = map.borrow().get(&key) {
                for id in &diag.last_drawn_ids {
                    out.push(*id);
                }
            }
        });
        out
    }

    /// 位置表那条事件队列里积了几条（`set_position` 每条 +1，tag 26 `PosInfo`）。
    #[func]
    fn pos_event_count(&self) -> i64 {
        let pos_manager = self.diag_pos_manager();
        let count = pos_manager.borrow().event_queue.borrow().len() as i64;
        count
    }

    /// 从 `KernelBus` 的容器里**按类型取回** `LifeManager` + `TurnManager`（= 原版 `draw` 里
    /// 那两次 `get_module`，x86 `0x46c2c0` / `0x46b740`），缓存到本类。
    ///
    /// 返回 `false` = **拿不到**（通道没装，或容器里缺其中一份）⇒ 门回落 `prep`。
    /// 原版每帧在 `draw` 里现取；本层缓存一次（`Rc` 共享，取回的是同一份 manager）。
    #[func]
    fn gate_attach(&mut self) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        let (life, turn) = {
            let bus = bus.borrow();
            (bus.wiring().life_manager(), bus.wiring().turn_manager())
        };
        match (life, turn) {
            (Some(life), Some(turn)) => {
                let key = self.diag_key();
                ENTITY_DIAG.with(|map| {
                    map.borrow_mut().entry(key).or_default().gate_managers = Some(GateManagers {
                        life,
                        turn,
                        sequential_fallback: true,
                    });
                });
                true
            }
            _ => false,
        }
    }

    /// 丢掉缓存的 manager（模拟"拿不到 manager"），返回原来有没有。
    ///
    /// 之后 `_draw` 的门回落 `prep`（验收脚本用它断言回落分支）。
    #[func]
    fn gate_detach(&mut self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut()
                .get_mut(&key)
                .and_then(|d| d.gate_managers.take())
                .is_some()
        })
    }

    /// 有没有 attach 到两份 manager。
    #[func]
    fn gate_available(&self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).is_some_and(|d| d.gate_managers.is_some()))
    }

    /// 开关当前值（= 导出属性 `gate_query_enabled`）。
    #[func]
    fn gate_enabled(&self) -> bool {
        self.diag_get_gate_query_enabled()
    }

    /// 改开关，返回改完的值。`false` ⇒ 即使 attach 过也一律走 `prep` 近似。
    #[func]
    fn gate_set_enabled(&mut self, on: bool) -> bool {
        self.diag_set_gate_query_enabled(on);
        self.base_mut().queue_redraw();
        on
    }

    /// 最近一次 `_draw` 的门数据源：`"managers"`（真查询）/ `"prep"`（回落/近似）。
    #[func]
    fn gate_source(&self) -> GString {
        let key = self.diag_key();
        let src = ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or("prep", |d| d.gate_source));
        GString::from(src)
    }

    /// 累计"用真查询判过的 id"次数（观测点：>0 才证明门真的走了 manager）。
    #[func]
    fn gate_queried(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.gate_queried))
    }

    /// `LifeManager::get_alive`（x86 `0x454950`）的**原始状态字节**：`1` 活 / `0` 死 /
    /// `2` 查不到（`MISSING_STATE`）。拿不到 manager ⇒ `-1`。
    #[func]
    fn gate_alive(&self, id: i64) -> i64 {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return -1;
        };
        let Ok(id) = u32::try_from(id) else {
            return -1;
        };
        let state = i64::from(gate.life.borrow().get_alive(id).map_or(MISSING_STATE, u8::from));
        state
    }

    /// `TurnManager::is_on_turn`（x86 `0x462b50`）= `id ∈ 当前士兵 ∪ 本回合玩家`。
    #[func]
    fn gate_on_turn(&self, id: i64) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        match gate {
            Some(gate) => gate.is_on_turn(id),
            None => false,
        }
    }

    /// `GraphwarTurnData::get_current_turn_players`（x86 `0x4627c0`）。
    #[func]
    fn gate_current_players(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        if let Some(gate) = gate {
            for id in gate.current_players() {
                out.push(i64::from(id));
            }
        }
        out
    }

    /// `GraphwarTurnData::get_current_turn_soldiers`（x86 `0x4628d0`）。
    #[func]
    fn gate_current_soldiers(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        if let Some(gate) = gate {
            for id in gate.current_soldiers() {
                out.push(i64::from(id));
            }
        }
        out
    }

    /// `GraphwarTurnManager::get_turn_mode`（x86 `0x462c10`）：`TurnData[+0x58]` 那个字节。
    #[func]
    fn gate_turn_mode(&self) -> i64 {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        match gate {
            Some(gate) => i64::from(gate.turn.borrow().get_turn_mode().byte()),
            None => -1,
        }
    }

    /// **验收用的生产者**：真调 `GraphwarTurnManager::set_turn_mode`（x86 `0x462d20`）。
    #[func]
    fn gate_set_turn_mode(&mut self, mode: i64) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return false;
        };
        let Ok(byte) = u8::try_from(mode) else {
            return false;
        };
        let Some(mode) = TurnMode::from_known_byte(byte) else {
            return false;
        };
        gate.turn.borrow_mut().set_turn_mode(mode);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：真调 `GraphwarTurnData::set_turn`（x86 `0x4638f0`）。
    #[func]
    fn gate_announce_turn(&mut self, player_id: i64, soldier_id: i64) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return false;
        };
        let (Ok(player_id), Ok(soldier_id)) = (u32::try_from(player_id), u32::try_from(soldier_id)) else {
            return false;
        };
        gate.turn.borrow_mut().set_turn(player_id, soldier_id);
        self.base_mut().queue_redraw();
        true
    }

    /// 玩家**出场序表**（`TurnData[+0x8]/[+0x10]`，只由 `set_turn` 追加）。
    #[func]
    fn gate_turn_order(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        if let Some(gate) = gate {
            let turn = gate.turn.borrow();
            let data = turn.data.lock().unwrap();
            for &id in &data.rotation.0 {
                out.push(i64::from(id));
            }
        }
        out
    }

    /// 当前玩家游标指向谁（`TurnData[+0x18]` 那一格）；`-1` = 没有（序表空 / 拿不到 manager）。
    #[func]
    fn gate_current_player(&self) -> i64 {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        match gate {
            Some(gate) => {
                let turn = gate.turn.borrow();
                let data = turn.data.lock().unwrap();
                data.rotation.0.get(data.rotation.1).map_or(-1, |&id| i64::from(id))
            }
            None => -1,
        }
    }

    /// 顺序支需要的状态齐不齐（模式 = 顺序 **且** 游标指得到一个玩家）。
    #[func]
    fn gate_sequential_state(&self) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        match gate {
            Some(gate) => {
                let turn = gate.turn.borrow();
                let data = turn.data.lock().unwrap();
                data.mode.is_sequential() && data.rotation.0.get(data.rotation.1).is_some()
            }
            None => false,
        }
    }

    /// 回落开关当前值（诊断门控开关，默认 `true`）。
    #[func]
    fn gate_sequential_fallback(&self) -> bool {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.gate_managers.as_ref())
                .is_some_and(|g| g.sequential_fallback)
        })
    }

    /// 改回落开关，返回改完的值。`false` ⇒ 顺序支缺状态时按二进制返回**空集**。
    #[func]
    fn gate_set_sequential_fallback(&mut self, on: bool) -> bool {
        let key = self.diag_key();
        let updated = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(gate) = map.get_mut(&key).and_then(|d| d.gate_managers.as_mut()) else {
                return None;
            };
            gate.sequential_fallback = on;
            Some(on)
        });
        let Some(on) = updated else {
            return false;
        };
        self.base_mut().queue_redraw();
        on
    }

    /// **验收用的生产者**：真调 `GraphwarLifeManager::set_alive`（x86 `0x454b40`）。
    #[func]
    fn gate_set_alive(&mut self, id: i64, alive: bool) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return false;
        };
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        gate.life.borrow_mut().set_alive(id, alive, None);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：在那个 `TurnManager` 上登记一个玩家（`player_id` + 轮转士兵表）。
    #[func]
    fn gate_set_turn(&mut self, player_id: i64, soldiers: PackedInt64Array) -> bool {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return false;
        };
        let Ok(pid) = u32::try_from(player_id) else {
            return false;
        };
        let mut ids = Vec::with_capacity(soldiers.len());
        for i in 0..soldiers.len() {
            let Ok(sid) = u32::try_from(soldiers[i]) else {
                return false;
            };
            if sid == 0 {
                return false;
            }
            ids.push(sid);
        }
        {
            let turn = gate.turn.borrow();
            let mut data = turn.data.lock().unwrap();
            if ids.is_empty() {
                data.players.remove(&pid);
            } else {
                data.players.insert(pid, TurnHolder { soldiers: ids, current: 0 });
            }
        }
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：推进该玩家的游标到**下一个活着的士兵**。
    #[func]
    fn gate_advance_turn(&mut self, player_id: i64) -> i64 {
        let key = self.diag_key();
        let gate = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.gate_managers.clone()));
        let Some(gate) = gate else {
            return -1;
        };
        let Ok(pid) = u32::try_from(player_id) else {
            return -1;
        };
        let life = Rc::clone(&gate.life);
        let next = {
            let turn = gate.turn.borrow();
            let mut data = turn.data.lock().unwrap();
            data.players.get_mut(&pid).and_then(|holder| {
                let n = holder.soldiers.len();
                if n == 0 {
                    return None;
                }
                for _ in 0..n {
                    holder.current = holder.current.wrapping_add(1) % n;
                    let sid = holder.soldiers[holder.current];
                    if life.borrow().get_alive(sid) == Some(true) {
                        return Some(i64::from(sid));
                    }
                }
                Some(0)
            })
        };
        self.base_mut().queue_redraw();
        next.unwrap_or(-1)
    }

    /// 独立检查显式指定棋盘坐标、半径和小数 tick，保留手动设置的闭合起点。
    #[func]
    fn set_ring(&mut self, id: i64, x: f64, y: f64, pos_radius: f64, v: f64) {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            let base = diag.prep.get(&id).and_then(|p| p.base);
            diag.prep.insert(
                id,
                PrepRing {
                    board: BoardVec2::new(x, y),
                    pos_radius,
                    v,
                    base,
                },
            );
        });
        self.base_mut().queue_redraw();
    }

    /// 对应 `0x4b34e0`–`0x4b34e6` 的**查表命中**：哈希表里有这具士兵的起始量。
    #[func]
    fn set_ring_base(&mut self, id: i64, base: f64) -> bool {
        let key = self.diag_key();
        let ok = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            match map.get_mut(&key).and_then(|d| d.prep.get_mut(&id)) {
                Some(prep) => {
                    prep.base = Some(base);
                    true
                }
                None => false,
            }
        });
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 对应 `0x4b34e6 je 0x4b35b4`：**查不到** ⇒ `H` 恒为 `π/6`（60° 单段）。
    #[func]
    fn clear_ring_base(&mut self, id: i64) -> bool {
        let key = self.diag_key();
        let ok = ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            match map.get_mut(&key).and_then(|d| d.prep.get_mut(&id)) {
                Some(prep) => {
                    prep.base = None;
                    true
                }
                None => false,
            }
        });
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 删除独立节点的准备圈输入，返回删除前是否存在。
    #[func]
    fn clear_ring(&mut self, id: i64) -> bool {
        let key = self.diag_key();
        let removed = ENTITY_DIAG.with(|map| {
            map.borrow_mut()
                .get_mut(&key)
                .and_then(|d| d.prep.remove(&id))
                .is_some()
        });
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 现在有几具士兵处于准备态（`_draw` 只画这些）。
    #[func]
    fn ring_count(&self) -> i64 {
        if let Some(backend) = self.live_backend() {
            let backend = backend.borrow();
            let Some(client) = &backend.client else {
                return 0;
            };
            let modules = client.modules.borrow();
            let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
            let turns = modules
                .get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
                .unwrap();
            let life = modules.get_module::<LifeState>().unwrap();
            let ids = pos.borrow().get_all_positions();
            return ids
                .into_iter()
                .filter(|&id| {
                    life.borrow().get_alive(id) != Some(false) && turns.borrow().is_on_turn(id)
                })
                .count() as i64;
        }
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.prep.len() as i64))
    }

    /// `_draw` 被引擎调用过几次（观测点）。
    #[func]
    fn draw_call_count(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.draw_calls))
    }

    /// 累计发出过几条 `draw_arc`（观测点）。
    #[func]
    fn drawn_arc_total(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.arc_total))
    }

    /// 累计发出过几个 `draw_polygon`（箭头，观测点）。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.polygon_total))
    }

    /// 最近一次 `_draw` 发了几条弧（一具准备态士兵恒 `3`）。
    #[func]
    fn last_arc_count(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.last_arcs.len() as i64))
    }

    /// 最近一次 `_draw` 用的 `draw_set_transform` 实参 `[pos.x, pos.y, scale.x, scale.y]`。
    #[func]
    fn last_transform(&self) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let key = self.diag_key();
        let vals = ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or([0.0; 4], |d| d.last_transform));
        for v in vals {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 条弧的全部实参。
    #[func]
    fn last_arc(&self, index: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let key = self.diag_key();
        let arc = ENTITY_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.last_arcs.get(index).copied()));
        let Some(a) = arc else {
            return out;
        };
        for v in [
            a.center.0 as f64,
            a.center.1 as f64,
            a.radius as f64,
            a.start_angle as f64,
            a.end_angle as f64,
            a.point_count as f64,
            a.width as f64,
            if a.antialiased { 1.0 } else { 0.0 },
            a.color.0 as f64,
            a.color.1 as f64,
            a.color.2 as f64,
            a.color.3 as f64,
        ] {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 个箭头多边形的顶点（画布像素）。
    #[func]
    fn last_polygon(&self, index: i64) -> PackedVector2Array {
        let mut out = PackedVector2Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(points) = map.borrow().get(&key).and_then(|d| d.last_polys.get(index)) {
                for p in points {
                    out.push(*p);
                }
            }
        });
        out
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.process_calls))
    }

    /// `on_resized` 被引擎调用过几次（`resized` 信号真的连上了吗）。
    #[func]
    fn resized_call_count(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.resized_calls))
    }

    /// 换一个实体的外观（三张贴图的名字），返回 `false` = 没有这个实体。
    #[func]
    fn set_entity_look(&mut self, id: i64, skin: GString, face: GString, hat: GString) -> bool {
        self.apply_look(
            id,
            EntityLook {
                skin: skin.to_string(),
                face: face.to_string(),
                hat: hat.to_string(),
            },
        )
    }

    /// 某个实体当前的三条外观名：`[skin, face, hat]`；没有这个实体 ⇒ 空数组。
    #[func]
    fn entity_look(&self, id: i64) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        if let Some(backend) = self.live_backend() {
            use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else {
                return out;
            };
            let Ok(key) = u32::try_from(id) else {
                return out;
            };
            if client
                .get_module::<GraphwarPlanePosManager>()
                .borrow()
                .get_position(key)
                .is_none()
            {
                return out;
            }
            let graphics = client.get_module::<GraphwarGraphicsManager>();
            let graphics = graphics.borrow();
            for table in [&graphics.skins, &graphics.faces, &graphics.hats] {
                out.push(&GString::from(table.get(&key).map_or("", String::as_str)));
            }
            return out;
        }
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(entity) = map.borrow().get(&key).and_then(|d| d.entities.get(&id)) {
                out.push(&GString::from(entity.look.skin.as_str()));
                out.push(&GString::from(entity.look.face.as_str()));
                out.push(&GString::from(entity.look.hat.as_str()));
            }
        });
        out
    }

    /// 某个实体第 `layer` 层（0 皮肤 / 1 脸 / 2 帽子）贴图的 `resource_path`。
    #[func]
    fn sprite_texture_path(&self, id: i64, layer: i64) -> GString {
        let empty = GString::new();
        let Ok(key) = u32::try_from(id) else {
            return empty;
        };
        let Some(sprite) = usize::try_from(layer)
            .ok()
            .and_then(|i| self.sprites.get(i))
            .and_then(|table| table.get(&key))
        else {
            return empty;
        };
        sprite
            .get_texture()
            .map(|texture| texture.get_path())
            .unwrap_or(empty)
    }

    /// 贴图统计：`[从磁盘加载成功数, 退化纯色数, 缺失名字数]`（观测点）。
    #[func]
    fn texture_stats(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        let (loaded, fallback, missing) = ENTITY_DIAG.with(|map| {
            map.borrow().get(&key).map_or((0, 0, 0), |d| {
                (d.loaded_textures, d.fallback_textures, d.missing_assets.len() as i64)
            })
        });
        out.push(loaded);
        out.push(fallback);
        out.push(missing);
        out
    }

    /// 缺哪些资产（`"skins/yellow"` 这种，去重、保序）。空 = 全部命中。
    #[func]
    fn missing_assets(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(diag) = map.borrow().get(&key) {
                for missing in &diag.missing_assets {
                    out.push(&GString::from(missing.as_str()));
                }
            }
        });
        out
    }

    /// 资产目录就绪吗（`<assets_root>/MANIFEST.tsv` 在不在）。
    #[func]
    fn assets_available(&self) -> bool {
        let assets_root = self.diag_get_assets_root();
        if assets_root.is_empty() {
            return false;
        }
        let manifest = format!("{}/{}", assets_root, ASSETS_MANIFEST);
        FileAccess::file_exists(&GString::from(manifest.as_str()))
    }

    /// 订阅那 6 条事件（= 原版 `ready` 里的 6 次 `GraphwarBackend::subscribe_to_event`）。
    #[func]
    fn kernel_subscribe(&mut self) -> i64 {
        let bus = crate::_scaffold::root_wiring::install_kernel_bus();
        let mut bus = bus.borrow_mut();
        let mut n = 0;
        for name in entity_drawer::READY_EVENTS {
            if bus.subscribe(name) {
                n += 1;
            }
        }
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().kernel_subscriptions = n;
        });
        n
    }

    /// 往位置表里写一格：真调 `GraphwarPlanePosManager::set_position`（x86 `0x3c64c0`）。
    #[func]
    fn kernel_push_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_position(id, [x, y, radius]),
            None => false,
        }
    }

    /// 往外观表里写一格：真调 `GraphwarGraphicsManager::set_{skin,face,hat}_graphics`。
    #[func]
    fn kernel_push_graphics(&mut self, id: i64, layer: i64, name: GString) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let kind = match layer {
            0 => GraphicsKind::Skin,
            1 => GraphicsKind::Face,
            2 => GraphicsKind::Hat,
            _ => return false,
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_graphics(kind, id, &name.to_string()),
            None => false,
        }
    }

    /// **一帧的通道处理**：先投递（只置脏），脏了就回表里拉（位置 + 外观）。
    #[func]
    fn kernel_pump(&mut self) -> i64 {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return -1;
        };

        let delivered = {
            let mut bus = bus.borrow_mut();
            bus.pump()
        };
        let key = self.diag_key();
        let mut mine = 0i64;
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            for event in &delivered {
                let tag = event.wire_tag();
                diag.kernel_last_tags.push(i64::from(tag));
                if Self::is_kernel_event(tag) {
                    mine += 1;
                }
            }
            if diag.kernel_last_tags.len() > 64 {
                let drop = diag.kernel_last_tags.len() - 64;
                diag.kernel_last_tags.drain(..drop);
            }
            diag.kernel_pumps += 1;
            diag.kernel_events += mine;
        });
        if mine > 0 {
            self.kernel_dirty = true;
        }

        let positions = bus.borrow().positions();
        let clock = bus.borrow().fractional_tick();
        ENTITY_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            let mut live: Vec<i64> = Vec::with_capacity(positions.len());
            for (id, pos) in positions {
                let id = i64::from(id);
                live.push(id);
                let base = diag.prep.get(&id).and_then(|p| p.base);
                diag.prep.insert(
                    id,
                    PrepRing {
                        board: BoardVec2::new(pos[0], pos[1]),
                        pos_radius: pos[2],
                        v: clock,
                        base,
                    },
                );
            }
            diag.prep.retain(|id, _| live.contains(id));
            diag.kernel_pulled += live.len() as i64;
        });

        let skins = bus
            .borrow()
            .graphics(GraphicsKind::Skin);
        let faces = bus
            .borrow()
            .graphics(GraphicsKind::Face);
        let hats = bus
            .borrow()
            .graphics(GraphicsKind::Hat);
        let mut looks: BTreeMap<i64, EntityLook> = BTreeMap::new();
        for (id, name) in skins {
            looks
                .entry(i64::from(id))
                .or_insert_with(EntityLook::default_look)
                .skin = name;
        }
        for (id, name) in faces {
            looks
                .entry(i64::from(id))
                .or_insert_with(EntityLook::default_look)
                .face = name;
        }
        for (id, name) in hats {
            looks
                .entry(i64::from(id))
                .or_insert_with(EntityLook::default_look)
                .hat = name;
        }
        for (id, look) in looks {
            let changed = ENTITY_DIAG.with(|map| {
                map.borrow()
                    .get(&key)
                    .and_then(|d| d.entities.get(&id))
                    .is_some_and(|entity| entity.look != look)
            });
            if changed {
                self.apply_look(id, look);
                ENTITY_DIAG.with(|map| {
                    map.borrow_mut().entry(key).or_default().kernel_graphics_applied += 1;
                });
            }
        }

        self.kernel_dirty = false;
        ENTITY_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().kernel_pulls += 1;
        });
        self.base_mut().queue_redraw();
        mine
    }

    /// 摆虚拟时钟（`V` = 原版 `draw` 里 `0x4b2e10 call 0x519530` 那个读数）。
    #[func]
    fn kernel_set_clock(&mut self, tick: f64) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        bus.borrow_mut()
            .set_clock(if tick.is_nan() { None } else { Some(tick) });
        true
    }

    /// 时钟读数来自哪儿（`"override"` / `"tick_handler"` / `"none"`）。
    #[func]
    fn kernel_clock_source(&mut self) -> GString {
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => {
                let source = bus.borrow().clock_source();
                GString::from(source)
            }
            None => GString::from("none"),
        }
    }

    /// 原版的"脏"标志 `+0x108`（六条订阅闭包唯一会写的那一格）。
    #[func]
    fn kernel_dirty(&self) -> bool {
        self.kernel_dirty
    }

    /// `kernel_subscribe()` 真的订上去几条（原版 = 6）。
    #[func]
    fn kernel_subscriptions(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_subscriptions))
    }

    /// `kernel_pump()` 被调过几次。
    #[func]
    fn kernel_pumps(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_pumps))
    }

    /// 累计**投递给本类**的订阅事件条数。
    #[func]
    fn kernel_events(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_events))
    }

    /// 累计"因为脏了而回表里拉"的次数。
    #[func]
    fn kernel_pulls(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_pulls))
    }

    /// 累计从位置表里拉到的条目数（每次拉累加这个 ID 的总条数）。
    #[func]
    fn kernel_pulled(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_pulled))
    }

    /// 累计因为外观表变了而重贴图的实体数。
    #[func]
    fn kernel_graphics_applied(&self) -> i64 {
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.kernel_graphics_applied))
    }

    /// 最近若干次投递的事件判别值（按投递顺序，最多保留 64 条）。
    #[func]
    fn kernel_last_tags(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        let key = self.diag_key();
        ENTITY_DIAG.with(|map| {
            if let Some(diag) = map.borrow().get(&key) {
                for tag in diag.kernel_last_tags.iter().rev().take(64).rev() {
                    out.push(*tag);
                }
            }
        });
        out
    }

    #[func(rename = relayout)]
    fn inspect_relayout(&mut self) {
        self.relayout()
    }
}
