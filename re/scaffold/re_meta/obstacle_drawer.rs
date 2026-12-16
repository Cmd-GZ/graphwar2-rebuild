//! Reverse-engineering audit metadata for `obstacle_drawer`.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    pub name: &'static str,
    pub arm64: u32,
    pub arm64_len: u32,
    pub x86: u32,
    pub x86_len: u32,
    pub how: &'static str,
}

pub const FUNCTIONS: [Func; 2] = [
    Func {
        name: "update",
        arm64: 0x0042_2590,
        arm64_len: 4688,
        x86: 0x003e_e190,
        x86_len: 5216,
        how: "6 个 panic::Location 键 + 被调者 Image::create_from_data×2 / ImageTexture / Sprite2D / rustc_entry×3；比值 1.11",
    },
    Func {
        name: "GraphwarPlane::init（体内带 obstacle_drawer.rs:37:97）",
        arm64: 0x004b_d73c,
        arm64_len: 1336,
        x86: 0x004b_7380,
        x86_len: 1776,
        how: "Location :37:97 双向唯一（docs/16-client.md §23.2 的 init 行）",
    },
];

pub const LOCATIONS: [(u32, u32, u32, u32); 7] = [
    (37, 97, 0x0095_4ea0, 0x004b_7380),
    (51, 49, 0x0095_4e10, 0x003e_e190),
    (62, 133, 0x0095_4e28, 0x003e_e190),
    (92, 49, 0x0095_4e40, 0x003e_e190),
    (113, 54, 0x0095_4e58, 0x003e_e190),
    (120, 66, 0x0095_4e88, 0x003e_e190),
    (128, 136, 0x0095_4e70, 0x003e_e190),
];

pub const LITERALS: [(&str, u32, usize, &str); 7] = [
    ("Sprite2D", 0x0019_fb58, 8, "x86 0x4eed3f/0x4eedf9/0x4eeed9 的 cast 目标"),
    ("ImageTexture", 0x001b_fc03, 12, "x86 0x4ee44f/0x4ee91a/0x4eeacc/0x4eec1b 的 cast 目标"),
    ("create_from_image", 0x001b_fc0f, 17, "x86 0x4ee92f/0x4ee9dc/0x4eec22/0x4eecb3 的方法名"),
    ("update", 0x001b_fc20, 6, "x86 0x4ee464/0x4ee519/0x4eead3 的方法名"),
    ("set_texture", 0x001b_fc8c, 11, "x86 0x4eed54/0x4eee0b/0x4eeee0 的方法名"),
    ("upcast_ref", 0x001b_fc97, 10, "x86 0x4ee1df/0x4ee1f6/0x4ee3ec/0x4eece6/0x4eef0c"),
    ("clone", 0x001b_fe73, 5, "x86 0x4ee5cd/0x4ee5e7"),
];

pub const IMAGE_CREATION_SITES: [u32; 2] = [0x3ee845, 0x3ee3ca];
pub const OBSTACLE_DATA_GUARDED_BY_MUTEX: bool = true;

pub const CALLED_API: [&str; 12] = [
    "Control::get_size",
    "Node2D::set_position",
    "Node2D::set_scale",
    "GraphwarModuleContainer::get_module",
    "Image::create_from_data",
    "PackedArray<u8>::op_push_back",
    "ImageTexture::create_from_image",
    "ImageTexture::update",
    "Sprite2D::set_texture",
    "Node::add_child_full",
    "hashbrown::rustc_entry",
    "RefCounted::unreference",
];

pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

pub fn literal(text: &str) -> Option<(&'static str, u32, usize, &'static str)> {
    LITERALS.iter().copied().find(|(t, _, _, _)| *t == text)
}

pub fn size_ratio(f: &Func) -> f64 {
    f.x86_len as f64 / f.arm64_len as f64
}
