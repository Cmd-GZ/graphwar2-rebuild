# [graphwar_setup_control](graphwar_setup_control.md) · Part 2

### `L2179` — fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RankIcon.call("set_texture", texture)`（每行只调一次）。
```

### `L2182` — fn set_player_list_buttons_disabled(&mut self, disabled: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应遍历 `PlayerListContainer` 下全部 `Button` 子孙节点并调 `BaseButton::set_disabled(disabled)`。
```

### `L2185` — fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 更新 4 个模式按钮图标（`Button::set_button_icon`）。
```

### `L2188` — fn set_room_name_editable(&mut self, editable: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RoomNameLineEdit::set_editable(editable)`。
```

### `L2191` — fn set_room_name_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RoomNameLineEdit::set_text(text)`。
```

### `L2194` — fn set_lock_button_icon(&mut self, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `LockButton::set_button_icon(icon_path)`。
```

### `L2197` — fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatButtonSetup` / `ChatButtonPlay` 的 `Button::set_button_icon`。
```

### `L2200` — fn set_play_chat_button_disabled(&mut self, disabled: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatButtonPlay::set_disabled(disabled)`。
```

### `L2203` — fn is_chat_pop_up_visible(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatPopUp::is_visible()`。
```

### `L2206` — fn set_chat_pop_up_visible(&mut self, visible: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatPopUp::set_visible(visible)`。
```

### `L2209` — fn chat_box_clear(&mut self)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::clear()`。
```

### `L2211` — fn chat_box_push_font_size(&mut self, size: i32)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_font_size(size)`。
```

### `L2213` — fn chat_box_push_outline_size(&mut self, size: i32)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_outline_size(size)`。
```

### `L2215` — fn chat_box_push_outline_color(&mut self, rgba: [f32; 4])
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_outline_color(rgba)`。
```

### `L2217` — fn chat_box_push_color(&mut self, rgba: [f32; 4])
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_color(rgba)`。
```

### `L2219` — fn chat_box_append_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::append_text(text)`。
```

### `L2221` — fn chat_box_pop(&mut self)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::pop()`。
```

### `L2224` — fn has_game_ip_label(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// 场景中是否存在 `GameIpLabel`。
```

### `L2226` — fn set_game_ip_label_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `GameIpLabel::set_text(text)`。
```

### `L2228` — fn read_local_ip_config(&self, path: &str) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// 读取 `user://local_ip.config`（文件不存在返回 `None`）。
```

### `L2230` — fn write_local_ip_config(&mut self, path: &str, contents: &str)
- Scope: `trait SetupControlHost`

```rust
/// 覆写 `user://local_ip.config` 并立即关闭（对应 `store_string` + `close`）。
```

### `L2232` — fn probe_local_ip(&self) -> Result<std::net::IpAddr, String>
- Scope: `trait SetupControlHost`

```rust
/// 对应 `local_ip_address::local_ip()`。
```

### `L2236–L2247` — struct SetupControlCore

```rust
/// 原版 `GraphwarSetupControl` 的纯 Rust 状态机与控制器核心（逐位/观测）。
///
/// 全部 9 个缓存/脏标记字节的初值均对齐原版 `init`（Linux / Windows 2.0.60 逐位）：
/// * `prev_axis_mode = EveryUnit` (3)
/// * `prev_function_mode = NormalFunction` (0)
/// * `prev_turn_mode = SimultaneousTurns` (1，匹配 `GameSetup.tscn` 默认图标)
/// * `prev_time_mode = Timer1m` (1，匹配 `GameSetup.tscn` 默认图标)
/// * `prev_locked = false` (0，匹配 `GameSetup.tscn` 默认 `unlock.svg`)
/// * `chat_dirty = false` (0)
/// * `ip_dirty = true` (1)
/// * `prev_is_leader_local = None` (2)
/// * `chat_icon_state = ClosedNoUnread` (0)
```

### `L2270` — fn new() -> Self
- Scope: `impl SetupControlCore`

```rust
/// 对齐原版 `GraphwarSetupControl::init` 构造初始状态（逐位）。
```

### `L2287` — fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]
- Scope: `impl SetupControlCore`

```rust
/// Linux 0x4cf670（观测）。返回三条信号的连接结果供场景检查。
```

### `L2292` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// 1. 3 条 Godot 信号接线（严格按原版顺序：RoomNameLineEdit → self → ChatLineEdit）
```

### `L2302` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// Linux 0x4cf670. Each mode and lock callback captures one backend Rc.
```

### `L2340` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// ChatLineEdit 位于父节点子树（ChatPopUp 下）
```

### `L2346` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// 3. 2 条后端事件订阅
```

### `L2352` — fn on_text_change<H: SetupControlHost>(&mut self, host: &mut H, new_text: &str)
- Scope: `impl SetupControlCore`

```rust
/// Linux 0x4c2990 先写房间名，0x4c29c3 仅在有客户端时转发。
```

### `L2357–L2359` — fn on_visibility_change<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::on_visibility_change`（逐位）。
///
/// 通过 `call_deferred("force_title_update")` 延迟刷新房间名输入框。
```

### `L2364–L2367` — fn force_title_update<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::force_title_update`（逐位）。
///
/// 仅当 `RoomNameLineEdit` 已绑定且 `game_client` 存在时，从 `GraphwarGameStateManager`
/// 读取房间名并写回 `RoomNameLineEdit::set_text`。
```

### `L2375–L2377` — fn on_chat_submitted<H: SetupControlHost>(&mut self, host: &mut H, message: &str)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::on_chat_submitted`（逐位）。
///
/// 客户端存在时发送聊天消息；无论客户端是否存在，只要 `ChatLineEdit` 已绑定就清空输入框。
```

### `L2379–L2380` — `impl SetupControlCore > fn on_chat_submitted<H: SetupControlHost>(&mut self, host: &mut H, message: &str)`

```rust
// 0x4c4649 transfers the whole String. Even an empty submission
// reaches the connection check. 0x4c4676 also clears while offline.
```

### `L2391` — fn enable_play_chat_button<H: SetupControlHost>(&self, host: &mut H, enabled: bool)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::enable_play_chat_button`（逐位）。
```

### `L2398–L2403` — fn on_chat_button_pressed<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ChatButtonSetup` / `ChatButtonPlay` 按下时的原生回调闭包（逐位）。
///
/// * 计算 `new_open = (self.chat_icon_state != Open)`（`0→1`, `2→1`, `1→0`）；
/// * 更新被点击按钮图标为 `new_open` 对应的聊天图标；
/// * 更新 `self.chat_icon_state` 为 `Open` 或 `ClosedNoUnread`；
/// * 若 `ChatPopUp` 已绑定，调用 `set_visible(new_open)`。
```

### `L2424–L2427` — fn on_game_state_info_event(&mut self, event: crate::events::Event, state_byte: u8)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ready` 订阅的 `game_state_info_event` 后端回调（逐位）。
///
/// 断言事件为 `Event::GameStateInfo`（tag 30，否则 panic）；当状态为 `Setup`（1）时
/// 置 `ip_dirty = true`，其它状态忽略。
```

### `L2439–L2443` — fn on_chat_message_event<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ready` 订阅的 `chat_message_event` 后端回调（逐位）。
///
/// 断言事件为 `Event::ChatMessage`（tag 71，否则 panic）；将 `(sender_connection_id, None, message)`
/// 压入 `chat_messages`，置 `chat_dirty = true`；若当前聊天图标态为 `ClosedNoUnread`（0），
/// 同时将 `ChatButtonSetup` 与 `ChatButtonPlay` 图标切换为 `ClosedUnread`（2）并置状态为 2。
```

### `L2481–L2484` — fn connect_entry_buttons<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::connect_entry_buttons`（逐位）。
///
/// 依次为 4 个行按钮挂载原生回调，并在末尾将 `prev_is_leader_local` 置为 `None`（强制下一次
/// 房主门控遍历刷新新建行的按钮禁用状态）。
```

### `L2491–L2494` — `impl SetupControlCore > fn connect_entry_buttons<H: SetupControlHost>(`

```rust
// Linux 0x4c4c20 reads the root at 0x4095a0, then binds the *row's*
// four buttons via 0x4098f0. Each box captures the backend and player_id.
// The root is not a fifth button. See tools/setup_request_oracle.py.
// The order of the vtables differs from the order of the code addresses.
```

### `L2514` — fn update_soldiers<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_soldiers`（逐位）。
```

### `L2542` — fn update_name<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_name`（逐位）。
```

### `L2549` — fn update_rank<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_rank`（逐位）。
```

### `L2556` — fn process<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::process`（9 段完整每帧同步，逐位/观测）。
```

### `L2560` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 1. 两队旧行全部处理完，再重新读取玩家表。
```

### `L2563` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 2. 同步或新建两队玩家行
```

### `L2588` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 3. 房主门控：变化或失效时批量设置 PlayerListContainer 下按钮禁用态
```

### `L2595` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 4. 4 个模式图标差异刷新
```

### `L2614` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 5. RoomNameLineEdit 可编辑态与非房主房间名同步
```

### `L2624` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 6. LockButton 图标差异刷新
```

### `L2634` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 7. ChatBox 倒序富文本渲染（隐藏时仍执行，保证对局中聊天更新）
```

### `L2645–L2646` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// Linux 0x4d5037..0x4d50fc。整次重绘共享颜色表借用。
// 名字只在缓存缺失时查询，颜色始终取当前最小的玩家号。
```

### `L2706` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 8. ChatPopUp 外部隐藏同步（例如切换屏幕把弹窗藏掉后复位两个聊天图标）
```

### `L2722` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 9. GameIpLabel + user://local_ip.config 崩溃金丝雀（无客户端时同样清脏位）
```

### `L2744–L2752` — fn clear_state<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::clear_state`（逐位）。
///
/// 严格按原版顺序：
/// 1. `ChatBox::clear()`；
/// 2. `ChatButtonSetup` 图标复位为键 0；
/// 3. `ChatButtonPlay` 图标复位为键 0；
/// 4. `chat_icon_state = ClosedNoUnread` (0)；
/// 5. `ChatPopUp::set_visible(false)`。
/// 注：原版不清空 `chat_messages` 向量（Linux / Windows 两端逐位核实）。
```

### `L2771` — fn make_chat_toggle_callback<H: SetupControlHost + 'static>(

```rust
/// 构造共享 `SetupControlCore` 的聊天按钮切换原生闭包（可压入 `GraphwarButton.callbacks`，逐位）。
```

### `L2784` — fn make_game_state_event_callback(

```rust
/// 构造 `game_state_info_event` 后端订阅闭包（tag 30，逐位）。
```

### `L2793` — fn make_chat_message_event_callback<H: SetupControlHost + 'static>(

```rust
/// 构造 `chat_message_event` 后端订阅闭包（tag 71，逐位）。
```

### `L2807–L2823` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 11. 原版节点类 `GraphwarSetupControl`（T63 从 `src/_scaffold/graphwar_setup_control_class.rs` 搬回）
// ---------------------------------------------------------------------------
//
// 原版把 `#[derive(GodotClass)]` 的 struct 与方法体**写在同一个 `graphwar_setup_control.rs` 里**，
// 证据是 `panic::Location`：`_::__init::__inner_init 0x4bcc60` 落本文件 `46:10`
// （`fixtures/name_to_addr_v2.tsv` 唯一锚），`ready 0x4cf670`/`on_text_change 0x4c27f0`/
// `on_chat_submitted 0x4c44b0`/`force_title_update 0x4c4850`/`connect_entry_buttons 0x4c4c20`
// 的 Location 也全落本文件。我方原来把「纯逻辑」与「节点类」拆在两个文件里 —— 是我方分层，
// 不是原版的（`AGENTS.md` §4）。T57 §104.0 点名的「装着原版模块方法体的 `*_class.rs` 只剩 2 个」
// 就是本文件与 `graphwar_ad_switch_class.rs`，T63 把这两个都搬完了。
//
// **本仓唯一的结构差异（诚实登记）**：原版整个 crate 都是 gdext 扩展，不需要 `cfg`；本仓
// `cargo test`（不带 `gdext-bindings`）必须能编 ⇒ 这一层挂在
// `#[cfg(feature = "gdext-bindings")] mod node_class` 下，由 `pub use node_class::*;`
// 抬平对外路径 ⇒ `crate::graphwar_setup_control::GraphwarSetupControl` 与原版一致。
//
```

### `L2886` — `mod node_class`

```rust
// T72 归一：`join_text` 的唯一实现在 `_scaffold/api.rs`（原版没有这个助手）。
```

### `L2891–L2894` — const ALL_GET_NODE_NAMES: [&str; 11] = [
- Scope: `mod node_class`

```rust
/// 原版 `FN_SETUP_WIRING` 里 `get_node` 的 11 个名字（`0x19ea20`…`0x1c39fe`）。
///
/// 本文件只**建**其中 3 个有连接的（见 [`STUB_NODE_NAMES`]）；另外 8 个名字留在这里
/// 是为了让"我们建了哪几个"可核对，不是"原版只有 3 个"。
```

### `L2909` — const STUB_NODE_NAMES: [&str; 3] = ["RoomNameLineEdit", "ChatPopUp", "ChatLineEdit"]
- Scope: `mod node_class`

```rust
/// 本文件真的建出来的替身节点（**我方选择**：只建有连接的那几个）。
```

### `L2912–L2914` — struct GraphwarSetupControlStateMarker
- Scope: `mod node_class`

```rust
/// GameSetup 这一屏的控制器。
///
/// 值全在 [`SetupOptions`] / `Vec<PlayerEntry>` 里（纯逻辑）；本结构只做"信号 → 纯逻辑 → 信号"。
```

### `L2917` — struct GraphwarSetupControl
- Scope: `mod node_class`

```rust
/// GameSetup 这一屏的控制器（`Control` 子类）。
```

### `L2922` — `mod node_class > struct GraphwarSetupControl`

```rust
/// Linux 0x4cf440、Android 0x4cccd8。两个 PackedScene 随节点存活。
```

### `L2925` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 四格模式（`GameInfo` 的 4 个字段）。
```

### `L2928` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 玩家条目（原版由 `FN_TEAM_LIST_REBUILD` `0x4d3180` 重建）。
```

### `L2931` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 房间名（`RoomNameLineEdit.text_changed` 来的）。
```

### `L2934` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 独立测试记录的标题。实机 `force_title_update` 另写房名输入框。
```

### `L2937` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 聊天记录（[`ChatMessage`] 的落点）。
```

### `L2940` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 独立信号测试的图标键。真场景直接给两个缓存的 GraphwarButton 写贴图。
```

### `L2943` — `mod node_class > struct GraphwarSetupControl`

```rust
/// `_ready` 里真连上了几条信号（期望 = 3）。
```

### `L2946` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 没找到 / 连不上的节点名（记账，不 panic）。
```

### `L2949` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 聊天、列表和待刷新标记。信号、后端回调与每帧处理共用这一份。
```

### `L2952` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 挂载到真实场景树时的活体控制器弱引用（独立脚本检查模式下为 `None`）。
```

### `L2963` — struct ChatMessage(pub String)
- Scope: `mod node_class`

```rust
/// 一条聊天消息（`chat_message` 信号的载荷在 GDScript 侧是 `String`）。
```

### `L2995` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarSetupControl`

```rust
/// Linux 0x4cf670。子节点 ready 时场景树已包含兄弟屏和弹窗。
```

### `L3000` — `mod node_class > impl IControl for GraphwarSetupControl > fn ready(&mut self)`

```rust
// 独立信号测试和根节点动态创建的 GameSetup 替身不挂接实机后端。
```

### `L3053` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for GraphwarSetupControl`

```rust
/// Linux 0x4cf2c0 → 0x424c90 → 0x4d3180。隐藏时仍同步聊天与 IP。
```

### `L3063` — fn options_changed(axis: i64, function: i64, turns: i64, time: i64)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、四个 `int` 参数的信号（四格模式整组变了）。
```

### `L3068` — fn start_requested()
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、无参信号（`SetupAction::StartMatch` 时发）。
```

### `L3073` — fn exit_requested()
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、无参信号（返回键）。
```

### `L3078` — fn chat_message(text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、带 `String` 的信号（聊天）。
```

### `L3083` — fn on_text_change(&mut self, text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `RoomNameLineEdit.text_changed` 的落点（原版方法名 `on_text_change`）。
```

### `L3094` — `mod node_class > impl GraphwarSetupControl > fn on_text_change(&mut self, text: GString)`

```rust
// Standalone signal fixture, without a client or a room.
```

### `L3099–L3106` — fn on_visibility_change(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `GraphwarSetupControl.visibility_changed` 的落点（原版方法名 `on_visibility_change`）。
///
/// 原版 **arm64 `0x4c91e4`（140 B）**：`self.base_mut()` → `Object::call_deferred("force_title_update")`
/// （`0x4c9234`；方法名在 `.rodata 0x1a1617`，长度立即数 18 = `0x4c9228 mov w2,#0x12`）。
/// 档位：**观测**（体逐条读完，见 [`setup::FN_ON_VISIBILITY_CHANGE_ARM64`]）。
///
/// 我方差异：原版是 `call_deferred`（下个空闲帧才跑），这里用 `Callable::call_deferred` 保持
/// **同样的延迟语义**，**不**直接 `self.force_title_update()`（那会变成同帧同步调用）。
```

### `L3114–L3116` — fn on_chat_submitted(&mut self, text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `ChatLineEdit.text_submitted` 的落点（原版方法名 `on_chat_submitted`）。
///
/// 提交发出请求。在线时等 `chat_message_event` 回来再更新聊天页。
```

### `L3135–L3143` — fn enable_play_chat_button(&mut self, enabled: bool)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 原版 `GraphwarSetupControl::enable_play_chat_button` —— **arm64 `0x4ca2f4`（76 B）**。
///
/// 语义（**观测**）：`play_chat_button.set_disabled(!enabled)`
/// —— `0x4ca32c eor w1,w19,#1` 决定极性，`0x4ca338 b BaseButton::set_disabled` 是 tail-call。
/// 判空是 gdext `RawGd` 的 niche 检查（`0x4ca2f8 ldr x8,[x0,#0xd8] / cmp #1 / b.ne`）。
///
/// Linux `0x4c5e10` 从 `+0xd8` 读句柄，`+0xe0` 传给 `set_disabled`。
/// `ready` 和两个切换分支的执行观测见 `tools/setup_chat_oracle.py`。
/// 实机场景用缓存的 `ChatButtonPlay`，独立控件测试才在子树中查找。
```

### `L3170` — fn on_chat_button_pressed(&mut self, slot: setup::ChatButtonSlot)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d1f10。原版从按下的按钮捕获目标，立即写该图标与共享可见态。
```

### `L3178` — fn on_chat_message_event(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d2600。原版在后端派发时复制消息，第一次未读才改两个图标。
```

### `L3197` — fn on_game_state_info_event(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d2f70。检查变体，只有收到 Setup 才标记 IP 待刷新。
```

### `L3209` — fn core(&self) -> &setup::SetupControlCore
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 取得内部 Wave 2 纯逻辑核心引用（供 Wave 3 挂载与验收复用）。
```

### `L3214` — fn core_mut(&mut self) -> &mut setup::SetupControlCore
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 取得内部 Wave 2 纯逻辑核心可变引用。
```

### `L3223` — fn update_name<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32...
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_name`（委托给 [`setup::SetupControlCore`]）。
```

### `L3228` — fn update_rank<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32...
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_rank`（委托给 [`setup::SetupControlCore`]）。
```

### `L3233` — fn update_soldiers<H: setup::SetupControlHost>(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_soldiers`（委托给 [`setup::SetupControlCore`]）。
```

### `L3243` — fn connect_entry_buttons<H: setup::SetupControlHost>(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::connect_entry_buttons`（委托给 [`setup::SetupControlCore`]）。
```

### `L3253` — fn process_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 用显式宿主驱动与 IControl::process 相同的 9 段同步。
```

### `L3258` — fn clear_state_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 驱动完整 `GraphwarSetupControl::clear_state` 逻辑。
```

### `L3263` — fn clear_state(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4c1ae0 / arm64 0x4c6878。先清聊天框，再写两枚图标并隐藏弹窗。
```

### `L3269` — `mod node_class > impl GraphwarSetupControl > fn clear_state(&mut self)`

```rust
// 独立信号测试未挂载场景适配器。
```

### `L3284` — `mod node_class > impl GraphwarSetupControl > fn clear_state(&mut self)`

```rust
// 剩余的测试状态只有日志与两个图标键。
```

### `L3289` — fn force_title_update(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 标题：四格的线上名字拼起来（挂载活体控制器后同步刷新 `RoomNameLineEdit` 房间名）。
```

### `L3302–L3304` — `mod node_class > impl GraphwarSetupControl`

```rust
// -----------------------------------------------------------------------
// 内部
// -----------------------------------------------------------------------
```

### `L3306` — fn after_options_changed(&mut self) -> i64
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 四格变了之后：刷标题 + 发 `options_changed`，返回当前轴模式判别值。
```

### `L3315` — `mod node_class > impl GraphwarSetupControl > fn after_options_changed(&mut self) -> i64`

```rust
// 机制 1：类型安全生成器（四个 i64 参数）。
```

### `L3322` — fn emit_start_requested(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：无参信号。
```

### `L3328` — fn emit_exit_requested(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：无参信号。
```

### `L3334` — fn emit_chat_message(&mut self, text: &GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：带 `String` 参数的信号。
```

### `L3345` — fn team_of(raw: i64) -> Team
- Scope: `mod node_class`

```rust
/// `0`/其它 ⇒ 一队；`2` ⇒ 二队。
```

### `L3354–L3355` — `mod node_class`

```rust
// `join_text` **不在这里**（T72 归一，台账 C 档 `join_text`）：见上方 §11 头注第 2 条留下的
// 待办 —— 本轮已办，唯一实现在 `_scaffold/api.rs`（原版没有这个助手）。
```

### `L3357–L3358` — fn cycle_probe() -> (AxisMode, FunctionMode, TurnMode, TimeMode)
- Scope: `mod node_class`

```rust
/// 让 `AxisMode` / `FunctionMode` / `TurnMode` / `TimeMode` 的 `next()` 在编译期被用到
/// （它们只经 `#[func]` 调用，单测里也直接跑一遍）。
```

### `L3369–L3371` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**）
// ---------------------------------------------------------------------------
```

### `L3378` — fn mode_cycles_follow_the_discriminant_order()
- Scope: `mod node_class > mod tests`

```rust
/// 四个模式的循环顺序 = 判别值序（`docs/16` §16：图标 id 序 = 名字表序）。
```

### `L3388` — fn room_defaults_are_the_observed_new_room_game_info()
- Scope: `mod node_class > mod tests`

```rust
/// 新建房间的四格初值（`ROOM_DEFAULT_OPTIONS`，**观测**）。
```

### `L3409` — fn clicking_time_mode_once_and_twice_matches_the_observed_frames()
- Scope: `mod node_class > mod tests`

```rust
/// 按 1 次 / 2 次 `TurnTimeButton` 的标签 —— `docs/16` §2.1.10 的真帧（`01:59` / `02:59`）。
```

### `L3416` — `mod node_class > mod tests > fn clicking_time_mode_once_and_twice_matches_the_observed_frames()`

```rust
// 六档循环回到起点，且无限档没有标签。
```

### `L3421` — fn start_is_silent_until_both_teams_have_someone()
- Scope: `mod node_class > mod tests`

```rust
/// Start 的判据：**两队都有人**才真开始；只有一个队是静默无操作（**观测**）。
```

### `L3437` — fn soldier_count_saturates_at_five_and_zero()
- Scope: `mod node_class > mod tests`

```rust
/// 士兵数饱和在 5 / 0（5 个槽是观测；"到 5 不再涨"是推断）。
```

### `L3451` — fn stub_nodes_are_a_subset_of_the_original_get_node_names()
- Scope: `mod node_class > mod tests`

```rust
/// 11 个 `get_node` 名字里只建了 3 个替身 —— 这个"子集"关系要钉住。
```

### `L3464` — fn team_of_maps_two_to_team_two()
- Scope: `mod node_class > mod tests`

```rust
/// `team_of` 的映射（`0`/其它 → 一队，`2` → 二队）。
```

### `L3477–L3480` — mod godot_host

```rust
/// Wave 3 真 Godot 场景宿主适配层（挂接 `game_setup.tscn` + `chat_pop_up.tscn`，观测）。
///
/// 提供场景节点句柄缓存、RichTextLabel 富文本写入与 `user://local_ip.config` 的
/// `FileAccess` 读写辅助，以及完整实时控制器 [`LiveSetupControl`]。
```

### `L3518` — const DEFAULT_LOCAL_SERVER_PORT: u16 = 35245
- Scope: `mod godot_host`

```rust
/// 默认本地局域网服务端展示端口（用于 `GameIpLabel` 与本机房间广播）。
```

### `L3521` — const TEAM1_PALETTE: [[u8; 3]; 6] = [
- Scope: `mod godot_host`

```rust
/// 两队 6 色调色板（对应客户端展示与聊天发送者颜色）。
```

### `L3543` — struct GodotSetupSceneNodes
- Scope: `mod godot_host`

```rust
/// `game_setup.tscn` + `chat_pop_up.tscn` 上与原版结构体字段一一对应的 Godot 节点句柄集合。
```

### `L3564–L3566` — fn bind_from_scene(setup_control: &Gd<Control>) -> Self
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 原版从场景树的根查找。ChatPopUp 与 GameSetup 是兄弟节点。
/// Linux 的按钮查找指定 GraphwarButton，队伍栏指定 VBoxContainer，
/// 玩家列表指定 HBoxContainer。类型过滤发生在遍历途中。
```

### `L3590` — fn bound_summary(&self) -> SetupBoundNodes
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 生成供 [`super::SetupControlCore`] 使用的绑定摘要。
```

### `L3607` — fn set_mode_button_icon(
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置模式按钮图标。
```

### `L3625` — fn set_lock_button_icon(&mut self, icon_path: &str, loader: &GodotTextureLoader)
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置锁按钮图标。
```

### `L3635` — fn set_chat_button_icon(
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置聊天按钮图标。
```

### `L3651` — fn set_player_list_buttons_disabled(&self, disabled: bool)
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 递归禁用/启用 `PlayerListContainer` 下的全部 `Button` 子孙节点。
```

### `L3661` — fn rgba_to_color(rgba: [f32; 4]) -> Color
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 将富文本颜色数组转换为 Godot `Color`。
```

### `L3667–L3668` — fn resolve_setup_texture(
- Scope: `mod godot_host`

```rust
/// 优先从已饿汉加载的 `GodotTextureLoader` 内存表中按路径取贴图，
/// 兼容 `res://hats//no_hat.svg` 双斜杠与 `res://assets/*.ctex` 回退。
```

### `L3703` — fn read_local_ip_config(path: &str) -> Option<String>
- Scope: `mod godot_host`

```rust
/// 读取 `user://local_ip.config` 金丝雀文件（`FileAccess::open(..., READ)`）。
```

### `L3711` — fn write_local_ip_config(path: &str, contents: &str)
- Scope: `mod godot_host`

```rust
/// 写入 `user://local_ip.config` 金丝雀文件（`FileAccess::open(..., WRITE)` + `store_string` + `close`）。
```

### `L3719` — fn probe_local_ipv4() -> Result<IpAddr, String>
- Scope: `mod godot_host`

```rust
/// 探测本机出站 IPv4 地址（不发送任何网络分组），无默认路由时安全回退至 `127.0.0.1`。
```

### `L3743` — fn find_icon(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<TextureR...
- Scope: `mod godot_host`

```rust
// 0x3acb00 查找图标时先获取 Control，然后由贴图操作要求 TextureRect。
```

### `L3786` — struct LiveSetupAdapter<'a>
- Scope: `mod godot_host`

```rust
/// 供 `SetupControlCore` 在单帧中操作真实场景树与房间状态的适配器。
```

### `L3894` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn subscribe_backend_event(&mut self, event_name: &'static str)`

```rust
// 0x4d0a7b / 0x4d0cde。回调中只访问节点，不二次借用派发中的 Backend。
```

### `L4006` — fn skin_texture_path(&self, name: &str) -> Option<String>
- Scope: `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_>`

```rust
// 原版图标查询用原始资源键。不要把网上收到的键当成路径加载。
```

### `L4033` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn game_name(&self) -> String`

```rust
// Linux 0x4c49a0 / 0x4d4d93，延迟回调也读取此时的客户端。
```

### `L4098` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn bind_entry_button(`

```rust
// 0x4c4dd9, 0x4c4f72, 0x4c50f2, 0x4c5272 all unwrap.
```

### `L4127–L4128` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn set_entry_soldier_slot(`

```rust
// 0x4c33d7/0x4c3789/0x4c3b44 先设可见性。即使隐藏也查表并写命中的贴图。
// 未收到某层或查不到资源时，保留该层原状。
```

### `L4286` — struct LiveSetupControl
- Scope: `mod godot_host`

```rust
/// 挂在真实 `game_setup.tscn` + `chat_pop_up.tscn` + `play_screen.tscn` 上的实时控制器。
```

### `L4299` — fn from_scene(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 由准备页自身初始化。调用方已持有节点可变绑定，不能再次 bind_mut。
```

### `L4342` — fn adapter<'a>(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 节点的 Godot 信号已持有自身的可变绑定，只需借场景句柄。
```

### `L4369` — fn create_local_room(&mut self, server_port: u16)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 离线房间探针。读取本机玩家队列里的 RankRequest，再由段位管理器更新图标。
```

### `L4428` — `mod godot_host > impl LiveSetupControl > fn create_local_room(&mut self, server_port: u16)`

```rust
// 离线房间无后端可派发 Setup。
```

### `L4436–L4437` — fn stop_session(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 结束会话。退出和下次连接期间仍保留隐藏的玩家行。
/// 准备页可见后 process 才调用 remove_old_players（见 tools/host_scene.py）。
```

### `L4445` — fn sync_from_live_client(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 从权威实时 `LiveGameClient` 同步玩家行、模式、锁态、房名、段位与连接地址。
```

### `L4491–L4492` — `mod godot_host > impl LiveSetupControl > fn sync_from_live_client(`

```rust
// GameNameInfo 可以携带空名。房主的输入框只在 visibility_changed
// 触发的延迟刷新中重读，其他玩家每帧由 process 同步。
```

### `L4496` — `mod godot_host > impl LiveSetupControl > fn sync_from_live_client(`

```rust
// 0x4d3180 的四个查询各自保留未命中，直到相应的 Info 到达。
```

### `L4515` — fn force_title_update(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::force_title_update`。
```

### `L4522` — fn push_chat_message(&mut self, sender_connection_id: u32, message: String)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 本地探针注入。线上消息由后端直接派发到节点。
```

### `L4529` — fn toggle_chat(&mut self, slot: ChatButtonSlot)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 切换聊天弹窗与聊天图标态（支持程序化命令 `toggle_chat` 与原生按钮回调）。
```

### `L4536` — fn toggle_lock(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// Programmatic lock_game command. Native presses use the ready closure.
```

### `L4543` — fn clear_state(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::clear_state`（退出房间时清空聊天视图、复位双图标并隐藏弹窗）。
```

### `L4551` — fn enable_play_chat_button(&mut self, enabled: bool)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::enable_play_chat_button`。
```

### `L4558` — fn is_leader_local(&self) -> bool
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::is_leader_local`。
```

### `L4575` — fn snapshot_dict(&self) -> VarDictionary
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 导出给过渡层 `/root/App.state` 及验收探针的房间状态字典。
```

### `L4650` — struct FakeEngine
- Scope: `mod f3_landing_tests`

```rust
/// 一个记录型的假引擎：把每次调用按顺序记下来，值都透传。
```

### `L4682` — struct FakeModules
- Scope: `mod f3_landing_tests`

```rust
/// 假模块容器，表查找按构造给值。
```

### `L4707` — fn f3_anchor_table_is_self_consistent()
- Scope: `mod f3_landing_tests`

```rust
/// FDE 表逐条自洽：`fde_hi - fde_lo == size`，且 9 条地址互不相同。
```

### `L4724–L4727` — fn node_name_literal_lengths_match_the_bytes()
- Scope: `mod f3_landing_tests`

```rust
/// `.rodata` 字面量的长度必须等于字符串自身长度（**逐位**自校验）。
///
/// 真值：`lea` 目标 + 紧随的 `mov r<n>d,<leg>` 立即数（本轮已用
/// `loc_xrefs.Elf.read(va,len)` 逐条读出来核对过）。
```

### `L4736` — `mod f3_landing_tests > fn node_name_literal_lengths_match_the_bytes()`

```rust
// 0x2f = 47（0x4c20b0 mov esi,0x2f）
```

### `L4740` — fn update_name_asks_for_the_player_name_label()
- Scope: `mod f3_landing_tests`

```rust
/// `update_name` 的节点名必须是 `PlayerNameLabel`（`0x4c1ef3` + 15 字节立即数）。
```

### `L4747` — `mod f3_landing_tests > fn update_name_asks_for_the_player_name_label()`

```rust
// 0x4c1ebe "clone"(5) 先于 0x4c1ef3 get_node
```

### `L4753` — fn update_name_with_empty_name_table_does_nothing_extra()
- Scope: `mod f3_landing_tests`

```rust
/// 空表（`0x4c1f37 cmp qword [r14+0x48],0`）⇒ 不往下走、也不 panic。
```

### `L4762` — fn update_rank_sets_three_texture_layers()
- Scope: `mod f3_landing_tests`

```rust
/// `update_rank` 的 `set_texture` 必须**恰好 3 次**（`0x4c235f`/`0x4c2509`/`0x4c2639`）。
```

### `L4773` — fn update_soldiers_walks_the_four_icon_names_in_order()
- Scope: `mod f3_landing_tests`

```rust
/// `update_soldiers` 取的容器与 4 个图标名（顺序 = `.rodata` 顺序）。
```

### `L4791` — fn upcast_failure_panics_with_the_binary_message()
- Scope: `mod f3_landing_tests`

```rust
/// `upcast_ref` 失败 ⇒ 原版走 `MSG_UPCAST_FAILED` 的 panic 臂（`0x4c208a`）。
```

### `L4800–L4803` — fn clear_state_clears_chat_log_and_resets_both_icon_keys()
- Scope: `mod f3_landing_tests`

```rust
/// `clear_state` 的**纯逻辑**部分：聊天日志清空 + 两个图标键复位到 `0_u8`。
///
/// 期望值来自指令：`0x4c1b46`/`0x4c1c98` 的 `mov byte [rsp+0x18],0`（键 = 0），
/// `+0xc0`/`+0xe0` 两个按钮字段（`0x4c1c3f`/`0x4c6adc`）。
```

### `L4813` — `mod f3_landing_tests > fn clear_state_clears_chat_log_and_resets_both_icon_keys()`

```rust
// 偏移与键值都是指令证据，不许改。
```

### `L4816` — `mod f3_landing_tests > fn clear_state_clears_chat_log_and_resets_both_icon_keys()`

```rust
// 幂等：已经空了再清一次也不 panic。
```

### `L4821–L4827` — fn arm64_only_hand_written_methods_keep_their_symbol_evidence()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`clear_state` / `enable_play_chat_button` / `on_visibility_change` 三条**只在 arm64
/// 2.0.60 里有真名**的手写方法 —— 地址与 `st_size` 都来自 `.symtab`（观测），不许改。
///
/// 复算：
/// ```bash
/// readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | grep -E 'clear_state|enable_play_chat_button|on_visibility_change'
/// ```
```

### `L4836` — `mod f3_landing_tests > fn arm64_only_hand_written_methods_keep_their_symbol_evidence()`

```rust
// 76 B 是本模块 52 条里最小的一条（`fixtures/gap_setup.tsv` 里 `arm64_size` 列的最小值）
```

### `L4841–L4844` — fn deferred_title_update_name_matches_the_rodata_literal()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`on_visibility_change` 的 `call_deferred` 方法名 = `.rodata 0x1a1617`，长度 **18**。
///
/// 期望值来自指令：`0x4c9228 mov w2,#0x12`（= 18）+ 该地址的字节（`force_title_update`）。
/// 复算：`python3 -c "d=open('.reference/steam/android-2.0.60/libgraphwarrust.so','rb').read(); print(d[0x1a1617:0x1a1617+18])"`
```

### `L4851–L4854` — fn enable_play_chat_button_polarity_is_inverted()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`enable_play_chat_button` 的极性 —— arm64 `0x4ca32c eor w1,w19,#1` ⇒ `!enabled`。
///
/// 这条断言能挡住"写成 `set_disabled(enabled)`"的那类镜像错误（本项目的 `update_sprite` 漏 `k`
/// 就是同一类 bug，见 `docs/06-verification.md` (6-58)）。
```

### `L4861–L4864` — fn play_chat_button_node_name_is_from_the_get_node_table()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`play/chat` 按钮的节点名是 11 个 `get_node` 串表里的那一项（`观测`）；绑定是推断。
///
/// ⚠️ `ALL_GET_NODE_NAMES` 住在 `mod node_class`（gdext 壳，`cfg(feature = "gdext-bindings")`）
/// ⇒ 这条断言也**只能**在打开该 feature 时跑（否则它不可见）。它同时是对 `pub use` 抬平的检查。
```

### `L4875` — fn macro_generated_and_unknown_entries_keep_their_instruction_evidence()
- Scope: `mod f3_landing_tests`

```rust
/// 三条宏产物 / 未定名的常量：`.text` 里的内嵌函数指针与 GOT 槽被调者。
```
