# Reverse-Engineering Annotations: `src/graphwar_lan_vbox.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_lan_vbox.rs`)
- **Current location**: `src/graphwar_lan_vbox.rs`
- **Migrated comment lines**: 523 full-line comments (238 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L231`

```rust
//! `graphwar_lan_vbox.rs` —— **大厅的房间列表容器**（原版 `GraphwarLanVBox`）。
//!
//! # 这个模块是什么
//!
//! `VBoxContainer` 的 GDExtension 子类，类名 `GraphwarLanVBox`，挂在
//! `lan_lobby.tscn` 的 `.../ScrollContainer/GraphwarLanVBox`。
//!
//! 1. 可见时迭代当前处理器的房间表，按键复用行，更新房名、人数、四个图标和 Join。
//!    有处理器且查不到旧键才移除该行。处理器缺席时不执行清理。
//! 2. 点击 Join 时按行键重查 LAN 和 Global，投递房间当前公布的地址。
//!    下次 `process` 先交付连接请求再检查可见性。
//! 3. `show_global` 选择 LAN 广播器或 Broker。两条路径使用不同的迭代器。
//!
//! 〔观测〕见 `tools/room_list_oracle.py`、`docs/06-verification.md` §71。
//!
//! # 地址口径
//!
//! * 本文件的 **x86 地址一律是 ELF 虚地址（`objdump` 口径）**；Ghidra / REA = **+`0x100000`**。
//! * **arm64 地址** = Android 2.0.60 的 `libgraphwarrust.so`（`.symtab` 未 strip）虚地址。
//!   它是本文的**名字与函数边界来源**，**不能**当 x86 地址用：两份构建的函数被整体重排
//!   （见 `docs/02-module-map.md`）。
//! * 复现取法：从 `Graphwar II_1.0.apks` 解
//!   `split_config.arm64_v8a.apk` 里的 `lib/arm64-v8a/libgraphwarrust.so`，然后
//!   `readelf -sW … | c++filt | grep lan_vbox` + `llvm-objdump -d …`。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条）
//!
//! * **观测** —— 能指到具体指令 / `.symtab` 记录 / `.rodata` 字节 / 真机帧；
//! * **推断** —— 有依据但没证，写明缺什么；
//! * **未知** —— 没解出来（见 [`UNKNOWNS`]）。
//!
//! # 名字与地址：`fixtures/name_to_addr.tsv` 只给了 1 个唯一锚
//!
//! ```text
//! awk -F'\t' '$1=="graphwar_lan_vbox"' fixtures/name_to_addr.tsv
//! ```
//!
//! 7 行：`process` = **唯一锚**（x86 `0x4f90b0`，16 个双向唯一 `(file,line,col)`）；
//! `__register_constants` / `update_game_list` / `init` = **歧义**；
//! `__default_virtual_call` / `class_id` / `{{closure}}` = **未知**。
//!
//! Location 只用作候选集。构造和点击入口另有跨平台执行记录。59:40 的两个候选误用切片终点，见 C-23。
//!
//! ## arm64 2.0.60 `.symtab` 里本模块的 13 个 `FUNC`
//!
//! | arm64 vaddr | size | 名字 | 引用的本文件 `(line,col)` | x86 对位 |
//! |---|---|---|---|---|
//! | `0x4380c0` | 156 | `__default_virtual_call` | — | 未知（无锚） |
//! | `0x43815c` | 56 | `class_id` | — | 未知（无锚） |
//! | `0x43e7e8` | 400 | `__register_methods` | 54:1 | 歧义（见下） |
//! | `0x43e978` | 400 | `__register_constants` | 54:1 | 歧义（见下） |
//! | `0x440fbc` | 156 | `__virtual_call` | — | 未知（无锚） |
//! | `0x441058` | 156 | `__virtual_call` | — | 未知（无锚） |
//! | `0x443240` | 512 | `__inner_init` | **145:1** | `0x4e8f80`（跨度 592） |
//! | `0x443440` | 504 | `__inner_init` | **30:10** | `0x4e9380`（跨度 528） |
//! | `0x443638` | 448 | `__inner_init` | 54:1 | 歧义（见下） |
//! | `0x4437f8` | 428 | `__inner_init` | 54:1 | 歧义（见下） |
//! | `0x449124` | 264 | `update_game_list::{{closure}}::{{closure}}` | **59:40** | `0x4f01c0`（双端执行） |
//! | `0x450a90` | 400 | `<… as IVBoxContainer>::init` | 无本文件锚 | `0x4f8e80`（四端构造） |
//! | `0x450c20` | 14524 | `<… as IVBoxContainer>::process` | **15 个**（90–174 行） | **`0x4f90b0`** |
//!
//! 另有 6 个 `drop_in_place` 胶水（`0x3941ec` / `0x395298` / `0x3af7c4` / `0x457cc8` /
//! `0x4581d0` / `0x4d7d54`）、4 个 `_1_6__init` 函数指针槽（`0x8aea70`–`0x8aea88`）、
//! `CLASS_ID`（`0x8b40b8`，8 B）、`__registration_storage`（`0x8b41b0`，56 B）。
//!
//! ### Location 候选集与独立执行证据
//!
//! `fixtures/module_funcs.tsv` 把 11 个 x86 地址归到本模块：`0x4dec00`(跨度 528)、
//! `0x4e3b00`(384)、`0x4e3c80`(384)、`0x4e8f80`(592)、`0x4e91d0`(432)、`0x4e9380`(528)、
//! `0x4e9590`(416)、`0x4f01c0`(240)、`0x4f90b0`(16640)、`0x500070`(320)、`0x5005b0`(608)
//! （括号里是到下一个 Ghidra 函数起点的跨度，**≥ 真实大小**）。
//!
//! * `(54,1)` 的 4 个（`0x4e3b00` / `0x4e3c80` / `0x4e91d0` / `0x4e9590`）↔ arm64 的 4 个
//!   `(54,1)`（两个 `__register_*` + 两个 `__inner_init`）。4↔4、大小序自洽，但**没有一对一
//!   证据** ⇒ `__register_methods` 与 `__register_constants` 谁是哪个，**未知**。
//! * `(59,40)` 的 4 个（`0x4dec00` / `0x4f01c0` / `0x500070` / `0x5005b0`）↔ arm64 **只有一个**。
//!   `tools/room_lookup_oracle.py` 在 `0x4f01c0` 重现 `0x449124` 的查表顺序、提前返回与
//!   32 字节投递参数。0x500070 是消费捕获的 FnOnce 入口。0x4dec00 和 0x5005b0 引用的是
//!   `text` 切片尾指针，属于其他节点的方法注册，见 `tools/lan_entry_oracle.py`。
//! * `init` 通过 `0x420ff6` 的间接调用与四端执行定位到 `0x4f8e80`，见 `tools/room_init_oracle.py`。
//!
//! # 版本差异（2.0.60 vs 2024-07-30）
//!
//! 2024 版 `.symtab` 里本模块有 `get_join_address` / `process` / `update_game_list`
//! （`docs/02-module-map.md` §18）。**2.0.60 arm64 里没有 `get_join_address` 符号**
//! （`readelf -sW … | grep get_join_address` = 0 命中）⇒ 删了还是内联了，**未知**；
//! 本文件不凭名字造这个函数。
//!
//! # 数据模型（全部观测，arm64）
//!
//! 实例字段总大小 **`0x70`**（`init` 逐字段写完正好到 `+0x68`）：
//!
//! | 偏移 | 字段 | 证据 |
//! |---|---|---|
//! | `+0x00` | `Sender<SocketAddr>`（16 B） | `init` 在 `0x450b54` 写 `{1, ptr}`；闭包 `0x4491d8` 调 `mpmc::Sender::send`，`&self` 就是它；拷贝侧用 `ldxr/stxr` 原子加一（`0x4522a8`） |
//! | `+0x10` | `Receiver<SocketAddr>`（16 B） | `try_recv(&self+0x10)`（`0x450c54`、`0x450d98`） |
//! | `+0x20` | `base: Base<VBoxContainer>`（24 B） | `assert_constructed(self+0x20)` + `Gd::from_obj_sys_weak([self+0x28])` → `is_visible_in_tree`（`0x450da8`–`0x450dd8`） |
//! | `+0x38` | `HashMap<SocketAddr, Gd<行>>`（48 B） | 清理循环 `0x452018` 读 `[self+0x38]`=ctrl / `[self+0x40]`=mask / `[self+0x48]` / `[self+0x50]`=len；桶步长 `0x30`=48（键 32 + `Gd` 16）；`init` 用三条 16 B 写清零（`0x450b58`/`0x450b64`/`0x450b70`） |
//! | `+0x68` | `show_global: bool` | `init` `strb wzr,[x20,#0x68]`（默认 **false** = Local 页）；`process` `ldrb w8,[x19,#0x68]`（`0x450ed4`）选源 |
//!
//! 通道载荷类型是**硬证据**：`init` 的 unwind 路径里
//! `drop_in_place<Counter<mpmc::list::Channel<core::net::socket_addr::SocketAddr>>>`
//! （`0x450bf0` 引用 `0x433b54`）⇒ **`Sender`/`Receiver<SocketAddr>`、无界 list 通道**。
//!
//! ## 两套源表（都在 `GraphwarRootNode` 里）
//!
//! `process` 先 `get_node_by_name(self, "GraphwarRootNode", 16)`（字面量 `.rodata` `0x198660`），
//! 再取 `root+0x1668`（模块容器）与 `root+0x16a0`（贴图加载器）：
//!
//! | `show_global` | 模块槽 | 它的表 | 逐行取值的函数 |
//! |---|---|---|---|
//! | `false`（Local） | `container+0x128` | `container+0x1a0`（桶步长 `0x78`=120） | `GraphwarLanBroadcasterV6::get_game_info`（arm64 `0x3ddce8`） |
//! | `true`（Global） | `container+0x240` | `container+0x248` | `GraphwarServerBrokerHandler::get_game_info`（arm64 `0x489b98`） |
//!
//! arm64 `0x450f70`–`0x452170` 和 `0x45218c`–`0x4533a0` 各包含一份行更新逻辑。
//! Mac 符号可以区分 `Iter` 与 `Map<Iter, _>` 两种泛型实例（见 `tools/macos_room_check.py`）。
//!
//! # `process` 的五步（观测；arm64 地址）
//!
//! ```text
//! ① 0x450c54 / 0x450d98  loop { try_recv(&self+0x10) }          // 排空 Join 通道
//!       Ok  → root.backend.start_client_to_remote_server(&请求)   // 0x407b9c
//!       tag == 2 → 0x450da8（空通道与断开都收工，见 tools/room_init_oracle.py）
//! ② 0x450dd8  if !self.base().is_visible_in_tree() { return }     // 不可见就一帧都不刷
//! ③ 0x450e50  root = self.get_node("GraphwarRootNode")
//!    0x450ed4  按 self+0x68 选 Local / Global 源表
//! ④ 逐行：源表每个 (addr, info) → self.rows.entry(addr)（0x451108 / 0x452320 的
//!    hashbrown::rustc_entry）；缺行 → load 场景 + instantiate + add_child（一次），
//!    然后无条件刷新房名 / 人数 / 4 个图标 / Join 可点性
//! ⑤ 清理：遍历 self.rows，源表里已没有该地址 → queue_free(行) 并移除（0x452018–0x452110）
//! ```
//!
//! 第 ⑤ 步的判据是**再查一次源表**（`get_game_info(addr)` 返回 null 就删），不是"比两份快照"。
//! Linux 从有行切到空表会清行，移除处理器则保留原行（`room_list_truth.jsonl`）。
//!
//! # 行节点：**新场景实例 + 按键缓存复用**（不是对象池，也不是整页重建）
//!
//! 每个新地址：`load::<PackedScene>("res://game_room_entry.tscn", 26)`（`0x4511a8`）→
//! `instantiate_as()`（`0x4511d4`）→ `add_child_full(…)`（`0x45126c`，就是普通 `add_child`）。
//! 已存在的地址**不重建**，只刷新字段（`self.rows.entry(addr)` 命中）。
//!
//! 行场景里的 7 个节点**全部按名字递归查找**（`GraphwarNodes::get_node_by_name_rec`）：
//!
//! | 名字 | 长度 | `.rodata`（arm64 / x86） | 拿它做什么 |
//! |---|---|---|---|
//! | `JoinButton` | 10 | `0x19dd01` / `0x1c4394` | 挂 Join 处理器 + `set_disabled` |
//! | `RoomName` | 8 | `0x179000` / `0x19ef98` | `Label::set_text(房名)` |
//! | `PlayerCount` | 11 | `0x19dd0b` / `0x1c439e` | `Label::set_text("  N  ")` |
//! | `AxisModeButton` | 14 | `0x19dd16` / `0x1c43a9` | `set_button_icon(贴图表[模式])` |
//! | `FunctionModeButton` | 18 | `0x19dd24` / `0x1c43b7` | 同上 |
//! | `TurnModeButton` | 14 | `0x19dd36` / `0x1c43c9` | 同上 |
//! | `TimeModeButton` | 14 | `0x19dd44` / `0x1c43d7` | 同上 |
//!
//! **x86 侧对位（独立于大小的第二条证据）**：x86 全 `.text` 里引用
//! `res://game_room_entry.tscn`（`0x1c43e5`）的指令**只有 2 条** —— `0x4f97ed`、`0x4fac67`，
//! 两条都在 `process`（`0x4f90b0`–`0x4fd1b0`）里；`JoinButton` 4 条（`0x4f9942`/`0x4f9cef`/
//! `0x4fadc1`/`0x4fb183`，每分支 2 条）；`RoomName` 2 条（`0x4f9db9`/`0x4fb24f`）；
//! `PlayerCount` 2 条（`0x4f9e7c`/`0x4fb30a`）。**全都落在 `process` 一个函数里**，
//! 且 2/4/2/2 的分布与 arm64 的"两分支各一套"逐条相符。〔观测〕
//!
//! 节点树（`game_room_entry.tscn`，20 节点）：
//! `NameContainer/RoomName`、`PlayersContainer/PlayerCount`、
//! `ModeContainer/OptionsContainer/{Axis,Function,Turn,Time}ModeButton`、
//! `JoinButtonContainer/JoinButton`（见 `game_room_entry.tscn`）。
//!
//! ## 人数是**补了空格的字符串**
//!
//! `PlayerCount` 的文本不是裸数字：构造时 `strh w9(0x2020), [buf, len]` 往后写两个空格
//! 再 `Label::set_text`（arm64 `0x4517bc` / `0x4517f8`）；`0x2020` 就是两个 `' '`。
//! Linux 直接截获 `set_text` 入参（含 `u32::MAX`，见 `room_list_truth.jsonl`）
//! ⇒ **`"  {n}  "`（前后各 2 个空格）**。〔观测〕
//!
//! ## Join 可点性 = 该行记录里的一个 bool
//!
//! `0x4515a4` 从一个字节取 `w1`（`ldurb w1,[x8,#-0xa]`），`0x4515ac` 调
//! `BaseButton::set_disabled(&join_button, w1)`。⇒ Join 的禁用直接由该行记录的**一个 bool 字节**
//! 决定。`event_layout_truth.jsonl` 的事件 62 和 Linux `0x4f9d52` 的受控输入确认
//! `GameInfo + 0x3e` 为 `locked`，所以 [`RoomEntry::join_enabled`] = `!locked`。〔观测〕
//!
//! # Join 先投递，下一次 process 再连接
//!
//! 给 JoinButton 挂的处理器是一个 **56 字节的 boxed 闭包**（`0x4513b0` 的
//! `__rust_alloc(0x38, 8)`），环境正好是
//! `{ sender: Sender<SocketAddr>（16 B）, addr: SocketAddr（32 B）, container: ptr（8 B） }`。
//! 它被 push 进一个 `Vec<Box<dyn FnMut(&str)>>`（元素是 16 B 的 fat pointer，
//! push 代码在 `0x4513e4`–`0x451410`）。闭包本体在 arm64 **`0x449124`**（264 B，就是
//! `.symtab` 里 `update_game_list::{{closure}}::{{closure}}` 那一条）：
//!
//! ```text
//! 0x449174  container+0x128 . get_game_info(&env.addr)   // 先查 LAN 表
//! 0x449188  container+0x240 . get_game_info(&env.addr)   // 再查 broker 表
//!           都没有 → 直接返回（这一行已经不是房间了）
//!           u16 tag = 记录+0x18；tag == 2 → 不投递
//! 0x4491d8  env.sender.send(记录+0x18 起的 32 字节)        // = SocketAddr
//! ```
//!
//! 〔观测〕按下时先查 LAN，未命中再查 Global。释放目录借用后投递查到的地址。
//! `0x4f90d8..0x4f926c` 在下一次 `process` 中逐个交付。实测连续投递两次触发两次
//! `0x5159a0` 入口，将同一地址合并的逻辑未见于该通道。见 `tools/room_list_oracle.py`。
//! Linux `0x3fba00` 在通道为空和断开时分别返回 `02 00 00` 和 `02 00 01`，
//! `process` 比较前两个字节。接收到错误状态时均退出循环。
//!
//! # 排序：**没有排序**
//!
//! * `process`（14524 B / x86 跨度 16640 B）里 **0 处** `sort*`，也**没有** `BTreeMap`。
//! * 行的**插入顺序** = 源表 `HashMap<SocketAddr, …>` 的迭代顺序；
//!   行的**显示顺序** = `VBoxContainer` 子节点顺序 = `add_child` 的顺序。
//! * `HashMap` 默认 hasher 是 `RandomState`（每进程随机种子）⇒ 同一张房间表，
//!   **两次启动的显示顺序可以不同**。〔推断：只证到"没有排序 + 顺序来自 hash 迭代"，
//!   跨进程顺序变化未做运行时对拍〕
//! * **去重**由表本身完成：键是 `SocketAddr`，同一地址只可能有一行
//!   （`self.rows` 也是以 `SocketAddr` 为键的 `HashMap`）⇒ 不存在"重复行"。
//!
//! 对攻略/复现的含义：**大厅里房间的先后顺序不是信息**，不要按顺序写任何结论。
//!
//! # 历史对照，以下六项仅描述已退役的 `client/lan_lobby.gd`
//!
//! | # | 原版（本文证据） | 我们的 `client/` | 影响 |
//! |---|---|---|---|
//! | 1 | 行按 `SocketAddr` 键缓存、**复用**同一节点，刷新 7 个字段（`self+0x38` 的 `HashMap` + `rustc_entry`） | `_rebuild_list()` 整页重建（近期才加每帧 `_sync_list()` 只改文本） | 滚动位置/动画在人数变化时被重置 |
//! | 2 | Join 回调投递地址，由 process 取走 | Join 直接调 `connect_to()` | 时序不同，不能由通道推出去重 |
//! | 3 | 没有地址就没有行（表键就是地址） | 有 4 条**自定**占位行（无地址、不可点） | 占位行已移除 |
//! | 4 | `PlayerCount` 文本是 `"  {n}  "`（前后各两空格） | 直接写数字 | 列宽/对齐的像素差 |
//! | 5 | `locked` → `JoinButton.disabled` | 占位行用 `mouse_filter = IGNORE` 代替"不可点" | 语义相近、实现不同 |
//! | 6 | 无排序 | 无排序 | 一致 |
//!
//! # 当前接线
//!
//! 实机 `GraphwarLanVBox` 直接迭代两个目录，按钮闭包只持发送端、键和后端句柄。
//! 见 `tools/room_list_oracle.py` 和 `tools/room_lookup_oracle.py`。`LanVBoxCore` 供无引擎
//! 的宿主测试使用。`probe_rooms` 通过同一个实机方法投影视图。
```

## Item & Inline Reverse-Engineering Comments

### `L241–L243`

```rust
// ---------------------------------------------------------------------------
// 1. 常量与字面量
// ---------------------------------------------------------------------------
```

### `L245–L246` — const CLASS: &str = "GraphwarLanVBox"

```rust
/// 原版类名。档位：**观测**（arm64 `.symtab` 的 `GraphwarLanVBox`；`docs/02-module-map.md`
/// §16.3 记的短类名 `@0x1c40fd` / `0x1bfcb0`）。
```

### `L249` — const BASE_CLASS: &str = "VBoxContainer"

```rust
/// 基类。档位：**观测**（`.symtab` 里的 `IVBoxContainer::process` / `IVBoxContainer::init`）。
```

### `L252` — const SOURCE_FILE: &str = "src/graphwar_lan_vbox.rs"

```rust
/// 原版源文件名（`panic::Location` 的 `file` 段）。档位：**观测**。
```

### `L255–L256` — const ROW_SCENE: &str = "res://game_room_entry.tscn"

```rust
/// 行场景的路径字面量。档位：**观测**（arm64 `.rodata` `0x19dd52` / x86 `0x1c43e5`；
/// `process` 的 `0x4511a8` / `0x4523cc` 两处 `save_load::load` 传入）。
```

### `L259` — const ROW_SCENE_LEN: u32 = 26

```rust
/// [`ROW_SCENE`] 的字节数（指令里的立即数 `0x1a`）。档位：**观测**。
```

### `L262–L263` — const ROW_SCENE_X86_REFS: [u64; 2] = [0x4f97_ed, 0x4fac_67]

```rust
/// x86 侧引用 [`ROW_SCENE`] 的指令地址（全 `.text` 只有 2 条，都在 `process` 里）。
/// 档位：**观测**（`R_X86_64` RIP 相对操作数穷举）。⇒ 这是 `process` = `0x4f90b0` 的第二条独立证据。
```

### `L266–L267` — const ROOT_NODE_NAME: &str = "GraphwarRootNode"

```rust
/// 从本控件向上找根节点用的名字。档位：**观测**（arm64 `.rodata` `0x198660`，长度 `0x10`=16；
/// `process` `0x450cf8` / `0x450e50` 的 `GraphwarNodes::get_node_by_name(…, name, 16)`）。
```

### `L270–L273` — const ROW_NODE_NAMES: [(&str, u32); 7] = [

```rust
/// 行场景里本模块读的 7 个节点名与指令里的长度。档位：**观测**。
///
/// 顺序 = `process` 里出现的顺序（`JoinButton` 先挂处理器后 `set_disabled`，再房名/人数，
/// 最后 4 个模式图标）。字面量地址见模块头那张表。
```

### `L284–L285` — const JOIN_BUTTON_X86_REFS: [u64; 4] = [0x4f99_42, 0x4f9c_ef, 0x4fad_c1, 0x4fb1_83]

```rust
/// x86 侧引用 `JoinButton` 字面量（`0x1c4394`）的 4 条指令：每分支 2 条
/// （挂处理器 + 设图标/禁用）。档位：**观测**。
```

### `L288–L289` — const PLAYER_COUNT_PAD: usize = 2

```rust
/// 人数文本两侧各补几个空格。档位：**观测**（`0x2020` = 两个 `' '` 写到 `PlayerCount`
/// 文本尾部，`0x4517bc`）和 Linux 标签实参（`room_list_truth.jsonl`）。
```

### `L292` — const SENDER_OFFSET: usize = 0x00

```rust
/// `Sender` 字段偏移。档位：**观测**（见模块头的数据模型表）。
```

### `L295` — const RECEIVER_OFFSET: usize = 0x10

```rust
/// `Receiver` 字段偏移。档位：**观测**（`try_recv(&self+0x10)`）。
```

### `L298` — const BASE_OFFSET: usize = 0x20

```rust
/// `Base<VBoxContainer>` 字段偏移。档位：**观测**。
```

### `L301` — const ROWS_OFFSET: usize = 0x38

```rust
/// 行缓存 `HashMap<SocketAddr, Gd<行>>` 的偏移。档位：**观测**（清理循环 `0x452018`）。
```

### `L304` — const SHOW_GLOBAL_OFFSET: usize = 0x68

```rust
/// `show_global` 标志的偏移。档位：**观测**（`init` 清零、`process` `0x450ed4` 读）。
```

### `L307` — const INSTANCE_SIZE: usize = 0x70

```rust
/// 实例结构总大小。档位：**观测**（`init` 写到 `+0x68` 为止，共 `0x70`）。
```

### `L310–L311` — const DEFAULT_SHOW_GLOBAL: bool = false

```rust
/// `show_global` 的初值：**false = Local 页**。档位：**观测**（`init` `strb wzr,[x20,#0x68]`）；
/// Linux 两张表写入不同房间，false 只显示 LAN 的记录。
```

### `L314` — const ROW_BUCKET_BYTES: usize = 48

```rust
/// 行缓存的桶步长（字节）。档位：**观测**（`0x4514c4` `mov w12,#0x30`；`SocketAddr` 32 + `Gd` 16）。
```

### `L317` — const LAN_BUCKET_BYTES: usize = 0x78

```rust
/// LAN 广播器那张表的桶步长。档位：**观测**（`room_lookup_oracle.py` 的桶布局 `0x78`=120 B）。
```

### `L320–L322` — const ROOT_MODULE_CONTAINER_OFFSET: usize = 0x1668

```rust
/// 根节点里模块容器的偏移。档位：**观测**（`[root+0x1668]`，`process` `0x450e80`）。
/// "它是模块容器"是**推断**：`+0x128` / `+0x240` 两个槽各自接受
/// `GraphwarLanBroadcasterV6::get_game_info` / `GraphwarServerBrokerHandler::get_game_info` 的 `&self`。
```

### `L325–L327` — const ROOT_TEXTURE_LOADER_OFFSET: usize = 0x16a0

```rust
/// 根节点里贴图加载器的偏移。档位：**观测**（`[x1+0x16a0]`，`0x450f94`）；
/// "它是 `GraphwarTextureLoader`"是**推断**（模式 → 贴图的 `HashMap<_, Gd<Texture2D>>`，
/// 桶步长 `0x18`、键比较 1 字节；模块清单里正有 `get_time_mode_texture` 一族）。
```

### `L330` — const CONTAINER_LAN_SLOT: usize = 0x128

```rust
/// 模块容器里 LAN 广播器的槽。档位：**观测**（`0x450f1c`）。
```

### `L333` — const LAN_TABLE_OFFSET: usize = 0x1a0

```rust
/// LAN 广播器里房间表的偏移。档位：**观测**（`0x45218c`）。
```

### `L336` — const CONTAINER_BROKER_SLOT: usize = 0x240

```rust
/// 模块容器里 broker 处理器的槽。档位：**观测**（`0x450edc`）。
```

### `L339` — const BROKER_TABLE_OFFSET: usize = 0x248

```rust
/// broker 处理器里房间表的偏移。档位：**观测**（`0x450f74`）。
```

### `L342–L343` — const CONSUMED_FIELDS: usize = 7

```rust
/// 一个房间记录里本模块读的项数（房名 + 人数 + `locked` + 4 个模式）。
/// 档位：**观测**（7 个节点各取一项）+ `docs/09` §1.1.1 的 9 字段清单。
```

### `L346–L348`

```rust
// ---------------------------------------------------------------------------
// 2. 函数表
// ---------------------------------------------------------------------------
```

### `L350` — struct FunctionEntry

```rust
/// 单条函数的证据记录。
```

### `L353` — `struct FunctionEntry`

```rust
/// **arm64** 2.0.60 的 ELF 虚地址（权威边界来自 `.symtab`）。
```

### `L355` — `struct FunctionEntry`

```rust
/// `.symtab` 给的字节数（arm64 是精确值）。
```

### `L357` — `struct FunctionEntry`

```rust
/// `.symtab` 里的名字（未修饰）。
```

### `L359` — `struct FunctionEntry`

```rust
/// 它引用的 `src/graphwar_lan_vbox.rs` 的 `(line, col)`；`None` = 一个锚都没有。
```

### `L361` — `struct FunctionEntry`

```rust
/// x86 2.0.60 的对位地址；`None` = 没有一对一证据（**不猜**）。
```

### `L363` — `struct FunctionEntry`

```rust
/// 该行的对位档位。
```

### `L367` — enum Link

```rust
/// 跨架构对位。Location 来源另见 `fixtures/name_to_addr.tsv`。
```

### `L370` — `enum Link`

```rust
/// 唯一锚：`(file,line,col)` 两侧一对一。
```

### `L372` — `enum Link`

```rust
/// 另由多端执行确认，Location 可以缺失或存在歧义。
```

### `L374` — `enum Link`

```rust
/// 该锚两侧不是一对一（内联 / macro）⇒ **不替原版挑**。
```

### `L376` — `enum Link`

```rust
/// 没有锚，名字也落不到地址上。
```

### `L380` — const FUNCTIONS: [FunctionEntry; 13] = [

```rust
/// 13 个 `FUNC`（arm64 权威）。档位：地址 / 大小 / 名字 **观测**；x86 列见 [`Link`]。
```

### `L488` — fn function_at(arm64: u64) -> Option<&'static FunctionEntry>

```rust
/// 按 arm64 地址找记录。
```

### `L493` — fn function_named(name: &str) -> Option<&'static FunctionEntry>

```rust
/// 按 **`.symtab` 原名全等** 找记录（不做前缀/模糊匹配）。
```

### `L498` — fn ghidra(x86_vaddr: u64) -> u64

```rust
/// Ghidra / REA 地址（= x86 虚地址 + `0x100000`）。
```

### `L503–L504` — const PROCESS_X86: u64 = 0x4f90_b0

```rust
/// `process` 的 x86 虚地址。档位：**观测**（`fixtures/name_to_addr.tsv` 的唯一锚；
/// 20 个 `(file,line,col)` 与 arm64 侧逐一相同，见 [`PROCESS_ANCHORS`]）。
```

### `L507–L508` — const PROCESS_X86_SPAN: u32 = 0x4100

```rust
/// `process` 在 x86 侧的跨度**上界**（到下一个 Ghidra 函数起点，**≥ 真实大小**）。
/// 档位：**观测**（`analysis/funcstarts_ghidra_va.pkl`）。
```

### `L511` — const PROCESS_ARM64_SIZE: u32 = 14524

```rust
/// `process` 在 arm64 侧的精确字节数。档位：**观测**（`.symtab`）。
```

### `L514–L515` — const PROCESS_ANCHORS: [(u32, u32); 15] = [

```rust
/// `process` 引用的本文件 `(line, col)` 锚（15 个）。档位：**观测**
/// （`panic::Location` 解 `.data.rel.ro`；x86 侧是同一组）。
```

### `L534–L535` — const MODE_BUTTON_ANCHOR_PAIRS: [(u32, u32); 4] = [(122, 123), (127, 128), (132, 133), (13...

```rust
/// 4 组"成对出现"的锚行 —— 正好对应 4 个模式按钮（每对 = 取节点行 + 它的下一行）。
/// 档位：**观测**（锚的行号成对，且 4 组与 4 个模式按钮一一对应）。
```

### `L538–L539` — const ROW_FIELD_ANCHOR_LINES: [u32; 3] = [110, 113, 116]

```rust
/// 3 个"先取节点"的锚行：`JoinButton` / `RoomName` / `PlayerCount`（各出现两次 = 两分支各一次）。
/// 档位：**观测**。
```

### `L542–L545` — const SOURCE_LAST_ANCHOR_LINE: u32 = 174

```rust
/// 本文件行号的**上界**：`process` 锚到 174 行，`init` 在 145 行。档位：**观测**。
///
/// ⇒ `docs/02-module-map.md` §18 A 表里本模块的 `28–135` 是 **2024 版**的数，
/// 2.0.60 的这个文件至少 174 行（`docs/02` 那处需要更新，本文只登记不改表）。
```

### `L548–L550`

```rust
// ---------------------------------------------------------------------------
// 3. 行内容：本模块消费的 `GameInfo` 投影
// ---------------------------------------------------------------------------
```

### `L552–L558` — struct RoomEntry

```rust
/// 一行的内容 = 本模块从房间记录里读出来的 7 项。
///
/// ⚠️ 这**不是** `graphwar_game_info::GameInfo` 的复原（那个模块不在本文件范围内）：
/// 字段名取自线上 9 字段（`docs/09-network.md` §1.1.1），本模块实际只读 7 个
/// （4 个模式 + 房名 + 人数 + 一个 bool）。模式在线上是**字符串**
/// （`"EveryUnit"` / `"NormalFunction"` / `"SequentialTurns"` / `"Timer1m"`，实测取值见
/// `docs/09` §1.3.2），这里保留 `&'static str`，因为图标查表用的就是模式值。
```

### `L561` — `struct RoomEntry`

```rust
/// `room_name`
```

### `L563` — `struct RoomEntry`

```rust
/// `current_player_count`
```

### `L565` — `struct RoomEntry`

```rust
/// `locked`。观测见 `tools/room_list_oracle.py`。
```

### `L567` — `struct RoomEntry`

```rust
/// `axis_mode`（线上字符串）
```

### `L569` — `struct RoomEntry`

```rust
/// `function_mode`
```

### `L571` — `struct RoomEntry`

```rust
/// `turn_mode`
```

### `L573` — `struct RoomEntry`

```rust
/// `time_mode`
```

### `L577–L579` — fn format_player_count(count: u32) -> String

```rust
/// 按原版 `PlayerCount` 标签格式把人数格式化成 `"  {n}  "`（前后各两个 ASCII 空格）。
///
/// 档位：**逐位**（Linux `room_list_truth.jsonl` 中各样本的十进制文本和前后各两个 `0x20`）。
```

### `L586–L588` — fn player_count_text(&self) -> String
- Scope: `impl RoomEntry`

```rust
/// `PlayerCount` 标签的文本：`"  {n}  "`（前后各 [`PLAYER_COUNT_PAD`] 个空格）。
///
/// 档位：**逐位**（见 [`format_player_count`] 的样本范围）。
```

### `L593–L596` — fn join_enabled(&self) -> bool
- Scope: `impl RoomEntry`

```rust
/// `JoinButton` 是否可点 = `!locked`。
///
/// 档位：**观测**（`0x4515a4` 取一个字节 → `0x4515ac` `BaseButton::set_disabled`）
/// 和 Linux `GameInfo.locked` 受控切换。
```

### `L601` — fn mode_keys(&self) -> [&'static str; 4]
- Scope: `impl RoomEntry`

```rust
/// 4 个模式的键，顺序 = 4 个按钮的顺序（axis / function / turn / time）。
```

### `L612–L614`

```rust
// ---------------------------------------------------------------------------
// 4. 一帧的行同步计划（`process` ④⑤ 两步的纯函数版）
// ---------------------------------------------------------------------------
```

### `L616` — enum RowAction

```rust
/// 一个已有行在这一帧要做什么。
```

### `L619` — `enum RowAction`

```rust
/// 缓存里没有这个地址 ⇒ `load` 场景 + `instantiate` + `add_child`（只做一次）。
```

### `L621` — `enum RowAction`

```rust
/// 缓存里有 ⇒ **复用**节点，只刷字段（不重建）。
```

### `L625` — struct FramePlan

```rust
/// 一帧的行计划。顺序即**显示顺序**（`VBoxContainer` 子节点顺序 = `add_child` 顺序）。
```

### `L628` — `struct FramePlan`

```rust
/// 源表顺序**原样**保留的地址序列（不排序、不去重、不按人数排）。
```

### `L630` — `struct FramePlan`

```rust
/// 与 [`FramePlan::order`] 一一对应的动作。
```

### `L632` — `struct FramePlan`

```rust
/// 源表里已经没有的行 ⇒ `queue_free`（`0x452110` / `0x453340`）。
```

### `L636–L642` — fn plan_frame<'a, I>(source_order: I, rows: &HashMap<SocketAddr, u64>) -> FramePlan

```rust
/// 给定"源表的迭代顺序"与"已有行"，算这一帧的计划。
///
/// 复刻 `process` ④⑤ 两步：
/// * ④ 对源表每个地址 `self.rows.entry(addr)`（`0x451108` / `0x452320`）；
/// * ⑤ 对 `self.rows` 里源表已没有的地址 `queue_free`（`0x452018`–`0x452110`）。
///
/// **不排序**（`process` 里 0 处 `sort*`）：`order` 就是传进来的顺序。
```

### `L658` — `fn plan_frame<'a, I>(source_order: I, rows: &HashMap<SocketAddr, u64>) -> FramePlan`

```rust
// 只让 `stale` 自己可复现（它是一个"要删的集合"，不参与显示顺序）
```

### `L667–L669`

```rust
// ---------------------------------------------------------------------------
// 5. 选源：Local / Global
// ---------------------------------------------------------------------------
```

### `L671` — enum Source

```rust
/// 这一帧读哪张表。
```

### `L674` — `enum Source`

```rust
/// `show_global == false`：LAN 广播器（模块槽 `container+0x128`，表在 `+0x1a0`）。
```

### `L676` — `enum Source`

```rust
/// `show_global == true`：broker 处理器（模块槽 `container+0x240`，表在 `+0x248`）。
```

### `L681–L682` — fn from_show_global(show_global: bool) -> Self
- Scope: `impl Source`

```rust
/// `show_global` → 源。档位：**观测**（`0x450ed4` 的分支：非零走 `+0x240`，
/// 零走 `+0x128`）。实测非零时显示 Broker 目录的行。
```

### `L691` — fn slot_offset(self) -> usize
- Scope: `impl Source`

```rust
/// 该源的模块槽偏移（相对模块容器）。
```

### `L699` — fn table_offset(self) -> usize
- Scope: `impl Source`

```rust
/// 该源的房间表偏移（相对模块容器）。
```

### `L708–L710`

```rust
// ---------------------------------------------------------------------------
// 6. 模型：不带 Godot 的 `GraphwarLanVBox`
// ---------------------------------------------------------------------------
```

### `L712` — type RowId = u64

```rust
/// 一行的句柄（Godot 侧是 `Gd<行>`；这里只是一个不透明 id）。
```

### `L715–L718` — struct LanVBox

```rust
/// `GraphwarLanVBox` 的可测模型。
///
/// 只建模**能被证据钉住**的四样东西：Join 通道（`Sender`+`Receiver` 合成一个队列）、
/// 行缓存、`show_global`、可见性闸门。Godot 调用一律不模拟。
```

### `L729–L732` — fn new() -> Self
- Scope: `impl LanVBox`

```rust
/// `IVBoxContainer::init` 的初值：`show_global = false`、行表空、通道空。
///
/// 档位：**观测**（`init` 的 `strb wzr,[x20,#0x68]` + 三条 16 B 清零写）。
/// 可见性不是原版字段（原版每帧问引擎），模型里默认 `true`。
```

### `L743` — fn show_global(&self) -> bool
- Scope: `impl LanVBox`

```rust
/// 当前 `show_global`。
```

### `L748–L751` — fn set_show_global(&mut self, v: bool)
- Scope: `impl LanVBox`

```rust
/// 切换 Local / Global（低层 setter，不清理行缓存；保留给既有单测兼容）。
///
/// 原版切换房间源请用 [`LanVBox::set_room_source`] 或 [`LanVBoxCore::set_room_source`]：
/// 仅当 `show_global` 发生变化时才更新标志并 `queue_free` 清空全部行。
```

### `L756–L762` — fn set_room_source(&mut self, show_global: bool) -> Vec<RowId>
- Scope: `impl LanVBox`

```rust
/// 原版 `GraphwarLanVBox::set_room_source(show_global: bool)` 的纯模型实现（**逐位**）。
///
/// 与 Windows 2.0.60 符号 `GraphwarLanVBox::set_room_source` 及内联到
/// `GraphwarLobbyControl::{show_local_button, show_global_button}` 的机器码逐指令一致：
/// * 若 `self.show_global == show_global`：直接返回空列表，**保留全部现有行不释放**；
/// * 若 `self.show_global != show_global`：写入新的 `show_global`，并对 `self.rows` 中
///   每一行执行 `queue_free`（此处返回待释放的 [`RowId`]）并清空行表。
```

### `L771` — fn source(&self) -> Source
- Scope: `impl LanVBox`

```rust
/// 这一帧用哪个源（= [`Source::from_show_global`]）。
```

### `L776` — fn set_visible(&mut self, v: bool)
- Scope: `impl LanVBox`

```rust
/// 可见性闸门（`process` ②：`is_visible_in_tree()` 为假就整帧不刷）。
```

### `L781` — fn visible(&self) -> bool
- Scope: `impl LanVBox`

```rust
/// 可见性。
```

### `L786–L788` — fn press_join(&mut self, addr: SocketAddr)
- Scope: `impl LanVBox`

```rust
/// 点一下某行的 Join：把地址投进通道（**不**直接连）。
///
/// 这个简化模型收的是已查得的目标地址。按行键重查两张表见 [`LanVBoxCore`]。
```

### `L793–L796` — fn drain_join_requests(&mut self) -> Vec<SocketAddr>
- Scope: `impl LanVBox`

```rust
/// `process` ①：排空通道，返回这一帧要连的地址（顺序 = 投递顺序）。
///
/// 档位：**观测**（`0x450c54` / `0x450d98` 的 `try_recv` 循环 + `0x450d68`
/// `GraphwarBackend::start_client_to_remote_server`）。
```

### `L801` — fn pending_join_requests(&self) -> usize
- Scope: `impl LanVBox`

```rust
/// 通道里还没被取走的请求数（测试用）。
```

### `L806` — fn sync_rows(&mut self, source_order: &[SocketAddr]) -> FramePlan
- Scope: `impl LanVBox`

```rust
/// `process` ②–⑤：不可见就返回空计划；否则按源表顺序建 / 复用行，并给出要删的行。
```

### `L829` — fn row_count(&self) -> usize
- Scope: `impl LanVBox`

```rust
/// 当前行数。
```

### `L834` — fn row_of(&self, addr: &SocketAddr) -> Option<RowId>
- Scope: `impl LanVBox`

```rust
/// 某地址的行 id（没有则 `None`）。
```

### `L840–L842`

```rust
// ---------------------------------------------------------------------------
// 6b. 宿主驱动的完整原版核心（`LanVBoxHost` + `LanVBoxCore`）
// ---------------------------------------------------------------------------
```

### `L844–L848` — struct RoomSnapshot

```rust
/// `GraphwarLanVBox::process` 与 `JoinButton` 闭包从 `GameInfo` 中读取的完整房间快照。
///
/// 诊断投影只包含要显示的字段和可选目标地址：
/// `room_name`、`address: Option<SocketAddr>`、`current_player_count: u32`、
/// `function_mode`、`turn_mode`、`locked`、`axis_mode`、`time_mode`。
```

### `L853–L854` — `struct RoomSnapshot`

```rust
/// 内存探针把原始判别值 2 表为 None。Linux 与 Android 的网络事件都拒绝
/// null 及缺失字段。实机 GameInfo 继续使用 SocketAddr。
```

### `L864` — fn to_row_view(&self) -> RoomRowView
- Scope: `impl RoomSnapshot`

```rust
/// 生成这一帧要写入行场景 7 个子节点的投影视图。
```

### `L877` — fn player_count_text(&self) -> String
- Scope: `impl RoomSnapshot`

```rust
/// `PlayerCount` 标签文本（`"  {n}  "`，**逐位**）。
```

### `L898–L907` — struct RoomRowView

```rust
/// 每帧写入 `res://game_room_entry.tscn` 7 个子节点的精确视图（**逐位**）。
///
/// 原版对新建行与复用行均无条件按以下顺序刷新：
/// 1. `JoinButton.set_disabled(join_disabled)`
/// 2. `RoomName.set_text(&room_name)`
/// 3. `PlayerCount.set_text(&player_count_text)`（`"  {n}  "`）
/// 4. `AxisModeButton.set_button_icon(texture_loader[axis_mode])`
/// 5. `FunctionModeButton.set_button_icon(texture_loader[function_mode])`
/// 6. `TurnModeButton.set_button_icon(texture_loader[turn_mode])`
/// 7. `TimeModeButton.set_button_icon(texture_loader[time_mode])`
```

### `L919` — struct LanVBoxFrameSummary

```rust
/// 单帧 [`LanVBoxCore::process`] 的可观测执行摘要（供验收与诊断使用）。
```

### `L922` — `struct LanVBoxFrameSummary`

```rust
/// 第 ① 步从 Join 通道排空并派发到 `start_client_to_remote_server` 的地址序列。
```

### `L924` — `struct LanVBoxFrameSummary`

```rust
/// 本帧是否通过了第 ② 步 `is_visible_in_tree()` 闸门。
```

### `L926` — `struct LanVBoxFrameSummary`

```rust
/// 本帧当前源（LAN 或 Broker）的后端处理器是否存在（`None` 时直接返回，不触碰行表）。
```

### `L928` — `struct LanVBoxFrameSummary`

```rust
/// 第 ④ 步按源表原始迭代顺序新建的行地址。
```

### `L930` — `struct LanVBoxFrameSummary`

```rust
/// 第 ④ 步按源表原始迭代顺序复用的行地址。
```

### `L932` — `struct LanVBoxFrameSummary`

```rust
/// 第 ⑤ 步因 `get_game_info(addr)` 返回 `None` 而 `queue_free` 移除的行地址。
```

### `L936–L937` — trait LanVBoxHost

```rust
/// Godot 宿主桥接 trait：供 Wave 2B/3 把 [`LanVBoxCore`] 挂载到真实
/// `res://lan_lobby.tscn` / `res://game_room_entry.tscn` 节点树上，同时允许纯 Rust 单元测试完整验证。
```

### `L939` — type RowHandle
- Scope: `trait LanVBoxHost`

```rust
/// 行节点句柄类型（纯测试可用 `RowId`，Godot 侧可用 `Gd<Node>`）。
```

### `L942` — fn is_visible_in_tree(&self) -> bool
- Scope: `trait LanVBoxHost`

```rust
/// `CanvasItem::is_visible_in_tree()`（`process` 第 ② 步）。
```

### `L945` — fn start_client_to_remote_server(&mut self, addr: SocketAddr)
- Scope: `trait LanVBoxHost`

```rust
/// `GraphwarBackend::start_client_to_remote_server(&addr)`（`process` 第 ① 步）。
```

### `L948–L951` — fn lan_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>>
- Scope: `trait LanVBoxHost`

```rust
/// 读取 LAN 广播器当前房间表（原始迭代顺序，**无排序**）。
///
/// 返回 `None` 表示 `backend.lan_broadcaster` 为 `None`：原版直接提前返回，不修改也不清理现有行。
/// 返回 `Some(vec)`（哪怕为空切片）表示广播器存在：原版会执行投影并在第 ⑤ 步清理过期行。
```

### `L954–L956` — fn broker_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>>
- Scope: `trait LanVBoxHost`

```rust
/// 读取 Server Broker 处理器当前房间表（原始迭代顺序，**无排序**）。
///
/// `None` / `Some` 语义与 [`LanVBoxHost::lan_rooms`] 完全一致。
```

### `L959` — fn get_lan_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot>
- Scope: `trait LanVBoxHost`

```rust
/// `GraphwarLanBroadcasterV6::get_game_info(addr)`（用于第 ⑤ 步 `retain` 与 `JoinButton` 回调）。
```

### `L962` — fn get_broker_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot>
- Scope: `trait LanVBoxHost`

```rust
/// `GraphwarServerBrokerHandler::get_game_info(addr)`（用于第 ⑤ 步 `retain` 与 `JoinButton` 回调）。
```

### `L965–L967` — fn instantiate_room_row(
- Scope: `trait LanVBoxHost`

```rust
/// 仅在 `self.rows` 缺行（`Vacant`）时调用：加载 `res://game_room_entry.tscn`、
/// `instantiate_as()`、`add_child()`，并把 `JoinButton` 回调（携带 `join_tx.clone()` 与 `addr`）
/// 挂到新行的 `JoinButton` 上。
```

### `L974` — fn update_room_row(&mut self, row: &mut Self::RowHandle, view: &RoomRowView)
- Scope: `trait LanVBoxHost`

```rust
/// 无条件刷新行节点里的 7 个子控件（`JoinButton.disabled`、`RoomName`、`PlayerCount`、4 个模式图标）。
```

### `L977` — fn queue_free_row(&mut self, row: Self::RowHandle)
- Scope: `trait LanVBoxHost`

```rust
/// 对被移除或切源清空的行调用 `Node::queue_free()`。
```

### `L981–L984` — struct LanVBoxCore<R = RowId>

```rust
/// 原版 `GraphwarLanVBox` 逻辑核心（逐指令对齐 Linux / Windows / arm64 2.0.60）。
///
/// 持有内部 `Sender`/`Receiver<SocketAddr>` 通道、按键缓存的行表 `HashMap<SocketAddr, R>`、
/// 以及 `show_global: bool`（初值 `false` = Local LAN）。
```

### `L992–L993` — fn post_join(

```rust
/// 0x4f0212..0x4f027b / 0x449174..0x4491d8。只有 LAN 查表未命中才查 Global。
/// 即使 LAN 命中项的目标为空也直接返回。只在点击时重新读取，忽略行上的调试元数据。
```

### `L1011` — fn new() -> Self
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 对应 `IVBoxContainer::init`：建通道、空行表、`show_global = false`（**逐位**）。
```

### `L1022` — fn show_global(&self) -> bool
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 当前 `show_global` 标志（`false` = LAN，`true` = Broker）。
```

### `L1027` — fn source(&self) -> Source
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 当前源枚举。
```

### `L1032` — fn join_sender(&self) -> Sender<SocketAddr>
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 克隆发送端供 `JoinButton` 原生回调捕获（与原版闭包捕获 `mpmc::Sender<SocketAddr>` 一致）。
```

### `L1037` — fn row_count(&self) -> usize
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 当前缓存中的行数量。
```

### `L1042` — fn contains_row(&self, addr: &SocketAddr) -> bool
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 查询某地址是否已有缓存行。
```

### `L1047` — fn row(&self, addr: &SocketAddr) -> Option<&R>
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 获取某地址对应的行句柄只读引用。
```

### `L1052–L1056` — fn set_room_source<H>(&mut self, show_global: bool, host: &mut H) -> bool
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 原版 `GraphwarLanVBox::set_room_source(show_global: bool)`（**逐位**）。
///
/// * 当 `self.show_global == show_global` 时：无操作，返回 `false`，**不释放也不清空现有行**；
/// * 当 `self.show_global != show_global` 时：更新 `self.show_global`，对所有已缓存行调用
///   `host.queue_free_row(row)` 并清空 `self.rows`，返回 `true`。
```

### `L1069` — fn clear_rows<H: LanVBoxHost<RowHandle = R>>(&mut self, host: &mut H)
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 目录关闭时只释放行，保留当前来源。
```

### `L1076–L1082` — fn handle_join_button_click<H>(
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 原版 `JoinButton` 点击闭包（`update_game_list::{{closure}}::{{closure}}`，**逐位**）。
///
/// 按下时实时重查两张源表：
/// 1. 先查 `lan_broadcaster.get_game_info(&addr)`；
/// 2. 若未命中再查 `server_broker_handler.get_game_info(&addr)`；
/// 3. 命中且 `info.address` 为 `Some(target)` 时把 `target` 投进 `join_tx` 并返回 `Some(target)`；
///    若房间已消失或 `info.address` 为 `None`，则不投递并返回 `None`。
```

### `L1094–L1103` — fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary
- Scope: `impl <R> LanVBoxCore<R>`

```rust
/// 原版 `GraphwarLanVBox::process` 的精确五步主流程（**逐位/观测**）。
///
/// 1. **无条件**排空内部 Join 通道并逐条调 `host.start_client_to_remote_server(addr)`
///    （即使控件当前 `!is_visible_in_tree()` 也照样排空）；
/// 2. 检查 `host.is_visible_in_tree()`，不可见则直接返回；
/// 3. 按 `self.show_global` 选择 LAN 或 Broker 源；若对应处理器为 `None`，直接返回且不触碰行表；
/// 4. 按源表原始迭代顺序（**不排序**）执行 `entry(addr)`：缺行才 `instantiate_room_row`（并挂 Join 回调），
///    随后无论新建还是复用都无条件调用 `update_room_row` 刷新全部 7 个字段；
/// 5. 遍历 `self.rows`，按当前活动源调用 `get_game_info(addr)`；返回 `None` 的过期行调用
///    `host.queue_free_row(row)` 并从表中移除。
```

### `L1110` — `impl <R> LanVBoxCore<R> > fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary`

```rust
// 第 ① 步：排空 Join 通道（在 is_visible_in_tree 闸门之前执行）
```

### `L1116` — `impl <R> LanVBoxCore<R> > fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary`

```rust
// 第 ② 步：可见性闸门
```

### `L1122` — `impl <R> LanVBoxCore<R> > fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary`

```rust
// 第 ③ 步：按 show_global 选源；处理器为 None 时直接返回，不清理现有行
```

### `L1133` — `impl <R> LanVBoxCore<R> > fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary`

```rust
// 第 ④ 步：按源表迭代序同步每一行（Vacant 创建并挂回调，Occupied 复用，均刷新 7 字段）
```

### `L1150` — `impl <R> LanVBoxCore<R> > fn process<H>(&mut self, host: &mut H) -> LanVBoxFrameSummary`

```rust
// 第 ⑤ 步：按活动源重查 get_game_info，清理已消失的过期行并 queue_free
```

### `L1175–L1177`

```rust
// ---------------------------------------------------------------------------
// 7. 未知 / 差异（写文档时照抄）
// ---------------------------------------------------------------------------
```

### `L1179` — const UNKNOWNS: [&str; 2] = [

```rust
/// 未解清单。
```

### `L1185` — const CLIENT_DIFF_COUNT: usize = 6

```rust
/// 已退役的 GDScript 大厅比较表行数，仅作历史对照。
```

### `L1188–L1189` — const ORDER_IS_HASH_ORDER: bool = true

```rust
/// 大厅顺序**不是**信息：原版不排序，顺序 = `HashMap` 的迭代顺序。
/// 档位：**观测**（0 处 `sort*`）+ **推断**（跨进程会变）。
```

### `L1226` — `mod tests > fn thirteen_functions_and_ambiguous_ones_stay_unnamed()`

```rust
// 歧义项一个都不许被写成确定值
```

### `L1249` — `mod tests > fn process_size_is_an_upper_bound_not_a_fingerprint()`

```rust
// docs/02 §19：这一版函数被整体重排，大小比只能当上界，不能当判据
```

### `L1271` — `mod tests > fn anchors_match_the_four_mode_button_shape()`

```rust
// docs/02 §18 A 表的 28–135 是 2024 版的数；2.0.60 至少到 174 行
```

### `L1334` — `mod tests > fn frame_plan_keeps_source_order_and_never_sorts()`

```rust
// 故意传一个"倒"的源顺序：计划必须原样保留
```

### `L1344` — `mod tests > fn frame_plan_keeps_source_order_and_never_sorts()`

```rust
// 源表少一条 ⇒ 那一条进 stale，其余顺序不变
```

### `L1364` — `mod tests > fn model_creates_reuses_and_frees_rows()`

```rust
// 同一帧再来一次：行被复用，id 不变
```

### `L1370` — `mod tests > fn model_creates_reuses_and_frees_rows()`

```rust
// b 从源表消失 ⇒ 被清掉，a 留着
```

### `L1376` — `mod tests > fn model_creates_reuses_and_frees_rows()`

```rust
// Global 页换源（同一个行缓存；原版也是同一个 HashMap）
```

### `L1401` — `mod tests > fn join_goes_through_the_channel_and_lands_next_frame()`

```rust
// 按下不等于立刻连：请求还在通道里
```

### `L1404` — `mod tests > fn join_goes_through_the_channel_and_lands_next_frame()`

```rust
// 下一帧 ① 步才排空
```

### `L1408` — `mod tests > fn join_goes_through_the_channel_and_lands_next_frame()`

```rust
// 连点两次就是两条（通道不去重 —— 原版也没有）
```

### `L1431` — `mod tests > fn literals_and_names_are_the_observed_bytes()`

```rust
// x86 侧的字面量引用必须都落在 process 里（独立于"函数大小"的第二条证据）
```

### `L1444` — `mod tests > fn literals_and_names_are_the_observed_bytes()`

```rust
// 两条分支各一条 load，所以正好 2 条
```

### `L1446` — `mod tests > fn literals_and_names_are_the_observed_bytes()`

```rust
// 每分支 JoinButton 两处（挂处理器 + 设图标/禁用）
```

### `L1476` — struct GraphwarLanVBox

```rust
/// Linux 0x4f90b0。字段位置以对象首字节为基准，见 tools/room_list_oracle.py。
```

### `L1505` — `impl IVBoxContainer for GraphwarLanVBox > fn process(&mut self, _delta: f64)`

```rust
// 0x4f90d8..0x4f926c。即使列表已隐藏，已投递的每个地址仍要交付。
```

### `L1521` — `impl IVBoxContainer for GraphwarLanVBox > fn process(&mut self, _delta: f64)`

```rust
// 0x4f93f0 / 0x4fa93b。没有处理器时本帧不会进入 retain。
```

### `L1527` — `impl IVBoxContainer for GraphwarLanVBox > fn process(&mut self, _delta: f64)`

```rust
// 0x4f944e / 0x4fbdd9。LAN 迭代器丢弃接收时间，保留广播源地址作为行键。
```

### `L1557–L1559` — fn update_game_list<'a, I>(
- Scope: `impl GraphwarLanVBox`

```rust
/// Mac v0 的两个 update_game_list::<I>::{closure#0}::{closure#0} 实例分别接收
/// Iter<SocketAddr, GameInfo> 和 Map<Iter<SocketAddr, LanGameInfoInt>, _>。
/// Linux 两张虚表的 FnMut / FnOnce 槽分别为 0x4f01c0 / 0x500070。
```

### `L1584` — `impl GraphwarLanVBox > fn update_game_list<'a, I>(`

```rust
// 0x4f0212..0x4f027b。按点击时的表查地址，释放共享借用后再发送。
```

### `L1607` — `impl GraphwarLanVBox > fn update_game_list<'a, I>(`

```rust
// 仅供客户端检查脚本读取，加入时不读取此元数据。
```

### `L1680` — `mod layout > fn room_list_object_matches_the_live_offsets()`

```rust
// gdext 跟踪调试构建中的类 ID。发行构建的 Gd<Node> 只有指针和实例编号。
```
