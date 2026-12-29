use crate::entity_drawer::{
    ARC_ANTIALIASED, ARC_POINT_COUNT, ARC_WIDTH, Color, EntityRingInput, HALF_ANGLE_MAX_RAD,
    HALF_ANGLE_MIN_RAD, NameLabelLayout, PIXELS_PER_UNIT_DIVISOR, RADIUS_SCALE, READY_EVENTS,
    SPRITE_FLIP_V, SpriteTransform, Vec2, arrow_head, death_alpha, drawn_radius, name_label_layout,
    ring_input, segment_angles, sprite_transform, team_mirror_sign,
};

// Engine-free host and recorded primitives for the drawer tests.

use crate::_scaffold::re_meta::entity_drawer::EntityChildNode;

pub const PI: f64 = std::f64::consts::PI;

/// Total half-angle sweep from open to closed (`HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD`).
pub const HALF_ANGLE_SWEEP_RAD: f64 = HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD;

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

/// Builds the three turn-indicator `Arc` primitives for a soldier.
pub fn ring_primitives(input: EntityRingInput) -> Vec<Primitive> {
    let r = drawn_radius(input.pos_radius);
    input.arcs()
        .into_iter()
        .map(|(start_angle, end_angle)| Primitive::Arc {
            center: input.center,
            radius: r,
            start_angle,
            end_angle,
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

/// Builds a single solid-colored arrow triangle (`EntityDrawer::draw_offset_triangle`).
pub fn offset_triangle(center: Vec2, r: f64, theta: f64, color: Color) -> Primitive {
    Primitive::Polygon {
        points: arrow_head(center, r, theta).to_vec(),
        colors: vec![color; 3],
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
    pub textures: &'a crate::graphwar_texture_loader::TextureCatalog,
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
        use crate::_scaffold::re_meta::graphwar_graphics_manager::GraphicsKind;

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
        let tick = ctx.tick_handler.get_fractional_tick();
        for id in ctx.pos_mgr.get_all_positions() {
            let Some(input) = ring_input(
                id, tick, &mut self.closing_ticks, ctx.pos_mgr, ctx.life, ctx.turns,
                ctx.pending_fire, ctx.soldiers, ctx.colors,
            ) else {
                continue;
            };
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
            if ctx.soldiers.get_soldier_owner(id)
                .is_some_and(|p| ctx.local_players.contains(&p) && !ctx.ai_players.contains(&p))
            {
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
