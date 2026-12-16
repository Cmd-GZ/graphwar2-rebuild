//! Reverse-engineering audit metadata for `graphwar_texture_loader`.

/// Field offsets of the three cosmetic `HashMap<String, Gd<Texture2D>>` tables.
pub const SKIN_MAP_OFFSET: usize = 0x150;
pub const FACE_MAP_OFFSET: usize = 0x180;
pub const HAT_MAP_OFFSET: usize = 0x1b0;

/// Byte length of each `get_*_texture` method on arm64.
pub const GETTER_SIZE: usize = 296;

/// Byte length of `GraphwarTextureLoader::new` on arm64.
pub const NEW_SIZE: usize = 21212;
