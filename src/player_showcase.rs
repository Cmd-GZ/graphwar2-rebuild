//! Player avatar preview control (`PlayerShowcase`) displaying the local player's
//! skin, face, and hat layers alongside their editable profile name.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::player_showcase::*;

/// Root scene node name looked up by `ready`, `process`, `draw`, and `on_text_change`.
pub const NODE_ROOT: &str = "GraphwarRootNode";

/// Child `LineEdit` node name holding the player's profile name.
pub const NODE_NAME_EDIT: &str = "PlayerNameLineEdit";

/// Method name connected to the name editor's `text_changed` signal.
pub const METHOD_ON_TEXT_CHANGE: &str = "on_text_change";

/// Signal emitted by `PlayerNameLineEdit` when the player edits their name.
pub const SIGNAL_TEXT_CHANGED: &str = "text_changed";

/// Signal-to-handler connection pair wired during `ready`.
pub const TEXT_CHANGED_LINK: (&str, &str) = (SIGNAL_TEXT_CHANGED, METHOD_ON_TEXT_CHANGE);

/// Default skin identifier in a newly initialized player profile.
pub const DEFAULT_SKIN: &str = "yellow";

/// Default face identifier in a newly initialized player profile.
pub const DEFAULT_FACE: &str = "regular_eyes";

/// Default hat identifier in a newly initialized player profile.
pub const DEFAULT_HAT: &str = "soldier_helmet";

/// Avatar texture layer category.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TextureKind {
    Skin,
    Face,
    Hat,
}

/// Redraw polling state tracking the last observed player config change counter.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Showcase {
    /// Last profile change counter value that triggered a redraw.
    pub last_counter: u32,
}

impl Showcase {
    /// Byte offset of `last_counter` within the `PlayerShowcase` instance.
    pub const LAST_COUNTER_OFFSET: usize = 0x18;

    /// Creates a new state initialized to counter `0`.
    pub const fn new() -> Self {
        Self { last_counter: 0 }
    }

    /// Returns whether `process` should inspect the profile counter.
    pub const fn gate(visible_in_tree: bool) -> bool {
        visible_in_tree
    }

    /// Returns whether the profile change counter differs from the last drawn value.
    pub const fn should_redraw(&self, counter: u32) -> bool {
        self.last_counter != counter
    }

    /// Records the counter value after requesting a redraw.
    pub fn note_redrawn(&mut self, counter: u32) {
        self.last_counter = counter;
    }

    /// Evaluates one `process` frame: checks tree visibility, polls the profile change
    /// counter, and requests a redraw only when the counter changes.
    pub fn tick(&mut self, visible_in_tree: bool, counter: u32) -> ProcessOutcome {
        if !Self::gate(visible_in_tree) {
            return ProcessOutcome::NotVisible;
        }
        if !self.should_redraw(counter) {
            return ProcessOutcome::Unchanged;
        }
        self.note_redrawn(counter);
        ProcessOutcome::QueueRedraw
    }
}

/// Outcome of a single `PlayerShowcase::process` frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProcessOutcome {
    /// Control is not visible in the scene tree; profile state is not read.
    NotVisible,
    /// Profile change counter has not changed since the last redraw.
    Unchanged,
    /// Profile change counter changed; a redraw should be queued.
    QueueRedraw,
}

/// Axis-aligned rectangle matching Godot's `Rect2` layout.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rect2 {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl Rect2 {
    /// Builds a rectangle anchored at `(0, 0)` covering the control's full size.
    pub const fn from_size(w: f32, h: f32) -> Self {
        Self {
            x: 0.0,
            y: 0.0,
            w,
            h,
        }
    }
}

/// RGBA color components matching Godot's `Color`.
pub type Color = [f32; 4];

/// Opaque white modulate color used when drawing each avatar texture layer.
pub const WHITE: Color = [1.0, 1.0, 1.0, 1.0];

/// Parameters for a single `CanvasItem::draw_texture_rect` call.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DrawCall {
    pub kind: TextureKind,
    pub rect: Rect2,
    pub tile: bool,
    pub modulate: Color,
    pub transpose: bool,
}

/// Layer draw order from back to front: skin, face, then hat.
pub const DRAW_ORDER: [TextureKind; 3] = [
    TextureKind::Skin,
    TextureKind::Face,
    TextureKind::Hat,
];

/// Computes the texture draw calls for a control of size `(w, h)` given which
/// layers resolved to a loaded texture in [`DRAW_ORDER`].
pub fn draw_plan(w: f32, h: f32, available: [bool; 3]) -> Vec<DrawCall> {
    let rect = Rect2::from_size(w, h);
    let mut out = Vec::new();
    let mut i = 0;
    while i < DRAW_ORDER.len() {
        if available[i] {
            out.push(DrawCall {
                kind: DRAW_ORDER[i],
                rect,
                tile: false,
                modulate: WHITE,
                transpose: false,
            });
        }
        i += 1;
    }
    out
}

/// Profile mutation produced by `on_text_change`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TextChangeEffect {
    pub new_name: String,
    pub saved: bool,
    pub counter_delta: u32,
}

/// Computes the profile update for `on_text_change`: updates the name, saves
/// immediately, and increments the change counter by `1`.
pub fn on_text_change_effect(new_text: &str) -> TextChangeEffect {
    TextChangeEffect {
        new_name: new_text.to_string(),
        saved: true,
        counter_delta: 1,
    }
}

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use std::cell::RefCell;
    use std::rc::Rc;

    use godot::classes::image::Format;
    use godot::classes::{Control, IControl, Image, ImageTexture, LineEdit, Node, Texture2D};
    use godot::prelude::*;

    use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_player_config::GraphwarPlayerConfig;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::player_showcase::{self as ps, TextureKind};

    /// Default edge length in pixels for fallback solid-color textures in standalone tests.
    pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

    /// Fallback RGBA colors for standalone tests without a live `GraphwarRootNode`,
    /// ordered to match [`ps::DRAW_ORDER`].
    const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
        (0.93, 0.76, 0.62, 1.0), // Skin
        (1.00, 1.00, 1.00, 1.0), // Face
        (0.20, 0.32, 0.62, 1.0), // Hat
    ];

    /// Builds an `edge x edge` solid-color `ImageTexture` for standalone fallback rendering.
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

    /// Maps a [`TextureKind`] to its index in [`ps::DRAW_ORDER`].
    fn layer_index(kind: TextureKind) -> usize {
        ps::DRAW_ORDER
            .iter()
            .position(|k| *k == kind)
            .unwrap_or(0)
    }

    /// Returns the configured appearance identifier for `kind`.
    fn appearance_name(config: &GraphwarPlayerConfig, kind: TextureKind) -> &str {
        match kind {
            TextureKind::Skin => &config.skin,
            TextureKind::Face => &config.face,
            TextureKind::Hat => &config.hat,
        }
    }

    /// Godot `Control` subclass rendering the player's layered avatar preview and name field.
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct PlayerShowcase {
        base: Base<Control>,

        /// Edge length in pixels for standalone procedural textures.
        #[cfg_attr(not(feature = "player-build"), export)]
        texture_size: i64,

        /// Local fallback player config used when running outside the full root scene.
        config: GraphwarPlayerConfig,

        /// Shared player config borrowed from `GraphwarRootNode` in live scenes.
        live_config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,

        /// Shared texture loader borrowed from `GraphwarRootNode` in live scenes.
        live_textures: Option<Rc<RefCell<GodotTextureLoader>>>,

        /// Change-counter state polled each frame in `process`.
        showcase: ps::Showcase,

        /// Whether a fallback `PlayerNameLineEdit` child has already been created.
        edit_created: bool,

        draw_calls: i64,
        rect_total: i64,
        process_calls: i64,
        ready_calls: i64,
        redraw_requests: i64,
        root_lookup_failures: i64,
        demo_children: i64,
    }

    #[godot_api]
    impl IControl for PlayerShowcase {
        fn init(base: Base<Control>) -> Self {
            let config = GraphwarPlayerConfig {
                name: String::new(),
                skin: ps::DEFAULT_SKIN.to_string(),
                face: ps::DEFAULT_FACE.to_string(),
                hat: ps::DEFAULT_HAT.to_string(),
                change_counter: 0,
                ..GraphwarPlayerConfig::default()
            };
            Self {
                base,
                texture_size: DEFAULT_TEXTURE_SIZE as i64,
                config,
                live_config: None,
                live_textures: None,
                showcase: ps::Showcase::new(),
                edit_created: false,
                draw_calls: 0,
                rect_total: 0,
                process_calls: 0,
                ready_calls: 0,
                redraw_requests: 0,
                root_lookup_failures: 0,
                demo_children: 0,
            }
        }

        /// Populates `PlayerNameLineEdit` from the player profile and connects its
        /// `text_changed` signal to `on_text_change`.
        fn ready(&mut self) {
            self.ready_calls += 1;

            let self_node = self.to_gd().upcast::<Node>();
            let root_node =
                GraphwarNodes::get_node_by_name::<GraphwarRootNode>(self_node.clone(), ps::NODE_ROOT);
            if let Some(root) = root_node {
                let (cfg_rc, tex_rc) = {
                    let bound = root.bind();
                    (bound.player_config(), bound.texture_loader())
                };
                let name = cfg_rc.borrow().name.clone();
                self.live_config = Some(cfg_rc);
                self.live_textures = Some(tex_rc);

                if let Some(mut first) =
                    GraphwarNodes::get_node_by_name::<LineEdit>(self_node.clone(), ps::NODE_NAME_EDIT)
                {
                    first.set_text(&GString::from(name.as_str()));
                }
                if let Some(mut second) =
                    GraphwarNodes::get_node_by_name::<LineEdit>(self_node, ps::NODE_NAME_EDIT)
                {
                    let (signal, handler) = ps::TEXT_CHANGED_LINK;
                    let myself = self.to_gd();
                    let callable = myself.callable(handler);
                    if !second.is_connected(signal, &callable) {
                        let err = second.connect(signal, &callable);
                        if err != godot::global::Error::OK {
                            godot_warn!("PlayerShowcase::ready failed to connect {signal}: {err:?}");
                        }
                    }
                }
                return;
            }

            // Standalone fallback when no `GraphwarRootNode` exists in the scene tree.
            self.ensure_name_edit();
            self.root_lookup_failures += 1;
            let name = self.config.name.clone();

            let first = self.lookup_name_edit();
            if let Some(mut edit) = first {
                edit.set_text(&GString::from(name.as_str()));
            }

            let second = self.lookup_name_edit();
            if let Some(mut edit) = second {
                let (signal, handler) = ps::TEXT_CHANGED_LINK;
                let myself = self.to_gd();
                let callable = myself.callable(handler);
                if !edit.is_connected(signal, &callable) {
                    let err = edit.connect(signal, &callable);
                    if err != godot::global::Error::OK {
                        godot_warn!("PlayerShowcase::ready failed to connect {signal}: {err:?}");
                    }
                }
            }
        }

        /// Polls the player config change counter while visible and queues a redraw on change.
        fn process(&mut self, _delta: f64) {
            self.process_calls += 1;

            let visible = self.base().is_visible_in_tree();
            let counter = self
                .live_config
                .as_ref()
                .map(|cfg| cfg.borrow().change_counter)
                .unwrap_or(self.config.change_counter);
            if self.showcase.tick(visible, counter) == ps::ProcessOutcome::QueueRedraw {
                self.redraw_requests += 1;
                self.base_mut().queue_redraw();
            }
        }

        /// Draws the skin, face, and hat textures in order across the full control rectangle.
        fn draw(&mut self) {
            self.draw_calls += 1;

            let size = self.base().get_size();
            let (available, textures): ([bool; 3], [Option<Gd<Texture2D>>; 3]) =
                if let (Some(cfg_rc), Some(tex_rc)) = (&self.live_config, &self.live_textures) {
                    let cfg = cfg_rc.borrow();
                    let loader = tex_rc.borrow();
                    let skin = loader.get_skin_texture(&cfg.skin);
                    let face = loader.get_face_texture(&cfg.face);
                    let hat = loader.get_hat_texture(&cfg.hat);
                    (
                        [skin.is_some(), face.is_some(), hat.is_some()],
                        [skin, face, hat],
                    )
                } else {
                    let flags = self.available_flags();
                    let texs = [
                        self.texture_for(TextureKind::Skin),
                        self.texture_for(TextureKind::Face),
                        self.texture_for(TextureKind::Hat),
                    ];
                    (flags, texs)
                };

            let plan = ps::draw_plan(size.x, size.y, available);
            let mut drawn = 0i64;
            {
                let mut base = self.base_mut();
                for call in &plan {
                    let Some(texture) = &textures[layer_index(call.kind)] else {
                        continue;
                    };
                    let rect = Rect2::new(
                        Vector2::new(call.rect.x, call.rect.y),
                        Vector2::new(call.rect.w, call.rect.h),
                    );
                    let modulate = Color::from_rgba(
                        call.modulate[0],
                        call.modulate[1],
                        call.modulate[2],
                        call.modulate[3],
                    );
                    base.draw_texture_rect_ex(texture, rect, call.tile)
                        .modulate(modulate)
                        .transpose(call.transpose)
                        .done();
                    drawn += 1;
                }
            }
            self.rect_total += drawn;
        }
    }

    #[godot_api]
    impl PlayerShowcase {
        /// Creates a local `PlayerNameLineEdit` child when running in standalone mode.
        fn ensure_name_edit(&mut self) {
            if self.edit_created {
                return;
            }
            let mut edit = LineEdit::new_alloc();
            edit.set_name(&StringName::from(ps::NODE_NAME_EDIT));
            edit.set_text(&GString::from(self.config.name.as_str()));
            let node = edit.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
            self.edit_created = true;
        }

        /// Looks up the local `PlayerNameLineEdit` child node.
        fn lookup_name_edit(&self) -> Option<Gd<LineEdit>> {
            let node = self
                .base()
                .get_node_or_null(&NodePath::from(ps::NODE_NAME_EDIT))?;
            node.try_cast::<LineEdit>().ok()
        }

        /// Returns which layers have a non-empty appearance identifier in standalone mode.
        fn available_flags(&self) -> [bool; 3] {
            let mut out = [false; 3];
            for (i, kind) in ps::DRAW_ORDER.iter().enumerate() {
                out[i] = !appearance_name(&self.config, *kind).is_empty();
            }
            out
        }

        /// Builds a fallback solid-color texture for `kind` when its name is non-empty.
        fn texture_for(&self, kind: TextureKind) -> Option<Gd<Texture2D>> {
            let name = appearance_name(&self.config, kind);
            if name.is_empty() {
                return None;
            }
            solid_texture(self.texture_size as i32, LAYER_COLORS[layer_index(kind)])
        }

        /// Persists the edited player name and increments the profile change counter.
        #[func]
        fn on_text_change(&mut self, text: GString) {
            if let Some(cfg_rc) = &self.live_config {
                let mut file = GodotPlayerConfigFile::default();
                let mut cfg = cfg_rc.borrow_mut();
                cfg.set_name(text.to_string(), &mut file);
                return;
            }
            let effect = ps::on_text_change_effect(&text.to_string());
            self.config.name = effect.new_name;
            self.config.change_counter = self
                .config
                .change_counter
                .wrapping_add(effect.counter_delta);
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/player_showcase_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/player_showcase__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
