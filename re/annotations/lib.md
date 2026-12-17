# Reverse-Engineering Annotations: `src/lib.rs`

- **Baseline source**: `master @ 670cee9f` (`src/lib.rs`)
- **Current location**: `src/lib.rs`
- **Migrated comment lines**: 77 full-line comments (46 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L9`

```rust
//! Graphwar II —— 从 `libgraphwarrust.so` 静态逆向复原的实现。
//!
//! 本 crate 只放**已被二进制证据支持**的东西。凡未验证的模块一律留空并标注 TODO，
//! 不用"猜一个能跑的实现"来充数。
//!
//! 证据与验证方法见 `docs/06-verification.md`；算法细节见 `docs/`。
//!
//! 目标二进制：`libgraphwarrust.so`（GDExtension, Rust, stripped, x86-64）。
//! 地址约定：Ghidra/REA 地址 = 文件地址 + `0x100000`。
```

## Item & Inline Reverse-Engineering Comments

### `L13`

```rust
/// 旧版工具以独立整数表示判别值。原版的枚举本体是 `FunctionToken`。
```

### `L16`

```rust
/// 保留 crate 根的短名。实际类型和片段构造函数均归属原版 function_token 模块。
```

### `L19–L21`

```rust
// ---------------------------------------------------------------------------
// 调参常量：全部直接读自 `.rodata`，地址见图注。改动前先读 docs/04-path-sampling.md。
// ---------------------------------------------------------------------------
```

### `L23` — const MAX_ABS_X: f64 = 25.0

```rust
/// 棋盘 X 半宽，`0x19fbc8`。点入列前硬检查 `|x| <= 25`。
```

### `L26` — const MAX_ABS_Y: f64 = 15.0

```rust
/// 棋盘 Y 半高，`0x19fd40`。
```

### `L29–L33` — const SERVER_STEP: f64 = 0.01

```rust
/// 服务器使用的弦长（步长），`0x3f847ae147ae147b` = **0.01**。
///
/// 这是 `AGENTS.md` 的 "Hard facts (do not re-derive)" 表里的一条。
/// **不要用 0.5** —— 那会让停点产生约 ±0.25 的离散化误差，
/// 看起来"大致对"但永远差一截（`docs/89` §3）。
```

### `L36` — const LENGTH_TOL: f64 = 0.001

```rust
/// 弦长收敛容差，`0x19fc78`。判据是 `|L - step| < 0.001`。
```

### `L39` — const TOTAL_LEN: f64 = 200.0

```rust
/// 点数预算基数，`0x19f8c0`：`n = (200.0 / step) as i32`（Rust 饱和转换）。
```

### `L42` — const MAX_BISECT_STEPS: u32 = 100

```rust
/// 每个点最多二分多少次。
```

### `L45` — const STEP_DEFAULT: f64 = 0.01

```rust
/// 服务端固定使用的步长，`0x3f847ae147ae147b`（= 0.01）。
```

### `L48` — const PI: f64 = std::f64::consts::PI

```rust
/// π 的别名 `n` 的值。
```

### `L51` — const E: f64 = std::f64::consts::E

```rust
/// 常量记号 `e`。
```

### `L54–L70`

```rust
// ---------------------------------------------------------------------------
// 模块状态
// ---------------------------------------------------------------------------
//
// 文件 ↔ 原版模块的完整对照表在 docs/02-module-map.md §17（**别在这里另抄一份**，
// 抄两份必然过期）。这里只留一句口径：
//
//     文件名 = 原版模块名；指不到原版模块的，全部在 src/_scaffold/（我方自造）。
//
// 核心算法入口（均与真二进制逐位对拍）：
//
//     math_function::MathFunction::new      文本 -> 前缀 token   @0x4ed670  docs/03-function-language.md
//     math_function::eval                   前缀 token -> f64    @0x4eb9d0  docs/03-function-language.md
//     GraphwarShotCalculator::calculate_function   点序列采样           @0x3c2530  docs/04-path-sampling.md
//     GraphwarShotCalculator::calculate_function_offset_str   修正后缀  @0x3c5f70  docs/05-shot-pipeline.md
//
// MathFunction::remove_offset @0x4eb830 移除偏移。AI 常量折叠在 simplify_recursive @0x4ebbe0。
```

### `L72` — mod math_function

```rust
// ---- 复原层：每个文件都必须能指到原版模块（docs/02-module-map.md §17）----
```

### `L76` — mod entity_drawer

```rust
/// 原版 `entity_drawer.rs` 的图元级复原（`EntityDrawer::draw` = vaddr `0x4b2890`）。
```

### `L79–L84` — mod graphwar_event

```rust
/// 原版 `graphwar_event_handler.rs`：事件名 → **判别值**的分派层
/// （`0x3d3630` `process_events` / `0x3d38f0` `subscribe_to_event` 的 `panic::Location`
/// 就落在这个文件上 —— `fixtures/boundary_audit.tsv`；2026-11-26 T30 从 `events.rs` 切出）。
/// 事件类型与线格式（`graphwar_event.rs`，原版模块）。T107 落 `make_new_connection_request_event`
/// 与 `serialize`/`deserialize` 的固有方法；13 条 `<impl Serialize/Deserialize>` 是 `#[derive]` 展开体
/// ⇒ 按 `na:other/serde-derive` 记账（`docs/06-verification.md` (6-155)）。
```

### `L87–L90` — mod graphwar_remote_event_handler

```rust
/// 原版 `graphwar_remote_event_handler.rs`：远端事件处理器
/// （`0x3dee00` `handle_client_remote_event` / `0x3e5910` `is_leader` 的 `panic::Location`
/// 落在这个文件上 —— `fixtures/boundary_audit.tsv`）。
/// 0x3e2830 的下行 41 臂与 0x3dee00 的上行 25 臂共用类型化事件。
```

### `L95–L96` — mod graphwar_server_connection_handler

```rust
/// 原版 `graphwar_server_connection_handler.rs`：服务端每连接处理器
/// （台账 6 条 mismatch 的 `panic::Location` 主文件全是它；2026-11-26 T30 从 `server.rs` 切出）。
```

### `L117–L120` — mod graphwar_function_manager

```rust
// 这两个模块的**字段布局**是 2026-11-08 任务 22 解出来的（32 B / 4 字段、80 B / 5 字段，
// 三向交叉验证：arm64 2.0.60 / x86 Linux 2.0.60 / Windows 2.0.60 DLL）。
// 任务书当时把 `src/lib.rs` 列为禁区，所以先用 `#[path]` 临时挂在 `_scaffold::root_wiring` 下；
// 现在挂回 crate 根（`docs/16` §46；原第 46.8 节那次迁移的逐轮记录已删，历史见 git log，两个文件一行没改）。
```

### `L158–L159` — mod graphwar_plane_pos_manager

```rust
/// 位置表管理器 `graphwar_plane_pos_manager.rs`（24 B 布局 + `PosInfo` 事件的两个方向）。
/// 第八轮解出（`docs/16-client.md` §44）；逐字段证据见文件头。
```

### `L174` — mod graphwar_replay_player

```rust
// 回放播放器（docs/133）：gzip + JSONL 读取、按 tick 还原局面、播放时钟。
```

### `L176–L177` — mod graphwar_play_screen_control

```rust
/// 对局界面控制器 `graphwar_play_screen_control.rs`（10 个可归属函数）。
/// 逐函数规格见 `docs/14-turn.md` §9；本模块只放**已被反汇编证据支持**的部分。
```

### `L179–L181` — mod graphwar_ban_list

```rust
/// 封禁表 `graphwar_ban_list.rs`（96 B = 两个 48 B 的 `HashMap`；原版模块，**此前不在
/// `docs/coverage-matrix.tsv` / 78 模块表里** —— 它体内一条 `panic::Location` 都没有）。
/// T109 落码：`new`(arm64 `0x4086a0`) / `is_connection_banned`(`0x408460`)，见 `docs/06-verification.md` (6-153)。
```

### `L183–L184` — mod graphwar_version

```rust
/// 版本串 `graphwar_version.rs`（原版模块，同样**此前不在任何模块清单里**）。
/// T109 落码：`graphwar_version_get_full_version`(arm64 `0x3913e4`) = `"2.0.60"`。
```

### `L186` — mod graphwar_id_maker

```rust
/// 全局唯一 ID 发生器 `graphwar_id_maker.rs`：函数内静态 `CURRENT_ID`（初值 1，`lock xadd`）。
```

### `L188` — mod time_probe

```rust
/// 作用域计时探针 `time_probe.rs`：`Drop` 时 `always_print || dt > 0.005` 才打印。
```

### `L191–L193` — mod _scaffold

```rust
// ---- 我方自造：桥接层 / 工具层 / 装配层（原版没有对应物）----
/// ⚠ **不是原版的东西**：GDExtension / C ABI 外壳、报文装配、对拍工具、随机源选择。
/// 目录里有 `README.md` 逐条说明来源；索引见 `docs/02-module-map.md` §17.3。
```
