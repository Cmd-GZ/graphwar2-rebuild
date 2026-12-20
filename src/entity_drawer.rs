//! Board entity rendering: turn-indicator rings, directional arrows, layered cosmetic `Sprite2D` nodes, and fading name labels.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::entity_drawer::*;

pub const PI: f64 = std::f64::consts::PI;

/// Vertex count per arc segment passed to `CanvasItem::draw_arc`.
pub const ARC_POINT_COUNT: u32 = 10;

/// Line width in board units for turn-indicator arcs.
pub const ARC_WIDTH: f32 = 0.3;

/// Antialiasing flag passed to `CanvasItem::draw_arc`.
pub const ARC_ANTIALIASED: bool = false;

/// Number of equally spaced arc/arrow segments around an active soldier.
pub const SEGMENT_COUNT: usize = 3;

/// Angular offset (`2 * pi / 3`) between the first and second ring segments.
pub const SEGMENT_STEP_RAD: f64 = 2.0943951023931953;

/// Angular offset (`4 * pi / 3`) between the first and third ring segments.
pub const SEGMENT_STEP2_RAD: f64 = 4.1887902047863905;

/// Divisor mapping fractional tick `V` to base ring rotation angle (`A0 = V / 120.0`).
pub const ANGLE_DIVISOR: f64 = 120.0;

/// Minimum/initial half-angle of each ring arc (`pi / 6`, or 30 degrees).
pub const HALF_ANGLE_MIN_RAD: f64 = 0.5235987755982988;

/// Maximum half-angle of each ring arc when closed (~61.5 degrees).
pub const HALF_ANGLE_MAX_RAD: f64 = 1.0733774899765125;

/// Divisor controlling how fast the ring half-angle closes with elapsed ticks (`60.0`).
pub const HALF_ANGLE_GROWTH_DIVISOR: f64 = 60.0;

/// Multiplier converting entity collision radius to ring center and arrow tip radius (`1.5`).
pub const RADIUS_SCALE: f64 = 1.5;

/// Half angular spread (`12` degrees in radians, 24 degrees total) of each inward-pointing arrow triangle.
pub const ARROW_HALF_SPREAD_RAD: f64 = 0.20943951023931953;

/// Radial thickness added to the ring radius for the outer base vertices of each arrow (`0.5` board units).
pub const ARROW_RADIUS_DELTA: f64 = 0.5;

/// Total half-angle sweep from open to closed (`HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD`).
pub const HALF_ANGLE_SWEEP_RAD: f64 = HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD;

/// Double-precision 2D point in board or control coordinates.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Vec2 {
    pub x: f64,
    pub y: f64,
}

impl Vec2 {
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }

    /// Offsets `self` by polar coordinates `(r, theta)`: `self + r * (cos theta, sin theta)`.
    pub fn polar(self, r: f64, theta: f64) -> Self {
        Self {
            x: self.x + r * theta.cos(),
            y: self.y + r * theta.sin(),
        }
    }
}

/// Normalized `[0, 1]` RGBA color matching Godot's `Color`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Color {
    pub r: f32,
    pub g: f32,
    pub b: f32,
    pub a: f32,
}

impl Color {
    pub const fn new(r: f32, g: f32, b: f32, a: f32) -> Self {
        Self { r, g, b, a }
    }

    /// Unpacks a 24-bit RGB integer (low byte = R) into an opaque `Color`.
    pub fn from_packed_rgb(packed: u32) -> Self {
        Self {
            r: (packed & 0xff) as f32 / 255.0,
            g: ((packed >> 8) & 0xff) as f32 / 255.0,
            b: ((packed >> 16) & 0xff) as f32 / 255.0,
            a: 1.0,
        }
    }
}

/// Computes the three segment center angles `[A0, A0 + 2*pi/3, A0 + 4*pi/3]` at fractional tick `v`.
pub fn segment_angles(v: f64) -> [f64; SEGMENT_COUNT] {
    let a0 = v / ANGLE_DIVISOR;
    [a0, a0 + SEGMENT_STEP_RAD, a0 + SEGMENT_STEP2_RAD]
}

/// Computes the single-segment half-angle `min(pi/6 + (v - base)/60, HALF_ANGLE_MAX_RAD)`,
/// defaulting to `HALF_ANGLE_MIN_RAD` when `base` is `None`.
pub fn half_angle(v: f64, base: Option<f64>) -> f64 {
    match base {
        None => HALF_ANGLE_MIN_RAD,
        Some(b) => {
            let h = HALF_ANGLE_MIN_RAD + (v - b) / HALF_ANGLE_GROWTH_DIVISOR;
            if h < HALF_ANGLE_MAX_RAD {
                h
            } else {
                HALF_ANGLE_MAX_RAD
            }
        }
    }
}

/// Computes the arc radius passed to `draw_arc`: narrows `pos_radius` to `f32`, multiplies by `1.5f32`, and widens back to `f64`.
pub fn drawn_radius(pos_radius: f64) -> f64 {
    (pos_radius as f32 * RADIUS_SCALE as f32) as f64
}

/// Computes the three vertices of an inward-pointing arrow triangle in push order:
/// inner tip on radius `r`, followed by outer base corners at `r + 0.5` and `theta -/+ 12 deg`.
pub fn arrow_head(center: Vec2, r: f64, theta: f64) -> [Vec2; 3] {
    let r_outer = r + ARROW_RADIUS_DELTA;
    [
        center.polar(r, theta),
        center.polar(r_outer, theta - ARROW_HALF_SPREAD_RAD),
        center.polar(r_outer, theta + ARROW_HALF_SPREAD_RAD),
    ]
}

/// Per-soldier ring and arrow drawing parameters.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct EntityRingInput {
    pub center: Vec2,
    pub pos_radius: f64,
    pub v: f64,
    pub base: Option<f64>,
    pub color: Color,
}

impl EntityRingInput {
    fn arcs(self) -> [(f64, f64); SEGMENT_COUNT] {
        let half = half_angle(self.v, self.base);
        segment_angles(self.v).map(|center| (center - half, center + half))
    }
}

fn ring_input(
    id: u32,
    tick: f64,
    closing_ticks: &mut std::collections::HashMap<u32, f64>,
    positions: &crate::graphwar_plane_pos_manager::GraphwarPlanePosManager,
    life: &crate::graphwar_life_manager::LifeState,
    turns: &crate::graphwar_turn_manager::GraphwarTurnManager,
    pending_fire: &[u32],
    soldiers: &crate::graphwar_soldier_manager::SoldierTable,
    colors: &crate::graphwar_color_manager::GraphwarColorManager,
) -> Option<EntityRingInput> {
    let pos = positions.get_position(id)?;
    let alive = life.get_alive(id);
    let on_turn = turns.is_on_turn(id);
    if pending_fire.contains(&id) {
        closing_ticks.remove(&id);
    } else {
        closing_ticks.entry(id).or_insert(tick);
    }
    if alive == Some(false) {
        return None;
    }
    let color = soldiers.get_soldier_owner(id)
        .and_then(|owner| colors.get_color(owner))
        .map(|color| Color::from_packed_rgb(color.to_u32()))
        .unwrap_or_else(|| Color::from_packed_rgb(0));
    if !on_turn {
        return None;
    }
    Some(EntityRingInput {
        center: Vec2::new(pos.pos_x, pos.pos_y),
        pos_radius: pos.radius,
        v: tick,
        base: closing_ticks.get(&id).copied(),
        color,
    })
}

/// Signal name connected during `EntityDrawer::ready`.
pub const RESIZED_SIGNAL: &str = "resized";

/// Handler method bound to [`RESIZED_SIGNAL`].
pub const RESIZED_HANDLER: &str = "on_resized";

/// Backend events subscribed to during `EntityDrawer::ready`, in registration order.
pub const READY_EVENTS: [&str; 6] = [
    "pos_info_event",
    "life_info_event",
    "entity_removed_event",
    "skin_graphics_info_event",
    "face_graphics_info_event",
    "hat_graphics_info_event",
];

/// PackedScene path instantiated for soldier name labels.
pub const NAME_LABEL_SCENE: &str = "res://name_label.tscn";

/// Child `CanvasItem` node kind managed per entity by `EntityDrawer`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EntityChildNode {
    SkinSprite,
    FaceSprite,
    HatSprite,
    NameLabel,
}

impl EntityChildNode {
    /// Returns `true` for the three `Sprite2D` cosmetic layers, `false` for `NameLabel`.
    pub const fn is_sprite(self) -> bool {
        !matches!(self, EntityChildNode::NameLabel)
    }

    /// Returns the corresponding `GraphwarTextureLoader` lookup method name, or `None` for `NameLabel`.
    pub const fn texture_method(self) -> Option<&'static str> {
        match self {
            EntityChildNode::SkinSprite => Some("get_skin_texture"),
            EntityChildNode::FaceSprite => Some("get_face_texture"),
            EntityChildNode::HatSprite => Some("get_hat_texture"),
            EntityChildNode::NameLabel => None,
        }
    }

    /// Zero-based sprite cache table index matching child stacking order (`Skin` -> `Face` -> `Hat`).
    pub const fn sprite_index(self) -> Option<usize> {
        match self {
            EntityChildNode::SkinSprite => Some(0),
            EntityChildNode::FaceSprite => Some(1),
            EntityChildNode::HatSprite => Some(2),
            EntityChildNode::NameLabel => None,
        }
    }
}

/// Child node kinds owned by `EntityDrawer` in `process` creation and stacking order.
pub const ENTITY_CHILD_NODES: [EntityChildNode; 4] = [
    EntityChildNode::SkinSprite,
    EntityChildNode::FaceSprite,
    EntityChildNode::HatSprite,
    EntityChildNode::NameLabel,
];

/// `CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS` (`4`) applied to all entity `Sprite2D` nodes.
pub const SPRITE_TEXTURE_FILTER: i32 = 4;

/// `Sprite2D::flip_v` value (`true`) applied to all entity `Sprite2D` nodes to compensate for negative Y scale.
pub const SPRITE_FLIP_V: bool = true;

/// Returns `true` when the board should mirror horizontally (only Team 2 has local humans, or only Team 2 has a local human on turn).
pub fn team_mirror(packed: u32) -> bool {
    let only_team2 = packed & 0x101 == 0x100;
    let only_team2_on_turn = packed & 0x1_0000 == 0 && packed >= 0x100_0000;
    only_team2 || only_team2_on_turn
}

/// Signed horizontal scale multiplier (`-1.0` when mirrored, `+1.0` otherwise).
pub fn team_mirror_sign(packed: u32) -> f32 {
    if team_mirror(packed) {
        -1.0
    } else {
        1.0
    }
}

/// Board width in world units (`50.0`) used to compute pixels per board unit (`k = control_width / 50.0`).
pub const PIXELS_PER_UNIT_DIVISOR: f32 = 50.0;

/// Reference sprite pixel width (`128.0`) normalized against the loaded texture width.
pub const SPRITE_BASE_SIZE: f32 = 128.0;

/// Horizontal sprite scale divisor (`60.0`).
pub const SPRITE_SCALE_DIVISOR: f32 = 60.0;

/// Vertical sprite scale divisor (`-60.0`, flipping screen Y relative to board Y).
pub const SPRITE_SCALE_DIVISOR_NEG: f32 = -60.0;

/// Computed `Node2D` transform and horizontal flip state for an entity's `Sprite2D` layers.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct SpriteTransform {
    pub position: Vec2,
    pub scale: Vec2,
    pub flip_h: bool,
}

/// Computes `position`, `scale`, and `flip_h` for an entity sprite at board coordinates `(x, y)`.
pub fn sprite_transform(
    size: Vec2,
    packed: u32,
    tex_width: u32,
    x: f64,
    y: f64,
) -> SpriteTransform {
    let k = size.x as f32 / PIXELS_PER_UNIT_DIVISOR;
    let s = team_mirror_sign(packed);
    let fx = x as f32;
    let fy = y as f32;
    let tex = tex_width as f32;
    let unit = SPRITE_BASE_SIZE / tex;
    SpriteTransform {
        position: Vec2::new(
            (size.x as f32 * 0.5 + s * k * fx) as f64,
            (size.y as f32 * 0.5 - k * fy) as f64,
        ),
        scale: Vec2::new(
            ((s * k / SPRITE_SCALE_DIVISOR) * unit) as f64,
            ((k / SPRITE_SCALE_DIVISOR_NEG) * unit) as f64,
        ),
        flip_h: x > 0.0,
    }
}

/// Computed control position and modulation color for a soldier's `RichTextLabel`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct NameLabelLayout {
    pub position: Vec2,
    pub modulate: Color,
}

/// Computes horizontal clamping, top-edge flip placement, and fade modulation for a soldier's name label.
pub fn name_label_layout(
    label_size: Vec2,
    min_size: Vec2,
    packed: u32,
    x: f64,
    y: f64,
    alpha: f64,
) -> NameLabelLayout {
    let (w, h) = (label_size.x as f32, label_size.y as f32);
    let (mw, mh) = (min_size.x as f32, min_size.y as f32);
    let k = w / PIXELS_PER_UNIT_DIVISOR;
    let s = team_mirror_sign(packed);
    let (fx, fy) = (x as f32, y as f32);

    let cx = w * 0.5 + s * k * fx - mw * 0.5;
    let cx = if cx < 0.0 { 0.0 } else { cx };
    let x_pos = if mw + cx > w { w - mw } else { cx };

    let base = (h * 0.5 - k * fy) + k * (-1.5) - mh * 0.5;
    let alt = base + (k * 1.75 + mh * 0.5);
    let y_pos = if base < 0.0 { alt } else { base };

    NameLabelLayout {
        position: Vec2::new(x_pos as f64, y_pos as f64),
        modulate: Color::new(1.0, 1.0, 1.0, alpha as f32),
    }
}

/// Duration in ticks over which a dead soldier's name label fades out.
pub const DEATH_FADE_TICKS: u32 = 60;

/// Negative divisor (`-60.0f64`) used in the linear death-fade formula `1.0 + dead_ticks / -60.0`.
pub const DEATH_FADE_DIVISOR: f64 = -60.0;

/// Computes name-label opacity `dead_ticks` after death (`0.0` once `dead_ticks >= 60`).
pub fn death_alpha(dead_ticks: u32) -> f64 {
    if dead_ticks >= DEATH_FADE_TICKS {
        return 0.0;
    }
    let a = dead_ticks as f64 / DEATH_FADE_DIVISOR + 1.0;
    if a > 0.0 {
        a
    } else {
        0.0
    }
}

/// Styled `RichTextLabel` content built when a soldier's owning player has a registered `NameInfo`.
#[derive(Debug, Clone, PartialEq)]
pub struct NameLabelContent {
    pub text: String,
    pub color: Color,
    pub font_size: i32,
    pub outline_size: i32,
    pub outline_color: Color,
}

impl NameLabelContent {
    pub fn for_soldier(
        id: u32,
        width: f32,
        soldiers: &crate::graphwar_soldier_manager::SoldierTable,
        names: &crate::graphwar_name_manager::GraphwarNameManager,
        colors: &crate::graphwar_color_manager::GraphwarColorManager,
    ) -> Option<Self> {
        let owner = soldiers.get_soldier_owner(id)?;
        let name = names.get_name(owner)?;
        Some(Self {
            text: format!(" {name} "),
            color: Color::from_packed_rgb(colors.get_color(owner).map_or(0, |c| c.to_u32())),
            font_size: (width / PIXELS_PER_UNIT_DIVISOR) as i32,
            outline_size: 2,
            outline_color: Color::from_packed_rgb(0),
        })
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/entity_drawer_model.rs");

#[cfg(feature = "gdext-bindings")]
mod node_class {
    //! Godot `Control` subclass implementing `EntityDrawer`.

    use std::cell::RefCell;
    #[cfg(not(feature = "player-build"))]
    use std::collections::BTreeMap;
    use std::collections::HashMap;
    use std::rc::Rc;

    #[cfg(not(feature = "player-build"))]
    use godot::classes::image::Format;
    #[cfg(not(feature = "player-build"))]
    use godot::classes::{FileAccess, Image, ImageTexture, ResourceLoader, Texture2D};
    use godot::classes::{
        canvas_item::TextureFilter, Control, IControl, PackedScene, RichTextLabel, Sprite2D,
    };
    #[cfg(not(feature = "player-build"))]
    use godot::obj::Singleton;
    use godot::prelude::*;

    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_turn_manager::GraphwarTurnManager;
    use crate::entity_drawer::{self, EntityChildNode, Vec2 as BoardVec2};
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_life_manager::LifeState;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_texture_loader::{GraphwarTextureLoader, TextureKind};
    #[cfg(not(feature = "player-build"))]
    use crate::player_showcase::{DEFAULT_FACE, DEFAULT_HAT, DEFAULT_SKIN};

    /// Edge length in pixels for generated solid-color fallback textures when asset files are absent.
    pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

    /// Default directory containing extracted texture assets.
    pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    /// Asset manifest filename checked by `assets_available`.
    pub const ASSETS_MANIFEST: &str = "MANIFEST.tsv";

    /// Candidate container extensions probed when resolving `res://<dir>/<name>.svg` under `assets_root`.
    pub const TEXTURE_EXTS: [&str; 4] = ["ctex", "png", "webp", "svg"];

    /// Maps a canonical `res://<dir>/<name>.svg` path to candidate asset files under `assets_root`.
    pub fn asset_candidates(assets_root: &str, res_path: &str) -> Vec<String> {
        let rel = res_path.strip_prefix("res://").unwrap_or(res_path);
        let stem = rel.strip_suffix(".svg").unwrap_or(rel);
        TEXTURE_EXTS
            .iter()
            .map(|ext| format!("{assets_root}/{stem}.{ext}"))
            .collect()
    }

    /// Default packed RGB color (opaque red) used by standalone ring previews when no entity color is bound.
    pub const DEFAULT_TEAM_COLOR: i64 = 0x0000_00ff;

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

    /// Computes `(pos.x, pos.y, scale.x, scale.y)` for the `draw_set_transform` call in `EntityDrawer::draw`.
    pub fn ring_transform(size: Vector2, packed: u32) -> (f32, f32, f32, f32) {
        let k = size.x / entity_drawer::PIXELS_PER_UNIT_DIVISOR;
        let flip = entity_drawer::team_mirror(packed);
        let sx = if flip { -k } else { k };
        (size.x * 0.5, size.y * 0.5, sx, -k)
    }

    fn color_of(c: entity_drawer::Color) -> Color {
        Color::from_rgba(c.r, c.g, c.b, c.a)
    }

    /// Manages 3 `Sprite2D` layers and 1 `RichTextLabel` per positioned entity, and draws turn rings/arrows.
    #[derive(GodotClass)]
    #[class(base = Control)]
    #[repr(C)]
    pub struct EntityDrawer {
        base: Base<Control>,
        closing_ticks: HashMap<u32, f64>,
        sprites: [HashMap<u32, Gd<Sprite2D>>; 3],
        name_labels: HashMap<u32, Gd<RichTextLabel>>,
        pub(crate) kernel_dirty: bool,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_team_color, set = diag_set_team_color)]
        team_color: PhantomVar<i64>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_team_overview, set = diag_set_team_overview)]
        team_overview: PhantomVar<i64>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_texture_size, set = diag_set_texture_size)]
        texture_size: PhantomVar<i64>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_assets_root, set = diag_set_assets_root)]
        assets_root: PhantomVar<GString>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_pos_table_enabled, set = diag_set_pos_table_enabled)]
        pos_table_enabled: PhantomVar<bool>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_gate_query_enabled, set = diag_set_gate_query_enabled)]
        gate_query_enabled: PhantomVar<bool>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_show_ring_arrows, set = diag_set_show_ring_arrows)]
        show_ring_arrows: PhantomVar<bool>,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let base = size_of::<Base<Control>>();
        assert!(matches!(base, 24 | 32));
        assert!(offset_of!(EntityDrawer, closing_ticks) == base);
        assert!(offset_of!(EntityDrawer, sprites) == base + 0x30);
        assert!(offset_of!(EntityDrawer, name_labels) == base + 0xc0);
        assert!(offset_of!(EntityDrawer, kernel_dirty) == base + 0xf0);
        assert!(size_of::<EntityDrawer>() == base + 0xf8);
    };

    impl EntityDrawer {
        fn scene_root(&self) -> Option<Gd<GraphwarRootNode>> {
            use crate::graphwar_nodes::GraphwarNodes;

            let node = self.to_gd().upcast::<godot::classes::Node>();
            #[cfg(not(feature = "player-build"))]
            if !node.is_inside_tree() {
                return None;
            }
            let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node, "GraphwarRootNode");
            #[cfg(feature = "player-build")]
            let root = Some(root.unwrap());
            root
        }

        fn live_backend(&self) -> Option<Rc<RefCell<crate::graphwar_backend::GraphwarBackend>>> {
            let root = self.scene_root()?;
            let backend = root.bind().get_graphwar_backend();
            Some(backend)
        }

        fn remove_sprites_from_hashmap(
            sprites: &mut HashMap<u32, Gd<Sprite2D>>,
            positions: &GraphwarPlanePosManager,
        ) {
            sprites.retain(|&id, sprite| {
                if positions.get_position(id).is_some() {
                    return true;
                }
                sprite.queue_free();
                false
            });
        }

        fn remove_labels_from_hashmap(
            labels: &mut HashMap<u32, Gd<RichTextLabel>>,
            positions: &GraphwarPlanePosManager,
        ) {
            labels.retain(|&id, label| {
                if positions.get_position(id).is_some() {
                    return true;
                }
                label.queue_free();
                false
            });
        }

        /// Queues all cached sprites and name labels for deletion when the client disconnects.
        #[cfg(not(feature = "player-build"))]
        pub(crate) fn clear_live_nodes(&mut self) {
            for table in &mut self.sprites {
                for (_, mut sprite) in table.drain() {
                    sprite.queue_free();
                }
            }
            for (_, mut label) in self.name_labels.drain() {
                label.queue_free();
            }
            self.kernel_dirty = true;
        }

        fn draw_rings(&mut self, client: &GraphwarGameClient) {
            use crate::graphwar_color_manager::GraphwarColorManager;
            use crate::graphwar_computer_player_manager::ComputerPlayers;
            use crate::graphwar_game_state_manager::GraphwarGameStateManager;
            use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
            use crate::graphwar_soldier_manager::SoldierTable;
            use crate::graphwar_tick_handler::GraphwarTickHandler;
            use crate::graphwar_turn_manager::GraphwarTurnManager;

            let positions = client.get_module::<GraphwarPlanePosManager>();
            let positions = positions.borrow();
            let life = client.get_module::<LifeState>();
            let life = life.borrow();
            let turns = client.get_module::<GraphwarTurnManager>();
            let turns = turns.borrow();
            let local = client.get_module::<GraphwarLocalPlayerManager>();
            let local = local.borrow();
            let bots = client.get_module::<ComputerPlayers>();
            let bots = bots.borrow();
            let soldiers = client.get_module::<SoldierTable>();
            let soldiers = soldiers.borrow();
            let state = client.get_module::<GraphwarGameStateManager>();
            let state = state.borrow();
            let colors = client.get_module::<GraphwarColorManager>();
            let colors = colors.borrow();
            let clock = client.get_module::<GraphwarTickHandler>();
            let clock = clock.borrow();
            let tick = clock.get_fractional_tick();

            for id in positions.get_all_positions() {
                let Some(input) = entity_drawer::ring_input(
                    id, tick, &mut self.closing_ticks, &positions, &life, &turns,
                    &state.pending_fire, &soldiers, &colors,
                ) else {
                    continue;
                };
                self.draw_arcs(i64::from(id), input);
                if let Some(owner) = soldiers.get_soldier_owner(id) {
                    if local.is_local_player(owner) && !bots.is_computer_player(owner) {
                        self.draw_arrows(input);
                    }
                }
            }
        }

        fn begin_rings(&mut self, size: Vector2, packed: u32) {
            let (tx, ty, sx, sy) = ring_transform(size, packed);
            #[cfg(not(feature = "player-build"))]
            self.diag_begin_draw_record([tx as f64, ty as f64, sx as f64, sy as f64]);
            self.base_mut()
                .draw_set_transform_ex(Vector2::new(tx, ty))
                .rotation(0.0)
                .scale(Vector2::new(sx, sy))
                .done();
        }

        fn draw_arcs(&mut self, _id: i64, input: entity_drawer::EntityRingInput) {
            use entity_drawer::{ARC_ANTIALIASED, ARC_POINT_COUNT, ARC_WIDTH};
            #[cfg(not(feature = "player-build"))]
            self.diag_push_drawn_id(_id);

            let center = Vector2::new(input.center.x as f32, input.center.y as f32);
            let radius = entity_drawer::drawn_radius(input.pos_radius) as f32;
            let color = color_of(input.color);
            for (start, end) in input.arcs() {
                self.base_mut()
                    .draw_arc_ex(center, radius, start as f32, end as f32, ARC_POINT_COUNT as i32, color)
                    .width(ARC_WIDTH)
                    .antialiased(ARC_ANTIALIASED)
                    .done();
                #[cfg(not(feature = "player-build"))]
                self.diag_push_arc(ArcRecord {
                    center: (center.x, center.y),
                    radius,
                    start_angle: start as f32,
                    end_angle: end as f32,
                    point_count: ARC_POINT_COUNT as i32,
                    width: ARC_WIDTH,
                    antialiased: ARC_ANTIALIASED,
                    color: (color.r, color.g, color.b, color.a),
                });
            }
        }

        fn draw_arrows(&mut self, input: entity_drawer::EntityRingInput) {
            // Arrow radius is scaled before narrowing to f32.
            let radius = input.pos_radius * entity_drawer::RADIUS_SCALE;
            for angle in entity_drawer::segment_angles(input.v) {
                self.draw_offset_triangle(input.center, radius, angle, input.color);
            }
        }

        fn layout_team_overview(&self, client: Option<&GraphwarGameClient>) -> u32 {
            #[cfg(not(feature = "player-build"))]
            if client.is_none() {
                return self.diag_read_team_overview() as u32;
            }
            crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(client).packed()
        }

        fn update_sprite(
            &self,
            sprite: &mut Gd<Sprite2D>,
            board: BoardVec2,
            client: Option<&GraphwarGameClient>,
        ) {
            let size = self.base().get_size();
            let team_overview = self.layout_team_overview(client);
            let tex_width = sprite.get_texture().unwrap().get_width() as u32;
            let transform = entity_drawer::sprite_transform(
                BoardVec2::new(size.x as f64, size.y as f64),
                team_overview,
                tex_width,
                board.x,
                board.y,
            );
            sprite.set_scale(Vector2::new(
                transform.scale.x as f32,
                transform.scale.y as f32,
            ));
            sprite.set_position(Vector2::new(
                transform.position.x as f32,
                transform.position.y as f32,
            ));
            sprite.set_visible(true);
            sprite.set_flip_h(transform.flip_h);
        }

        /// Positions a soldier's `RichTextLabel` above (or below near the top edge) and sets its fade alpha.
        fn update_name_label(
            &self,
            label: &mut Gd<RichTextLabel>,
            board: BoardVec2,
            alpha: f64,
            client: Option<&GraphwarGameClient>,
        ) {
            let size = self.base().get_size();
            let team_overview = self.layout_team_overview(client);
            let min_size = label.get_minimum_size();
            let layout = entity_drawer::name_label_layout(
                BoardVec2::new(size.x as f64, size.y as f64),
                BoardVec2::new(min_size.x as f64, min_size.y as f64),
                team_overview,
                board.x,
                board.y,
                alpha,
            );
            label.set_modulate(color_of(layout.modulate));
            label.set_position(Vector2::new(
                layout.position.x as f32,
                layout.position.y as f32,
            ));
            label.set_visible(true);
        }

        /// Draws one inward-pointing arrow triangle via `CanvasItem::draw_polygon`.
        fn draw_offset_triangle(
            &mut self,
            center: BoardVec2,
            r: f64,
            theta: f64,
            color: entity_drawer::Color,
        ) {
            let points = entity_drawer::arrow_head(center, r, theta)
                .map(|p| Vector2::new(p.x as f32, p.y as f32));
            let vertices = PackedVector2Array::from(&points[..]);
            let colors = PackedColorArray::from(&[color_of(color); 3][..]);
            self.base_mut().draw_polygon(&vertices, &colors);
            #[cfg(not(feature = "player-build"))]
            self.diag_push_poly(points.to_vec());
        }
    }

    #[godot_api]
    impl EntityDrawer {
        fn layout_entity(
            &mut self,
            id: i64,
            board: BoardVec2,
            dirty: bool,
            alive: bool,
            show_names: bool,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
            death_age: impl FnOnce() -> Option<u32>,
        ) {
            if alive && !dirty {
                return;
            }
            let client = live.map(|(client, _)| client);
            if dirty {
                // Each layer is ready before the next one enters the tree.
                let apply = |drawer: &Self, mut sprite: Gd<Sprite2D>| {
                    if alive {
                        drawer.update_sprite(&mut sprite, board, client);
                    } else {
                        sprite.set_visible(false);
                    }
                };
                if let Some(skin) = self.get_entity_skin_sprite(id, live) {
                    apply(self, skin);
                }
                if let Some(face) = self.get_entity_face_sprite(id, live) {
                    apply(self, face);
                }
                if let Some(hat) = self.get_entity_hat_sprite(id, live) {
                    apply(self, hat);
                }
            }
            let Some(mut label) = self.get_entity_name_label(id, client) else {
                return;
            };
            let alpha = if alive {
                show_names.then_some(1.0)
            } else {
                death_age()
                    .filter(|&age| age < entity_drawer::DEATH_FADE_TICKS)
                    .map(entity_drawer::death_alpha)
            };
            if let Some(alpha) = alpha {
                self.update_name_label(&mut label, board, alpha, client);
            } else if label.is_visible() {
                label.set_visible(false);
            }
        }

        #[func]
        fn on_resized(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_resized_calls();
            self.kernel_dirty = true;
            #[cfg(not(feature = "player-build"))]
            if self.scene_root().is_none() {
                self.relayout();
            }
        }

        /// Lazily fetches or creates the cached skin `Sprite2D` for entity `id`.
        fn get_entity_skin_sprite(
            &mut self,
            id: i64,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
        ) -> Option<Gd<Sprite2D>> {
            self.entity_sprite(id, EntityChildNode::SkinSprite, live)
        }

        /// Lazily fetches or creates the cached face `Sprite2D` for entity `id`.
        fn get_entity_face_sprite(
            &mut self,
            id: i64,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
        ) -> Option<Gd<Sprite2D>> {
            self.entity_sprite(id, EntityChildNode::FaceSprite, live)
        }

        /// Lazily fetches or creates the cached hat `Sprite2D` for entity `id`.
        fn get_entity_hat_sprite(
            &mut self,
            id: i64,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
        ) -> Option<Gd<Sprite2D>> {
            self.entity_sprite(id, EntityChildNode::HatSprite, live)
        }

        /// Fetches or rebuilds the `RichTextLabel` name label for entity `id` (`res://name_label.tscn`).
        /// Rebuilds the node on dirty live frames so text, color, and font size stay synchronized.
        fn get_entity_name_label(
            &mut self,
            id: i64,
            live_client: Option<&GraphwarGameClient>,
        ) -> Option<Gd<RichTextLabel>> {
            let key = u32::try_from(id).ok()?;
            if let Some(label) = self.name_labels.get(&key) {
                if live_client.is_none() || !self.kernel_dirty {
                    return Some(label.clone());
                }
                self.name_labels.remove(&key)?.queue_free();
            }

            let Some(client) = live_client else {
                #[cfg(not(feature = "player-build"))]
                return self.diag_create_name_label(key);
                #[cfg(feature = "player-build")]
                return None;
            };
            let soldiers = client.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
            let soldiers = soldiers.borrow();
            let names = client.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
            let names = names.borrow();
            let colors = client.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
            let colors = colors.borrow();
            let content = entity_drawer::NameLabelContent::for_soldier(
                key,
                self.base().get_size().x,
                &soldiers,
                &names,
                &colors,
            )?;
            let mut label = load::<PackedScene>(entity_drawer::NAME_LABEL_SCENE)
                .instantiate_as::<RichTextLabel>();
            label.push_color(color_of(content.color));
            label.push_font_size(content.font_size);
            label.push_outline_size(content.outline_size);
            label.push_outline_color(color_of(content.outline_color));
            label.append_text(&GString::from(content.text.as_str()));
            label.pop();
            label.pop();
            label.pop();
            self.base_mut().add_child(&label);
            self.name_labels.insert(key, label.clone());
            Some(label)
        }

        fn entity_sprite(
            &mut self,
            id: i64,
            kind: EntityChildNode,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
        ) -> Option<Gd<Sprite2D>> {
            let key = u32::try_from(id).ok()?;
            let index = kind.sprite_index()?;
            if let Some(sprite) = self.sprites[index].get(&key) {
                return Some(sprite.clone());
            }
            let graphics_handle;
            let graphics;
            let texture = if let Some((client, loader)) = live {
                graphics_handle =
                    client.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
                graphics = graphics_handle.borrow();
                match kind {
                    EntityChildNode::SkinSprite => {
                        loader.get_skin_texture(graphics.get_skin_graphics(key)?)
                    }
                    EntityChildNode::FaceSprite => {
                        loader.get_face_texture(graphics.get_face_graphics(key)?)
                    }
                    EntityChildNode::HatSprite => {
                        loader.get_hat_texture(graphics.get_hat_graphics(key)?)
                    }
                    EntityChildNode::NameLabel => None,
                }?
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    let name = self.diag_entity_look_name(id, kind)?;
                    self.texture_for(kind, &name)?
                }
                #[cfg(feature = "player-build")]
                {
                    return None;
                }
            };
            let mut sprite = Sprite2D::new_alloc();
            sprite.set_texture(&texture);
            sprite.set_texture_filter(TextureFilter::LINEAR_WITH_MIPMAPS);
            sprite.set_flip_v(entity_drawer::SPRITE_FLIP_V);
            self.base_mut().add_child(&sprite);
            self.sprites[index].insert(key, sprite.clone());
            Some(sprite)
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_team_color(&self) -> i64 {
            self.diag_read_team_color()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_team_color(&mut self, value: i64) {
            self.diag_write_team_color(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_team_overview(&self) -> i64 {
            self.diag_read_team_overview()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_team_overview(&mut self, value: i64) {
            self.diag_write_team_overview(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_texture_size(&self) -> i64 {
            self.diag_read_texture_size()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_texture_size(&mut self, value: i64) {
            self.diag_write_texture_size(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_assets_root(&self) -> GString {
            self.diag_read_assets_root()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_assets_root(&mut self, value: GString) {
            self.diag_write_assets_root(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_pos_table_enabled(&self) -> bool {
            self.diag_read_pos_table_enabled()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_pos_table_enabled(&mut self, value: bool) {
            self.diag_write_pos_table_enabled(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_gate_query_enabled(&self) -> bool {
            self.diag_read_gate_query_enabled()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_gate_query_enabled(&mut self, value: bool) {
            self.diag_write_gate_query_enabled(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_show_ring_arrows(&self) -> bool {
            self.diag_read_show_ring_arrows()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_show_ring_arrows(&mut self, value: bool) {
            self.diag_write_show_ring_arrows(value);
        }
    }

    #[godot_api]
    impl IControl for EntityDrawer {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                closing_ticks: HashMap::new(),
                sprites: Default::default(),
                name_labels: HashMap::new(),
                kernel_dirty: true,
                #[cfg(not(feature = "player-build"))]
                team_color: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                team_overview: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                texture_size: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                assets_root: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                pos_table_enabled: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                gate_query_enabled: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                show_ring_arrows: PhantomVar::default(),
            }
        }

        /// Connects `resized` -> `on_resized`, marks the drawer dirty, and subscribes to the six [`READY_EVENTS`].
        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_ready_calls();

            let myself = self.to_gd();
            let callable = myself.callable(entity_drawer::RESIZED_HANDLER);
            let err = self
                .base_mut()
                .connect(entity_drawer::RESIZED_SIGNAL, &callable);
            if err != godot::global::Error::OK {
                godot_warn!("EntityDrawer::ready: failed to connect resized signal: {err:?}");
            }
            self.kernel_dirty = true;
            let Some(backend) = self.live_backend() else {
                return;
            };
            let mut backend = backend.borrow_mut();
            for event in entity_drawer::READY_EVENTS {
                let mut drawer = self.to_gd();
                backend.subscribe_to_event(event, move |_| {
                    drawer.bind_mut().kernel_dirty = true;
                });
                #[cfg(not(feature = "player-build"))]
                self.diag_inc_kernel_subscriptions();
            }
        }

        /// Updates sprite layers on dirty frames, fades dead name labels every frame, frees removed entities, and queues a redraw.
        fn process(&mut self, _delta: f64) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_process_calls();
            if let Some(root) = self.scene_root() {
                use crate::graphwar_tick_handler::GraphwarTickHandler;

                let (backend, loader, play) = {
                    let root = root.bind();
                    (
                        root.get_graphwar_backend(),
                        root.get_texture_loader(),
                        root.play_screen_control(),
                    )
                };
                let backend = backend.borrow();
                let loader = loader.borrow();
                let play = play.as_ref().map(|screen| screen.borrow());
                let show_names = play.as_ref().is_none_or(|screen| screen.show_names());
                let Some(client) = backend.client.as_ref() else {
                    return;
                };
                let positions = client.get_module::<GraphwarPlanePosManager>();
                let positions = positions.borrow();
                let life = client.get_module::<LifeState>();
                let life = life.borrow();
                let tick = client.get_module::<GraphwarTickHandler>().borrow().current_tick();
                #[cfg(not(feature = "player-build"))]
                self.diag_sync_live_state(i64::from(self.layout_team_overview(Some(client))), show_names);

                for id in positions.get_all_positions() {
                    let Some(pos) = positions.get_position(id) else {
                        continue;
                    };
                    self.layout_entity(
                        i64::from(id),
                        BoardVec2::new(pos.pos_x, pos.pos_y),
                        self.kernel_dirty,
                        life.get_alive(id) != Some(false),
                        show_names,
                        Some((client, &loader)),
                        || life.get_death_tick(id).map(|start| tick.saturating_sub(start)),
                    );
                }
                self.kernel_dirty = false;
                let positions = client.get_module::<GraphwarPlanePosManager>();
                let positions = positions.borrow();
                for table in &mut self.sprites {
                    Self::remove_sprites_from_hashmap(table, &positions);
                }
                Self::remove_labels_from_hashmap(&mut self.name_labels, &positions);
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    self.layout_entities(true);
                    self.kernel_dirty = false;
                }
            }
            self.base_mut().queue_redraw();
        }

        /// Draws three rotating arcs for each active soldier, followed by three directional arrows for local human soldiers.
        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_draw_calls();
            if let Some(backend) = self.live_backend() {
                let backend = backend.borrow();
                let Some(client) = backend.client.as_ref() else {
                    #[cfg(not(feature = "player-build"))]
                    self.diag_clear_last_draw();
                    return;
                };
                let size = self.base().get_size();
                self.begin_rings(size, self.layout_team_overview(Some(client)));
                self.draw_rings(client);
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    let (packed, rings) = self.diag_standalone_rings();
                    self.begin_rings(self.base().get_size(), packed);
                    for (id, input, arrows) in rings {
                        self.draw_arcs(id, input);
                        if arrows {
                            self.draw_arrows(input);
                        }
                    }
                }
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_finish_draw_record();
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/entity_drawer_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/entity_drawer__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
