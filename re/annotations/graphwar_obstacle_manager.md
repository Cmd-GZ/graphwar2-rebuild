# Reverse-Engineering Annotations: `src/graphwar_obstacle_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_obstacle_manager.rs`)
- **Current location**: `src/graphwar_obstacle_manager.rs`
- **Migrated comment lines**: 130 full-line comments (87 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L76`

```rust
//! 原版障碍数据与管理器。Linux 入口、掩膜和事件载荷见 `tools/obstacle_manager_oracle.py`。
//! 旧 `ObstacleTable` 只作为独立验收探针，活体管理器的 80 B 对象同时承载行为和状态。
//!
//! # 一、这个模块里有什么（`观测`，arm64 2.0.60 `.symtab` 原文）
//!
//! | 函数 | arm64 | x86 2.0.60 | `panic::Location` |
//! |---|---|---|---|
//! | `GraphwarObstacleManager::new` | `0x426300` (284) | `0x3f2360` | `src/graphwar_obstacle_manager.rs:208:40` |
//! | `GraphwarObstacleManager::is_obstacle` | `0x425474` (528) | `0x3f15b0` | `:89:28`（与 `draw_circle` 共用锚） |
//! | `GraphwarObstacleManager::add_obstacle` | `0x425684` (492) | `0x3f17a0` | `:258:26` |
//! | `GraphwarObstacleManager::clear_obstacles` | `0x425870` (452) | `0x3f19a0` | `:252:41` |
//! | `GraphwarObstacleManager::destroy_obstacle` | `0x425a34` (492) | `0x3f1b30` | `:263:26` |
//! | `GraphwarObstacleManager::queue_destroy_obstacle` | `0x426094` (620) | `0x3f20f0` | `:269:26` |
//! | `GraphwarObstacleManager::handle_tick_event` | `0x425c20` (272) | `0x3f1d30` | `:295:18` |
//! | `GraphwarObstacleManager::generate_obstacles` | `0x425d30` (868) | `0x3f1e50` | `0x466c40` 调用，入口清图，循环 `0x3f1f4a` 加圆 |
//! | `GraphwarObstacleData::draw_circle` | `0x4251e0` (660) | `0x3f11e0` | `:89:28` |
//! | `GraphwarObstacleData::add_obstacle` | — | — | DLL `0x180103750` |
//! | `GraphwarObstacleData::get_send_data` | — | — | DLL `0x180103790` |
//! | `GraphwarObstacleData::destroy_obstacle` | — | — | DLL `0x180103820` |
//! | `GraphwarObstacleData::new` | — | — | DLL `0x180103860` |
//! | `GraphwarObstacleManager::is_destruction_queued` | — | — | DLL `0x180104450` |
//!
//! 表中标出 DLL 地址的四个数据方法由 Windows 2.0.60 符号定名。绘圆有独立 Linux 入口。
//!
//! # 二、80 字节 = **5 个字段**（`观测`，三份构建逐偏移一致）
//!
//! | 偏移 | 宽 | 类型 | 证据（指令地址） | 档位 |
//! |---|---|---|---|---|
//! | `+0x00` | 8 | `Weak<RefCell<GraphwarObstacleManager>>`（弱自句柄） | `new` 里做 `Weak::clone`：`cmn x21,#-1`（`Weak::new` 哨兵）→ `ldr x8,[x21,#0x8]`/`adds`/`str`（弱计数 +1）→ 塞进订阅闭包：arm64 `0x42633c`–`0x42635c`；x86 `0x3f2399`–`0x3f23a3`（`cmp r15,-1`、`inc [r15+8]`）；DLL `0x1801047f8`–`0x180104806`。构造点把 `RcBox` 指针写进该槽：arm64 `0x419b70` `stp xzr, x19, [x19, #0x10]`、DLL `0x18013f634` `mov %rsi,0x18(%rsi)`。析构交给 `drop_in_place<Weak<RefCell<GraphwarObstacleManager>>>`（`0x416ff8` / DLL `0x18013c480`） | **观测** |
//! | `+0x08` | 8 | `Rc<RefCell<GraphwarEventQueue>>` | 4 个入口都读它、`+0x10` 是 `RefCell` 借用位、`+0x18` 当 `&mut GraphwarEventQueue` 传给 `add_event`：arm64 `add_obstacle` `0x42572c`、`clear_obstacles` `0x4258d4`、`destroy_obstacle` `0x425adc`、`queue_destroy_obstacle` `0x42620c`；x86 `0x3f184b` / `0x3f1a05` / `0x3f1bde` / `0x3f228c`；DLL `0x180103b6f` 等。构造点第二实参（arm64 `x20`、DLL `%rdi`） | **观测** |
//! | `+0x10` | 8 | `Weak<RefCell<GraphwarModuleContainer>>` | `new` 的第三个实参（arm64 `x21`→`RcBox+0x28`；x86 `0x52313c` `r15`→`[rbx+0x28]`；DLL `%rbx`）。析构 `drop_in_place<Weak<RefCell<GraphwarModuleContainer>>>`（arm64 `0x419c2c`、DLL `0x18013f6e7`） | **观测** |
//! | `+0x18` | 8 | `Arc<Mutex<GraphwarObstacleData>>` | 查询与直接修改网格时读取此槽：arm64 `0x425488` / `0x4256a8` / `0x425888` / `0x425a58`；x86 `0x3f15bc` / `0x3f17b4` / `0x3f19b1` / `0x3f1b44`。锁字 `+0x10`、中毒位 `+0x14`、数据 `+0x18`（数据里 `ptr@+0x20`、`len@+0x28`）。析构 `Arc::drop_slow` + 存在 `drop_in_place<ArcInner<Mutex<GraphwarObstacleData>>>`（DLL `0x18013c810`） | **观测** |
//! | `+0x20` | 48 | `HashMap<u32, Vec<[f64; 3]>>`（待销毁队列） | `RawTable`：`ctrl@+0x20`、`bucket_mask@+0x28`、`growth_left@+0x30`、`items@+0x38`，`RandomState@+0x40`（16 B）。决定性指令：arm64 `0x425c50` `add x0, x0, #0x40` → `BuildHasher::hash_one`（`0x3ec7f0`）、`0x425c68` `add x0, x19, #0x20` → `RawTable::remove_entry`（`0x3c6620`）；x86 `0x3f2110` `lea r12,[rdi+0x40]`、`0x3f2128` `mov rcx,[r14+0x20]`；DLL `0x18010455f` / `0x180104577`。键 = 4 字节（`movl %esi, -0x20(%rcx,%r8)`，`cmpl %esi,-0x20(%r12)`）；值 = `Vec<[f64; 3]>`（插入时 `RawVec::grow_one`、元素步长 `0x18`、析构 `dealloc(ptr, 24*cap)`）；构造时 `RandomState` 来自线程局部 `KEYS`（DLL `0x18013f60f`–`0x18013f62c`） | **观测** |
//!
//! 尺寸的独立证据：`RcBox<RefCell<GraphwarObstacleManager>>` 的分配是
//! **`0x68` = 104 = 24 + 80**（arm64 `0x419aa4`、DLL `0x18013f562`，错误路径的
//! `handle_alloc_error(size=0x68)` 也对得上）。`+0x20 + 48 = 0x50 = 80` 自洽。
//!
//! `new` 的签名（`观测`）：`new(&mut GraphwarEventHandler, Rc<RefCell<GraphwarEventQueue>>,
//! Weak<RefCell<GraphwarModuleContainer>>) -> Rc<RefCell<Self>>`——第一个实参在构造完之后
//! 被拿去 `GraphwarEventHandler::subscribe_to_event("tick_event", len 0xa, 闭包)`
//! （arm64 `0x4263a0`、x86 `0x3f23f0` 经 GOT `0x9bac88`），这是这个管理器**唯一**一条订阅。
//!
//! # 三、内层 `GraphwarObstacleData` = **24 字节**：一张 1000×600 的字节网格（`观测`）
//!
//! `ArcInner<Mutex<GraphwarObstacleData>>` 的分配是 **`0x30` = 48 = 16 + 8 + 24**
//! （arm64 `0x419b00`、DLL `0x18013f5c6`）⇒ 内层 24 字节，正好是一个 `Vec<u8>` 的尺寸
//! （本工具链 `Vec` 的内存序是 `cap@0 / ptr@8 / len@0x10`，见 `Vec` 布局自检）：
//!
//! | `Data+` | 内容 | 证据 |
//! |---|---|---|
//! | `+0x00` | `cap` = **600000** | `movq $0x927c0, (%rsi)`（DLL `0x180103895`）；arm64 `0x419b24` |
//! | `+0x08` | `ptr`（600000 字节缓冲） | `%rdi`（`__rust_alloc(0x927c0, 1)` 的结果） |
//! | `+0x10` | `len` = **600000** | `movq $0x927c0, 0x10(%rsi)` |
//!
//! 缓冲用 `memset(0xff, 600000)` 初始化（DLL `0x18010388e`、arm64 `0x419af8`）⇒ **`0xff` = 空**。
//! 网格尺寸与索引式（`观测`，arm64 `is_obstacle` `0x4254c4`–`0x425534`，全是 `双精度` 常量）：
//!
//! ```text
//! x = trunc(1000.0 * p.x / 50.0 + 500.0)   ; 合法区间 [0, 999]   （cmp #0x3e7）
//! y = trunc(1000.0 * p.y / 50.0 + 300.0)   ; 合法区间 [0, 599]   （cmp #0x257）
//! index = y * 1000 + x                     ; mul w9, w9, #1000
//! 有障碍 ⇔ grid[index] != 0xff
//! ```
//!
//! ⇒ 600000 = 1000 × 600，与 `GraphwarObstacleData` 的 24 字节完全对得上。
//! 越界直接判为阻挡。填充值在 `0x3f1815` 为 0，在 `0x3f1ba5` 为 255。
//!
//! # 四、时间与事件
//!
//! 〔观测〕`0x3f20fe` 直接以传入的 u32 tick 为键，`0x3f2275..0x3f2288`
//! 保留三元组和插入次序。仅同键的 tick 会移除整桶。清图只重填网格，不动排队表。
//! `0x3f1840` 及 `0x3f1bd3` 在发事件前解锁，加圆和挖洞发布时网格可读。
//! `0x3f1a35` 清图事件发布时仍持锁。机器码探针在真实 add_event 入口逐次断言锁字。
//! 〔推断〕`draw_circle` 接收可写切片，依据是 rdi / rsi 分别传地址和长度。
//! 不能单凭寄存器排除编译器对 self 的拆分。
```

## Item & Inline Reverse-Engineering Comments

### `L90`

```rust
// 仅供旧的无引擎装配探针以及其回归测试使用。
```

### `L93–L97` — struct GraphwarObstacleData

```rust
/// 原版 `GraphwarObstacleData`（**24 字节**，`观测`）：一张 1000×600 的字节网格。
///
/// 内存序与 `Vec<u8>` 完全相同（`cap@0 / ptr@8 / len@0x10`），`cap == len == 600000`。
/// 原版是"只含一个 `Vec<u8>` 的 newtype"还是裸 `Vec<u8>`，**在布局层不可区分**
/// （`推断`：newtype；依据是它有自己的类型名与 4 个方法）。
```

### `L100` — `struct GraphwarObstacleData`

```rust
/// 网格：`index = y * 1000 + x`，`0xff` = 空。
```

### `L104` — const GRID_COLS: usize = 1000

```rust
/// 网格宽（像素列）：`x = trunc(1000 * p.x / 50 + 500)` 的上界 + 1（`观测`）。
```

### `L106` — const GRID_ROWS: usize = 600

```rust
/// 网格高（像素行）：`y = trunc(1000 * p.y / 50 + 300)` 的上界 + 1（`观测`）。
```

### `L108` — const CELL_EMPTY: u8 = 0xff

```rust
/// 空标记：原版 `memset(0xff, 600000)`（`观测`）。
```

### `L112` — fn new() -> Self
- Scope: `impl GraphwarObstacleData`

```rust
/// 原版 `GraphwarObstacleData::new`（DLL `0x180103860`）：分配 600000 字节、填 `0xff`。
```

### `L119` — fn index_of(x: f64, y: f64) -> Option<usize>
- Scope: `impl GraphwarObstacleData`

```rust
/// 原版 `is_obstacle` 的索引式（`观测`，arm64 `0x4254c4`–`0x425534`）。
```

### `L129–L131` — fn draw_circle(mask: &mut [u8], x: f64, y: f64, radius: f64, fill: u8)
- Scope: `impl GraphwarObstacleData`

```rust
/// Linux `0x3f11e0`。每一行先硬填闭区间，再只走左右两小段抗锯齿边缘。
/// `0x9bb280 → 0x9302b0` 为 floor，`0x9bb288 → 0x930650` 为 ceil。
/// 圆心完全在画布之外时硬填的两个端点也分别钳位，仍可能落下一个边界像素。
```

### `L142` — `impl GraphwarObstacleData > fn draw_circle(mask: &mut [u8], x: f64, y: f64, radius: f64, fill: u8)`

```rust
// 0x3f12d0..0x3f12f6 跳过画布外行。收窄迭代范围，避免极大半径浪费空循环。
```

### `L158` — `impl GraphwarObstacleData > fn draw_circle(mask: &mut [u8], x: f64, y: f64, radius: f64, fill: u8)`

```rust
// 0x3f1460..0x3f14dc。向上取整后仍用距离平方剔除环外点。
```

### `L175` — fn add_obstacle(&mut self, [x, y]: [f64; 2], radius: f64)
- Scope: `impl GraphwarObstacleData`

```rust
/// Windows 0x180103750，Linux 内联到 0x3f1817。
```

### `L180–L181` — fn get_send_data(&self) -> Vec<u8>
- Scope: `impl GraphwarObstacleData`

```rust
/// 观测，Windows 0x180103790。按 len 分配并复制整段数据给工作线程。
/// 原版返回值为三字布局，具体源码类型（Vec 或其单字段包装）为推断。
```

### `L186` — fn destroy_obstacle(&mut self, [x, y]: [f64; 2], radius: f64)
- Scope: `impl GraphwarObstacleData`

```rust
/// Windows 0x180103820，Linux 内联到 0x3f1baa。
```

### `L198` — struct GraphwarObstacleManager

```rust
/// 原版 `GraphwarObstacleManager` —— **80 字节 / 5 个字段**（`观测`）。
```

### `L201` — `struct GraphwarObstacleManager`

```rust
/// `+0x00`：指向自己的弱句柄（`new` 里克隆一份塞进 `tick_event` 的订阅闭包）。
```

### `L203–L204` — `struct GraphwarObstacleManager`

```rust
/// `+0x08`：事件队列（`add_obstacle` / `clear_obstacles` / `destroy_obstacle` /
/// `queue_destroy_obstacle` 四个入口都往里 `add_event`）。
```

### `L206` — `struct GraphwarObstacleManager`

```rust
/// `+0x10`：容器弱句柄。
```

### `L208` — `struct GraphwarObstacleManager`

```rust
/// `+0x18`：网格（`Arc<Mutex<…>>`，读写网格时拿这把锁）。
```

### `L210–L213` — `struct GraphwarObstacleManager`

```rust
/// `+0x20`（48 B）：`tick → 该 tick 要销毁的圆`（`(x, y, r)` 三元组）。
///
/// 键 4 字节、值 `Vec<[f64; 3]>`（元素 24 B）——`观测`：插入走 `RawVec::grow_one`、
/// 析构按 `dealloc(ptr, 24 * cap)` 释放、`handle_tick_event` 用 tick 直接 `remove_entry`。
```

### `L217` — const _: () = assert!(std::mem::size_of::<GraphwarObstacleManager>() == 80)

```rust
/// 编译期硬闸：原版 `GraphwarObstacleManager` 是 **80 字节**。
```

### `L219` — const _: () = assert!(std::mem::size_of::<GraphwarObstacleData>() == 24)

```rust
/// 编译期硬闸：内层 `GraphwarObstacleData` 是 **24 字节**（一个 `Vec<u8>` 的尺寸）。
```

### `L223` — const SIZE: usize = std::mem::size_of::<GraphwarObstacleManager>()
- Scope: `impl GraphwarObstacleManager`

```rust
/// 原版尺寸（80 B），给 `root_wiring` 的台账用。
```

### `L226` — fn new(
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f2360 → 0x523020 造 Rc，`0x3f23f0` 只订阅 tick_event。
```

### `L242` — `impl GraphwarObstacleManager > fn new(`

```rust
// 0x955198 + 0x20 → 0x3f2460 → 0x3d20c0 → 0x3f1d30。
```

### `L249–L250` — fn get_image(&self) -> Vec<u8>
- Scope: `impl GraphwarObstacleManager`

```rust
/// macOS 2.0.60 x86_64 0x1959e0，arm64 0x99428。
/// 首次生成障碍纹理前，在锁内复制整张掩膜。返回后可独立修改原网格。
```

### `L255–L256` — fn is_obstacle(&self, [x, y]: [f64; 2]) -> bool
- Scope: `impl GraphwarObstacleManager`

```rust
/// 0x3f1604 / 0x3f1645 从 RSI 指向的两个 f64 取坐标。数组与借用的源码区别为推断。
/// Linux 0x3f15b0。越界分支保留 0x3f1669 的 true，界内有一字节非白即阻挡。
```

### `L265` — fn add_obstacle(&self, [x, y]: [f64; 2], radius: f64)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f17a0，`0x3f1884` 发布原始坐标和半径。
```

### `L277` — fn clear_obstacles(&self)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f19a0。只清空现有网格，待销毁记录保留，`0x3f1a35` 时锁还在。
```

### `L286` — fn destroy_obstacle(&self, [x, y]: [f64; 2], radius: f64)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f1b30，`0x3f1c17` 发布此次挖洞的实际半径。
```

### `L298–L299` — fn generate_obstacles(&self, next: &mut dyn FnMut() -> u64, min_count: i32)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f1e50，arm64 0x425d30。先清图，再按随机流逐个生成并发布。
/// 随机字源由调用者传入，便于重放原版 0x47f700 的返回值序列。
```

### `L316–L317` — `impl GraphwarObstacleManager > fn scatter<'a>(`

```rust
// Android 0x425d68 / 0x425db0 装入 [15, 7] 与 [2.6, 1.6]。
// 0x425d80 与 0x425e4c 调同一 Normal::sample，随后按 x、y 取两个 f64。
```

### `L329` — fn queue_destroy_obstacle(&mut self, [x, y]: [f64; 2], radius: f64, tick: u32)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f20f0。调用方决定到期 tick，0x3f22c6 在插入后发布 tag 42。
```

### `L345` — fn handle_tick_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarObstacleManager`

```rust
/// Linux 0x3f1d30。0x3f1d80 按键移出整桶，0x3f1dc4 从每个元素 +16 取半径。
```

### `L357` — fn is_destruction_queued(&self, [x, y]: [f64; 2], radius: f64) -> bool
- Scope: `impl GraphwarObstacleManager`

```rust
/// Windows 0x180104450。按坐标与半径匹配所有桶，使用浮点相等。
```

### `L370` — fn layout_matches_the_original_80_bytes()
- Scope: `mod tests`

```rust
/// 5 个字段偏移 + 总尺寸 == 原版（`观测`，三份构建逐偏移一致，见文件头表格）。
```

### `L379` — `mod tests > fn layout_matches_the_original_80_bytes()`

```rust
// +0x20 + 48 = 0x50 = 80
```

### `L384` — fn inner_data_is_a_600000_byte_grid()
- Scope: `mod tests`

```rust
/// 内层 24 字节 = 一个 `Vec<u8>`（`观测`）；网格 1000×600 = 600000。
```

### `L394` — `mod tests > fn inner_data_is_a_600000_byte_grid()`

```rust
// 索引式：(0,0) 落在网格中心 ⇒ 500 + 1000*300
```

### `L400` — inline: `assert_eq!(GraphwarObstacleData::index_of(25.0, 15.0), None);`

```rust
// x=1000 越界
```
