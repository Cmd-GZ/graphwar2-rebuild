//! Player customization screen controller (`GraphwarPlayerScreenControl`), populating
//! skin, face, and hat item grids, updating face/hat button backgrounds from the active
//! skin texture, writing appearance selections to `GraphwarPlayerConfig`, and toggling
//! purchase lock/pending overlays.

use std::cell::RefCell;
use std::rc::Rc;

pub use crate::_scaffold::player_screen_host::{ButtonIconSink, ButtonRows, PlayerScreenHost};
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::weak_caller::WeakCaller;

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

/// Controller managing the player customization screen and its shared `GraphwarPlayerConfig`.
#[derive(Debug, Default)]
pub struct GraphwarPlayerScreenControl {
    pub config: Rc<RefCell<GraphwarPlayerConfig>>,
    weak_self: std::rc::Weak<RefCell<Self>>,
    #[cfg(feature = "gdext-bindings")]
    pub(crate) node: Option<godot::prelude::Gd<godot::classes::Node>>,
}

impl GraphwarPlayerScreenControl {
    /// Constructs a new `Rc<RefCell<GraphwarPlayerScreenControl>>` sharing `config`.
    pub fn new(config: Rc<RefCell<GraphwarPlayerConfig>>) -> Rc<RefCell<Self>> {
        Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                config,
                weak_self: weak.clone(),
                #[cfg(feature = "gdext-bindings")]
                node: None,
            })
        })
    }

    #[cfg(feature = "gdext-bindings")]
    pub(crate) fn bind(
        node: godot::prelude::Gd<godot::classes::Node>,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> Rc<RefCell<Self>> {
        let controller = Self::new(config);
        controller.borrow_mut().node = Some(node);
        controller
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
        host.root_loader(ROOT_NODE).expect(ROOT_NODE);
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
        for name in [FACES_VBOX, HATS_VBOX] {
            let vbox = host.vbox(name).expect(name);
            Self::update_buttons_background_in_vbox(host, vbox, &tex);
        }
        true
    }

    /// Shows `SkinBlock` and hides `PendingBlock`.
    pub fn lock<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) {
        for (block, visible) in BlockState::Locked.blocks() {
            host.set_block_visible(block, visible).expect(block);
        }
    }

    /// Hides `SkinBlock` and shows `PendingBlock`.
    pub fn pending<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) {
        for (block, visible) in BlockState::Pending.blocks() {
            host.set_block_visible(block, visible).expect(block);
        }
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
        for (block, visible) in BlockState::Unlocked.blocks() {
            host.set_block_visible(block, visible).expect(block);
        }
    }

    /// Allocates bare buttons for all skins in [`SKIN_ITEMS`] and wires their press callbacks.
    fn load_skins<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize {
        let vbox = host.vbox(SKINS_VBOX).expect(SKINS_VBOX);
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
        let vbox = host.vbox(FACES_VBOX).expect(FACES_VBOX);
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
        let vbox = host.vbox(HATS_VBOX).expect(HATS_VBOX);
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_screen_control__vbox_tests.rs"]
mod vbox_tests;
