//! `obstacle_drawer.rs` —— **障碍物的光栅化 + 贴图上屏**（原版 `ObstacleDrawer`）。
//!
//! # 它是什么（一句话）
//!
//! 〔观测〕棋盘内嵌一个 ObstacleDrawer。首轮建立纹理和直接挂在棋盘上的 Sprite2D。
//! 随后每次更新先同步位置和缩放，再改写矩形内的 alpha 并提交纹理。
//! LA8 的亮度恒为零，alpha 为障碍掩膜字节的按位取反。
//!
//! # 函数表（arm64 2.0.60 未 strip）
//!
//! | 函数 | arm64 2.0.60 | 字节 | x86 vaddr | 字节 | 判据 |
//! |---|---|---|---|---|---|
//! | `update` | `0x422590` | 4688 | **`0x3ee190`** | 5216 | 6 个 `panic::Location` 键 + 被调者（`Image::create_from_data`×2、`ImageTexture`/`Sprite2D`、`HashMap::rustc_entry`×3）；比值 **1.11** |
//!
//! 本模块在 arm64 侧**只有 `update` 一个**方法符号（另一条是 `drop_in_place<ObstacleDrawer>`，
//! 在 3 个地址各 268 B）。**但** `src/obstacle_drawer.rs` 还有**第 7 个** Location 落在
//! **`GraphwarPlane::init`** 里：
//!
//! | 归属 | x86 vaddr | 字节 | Location |
//! |---|---|---|---|
//! | `GraphwarPlane::init` | **`0x4b7380`** | 1776 | `src/obstacle_drawer.rs:37:97`（槽 `0x954ea0`） |
//!
//! 〔观测〕两种架构的 init 均在这里创建 LA8 图像。纹理与精灵这时均为空。
//! `tools/plane_init_oracle.py` 对照字段、图像参数和独立的三个子控件。
//!
//! # `update` 干了什么（**观测**，arm64 被调者穷举 + x86 引用字符串穷举）
//!
//! 以下按指令地址列出静态调用点。首建和复用走不同分支。
//!
//! ```text
//! Control::get_size        ×2   0x422608 / 0x42262c   ; 平面的像素尺寸
//! Node2D::set_position      ×1   0x422658             ; 中心 = 棋盘尺寸 / 2
//! Node2D::set_scale         ×1   0x42267c             ; s = 宽 / 1000，缩放 = (±s, -s)
//! GraphwarModuleContainer::get_module ×2  0x4226a0 / 0x422ad0   ; 取管理器
//! Image::create_from_data   ×2   0x422780 / 0x422d1c
//! PackedArray<u8>::op_push_back ×2 + ffi_index_mut      ; 往字节缓冲里填像素
//! ImageTexture::create_from_image                       ; 0x1bfc0f 字面量，x86 4 个调用点
//! ImageTexture::update                                  ; 0x1bfc20 字面量，x86 4 个调用点
//! ImageTexture::__validated_obj → Sprite2D::set_texture ; 0x1bfc8c 字面量
//! Sprite2D::__validated_obj + ExAddChild::new + add_child_full   ; 首次建节点
//! hashbrown::rustc_entry    ×3   0x422828 / 0x422df4 / 0x42306c   ; 按 key 缓存那些节点
//! MutexGuard<GraphwarObstacleData>                      ; 障碍数据来自 GraphwarObstacleManager 的 Mutex
//! ```
//!
//! 涉及的类型/方法字面量（**vaddr**，本版 `.rodata` 的 `vaddr == 文件偏移`）：
//!
//! | 字面量 | vaddr | 长度 |
//! |---|---|---|
//! | `Sprite2D` | `0x19fb58` | 8 |
//! | `ImageTexture` | `0x1bfc03` | 12 |
//! | `create_from_image` | `0x1bfc0f` | 17 |
//! | `update` | `0x1bfc20` | 6 |
//! | `set_texture` | `0x1bfc8c` | 11 |
//! | `upcast_ref` | `0x1bfc97` | 10 |
//! | `clone` | `0x1bfe73` | 5 |
//!
//! # 障碍刷新
//!
//! 〔观测〕平面接收 40/41 后追加矩形，39 或 resized 复位为全幅。`0x4b8649`
//! 与 `0x4b867f` 是两个互斥调用点，每个矩形触发一次 `0x3ee190`，r8 指向四个 i32。
//! 〔逐位〕首次整幅编码 (0, !m)，后续在闭区间与画布的交集写入 alpha，见
//! `tools/obstacle_drawer_oracle.py`。`tools/obstacle_lifetime_oracle.py` 跑至返回，
//! 记录 Godot 边界的调用与句柄。引擎内部上传和最终屏幕像素需另行验证。

//! # 地址约定
//!
//! `x86` 是 **ELF 虚地址**（Ghidra/REA = 本值 + `0x100000`）；`arm64` 只用于定名。

/// 一个源级函数在两侧的落点。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    /// arm64 2.0.60 的源级真名。
    pub name: &'static str,
    /// arm64 2.0.60 地址。
    pub arm64: u32,
    /// arm64 字节数。
    pub arm64_len: u32,
    /// x86-64 目标的 ELF 虚地址。
    pub x86: u32,
    /// x86 字节数。
    pub x86_len: u32,
    /// 判据。
    pub how: &'static str,
}

/// 本模块在两侧的 2 条落点：`update`（本模块的方法）与 `GraphwarPlane::init`
/// （**另一个模块的方法体里带着本文件的 Location**）。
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

/// `src/obstacle_drawer.rs` 的全部 `panic::Location`：**7 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
/// 前 6 条在 `update`（`0x3ee190`）里，最后 1 条在 `GraphwarPlane::init`（`0x4b7380`）里。
pub const LOCATIONS: [(u32, u32, u32, u32); 7] = [
    (37, 97, 0x0095_4ea0, 0x004b_7380),
    (51, 49, 0x0095_4e10, 0x003e_e190),
    (62, 133, 0x0095_4e28, 0x003e_e190),
    (92, 49, 0x0095_4e40, 0x003e_e190),
    (113, 54, 0x0095_4e58, 0x003e_e190),
    (120, 66, 0x0095_4e88, 0x003e_e190),
    (128, 136, 0x0095_4e70, 0x003e_e190),
];

/// 上屏流水线的每一步：`(字面量, vaddr, 长度, 在哪被用)`。
///
/// 全部是 **vaddr**；`.rodata` 在本版 `.so` 里 `vaddr == 文件偏移`，可直接按偏移读。
pub const LITERALS: [(&str, u32, usize, &str); 7] = [
    ("Sprite2D", 0x0019_fb58, 8, "x86 0x4eed3f/0x4eedf9/0x4eeed9 的 cast 目标"),
    ("ImageTexture", 0x001b_fc03, 12, "x86 0x4ee44f/0x4ee91a/0x4eeacc/0x4eec1b 的 cast 目标"),
    ("create_from_image", 0x001b_fc0f, 17, "x86 0x4ee92f/0x4ee9dc/0x4eec22/0x4eecb3 的方法名"),
    ("update", 0x001b_fc20, 6, "x86 0x4ee464/0x4ee519/0x4eead3 的方法名"),
    ("set_texture", 0x001b_fc8c, 11, "x86 0x4eed54/0x4eee0b/0x4eeee0 的方法名"),
    ("upcast_ref", 0x001b_fc97, 10, "x86 0x4ee1df/0x4ee1f6/0x4ee3ec/0x4eece6/0x4eef0c"),
    ("clone", 0x001b_fe73, 5, "x86 0x4ee5cd/0x4ee5e7"),
];

/// 同一次 update 的首次 / 已初始化分支各有一个建图指令。
pub const IMAGE_CREATION_SITES: [u32; 2] = [0x3ee845, 0x3ee3ca];

/// 障碍数据来自 `GraphwarObstacleManager` 的 `Mutex<GraphwarObstacleData>`
/// （arm64 的 `MutexGuard<GraphwarObstacleData>` / `PoisonError<MutexGuard<…>>` drop glue 在
/// `update` 体内，`0x42368c` / `0x4236d4`）。
pub const OBSTACLE_DATA_GUARDED_BY_MUTEX: bool = true;

/// 本模块用的 Godot 侧被调者（arm64 穷举，去重后按首次出现排序）。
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

/// 按名字查一条 [`FUNCTIONS`]。
pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

/// 按字面量查一条 [`LITERALS`]。
pub fn literal(text: &str) -> Option<(&'static str, u32, usize, &'static str)> {
    LITERALS.iter().copied().find(|(t, _, _, _)| *t == text)
}

/// x86 与 arm64 的字节数比值（同源闸 `0.61–1.19`）。
pub fn size_ratio(f: &Func) -> f64 {
    f.x86_len as f64 / f.arm64_len as f64
}

// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与 LA8 局部更新（Wave 4 Slice 2）
// ---------------------------------------------------------------------------

/// `Format::LA8` 的枚举值（Godot 4 中 `L8=0, LA8=1`）。
pub const IMAGE_FORMAT_LA8: i64 = 1;

/// 障碍像素的亮度分量：`0`（黑）。
pub const OBSTACLE_LUMA: u8 = 0;

/// 空像素的亮度分量：同样为 `0`。
pub const EMPTY_LUMA: u8 = 0;

/// 掩膜字节 → alpha（`!m`）：障碍字节 0 映射为不透明 255，空字节 255 映射为全透明 0。
#[inline]
pub fn alpha_of(mask_byte: u8) -> u8 {
    !mask_byte
}

/// `Sprite2D.position = size * 0.5`。
pub const SPRITE_POSITION_FACTOR: f32 = 0.5;

/// `Sprite2D.scale` 除数：`size.x / 1000.0`。
pub const SCALE_DIVISOR: f32 = 1000.0;

/// `LA8` 单像素字节数（亮度 1 字节 + 透明度 1 字节）。
pub const BYTES_PER_PIXEL: usize = 2;

/// 整张 `1000 x 600` `LA8` 图像总字节数（1,200,000 字节）。
pub const IMAGE_BYTES: usize =
    crate::plane::CANVAS_W as usize * crate::plane::CANVAS_H as usize * BYTES_PER_PIXEL;

/// 将整张障碍掩膜编码为 `LA8` 像素缓冲：每像素 `(L=0, A=!m)`。
pub fn fill_pixels(mask: &[u8], out: &mut Vec<u8>) {
    out.clear();
    out.reserve(mask.len() * BYTES_PER_PIXEL);
    for &m in mask {
        out.push(OBSTACLE_LUMA);
        out.push(alpha_of(m));
    }
}

/// Linux `0x3eefb0..0x3ef086`。闭区间先与画布求交，超出部分跳过。
/// `0x3ef016` 只寻址 2*i+1 的 alpha，保留亮度和矩形外的旧值。
pub fn update_alpha(
    mask: &[u8],
    pixels: &mut [u8],
    rect: crate::graphwar_plane::PixelRect,
) -> usize {
    let w = crate::plane::CANVAS_W as i32;
    let h = crate::plane::CANVAS_H as i32;
    let x0 = rect.min_x.max(0);
    let x1 = rect.max_x.min(w - 1);
    let mut count = 0;
    for y in rect.min_y.max(0)..=rect.max_y.min(h - 1) {
        for x in x0..=x1 {
            let i = (y * w + x) as usize;
            pixels[2 * i + 1] = alpha_of(mask[i]);
            count += 1;
        }
    }
    count
}

/// 按平面尺寸与左右镜像开关计算 `Sprite2D` 的 `(position, scale)`。
///
/// * `position = (size.x * 0.5, size.y * 0.5)`
/// * `k = size.x / 1000.0`
/// * `scale = (if flip_x { -k } else { k }, -k)`
pub fn sprite_transform(size: (f32, f32), flip_x: bool) -> ((f32, f32), (f32, f32)) {
    let k = size.0 / SCALE_DIVISOR;
    let position = (
        size.0 * SPRITE_POSITION_FACTOR,
        size.1 * SPRITE_POSITION_FACTOR,
    );
    let scale = (if flip_x { -k } else { k }, -k);
    (position, scale)
}

/// `ObstacleDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
pub trait ObstacleDrawerHost {
    /// 首次更新：由整张 `LA8` 像素构建 `Image` / `ImageTexture` / `Sprite2D`，直接挂载到棋盘。变换从下一次更新开始。
    fn create_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
    );
    /// 后续增量更新：仅更新 `Sprite2D` 变换并将修改后的 `LA8` 像素经 `ImageTexture::update` 上传。
    fn update_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
        position: (f32, f32),
        scale: (f32, f32),
    );
}

/// 原版 `ObstacleDrawer` 的活体纯 Rust 内核（普通字段结构体，非 `GodotClass`）。
///
/// 首次调用 `update_rect` 时整幅构造 `1000 x 600` `LA8` 缓冲并建 `ImageTexture`/`Sprite2D`；
/// 后续先同步 `Sprite2D` 变换，再改写矩形与画布交集内的 alpha 并上传纹理。
#[derive(Clone, Debug, Default)]
pub struct ObstacleDrawerCore {
    initialized: bool,
    pixels: Vec<u8>,
    last_position: (f32, f32),
    last_scale: (f32, f32),
}

impl ObstacleDrawerCore {
    /// 构造未初始化的 `ObstacleDrawerCore`。
    pub fn new() -> Self {
        Self::default()
    }

    /// 是否已完成首次纹理与 `Sprite2D` 初始化。
    pub fn is_initialized(&self) -> bool {
        self.initialized
    }

    /// 当前 CPU 侧 `LA8` 像素缓冲（初始化后长度恒为 `1_200_000`）。
    pub fn pixels(&self) -> &[u8] {
        &self.pixels
    }

    /// 最近一次同步给 `Sprite2D` 的 `(position, scale)`。
    pub fn last_transform(&self) -> ((f32, f32), (f32, f32)) {
        (self.last_position, self.last_scale)
    }

    /// 读取指定画布像素的 alpha 通道值（越界或未初始化返回 `None`）。
    pub fn pixel_alpha(&self, px: u32, py: u32) -> Option<u8> {
        if !self.initialized || px >= crate::plane::CANVAS_W || py >= crate::plane::CANVAS_H {
            return None;
        }
        let idx = (py as usize * crate::plane::CANVAS_W as usize + px as usize) * BYTES_PER_PIXEL
            + 1;
        self.pixels.get(idx).copied()
    }

    /// 执行一次原版 `ObstacleDrawer::update`：首次全量构建，后续按 `rect` 局部刷新 alpha 并上传。
    ///
    /// 返回本次改写的像素个数。
    pub fn update_rect(
        &mut self,
        size: (f32, f32),
        mask: &[u8],
        rect: crate::graphwar_plane::PixelRect,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            self.last_position = (0.0, 0.0);
            self.last_scale = (1.0, 1.0);
            fill_pixels(mask, &mut self.pixels);
            self.initialized = true;
            host.create_texture_and_sprite(
                crate::plane::CANVAS_W,
                crate::plane::CANVAS_H,
                IMAGE_FORMAT_LA8,
                &self.pixels,
            );
            return mask.len();
        }
        let updated = update_alpha(mask, &mut self.pixels, rect);
        self.upload(size, flip_x, host);
        updated
    }

    fn upload(&mut self, size: (f32, f32), flip_x: bool, host: &mut dyn ObstacleDrawerHost) {
        let (position, scale) = sprite_transform(size, flip_x);
        self.last_position = position;
        self.last_scale = scale;
        host.update_texture_and_sprite(
            crate::plane::CANVAS_W,
            crate::plane::CANVAS_H,
            IMAGE_FORMAT_LA8,
            &self.pixels,
            position,
            scale,
        );
    }

    /// 直接从活体 `GraphwarObstacleManager` 读取掩膜并按脏矩形刷新纹理。
    pub fn update_from_table(
        &mut self,
        size: (f32, f32),
        table: &crate::graphwar_obstacle_manager::GraphwarObstacleManager,
        rect: crate::graphwar_plane::PixelRect,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            return self.update_rect(size, &table.get_image(), rect, flip_x, host);
        }
        let updated = update_alpha(&table.data.lock().unwrap().cells, &mut self.pixels, rect);
        self.upload(size, flip_x, host);
        updated
    }
}


// ===========================================================================
// GraphwarPlane 内嵌绘制状态，Godot 资源与节点的边界见 docs/16-client.md §92。
// ===========================================================================
#[cfg(feature = "gdext-bindings")]
mod live {
//! Linux 0x4b7380 和 Android 0x4bd73c 把四个字段放在 GraphwarPlane 的起始处。
//! 两个 Option 起初为空，PackedByteArray 和 1000 × 600 的 LA8 图像在 init 中创建。
//! 原版创建与复用的调用次序见 tools/obstacle_lifetime_oracle.py。

use godot::classes::image::Format;
use godot::classes::{Control, Image, ImageTexture, Sprite2D};
use godot::prelude::*;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane::PixelRect;
use crate::obstacle_drawer::{self as od, sprite_transform};
use crate::plane::{CANVAS_H, CANVAS_W};
#[cfg(test)]
use crate::plane::EMPTY;
#[cfg(test)]
use crate::obstacle_drawer::{
    alpha_of, fill_pixels, BYTES_PER_PIXEL, EMPTY_LUMA, IMAGE_BYTES, IMAGE_FORMAT_LA8, OBSTACLE_LUMA,
};

pub const IMAGE_FORMAT: Format = Format::LA8;

pub struct ObstacleDrawer {
    pub(crate) texture: Option<Gd<ImageTexture>>,
    pub(crate) sprite: Option<Gd<Sprite2D>>,
    pub(crate) pixels: PackedByteArray,
    pub(crate) image: Gd<Image>,
}

impl ObstacleDrawer {
    #[allow(deprecated)] // Image::create is the call in the 2.0.60 export.
    pub(crate) fn new() -> Self {
        let pixels = PackedByteArray::new();
        let image = Image::create(CANVAS_W as i32, CANVAS_H as i32, false, IMAGE_FORMAT)
            .expect("ObstacleDrawer: create initial LA8 image");
        Self { texture: None, sprite: None, pixels, image }
    }

    /// Linux 0x3ee190。首轮构造整图、贴图、精灵。其后仅更新矩形内的
    /// alpha，再以新的临时 Image 上传到已有贴图。保留首次上传的 image 字段。
    pub(crate) fn update(
        &mut self,
        plane: &mut Gd<Control>,
        manager: &GraphwarObstacleManager,
        rect: PixelRect,
        flip_x: bool,
    ) -> bool {
        if self.texture.is_some() {
            if let Some(sprite) = self.sprite.as_mut() {
                let size = plane.get_size();
                let (position, _) = sprite_transform((size.x, size.y), flip_x);
                sprite.set_position(Vector2::new(position.0, position.1));
                let size = plane.get_size();
                let (_, scale) = sprite_transform((size.x, size.y), flip_x);
                sprite.set_scale(Vector2::new(scale.0, scale.1));
            }
            let mask = manager.data.lock().expect("obstacle data mutex poisoned");
            od::update_alpha(&mask.cells, self.pixels.as_mut_slice(), rect);
        } else {
            // macOS 0xb286c / 0xd1464。拍下掩膜并解锁之后才修改 Godot 字节数组。
            let mask = manager.get_image();
            self.pixels.resize(mask.len() * od::BYTES_PER_PIXEL);
            for (pixel, cell) in self.pixels.as_mut_slice().chunks_exact_mut(2).zip(mask) {
                pixel.copy_from_slice(&[od::OBSTACLE_LUMA, od::alpha_of(cell)]);
            }
        }
        let Some(image) = Image::create_from_data(
            CANVAS_W as i32, CANVAS_H as i32, false, IMAGE_FORMAT, &self.pixels,
        ) else {
            godot_error!("ObstacleDrawer::update Image::create_from_data 返回空");
            return false;
        };
        if let Some(texture) = self.texture.as_mut() {
            texture.update(&image);
        } else {
            self.image = image;
            self.texture = ImageTexture::create_from_image(&self.image);
            let Some(texture) = self.texture.as_ref() else {
                return false;
            };
            let mut sprite = Sprite2D::new_alloc();
            sprite.set_texture(texture);
            plane.add_child(&sprite);
            self.sprite = Some(sprite);
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 掩膜字节 → 像素：障碍不透明、空全透明（`0x422cd0` 的 `mvn`）。
    #[test]
    fn mask_byte_maps_to_luma_and_alpha() {
        assert_eq!(alpha_of(0x00), 255, "障碍：不透明");
        assert_eq!(alpha_of(EMPTY), 0, "空：全透明");
        assert_eq!(OBSTACLE_LUMA, 0);
        assert_eq!(EMPTY_LUMA, 0);

        let mut out = Vec::new();
        fill_pixels(&[0x00, EMPTY, 0x80], &mut out);
        assert_eq!(out, vec![0, 255, 0, 0, 0, 127], "每个掩膜字节 = (L=0, A=!m)");
        assert_eq!(out.len(), 3 * BYTES_PER_PIXEL);
    }

    /// 整张图的字节数 = 1000×600×2（原版 `create_from_data` 的实参，逐位）。
    #[test]
    fn image_bytes_match_the_1000x600_la8_immediates() {
        assert_eq!(CANVAS_W, 1000, "0x3e8");
        assert_eq!(CANVAS_H, 600, "0x258");
        assert_eq!(IMAGE_FORMAT_LA8, 1, "Format::LA8 = 1");
        assert_eq!(IMAGE_BYTES, 1_200_000);

        let mask = crate::plane::empty_mask();
        assert_eq!(mask.len(), CANVAS_W as usize * CANVAS_H as usize);
        assert!(mask.iter().all(|&b| b == EMPTY), "空掩膜全是 0xFF");

        let mut out = Vec::new();
        fill_pixels(&mask, &mut out);
        assert_eq!(out.len(), IMAGE_BYTES, "空掩膜也产出整张图（全透明）");
        assert!(out.chunks(2).all(|px| px == [0, 0]), "全透明像素");
    }

    /// Sprite2D 的摆法：`position = size*0.5`、`scale = (±size.x/1000, -size.x/1000)`。
    #[test]
    fn sprite_transform_matches_the_immediates() {
        let ((px, py), (sx, sy)) = sprite_transform((500.0, 300.0), false);
        assert_eq!((px, py), (250.0, 150.0), "0x42261c / 0x42262c 的 ×0.5");
        assert_eq!((sx, sy), (0.5, -0.5), "k = 500/1000、y 永远取负");

        let ((px2, py2), (sx2, sy2)) = sprite_transform((1000.0, 600.0), true);
        assert_eq!((px2, py2), (500.0, 300.0));
        assert_eq!((sx2, sy2), (-1.0, -1.0), "flip_x ⇒ scale.x 取负（0x422678 的 fcsel）");
    }

    #[test]
    fn image_creation_sites_are_the_two_alternatives_in_update() {
        assert_eq!(od::IMAGE_CREATION_SITES, [0x3ee845, 0x3ee3ca]);
        // 纯逻辑里 `update` 的 x86 地址就是它唯一的方法符号（`0x3ee190`）。
        assert_eq!(od::func("update").map(|f| f.x86), Some(0x003e_e190));
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use live::*;
