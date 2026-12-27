// Test rows and metadata for the player screen.

impl GridItems<usize> for std::ops::Range<usize> {
    fn iter_shared(&self) -> impl Iterator<Item = usize> {
        self.clone()
    }
}

impl GridItems<usize> for Vec<usize> {
    fn iter_shared(&self) -> impl Iterator<Item = usize> {
        self.iter().copied()
    }
}

impl<T> ButtonRows<T> for &mut Vec<Vec<T>> {
    type Row = usize;
    type Rows = std::ops::Range<usize>;

    fn rows(&self) -> Self::Rows {
        0..self.len()
    }

    fn row_size(&self, index: &usize) -> usize {
        self[*index].len()
    }

    fn push_to_row(&mut self, index: usize, button: T) {
        self[index].push(button);
    }

    fn append_row(&mut self, button: T) {
        self.push(vec![button]);
    }
}

/// Summary of items populated during [`GraphwarPlayerScreenControl::load_items`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LoadItemsReport {
    /// Number of buttons inserted into `[SkinsVbox, FacesVbox, HatsVbox]`.
    pub buttons: [usize; 3],
    /// Whether the trailing `update_buttons_background` call resolved a skin texture.
    pub background_updated: bool,
}

/// Locate the row changed by the controller without predicting its packing choice.
pub fn insert_and_observe_row<T>(rows: &mut Vec<Vec<T>>, button: T) -> usize {
    let before: Vec<_> = rows.iter().map(Vec::len).collect();
    let () = GraphwarPlayerScreenControl::insert_button_in_vbox(&mut *rows, button);
    rows.iter()
        .enumerate()
        .position(|(i, row)| before.get(i).copied() != Some(row.len()))
        .expect("button insertion must change a row")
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

impl BlockState {
    /// Pairs each block node name in [`BLOCKS`] with its target visibility.
    pub fn blocks(self) -> [(&'static str, bool); 2] {
        let v = self.visibility();
        [(BLOCKS[0], v[0]), (BLOCKS[1], v[1])]
    }
}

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

impl GraphwarPlayerScreenControl {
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
}
