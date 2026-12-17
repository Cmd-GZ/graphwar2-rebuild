# Reverse-Engineering Annotations: `src/graphwar_graphics_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_graphics_manager.rs`)
- **Current location**: `src/graphwar_graphics_manager.rs`
- **Migrated comment lines**: 199 full-line comments (108 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L150`

```rust
//! 外观索引：`GraphwarGraphicsManager`（皮肤 / 脸 / 帽子三张表 + 三条广播）。
//!
//! 三张表都用实体 ID 查外观名。资源由 [`GraphwarTextureLoader`](crate::graphwar_texture_loader::GraphwarTextureLoader) 按名索引。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **vaddr**（Ghidra = vaddr + `0x100000`）；arm64 侧来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`。
//!
//! 〔观测〕`tools/appearance_sync.py` 在 Linux、Android 和八份 Mac 原版映像对照 UTF-8 内容、指针和容量。
//! 先借用事件队列并克隆字符串，再把输入分配移入表。替换和移除时旧值释放由
//! Mac 分配器调用核对。空串只比较长度和容量，事件副本没有要分配的数据。
//!
//! ## 1. Linux 和 Android 方法与订阅
//!
//! | 函数 | x86 vaddr | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x469390` | `0x49e394` / 396 | 38 | 订阅 `new_connection_event` + `entity_removed_event` | 逐位 |
//! | `set_skin_graphics` | `0x468c70` | `0x49dd00` / 276 | 60 | 写皮肤表 + 发 `SkinGraphicsInfo`(51) | 逐位 |
//! | `set_face_graphics` | `0x468b60` | `0x49dbec` / 276 | 69 | 写脸表 + 发 `FaceGraphicsInfo`(53) | 逐位 |
//! | `set_hat_graphics` | `0x468a50` | `0x49dad8` / 276 | 78 | 写帽子表 + 发 `HatGraphicsInfo`(55) | 逐位 |
//! | `send_all_info_events` | `0x468d80` | `0x49de14` / 1036 | 88 | 遍历三张表逐条重播 | 逐位 |
//! | `handle_entity_removed_event` | `0x469220` | `0x49e220` / 280 | 108 | 从三张表删 | 逐位 |
//! | `subscribe_to_events_event_handler` | 内联进 `new` | 2 个闭包 `0x49e338` / `0x49e368` | — | 订阅胶合层 | 逐位 |
//!
//! 6 个方法名 + 6 个 `panic::Location` 锚（`fixtures/name_to_addr.tsv` 的
//! `graphwar_graphics_manager` 行，`:38/:60/:69/:78/:88/:108`）双向唯一，
//! 所以这张表的名字与地址**都不是猜的**。
//!
//! 〔观测〕Windows 另有 `get_skin_graphics`、`get_face_graphics`、`get_hat_graphics`。
//! `tools/appearance_queries.py` 用原版 setter 写入后，逐次比对查询结果指针和桶内值地址。
//!
//! ## 2. 数据形状（逐位）
//!
//! 三个 setter 的骨架完全同形（每个 276 B），差别只有三处常量：
//!
//! ```text
//! set_X_graphics(self, entity_id: u32, name: String)
//!   st = self[8]                       ; 事件通道（+0x10 borrow 标志、+0x18 emit 入口）
//!   if st[0x10] != 0 → panic           ; "src/graphwar_graphics_manager.rs"
//!   event = { tag: 0x8000…|TAG          ; TAG = 0x33 / 0x35 / 0x37
//!             String(cap,ptr,len) @+8,  ; name.clone()
//!             u32 entity_id       @+0x20 }
//!   emit(st + 0x18, &event)
//!   map.insert(entity_id, name)        ; map = self + 0x18 / 0x48 / 0x78
//! ```
//!
//! | 表 | 起始偏移 | 事件 | 判别值 | 名字长度 |
//! |---|---|---|---|---|
//! | 皮肤 | `+0x18` | `skin_graphics_info_event` | **51** = `0x33` | 22 |
//! | 脸 | `+0x48` | `face_graphics_info_event` | **53** = `0x35` | 22 |
//! | 帽子 | `+0x78` | `hat_graphics_info_event` | **55** = `0x37` | 21 |
//!
//! 三张表**间距 0x30**，每张是 `HashMap { ctrl@+0, bucket_mask@+8, growth_left@+0x10,
//! items@+0x18, RandomState@+0x20 }`（`handle_entity_removed_event` 里
//! `hash(self+0x38/+0x68/+0x98)` = 表基 + 0x20，正好是各自的 hasher）。
//! 键是 `u32`（**实体 id**），值是 `String`（24 字节，cap 在前）。
//!
//! ⚠️ **2026-11-08（任务 42）就地更正**：本节此前写"键是 `player_id`"。线格式里这三个事件的
//! 字段名是 **`entity_id`**（`{"SkinGraphicsInfo":{"entity_id":229,"graphics_str":"yellow"}}`，
//! `src/_scaffold/protocol.rs`，**逐位**），而 `EntityDrawer::get_entity_*_sprite` 用的也是
//! 同一个键（`docs/16-client.md` §46.3）。⇒ 键空间是**实体 id**，不是玩家 id。
//! 形状（`u32` 键 + 24 B `String` 值 + 表间距 `0x30`）是 `逐位`，语义这一条改成**观测**。
//!
//! `send_all_info_events` 用基数 **`0x8000…0033` 再加 `k`**（`k = 0/2/4`）造三个判别值，
//! 因此三个循环分别播 51 / 53 / 55：先皮肤（表 `+0x18`，直接用基数）、
//! 再脸（`+0x48`，`add x19, x9, #2`）、再帽子（`+0x78`，`orr x27, x9, #4`）。
//! 注意 `0x33 | 2 == 0x33`，所以"脸"那一支**只能**是加法——编译器在两条支上
//! 混用了 `add` 与 `orr`，这也正好证明基数确实是 `0x33` 而不是别的。
//!
//! ### 2.1 第三处重播的 tag = **55**（2026-11-09，任务 77 在 x86 上逐位复核）
//!
//! 上一轮留下的问题是"第三处是 `mov rax,[rsp+0x10]` 间接载入，只读到字面量 51/53"。
//! x86 `send_all_info_events`（`0x468d80`）里三处是**同一个套路**，第三个的真值在
//! `0x469035` 就写死了：
//!
//! ```text
//! 皮肤 0x468e93 movabs rax, 0x8000000000000033          → 0x468eac add_event    (= 51)
//! 脸   0x468ef8 movabs rcx, 0x8000000000000033
//!      0x468f02 add   rcx, 2                            → 存 [rsp+0x10]        (= 53)
//! 帽   0x469035 movabs rdx, 0x8000000000000033
//!      0x46903f or    rdx, 4                            → 存 [rsp+0x10]        (= 55)
//! 公共尾 0x46910e mov rax,[rsp+0x10] ; 0x469113 mov [rsp+0x30], rax
//!        0x46911d lea rsi,[rsp+0x30] ; 0x469122 call [0x9bac80]
//! ```
//!
//! ⇒ 第三处**就是 55（帽子）**，而且"间接载入"的谜底是：三支共用同一段提交代码，
//! tag 从栈槽 `rsp+0x10` 取，所以字面量扫描只看到基址。
//! 
//! ### 2.2 168 B = **0x18 头** + 三张 0x30 的表（任务 77 结案；旧说法已改正）
//!
//! 上一轮（`docs/161` §2 第 16 行 / §3.5）写的是「`0xa8` 之后还有 `0x30` 字节没解」。
//! **这句是错的**：`0xa8 = 168` 正好是 `size_of`，三张表从 `+0x18` 起、每张 `0x30`，
//! 到 `+0xa8` 就结束了，**表后面没有字节**。没解的是**表前面**那 `0x18` 的头三个字。
//! 建盒函数 `0x522710`（唯一调用点 `0x4693a2`）逐条写下来就是它们：
//!
//! ```text
//! 0x522731 mov edi,0xc0 / call __rust_alloc        ; 0xc0 = 16 + 8 + 168
//! 0x5227ca mov [rbx+0x10], 0                       ; RefCell 借用字 = 未借
//! 0x5227d2 mov [rbx+0x18], rbx                     ; M+0x00 = 盒基 = 弱自句柄
//! 0x5227d6 mov [rbx+0x20], r14                     ; M+0x08 = 事件通道 Rc（调用点 0x517d60 inc [r14] 强计数）
//! 0x5227da mov [rbx+0x28], r15                     ; M+0x10 = 容器弱引用（调用点 0x517d6a inc [r15+8] 弱计数）
//! 0x522796/0x5227a1 → [rbx+0x30..0x50]             ; 皮肤表（ctrl/mask/growth/items 32 B）
//! 0x5227ac mov [rbx+0x50], rax ; 0x5227b0 mov [rbx+0x58], rdx   ; 皮肤表 RandomState（M+0x38/+0x40）
//! 0x5227b4/0x5227b8 → [rbx+0x60..0x80]             ; 脸表
//! 0x5227bc mov [rbx+0x80], rcx ; 0x5227c3 mov [rbx+0x88], rdx   ; 脸表 RandomState（M+0x68/+0x70）
//! 0x5227de/…      → [rbx+0x90..0xb0]               ; 帽子表
//!                                                  ; 帽子表 RandomState 在 M+0x98/+0xa0 = 盒+0xb0/+0xb8
//! ```
//!
//! 三个头的**语义**与 `graphwar_color_manager` §6 完全同款（弱自句柄 / 事件通道 /
//! 容器弱引用），这也是 22 个 manager 的公共头形状。
//!
//! ## 2.3 事件流接线（任务 77 逐条复核，x86；`wired` 的第二件）
//!
//! ```text
//! new 0x469390
//!   0x4693fc lea rsi,[0x1c18ad] 'new_connection_event' + 0x46940a mov edx,0x14
//!   0x469403 lea r8,<0x958330>  +0x20 = 0x469350 → lea rsi,[0x468d80] send_all_info_events
//!   0x469415 call [0x9bac88] → 0x3d38f0    == subscribe_to_event
//!   0x46944d lea rsi,[0x1c18c1] 'entity_removed_event' + 0x46945b mov edx,0x14
//!   0x469454 lea r8,<0x958358>  +0x20 = 0x469370 → lea rsi,[0x469220] handle_entity_removed_event
//!   0x469466 call [0x9bac88] → 0x3d38f0
//!
//! 发（六处 = 三个 setter + 三处整表重播）
//!   set_skin_graphics 0x468c70: 0x468cde call [0x9bac80]（51）
//!   set_face_graphics 0x468b60: 0x468bce call [0x9bac80]（53）
//!   set_hat_graphics  0x468a50: 0x468abe call [0x9bac80]（55）
//!   send_all_info_events 0x468d80: 0x468eac（51）/ 0x468fe6（53）/ 0x469122（55）
//! ```
//!
//! ## 3. 外观名的使用（观测）
//!
//! `EntityDrawer::get_entity_{skin,face,hat}_sprite` 分别在 Android 0x4c1270、
//! 0x4c0d9c、0x4bfdb8 调用贴图加载器。加载器保存以外观名为键的另一组表，
//! 构造、字段和资源查找见 `graphwar_texture_loader` 及 `docs/16-client.md` §28。
//!
//! ## 4. 外观数据从哪来（观测）
//!
//! 三个 setter 的调用点（arm64 全量扫描）：
//!
//! | 调用点 | 所在函数 |
//! |---|---|
//! | `0x3e4df4` `0x3e4e84` `0x3e5060` `0x3e50f0` `0x3e5294` `0x3e5324` | `GraphwarRemoteEventHandler::handle_client_remote_event`（`0x3e3ad0`） |
//! | `0x3e6f34` `0x3e794c` `0x3e7f18` | `GraphwarRemoteEventHandler::handle_server_remote_event`（`0x3e6df0`） |
//! | `0x4a5868`（skin） | `GraphwarGameStateManager::add_target`（`0x4a5704`） |
//! | `0x4aaf24` `0x4ab050`（face/hat） | `GraphwarGameStateManager::add_soldier_to_player`（`0x4aaab4`） |
//!
//! 远端事件与创建靶子、士兵的本地路径都可写表。setter 先向
//! `self+8` 的共享事件队列提交副本，再将输入移入对应表。
//! 事件队列的构造与共享关系见 `tools/manager_constructor_oracle.py`。
```

## Item & Inline Reverse-Engineering Comments

### `L152` — const EVENT_SKIN_GRAPHICS_INFO: u16 = 51

```rust
/// `skin_graphics_info_event` 的判别值。
```

### `L154` — const EVENT_FACE_GRAPHICS_INFO: u16 = 53

```rust
/// `face_graphics_info_event` 的判别值。
```

### `L156` — const EVENT_HAT_GRAPHICS_INFO: u16 = 55

```rust
/// `hat_graphics_info_event` 的判别值。
```

### `L158` — const EVENT_NEW_CONNECTION: u16 = 5

```rust
/// `new_connection_event` 的判别值（订阅 1）。
```

### `L160` — const EVENT_ENTITY_REMOVED: u16 = 14

```rust
/// `entity_removed_event` 的判别值（订阅 2）。
```

### `L163` — enum GraphicsKind

```rust
/// 三类外观。
```

### `L166` — `enum GraphicsKind`

```rust
/// 皮肤（`SkinGraphicsInfo` = 51）。
```

### `L168` — `enum GraphicsKind`

```rust
/// 脸（`FaceGraphicsInfo` = 53）。
```

### `L170` — `enum GraphicsKind`

```rust
/// 帽子（`HatGraphicsInfo` = 55）。
```

### `L175` — fn tag(self) -> u16
- Scope: `impl GraphicsKind`

```rust
/// 事件判别值。
```

### `L184` — fn event_name(self) -> &'static str
- Scope: `impl GraphicsKind`

```rust
/// 事件名（snake_case，`.rodata` 里被比较的键）。
```

### `L193` — fn event(self) -> crate::events::Event
- Scope: `impl GraphicsKind`

```rust
/// 这一条事件在 `src/events.rs` 里的变体（判别值见 [`Event::wire_tag`]）。
```

### `L202` — fn map_offset(self) -> usize
- Scope: `impl GraphicsKind`

```rust
/// 对应的表在 `self` 里的字节偏移。
```

### `L211` — const ID_OFFSET: usize = 0x20
- Scope: `impl GraphicsKind`

```rust
/// `entity_id` 字段在事件载荷里的偏移（payload `+0x20`，事件结构从 `+0` 的 tag 算起）。
```

### `L214` — const ALL: [GraphicsKind; 3] = [GraphicsKind::Skin, GraphicsKind::Face, GraphicsKind::Hat]
- Scope: `impl GraphicsKind`

```rust
/// 三种外观，按 `send_all_info_events` 的播放顺序（皮肤 → 脸 → 帽子）。
```

### `L217–L221` — fn tag_bits(self) -> u64
- Scope: `impl GraphicsKind`

```rust
/// `send_all_info_events` 造判别值的方式：基数 `0x8000…0033` 再加 `0/2/4`。
///
/// 三处编码各不相同但等价：皮肤直接用基数，脸是 `add x19, x9, #2`，
/// 帽子是 `orr x27, x9, #4`（`0x33 | 4 == 0x33 + 4`，而 `0x33 | 2 == 0x33`，
/// 所以脸**必须**是加法——这一条是从 `add` 与 `orr` 的混用反推出来的）。
```

### `L232` — const SELF_WEAK_OFFSET: usize = 0x00

```rust
/// 弱自句柄在 `self` 里的偏移（值 = 盒基）。
```

### `L234` — const EVENT_QUEUE_OFFSET: usize = 0x08

```rust
/// 事件通道 `Rc<RefCell<GraphwarEventQueue>>` 在 `self` 里的偏移。
```

### `L236` — const CONTAINER_WEAK_OFFSET: usize = 0x10

```rust
/// 容器弱引用在 `self` 里的偏移（模块文档 §2.2）。
```

### `L238` — const HEADER_SIZE: usize = 0x18

```rust
/// 三个字的头 —— 三张表从第一张的 0x18 起。
```

### `L240` — const MAP_STRIDE: usize = 0x30

```rust
/// 一张外观表的步长（字节）：三张表首尾相接。
```

### `L242` — const MAP_ITEMS_OFFSET: usize = 0x18

```rust
/// `HashMap` 里 `items` 字段相对表基的偏移。
```

### `L244` — const MAP_HASHER_OFFSET: usize = 0x20

```rust
/// `HashMap` 里 hasher（`RandomState`）相对表基的偏移。
```

### `L246` — const NAME_OFFSET: usize = 0x08

```rust
/// 事件载荷里名字字段的偏移（24 字节 `{cap,ptr,len}`）。
```

### `L249` — struct Subscription

```rust
/// 一条订阅。
```

### `L252` — `struct Subscription`

```rust
/// 事件名。
```

### `L254` — `struct Subscription`

```rust
/// 判别值。
```

### `L256` — `struct Subscription`

```rust
/// 处理方法名。
```

### `L260` — const SUBSCRIPTIONS: [Subscription; 2] = [

```rust
/// `GraphwarGraphicsManager::new` 的两条订阅（逐位，顺序即代码顺序）。
```

### `L283` — struct GraphwarGraphicsManager

```rust
/// 〔观测〕Linux `0x469390`。头部三个指针和数据表共 168 B。
```

### `L331` — fn take_outbox(&mut self) -> Vec<crate::events::Event>
- Scope: `impl GraphwarGraphicsManager`

```rust
/// 仅供独立测试取走私有队列。
```

### `L341` — fn outbox_len(&self) -> usize
- Scope: `impl GraphwarGraphicsManager`

```rust
/// 队列长度。
```

### `L374` — fn table(&self, kind: GraphicsKind) -> &std::collections::HashMap<u32, String>
- Scope: `impl GraphwarGraphicsManager`

```rust
/// 某个 kind 的表。
```

### `L383` — fn set_graphics(&mut self, kind: GraphicsKind, entity_id: u32, name: String)
- Scope: `impl GraphwarGraphicsManager`

```rust
/// Linux 0x468c70 / 0x468b60 / 0x468a50。排队的是副本，表接收输入的分配。
```

### `L402` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarGraphicsManager`

```rust
/// 0x468d80。皮肤、脸、帽子各走一次原表桶序，只向队列写 51、53、55。
```

### `L411` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGraphicsManager`

```rust
/// 0x469220。按顺序删三张表，某一张缺项也继续。标签不符在 0x469347 显式 panic。
```

### `L421` — fn get_skin_graphics(&self, entity_id: u32) -> Option<&String>
- Scope: `impl GraphwarGraphicsManager`

```rust
/// Windows 0x1028b0。命中时返回皮肤表桶内的 String 地址。
```

### `L426` — fn get_face_graphics(&self, entity_id: u32) -> Option<&String>
- Scope: `impl GraphwarGraphicsManager`

```rust
/// Windows 0x1027d0。脸部表从 +0x48 开始。
```

### `L431` — fn get_hat_graphics(&self, entity_id: u32) -> Option<&String>
- Scope: `impl GraphwarGraphicsManager`

```rust
/// Windows 0x1025e0。空字符串是命中，只有缺项返回 None。
```

### `L456` — `mod inline_tests > fn tags_are_0x33_or_two_bits()`

```rust
// 三个 setter 各发一条事件（x86 `0x468cde` 那句 `add_event`；tag = 51/53/55）
```

### `L464` — fn setters_leave_one_event_in_the_outbox()
- Scope: `mod inline_tests`

```rust
/// 三个 setter 写入对应的表与队列。
```

### `L486` — fn new_subscribes_and_168_splits_into_header_plus_three_tables()
- Scope: `mod inline_tests`

```rust
/// 两个订阅在 `new` 里落码；头部三个字的偏移与 168 B 的切法（模块文档 §2.2）。
```

### `L498` — `mod inline_tests > fn new_subscribes_and_168_splits_into_header_plus_three_tables()`

```rust
// 168 = 0x18 头 + 3 × 0x30 表，**表后面没有字节**（任务 77 改正）
```

### `L507` — fn replay_emits_51_53_55_in_table_order()
- Scope: `mod inline_tests`

```rust
/// 整表重播：三张表逐条发，tag 分别是 51/53/55（第三处 = 55，`0x46903f or rdx,4`）。
```

### `L525` — `mod inline_tests > fn replay_emits_51_53_55_in_table_order()`

```rust
// 删一条：三张表各删一次，**一条事件都不发**（0x469220 体内零 add_event）
```
