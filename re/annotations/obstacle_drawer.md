# Reverse-Engineering Annotations: `src/obstacle_drawer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/obstacle_drawer.rs`)
- **Current location**: `src/obstacle_drawer.rs`
- **Migrated comment lines**: 138 full-line comments (62 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L63`

```rust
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
```

### `L65–L67`

```rust
//! # 地址约定
//!
//! `x86` 是 **ELF 虚地址**（Ghidra/REA = 本值 + `0x100000`）；`arm64` 只用于定名。
```

### `L384–L386`

```rust
//! Linux 0x4b7380 和 Android 0x4bd73c 把四个字段放在 GraphwarPlane 的起始处。
//! 两个 Option 起初为空，PackedByteArray 和 1000 × 600 的 LA8 图像在 init 中创建。
//! 原版创建与复用的调用次序见 tools/obstacle_lifetime_oracle.py。
```

## Item & Inline Reverse-Engineering Comments

### `L69` — struct Func

```rust
/// 一个源级函数在两侧的落点。
```

### `L72` — `struct Func`

```rust
/// arm64 2.0.60 的源级真名。
```

### `L74` — `struct Func`

```rust
/// arm64 2.0.60 地址。
```

### `L76` — `struct Func`

```rust
/// arm64 字节数。
```

### `L78` — `struct Func`

```rust
/// x86-64 目标的 ELF 虚地址。
```

### `L80` — `struct Func`

```rust
/// x86 字节数。
```

### `L82` — `struct Func`

```rust
/// 判据。
```

### `L86–L87` — const FUNCTIONS: [Func; 2] = [

```rust
/// 本模块在两侧的 2 条落点：`update`（本模块的方法）与 `GraphwarPlane::init`
/// （**另一个模块的方法体里带着本文件的 Location**）。
```

### `L107–L110` — const LOCATIONS: [(u32, u32, u32, u32); 7] = [

```rust
/// `src/obstacle_drawer.rs` 的全部 `panic::Location`：**7 个**。
///
/// 字段：`(line, col, Location 结构体地址, 引用它的函数)`。
/// 前 6 条在 `update`（`0x3ee190`）里，最后 1 条在 `GraphwarPlane::init`（`0x4b7380`）里。
```

### `L121–L123` — const LITERALS: [(&str, u32, usize, &str); 7] = [

```rust
/// 上屏流水线的每一步：`(字面量, vaddr, 长度, 在哪被用)`。
///
/// 全部是 **vaddr**；`.rodata` 在本版 `.so` 里 `vaddr == 文件偏移`，可直接按偏移读。
```

### `L134` — const IMAGE_CREATION_SITES: [u32; 2] = [0x3ee845, 0x3ee3ca]

```rust
/// 同一次 update 的首次 / 已初始化分支各有一个建图指令。
```

### `L137–L139` — const OBSTACLE_DATA_GUARDED_BY_MUTEX: bool = true

```rust
/// 障碍数据来自 `GraphwarObstacleManager` 的 `Mutex<GraphwarObstacleData>`
/// （arm64 的 `MutexGuard<GraphwarObstacleData>` / `PoisonError<MutexGuard<…>>` drop glue 在
/// `update` 体内，`0x42368c` / `0x4236d4`）。
```

### `L142` — const CALLED_API: [&str; 12] = [

```rust
/// 本模块用的 Godot 侧被调者（arm64 穷举，去重后按首次出现排序）。
```

### `L158` — fn func(name: &str) -> Option<&'static Func>

```rust
/// 按名字查一条 [`FUNCTIONS`]。
```

### `L163` — fn literal(text: &str) -> Option<(&'static str, u32, usize, &'static str)>

```rust
/// 按字面量查一条 [`LITERALS`]。
```

### `L168` — fn size_ratio(f: &Func) -> f64

```rust
/// x86 与 arm64 的字节数比值（同源闸 `0.61–1.19`）。
```

### `L173–L175`

```rust
// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与 LA8 局部更新（Wave 4 Slice 2）
// ---------------------------------------------------------------------------
```

### `L177` — const IMAGE_FORMAT_LA8: i64 = 1

```rust
/// `Format::LA8` 的枚举值（Godot 4 中 `L8=0, LA8=1`）。
```

### `L180` — const OBSTACLE_LUMA: u8 = 0

```rust
/// 障碍像素的亮度分量：`0`（黑）。
```

### `L183` — const EMPTY_LUMA: u8 = 0

```rust
/// 空像素的亮度分量：同样为 `0`。
```

### `L186` — fn alpha_of(mask_byte: u8) -> u8

```rust
/// 掩膜字节 → alpha（`!m`）：障碍字节 0 映射为不透明 255，空字节 255 映射为全透明 0。
```

### `L192` — const SPRITE_POSITION_FACTOR: f32 = 0.5

```rust
/// `Sprite2D.position = size * 0.5`。
```

### `L195` — const SCALE_DIVISOR: f32 = 1000.0

```rust
/// `Sprite2D.scale` 除数：`size.x / 1000.0`。
```

### `L198` — const BYTES_PER_PIXEL: usize = 2

```rust
/// `LA8` 单像素字节数（亮度 1 字节 + 透明度 1 字节）。
```

### `L201` — const IMAGE_BYTES: usize =

```rust
/// 整张 `1000 x 600` `LA8` 图像总字节数（1,200,000 字节）。
```

### `L205` — fn fill_pixels(mask: &[u8], out: &mut Vec<u8>)

```rust
/// 将整张障碍掩膜编码为 `LA8` 像素缓冲：每像素 `(L=0, A=!m)`。
```

### `L215–L216` — fn update_alpha(

```rust
/// Linux `0x3eefb0..0x3ef086`。闭区间先与画布求交，超出部分跳过。
/// `0x3ef016` 只寻址 2*i+1 的 alpha，保留亮度和矩形外的旧值。
```

### `L237–L241` — fn sprite_transform(size: (f32, f32), flip_x: bool) -> ((f32, f32), (f32, f32))

```rust
/// 按平面尺寸与左右镜像开关计算 `Sprite2D` 的 `(position, scale)`。
///
/// * `position = (size.x * 0.5, size.y * 0.5)`
/// * `k = size.x / 1000.0`
/// * `scale = (if flip_x { -k } else { k }, -k)`
```

### `L252` — trait ObstacleDrawerHost

```rust
/// `ObstacleDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L254` — fn create_texture_and_sprite(
- Scope: `trait ObstacleDrawerHost`

```rust
/// 首次更新：由整张 `LA8` 像素构建 `Image` / `ImageTexture` / `Sprite2D`，直接挂载到棋盘。变换从下一次更新开始。
```

### `L262` — fn update_texture_and_sprite(
- Scope: `trait ObstacleDrawerHost`

```rust
/// 后续增量更新：仅更新 `Sprite2D` 变换并将修改后的 `LA8` 像素经 `ImageTexture::update` 上传。
```

### `L274–L277` — struct ObstacleDrawerCore

```rust
/// 原版 `ObstacleDrawer` 的活体纯 Rust 内核（普通字段结构体，非 `GodotClass`）。
///
/// 首次调用 `update_rect` 时整幅构造 `1000 x 600` `LA8` 缓冲并建 `ImageTexture`/`Sprite2D`；
/// 后续先同步 `Sprite2D` 变换，再改写矩形与画布交集内的 alpha 并上传纹理。
```

### `L287` — fn new() -> Self
- Scope: `impl ObstacleDrawerCore`

```rust
/// 构造未初始化的 `ObstacleDrawerCore`。
```

### `L292` — fn is_initialized(&self) -> bool
- Scope: `impl ObstacleDrawerCore`

```rust
/// 是否已完成首次纹理与 `Sprite2D` 初始化。
```

### `L297` — fn pixels(&self) -> &[u8]
- Scope: `impl ObstacleDrawerCore`

```rust
/// 当前 CPU 侧 `LA8` 像素缓冲（初始化后长度恒为 `1_200_000`）。
```

### `L302` — fn last_transform(&self) -> ((f32, f32), (f32, f32))
- Scope: `impl ObstacleDrawerCore`

```rust
/// 最近一次同步给 `Sprite2D` 的 `(position, scale)`。
```

### `L307` — fn pixel_alpha(&self, px: u32, py: u32) -> Option<u8>
- Scope: `impl ObstacleDrawerCore`

```rust
/// 读取指定画布像素的 alpha 通道值（越界或未初始化返回 `None`）。
```

### `L317–L319` — fn update_rect(
- Scope: `impl ObstacleDrawerCore`

```rust
/// 执行一次原版 `ObstacleDrawer::update`：首次全量构建，后续按 `rect` 局部刷新 alpha 并上传。
///
/// 返回本次改写的像素个数。
```

### `L360` — fn update_from_table(
- Scope: `impl ObstacleDrawerCore`

```rust
/// 直接从活体 `GraphwarObstacleManager` 读取掩膜并按脏矩形刷新纹理。
```

### `L379–L381` — mod live

```rust
// ===========================================================================
// GraphwarPlane 内嵌绘制状态，Godot 资源与节点的边界见 docs/16-client.md §92。
// ===========================================================================
```

### `L412` — inline: `#[allow(deprecated)]`

```rust
// Image::create is the call in the 2.0.60 export.
```

### `L420–L421` — fn update(
- Scope: `mod live > impl ObstacleDrawer`

```rust
/// Linux 0x3ee190。首轮构造整图、贴图、精灵。其后仅更新矩形内的
/// alpha，再以新的临时 Image 上传到已有贴图。保留首次上传的 image 字段。
```

### `L441` — `mod live > impl ObstacleDrawer > fn update(`

```rust
// macOS 0xb286c / 0xd1464。拍下掩膜并解锁之后才修改 Godot 字节数组。
```

### `L475` — fn mask_byte_maps_to_luma_and_alpha()
- Scope: `mod live > mod tests`

```rust
/// 掩膜字节 → 像素：障碍不透明、空全透明（`0x422cd0` 的 `mvn`）。
```

### `L489` — fn image_bytes_match_the_1000x600_la8_immediates()
- Scope: `mod live > mod tests`

```rust
/// 整张图的字节数 = 1000×600×2（原版 `create_from_data` 的实参，逐位）。
```

### `L507` — fn sprite_transform_matches_the_immediates()
- Scope: `mod live > mod tests`

```rust
/// Sprite2D 的摆法：`position = size*0.5`、`scale = (±size.x/1000, -size.x/1000)`。
```

### `L522` — `mod live > mod tests > fn image_creation_sites_are_the_two_alternatives_in_update()`

```rust
// 纯逻辑里 `update` 的 x86 地址就是它唯一的方法符号（`0x3ee190`）。
```
