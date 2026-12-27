//! Reverse-engineering audit metadata for `entity_drawer`.

/// Child `CanvasItem` node kind managed per entity by `EntityDrawer`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EntityChildNode {
    SkinSprite,
    FaceSprite,
    HatSprite,
    NameLabel,
}

impl EntityChildNode {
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

/// Named `EntityDrawer` methods: `(source_name, x86_vaddr, arm64_st_size)`.
pub const ENTITY_DRAWER_FUNCS: [(&str, u32, u32); 10] = [
    ("draw", 0x4b_2890, 5300),
    ("ready", 0x4b_4130, 2100),
    ("process", 0x4b_4b60, 3696),
    ("update_sprite", 0x4b_9530, 632),
    ("update_name_label", 0x4b_9810, 496),
    ("draw_offset_triangle", 0x4b_9a70, 816),
    ("get_entity_hat_sprite", 0x4b_9e70, 1236),
    ("get_entity_name_label", 0x4b_a4a0, 2832),
    ("get_entity_face_sprite", 0x4b_b0a0, 1236),
    ("get_entity_skin_sprite", 0x4b_b6b0, 1236),
];

/// Graphics-name map offsets read by the three sprite getters: `(fn_name, map_base, cmp_immediate, layer)`.
pub const ENTITY_GETTER_NAME_MAP_OFFSETS: [(&str, u32, u32, EntityChildNode); 3] = [
    ("get_entity_skin_sprite", 0x48, 0x60, EntityChildNode::SkinSprite),
    ("get_entity_face_sprite", 0x78, 0x90, EntityChildNode::FaceSprite),
    ("get_entity_hat_sprite", 0xa8, 0xc0, EntityChildNode::HatSprite),
];

pub const ENTITY_GETTER_NAME_LABEL_MAP_BASE: u32 = 0xd8;
pub const ENTITY_GETTER_NAME_LABEL_CMP_IMMEDIATE: u32 = 0xf0;

/// Engine calls invoked on newly created `Sprite2D` child nodes: `(method_name, got_slot, class_name)`.
pub const ENTITY_GETTER_ENGINE_CALLS: [(&str, u32, &str); 3] = [
    ("set_texture_filter", 0x9bc0b8, "CanvasItem"),
    ("set_flip_v", 0x9bc0c0, "Sprite2D"),
    ("add_child", 0x9bb260, "Node"),
];

pub const ENTITY_DRAWER_INIT_ADDR: u32 = 0x4b_3ff0;
pub const READY_FLAG_OFFSET: usize = 0x108;

pub const UNKNOWNS: [&str; 3] = [
    "Exact TimeProbe format string",
    "Original field identifiers of the four child-node maps",
    "Original field identifier of the +0x108 dirty flag",
];
