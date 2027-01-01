//! Player customization screen controller (`GraphwarPlayerScreenControl`), populating
//! skin, face, and hat item grids, updating face/hat button backgrounds from the active
//! skin texture, writing appearance selections to `GraphwarPlayerConfig`, and toggling
//! purchase lock/pending overlays.

use std::cell::RefCell;
use std::rc::Rc;

use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::weak_caller::WeakCaller;

// The offline tests substitute a recording host and plain rows.
#[cfg(feature = "player-build")]
use live::GodotPlayerScreenHost as GridHost;
#[cfg(feature = "player-build")]
type GridEntry = godot::prelude::Gd<godot::classes::Control>;

/// Keep the child array alive while reading its nodes one at a time.
pub trait GridItems<T> {
    fn iter_shared(&self) -> impl Iterator<Item = T>;
}

pub trait ButtonRows<T> {
    type Row;
    type Rows: GridItems<Self::Row>;

    fn rows(&self) -> Self::Rows;
    fn row_size(&self, row: &Self::Row) -> usize;
    fn push_to_row(&mut self, row: Self::Row, button: T);
    fn append_row(&mut self, button: T);
}

pub trait ButtonIconSink {
    type VBox: Clone;
    type Node: Clone;
    type Children: GridItems<Self::Node>;
    type Button;
    type Texture: Clone;

    fn rows(&self, parent: &Self::VBox) -> Self::Children;
    fn children(&self, row: &Self::Node) -> Self::Children;
    fn node_by_name_rec(&self, node: Self::Node, name: &str) -> Option<Self::Button>;
    fn set_button_icon(&mut self, button: Self::Button, icon: &Self::Texture);
}

pub trait CosmeticSelection {
    fn choose_skin(&mut self, config: &mut GraphwarPlayerConfig, value: String);
    fn choose_face(&mut self, config: &mut GraphwarPlayerConfig, value: String);
    fn choose_hat(&mut self, config: &mut GraphwarPlayerConfig, value: String);
}

/// Resolves the skin preview after the profile write has completed.
#[cfg(not(feature = "player-build"))]
pub trait SkinSelection: CosmeticSelection {
    fn refresh(&mut self, target: &mut GraphwarPlayerScreenControl, value: &str);
}

/// Scene operations for the item grids and purchase overlays.
pub trait PlayerScreenHost: ButtonIconSink {
    /// Callback payload forwarded when a cosmetic item button is pressed.
    type Input<'a>;
    type Scene;
    type Entry;
    const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);

    fn set_block_visible(&mut self, ctrl: &GraphwarPlayerScreenControl, block: &str, visible: bool) -> Option<()>;
    fn vbox(&self, ctrl: &GraphwarPlayerScreenControl, name: &str) -> Option<Self::VBox>;
    fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture>;
    fn new_button(&mut self) -> Self::Button;
    fn button_entry(button: Self::Button) -> Self::Entry;
    fn instantiate(&mut self, scene: &str) -> (Self::Entry, Self::Scene);
    fn entry_node(entry: &Self::Entry) -> Self::Node;
    fn configure(&mut self, button: &mut Self::Button, icon: &Self::Texture, item: &str);
    fn connect(
        &mut self,
        button: &mut Self::Button,
        item: &str,
        handler: impl for<'a> FnMut(Self::Input<'a>) + 'static,
    );
    fn insert(&mut self, vbox: Self::VBox, entry: Self::Entry);
}


#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/player_screen_offline.rs");

/// Maximum number of item buttons placed into each `HBoxContainer` row.
pub const BUTTONS_PER_ROW: usize = 3;

/// Cosmetic category modified by a player screen button callback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfigField {
    Skin,
    Face,
    Hat,
}

/// Overlay block node names toggled by `lock`, `pending`, and `unlock`.
pub const BLOCKS: [&str; 2] = ["SkinBlock", "PendingBlock"];

/// Visibility state of the `SkinBlock` and `PendingBlock` purchase overlays.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BlockState {
    /// Skins locked: shows `SkinBlock`, hides `PendingBlock`.
    Locked,
    /// Purchase pending: hides `SkinBlock`, shows `PendingBlock`.
    Pending,
    /// Skins unlocked: hides both `SkinBlock` and `PendingBlock`.
    Unlocked,
}

/// PackedScene path instantiated for each face and hat shop button entry.
pub const SHOP_BUTTON_ENTRY_SCENE: &str = "res://shop_button_entry.tscn";

/// Foreground button node name inside each instantiated shop button entry.
pub const BUTTON_CHILD: &str = "Button";

/// Container node holding the skin selection rows.
pub const SKINS_VBOX: &str = "SkinsVbox";

/// Container node holding the face selection rows.
pub const FACES_VBOX: &str = "FacesVbox";

/// Container node holding the hat selection rows.
pub const HATS_VBOX: &str = "HatsVbox";

/// Root scene node name queried when refreshing textures after selecting a skin.
pub const ROOT_NODE: &str = "GraphwarRootNode";

/// Background button node name inside face and hat entries tinted with the skin texture.
pub const SKIN_BACKGROUND_BUTTON: &str = "SkinBackgroundButton";

/// All 15 selectable skin identifiers in grid order.
pub const SKIN_ITEMS: &[&str] = &[
    "blue",
    "pink",
    "purple",
    "red",
    "white_skin",
    "yellow",
    "green",
    "light_green",
    "true_purple",
    "brown",
    "calico",
    "wargod",
    "arrow",
    "face_paint_1",
    "face_paint_2",
];

/// All 15 selectable face identifiers in grid order.
pub const FACE_ITEMS: &[&str] = &[
    "regular_eyes",
    "blue_eyes",
    "green_eyes",
    "purple_eyes",
    "anime_eyes",
    "aviator_glare",
    "cute_eyes",
    "nerd_glasses",
    "mustache",
    "baggy_eyes",
    "asian",
    "cat_eyes",
    "eye_patch",
    "baby_eyes",
    "alien_eyes",
];

/// All 27 selectable hat identifiers in grid order.
pub const HAT_ITEMS: &[&str] = &[
    "no_hat",
    "soldier_helmet",
    "mohawk",
    "cowboy",
    "straw_hat",
    "blonde_boy",
    "blonde_girl",
    "brunette_girl",
    "powdered_wig",
    "brown_boy",
    "ponytail",
    "cat_ears",
    "witch_hat",
    "mohawk_red",
    "hood",
    "horned_helmet",
    "hair_band",
    "unicorn",
    "roman_helmet",
    "chef_hat",
    "anime_hair",
    "top_hat",
    "tricone",
    "asian_hat",
    "mad_hair",
    "baseball_cap",
    "crown",
];

#[cfg(feature = "player-build")]
type ScreenNode = godot::prelude::Gd<godot::classes::Node>;
// An offline controller can be constructed without a mounted scene.
#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
type ScreenNode =
    <Option<godot::prelude::Gd<godot::classes::Node>> as godot::meta::GodotType>::Ffi;

/// Controller managing the player customization screen and its shared `GraphwarPlayerConfig`.
#[derive(Debug)]
pub struct GraphwarPlayerScreenControl {
    pub config: Rc<RefCell<GraphwarPlayerConfig>>,
    weak_self: std::rc::Weak<RefCell<Self>>,
    #[cfg(feature = "gdext-bindings")]
    node: ScreenNode,
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};
    let handle = size_of::<godot::prelude::Gd<godot::classes::Node>>();
    assert!(offset_of!(GraphwarPlayerScreenControl, config) == 0);
    assert!(offset_of!(GraphwarPlayerScreenControl, weak_self) == 8);
    assert!(offset_of!(GraphwarPlayerScreenControl, node) == 16);
    assert!(size_of::<GraphwarPlayerScreenControl>() == 16 + handle);
    if !cfg!(debug_assertions) {
        assert!(handle == 16);
        assert!(size_of::<GraphwarPlayerScreenControl>() == 32);
        assert!(size_of::<RefCell<GraphwarPlayerScreenControl>>() + 16 == 56);
    }
};

impl GraphwarPlayerScreenControl {
    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    #[cfg(feature = "gdext-bindings")]
    pub const fn field_layout() -> [(&'static str, usize, usize); 3] {
        use std::mem::{offset_of, size_of};
        [
            (
                "config",
                offset_of!(Self, config),
                size_of::<Rc<RefCell<GraphwarPlayerConfig>>>(),
            ),
            (
                "weak_self",
                offset_of!(Self, weak_self),
                size_of::<std::rc::Weak<RefCell<Self>>>(),
            ),
            ("node", offset_of!(Self, node), size_of::<ScreenNode>()),
        ]
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn new(
        node: godot::prelude::Gd<godot::classes::Node>,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> Rc<RefCell<Self>> {
        let screen = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                config,
                weak_self: weak.clone(),
                #[cfg(feature = "player-build")]
                node,
                #[cfg(not(feature = "player-build"))]
                node: godot::meta::GodotType::into_ffi(Some(node)),
            })
        });
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let mut ctrl = screen.borrow_mut();
            let mut host = GodotPlayerScreenHost::new(None);
            ctrl.unlock(&mut host);
        }
        screen
    }

    #[cfg(feature = "gdext-bindings")]
    pub(crate) fn node(&self) -> Option<godot::prelude::Gd<godot::classes::Node>> {
        #[cfg(feature = "player-build")]
        {
            Some(self.node.clone())
        }
        #[cfg(not(feature = "player-build"))]
        {
            godot::meta::GodotType::from_ffi(self.node.clone())
        }
    }

    /// Populate the three grids and apply the saved skin to the previews.
    pub fn load_items<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(
        &mut self,
        #[cfg(not(feature = "player-build"))] host: &mut GridHost,
        #[cfg(feature = "player-build")] loader: &crate::graphwar_texture_loader::GraphwarTextureLoader,
    ) {
        #[cfg(feature = "player-build")]
        let host = &mut GridHost::new(Some(loader));
        self.load_skins(host);
        self.load_faces(host);
        self.load_hats(host);
        let skin = self.config.borrow().saved_skin.clone();
        #[cfg(feature = "player-build")]
        self.update_buttons_background(&skin, loader);
        #[cfg(not(feature = "player-build"))]
        self.update_buttons_background(host, &skin);
    }

    /// Writes the selection before looking up the scene and refreshing its previews.
    #[cfg(feature = "gdext-bindings")]
    pub fn skin_button_pressed(&mut self, value: &str) {
        #[cfg(feature = "player-build")]
        {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;

            self.config.borrow_mut().set_skin(value.to_owned());
            let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
                self.node.clone(), ROOT_NODE,
            ).unwrap();
            let loader = root.bind().texture_loader();
            let loader = loader.borrow();
            self.update_buttons_background(value, &loader);
        }
        #[cfg(not(feature = "player-build"))]
        self.select_skin(&mut GodotPlayerScreenHost::new(None), value);
    }

    #[cfg(not(feature = "player-build"))]
    #[inline]
    pub fn select_skin<S: SkinSelection + ?Sized>(&mut self, source: &mut S, value: &str) {
        source.choose_skin(&mut self.config.borrow_mut(), value.to_owned());
        source.refresh(self, value);
    }

    /// Updates the player's selected face in `GraphwarPlayerConfig`.
    #[cfg(feature = "gdext-bindings")]
    pub fn face_button_pressed(&mut self, value: &str) {
        self.select_face(&mut GodotPlayerScreenHost::new(None), value);
    }

    #[inline]
    pub fn select_face<S: CosmeticSelection + ?Sized>(&mut self, source: &mut S, value: &str) {
        source.choose_face(&mut self.config.borrow_mut(), value.to_owned());
    }

    /// Updates the player's selected hat in `GraphwarPlayerConfig`.
    #[cfg(feature = "gdext-bindings")]
    pub fn hat_button_pressed(&mut self, value: &str) {
        self.select_hat(&mut GodotPlayerScreenHost::new(None), value);
    }

    #[inline]
    pub fn select_hat<S: CosmeticSelection + ?Sized>(&mut self, source: &mut S, value: &str) {
        source.choose_hat(&mut self.config.borrow_mut(), value.to_owned());
    }

    /// Applies the texture for `skin` to every `SkinBackgroundButton` in `FacesVbox` and `HatsVbox`.
    pub fn update_buttons_background<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(
        &mut self,
        #[cfg(not(feature = "player-build"))] host: &mut GridHost,
        skin: &str,
        #[cfg(feature = "player-build")] loader: &crate::graphwar_texture_loader::GraphwarTextureLoader,
    ) {
        #[cfg(feature = "player-build")]
        let host = &mut GridHost::new(Some(loader));
        let Some(tex) = host.texture(ConfigField::Skin, skin) else {
            return;
        };
        let faces = host.vbox(self, FACES_VBOX).unwrap();
        Self::update_buttons_background_in_vbox(host, faces, tex.clone());
        let hats = host.vbox(self, HATS_VBOX).unwrap();
        Self::update_buttons_background_in_vbox(host, hats, tex.clone());
    }

    /// Shows `SkinBlock` and hides `PendingBlock`.
    pub fn lock<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&mut self, host: &mut GridHost) {
        let [skin, pending] = BlockState::Locked.visibility();
        host.set_block_visible(self, BLOCKS[0], skin).unwrap();
        host.set_block_visible(self, BLOCKS[1], pending).unwrap();
    }

    /// Hides `SkinBlock` and shows `PendingBlock`.
    pub fn pending<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&mut self, host: &mut GridHost) {
        let [skin, pending] = BlockState::Pending.visibility();
        host.set_block_visible(self, BLOCKS[0], skin).unwrap();
        host.set_block_visible(self, BLOCKS[1], pending).unwrap();
    }

    /// Places `button` into the first row with fewer than [`BUTTONS_PER_ROW`] children,
    /// or appends a new row containing `button` when all existing rows are full.
    pub fn insert_button_in_vbox<#[cfg(not(feature = "player-build"))] GridEntry>(
        #[cfg(not(feature = "player-build"))] mut vbox: impl ButtonRows<GridEntry>,
        #[cfg(feature = "player-build")] mut vbox: godot::prelude::Gd<godot::classes::VBoxContainer>,
        button: GridEntry,
    ) {
        for row in vbox.rows().iter_shared() {
            if vbox.row_size(&row) < BUTTONS_PER_ROW {
                vbox.push_to_row(row, button);
                return;
            }
        }
        vbox.append_row(button);
    }

    /// Updates `SkinBackgroundButton` icons across every entry in each row of `parent`.
    pub fn update_buttons_background_in_vbox<
        #[cfg(not(feature = "player-build"))] GridHost: ButtonIconSink + ?Sized,
    >(
        sink: &mut GridHost,
        parent: <GridHost as ButtonIconSink>::VBox,
        icon: <GridHost as ButtonIconSink>::Texture,
    ) {
        for row in sink.rows(&parent).iter_shared() {
            for entry in sink.children(&row).iter_shared() {
                if let Some(button) = sink.node_by_name_rec(entry.clone(), SKIN_BACKGROUND_BUTTON) {
                    sink.set_button_icon(button, &icon);
                }
            }
        }
    }

    /// Hides both `SkinBlock` and `PendingBlock`.
    pub fn unlock<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&mut self, host: &mut GridHost) {
        let [skin, pending] = BlockState::Unlocked.visibility();
        host.set_block_visible(self, BLOCKS[0], skin).unwrap();
        host.set_block_visible(self, BLOCKS[1], pending).unwrap();
    }

    /// Allocates bare buttons for all skins in [`SKIN_ITEMS`] and wires their press callbacks.
    fn load_skins<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&self, host: &mut GridHost) {
        let vbox = host.vbox(self, SKINS_VBOX).unwrap();
        for &name in SKIN_ITEMS {
            let mut button = host.new_button();
            let icon = host.texture(ConfigField::Skin, name).unwrap();
            host.configure(&mut button, &icon, name);
            let weak = self.weak_self.clone();
            host.connect(&mut button, name, move |input| {
                WeakCaller::call(weak.clone(), GridHost::SKIN_PRESSED, input);
            });
            host.insert(vbox.clone(), GridHost::button_entry(button));
        }
    }

    /// Instantiates shop entries for all faces in [`FACE_ITEMS`] and wires their press callbacks.
    fn load_faces<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&self, host: &mut GridHost) {
        let vbox = host.vbox(self, FACES_VBOX).unwrap();
        for &name in FACE_ITEMS {
            let icon = host.texture(ConfigField::Face, name).unwrap();
            let (entry, _scene) = host.instantiate(SHOP_BUTTON_ENTRY_SCENE);
            let mut button = host.node_by_name_rec(GridHost::entry_node(&entry), BUTTON_CHILD).unwrap();
            host.configure(&mut button, &icon, name);
            let weak = self.weak_self.clone();
            host.connect(&mut button, name, move |input| {
                WeakCaller::call(weak.clone(), GridHost::FACE_PRESSED, input);
            });
            host.insert(vbox.clone(), entry);
        }
    }

    /// Instantiates shop entries for all hats in [`HAT_ITEMS`] and wires their press callbacks.
    fn load_hats<
        #[cfg(not(feature = "player-build"))] GridHost: PlayerScreenHost + ?Sized,
    >(&self, host: &mut GridHost) {
        let vbox = host.vbox(self, HATS_VBOX).unwrap();
        for &name in HAT_ITEMS {
            let icon = host.texture(ConfigField::Hat, name).unwrap();
            let (entry, _scene) = host.instantiate(SHOP_BUTTON_ENTRY_SCENE);
            let mut button = host.node_by_name_rec(GridHost::entry_node(&entry), BUTTON_CHILD).unwrap();
            host.configure(&mut button, &icon, name);
            let weak = self.weak_self.clone();
            host.connect(&mut button, name, move |input| {
                WeakCaller::call(weak.clone(), GridHost::HAT_PRESSED, input);
            });
            host.insert(vbox.clone(), entry);
        }
    }
}

impl BlockState {
    /// Returns `[skin_block_visible, pending_block_visible]`.
    pub fn visibility(self) -> [bool; 2] {
        match self {
            BlockState::Locked => [true, false],
            BlockState::Pending => [false, true],
            BlockState::Unlocked => [false, false],
        }
    }
}

#[cfg(not(feature = "player-build"))]
impl Default for GraphwarPlayerScreenControl {
    fn default() -> Self {
        Self {
            config: Rc::default(),
            weak_self: std::rc::Weak::new(),
            #[cfg(feature = "gdext-bindings")]
            node: godot::meta::GodotType::into_ffi(
                Option::<godot::prelude::Gd<godot::classes::Node>>::None,
            ),
        }
    }
}

#[cfg(feature = "gdext-bindings")]
pub(crate) use live::GodotPlayerScreenHost;

#[cfg(feature = "gdext-bindings")]
mod live {
    use super::*;
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_nodes::GraphwarNodes;
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::GraphwarTextureLoader;
    use godot::classes::control::MouseFilter;
    use godot::classes::{Control, HBoxContainer, Node, Texture2D, VBoxContainer};
    use godot::prelude::*;

    pub struct GodotPlayerScreenHost<'a> {
        loader: Option<&'a GraphwarTextureLoader>,
    }

    impl<'a> GodotPlayerScreenHost<'a> {
        pub(crate) fn new(loader: Option<&'a GraphwarTextureLoader>) -> Self {
            Self { loader }
        }
    }

    impl CosmeticSelection for GodotPlayerScreenHost<'_> {
        fn choose_skin(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
            config.set_skin(value);
        }

        fn choose_face(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
            config.set_face(value);
        }

        fn choose_hat(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
            config.set_hat(value);
        }
    }

    #[cfg(not(feature = "player-build"))]
    impl SkinSelection for GodotPlayerScreenHost<'_> {
        fn refresh(&mut self, target: &mut GraphwarPlayerScreenControl, value: &str) {
            let node = target.node().expect("mounted player screen");
            let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node, ROOT_NODE).unwrap();
            let loader = root.bind().texture_loader();
            let loader = loader.borrow();
            let mut host = GodotPlayerScreenHost::new(Some(&loader));
            target.update_buttons_background(&mut host, value);
        }
    }

    impl GridItems<Gd<Node>> for Array<Gd<Node>> {
        fn iter_shared(&self) -> impl Iterator<Item = Gd<Node>> {
            self.iter_shared()
        }
    }

    impl ButtonRows<Gd<Control>> for Gd<VBoxContainer> {
        type Row = Gd<Node>;
        type Rows = Array<Gd<Node>>;

        fn rows(&self) -> Self::Rows {
            self.get_children()
        }

        fn row_size(&self, row: &Self::Row) -> usize {
            row.get_children().len()
        }

        fn push_to_row(&mut self, mut row: Self::Row, button: Gd<Control>) {
            row.add_child(&button);
        }

        fn append_row(&mut self, button: Gd<Control>) {
            let mut row = HBoxContainer::new_alloc();
            row.add_child(&button);
            self.add_child(&row);
        }
    }

    impl ButtonIconSink for GodotPlayerScreenHost<'_> {
        type VBox = Gd<VBoxContainer>;
        type Node = Gd<Node>;
        type Children = Array<Gd<Node>>;
        type Button = Gd<GraphwarButton>;
        type Texture = Gd<Texture2D>;

        fn rows(&self, parent: &Self::VBox) -> Self::Children {
            parent.get_children()
        }

        fn children(&self, row: &Self::Node) -> Self::Children {
            row.get_children()
        }

        fn node_by_name_rec(&self, node: Self::Node, name: &str) -> Option<Self::Button> {
            GraphwarNodes::get_node_by_name_rec::<GraphwarButton>(node, name)
        }

        fn set_button_icon(&mut self, mut button: Self::Button, icon: &Self::Texture) {
            button.set_button_icon(Some(icon));
        }
    }

    impl PlayerScreenHost for GodotPlayerScreenHost<'_> {
        type Input<'a> = &'a str;
        type Scene = Gd<PackedScene>;
        type Entry = Gd<Control>;

        const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            GraphwarPlayerScreenControl::skin_button_pressed;
        const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            GraphwarPlayerScreenControl::face_button_pressed;
        const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            GraphwarPlayerScreenControl::hat_button_pressed;

        fn set_block_visible(&mut self, ctrl: &GraphwarPlayerScreenControl, block: &str, visible: bool) -> Option<()> {
            GraphwarNodes::get_node_by_name::<Control>(ctrl.node()?, block)?
                .set_visible(visible);
            Some(())
        }

        fn vbox(&self, ctrl: &GraphwarPlayerScreenControl, name: &str) -> Option<Self::VBox> {
            GraphwarNodes::get_node_by_name::<VBoxContainer>(ctrl.node()?, name)
        }

        fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture> {
            let loader = self.loader?;
            match kind {
                ConfigField::Skin => loader.get_skin_texture(name),
                ConfigField::Face => loader.get_face_texture(name),
                ConfigField::Hat => loader.get_hat_texture(name),
            }
        }

        fn new_button(&mut self) -> Self::Button {
            GraphwarButton::new_alloc()
        }

        fn button_entry(button: Self::Button) -> Self::Entry {
            button.upcast()
        }

        fn instantiate(&mut self, path: &str) -> (Self::Entry, Self::Scene) {
            let scene = load::<PackedScene>(path);
            (scene.instantiate_as::<Control>(), scene)
        }

        fn entry_node(entry: &Self::Entry) -> Self::Node {
            entry.clone().upcast()
        }

        fn configure(&mut self, button: &mut Self::Button, icon: &Self::Texture, item: &str) {
            button.set_button_icon(Some(icon));
            button.set_expand_icon(true);
            button.set_mouse_filter(MouseFilter::PASS);
            button.set_force_pass_scroll_events(true);
            button.bind_mut().set_input_text_native(item);
        }

        fn connect(
            &mut self,
            button: &mut Self::Button,
            _item: &str,
            handler: impl for<'a> FnMut(Self::Input<'a>) + 'static,
        ) {
            button.bind_mut().add_pressed_callback(Box::new(handler));
        }

        fn insert(&mut self, vbox: Self::VBox, entry: Self::Entry) {
            GraphwarPlayerScreenControl::insert_button_in_vbox(vbox, entry);
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__vbox_tests.rs"]
mod vbox_tests;
