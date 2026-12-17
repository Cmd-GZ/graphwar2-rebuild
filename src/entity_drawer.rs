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

/// Canvas primitive emitted by `EntityDrawer::draw`.
#[derive(Clone, Debug, PartialEq)]
pub enum Primitive {
    Arc {
        center: Vec2,
        radius: f64,
        start_angle: f64,
        end_angle: f64,
        point_count: u32,
        color: Color,
        width: f64,
        antialiased: bool,
    },
    Polygon {
        points: Vec<Vec2>,
        colors: Vec<Color>,
    },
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

/// Builds the three turn-indicator `Arc` primitives for a soldier.
pub fn ring_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let h = half_angle(input.v, input.base);
    let r = drawn_radius(input.pos_radius);
    segment_angles(input.v)
        .iter()
        .map(|&a| Primitive::Arc {
            center: input.center,
            radius: r,
            start_angle: a - h,
            end_angle: a + h,
            point_count: ARC_POINT_COUNT,
            color: input.color,
            width: ARC_WIDTH as f64,
            antialiased: ARC_ANTIALIASED,
        })
        .collect()
}

/// Builds the three directional `Polygon` arrow primitives aligned with the three ring arcs.
pub fn arrow_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let r = input.pos_radius * RADIUS_SCALE;
    segment_angles(input.v)
        .iter()
        .map(|&a| Primitive::Polygon {
            points: arrow_head(input.center, r, a).to_vec(),
            colors: vec![input.color; 3],
        })
        .collect()
}

/// Builds all primitives for an active local human soldier (three arcs followed by three arrows).
pub fn entity_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let mut out = ring_primitives(input);
    out.extend(arrow_primitives(input));
    out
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

/// Builds a single solid-colored arrow triangle (`EntityDrawer::draw_offset_triangle`).
pub fn offset_triangle(center: Vec2, r: f64, theta: f64, color: Color) -> Primitive {
    Primitive::Polygon {
        points: arrow_head(center, r, theta).to_vec(),
        colors: vec![color; 3],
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

/// Engine or test-recorder host seam for [`EntityDrawerCore`].
pub trait EntityDrawerHost {
    fn queue_redraw(&mut self);
    fn create_sprite(
        &mut self,
        entity_id: u32,
        layer: EntityChildNode,
        texture_path: &str,
        texture_filter: i32,
        flip_v: bool,
    ) -> (u64, u32);
    fn update_sprite(&mut self, handle: u64, transform: SpriteTransform, visible: bool);
    fn set_sprite_visible(&mut self, handle: u64, visible: bool);
    fn create_name_label(&mut self, entity_id: u32, content: &NameLabelContent) -> (u64, Vec2);
    fn get_name_label_min_size(&self, handle: u64) -> Vec2;
    fn update_name_label(&mut self, handle: u64, layout: NameLabelLayout, visible: bool);
    fn name_label_visible(&self, handle: u64) -> bool;
    fn set_name_label_visible(&mut self, handle: u64, visible: bool);
    fn queue_free_node(&mut self, handle: u64);
    fn draw_set_transform(&mut self, position: Vec2, rotation: f32, scale: Vec2);
    fn draw_arc(
        &mut self,
        center: Vec2,
        radius: f64,
        start_angle: f64,
        end_angle: f64,
        point_count: u32,
        color: Color,
        width: f64,
        antialiased: bool,
    );
    fn draw_polygon(&mut self, points: &[Vec2], colors: &[Color]);
}

/// Live manager context passed to [`EntityDrawerCore::process_live`].
pub struct EntityProcessContext<'a> {
    pub size: Vec2,
    pub team_overview: u32,
    pub show_names: bool,
    pub pos_mgr: &'a crate::graphwar_plane_pos_manager::GraphwarPlanePosManager,
    pub life: &'a crate::graphwar_life_manager::LifeState,
    pub graphics: &'a crate::graphwar_graphics_manager::GraphwarGraphicsManager,
    pub names: &'a crate::graphwar_name_manager::GraphwarNameManager,
    pub colors: &'a crate::graphwar_color_manager::GraphwarColorManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub tick_handler: &'a crate::graphwar_tick_handler::GraphwarTickHandler,
    pub textures: &'a crate::graphwar_texture_loader::GraphwarTextureLoader,
}

/// Live manager context passed to [`EntityDrawerCore::draw_live`].
pub struct EntityDrawContext<'a> {
    pub size: Vec2,
    pub team_overview: u32,
    pub pos_mgr: &'a crate::graphwar_plane_pos_manager::GraphwarPlanePosManager,
    pub life: &'a crate::graphwar_life_manager::LifeState,
    pub turns: &'a crate::graphwar_turn_manager::GraphwarTurnManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub colors: &'a crate::graphwar_color_manager::GraphwarColorManager,
    pub local_players: &'a [u32],
    pub ai_players: &'a [u32],
    /// Entities still awaiting fire submission in `GraphwarGameStateManager`.
    pub pending_fire: &'a [u32],
    pub tick_handler: &'a crate::graphwar_tick_handler::GraphwarTickHandler,
}

impl EntityDrawContext<'_> {
    /// Updates ring-closing start timestamps across all positioned entities, then collects
    /// active ring inputs for entities that are alive and on turn.
    fn rings(
        &self,
        closing_ticks: &mut std::collections::HashMap<u32, f64>,
    ) -> Vec<(u32, EntityRingInput, bool)> {
        let v = self.tick_handler.get_fractional_tick();
        let mut rings = Vec::new();
        for id in self.pos_mgr.get_all_positions() {
            let Some(pos) = self.pos_mgr.get_position(id) else {
                continue;
            };
            let alive = self.life.get_alive(id);
            let on_turn = self.turns.is_on_turn(id);
            if self.pending_fire.contains(&id) {
                closing_ticks.remove(&id);
            } else {
                closing_ticks.entry(id).or_insert(v);
            }
            if alive == Some(false) || !on_turn {
                continue;
            }
            let owner = self.soldiers.get_soldier_owner(id);
            let color = owner
                .and_then(|o| self.colors.get_color(o))
                .map(|c| Color::from_packed_rgb(c.to_u32()))
                .unwrap_or_else(|| Color::from_packed_rgb(0));
            let local = owner
                .is_some_and(|p| self.local_players.contains(&p) && !self.ai_players.contains(&p));
            let input = EntityRingInput {
                center: Vec2::new(pos.pos_x, pos.pos_y),
                pos_radius: pos.radius,
                v,
                base: closing_ticks.get(&id).copied(),
                color,
            };
            rings.push((id, input, local));
        }
        rings
    }
}

#[derive(Clone, Debug)]
struct SpriteSlot {
    handle: u64,
    tex_width: u32,
}

/// Pure-Rust core state of `EntityDrawer` managing dirty flags, sprite/label caches, death fades, and ring animations.
#[derive(Clone, Debug)]
pub struct EntityDrawerCore {
    pub dirty: bool,
    closing_ticks: std::collections::HashMap<u32, f64>,
    sprites: [std::collections::HashMap<u32, SpriteSlot>; 3],
    name_labels: std::collections::HashMap<u32, u64>,
}

impl Default for EntityDrawerCore {
    fn default() -> Self {
        Self::new()
    }
}

impl EntityDrawerCore {
    pub fn new() -> Self {
        Self {
            dirty: true,
            closing_ticks: std::collections::HashMap::new(),
            sprites: Default::default(),
            name_labels: Default::default(),
        }
    }

    pub fn mark_dirty(&mut self) {
        self.dirty = true;
    }

    /// Marks the drawer dirty if `event_name` is one of [`READY_EVENTS`].
    pub fn on_backend_event(&mut self, event_name: &str) -> bool {
        if READY_EVENTS.contains(&event_name) {
            self.dirty = true;
            true
        } else {
            false
        }
    }

    pub fn sprite_node_count(&self) -> usize {
        self.sprites.iter().map(|table| table.len()).sum()
    }

    pub fn name_label_count(&self) -> usize {
        self.name_labels.len()
    }

    /// Returns the fractional tick recorded when `entity_id` first left `pending_fire`.
    pub fn turn_start_tick(&self, entity_id: u32) -> Option<f64> {
        self.closing_ticks.get(&entity_id).copied()
    }

    pub fn label_for(
        &mut self,
        id: u32,
        ctx: &EntityProcessContext<'_>,
        host: &mut dyn EntityDrawerHost,
    ) -> Option<(u64, Vec2)> {
        if let Some(&handle) = self.name_labels.get(&id) {
            if !self.dirty {
                return Some((handle, host.get_name_label_min_size(handle)));
            }
            host.queue_free_node(handle);
            self.name_labels.remove(&id);
        }
        let content = NameLabelContent::for_soldier(
            id,
            ctx.size.x as f32,
            ctx.soldiers,
            ctx.names,
            ctx.colors,
        )?;
        let (handle, size) = host.create_name_label(id, &content);
        self.name_labels.insert(id, handle);
        Some((handle, size))
    }

    /// Synchronizes sprites and name labels, updates 60-tick death fades, frees removed entities, and queues a redraw.
    pub fn process_live(&mut self, ctx: &EntityProcessContext<'_>, host: &mut dyn EntityDrawerHost) {
        use crate::graphwar_graphics_manager::GraphicsKind;

        for id in ctx.pos_mgr.get_all_positions() {
            let Some(pos) = ctx.pos_mgr.get_position(id) else {
                continue;
            };
            let alive = ctx.life.get_alive(id) != Some(false);

            if self.dirty {
                for (layer_idx, (child_kind, gfx_kind)) in [
                    (EntityChildNode::SkinSprite, GraphicsKind::Skin),
                    (EntityChildNode::FaceSprite, GraphicsKind::Face),
                    (EntityChildNode::HatSprite, GraphicsKind::Hat),
                ]
                .into_iter()
                .enumerate()
                {
                    let slot = match self.sprites[layer_idx].entry(id) {
                        std::collections::hash_map::Entry::Occupied(o) => o.into_mut(),
                        std::collections::hash_map::Entry::Vacant(v) => {
                            let Some(name) = ctx.graphics.table(gfx_kind).get(&id) else {
                                continue;
                            };
                            let path = match gfx_kind {
                                GraphicsKind::Skin => ctx.textures.get_skin_texture(name),
                                GraphicsKind::Face => ctx.textures.get_face_texture(name),
                                GraphicsKind::Hat => ctx.textures.get_hat_texture(name),
                            };
                            let Some(path) = path else { continue };
                            let (handle, tex_width) = host.create_sprite(
                                id,
                                child_kind,
                                &path,
                                SPRITE_TEXTURE_FILTER,
                                SPRITE_FLIP_V,
                            );
                            v.insert(SpriteSlot { handle, tex_width })
                        }
                    };
                    let (handle, tex_width) = (slot.handle, slot.tex_width);
                    if alive {
                        let transform = sprite_transform(
                            ctx.size,
                            ctx.team_overview,
                            tex_width,
                            pos.pos_x,
                            pos.pos_y,
                        );
                        host.update_sprite(handle, transform, true);
                    } else {
                        host.set_sprite_visible(handle, false);
                    }
                }
            } else if alive {
                continue;
            }
            let Some((handle, min_size)) = self.label_for(id, ctx, host) else {
                continue;
            };
            // Dead name labels fade out unconditionally without checking `show_names`.
            let alpha = if alive {
                ctx.show_names.then_some(1.0)
            } else {
                ctx.life.get_death_tick(id).map(|death_tick| {
                    death_alpha(ctx.tick_handler.current_tick.saturating_sub(death_tick))
                })
            };
            if let Some(alpha) = alpha.filter(|a| *a > 0.0) {
                let layout = name_label_layout(
                    ctx.size,
                    min_size,
                    ctx.team_overview,
                    pos.pos_x,
                    pos.pos_y,
                    alpha,
                );
                host.update_name_label(handle, layout, true);
            } else if alive || host.name_label_visible(handle) {
                host.set_name_label_visible(handle, false);
            }
        }

        self.dirty = false;
        for table in &mut self.sprites {
            table.retain(|&id, slot| {
                let keep = ctx.pos_mgr.get_position(id).is_some();
                if !keep {
                    host.queue_free_node(slot.handle);
                }
                keep
            });
        }
        self.name_labels.retain(|&id, &mut handle| {
            let keep = ctx.pos_mgr.get_position(id).is_some();
            if !keep {
                host.queue_free_node(handle);
            }
            keep
        });

        host.queue_redraw();
    }

    /// Emits the board transform, draws three rotating arcs for each alive on-turn entity,
    /// and appends three directional arrows for entities owned by local human players.
    pub fn draw_live(
        &mut self,
        ctx: &EntityDrawContext<'_>,
        host: &mut dyn EntityDrawerHost,
    ) -> usize {
        let k = ctx.size.x as f32 / PIXELS_PER_UNIT_DIVISOR;
        let sx = team_mirror_sign(ctx.team_overview) * k;
        host.draw_set_transform(
            Vec2::new(ctx.size.x * 0.5, ctx.size.y * 0.5),
            0.0,
            Vec2::new(sx as f64, (-k) as f64),
        );

        let mut emitted = 0usize;
        for (_, input, is_local_human) in ctx.rings(&mut self.closing_ticks) {
            for prim in ring_primitives(input) {
                if let Primitive::Arc {
                    center,
                    radius,
                    start_angle,
                    end_angle,
                    point_count,
                    color,
                    width,
                    antialiased,
                } = prim
                {
                    host.draw_arc(
                        center,
                        radius,
                        start_angle,
                        end_angle,
                        point_count,
                        color,
                        width,
                        antialiased,
                    );
                    emitted += 1;
                }
            }
            if is_local_human {
                for prim in arrow_primitives(input) {
                    if let Primitive::Polygon { points, colors } = prim {
                        host.draw_polygon(&points, &colors);
                        emitted += 1;
                    }
                }
            }
        }
        emitted
    }
}

#[cfg(feature = "gdext-bindings")]
mod node_class {
    //! Godot `Control` subclass implementing `EntityDrawer`.

    use std::cell::RefCell;
    use std::collections::{BTreeMap, HashMap};
    use std::rc::Rc;

    use godot::classes::image::Format;
    use godot::classes::{
        canvas_item::TextureFilter, Control, FileAccess, IControl, Image, ImageTexture,
        PackedScene, ResourceLoader, RichTextLabel, Sprite2D, Texture2D,
    };
    use godot::obj::Singleton;
    use godot::prelude::*;

    use crate::_scaffold::turn_probe::TurnProbe as TurnManager;
    use crate::entity_drawer::{self, EntityChildNode, Vec2 as BoardVec2};
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_life_manager::LifeState;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::{
        GodotTextureLoader, GraphwarTextureLoader, TextureKind,
    };
    use crate::player_showcase::{DEFAULT_FACE, DEFAULT_HAT, DEFAULT_SKIN};

    /// Edge length in pixels for generated solid-color fallback textures when asset files are absent.
    pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

    /// Default directory containing extracted texture assets.
    pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    /// Asset manifest filename checked by `assets_available`.
    pub const ASSETS_MANIFEST: &str = "MANIFEST.tsv";

    /// Candidate container extensions probed when resolving `res://<dir>/<name>.svg` under `assets_root`.
    pub const TEXTURE_EXTS: [&str; 4] = ["ctex", "png", "webp", "svg"];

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
        let index = entity_drawer::ENTITY_CHILD_NODES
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
        turn: Rc<RefCell<TurnManager>>,
    }

    impl GateManagers {
        fn passes(&self, entity_id: i64) -> bool {
            let Ok(id) = u32::try_from(entity_id) else {
                return false;
            };
            if self.life.borrow().get_alive(id) == Some(false) {
                return false;
            }
            self.turn.borrow().is_on_turn(entity_id)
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

        backend: Option<std::rc::Weak<RefCell<crate::graphwar_backend::GraphwarBackend>>>,
        show_names: bool,

        #[cfg_attr(not(feature = "player-build"), export)]
        team_color: i64,

        #[cfg_attr(not(feature = "player-build"), export)]
        team_overview: i64,

        #[cfg_attr(not(feature = "player-build"), export)]
        texture_size: i64,

        #[cfg_attr(not(feature = "player-build"), export)]
        assets_root: GString,

        #[cfg_attr(not(feature = "player-build"), export)]
        pos_table_enabled: bool,

        #[cfg_attr(not(feature = "player-build"), export)]
        gate_query_enabled: bool,

        #[cfg_attr(not(feature = "player-build"), export)]
        show_ring_arrows: bool,

        entities: BTreeMap<i64, EntityDisplay>,
        loader: GraphwarTextureLoader,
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

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let base = size_of::<Base<Control>>();
        assert!(matches!(base, 24 | 32));
        assert!(offset_of!(EntityDrawer, closing_ticks) == base);
        assert!(offset_of!(EntityDrawer, sprites) == base + 0x30);
        assert!(offset_of!(EntityDrawer, name_labels) == base + 0xc0);
        assert!(offset_of!(EntityDrawer, kernel_dirty) == base + 0xf0);
    };

    #[godot_api]
    impl IControl for EntityDrawer {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                closing_ticks: HashMap::new(),
                sprites: Default::default(),
                name_labels: HashMap::new(),
                kernel_dirty: false,
                backend: None,
                show_names: true,
                team_color: DEFAULT_TEAM_COLOR,
                team_overview: 0,
                texture_size: DEFAULT_TEXTURE_SIZE as i64,
                assets_root: GString::from(DEFAULT_ASSETS_ROOT),
                pos_table_enabled: true,
                gate_query_enabled: true,
                show_ring_arrows: true,
                entities: BTreeMap::new(),
                loader: GraphwarTextureLoader::new(),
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

        /// Updates sprite layers on dirty frames, fades dead name labels every frame, frees removed entities, and queues a redraw.
        fn process(&mut self, _delta: f64) {
            self.process_calls += 1;
            if let Some(backend) = self.backend.as_ref() {
                let Some(backend) = backend.upgrade() else {
                    return;
                };
                let backend = backend.borrow();
                let Some(client) = backend.client.as_ref() else {
                    return;
                };
                let Some(root) = self.scene_root() else {
                    return;
                };
                let loader = root.bind().get_texture_loader();
                self.show_names = root.bind().play_screen_show_names();
                self.layout_live_entities(client, &loader.borrow());
            } else {
                self.layout_entities(true);
                self.kernel_dirty = false;
            }
            self.base_mut().queue_redraw();
        }

        /// Draws three rotating arcs for each active soldier, followed by three directional arrows for local human soldiers.
        fn draw(&mut self) {
            self.draw_calls += 1;
            let size = self.base().get_size();
            let mut packed = self.team_overview as u32;
            let rings = if let Some(backend) = self.backend.as_ref() {
                let Some(backend) = backend.upgrade() else {
                    return;
                };
                let backend = backend.borrow();
                let Some(client) = backend.client.as_ref() else {
                    self.last_drawn_ids.clear();
                    self.last_arcs.clear();
                    self.last_polys.clear();
                    return;
                };
                packed = crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(Some(
                    client,
                ))
                .packed();
                self.live_rings(client, size, packed)
            } else {
                let fallback = entity_drawer::Color::from_packed_rgb(self.team_color as u32);
                self.rings_for_frame()
                    .into_iter()
                    .map(|(id, prep)| {
                        let color = self
                            .entities
                            .get(&id)
                            .and_then(|e| e.ring_color)
                            .unwrap_or(fallback);
                        let input = entity_drawer::EntityRingInput {
                            center: prep.board,
                            pos_radius: prep.pos_radius,
                            v: prep.v,
                            base: prep.base,
                            color,
                        };
                        (id, input, self.show_ring_arrows)
                    })
                    .collect()
            };

            let (tx, ty, sx, sy) = ring_transform(size, packed);
            self.last_transform = [tx as f64, ty as f64, sx as f64, sy as f64];
            self.base_mut()
                .draw_set_transform_ex(Vector2::new(tx, ty))
                .rotation(0.0)
                .scale(Vector2::new(sx, sy))
                .done();
            self.last_arcs.clear();
            self.last_polys.clear();
            self.last_drawn_ids.clear();
            for (id, input, arrows) in rings {
                self.last_drawn_ids.push(id);
                for primitive in entity_drawer::ring_primitives(input) {
                    let entity_drawer::Primitive::Arc {
                        center,
                        radius,
                        start_angle,
                        end_angle,
                        point_count,
                        color,
                        width,
                        antialiased,
                    } = primitive
                    else {
                        continue;
                    };
                    let arc = ArcRecord {
                        center: (center.x as f32, center.y as f32),
                        radius: radius as f32,
                        start_angle: start_angle as f32,
                        end_angle: end_angle as f32,
                        point_count: point_count as i32,
                        width: width as f32,
                        antialiased,
                        color: (color.r, color.g, color.b, color.a),
                    };
                    self.base_mut()
                        .draw_arc_ex(
                            Vector2::new(arc.center.0, arc.center.1),
                            arc.radius,
                            arc.start_angle,
                            arc.end_angle,
                            arc.point_count,
                            color_of(color),
                        )
                        .width(arc.width)
                        .antialiased(arc.antialiased)
                        .done();
                    self.last_arcs.push(arc);
                }
                if arrows {
                    // Arrow radius multiplies in `f64`, whereas arc radius multiplies in `f32`.
                    let r = input.pos_radius * entity_drawer::RADIUS_SCALE;
                    for angle in entity_drawer::segment_angles(input.v) {
                        self.draw_offset_triangle(input.center, r, angle, input.color);
                    }
                }
            }
            self.arc_total += self.last_arcs.len() as i64;
            self.polygon_total += self.last_polys.len() as i64;
        }

        /// Connects `resized` -> `on_resized`, marks the drawer dirty, and subscribes to the six [`READY_EVENTS`].
        fn ready(&mut self) {
            self.ready_calls += 1;

            let myself = self.to_gd();
            let callable = myself.callable(entity_drawer::RESIZED_HANDLER);
            let err = self
                .base_mut()
                .connect(entity_drawer::RESIZED_SIGNAL, &callable);
            if err != godot::global::Error::OK {
                godot_warn!("EntityDrawer::ready: failed to connect resized signal: {err:?}");
            }
            self.kernel_dirty = true;
            let Some(root) = self.scene_root() else {
                return;
            };
            let backend = root.bind().get_graphwar_backend();
            self.backend = Some(Rc::downgrade(&backend));
            let mut backend = backend.borrow_mut();
            for event in entity_drawer::READY_EVENTS {
                let mut drawer = self.to_gd();
                backend.subscribe_to_event(event, move |_| {
                    drawer.bind_mut().kernel_dirty = true;
                });
                self.kernel_subscriptions += 1;
            }
        }
    }

    impl EntityDrawer {
        fn scene_root(&self) -> Option<Gd<GraphwarRootNode>> {
            use crate::graphwar_nodes::GraphwarNodes;

            let node = self.to_gd().upcast::<godot::classes::Node>();
            node.get_parent()?.get_owner()?;
            GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node.clone(), "GraphwarRootNode")
                .filter(|root| root.is_ancestor_of(&node))
        }

        /// Synchronizes all live entities from the client's `GraphwarPlanePosManager`, clears the dirty flag,
        /// and frees cached sprites and labels whose entity IDs are no longer in the position table.
        fn layout_live_entities(&mut self, client: &GraphwarGameClient, loader: &GodotTextureLoader) {
            use crate::graphwar_tick_handler::GraphwarTickHandler;

            let positions = client.get_module::<GraphwarPlanePosManager>();
            let life = client.get_module::<LifeState>();
            let tick = client
                .get_module::<GraphwarTickHandler>()
                .borrow()
                .current_tick();
            self.team_overview = i64::from(
                crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(Some(client))
                    .packed(),
            );
            let positions = positions.borrow();
            let life = life.borrow();
            for id in positions.get_all_positions() {
                let Some(pos) = positions.get_position(id) else {
                    continue;
                };
                let dead_ticks = (life.get_alive(id) == Some(false)).then(|| {
                    life.get_death_tick(id)
                        .map(|start| tick.saturating_sub(start))
                        .unwrap_or(entity_drawer::DEATH_FADE_TICKS)
                });
                self.layout_entity(
                    i64::from(id),
                    BoardVec2::new(pos.pos_x, pos.pos_y),
                    dead_ticks,
                    self.kernel_dirty,
                    Some((client, loader)),
                );
            }
            self.kernel_dirty = false;
            let positions = client.get_module::<GraphwarPlanePosManager>();
            let positions = positions.borrow();
            for table in &mut self.sprites {
                Self::remove_sprites_from_hashmap(table, &positions);
            }
            Self::remove_labels_from_hashmap(&mut self.name_labels, &positions);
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

        fn live_rings(
            &mut self,
            client: &crate::graphwar_game_client::GraphwarGameClient,
            size: Vector2,
            team_overview: u32,
        ) -> Vec<(i64, entity_drawer::EntityRingInput, bool)> {
            use crate::graphwar_color_manager::GraphwarColorManager;
            use crate::graphwar_computer_player_manager::ComputerPlayers;
            use crate::graphwar_game_state_manager::GraphwarGameStateManager;
            use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
            use crate::graphwar_soldier_manager::SoldierTable;
            use crate::graphwar_tick_handler::GraphwarTickHandler;
            use crate::graphwar_turn_manager::GraphwarTurnManager;

            let modules = client.modules.borrow();
            let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
            let life = modules.get_module::<LifeState>().unwrap();
            let turns = modules.get_module::<GraphwarTurnManager>().unwrap();
            let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();
            let bots = modules.get_module::<ComputerPlayers>().unwrap();
            let soldiers = modules.get_module::<SoldierTable>().unwrap();
            let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
            let colors = modules.get_module::<GraphwarColorManager>().unwrap();
            let tick = modules.get_module::<GraphwarTickHandler>().unwrap();
            drop(modules);
            let local = local.borrow();
            let bots = bots.borrow();
            let ai: Vec<_> = local
                .player_ids
                .iter()
                .copied()
                .filter(|&id| bots.is_computer_player(id))
                .collect();
            let ctx = entity_drawer::EntityDrawContext {
                size: BoardVec2::new(size.x as f64, size.y as f64),
                team_overview,
                pos_mgr: &pos.borrow(),
                life: &life.borrow(),
                turns: &turns.borrow(),
                soldiers: &soldiers.borrow(),
                colors: &colors.borrow(),
                local_players: &local.player_ids,
                ai_players: &ai,
                pending_fire: &gsm.borrow().pending_fire,
                tick_handler: &tick.borrow(),
            };
            ctx.rings(&mut self.closing_ticks)
                .into_iter()
                .map(|(id, ring, local)| (i64::from(id), ring, local))
                .collect()
        }

        /// Positions, scales, makes visible, and sets horizontal flip on an entity `Sprite2D`.
        fn update_sprite(&self, sprite: &mut Gd<Sprite2D>, board: BoardVec2) {
            let size = self.base().get_size();
            let tex_width = sprite
                .get_texture()
                .map(|t| t.get_width().max(1) as u32)
                .unwrap_or(1);
            let transform = entity_drawer::sprite_transform(
                BoardVec2::new(size.x as f64, size.y as f64),
                self.team_overview as u32,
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
        fn update_name_label(&self, label: &mut Gd<RichTextLabel>, board: BoardVec2, alpha: f64) {
            let size = self.base().get_size();
            let min_size = label.get_minimum_size();
            let layout = entity_drawer::name_label_layout(
                BoardVec2::new(size.x as f64, size.y as f64),
                BoardVec2::new(min_size.x as f64, min_size.y as f64),
                self.team_overview as u32,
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
            self.last_polys.push(points.to_vec());
        }
    }

    #[godot_api]
    impl EntityDrawer {
        /// Immediately repositions all standalone preview entities without waiting for `_process`.
        fn relayout(&mut self) {
            self.layout_entities(true);
        }

        fn layout_entities(&mut self, dirty: bool) {
            if self.backend.is_some() {
                self.kernel_dirty = dirty;
            }
            let table = if self.backend.is_none() && self.pos_table_enabled {
                self.pos_manager.borrow().positions_sorted()
            } else {
                Vec::new()
            };
            let ids: Vec<_> = self.entities.keys().copied().collect();
            for id in ids {
                let entity = &self.entities[&id];
                let board = table
                    .iter()
                    .find(|(key, _)| i64::from(*key) == id)
                    .map(|(_, pos)| BoardVec2::new(pos[0], pos[1]))
                    .unwrap_or(entity.board);
                self.layout_entity(id, board, entity.dead_ticks, dirty, None);
            }
        }

        fn layout_entity(
            &mut self,
            id: i64,
            board: BoardVec2,
            dead_ticks: Option<u32>,
            dirty: bool,
            live: Option<(&GraphwarGameClient, &GodotTextureLoader)>,
        ) {
            if dirty {
                // Dead entities hide their sprite layers while keeping cached nodes until removed from the position table.
                let sprites = [
                    self.get_entity_skin_sprite(id, live),
                    self.get_entity_face_sprite(id, live),
                    self.get_entity_hat_sprite(id, live),
                ];
                for mut sprite in sprites.into_iter().flatten() {
                    if dead_ticks.is_some() {
                        sprite.set_visible(false);
                    } else {
                        self.update_sprite(&mut sprite, board);
                    }
                }
            }
            if !dirty && dead_ticks.is_none() {
                return;
            }
            let Some(mut label) = self.get_entity_name_label(id) else {
                return;
            };
            match dead_ticks {
                Some(t) if t < entity_drawer::DEATH_FADE_TICKS => {
                    self.update_name_label(&mut label, board, entity_drawer::death_alpha(t));
                }
                None if self.show_names => self.update_name_label(&mut label, board, 1.0),
                _ if label.is_visible() => label.set_visible(false),
                _ => {}
            }
        }

        /// Resolves active ring inputs for standalone diagnostic nodes from either `pos_manager` or `prep`.
        fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)> {
            if self.pos_table_enabled {
                let table = self.pos_manager.borrow().positions_sorted();
                if !table.is_empty() {
                    let gating = if self.gate_query_enabled {
                        self.gate_managers.clone()
                    } else {
                        None
                    };
                    self.gate_source = if gating.is_some() { "managers" } else { "prep" };
                    let clock = if gating.is_some() {
                        self.kernel_clock()
                    } else {
                        0.0
                    };
                    let mut out = Vec::with_capacity(table.len());
                    for (id, pos) in table {
                        let id = i64::from(id);
                        let (visible, v) = match &gating {
                            Some(gate) => {
                                self.gate_queried += 1;
                                (gate.passes(id), clock)
                            }
                            None => {
                                let Some(known) = self.prep.get(&id) else {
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
                                base: self.prep.get(&id).and_then(|p| p.base),
                            },
                        ));
                    }
                    return out;
                }
            }
            let gating = if self.gate_query_enabled {
                self.gate_managers.clone()
            } else {
                None
            };
            let Some(gate) = gating else {
                self.gate_source = "prep";
                return self.prep.iter().map(|(id, prep)| (*id, *prep)).collect();
            };
            self.gate_source = "managers/prep";
            let mut out = Vec::with_capacity(self.prep.len());
            for (id, prep) in &self.prep {
                self.gate_queried += 1;
                if gate.passes(*id) {
                    out.push((*id, *prep));
                }
            }
            out
        }

        fn kernel_clock(&self) -> f64 {
            match crate::_scaffold::root_wiring::kernel_bus() {
                Some(bus) => bus.borrow().fractional_tick(),
                None => 0.0,
            }
        }

        #[func]
        fn on_resized(&mut self) {
            self.resized_calls += 1;
            self.kernel_dirty = true;
            if self.backend.is_none() {
                self.relayout();
            }
        }

        fn apply_look(&mut self, id: i64, look: EntityLook) -> bool {
            let Some(entity) = self.entities.get_mut(&id) else {
                return false;
            };
            entity.look = look;
            self.refresh_textures(id);
            self.relayout();
            true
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
        fn get_entity_name_label(&mut self, id: i64) -> Option<Gd<RichTextLabel>> {
            let key = u32::try_from(id).ok()?;
            if let Some(label) = self.name_labels.get(&key) {
                if self.backend.is_none() || !self.kernel_dirty {
                    return Some(label.clone());
                }
                self.name_labels.remove(&key)?.queue_free();
            }

            let content = if let Some(backend) = &self.backend {
                use crate::graphwar_color_manager::GraphwarColorManager;
                use crate::graphwar_name_manager::GraphwarNameManager;
                let backend = backend.upgrade()?;
                let backend = backend.borrow();
                let modules = backend.client.as_ref()?.modules.borrow();
                let soldiers =
                    modules.get_module::<crate::graphwar_soldier_manager::SoldierTable>()?;
                let names = modules.get_module::<GraphwarNameManager>()?;
                let colors = modules.get_module::<GraphwarColorManager>()?;
                let data = entity_drawer::NameLabelContent::for_soldier(
                    key,
                    self.base().get_size().x,
                    &soldiers.borrow(),
                    &names.borrow(),
                    &colors.borrow(),
                )?;
                Some(data)
            } else {
                None
            };
            let mut label = load::<PackedScene>(entity_drawer::NAME_LABEL_SCENE)
                .instantiate_as::<RichTextLabel>();
            if let Some(content) = content {
                label.push_color(color_of(content.color));
                label.push_font_size(content.font_size);
                label.push_outline_size(content.outline_size);
                label.push_outline_color(color_of(content.outline_color));
                label.append_text(&GString::from(content.text.as_str()));
                label.pop();
                label.pop();
                label.pop();
            } else {
                label.set_text(&self.entities.get(&id)?.name);
            }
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
            let texture = if let Some((client, loader)) = live {
                let graphics = client
                    .get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
                let graphics = graphics.borrow();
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
                let name = self.entities.get(&id)?.look.name_for(kind)?.to_owned();
                self.texture_for(kind, &name)?
            };
            let mut sprite = Sprite2D::new_alloc();
            sprite.set_texture(&texture);
            sprite.set_texture_filter(TextureFilter::LINEAR_WITH_MIPMAPS);
            sprite.set_flip_v(entity_drawer::SPRITE_FLIP_V);
            self.base_mut().add_child(&sprite);
            self.sprites[index].insert(key, sprite.clone());
            Some(sprite)
        }

        fn refresh_textures(&mut self, id: i64) {
            let Ok(key) = u32::try_from(id) else {
                return;
            };
            for kind in entity_drawer::ENTITY_CHILD_NODES {
                let Some(i) = kind.sprite_index() else {
                    continue;
                };
                let Some(mut sprite) = self.sprites[i].get(&key).cloned() else {
                    continue;
                };
                let Some(name) = self.entities[&id].look.name_for(kind) else {
                    continue;
                };
                if let Some(texture) = self.texture_for(kind, &name.to_owned()) {
                    sprite.set_texture(&texture);
                }
            }
        }

        /// Loads and caches a texture for `(kind, name)`, falling back to a generated solid-color texture if missing.
        fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>> {
            let texture_kind = texture_kind(kind)?;
            let cache_key = (texture_kind as u8, name.to_string());
            if let Some(texture) = self.textures.get(&cache_key) {
                return Some(texture.clone());
            }

            let res_path = match texture_kind {
                TextureKind::Skin => self.loader.get_skin_texture(name),
                TextureKind::Face => self.loader.get_face_texture(name),
                TextureKind::Hat => self.loader.get_hat_texture(name),
            };

            let mut texture = None;
            if let Some(res_path) = res_path {
                if let Some((_path, loaded)) =
                    load_asset_texture(&self.assets_root.to_string(), &res_path)
                {
                    self.loaded_textures += 1;
                    texture = Some(loaded);
                } else {
                    self.note_missing(&res_path);
                }
            } else {
                self.note_missing_unknown(texture_kind, name);
            }

            let texture = texture.unwrap_or_else(|| {
                self.fallback_textures += 1;
                solid_texture(
                    self.texture_size as i32,
                    layer_color(kind.texture_method().unwrap_or("")),
                )
                .unwrap_or_else(|| {
                    godot_error!(
                        "EntityDrawer: failed to create fallback solid ImageTexture (texture_size = {})",
                        self.texture_size
                    );
                    ImageTexture::new_gd().upcast::<Texture2D>()
                })
            });

            self.textures.insert(cache_key, texture.clone());
            Some(texture)
        }

        /// Records a missing asset stem once and logs a single warning.
        fn note_missing(&mut self, res_path: &str) {
            let rel = res_path
                .strip_prefix("res://")
                .unwrap_or(res_path)
                .strip_suffix(".svg")
                .unwrap_or(res_path.strip_prefix("res://").unwrap_or(res_path));
            if self.missing_assets.iter().any(|m| m == rel) {
                return;
            }
            self.missing_assets.push(rel.to_string());
            if self.assets_root.is_empty() {
                godot_warn!(
                    "EntityDrawer: assets_root is empty; using solid fallback for {rel} (restore \"{DEFAULT_ASSETS_ROOT}\" after extracting assets)"
                );
            } else {
                godot_warn!(
                    "EntityDrawer: missing texture asset {rel} under {}; using solid fallback",
                    self.assets_root
                );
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
            if self.missing_assets.iter().any(|m| m == &rel) {
                return;
            }
            self.missing_assets.push(rel.clone());
            godot_warn!(
                "EntityDrawer: unknown {dir} texture name {name:?}; using solid fallback"
            );
        }

        fn is_kernel_event(tag: u16) -> bool {
            entity_drawer::READY_EVENTS.iter().any(|name| {
                crate::events::Event::from_dispatch_name(name)
                    .is_some_and(|event| event.wire_tag() == tag)
            })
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
