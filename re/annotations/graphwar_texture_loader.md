# Reverse-Engineering Annotations: `src/graphwar_texture_loader.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_texture_loader.rs`)
- **Current location**: `src/graphwar_texture_loader.rs`
- **Migrated comment lines**: 83 full-line comments (47 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L27`

```rust
//! 贴图加载器。Linux 0x4c9190 和 Android 0x40c2f4 在构造时发出相同的
//! 119 次 load。12 张 HashMap 持有 113 个结果，另 6 个直接保存。
//! `tools/resource_oracle.py` 在两个原版上以不同种子执行插入和扩容，
//! 按实际返回对象的桶读出 `fixtures/resource_truth.jsonl`（逐位，限载入
//! 路径、键和返回句柄的归属，Godot load 使用替身）。
//!
//! | 偏移 | 键或直接字段 | 条数 |
//! |---|---|---|
//! | +0x000 / +0x030 / +0x060 / +0x090 | AxisMode / FunctionMode / TurnMode / TimeMode | 4 / 2 / 2 / 6 |
//! | +0x0c0 / +0x0f0 / +0x120 | ViewFunctionMode / bool 显名 / bool 静音 | 2 / 2 / 2 |
//! | +0x150 / +0x180 / +0x1b0 | String 外观名 | 23 / 17 / 28 |
//! | +0x1e0 / +0x210 | u32 段位 / ChatTextures | 22 / 3 |
//! | +0x240 至 +0x290 | 播放、暂停、锁定、解锁、空段位、平局 | 各 1 |
//!
//! 键类型另见 macOS 双架构 RawTable 符号（观测）。上述偏移属于发行版，
//! 无资产构建需要允许空槽。双斜杠空段位与帽子表 no_hat 在 Godot 4.7.2
//! 命中同一资源，分别持有引用。原版失败路径未在缺资源环境运行。
//!
//! 〔观测〕Android `GraphwarRootNode::init` 的 0x39a328 调 `new`，
//! 0x39a338 将 0x2a0 字节的加载器放在共享分配的 +0x18，0x39a44c
//! 将该分配指针写到根节点 +0x16a0。外观桶步长 0x28，24 字节的 String
//! 后跟 16 字节句柄，控制字节在桶外。见 0x40c0f4、0x40c198..0x40c1a4。
//!
//! Windows COFF 保留构造及 17 个查询方法。调用边界由
//! `tools/windows_resource_check.py` 在真实表上核对。
//! Android 三个查询方法均为 296 字节，依次为 0x40c1cc、0x40c0a4、
//! 0x40bf7c。命中时克隆句柄，缺名返回 None（观测，克隆为替身）。
```

## Item & Inline Reverse-Engineering Comments

### `L35` — struct TextureEntry

```rust
/// 一条贴图登记：名字（HashMap 的键）与资源路径。
```

### `L42` — enum TextureKind

```rust
/// 三张表的分工。
```

### `L45` — `enum TextureKind`

```rust
/// `+0x150`
```

### `L47` — `enum TextureKind`

```rust
/// `+0x180`
```

### `L49` — `enum TextureKind`

```rust
/// `+0x1b0`
```

### `L53` — const SKIN_MAP_OFFSET: usize = 0x150

```rust
/// 外观三表的偏移（逐位）。
```

### `L58` — const GETTER_SIZE: usize = 296

```rust
/// `get_*_texture` 的字节数（三个都是 296）。
```

### `L61` — const NEW_SIZE: usize = 21212

```rust
/// `new` 的字节数（arm64）。
```

### `L64` — const SKINS: [&str; 23] = [

```rust
/// 皮肤（23）。
```

### `L71` — const FACES: [&str; 17] = [

```rust
/// 脸（17）。
```

### `L78–L79` — const HATS: [&str; 28] = [

```rust
/// 帽子（28 个互不相同的名字。空段位另用带双斜线的路径，见
/// [`NO_HAT_TYPO_PATH`]）。
```

### `L87` — const RANKS: [&str; 22] = [

```rust
/// 段位纹理，用数字键 0 至 21 查找。
```

### `L94` — const UI_ICONS: [&str; 28] = [

```rust
/// UI 图标（28）。
```

### `L103` — fn path_of(kind: TextureKind, name: &str) -> String

```rust
/// 名字 → 路径（`res://<dir>/<name>.svg`）。
```

### `L113` — const NO_HAT_TYPO_PATH: &str = "res://hats//no_hat.svg"

```rust
/// 原版 `.rodata` 里确实出现过的**第二条** `no_hat` 路径（双斜杠笔误）。
```

### `L116` — enum ChatTextures

```rust
/// 两个 macOS 架构的 HashMap 单态名都指向本模块。变体拼写为推断。
```

### `L130–L132` — struct GraphwarTextureLoader<T = String>

```rust
/// Linux 0x4c9190 / Android 0x40c2f4。按返回对象中的顺序排列。
/// 泛型用于让离线路径和引擎句柄共用一次建表逻辑。六个直接字段的
/// Option 允许本仓库无资产检查，原版直接存各 16 字节的 Gd。
```

### `L156` — fn new() -> Self
- Scope: `impl GraphwarTextureLoader`

```rust
/// 离线保留传给 load 的原始路径。
```

### `L212` — fn get_skin_texture(&self, name: &str) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// Android 0x40c1cc，Windows 0x180178950。
```

### `L217` — fn get_face_texture(&self, name: &str) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// Android 0x40c0a4，Windows 0x1801786f0。
```

### `L222` — fn get_hat_texture(&self, name: &str) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// Android 0x40bf7c，Windows 0x1801784b0。
```

### `L227` — fn get_rank_texture(&self, rank: u32) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// Windows 0x180178850。rank 是值，以下七个模式或开关键传地址。
```

### `L260` — fn get_chat_texture(&self, state: ChatTextures) -> T
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// Windows 0x180178610。键按值传递，缺键在 0x1801786e5 进入 unwrap_failed。
```

### `L265` — fn get_play_option_texture(&self) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// 以下直接字段在发行版无空值分支。这里保留无素材构建的 None。
```

### `L286` — fn ui_by_name(&self, name: &str) -> Option<T>
- Scope: `impl <T: Clone> GraphwarTextureLoader<T>`

```rust
/// 按原版 UI 图标名解析已加载的槽，供房间适配层使用。
```

### `L323` — fn len(&self) -> usize
- Scope: `impl <T> GraphwarTextureLoader<T>`

```rust
/// 保留外观三表计数的现有接口。
```

### `L332` — fn loaded_count(&self) -> usize
- Scope: `impl <T> GraphwarTextureLoader<T>`

```rust
/// 每个持有位置计一次。两条 no_hat 各占一处。
```

### `L341–L343`

```rust
// ---------------------------------------------------------------------------
// UI 图标名称映射（纯逻辑，供 GodotTextureLoader 与单测共用）
// ---------------------------------------------------------------------------
```

### `L345` — const EMPTY_SET_ICON: &str = "empty_set"

```rust
/// `empty_set` 图标键（平局结算框 `add_tie_icon` 使用）。
```

### `L348` — fn mute_button_icon_name(muted: bool) -> &'static str

```rust
/// 静音按钮图标键（观测：`muted=true` -> `mute.svg`，`muted=false` -> `unmute.svg`）。
```

### `L353` — fn names_button_icon_name(show_names: bool) -> &'static str

```rust
/// 名字显示按钮图标键（观测：`show_names=true` -> `view_names.svg`，`false` -> `hide_names.svg`）。
```

### `L358` — fn view_functions_button_icon_name(view_all: bool) -> &'static str

```rust
/// 函数历史按钮图标键（观测：`view_all=true` -> `view_all_functions.svg`，`false` -> `view_recent_functions.svg`）。
```

### `L367` — fn play_pause_icon_name(paused: bool) -> &'static str

```rust
/// 回放播放/暂停按钮图标键（观测：`paused=true` -> `play_option.svg`，`false` -> `pause_option.svg`）。
```

### `L372` — fn lock_button_icon_name(locked: bool) -> &'static str

```rust
/// 房间锁按钮图标键（观测：`locked=true` -> `lock.svg`，`false` -> `unlock.svg`）。
```

### `L377` — fn chat_button_icon_name(state: u8) -> Option<&'static str>

```rust
/// 聊天按钮三态图标键（观测：`0=no_chat`、`1=view_chat`、`2=no_chat_new_chat`）。
```

### `L387` — fn axis_mode_icon_name(mode: u8) -> Option<&'static str>

```rust
/// 坐标轴模式图标键（观测：`0..=3` -> `axis_option_0..3`）。
```

### `L398` — fn function_mode_icon_name(mode: u8) -> Option<&'static str>

```rust
/// 函数模式图标键（观测：`0=fx_option`、`1=dx_dy_option`）。
```

### `L407` — fn turn_mode_icon_name(mode: u8) -> Option<&'static str>

```rust
/// 回合模式图标键（观测：`0=turns_sequential`、`1=turns_simultaneous`）。
```

### `L416` — fn time_mode_icon_name(mode: u8) -> Option<&'static str>

```rust
/// 回合时长图标键（观测：`0..=5` -> `turn_30s..turn_inf`）。
```

### `L429` — fn ui_icon_path(name: &str) -> String

```rust
/// UI 图标资源路径（`res://<name>.svg`）。
```

### `L434` — fn rank_icon_path(name: &str) -> String

```rust
/// 段位图标资源路径（`res://ranks/<name>.svg`）。
```

### `L439–L441` — mod godot_loader

```rust
// ---------------------------------------------------------------------------
// 真 Godot 贴图加载器（`#[cfg(feature = "gdext-bindings")]`）
// ---------------------------------------------------------------------------
```

### `L453` — const DEFAULT_ASSETS_ROOT: &str = "res://assets"
- Scope: `mod godot_loader`

```rust
/// 默认本地解包资产根目录（`.ctex`/`.png`/`.webp`/`.svg`）。
```

### `L456–L459` — fn load_texture_resource(assets_root: &str, res_path: &str) -> Option<Gd<Texture2D>>
- Scope: `mod godot_loader`

```rust
/// 按原版路径优先检查 `FileAccess::file_exists(res_path)` + `ResourceLoader::exists(res_path)`，
/// 再回退到 `crate::entity_drawer::asset_candidates(assets_root, res_path)`（同样先检查
/// `FileAccess::file_exists`，避免悬空 `.svg.import` 指向未解包的 `res://assets/*.ctex` 时
/// 刷出引擎红字错误；缺失资产静默返回 `None`，兼容无资产目录的 headless 测试）。
```

### `L488` — struct GodotTextureLoader(GraphwarTextureLoader<Gd<Texture2D>>)
- Scope: `mod godot_loader`

```rust
/// 实机场景使用同一结构，查询返回由调用方持有的引擎引用。
```

### `L517` — fn get_ui_texture(&self, name: &str) -> Option<Gd<Texture2D>>
- Scope: `mod godot_loader > impl GodotTextureLoader`

```rust
/// 为仍按资源路径传参的宿主提供反查，不再维护另一份字符串键表。
```
