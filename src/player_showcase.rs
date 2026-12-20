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

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use godot::classes::{Control, IControl, LineEdit, Node};
    use godot::prelude::*;

    use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::player_showcase as ps;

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
            let root = self.live_root();
            #[cfg(not(feature = "player-build"))]
            if root.is_none() {
                return self.diag_on_text_change(text.to_string());
            }
            let config = root.unwrap().bind().player_config();
            config.borrow_mut().set_name(text.to_string(), &mut GodotPlayerConfigFile::default());
        }
    }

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

            let root = self.live_root();
            #[cfg(not(feature = "player-build"))]
            if root.is_none() {
                return self.ready_standalone_fallback();
            }
            let node = self.to_gd().upcast::<Node>();
            {
                let config = root.unwrap().bind().player_config();
                let mut edit = GraphwarNodes::get_node_by_name::<LineEdit>(
                    node.clone(),
                    ps::NODE_NAME_EDIT,
                )
                .unwrap();
                edit.set_text(&GString::from(config.borrow().name.as_str()));
            }
            let mut edit =
                GraphwarNodes::get_node_by_name::<LineEdit>(node, ps::NODE_NAME_EDIT).unwrap();
            let (signal, handler) = ps::TEXT_CHANGED_LINK;
            let _ = edit.connect(signal, &self.to_gd().callable(handler));
        }

        /// Polls the player config change counter while visible and queues a redraw on change.
        fn process(&mut self, _delta: f64) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_process();

            if !self.base().is_visible_in_tree() {
                return;
            }
            let root = self.live_root();
            #[cfg(not(feature = "player-build"))]
            if root.is_none() {
                return self.process_standalone_fallback();
            }
            let config = root.unwrap().bind().player_config();
            let counter = config.borrow().change_counter;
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

            let root = self.live_root();
            #[cfg(not(feature = "player-build"))]
            if root.is_none() {
                return self.draw_standalone_fallback();
            }
            let root = root.unwrap();
            let config = root.bind().player_config();
            let loader = root.bind().texture_loader();
            let skin = config.borrow().skin.clone();
            let face = config.borrow().face.clone();
            let hat = config.borrow().hat.clone();
            let skin = loader.borrow().get_skin_texture(&skin);
            let face = loader.borrow().get_face_texture(&face);
            let hat = loader.borrow().get_hat_texture(&hat);

            let rect = Rect2::new(Vector2::ZERO, self.base().get_size());
            for texture in [skin, face, hat].into_iter().flatten() {
                self.base_mut()
                    .draw_texture_rect_ex(&texture, rect, false)
                    .modulate(Color::WHITE)
                    .transpose(false)
                    .done();
                #[cfg(not(feature = "player-build"))]
                self.diag_add_rect_total(1);
            }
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

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/player_showcase_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/player_showcase__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;
