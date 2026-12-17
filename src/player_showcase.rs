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

#[cfg(feature = "gdext-bindings")]
mod node_class {
    #[cfg(not(feature = "player-build"))]
    use godot::classes::image::Format;
    #[cfg(not(feature = "player-build"))]
    use godot::classes::{Image, ImageTexture};
    use godot::classes::{Control, IControl, LineEdit, Node, Texture2D};
    use godot::prelude::*;

    use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
    use crate::graphwar_nodes::GraphwarNodes;
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_player_config::GraphwarPlayerConfig;
    use crate::graphwar_root_node::GraphwarRootNode;
    #[cfg(not(feature = "player-build"))]
    use crate::player_showcase::TextureKind;
    use crate::player_showcase as ps;

    /// Default edge length in pixels for fallback solid-color textures in standalone tests.
    #[cfg(not(feature = "player-build"))]
    pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

    /// Fallback RGBA colors for standalone tests without a live `GraphwarRootNode`,
    /// ordered back-to-front (skin, face, hat).
    #[cfg(not(feature = "player-build"))]
    const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
        (0.93, 0.76, 0.62, 1.0), // Skin
        (1.00, 1.00, 1.00, 1.0), // Face
        (0.20, 0.32, 0.62, 1.0), // Hat
    ];

    /// Builds an `edge x edge` solid-color `ImageTexture` for standalone fallback rendering.
    #[cfg(not(feature = "player-build"))]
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

    /// Maps a [`TextureKind`] to its back-to-front layer index.
    #[cfg(not(feature = "player-build"))]
    fn layer_index(kind: TextureKind) -> usize {
        match kind {
            TextureKind::Skin => 0,
            TextureKind::Face => 1,
            TextureKind::Hat => 2,
        }
    }

    /// Returns the configured appearance identifier for `kind`.
    #[cfg(not(feature = "player-build"))]
    fn appearance_name(config: &GraphwarPlayerConfig, kind: TextureKind) -> &str {
        match kind {
            TextureKind::Skin => &config.skin,
            TextureKind::Face => &config.face,
            TextureKind::Hat => &config.hat,
        }
    }

    /// Godot `Control` subclass rendering the player's layered avatar preview and name field.
    #[repr(C)]
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct PlayerShowcase {
        base: Base<Control>,
        /// Last player config change counter observed in `process`.
        last_counter: u32,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        type S = PlayerShowcase;
        let extra = size_of::<Gd<Control>>() - 16;
        assert!(offset_of!(S, base) == 0);
        assert!(offset_of!(S, last_counter) == 24 + extra);
        if !cfg!(debug_assertions) {
            assert!(extra == 0);
        }
        assert!(size_of::<S>() == 32 + extra);
    };

    #[godot_api]
    impl IControl for PlayerShowcase {
        fn init(base: Base<Control>) -> Self {
            #[cfg(not(feature = "player-build"))]
            reset_showcase_diagnostics(base.obj_sys() as usize);
            Self {
                base,
                last_counter: 0,
            }
        }

        /// Populates `PlayerNameLineEdit` from the player profile and connects its
        /// `text_changed` signal to `on_text_change`.
        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_ready();

            let self_node = self.to_gd().upcast::<Node>();
            if let Some(root) = self.live_root() {
                let name = root.bind().player_config().borrow().name.clone();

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

            #[cfg(not(feature = "player-build"))]
            self.ready_standalone_fallback();
        }

        /// Polls the player config change counter while visible and queues a redraw on change.
        fn process(&mut self, _delta: f64) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_process();

            if !self.base().is_visible_in_tree() {
                return;
            }
            let counter = if let Some(root) = self.live_root() {
                root.bind().player_config().borrow().change_counter
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    self.diag_change_counter()
                }
                #[cfg(feature = "player-build")]
                {
                    return;
                }
            };
            if self.last_counter != counter {
                #[cfg(not(feature = "player-build"))]
                self.diag_inc_redraw_requests();
                self.base_mut().queue_redraw();
                self.last_counter = counter;
            }
        }

        /// Draws the skin, face, and hat textures in order across the full control rectangle.
        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_draw();

            let size = self.base().get_size();
            let textures: [Option<Gd<Texture2D>>; 3] = if let Some(root) = self.live_root() {
                let bound = root.bind();
                let cfg_rc = bound.player_config();
                let tex_rc = bound.texture_loader();
                let cfg = cfg_rc.borrow();
                let loader = tex_rc.borrow();
                [
                    loader.get_skin_texture(&cfg.skin),
                    loader.get_face_texture(&cfg.face),
                    loader.get_hat_texture(&cfg.hat),
                ]
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    [
                        self.texture_for(TextureKind::Skin),
                        self.texture_for(TextureKind::Face),
                        self.texture_for(TextureKind::Hat),
                    ]
                }
                #[cfg(feature = "player-build")]
                {
                    [None, None, None]
                }
            };

            let rect = Rect2::new(Vector2::ZERO, size);
            let mut drawn = 0i64;
            {
                let mut base = self.base_mut();
                for texture in textures.iter().flatten() {
                    base.draw_texture_rect_ex(texture, rect, false)
                        .modulate(Color::WHITE)
                        .transpose(false)
                        .done();
                    drawn += 1;
                }
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_add_rect_total(drawn);
            #[cfg(feature = "player-build")]
            let _ = drawn;
        }

        #[cfg(not(feature = "player-build"))]
        fn on_get(&self, property: StringName) -> Option<Variant> {
            self.diag_on_get(property)
        }

        #[cfg(not(feature = "player-build"))]
        fn on_set(&mut self, property: StringName, value: Variant) -> bool {
            self.diag_on_set(property, value)
        }
    }

    #[godot_api]
    impl PlayerShowcase {
        /// Looks up the active `GraphwarRootNode` when attached to the scene tree.
        fn live_root(&self) -> Option<Gd<GraphwarRootNode>> {
            if !self.base().is_inside_tree() {
                return None;
            }
            GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
                self.base().clone().upcast::<Node>(),
                ps::NODE_ROOT,
            )
        }

        /// Persists the edited player name and increments the profile change counter.
        #[func]
        fn on_text_change(&mut self, text: GString) {
            if let Some(root) = self.live_root() {
                let mut file = GodotPlayerConfigFile::default();
                let cfg_rc = root.bind().player_config();
                let mut cfg = cfg_rc.borrow_mut();
                cfg.set_name(text.to_string(), &mut file);
                return;
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_on_text_change(text.to_string());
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
