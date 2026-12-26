//! Player customization screen controller (`GraphwarPlayerScreenControl`), populating
//! skin, face, and hat item grids, updating face/hat button backgrounds from the active
//! skin texture, writing appearance selections to `GraphwarPlayerConfig`, and toggling
//! purchase lock/pending overlays.

use std::cell::RefCell;
use std::rc::Rc;

use crate::_scaffold::player_config_file::PlayerConfigFile;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::weak_caller::WeakCaller;

/// Direct child row container abstraction corresponding to a `VBoxContainer` of `HBoxContainer` rows.
pub trait ButtonRows<T> {
    fn row_size(&self, index: usize) -> Option<usize>;
    fn push_to_row(&mut self, index: usize, button: T);
    fn append_row(&mut self, button: T);
}

impl<T> ButtonRows<T> for Vec<Vec<T>> {
    fn row_size(&self, index: usize) -> Option<usize> {
        self.get(index).map(Vec::len)
    }

    fn push_to_row(&mut self, index: usize, button: T) {
        self[index].push(button);
    }

    fn append_row(&mut self, button: T) {
        self.push(vec![button]);
    }
}

/// Tree traversal and button icon update seam shared by offline hosts and Godot.
pub trait ButtonIconSink {
    type Node;
    type Button;
    type Texture;

    fn children(&self, node: Self::Node) -> Vec<Self::Node>;
    fn node_by_name_rec(&self, node: &Self::Node, name: &str) -> Option<Self::Button>;
    fn set_button_icon(&mut self, button: Self::Button, icon: &Self::Texture);
}

/// Scene-tree and persistence host abstraction for [`GraphwarPlayerScreenControl`].
pub trait PlayerScreenHost: PlayerConfigFile + ButtonIconSink {
    /// Callback payload forwarded when a cosmetic item button is pressed.
    type Input<'a>;
    const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);

    fn root_loader(&mut self, name: &str) -> Option<()>;
    fn set_block_visible(&mut self, block: &str, visible: bool) -> Option<()>;
    fn vbox(&self, name: &str) -> Option<Self::Node>;
    fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture>;
    fn new_button(&mut self) -> (Self::Node, Self::Button);
    fn instantiate(&mut self, scene: &str) -> Self::Node;
    fn configure(
        &mut self,
        button: Self::Button,
        icon: Self::Texture,
        item: &str,
        handler: Box<dyn for<'a> FnMut(Self::Input<'a>)>,
    );
    fn insert(&mut self, vbox: &Self::Node, entry: Self::Node);
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_player_screen_control::*;

/// Maximum number of item buttons placed into each `HBoxContainer` row.
pub const BUTTONS_PER_ROW: usize = 3;

/// Cosmetic category modified by a player screen button callback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfigField {
    Skin,
    Face,
    Hat,
}

impl ConfigField {
    /// Returns the byte offset of this active appearance `String` in `GraphwarPlayerConfig`.
    pub fn offset(self) -> u32 {
        match self {
            ConfigField::Skin => 0x60,
            ConfigField::Face => 0x78,
            ConfigField::Hat => 0x90,
        }
    }

    /// Returns the default appearance identifier for this category.
    pub fn default_value(self) -> &'static str {
        match self {
            ConfigField::Skin => "yellow",
            ConfigField::Face => "regular_eyes",
            ConfigField::Hat => "soldier_helmet",
        }
    }

    /// Returns the `GraphwarPlayerConfig` setter method name for this category.
    pub fn setter(self) -> &'static str {
        match self {
            ConfigField::Skin => "set_skin",
            ConfigField::Face => "set_face",
            ConfigField::Hat => "set_hat",
        }
    }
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

impl BlockState {
    /// Returns `[skin_block_visible, pending_block_visible]`.
    pub fn visibility(self) -> [bool; 2] {
        match self {
            BlockState::Locked => [true, false],
            BlockState::Pending => [false, true],
            BlockState::Unlocked => [false, false],
        }
    }

    /// Pairs each block node name in [`BLOCKS`] with its target visibility.
    pub fn blocks(self) -> [(&'static str, bool); 2] {
        let v = self.visibility();
        [(BLOCKS[0], v[0]), (BLOCKS[1], v[1])]
    }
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

/// Row container class created by `insert_button_in_vbox`.
pub const INSERT_ROW_CLASS: &str = "HBoxContainer";

/// Capacity of each `HBoxContainer` row before a new row is appended.
pub const INSERT_ROW_CAPACITY: usize = BUTTONS_PER_ROW;

/// Static item lists for the three appearance containers in load order.
pub const VBOXES: [VboxSpec; 3] = [
    VboxSpec {
        node: SKINS_VBOX,
        name_len: 9,
        items: SKIN_ITEMS,
    },
    VboxSpec {
        node: FACES_VBOX,
        name_len: 9,
        items: FACE_ITEMS,
    },
    VboxSpec {
        node: HATS_VBOX,
        name_len: 8,
        items: HAT_ITEMS,
    },
];

/// Pairing of a container node name and its static cosmetic identifier list.
#[derive(Debug, Clone, Copy)]
pub struct VboxSpec {
    pub node: &'static str,
    pub name_len: usize,
    pub items: &'static [&'static str],
}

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

/// Summary of items populated during [`GraphwarPlayerScreenControl::load_items`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LoadItemsReport {
    /// Number of buttons inserted into `[SkinsVbox, FacesVbox, HatsVbox]`.
    pub buttons: [usize; 3],
    /// Whether the trailing `update_buttons_background` call resolved a skin texture.
    pub background_updated: bool,
}

#[cfg(feature = "gdext-bindings")]
type RawNode =
    <Option<godot::prelude::Gd<godot::classes::Node>> as godot::meta::GodotType>::Ffi;

/// Controller managing the player customization screen and its shared `GraphwarPlayerConfig`.
#[derive(Debug)]
pub struct GraphwarPlayerScreenControl {
    pub config: Rc<RefCell<GraphwarPlayerConfig>>,
    weak_self: std::rc::Weak<RefCell<Self>>,
    #[cfg(feature = "gdext-bindings")]
    node: RawNode,
}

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
            ("node", offset_of!(Self, node), size_of::<RawNode>()),
        ]
    }

    /// Creates an unmounted controller for a host without a scene tree.
    pub fn without_node(config: Rc<RefCell<GraphwarPlayerConfig>>) -> Rc<RefCell<Self>> {
        Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                config,
                weak_self: weak.clone(),
                #[cfg(feature = "gdext-bindings")]
                node: godot::meta::GodotType::into_ffi(
                    Option::<godot::prelude::Gd<godot::classes::Node>>::None,
                ),
            })
        })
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
                node: godot::meta::GodotType::into_ffi(Some(node)),
            })
        });
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let mut ctrl = screen.borrow_mut();
            let mut host = GodotPlayerScreenHost::new(&ctrl, None);
            ctrl.unlock(&mut host);
        }
        screen
    }

    #[cfg(feature = "gdext-bindings")]
    pub(crate) fn node(&self) -> Option<godot::prelude::Gd<godot::classes::Node>> {
        godot::meta::GodotType::from_ffi(self.node.clone())
    }

    /// Borrows the shared player configuration immutably.
    pub fn config(&self) -> std::cell::Ref<'_, GraphwarPlayerConfig> {
        self.config.borrow()
    }

    /// Populates the skin, face, and hat grids and refreshes face/hat backgrounds using `saved_skin`.
    pub fn load_items<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) -> LoadItemsReport {
        let buttons = [
            self.load_skins(host),
            self.load_faces(host),
            self.load_hats(host),
        ];
        let skin = self.config.borrow().saved_skin.clone();
        let background_updated = self.update_buttons_background(host, &skin);
        LoadItemsReport {
            buttons,
            background_updated,
        }
    }

    /// Updates the player's selected skin and refreshes all face and hat button backgrounds.
    pub fn skin_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str) {
        self.config.borrow_mut().set_skin(value, host);
        host.root_loader(ROOT_NODE).unwrap();
        self.update_buttons_background(host, value);
    }

    /// Updates the player's selected face in `GraphwarPlayerConfig`.
    pub fn face_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str) {
        self.config.borrow_mut().set_face(value, host);
    }

    /// Updates the player's selected hat in `GraphwarPlayerConfig`.
    pub fn hat_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str) {
        self.config.borrow_mut().set_hat(value, host);
    }

    /// Applies the texture for `skin` to every `SkinBackgroundButton` in `FacesVbox` and `HatsVbox`.
    pub fn update_buttons_background<H: PlayerScreenHost + ?Sized>(
        &mut self,
        host: &mut H,
        skin: &str,
    ) -> bool {
        let Some(tex) = host.texture(ConfigField::Skin, skin) else {
            return false;
        };
        let faces = host.vbox(FACES_VBOX).unwrap();
        Self::update_buttons_background_in_vbox(host, faces, &tex);
        let hats = host.vbox(HATS_VBOX).unwrap();
        Self::update_buttons_background_in_vbox(host, hats, &tex);
        true
    }

    /// Shows `SkinBlock` and hides `PendingBlock`.
    pub fn lock<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) {
        let [skin, pending] = BlockState::Locked.visibility();
        host.set_block_visible(BLOCKS[0], skin).unwrap();
        host.set_block_visible(BLOCKS[1], pending).unwrap();
    }

    /// Hides `SkinBlock` and shows `PendingBlock`.
    pub fn pending<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) {
        let [skin, pending] = BlockState::Pending.visibility();
        host.set_block_visible(BLOCKS[0], skin).unwrap();
        host.set_block_visible(BLOCKS[1], pending).unwrap();
    }

    /// Places `button` into the first row with fewer than [`BUTTONS_PER_ROW`] children,
    /// or appends a new row containing `button` when all existing rows are full.
    pub fn insert_button_in_vbox<T>(rows: &mut impl ButtonRows<T>, button: T) -> usize {
        let mut index = 0;
        while let Some(size) = rows.row_size(index) {
            if size < BUTTONS_PER_ROW {
                rows.push_to_row(index, button);
                return index;
            }
            index += 1;
        }
        rows.append_row(button);
        index
    }

    /// Updates `SkinBackgroundButton` icons across every entry in each row of `parent`.
    pub fn update_buttons_background_in_vbox<S: ButtonIconSink + ?Sized>(
        sink: &mut S,
        parent: S::Node,
        icon: &S::Texture,
    ) -> usize {
        let mut painted = 0;
        for row in sink.children(parent) {
            for entry in sink.children(row) {
                if let Some(button) = sink.node_by_name_rec(&entry, SKIN_BACKGROUND_BUTTON) {
                    sink.set_button_icon(button, icon);
                    painted += 1;
                }
            }
        }
        painted
    }

    /// Hides both `SkinBlock` and `PendingBlock`.
    pub fn unlock<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) {
        let [skin, pending] = BlockState::Unlocked.visibility();
        host.set_block_visible(BLOCKS[0], skin).unwrap();
        host.set_block_visible(BLOCKS[1], pending).unwrap();
    }

    /// Allocates bare buttons for all skins in [`SKIN_ITEMS`] and wires their press callbacks.
    fn load_skins<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize {
        let vbox = host.vbox(SKINS_VBOX).unwrap();
        for &name in SKIN_ITEMS {
            let (entry, button) = host.new_button();
            let icon = host.texture(ConfigField::Skin, name).expect(name);
            let weak = self.weak_self.clone();
            host.configure(
                button,
                icon,
                name,
                Box::new(move |input| {
                    WeakCaller::call(weak.clone(), H::SKIN_PRESSED, input);
                }),
            );
            host.insert(&vbox, entry);
        }
        SKIN_ITEMS.len()
    }

    /// Instantiates shop entries for all faces in [`FACE_ITEMS`] and wires their press callbacks.
    fn load_faces<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize {
        let vbox = host.vbox(FACES_VBOX).unwrap();
        for &name in FACE_ITEMS {
            let icon = host.texture(ConfigField::Face, name).expect(name);
            let entry = host.instantiate(SHOP_BUTTON_ENTRY_SCENE);
            let button = host
                .node_by_name_rec(&entry, BUTTON_CHILD)
                .expect(BUTTON_CHILD);
            let weak = self.weak_self.clone();
            host.configure(
                button,
                icon,
                name,
                Box::new(move |input| {
                    WeakCaller::call(weak.clone(), H::FACE_PRESSED, input);
                }),
            );
            host.insert(&vbox, entry);
        }
        FACE_ITEMS.len()
    }

    /// Instantiates shop entries for all hats in [`HAT_ITEMS`] and wires their press callbacks.
    fn load_hats<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize {
        let vbox = host.vbox(HATS_VBOX).unwrap();
        for &name in HAT_ITEMS {
            let icon = host.texture(ConfigField::Hat, name).expect(name);
            let entry = host.instantiate(SHOP_BUTTON_ENTRY_SCENE);
            let button = host
                .node_by_name_rec(&entry, BUTTON_CHILD)
                .expect(BUTTON_CHILD);
            let weak = self.weak_self.clone();
            host.configure(
                button,
                icon,
                name,
                Box::new(move |input| {
                    WeakCaller::call(weak.clone(), H::HAT_PRESSED, input);
                }),
            );
            host.insert(&vbox, entry);
        }
        HAT_ITEMS.len()
    }
}

#[cfg(feature = "gdext-bindings")]
pub(crate) use live::GodotPlayerScreenHost;

#[cfg(feature = "gdext-bindings")]
mod live {
    use super::*;
    use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::GraphwarTextureLoader;
    use godot::classes::control::MouseFilter;
    use godot::classes::{Button, Control, HBoxContainer, Node, Texture2D, VBoxContainer};
    use godot::prelude::*;

    /// Ephemeral Godot scene-tree adapter constructed around a borrowed [`GraphwarPlayerScreenControl`].
    pub(crate) struct GodotPlayerScreenHost {
        node: Gd<Node>,
        loader: Option<Rc<RefCell<GraphwarTextureLoader>>>,
        file: GodotPlayerConfigFile,
    }

    impl GodotPlayerScreenHost {
        pub(crate) fn new(
            ctrl: &GraphwarPlayerScreenControl,
            loader: Option<Rc<RefCell<GraphwarTextureLoader>>>,
        ) -> Self {
            Self {
                node: ctrl.node().expect("mounted player screen"),
                loader,
                file: GodotPlayerConfigFile::default(),
            }
        }
    }

    impl PlayerConfigFile for GodotPlayerScreenHost {
        fn open_write(&mut self, path: &str) -> bool {
            self.file.open_write(path)
        }

        fn store_string(&mut self, text: &str) {
            self.file.store_string(text);
        }

        fn close(&mut self) {
            self.file.close();
        }
    }

    struct Rows {
        vbox: Gd<Node>,
        rows: Array<Gd<Node>>,
    }

    impl ButtonRows<Gd<Node>> for Rows {
        fn row_size(&self, index: usize) -> Option<usize> {
            self.rows.get(index).map(|row| row.get_children().len())
        }

        fn push_to_row(&mut self, index: usize, button: Gd<Node>) {
            self.rows.at(index).add_child(&button);
        }

        fn append_row(&mut self, button: Gd<Node>) {
            let mut row = HBoxContainer::new_alloc();
            row.add_child(&button);
            self.vbox.add_child(&row.upcast::<Node>());
        }
    }

    impl ButtonIconSink for GodotPlayerScreenHost {
        type Node = Gd<Node>;
        type Button = Gd<GraphwarButton>;
        type Texture = Gd<Texture2D>;

        fn children(&self, node: Gd<Node>) -> Vec<Gd<Node>> {
            node.get_children().iter_shared().collect()
        }

        fn node_by_name_rec(&self, node: &Gd<Node>, name: &str) -> Option<Self::Button> {
            GraphwarNodes::get_node_by_name_rec::<GraphwarButton>(node.clone(), name)
        }

        fn set_button_icon(&mut self, button: Self::Button, icon: &Self::Texture) {
            button.upcast::<Button>().set_button_icon(icon);
        }
    }

    impl PlayerScreenHost for GodotPlayerScreenHost {
        type Input<'a> = &'a str;

        const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.skin_button_pressed(&mut Self::new(target, None), name);
            };
        const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.face_button_pressed(&mut Self::new(target, None), name);
            };
        const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.hat_button_pressed(&mut Self::new(target, None), name);
            };

        fn root_loader(&mut self, name: &str) -> Option<()> {
            let root =
                GraphwarNodes::get_node_by_name::<GraphwarRootNode>(self.node.clone(), name)?;
            self.loader = Some(root.bind().texture_loader());
            Some(())
        }

        fn set_block_visible(&mut self, block: &str, visible: bool) -> Option<()> {
            GraphwarNodes::get_node_by_name::<Control>(self.node.clone(), block)?
                .set_visible(visible);
            Some(())
        }

        fn vbox(&self, name: &str) -> Option<Gd<Node>> {
            GraphwarNodes::get_node_by_name::<VBoxContainer>(self.node.clone(), name)
                .map(|vbox| vbox.upcast::<Node>())
        }

        fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture> {
            let loader = self.loader.as_ref()?.borrow();
            match kind {
                ConfigField::Skin => loader.get_skin_texture(name),
                ConfigField::Face => loader.get_face_texture(name),
                ConfigField::Hat => loader.get_hat_texture(name),
            }
        }

        fn new_button(&mut self) -> (Gd<Node>, Self::Button) {
            let button = GraphwarButton::new_alloc();
            (button.clone().upcast::<Node>(), button)
        }

        fn instantiate(&mut self, path: &str) -> Gd<Node> {
            load::<PackedScene>(path)
                .instantiate_as::<Control>()
                .upcast()
        }

        fn configure(
            &mut self,
            button: Self::Button,
            icon: Self::Texture,
            item: &str,
            handler: Box<dyn for<'a> FnMut(Self::Input<'a>)>,
        ) {
            let mut base = button.clone().upcast::<Button>();
            base.set_button_icon(&icon);
            base.set_expand_icon(true);
            base.set_mouse_filter(MouseFilter::PASS);
            base.set_force_pass_scroll_events(true);
            let mut button = button;
            let mut bound = button.bind_mut();
            bound.set_input_text_native(item);
            bound.add_pressed_callback(handler);
        }

        fn insert(&mut self, vbox: &Gd<Node>, entry: Gd<Node>) {
            let mut rows = Rows {
                vbox: vbox.clone(),
                rows: vbox.get_children(),
            };
            GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, entry);
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__vbox_tests.rs"]
mod vbox_tests;
