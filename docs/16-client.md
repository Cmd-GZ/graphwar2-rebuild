# 16 · 客户端（Godot 4.7 重建）

> **本篇解决什么问题**：`client/` 这一半怎么来的、它和内核之间的接缝长什么样、
> 15 个界面各自对齐到什么程度、命中/弹道/障碍/音频/回放/联机在客户端里怎么接、
> 以及**哪些行为是我们自定的**（必须能一条条指出来，不许冒充原版）。
>
> ⚠️ **边界（先读）**：`client/` 是**照 `.tscn` 与真帧重写的仿制品**，不是原版源码。
> 原版的界面控制器是 Rust 模块（在 `.so` 里）。所以"看起来对"**不是**复原证据；
> 客户端自检条数也只是**回归保护**，不是复原证据。

> ⚠️ **条数口径（2026-11-07 深夜审计 / 2026-11-08 复核，先读）**：本篇按**轮次**记录，各节里的
> `cargo test` / `selftest` 条数（`1488` / `1494` / `1499` / `1512` / `1520` / `1584` / `1586` / `1595` …）
> 都是**那一轮当场的读数**，**不是现行基线**。
> **现行基线**：
> `cargo test --offline` **1585 / 0 failed**、`--features gdext-bindings` **1669 / 0 failed**
> —— 这两条是**本轮审计实测**（69 个测试二进制含 doc-tests，`grep '^test result'` 逐行求和）；
> `bash client/run.sh selftest` **709 / 0 failed** —— 这条是**转引** §49.7（本轮未复跑：要 Godot + 已编 `.so` + `--import`）。
> selftest 的前置条件 = `client/assets/` + `examples/serve_match` + 用 `run.sh` 的默认 `XDG_*`；
> 缺资产的机器是 **591 / 2 / 23**、补了 `serve_match` 是 **667 / 2 / 21** —— 这一档是 2026-11-07
> **当轮**读数，本次未复测（旧文里的 `606` 复现不出来）。
> ⚠️ **审计 2026-11-08 改了这里**：原记「1520 / 1595 / 694」，实测已是 **1585 / 1669 / 709**
> （selftest 的 +15 来自 §49.7）。复原进度**不看这些条数**（`AGENTS.md` §0.2）。

> 📦 **§42–§51 已整体搬入 [`archive/156-client-rounds.md`](archive/156-client-rounds.md)**
> （2026-11-08，**内容未改、节号不变**）：逐轮的"接线 / 接节点"记录与逐例表不再占本篇正文 ——
> 索引与仍留在主文档的数字结论见本文 **§42**；上面两处 `§49.7` 也指那个文件。

> **本篇合并自**：

| 原文件 | 内容 | 归档 |
|---|---|---|
| `108-client-rebuild.md` | 客户端总台账 + 自定规则登记 | [`archive/108-client-rebuild.md`](archive/108-client-rebuild.md) |
| `92-ui-inventory.md` | 15/15 界面的**运行时**控件台账 | [`archive/92-ui-inventory.md`](archive/92-ui-inventory.md) |
| `116-kernel-api.md` | GDExtension 手写 FFI 的接缝（坐标系 / ABI / 错误码） | [`archive/116-kernel-api.md`](archive/116-kernel-api.md) |
| `120-hit-test.md` | `GW2Rebuild.hit_test` 接进客户端 | [`archive/120-hit-test.md`](archive/120-hit-test.md) |
| `121-visual-fidelity.md` | 启动画面 / 深绿背景 / 图标与字体 | [`archive/121-visual-fidelity.md`](archive/121-visual-fidelity.md) |
| `137-pixel-fidelity.md` | 像素级保真：给没有真值的屏造真值 | [`archive/137-pixel-fidelity.md`](archive/137-pixel-fidelity.md) |
| `124-ui-geometry.md` | 视口 1600×900 / 去拉伸 / 主题与文案 | [`archive/124-ui-geometry.md`](archive/124-ui-geometry.md) |
| `129-player-screen.md` | PlayerScreen 白卡 / 三页签格数 / 大厅残差 | [`archive/129-player-screen.md`](archive/129-player-screen.md) |
| `130-popups.md` | 七个弹窗与返回按钮的真相 | [`archive/130-popups.md`](archive/130-popups.md) |
| `145-tab-fix.md` | Faces/Hats 动态合成底色 + JoinLevelPopUp 比例 | [`archive/145-tab-fix.md`](archive/145-tab-fix.md) |
| `126-level-obstacles.md` | 关卡障碍的绘制与参与命中 | [`archive/126-level-obstacles.md`](archive/126-level-obstacles.md) |
| `128-audio-client.md` | 音频播放层 / 音量 / 静音 | [`archive/128-audio-client.md`](archive/128-audio-client.md) |
| `133-replay-player.md` | 回放播放器（tick 推进 + 内核重算弹道） | [`archive/133-replay-player.md`](archive/133-replay-player.md) |
| `78-replay-files.md` | 回放文件的位置与格式 | [`archive/78-replay-files.md`](archive/78-replay-files.md) |
| `134-net-client.md` | 客户端联机层（真的能连服务器） | [`archive/134-net-client.md`](archive/134-net-client.md) |
| `139-play-online.md` | PlayScreen 接上联机 | [`archive/139-play-online.md`](archive/139-play-online.md) |
| `135-fire-fx.md` | 三条开火表现（键盘 / 光圈 / 弹道 tick 推进） | [`archive/135-fire-fx.md`](archive/135-fire-fx.md) |
| `140-plane-visual.md` | 准备圈与弹道绘制的画法（扒到代码了） | [`archive/140-plane-visual.md`](archive/140-plane-visual.md) |
| `143-play-flow.md` | 对局流程的六条硬伤 | [`archive/143-play-flow.md`](archive/143-play-flow.md) |

界面**静态属性**的权威来源是恢复出的原版工程（[`20-source-recovery.md`](20-source-recovery.md)）；
坐标系与掩膜在 [`08-plane.md`](08-plane.md)；事件与报文在 [`07-protocol.md`](07-protocol.md)；
关卡数据在 [`10-campaign.md`](10-campaign.md)。证据标记沿用四档。

## 1. 客户端总台账

### 1.1 一页结论

| 项 | 结果 |
|---|---|
| 工程位置 | `gw2-rebuild/client/`（Godot **4.7.2**，与游戏同版本） |
| 界面 | 15/15 能启动、可按原版路由跳转（**行为口径**）。⚠️ **源码口径**：8 份是原版 `.tscn`（逐字节），**7 份仍是 12 行存根 + `.gd::build()` 手搭节点树**（`main_menu`/`player_screen`/`endgame_pop_up`/`confirm_exit_pop_up`/`connecting_pop_up`/`disconnected_pop_up`/`join_ip_pop_up`） |
| 能否启动 | `godot --headless --path client --quit` → **无错误、退出码 0** |
| 能否开一局 | ✅ 设置对局 → 加 Bot → Start → 键盘输入函数 → Fire → 画弹道 → 命中判定 → 结算框 |
| 回归保护 | `bash run.sh selftest` → **717 条全绿**（退出码 0）⚠️ 这是**回归保护，不是复原证据**（`AGENTS.md` §0.2） |
| 节点树导出 | `bash run.sh dump` → 每个节点一行（格式仿 `16-client.md` 的 `@@N` 行，含 pos/size） |
| 逐界面截图 | `bash run.sh shots`（Xvfb + OpenGL）→ 11 张 PNG，用于肉眼核对布局 |
| 游戏资产 | 历史读数「**0 字节**」**已作废**：现 `client/` 里有 **`recovered-src` 的原版 `.tscn`/`.gd`/`.tres` 字节**（截至 2026-11-26：原版 `.tscn` **8 份**、原版 `.gd` 视图脚本 **42 份**，全部逐字节） |
| 界面逻辑归属 | 仍在 Rust（[archive/92-ui-inventory.md](archive/92-ui-inventory.md) §2.3 的脚本分工）；本工程通过 `core_bridge.gd` 这一层接缝调用内核 |
| 弹道 | ~~内核只暴露 `ping()`，所以是界面预览~~ ✅ **已接上**（`16-client.md`）：`client/gw2rebuild.gdextension` 已落地，`GwCore.compute_path()` 的 `source` 现在是 **`kernel`**，PlayScreen 画的就是内核采样器的输出；⚠️ 新增 `.gdextension` 后必须跑一次 `--import` 才会被扫描到 |

三句话：

1. **「形」可以照台账重建，「行为」必须自己写。** 15 个界面的控件树、文本、图标名、选项循环
   都在 `16-client.md`/`104`/`101` 里，够搭出来；但按钮按下之后干什么（原版在 Rust 里）没有任何
   反编译产物，只能按台账的"作用"列重写 —— 这就是 `src/app/app.gd` 的命令总线。
2. **最重要的一个发现（新）**：恢复出的 `.tscn` 里每个按钮都带 `input_text`，
   那串小写标识符就是 **Rust 侧的命令键**（`campaign` / `add_bot_3` / `fire` / `toggle_names`…）。
   本项目把它当成界面与内核之间的**协议**照抄，见 §4。
3. **凡是我们自己定的规则，本文 §7 全部登记**（命中判定、关卡解锁、Bot 分队、聊天、
   回放、内购、广告、ScrollContainer 的取舍…），不允许出现"看起来像原版其实是编的"。

---### 一页结论

| 项 | 结果 | 证据 |
|---|---|---|
| 界面（`ScreensControl` 的直接子节点） | **15 个，全部进入过** | `@@SCR` 行，每个界面至少一次 `visible=1` |
| 场景 `.scn`（游戏本体） | 25 个；**22 个观测到实例化节点**，3 个未观测 | `scene=` 字段（§5） |
| 控件节点（启动态全树） | 858 个节点 / 283 个 `GraphwarButton` / 25 个 `Label` / 4 个 `LineEdit` | `boot_all_screens` 快照 |
| 挂到活动节点上的脚本 | 46 个（`.gdc` 共 105 个，其中 51 个非插件） | `@@N` 第 5 段 |
| `.gdc` 反编译 | **无可用反编译器**（离线检索无 gdsdecomp/GDRE/pip 包）；但我们解开了 `GDSC` 容器与**字符串池**（105/105） | §2 |
| 本仓库对界面的实现 | **0 个控件**——本仓库是 Rust 逻辑库（`GW2Rebuild` RefCounted），没有 Godot 客户端 | `src/_scaffold/gdext_class.rs` |

**最重要的一条结论（推翻了 `06-verification.md` §11–§12 的判断）**：

> 界面**不在** `.gdc` 里。51 个非插件 `.gdc` 里，**绝大多数是"随窗口缩放重算字号/边距"的
> 布局助手**（`_ready` → `size_changed.connect` → 遍历子节点 `add_theme_font_size_override`），
> 按钮点下去发生什么（切屏、加 Bot、开火、连服）**全部由 Rust 的 `GraphwarRootNode` 完成**。
> 证据：启动快照共 **2724 条信号连接**，其中 1851 条是引擎容器内部、846 条是按钮的
> `pressed/button_up/button_down` 自连（282 个按钮 × 3），只剩 **27 条**"人为连接"：
> 12 条广告 + 9 条内购 + **6 条游戏 UI**（`ShowExtraButtons.pressed→_button_pressed`、
> `GraphwarFunctionInput.text_changed→on_text_change` / `text_submitted→on_text_submitted`、
> `RoomNameLineEdit.text_changed→on_text_change`、`ChatLineEdit.text_submitted→on_chat_submitted`、
> `PlayerNameLineEdit.text_changed→on_text_change`）。逐条见 §2.3、§7。

---


## 2. 15/15 界面的运行时台账（摘要）

### 2.1 逐界面台账

> 列义：
> **类型**＝`get_class()`；**文本/图标**＝运行时观测到的 `text`/`icon`/`texture`；
> **作用**＝`观测`（有直接证据）或 `推断`（写明缺什么）；
> **本仓库**＝`❌`＝没有这个控件（我们没有客户端）；`逻辑✅/🔶/❌ src/xxx` 指该控件背后
> 的游戏逻辑在本仓库的复原程度。
> 路径统一省略前缀 `GraphwarRootNode/VBoxContainer/ScreensControl/`。

#### 2.1.1 MainMenu（主菜单）

进入方式：启动即在此。观测快照：全部 39 个（`MainMenu.visible=1` 于 `boot`）。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `MainMenu/MarginContainer/VBoxContainer/MarginContainer/Label` | Label | `Graphwar II` | 标题（`minsize=(64,0)`，字号由 `TitleSize.gd` 调） | ❌ |
| `.../HBoxContainer/MarginContainer/VBoxContainer/PlayButton` | GraphwarButton | `Campaign` | **观测**：点它 → `Campaign.visible=1` | ❌ 控件；关卡生成 逻辑✅ `src/graphwar_level_generator.rs` |
| `.../VBoxContainer/CharacterButton` | GraphwarButton | `Player\n` | **观测**：点它 → `PlayerScreen.visible=1` | ❌ |
| `.../MarginContainer2/VBoxContainer2/LocalButton` | GraphwarButton | `Battle` | **观测**：点它 → `LanLobby.visible=1` | ❌（联机 逻辑✅ `src/server.rs`/`_scaffold/protocol.rs`） |
| `.../VBoxContainer2/ReplayButton` | GraphwarButton | `Replays` | **观测**：点它 → `ReplayLobby.visible=1` | ❌（回放格式 观测✅ `16-client.md`） |
| `.../VBoxContainer2/MarginContainer3/VersionLabel` | Label | `2.0.60` | 版本号（硬编码在场景里；`VersionLabel.gd` 只管字号） | ❌ |
| `.../VBoxContainer/AdContainer` | MarginContainer | — `AdContainer.gd` | 广告位（我们 harness 里是桩 `Ad_holder.gd`） | ❌ |

⇒ 用户口述的"主界面 4 个按钮"**成立且已逐项核对**（Campaign / Player / Battle / Replays）。

#### 2.1.2 Campaign（关卡选择）

进入方式：`MainMenu/PlayButton`。观测快照：`campaign`、`campaign_after_level0`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `Campaign/MarginContainer/VBoxContainer/HBoxContainer/MarginContainer/Label` | Label | `CAMPAIGN` | 标题 | ❌ |
| `.../VBoxContainer/Control/level_0 … level_20` | GraphwarButton ×**21** | `0`…`20` | **观测**：`level_0` 按下 → `JoinLevelPopUp.visible=1`（进关卡预览）。**推断**：每个按钮一个关卡；21 关与用户口述"21 关（0–20）"一致。**缺**：锁定态（`lock.svg` 存在但本进程全部可点，因为本地存档是新的/未锁定状态未知） | ❌ 控件；关卡生成 逻辑✅ `src/graphwar_level_generator.rs`（**只有两种模式**，见 `11-levelgen.md`） |
| `Campaign/.../Control` | Control | — `CampaingLevelsButtons.gd` | **观测（字符串池）**：这 21 个按钮**是脚本运行时 new 出来的**（`GraphwarButton.new()` + `set_name("level_"+str(i))` + `add_child`），不是场景里摆好的 | ❌ |
| `.../HBoxContainer/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton ×2 | icon=`return.svg` | 返回（`ClipButton` 按下无反应，`LongPressButton` 是长按返回；见 §4.11 的同类验证） | ❌ |

#### 2.1.3 JoinLevelPopUp（关卡预览 / 开局确认）

进入方式：`Campaign/.../level_0`。观测快照：`campaign_after_level0`（`visible=1`）。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `JoinLevelPopUp/.../VBoxContainer/LevelTitleLabel` | Label | `Level 0` | 关卡标题（`LevelTitleLabel.gd` 调字号） | ❌ |
| `.../HBoxContainer/MarginContainer/ScrollContainer/LevelDescriptionEdit` | TextEdit | `Write a function of x to hit the …`（观测截断，见下） | 关卡说明（只读文本） | ❌ |
| `.../VBoxContainer/OptionsContainer/AspectRatioContainer/AxisModeButton` | GraphwarButton | icon=`axis_option_*.svg` | 本关的坐标轴模式（图标显示，不可改） | ❌ |
| `.../OptionsContainer/AspectRatioContainer2/FunctionModeButton` | GraphwarButton | icon=`fx_option.svg`/`dx_dy_option.svg` | 本关函数模式 | ❌ |
| `.../OptionsContainer/AspectRatioContainer3/TurnModeButton` | GraphwarButton | icon=`turns_sequential/simultaneous.svg` | 本关回合模式 | ❌ |
| `.../OptionsContainer/AspectRatioContainer4/TimeModeButton` | GraphwarButton | icon=`turn_*.svg` | 本关回合时限（注意：这里叫 **TimeModeButton**，GameSetup 里叫 `TurnTimeButton`） | ❌ |
| `.../HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | `Cancel` | 取消 | ❌ |
| `.../HBoxContainer3/MarginContainer2/GraphwarButton` | GraphwarButton | `Start` | **推断**：开始本关（未按下验证，避免污染存档） | ❌ |

#### 2.1.4 LanLobby（联机大厅：Local / Global）

进入方式：`MainMenu/LocalButton`。观测快照：`lan_lobby_local`、`lan_lobby_global`、
`connect_room__connecting_timeout`（房间列表已填充）。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `LanLobby/.../HBoxContainer/ShowLocalContainer/ShowLocalButton` | GraphwarButton | `Local`（`toggle;checked`） | **观测**：切换按钮，默认选中 | ❌ |
| `.../HBoxContainer/ShowGlobalContainer/ShowGlobalButton` | GraphwarButton | `Global`（`toggle`） | **观测**：按下后 `GraphwarLanVBox` 里出现 **5 个公网房间条目**：`US Room 1`、`US Room 3`、`US Room 4`、`EU Room 1`、`EU Room 2`（注意**没有** `US Room 2`）。⇒ `06-verification.md` §10 里"ShowGlobalButton/ShowLocalButton 用途未知"已解：**是 LAN 大厅的"本地/公网房间列表"开关，不是回放界面** | ❌ 控件；协议 观测✅ `09-network.md` |
| `.../MarginContainer/HBoxContainer/CreateButton` | GraphwarButton | ` Create Game ` | **观测**：→ `GameSetup.visible=1` | ❌ 控件；建房/服务端 逻辑✅ `src/server.rs` |
| `.../MarginContainer/HBoxContainer/JoinButton` | GraphwarButton | ` Join IP ` | **观测**：→ `JoinIpPopUp.visible=1` | ❌ |
| `.../MarginContainer2/VBoxContainer/HBoxContainer/NameContainer/RoomName` | Label | `Room Name` | 列表表头 | ❌ |
| `.../PlayersContainer/RoomName` | Label | `Players` | 列表表头（名字重复，是场景原作者的习惯） | ❌ |
| `.../ModeContainer/GameMode` | Label | `Game Mode` | 列表表头 | ❌ |
| `.../ScrollContainer/GraphwarLanVBox/<房间条目>` | Control（`scene=res://game_room_entry.tscn`） | 每条：`NameContainer/RoomName`=`US Room 1`/`EU Room 1`…、`PlayersContainer/PlayerCount`=`  0  `/`  1  `、`ModeContainer/OptionsContainer/{Axis,Function,Turn,Time}ModeButton` 四个图标、`JoinButtonContainer/JoinButton`=` Join ` | **观测**：公网房间列表条目；Join 按下后**没有**出现 `ConnectingPopUp`（`connect_room` 路由 20 s 超时）⇒ **推断**：公网房间列表来自服务器/缓存，离线时 Join 不发起连接或直接静默失败。**缺**：房间列表的来源（无网络，未抓包验证） | ❌ |
| `.../HBoxContainer/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 返回主菜单 | ❌ |

#### 2.1.5 GameSetup（对局设置）

进入方式：`LanLobby/CreateButton`。观测快照：`game_setup`、`setup_initial`、
`setup_six_bots`（6 个 Bot）、`setup_after_cycle`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `GameSetup/GraphwarSetupControl` | GraphwarSetupControl（Rust） | — | 整个设置界面的 Rust 控件根 | ❌ |
| `.../VBoxContainer/HBoxContainer/RoomName/RoomNameLineEdit` | LineEdit | `Graphwar Game` | 房间名，可编辑（`RoomName.gd` 调字号） | ❌ |
| `.../HBoxContainer/MarginContainer2/ChatButtonSetup` | GraphwarButton | icon=`no_chat.svg` | 打开聊天（图标随"有新消息"变成 `no_chat_new_chat.svg`——**推断**，只在场景里见到两个图标名） | ❌ |
| `.../HBoxContainer/MarginContainer3/LockButton` | GraphwarButton | icon=`unlock.svg` | 房间上锁/解锁（锁图标 `lock.svg`/`unlock.svg`） | ❌ |
| `.../HBoxContainer/MarginContainer4/GhostButton` | GraphwarButton | `         `（空白占位） | 标题占位（`LanLobbyTitle.gd`） | ❌ |
| `.../VBoxContainer/MarginContainer/HBoxContainer/MarginContainer/GameIpLabel` | Label | **`198.18.0.1:36071`** 等（每个进程不同） | **观测：这就是 `game_ip_label`——本机房间的 IP:端口**，`06-verification.md` §10 里标"未查"的一项，现已拿到 | ❌ 控件；端口/握手 观测✅ `09-network.md` |
| `.../OptionsContainer/AxisModeButton` | GraphwarButton | icon=`axis_option_?.svg` | 坐标轴模式，点击循环（§6） | ❌ 控件；对物理无影响 推断✅（`06-verification.md` §14） |
| `.../OptionsContainer/FunctionModeButton` | GraphwarButton | icon=`fx_option.svg`⇄`dx_dy_option.svg` | 函数模式 `NormalFunction`⇄`DiffEqFunction`，点击切换 | ❌ 控件；**逻辑✅** `src/graphwar_path_calculator.rs`（RK4）、`src/graphwar_function_evolutionator.rs`（变量权重） |
| `.../OptionsContainer/TurnModeButton` | GraphwarButton | icon=`turns_sequential.svg`⇄`turns_simultaneous.svg` | 回合模式，点击切换 | ❌ 控件；**逻辑✅** `src/graphwar_turn_manager.rs`+`src/graphwar_shot_calculator/settle.rs`（含同时回合结算 `14-turn.md`） |
| `.../OptionsContainer/TurnTimeButton` | GraphwarButton | icon=`turn_30s/1m/2m/3m/5m/inf.svg` | 回合时限，点击循环（§6） | ❌ 控件；只影响思考时间 |
| `.../OptionsContainer/AddBotButton` | GraphwarButton | icon=`add_bot_option.svg` | **观测**：→ `AddBotPopUp.visible=1` | ❌ |
| `.../MarginContainer/HBoxContainer/StartButton` | GraphwarButton | ` Start ` | **观测**：→ `PlayScreen.visible=1`。**注意**：不加 Bot 直接 Start 会静默无操作（`archive/22-live-game-harness.md` §5.1） | ❌ 控件；开局/回合状态机 **逻辑✅** `src/turnstate.rs` |
| `.../MarginContainer2/ScrollContainer/PlayerListContainer/Team1Container` | VBoxContainer（`scene=res://team1_entry.tscn`） | `Label`=`Team 1` | 队伍 1 列表 | ❌ |
| `.../PlayerListContainer/Team2Container` | VBoxContainer（`scene=res://team2_entry.tscn`） | `Label`=`Team 2` | 队伍 2 列表 | ❌ |
| `.../TeamXContainer/HBoxContainer`（每个玩家一行，`scene=res://team1/2_entry.tscn` 的子结构） | MarginContainer 组合 | 见下 | **玩家行**（每行一个玩家） | ❌ |
| └ `.../HBoxContainer/MarginContainer/PlayerNameLabel` | Label | `user` / `Deep Blue` / `Alpha Zordon` / `ChatGPT` / `Multivac` / `Deep Thought` / `Skynet` / `Agent Smith` | 玩家名 | ❌ |
| └ `.../HBoxContainer/RankIcon` | TextureRect | 玩家 `ranks/rank_0.svg`；Bot `hats/no_hat.svg`（空） | 段位图标 | ❌ |
| └ `.../HBoxContainer/AspectRatioContainer/RemovePlayerButton` | GraphwarButton | icon=`x.svg` | 踢出玩家 | ❌ |
| └ `.../HBoxContainer/AspectRatioContainer2/AddSoldierButton` | GraphwarButton | icon=`plus.svg` | 该玩家**加一个士兵**（多士兵=多命） | ❌ 控件；多士兵生命 **逻辑✅** `src/graphwar_life_manager.rs` |
| └ `.../HBoxContainer/AspectRatioContainer3/RemoveSoldierButton` | GraphwarButton | icon=`minus.svg` | 减一个士兵 | ❌ |
| └ `.../HBoxContainer/AspectRatioContainer4/ChangeTeamButton` | GraphwarButton | icon=`arrow_right.svg`（Team1）/`arrow_left.svg`（Team2） | 换队 | ❌ |
| └ `.../HBoxContainer/SoldierIconContainer/MarginContainer…5` | MarginContainer ×5（`SoldierIconMarginContainer.gd`） | 每个槽 4 个 `TextureRect`：`SkinIcon`=`skins/yellow.svg` 或 `skins/bot_N.svg`、`FaceIcon`=`faces/regular_eyes.svg`/`no_face.svg`、`HatIcon`=`hats/soldier_helmet.svg`/`no_hat.svg`、`EmptyIcon`=`empty_soldier.svg` | **观测**：每个士兵一个槽（**5 个槽**⇒每玩家最多 5 个士兵），空槽显示 `empty_soldier.svg` | ❌ 控件；皮肤系统 `rsc/skins|faces|hats` |
| `.../VBoxContainer/AdContainer` | MarginContainer | — | 广告位 | ❌ |

**观测到的 Bot 名单**（6 档各点一次）：`Deep Blue`、`Alpha Zordon`、`Alpha Zordon`、`Multivac`、
`Deep Blue`、`ChatGPT` —— 名字会重复，**证明名字池与难度不是 1:1**（与 `AI.md` §1 的记载一致：
另有 `Skynet`/`HAL`/`Cleverbot` 等名字）。

#### 2.1.6 AddBotPopUp（加 Bot）

进入方式：`GameSetup/OptionsContainer/AddBotButton`。观测快照：`add_bot_popup`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `AddBotPopUp/.../VBoxContainer/OptionsContainer/AspectRatioContainer/AddBotButton` | GraphwarButton | icon=`skins/bot_0.svg` | 难度档 0 | ❌ 控件；**六档参数表 逻辑✅** `AI.md` §1 / `src/graphwar_function_evolutionator.rs` |
| `.../OptionsContainer/AspectRatioContainer2/AddBotButton` | GraphwarButton | icon=`skins/bot_1.svg` | 难度档 1 | 同上 |
| `.../OptionsContainer/AspectRatioContainer4/AddBotButton` | GraphwarButton | icon=`skins/bot_2.svg` | 难度档 2（**本文件的默认点击目标**） | 同上 |
| `.../OptionsContainer2/AspectRatioContainer/AddBotButton` | GraphwarButton | icon=`skins/bot_3.svg` | 难度档 3 | 同上 |
| `.../OptionsContainer2/AspectRatioContainer2/AddBotButton` | GraphwarButton | icon=`skins/bot_4.svg` | 难度档 4 | 同上 |
| `.../OptionsContainer2/AspectRatioContainer4/AddBotButton` | GraphwarButton | icon=`skins/bot_5.svg` | 难度档 5（**最强**：`endgame6` 用它，31 s 内把玩家打死） | 同上 |
| `.../VBoxContainer/HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | ` Cancel ` | 取消 | ❌ |
| `.../MarginContainer/HBoxContainer/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

> **推断（缺证据）**：`bot_0..bot_5` 图标与 `AI.md` 六档（ChatGPT/Wolfram/Alpha Zordon/
> Multivac/Deep Blue/Deep Thought）的对应关系没有直接观测；只能确认"6 个按钮、6 个图标、
> 加进的 Bot 用对应 `skins/bot_N.svg` 皮肤"。要证实需读 Rust 内部表。

#### 2.1.7 JoinIpPopUp（输入 IP 加入）

进入方式：`LanLobby/JoinButton`。观测快照：`join_ip_popup`、`connect_ip_port__after_join_click`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `JoinIpPopUp/.../HBoxContainer/MarginContainer/Label` | Label | `Ip:` | 提示 | ❌ |
| `.../HBoxContainer/MarginContainer2/JoinIpIpLineEdit` | LineEdit | 空；我们写入过 `10.255.255.1`、`10.255.255.1:12345`、`127.0.0.1:1` | IP 输入（**必须带端口**） | ❌ |
| `.../HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | ` Cancel ` | 取消 | ❌ |
| `.../HBoxContainer3/MarginContainer2/GraphwarButton` | GraphwarButton | `  Join  ` | **观测**：按下 `127.0.0.1:1` → 2 s 内出现 `DisconnectedPopUp`；按下 `10.255.255.1:12345` → 2 s 内出现 `ConnectingPopUp`。**只写 `10.255.255.1`（无端口）时毫无反应**（120 s 超时）⇒ 端口必填，格式 `host:port` | ❌ 控件；握手 **逻辑✅/观测** `09-network.md`、`src/_scaffold/protocol.rs` |
| `.../MarginContainer2/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

#### 2.1.8 ConnectingPopUp（连接中）

进入方式：`JoinIpPopUp` 里 Join 一个**不可达但端口合法**的地址（`10.255.255.1:12345`）。
观测快照：`connect_ip_port__connecting`（`@@WATCHHIT` ms=1915）。

| 控件 | 类型 | 文本 | 作用 | 本仓库 |
|---|---|---|---|---|
| `ConnectingPopUp/.../HBoxContainer/MarginContainer/Label` | Label | `Connecting...` | 提示 | ❌ |
| `.../HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | ` Cancel ` | 取消连接 | ❌ |
| `.../MarginContainer2/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

#### 2.1.9 DisconnectedPopUp（断开）

进入方式：`JoinIpPopUp` 里 Join `127.0.0.1:1`（端口拒绝）。
观测快照：`connect_refused__disconnected`（`@@WATCHHIT` ms=1980）。

| 控件 | 类型 | 文本 | 作用 | 本仓库 |
|---|---|---|---|---|
| `DisconnectedPopUp/.../HBoxContainer/MarginContainer/DisconnectedLabel` | Label | `You have been disconnected.` | 提示 | ❌ |
| `.../HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | ` Ok ` | 确认 | ❌ |
| `.../MarginContainer2/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

#### 2.1.10 PlayScreen（对局）

进入方式：`GameSetup` 加 Bot → `StartButton`。观测快照：`play_screen_t0/t3s/t6s`、
`play_diffeq_t0/t3s`、`play_extra_buttons`、`play_names_toggled`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `PlayScreen/.../PlayMainHBox/LeftControls/LeftButtonGrid` | GridContainer `ButtonGrid.gd` | **18 个** `GraphwarButton` | **左键盘**：`C` `π` `e` `1`…`9` `0` `.` `(` + 三个控制键（icon=`arrow_left_bar.svg` / `arrow_left.svg` / `delete_left.svg`） | ❌ 控件；函数文法 **逻辑✅** `src/math_function/` |
| `.../RightControls/RightButtonGrid` | GridContainer `ButtonGrid.gd` | **18 个** `GraphwarButton` | **右键盘**：`abs` `ln` `√` `sin` `cos` `tan` `*` `/` `exp` `+` `-` `^` `x` `y`(disabled) `)` + icon=`delete_right.svg` / `arrow_right.svg` / `arrow_right_bar.svg` | ❌ 控件；文法 **逻辑✅** `src/math_function/` |
| `.../RightButtonGrid/YButton` | GraphwarButton | `y`，**永远 `disabled`** | **观测**：Normal 与 DiffEq 两种模式下都 disabled。**推断**：与"`y'` 是死特性、DiffEq 只生成 x/y 权重"有关，但**为什么 `y` 也不给按**未知 | ❌ |
| `.../RightControls/HBoxContainer/FireContainer/FireButton` | GraphwarButton | ` Fire! ` | 开火。**`archive/26-harness-control.md` 观测**：`emit_signal("pressed")` 真的发出 `FunctionFireRequest`，随后 `shot_calc/calculate_path` 计数上升（本文件只观测到按钮存在且未 `disabled`，**没有重复验证开火**） | ❌ 控件；**开火链路 逻辑✅** `src/graphwar_shot_calculator.rs`/`graphwar_path_calculator.rs` |
| `.../FireContainer/ClipButton` | GraphwarButton | ` Fire! `（同文本，带 `AnimationRect` 子节点） | 开火按钮的动画层（点击用 `FireButton`） | ❌ |
| `.../LeftControls/LeftTopButtonsContainer/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton ×2 | icon=`return.svg` | 退出对局（**长按**才出确认框，见 §4.11） | ❌ |
| `.../LeftTopButtonsContainer/MarginContainer/ShowExtraButtons` | GraphwarButton `ShowExtraButtons.gd` | icon 由脚本 `set_button_icon(load(...))` 切换（`hide_extra_buttons.svg`/`show_extra_buttons.svg`） | **观测（字符串池）**：切换"附加按钮区"显示，`set_show_extra_buttons(...)` 联动 `plane_container`/`view_function_pad` | ❌ |
| `.../PlaneContainer/ExtraOptionsVBox/ExtraOptionsHBox/ViewFunctionButton` | GraphwarButton | icon=`view_all_functions.svg`/`view_recent_functions.svg`/`view_single_function.svg`（三个候选名都在 `rsc/`） | 查看函数列表（**推断**：图标名三选一，未逐一点击验证） | ❌ |
| `.../ExtraOptionsHBox/ShowNames` | GraphwarButton | **观测** icon=`view_names.svg`（另有 `hide_names.svg`） | 显示/隐藏士兵名字。**观测**：按下前后 `GraphwarPlane/@EntityDrawer@N` 下 4 个名字 `RichTextLabel` 由 `visible=1` 全变 `visible=0` | ❌ |
| `.../ExtraOptionsHBox/MuteButton` | GraphwarButton | **观测** icon=`unmute.svg`（点后推测变 `mute.svg`） | 静音开关（未点击验证） | ❌ |
| `.../ExtraOptionsHBox/ChatButtonPlay` | GraphwarButton | **观测** icon=`no_chat.svg`（有消息时推测变 `no_chat_new_chat.svg`） | **观测**：→ `ChatPopUp.visible=1` | ❌ |
| `.../PlaneContainer/GamePlane/PlaneContainer/GraphwarPlane` | GraphwarPlane（Rust） | — | 战场（Rust 自绘）。子节点：`@AxisDrawer@N`、`@EntityDrawer@N`、`@EffectDrawer@N`、`@Line2D@N` | ❌ 控件；**坐标/掩膜 逻辑✅** `src/plane.rs` |
| `GraphwarPlane/@EntityDrawer@N/@Sprite2D@N` | Sprite2D | `texture=res://skins/yellow.svg`、`faces/regular_eyes.svg`、`hats/soldier_helmet.svg`；Bot 用 `skins/bot_N.svg`、`faces/no_face.svg`、`hats/no_hat.svg` | **观测**：每个士兵 3 个 Sprite2D（皮肤/脸/帽） | ❌ |
| `GraphwarPlane/@EntityDrawer@N/<name_label 实例>` | RichTextLabel（`scene=res://name_label.tscn`） | 名字文本（bbcode，观测到空串时是未填） | 士兵头顶名字 | ❌ |
| `GraphwarPlane/@Line2D@N` | Line2D | — | **观测**：开火后出现（`scene_file_path` 为空 ⇒ **不是** `line_2d.tscn` 实例，而是运行时新建/由 Rust 建） | ❌ 控件；弹道 **逻辑✅** `src/graphwar_path_calculator.rs` |
| `PlayScreen/.../VBoxContainer/HBoxContainer2/GraphwarFunctionInput` | GraphwarFunctionInput（Rust） | `text` = 当前函数串，如 `(1.44*(cos(x)+x))`、`log(exp((12.10/(-19.42/x))))`、`sin((-1.20+x))` | 函数输入框（Rust 自绘，无 LineEdit 子节点）。**观测**：`text` 属性可读 ⇒ 能读到场上显示的函数 | ❌ 控件；解析 **逻辑✅** `src/math_function/` |
| `.../HBoxContainer2/FxContainer/FxLabel` | Label | ` f(x) = `（DiffEq 时同位置显示 `dx/dy` 图标） | 函数前缀提示 | ❌ |
| `.../FxContainer/AspectRatioContainer/FxTextureButton` | GraphwarButton | icon `fx_option.svg`（Normal）/`dx_dy_option.svg`（DiffEq） | **观测**：模式指示图标 | ❌ |
| `.../HBoxContainer2/TimerContainer/TimerLabel` | Label | `02:59`、`01:59`、`00:04`、`00:00` | 回合倒计时。**观测**：按 2 次 `TurnTimeButton` ⇒ 起始 `02:59`（3 分钟档）、按 1 次 ⇒ `01:59`（2 分钟档）；见 §6 | ❌ 控件；时钟 **观测✅** `14-turn.md` |
| `.../HBoxContainer2/OffsetContainer/OffsetLabel` | Label | Normal：` + 2.515 `、` + 0.919 `；**DiffEq：空** | 修正常数显示。**观测**：DiffEq 模式下为空（`+c` 修正不显示/不适用） | ❌ 控件；修正 **逻辑✅** `src/graphwar_shot_calculator.rs` |
| `.../HBoxContainer2/GraphwarFunctionInput`（同上） | — | — | — | — |
| `PlayScreen/.../VBoxContainer/PlayMainHBox/PlaneContainer/GamePlane/PlaneContainer/VBoxContainer/HBoxContainer/ViewFunctionsLabel` | RichTextLabel `ViewFunctionsLabel.gd` | `[outline_size=4][outline_color=black][color=green]player 1: f(x) = 3x+234[/color]…` | 顶部"各玩家当前函数"列表 | ❌ |
| `.../RightControls/HBoxContainer/FireContainer/ClipButton` | — | — | （同上，动画层） | ❌ |

**DiffEq 与 Normal 的运行时差异（观测，`play_diffeq` vs `play`）**：键盘完全一致（含 `y` 仍 disabled）、
`OffsetLabel` 从 `+ 0.919` 变空、`FxTextureButton` 图标 `fx_option.svg`→`dx_dy_option.svg`。
⇒ **界面几乎不区分两种模式**，差异只在 Rust 内的取值/显示。

#### 2.1.11 ConfirmPlayExitPopUp（退出确认）

进入方式：对局里 `LeftTopButtonsContainer/ExitButtonContainer/**LongPressButton**`。
观测快照：`play_exit__confirm_exit_after_longpress`（`visible=1`）。

| 控件 | 类型 | 文本 | 作用 | 本仓库 |
|---|---|---|---|---|
| `ConfirmPlayExitPopUp/.../HBoxContainer/MarginContainer/Label` | Label | `Are you sure you want to exit?` | 提示 | ❌ |
| `.../HBoxContainer3/MarginContainer/GraphwarButton` | GraphwarButton | `  No  ` | 不退出 | ❌ |
| `.../HBoxContainer3/MarginContainer2/GraphwarButton` | GraphwarButton | `  Yes  ` | 退出（**推断**，未点，避免中断已有观测） | ❌ |
| `.../MarginContainer2/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

> **观测细节**：`ExitButtonContainer` 里 `ClipButton` 单击**不弹**确认框，`LongPressButton`
> 单击**弹**。⇒ `LongPressButton` 才是"点一下就走"的入口，`ClipButton` 是动画/长按载体
> （与 `ExitButtonContainer.gdc` 只做字号缩放的事实一致：**退出逻辑在 Rust**）。

#### 2.1.12 ChatPopUp（聊天）

进入方式：对局里 `ExtraOptionsHBox/ChatButtonPlay`（Setup 里是 `ChatButtonSetup`）。
观测快照：`play_chat__play_chat_popup`（`ChatPopUp.visible=1`）。

| 控件 | 类型 | 文本 | 作用 | 本仓库 |
|---|---|---|---|---|
| `ChatPopUp/ChatContainer/ChatContainer2/ChatBox` | RichTextLabel `ChatBox.gd` | 空（无消息时） | 聊天记录。**观测（字符串池）**：`_gui_input` 里点它 → `chat_line_edit.grab_focus()` | ❌ 控件；聊天协议 **观测✅** `09-network.md` |
| `.../ChatContainer2/ChatLineEdit` | LineEdit | 空 | 输入框；`text_submitted → on_chat_submitted`（**观测**：唯一一条指向 GDScript 的 `text_submitted` 连接，属于 `chat_pop_up.tscn` 内联脚本 `GDScript_k8tdp`） | ❌ |
| `.../ChatContainer2/MarginContainer/GraphwarButton` | GraphwarButton | `      `（空白，图标未在 `icon` 属性上） | 发送按钮（**推断**：无 text/icon，靠主题/子节点画） | ❌ |

#### 2.1.13 EndGamePopUp（结算）

进入方式：**必须真的打完一局**。用**档 5 的 Bot**（`OptionsContainer2/AspectRatioContainer4`）
+ 30 s 回合时限，`endgame6` 路由里 31.7 s（首次）/154 s（复跑）后自然出现。
观测快照：`endgame6__endgame_popup`。

| 控件 | 类型 | 文本 | 作用 | 本仓库 |
|---|---|---|---|---|
| `EndGamePopUp/.../VBoxContainer/SelfVictoryLabel` | Label | **`YOU lOST`**（游戏原文如此，小写 l） | 自己的胜负 | ❌ |
| `.../VBoxContainer/TeamVictoryLabel` | Label | `Team 2 Victory!` | 获胜方 | ❌ 控件；胜负判定 **逻辑✅** `src/graphwar_shot_calculator/settle.rs`、`14-turn.md` |
| `.../VBoxContainer/HBoxContainer/VictoryPlayerContainer1 … 10` | MarginContainer ×10 | 每个槽 3 个 `TextureRect`：`SkinIcon`（观测 `skins/bot_5.svg`）、`FaceIcon`（`faces/no_face.svg`）、`HatIcon`（`hats/no_hat.svg`） | 胜利方士兵展示（**10 个槽**⇒最多展示 10 个士兵） | ❌ |
| `.../MarginContainer2/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 关闭 | ❌ |

> 在此之前的两轮尝试（档 2 的 Bot，各等 300 s / 420 s）**都没有出现**结算框
> ⇒ 结算框依赖"真的有人全灭"，不依赖时间。

#### 2.1.14 PlayerScreen（玩家：改名 / 皮肤 / 脸 / 帽子）

进入方式：`MainMenu/CharacterButton`。观测快照：`player_screen`。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `PlayerScreen/.../HBoxContainer/MarginContainer/Label` | Label | `PLAYER OPTIONS` | 标题 | ❌ |
| `.../HBoxContainer3/TabContainer` | TabContainer `PlayerTabContainer.gd` | 3 个页：`SkinsContainer`、`FacesContainer`、`HatsScroll` | 三个分页。**观测（字符串池）**：脚本用 `set_tab_title(i, …)` 设标题；标题字面量不在字符串池 ⇒ 取自子节点 | ❌ |
| `.../TabContainer/SkinsContainer/VBoxContainer/HBoxContainer/SkinsVbox` | VBoxContainer `ShopButtonsSize.gd` | **5 行 × 3 个** `GraphwarButton`（15 个，直接摆在 `SkinsVbox` 里，**不是** `shop_button_entry` 实例） | 皮肤选择网格 | ❌ 控件；皮肤资源 `rsc/skins/` |
| `.../TabContainer/FacesContainer/.../FacesVbox` | VBoxContainer `ShopButtonsSize.gd` | **5 行 × 3 个槽**（15 个），每槽 `Control`（`scene=res://shop_button_entry.tscn`）内含 `GraphwarButton` + **`SkinBackgroundButton`** + `Button` | 脸选择网格。**`SkinBackgroundButton` 就在这里**（`06-verification.md` §10 里点名但没查过的控件） | ❌ |
| `.../TabContainer/HatsScroll/.../HatsVbox` | VBoxContainer `ShopButtonsSize.gd` | 同 Faces 结构，**9 行 × 3 = 27 个** `shop_button_entry` 实例 | 帽子选择网格 | ❌ |
| `.../VBoxContainer/HBoxContainer2/MarginContainer/Label` | Label | ` NAME: ` | 名字标签 | ❌ |
| `.../HBoxContainer2/MarginContainer2/PlayerNameLineEdit` | LineEdit `PlayerNameLineEdit.gd` | `user` | 改名（`text_changed → on_text_change`，Rust 回调） | ❌ |
| `.../VBoxContainer/MarginContainer/AspectRatioContainer/PlayerShowcase` | PlayerShowcase（Rust） | — | 士兵预览（Rust 自绘） | ❌ |
| `.../AspectRatioContainer/SkinBlock/VBoxContainer/Label` | Label | `Unlocking skins also removes all ads` | 广告说明 | ❌ |
| `.../SkinBlock/VBoxContainer/Label2` | Label | `Support the game` | 内购说明 | ❌ |
| `.../SkinBlock/VBoxContainer/HBoxContainer/UnlockButton` | GraphwarButton `UnlockButton.gd` | `Unlock` | 内购解锁 | ❌ |
| `.../AspectRatioContainer/PendingBlock/VBoxContainer/Label` | Label | `Pending...` | 内购挂起状态 | ❌ |
| `.../PlayerScreen/.../ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 返回 | ❌ |

> **`06-verification.md` §10 的"Player 界面从未查过"到此关闭**：改名 LineEdit、三页签、Skins 15 个按钮 /
> Faces 15 个槽 / Hats 27 个槽（`shop_button_entry` 实例共 **42** 个）、`SkinBackgroundButton`、
> `UnlockButton`、`PendingBlock` 全部实测到。

#### 2.1.15 ReplayLobby（回放列表）

进入方式：`MainMenu/ReplayButton`。观测快照：`replay_lobby`（59 个条目，2118 节点）。

| 控件 | 类型 | 文本/图标 | 作用 | 本仓库 |
|---|---|---|---|---|
| `ReplayLobby/.../HBoxContainer/MarginContainer/Label` | Label | `REPLAYS` | 标题 | ❌ |
| `.../ScrollContainer/ReplaysContainer/<条目>` | HBoxContainer（`scene=res://replay_entry.tscn`） | — | 一条回放。**观测**：本机 replay 目录里有 59 个文件，就渲染 59 条 | ❌ 控件；回放格式 **观测✅** `16-client.md`、解析器 `tools/parse_replay.py` |
| └ `.../ScrollContainer/NameContainer/ReplayName` | Label | `2026-11-05 12:48:11` 等（时间戳） | 回放名=**录制时间** | ❌ |
| └ `.../GameNameContainer/GameName` | Label | `Graphwar Game` | 房间/对局名 | ❌ |
| └ `.../ModeContainer/OptionsContainer/{Axis,Function,Turn,Time}ModeButton` | GraphwarButton ×4 | 四个模式图标 | 该局的四个模式 | ❌ |
| └ `.../AspectRatioContainer/PlayReplayButton` | GraphwarButton | 图标未在 `icon` 属性上 | **播放该回放**（未点击验证播放行为） | ❌ 控件；回放重放 逻辑🔶 |
| `.../HBoxContainer/ExitButtonContainer/{ClipButton,LongPressButton}` | GraphwarButton | icon=`return.svg` | 返回 | ❌ |
| `.../VBoxContainer/AdContainer` | MarginContainer | — | 广告位 | ❌ |

---


## 3. 内核接缝：GDExtension 手写 FFI

### 3.1 一页结论

| 项 | 结果 |
|---|---|
| 新方法 | `GW2Rebuild.path_calculate(expr: String, x0: float, y0: float, direction: float) -> Dictionary` |
| 契约来源 | `client/src/core/core_bridge.gd` 文件头（逐字）+ [archive/108-client-rebuild.md](archive/108-client-rebuild.md) §2.3 的接缝契约 |
| 返回 | `{ ok: bool, points: PackedVector2Array, offset: float, error: String }` |
| 坐标系 | **棋盘（平面）坐标**，不是画布像素 —— 依据见 §2 |
| 用的是不是真采样器 | 是。`parse → correction → shifted_tokens → graphwar_path_calculator::calculate`，参数全部取既有常量 |
| `GwCore.calculate_path()["source"]` | **`preview` → `kernel`**（§7.3 有前后对照） |
| `cargo test --offline` | **205 → 218**（+13，全绿） |
| `bash client/run.sh selftest` | **93 passed, 0 failed**（未改任何断言；见 §7.4） |
| 改动的文件 | `src/_scaffold/api.rs`（新增）、`src/_scaffold/gdext.rs`（+3 行）、`src/lib.rs`（+1 行）、`16-client.md`（本文） |
| `client/` 改动 | **0 字节**（含 `client/` 下没有新增 `.gdextension`，见 §8.1） |
| 仍未做 | 命中/掩膜接口、ODE（微分方程）模式、`client/` 侧的扩展描述符 |
| debug / release | 两份 `.so` 的端到端结果**逐位相同**（2471 / 5295 点，弦长一致） |

三条最容易出错的点，先写在前面：

1. **坐标系**：返回棋盘坐标（`|x| ≤ 25`、`|y| ≤ 15`）。若误当像素坐标返回，整条弹道会偏 500/300。
2. **`GDExtensionPropertyInfo.class_name` / `hint_string` 不能传 NULL** —— 4.7.2 会直接解引用，实测 SIGSEGV。
3. **`variant_set_keyed` 不能用** —— 4.7.2 上实测崩溃；造 `Dictionary` 只能用 `variant_call("set")`。

---


#### 3.1.1 坐标系：为什么是棋盘坐标（这一节别跳）


**结论：`points` 用棋盘（平面）坐标，与 `GwCore._preview()` 完全一致。**
档位：**观测**（读调用方源码即可确定，无需推断）。

证据链（三步，都在 `client/` 里，逐行可查）：

1. `client/src/screens/play_screen.gd:454` —— 传进去的是 `active_soldier.pos`，
   而这个 `pos` 与 `GwPlaneView.SOLDIER_RADIUS = 0.8` 同量纲、被 `board_to_screen()` 换算；
   士兵坐标本身来自 `game_state.gd`，取值区间是 `|x| ≤ 25`、`|y| ≤ 15`。
2. `play_screen.gd:460` —— 拿到 `pts` 后**不做任何变换**就 `_plane.set_path(pts, impact, true)`。
3. `client/src/play/plane_view.gd:46-49` —— `board_to_screen(p)` 才做
   `Vector2(size.x*0.5 + p.x*s, size.y*0.5 - p.y*s)`；`s = min(w/50, h/30)`。
   **换算发生在绘制层，不在内核返回值上。**

反面证据（写错了会怎样）：如果内核返回 `px = 20x + 500`、`py = 20y + 300` 的像素坐标，
`board_to_screen()` 会再乘一次 scale 并加一次中心偏移 ⇒ 弹道整条飞出画布。
`05-shot-pipeline.md` §5 也早写过"否则会把像素坐标和游戏单位混在一起"。

实测旁证：`GwCore.calculate_path("sin(x)", Vector2(5,2), 1.0)` 的 `points[0]` 就是 `(5.0, 2.0)`，
点数 2471，弦长 0.0090–0.0105 —— 与 `src/graphwar_path_calculator.rs` 单侧的值一模一样（§7.3）。

**顺带一条界面侧的观察（不是 bug，是接上内核后数字会变）**：
`_preview()` 的修正常数恒用 `c = y0 − f(x0)`（不问方向），而内核用 `c = y0 − f(±x0)`。
所以 team 1（向左）开火时，`OffsetLabel` 从今天起显示的数会和以前不同 —— 内核那个才是对的
（`05-shot-pipeline.md` §2、`10-campaign.md`）。这条属于**预期变化**，不是回归。

---


#### 3.1.2 错误码


| `error` | 触发条件 | 档位 |
|---|---|---|
| `""`（空串） | 成功 | 逐位验证 |
| `start_not_finite` | `x0`/`y0` 是 `NaN`/`±inf` | 逐位验证 |
| `start_out_of_bounds` | `|x0| > 25` 或 `|y0| > 15` | **推断**（见下） |
| `empty_expression` | 词法切不出任何 token（`"@@@"`、`"   "`） | 逐位验证 |
| `undefined_at_start` | 修正常数不是有限数（`sqrt(x)` 在 `x=−1`、`ln(x)` 在 `x=−2`） | 逐位验证 |
| `no_points` | 首点之后再没有被接受的点（越界 / NaN / 100 次二分不收敛） | 逐位验证 |
| `bad_arguments` | 参数个数/类型不对（实测**到不了**这里，见 §3.7） | 观测 |
| `internal_panic` | `catch_unwind` 兜底 | 推断（未触发过；不想触发） |

三条要写清楚的判断：

1. **起点越界**为什么算错误：采样器把 `(x0, y0)` **无条件**塞成首点（`graphwar_path_calculator.rs` 第一行），
   再做逐点边界检查 —— 起点越界时整条曲线在平面外，界面上会画到战场外面去。
   `AGENTS.md` 的硬事实是"越界点在**接受之前**检查"。所以这里在入口先拒。
   档位：**推断**（真二进制在起点越界时是否也拒，未观测；客户端预览分支同样是先判 `|x| ≤ 25`）。
2. **空表达式**：原版**能画** —— 抓包里 `{"function":""}` 的修正文本是 `" + 10.990"`，
   也就是 `f(x) = 0` 的水平直线（`05-shot-pipeline.md` §2）。但既有的 `graphwar_shot_calculator::shot_points` 与 C ABI
   `gw2_shot_points` 都按"空 = 没有点"处理，且客户端在调内核**之前**就把空串拦下了
   （`GwCore.calculate_path` 先 `GwExpr.compile`）。本次保持与既有内核一致：报错。
   **这是一处已知的、有意保留的偏差**，要不要改成"空串 ⇒ 水平直线"见 §8.4。
3. **不收敛**：`graphwar_path_calculator::calculate` 在第 100 次二分仍失败时直接 return，不区分原因；本层也不猜，
   统一归到 `no_points`（只在"一段都没走成"时触发）。半路停下的情况仍然是 `ok: true`，
   只是点少 —— 与真二进制一致（真值夹具里就有这种短曲线）。

---


## 4. 命中判定接进客户端：`GW2Rebuild.hit_test`

### 4.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 新方法 | `GW2Rebuild.hit_test(points, obstacles, soldiers) -> Dictionary` | 逐位验证（`get_method_list` 与“注册成功”日志，§6.3） |
| 返回 | `{ ok, hits, hit_points, first_hit, stop, blocked, error }`（顺序固定） | 逐位验证（单测 `result_shape_is_exactly_the_contract`） |
| 坐标系 | 三个入参全是**棋盘坐标**（`|x|≤25`、`|y|≤15`）；掩膜是**像素**空间，换算只在 `plane::to_pixel` 里做一次 | 逐位验证（§2 三条测试） |
| 用的是不是真规则 | 是。判定本体是 `graphwar_shot_calculator::settle::resolve_points`，`graphwar_shot_calculator::settle::resolve` 也走它 —— **只有一份实现** | 逐位验证（等价性测试 `agrees_with_settle_resolve_on_captured_shots`） |
| `cargo test --offline` | **242 → 258**（+16，全绿） | — |
| `bash client/run.sh selftest` | **93 passed, 0 failed**（内核开 / 关各跑一遍；**未改任何断言**） | — |
| 客户端改动 | `core_bridge.gd` +102/−6，`play_screen.gd` +27/−12（两处函数体，无布局/文案/节点树改动） | — |
| 内核改动 | `src/_scaffold/api.rs`（新增）、`src/graphwar_shot_calculator/settle.rs`（新增一个函数 + `resolve` 改为委托）、`src/_scaffold/gdext.rs`（**+1 行**注册） | — |
| 客户端状态行 | `本轮命中 N 个士兵 ／ 判定来源：kernel|preview ／ <note>` | 观测（§6.2 原文） |
| 仍未确定 | 士兵半径常量的二进制出处、友军伤害、射手免疫的直接证据、同时回合顺序（§7） | — |

三条最容易出错的点，先写在前面：

1. **坐标只换一次**：进参是棋盘坐标、掩膜是像素坐标（`px = 20x+500`、`py = 20y+300`）。
   `hit_test` 里**不做**任何换算，换算在 `plane::is_occupied` / `plane::rasterize` 内部。
   在外面再翻一次就是整体偏 500/300。
2. **障碍与士兵不是一回事**：障碍进掩膜、让弹道**停下**；士兵**不**进掩膜，只在
   "弹道点落在半径内"时判死（`15-target-life.md` 纠正过的建模）。所以 `first_hit` 说的是
   "弹道停在哪一点"，与"谁死"是两件事。
3. **手写 FFI 读 `Packed*Array` 别用 `variant_get_ptr_indexed_getter`**：4.7.2 上实测
   读出来是垃圾（§3.1）。正确做法是 `packed_*_array_operator_index_const`。

---


## 5. 视觉保真：启动画面 / 背景 / 图标（原 121）

### 5.1 一页结论

| # | 问题 | 根因（一句话） | 状态 |
|---|---|---|---|
| ① | 开头出现"Godot 启动画面" | `boot_splash/show_image=false` **只关掉了 logo 图**；引擎仍从建窗到首帧铺一块 `boot_splash/bg_color` 的纯色矩形，而这个键我们**从没写过** → 用的是 Godot 默认 `#242424` 中性灰，闪了 ~1.5 s | ✅ 修好（逐帧验证） |
| ② | 背景是灰色，原版深绿 | `default_clear_color` 写的是我们当初自选的中性灰蓝 `(0.086,0.094,0.11)`；原版是 **`(0.054902,0.145098,0.109804)` = `#0E251C`**，而且那层深绿**确实就是 clear_color**（主菜单场景里没有任何 `ColorRect`/`Panel` 画底）。顺带：按钮/面板的绿色也照原版主题改了 | ✅ 修好（逐位 + 截图） |
| ③ | 大量图标缺失 | `client/` 里从来没有原版图标，`icons.gd` 是**运行时用 SVG 字符串现画**的同语义几何图；观感与原版无关，用户认成"缺图标" | ✅ 改成"从使用者自己的 pck 解出真资产"；**仓库不再含任何自绘图标** |

配套的三条硬规矩（本轮新增，见 §5）：

1. **仓库里没有任何媒体文件**（`.svg/.ttf/.png/.tres/.tscn/.gd/.pck` 一律不入库）。
2. 资产由 `tools/extract_assets.py` 从**使用者自己的 `Graphwar.pck`** 解到 `client/assets/`（gitignore）。
3. 没有资产时**明确报错并给出提取命令**；selftest 允许跑，但**显式跳过并报告**，不假装通过。

---


## 6. 像素级保真：给没有真值的屏造真值（原 137）

### 6.1 一页结论

| # | 屏 | 真值来源 | 改前 | 改后 | 改后 tol>32 |
|---|---|---|---|---|---|
| 1 | MainMenu | 正版二进制 | 0.000% | **0.000%** | 0.000% |
| 2 | Campaign | 正版二进制 | 0.201% | **0.179%** | 0.000% |
| 3 | LanLobby / Local | 正版二进制 | 0.029% | **0.007%** | 0.000% |
| 4 | **PlayerScreen / Skins** | 正版二进制 | **0.490%** | **0.007%** | 0.000% |
| 5 | **PlayerScreen / Faces** | 正版二进制 | **0.977%** | **0.572%** | 0.190% |
| 6 | **PlayerScreen / Hats** | 正版二进制 | **2.282%** | **0.345%** | 0.112% |
| 7 | ReplayLobby | 正版二进制 | 0.384% | **0.362%** | 0.313% |
| 8 | **GameSetup** | **宿主整树（本轮新建）** | **无真值** | **1.330%**（其中 0.592% 是静态场景里不存在的玩家条目） | 0.462% |
| 9 | ConfirmPlayExitPopUp（面板区） | 宿主工程 | 0.042% | **0.042%** | — |
| 10 | JoinIpPopUp（面板区） | 宿主工程 | 0.033% | **0.032%** | — |
| 11 | ConnectingPopUp（面板区） | 宿主工程 | 0.000% | **0.000%** | — |
| 12 | DisconnectedPopUp（面板区） | 宿主工程 | 0.000% | **0.000%** | — |
| 13 | **AddBotPopUp（面板区）** | 宿主工程 | **1.676%** | **0.016%** | — |
| 14 | EndGamePopUp（面板区） | 宿主工程 | 9.604% | 9.797%（**填满后没有真值**，见 §7.3） | — |
| 15 | 返回键矩形（所有屏） | 宿主工程 + 正版二进制 | 4.616%（647 px） | **1.084%**（150 px） | — |

**三句话**：

* 改前那 0.49% **不是抗锯齿玄学**，是两件具体的事：**工程少写了两个渲染键**（`default_texture_filter`
  与 `msaa_2d`，各占一半量级），以及**返回键把同一个箭头画了两遍**（§3.1/§3.2）；
* `GameSetup` 现在**有真值了**（宿主整树模式），13.048% → 1.330%，其中真正能验收的部分是 **0.738%**；
* 默认形象在**当前 HEAD 上是对的**（黄圆 + 绿盔 + regular eyes，与真帧逐像素 0.007%）——
  用户看到"不对"的两个可复现来源是**自检写脏了 `gw2_client.cfg`** 与**没读原版 `player.config`**，两条都已处理（§6）。

---


## 7. 几何、主题与文案（原 124 / 129 / 130 / 145）

### 7.1 一页结论

| # | 问题（用户截图） | 根因 | 修法 | 证据 |
|---|---|---|---|---|
| ① | 标题/按钮/字号整体大一圈 | `project.godot` 写 1280×720 + `stretch/mode="canvas_items"` + `aspect="expand"`；1920 宽窗口 ⇒ 全 UI 放大 **1.5×** | 视口改 **1600×900**、**删掉 stretch 两键**（原版 `project.binary` 里没有任何 `stretch/*`）、`window/size/mode=2` | 逐位（截图 sha256 相同，见 §2.1） |
| ② | 右下角版本显示成 `client 0.1.0 · kernel on` | 我们自己往 `VersionLabel` 里塞了调试文字 | 照原版语义显示 `ProjectSettings.application/config/version` = **`2.0.60`**；内核状态改走 `dump` 通道 + `-- --debug-overlay` 才显示 | 观测（原版截图右下角只有 `2.0.60`） |
| ③ | 底部多一条 `advertisement slot — disabled in this build` | 我们自造的字 + 钉死 60 px 高度 | `AdContainer` 只留节点：**0 高、0 文字**（原版 `AdContainer.gd` 把高度设成 `ad_size`，初值 (0,0)） | 观测（`AdContainer.gd`/`Ad_holder.gd` 逐行可读 + 原版截图无此条） |
| ④ | Campaign 数字是"灰色圆角底 + 粗黑体" | 我们用了自己的按钮主题；原版 `campaign_button_theme_2.tres` 五态**全是 StyleBoxEmpty**、字体是手写体 `Eraser` | 逐属性照抄那份主题（`GwThemeFactory.campaign_level_theme()`） | 逐位（白字掩膜 IoU 0.997@阈值60，见 §3.3） |
| ⑤ | 存档不生效（只有第 0 关亮） | 我们没读原版 `user://campaign.save` | 实现 `level_<n>` 严格解析、单调写、不自动创建 | 观测 + 逐位（用正版二进制做了 2 组存档实验，见 §3.2） |

---

### 7.2 一页结论

| # | 现象 | 根因（全部有真帧/`.tres` 证据） | 改后 |
|---|---|---|---|
| ① | 格子只有一圈 **~35 px 的深绿小点**，白卡完全没有 | 白卡不是 `Panel`，是 **`shop_theme.tres` 的 `Button/styles/normal`**：`bg=#FFFFFF` + 3 px 黑边 + 圆角 10。原版把这份主题挂在下拉框里那层 `VBoxContainer` 上，Skins 页 15 个 `GraphwarButton` 直接继承它 | 逐像素对齐（§3） |
| ② | 格子比原版小 3 倍 | 96 px 来自 `ButtonGrid.gd`（**别的控件**用的公式）。玩家页挂的是 **`ShopButtonsSize.gd`**：`(安全区宽/2 − 50)/3` ⇒ 1920 下 **303** | 同上 |
| ③ | 格内图标太小 | `skins/*.ctex` 是 512² 画布，实心圆只占 **240 px（46.875%）**；`expand_icon` 撑满内容区 297 ⇒ 圆 **139 px**（真帧实测 139） | 同上 |
| ④ | 右列被挤出屏幕（NAME 输入框跑到 x=1307） | 我们给 TabContainer 写了 `stretch_ratio = 2.0`；原版两边**都是** `size_flags_horizontal=3` ⇒ ≈50/50（真帧 TabContainer 959 / 右列 957） | 同上 |
| ⑤ | 右列下半屏多出 `Support the game / Unlocking skins… / Unlock` | 原版桌面端 **SkinBlock 与 PendingBlock 都不显示**（真帧那一块是纯底色 `#0E251C`）；`PendingBlock` 在 `.tscn` 里就写着 `visible = false` | 节点保留、`visible=false` |
| ⑥ | 三个页签看起来一模一样 | `tab_unselected` 我们写成了全透明 + 自选灰色；原版是 `tab_unselected.tres`（`#1A3B2D` + 上/左/右 3 px 黑边 + 半径 10），且**没有**覆盖 `font_unselected_color`（用 Godot 默认白@0.7 = 实测 `(178,178,178)`） | 逐像素（§3.2） |
| ⑦ | 三页签格数被写成 15/15/27（对）但**本轮差点改成 24**（错） | 用**滚动条 grabber 长度比**定案：`grabber/轨道 = 可视高/内容高`。原版 Skins/Faces = 578 px、Hats = **324 px**，反解出 **5 / 5 / 9 行** ⇒ **15 / 15 / 27** 格 | 15 / 15 / **27**（§2.1） |
| ⑧ | LanLobby ` Join IP ` 宽 280 vs 原版 378、表头左移 260 px | 表头比例写错（3:1:2，原版 1:**0.1**:1）+ 左对齐 + 自选灰色；底部按钮**没有** `LobbyButtonContainer.gd` 的"每个子节点 = 屏宽×0.2 = 384" | 4.31% → **0.03%** |
| ⑨ | LanLobby Global：Players 是 `--`、模式块是 4 个暗色小方块、底部泄漏内部文档 | Players 是 `0`；四块要按 `game_room_entry.tscn` 的 `AspectRatioContainer + expand_icon` 画，且**第一块白底、其余三块深绿底**（两份不同 `.tres`）；泄漏那句在 `app.gd` 的 `notify()` 里 | 12.50% → **2.70%** |
| ⑩ | ReplayLobby 空列表多两行提示 | 原版空列表**什么都不画**（真帧只有返回键 + `REPLAYS`） | 2.44% → **0.38%** |

---

### 7.3 一页结论

| # | 弹窗 | 改前 | 改后 | 主要错因 |
|---|---|---|---|---|
| 1 | ConfirmPlayExitPopUp | 面板区 **56.717%** | **0.042%** | 面板按"内容最小尺寸 560×220 居中"；文案/按钮全用默认左对齐；返回键塞在面板里 |
| 2 | JoinIpPopUp | **77.373%** | **0.033%** | 面板 560×240，不是原版的 1:6:1（1434×383）；多画了一个 `host:port` 占位符 |
| 3 | ConnectingPopUp | **77.188%** | **0.000%** | 同上（这一屏现在是**逐像素完全相同**） |
| 4 | DisconnectedPopUp | **73.465%** | **0.000%** | 同上（**逐像素完全相同**） |
| 5 | AddBotPopUp | **78.097%** | **1.676%** | 自造了 "ADD BOT" 标题；格子尺寸钉死 96/120；面板/三段带比例不对 |
| 6 | EndGamePopUp | **62.586%** | **9.604%** | 多了 AdContainer（比例本该 1:3:1）；两个 Label 该是静态 70/40 不是 宽/30；根节点该有 +1 px 偏移 |
| 7 | ChatPopUp | —（见 §4.3） | — | 我们画的是 640×360 小对话框，原版是**整屏浮层**（96 / 62 / 994 三段） |

> 百分比口径：**"面板区"** = 真值帧里面板外框的矩形（例如 confirm 是 (482,386)–(1437,768)），
> 在真值帧与我们的帧上**同一块矩形**逐像素比，值 = 有差异的像素占比。
> 全帧差异没有意义：我们的截图是把弹窗盖在 PlayScreen/LanLobby/GameSetup 上，
> 真值是盖在原版纯底色 `#0E251C` 上，两者的**底图**本来就不同（全帧差 48%–90% 全是底图）。

**返回按钮（最重要的一条）**：
**七个弹窗全都有返回按钮，位置恒为左上角 `(0,0)`、尺寸 146×96（1920 宽时），无条件显示。**
用户"截图里看不到"是因为它就在**屏幕左上角**、和下面那一屏自己的返回键**矩形完全重合**
（同 146×96、同箭头）——它看起来像"屏幕的一部分"而不是"弹窗的一部分"；
而我们原来把它塞进了面板内容区的左下角，位置完全不对。详见 §2。

---

### 7.4 一页结论

| # | 现象 | 根因（一句话） | 改后 |
|---|---|---|---|
| A | Faces / Hats 两页整页同一个**旧颜色**（用户选 yellow，页面却是打开界面那一刻的皮肤） | 皮肤层图标在 `build()` 里**一次性**写死；原版是**运行时按 `profile.skin` 合成**，换皮肤立刻重画 | 选皮肤/进界面都重画 42 个皮肤层；顺带发现并修掉"皮肤画了两遍" |
| B1 | JoinLevelPopUp **"下面的部分太长"** | 底部那条 96 px 的留白带**整条缺失** ⇒ 面板带吃掉它那份，面板高 1049（真值 **956**），底边压到 y=1152 | 1:10:1 三条竖带补齐，面板 (243,100) **1434×956** |
| B2 | 坐标模式的九宫格图标**底不是白色** | 四个模式按钮都没给样式盒 ⇒ 落在默认深绿上；原版 `AxisModeButton` 走 `axis_button_theme.tres` = **白底** | 白底 + 3px 黑边（另三个仍 `#1A3B2D`） |
| B3 | （改 B1 时量出来的）Cancel / Start 间距 28 px（真值 **24**） | `HBoxContainer3` 写了 `separation = 8`；原版没写 ⇒ 默认 4 | 4（视觉间距 = 4+10+10 = 24） |

**逐像素**（1920×1160，与**正版 `Graphwar.x86_64` 真帧**比，"任一通道不同"的像素占比）：

| 屏 | 改前 | 改后 | 改后 tol>8 |
|---|---|---|---|
| PlayerScreen / Faces（默认 yellow） | 0.572% | **0.060%** | 0.049% |
| PlayerScreen / Faces（**在 Skins 页点了 red 之后**） | **5.977%** | **0.060%** | 0.049% |
| PlayerScreen / Hats（默认） | 0.345% | **0.060%** | 0.049% |
| PlayerScreen / Skins（默认，**不许回归**） | 0.007% | **0.007%** | 0.005% |
| PlayerScreen / Skins（点了 red 之后） | 0.169% | 0.169% | 0.167% |
| GameSetup 背景上的 JoinLevelPopUp（整帧） | 12.921% | **0.108%** | 0.096% |
| —— 其中：四个模式格子 / Cancel+Start / 底部带 | 20.7% / 16.2% / 71.7% | **0.000% / 0.000% / 0.000%** | 0 |

剩下的 0.060% / 0.108% 全是**字形与圆角的抗锯齿灰阶**（见 §3.3），没有一处是"位置错了"或"少画了东西"。

---


#### 7.4.1 Faces/Hats 动态合成底色 + JoinLevelPopUp 比例（原 145）

### 7.5 A：Faces / Hats 的底色 = **当前皮肤**（动态合成）

#### 7.5.1 真帧证据（**观测**，正版二进制）

做法：1920×1160 的 Xvfb 里跑正版 `Graphwar.x86_64`，用 `xdotool` 点坐标，
`import -window root` 截根窗口（同一套环境在 `137` §1.4 已用主菜单 sha256 自证过等价性）：

```
click 536 749        # 主菜单 CharacterButton → PlayerScreen
shot  faces_default  # 点 Faces 页签 (470,150)
click 150 150        # 回 Skins 页
click 168 673        # 第 2 行第 1 格 = red 皮肤（SKIN_GRID[3]）
click 470 150        # 再进 Faces 页
shot  faces_red
```

量第一个格子圆心 `(168,366)` 的像素：

| 帧 | 15 格的圆心 |
|---|---|
| `faces_default`（存档默认 = yellow） | **(255,204,0)** —— 全部 15 格都是黄的 |
| `faces_red`（在 Skins 页点了 red 之后） | **(255,114,114)** —— 全部 15 格都变红 |
| `hats_default` | (255,204,0) |

**结论：Faces / Hats 的格子 = 「当前 `profile.skin` 的皮肤圆 + 该格的脸/帽子图标」**，
是**运行时合成**。⇒ 用户看到"原版整页都是黄色圆"完全正确，这不是"皮肤图"，是**合成**。

#### 7.5.2 合成规则从哪读出来（**观测**，pck 里的 `.tscn`）

`shop_button_entry.tscn`（原版 pck 里的场景，`tools/pck_extract.py` 可重新解出；Faces 15 份 +
Hats 27 份都是它的实例）只有 5 个节点，逐字段可读：

```
Control                        (满屏锚点、mouse_filter=1)
├ GraphwarButton               根：theme=long_press_ghost_button_theme、clip_children=2
│   │                          ⚠️ **没有 icon= 这一行**（皮肤不是它画的）
│   ├ ColorRect                show_behind_parent=true、**没写 color** ⇒ 默认白
│   └ SkinBackgroundButton     theme=Theme_b8swt、icon=**skins/yellow.svg**、
│                              icon_alignment=1、expand_icon=true     ← 皮肤就在这一层
└ Button                       theme=Theme_p63gr（透明底 + 3px 黑边）
                               ⚠️ 静态也没有 icon / expand_icon（脸/帽子由运行时填）
```

三条要点，都能指到文件：

1. **皮肤只有一层**（`SkinBackgroundButton`）。根 `GraphwarButton` 与 `Button` 的图标都是空的；
2. `.tscn` 里的 `icon = skins/yellow.svg` 只是**静态初值**——真帧证明运行时会换成 `profile.skin`
   （§1.1）。`player.config` 是**逐键兜底、值是名字**（`137` §5.2 做过三组二进制实验），
   默认三件套 = `yellow + regular_eyes + soldier_helmet`；
3. 白卡来自那个**默认就是白色**的 `ColorRect`，不是 stylebox。

#### 7.5.3 我们错在哪（**观测**：我们自己的帧）

我们在 `player_screen.gd::_fill_entry_grid()` 里：

```gdscript
var skin_layer := _overlay("SkinBackgroundButton", GwIcons.get_icon("skin_%d" % _default_skin_index()))
```

—— 皮肤下标在 `build()` 那一刻求值一次，之后就**没有任何代码再碰它**。
`build()` 在 `_ready()` 里跑（所有界面启动时一次建好），所以：

* 用户在 Skins 页选 yellow ⇒ `profile.skin` 改了、右侧预览改了，**但 Faces/Hats 的 42 个格子不动**；
* 于是"整页都是打开界面那一刻的颜色"。用户描述成"固定的紫/蓝"，我们的复现是
  "先红后黄"——**同一件事**：格子不跟着当前皮肤走。
* 另一个真实来源：历史版本的自检把 `skin=0` 写进存档（`137` §5.5），
  那之后打开玩家页，Faces/Hats 就是**整页蓝**，而 Skins 页第 1 格也是蓝 ⇒ 很容易读成"固定图"。

同时还有**第二个错**：白卡和皮肤层**都**被写了皮肤图标（`_cell_button(..., skin_icon)` +
`_overlay("SkinBackgroundButton", skin_icon)`）⇒ **同一个圆画了两遍**，边缘 alpha 合成两次。
`137` §3.4 记过 Faces 有"格子内那层皮肤圆的 1 px 边缘环"残差（0.572%），
**那就是这一条**——本轮去掉白卡的图标之后，Faces 默认帧从 0.572% 直接掉到 **0.060%**。

#### 7.5.4 修法（`client/src/screens/player_screen.gd`）

1. 新增 `_entry_skin_layers: Array[GwButton]`，`_fill_entry_grid()` 建格子时把
   `SkinBackgroundButton` 收进来；
2. 新增 `_apply_skin_to_entries(skin_index)`：把 42 层的 `icon` 全部换成
   `GwIcons.get_icon("skin_%d" % skin_index)`；
3. 触发点两处：`_on_skin_selected()`（点了皮肤**立刻**重画）与 `on_enter()`（进界面再同步一次，
   覆盖"别处改了存档"的情况）；
4. `_default_skin_index()` 改名 `_current_skin_index()` 并写清语义（读存档、不是常量 7）；
5. 白卡层**不再带图标**（`_cell_button("GraphwarButton", null)`），皮肤只由
   `SkinBackgroundButton` 画一层。

`Skins` 页**没动**：那一页每格就是"皮肤本身"（真帧 `faces_red` 那一帧里 Skins 页的 15 格颜色
一格都没变，见 §1.1 的量法），所以它不该跟着 `profile.skin` 走——改后 0.007% → 0.007%，没有回归。

---


## 8. 关卡障碍：`GW2Rebuild.level_obstacles` + 绘制 + 参与命中（原 126）

### 8.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 新内核方法 | `GW2Rebuild.level_obstacles(level_index: int, seed: int) -> Dictionary{ok, obstacles, error}` | 逐位验证（§5.3 的注册日志 + GDScript 实调成功） |
| 生成本体 | **复用** `src/graphwar_level_generator.rs` 既有实现（`generate` 13/13 逐位、`generate_center`），本文件没有第二份公式 | 逐位验证（单测 `agrees_with_levelgen_entry_point_bit_for_bit` / `seeded_entry_reuses_the_verified_generators`） |
| 21 关参数表 | `src/graphwar_level_generator::LEVEL_OBSTACLE_PARAMS`，逐条抄自 `10-campaign.md` §7.1（每行注释带该关的闭包预设地址） | 逐位验证 + 运行时（`10-campaign.md` 原文的 `C`+`R` 双源）；本文再加一条"照文档重抄一遍"的测试 |
| **障碍真的画出来了** | 是。黑色实心圆，半径 = 生成器给的 `r`（棋盘单位），逐像素与原版真帧对齐（§4） | 观测（截图 + 像素取样） |
| **子弹真的被墙挡住** | 是。端到端手测：`x/10` 在 `first_hit=4480` 撞墙，`stop=(24.00, −0.90)`，画出来的点序列 = `4480+1` 点（§5.4） | 观测 + 逐位验证（单测 `generated_obstacles_actually_block_a_shot`） |
| `cargo test --offline` | **272 → 287**（+15，全绿） | — |
| `bash client/run.sh selftest` | **146 passed, 0 failed**（条数不变，**未改任何断言**） | — |
| `bash client/run.sh dump` | `@@KERNEL available=1 hit_test=1 methods=ping,path_calculate,hit_test,level_obstacles,…` | 逐位验证 |
| 内核改动 | `src/graphwar_level_generator.rs`（参数表 + 入口）、`src/_scaffold/api.rs`（新方法）、`src/_scaffold/gdext.rs`（**+1 行**注册） | — |
| 客户端改动 | `core_bridge.gd`（+52/−0）、`play_screen.gd`（+92/−7）、`plane_view.gd`（+51/−2）、`join_level_pop_up.gd`（+14/−0，父 agent 追加的弹窗配色） | — |
| 仍未定 | **客户端自生成 vs 服务端广播**的取舍（§6.1）、障碍被摧毁的洞、我方士兵/靶子位置、三条"用户口述"的开火表现（§6.3） | — |

一句话：**墙有了、画出来了、也真的挡子弹了；"每局布局不同"这条原版行为也复刻了
—— 但"谁决定这一局的布局"这件事，最终应当由服务端说了算，现在是客户端在代打。**

---


## 9. 音频播放层（原 128）

### 9.1 一页结论

| 项 | 结果 | 等级 |
|---|---|---|
| 播放层 | `client/src/audio/gw_audio.gd`（`GwAudio`，`App` 的子节点，`App.audio`）；10 个音效全部真的能出声 | **观测**（捕获到非零 PCM） |
| 资产 | 包里的 `.mp3str` / `.sample` 在本机还原成 `client/assets/sounds/*.mp3|*.wav`；**一个媒体文件都不入库** | **观测**（`git check-ignore` 命中） |
| 音量 | 逐 player 的静态常量：`0x80/0x90/0xa0 = -15.0 dB`、`0xc0 = -5.0 dB`、`0xb0` 未设置（默认 0 dB） | **观测**（`17-resources.md` §4.5 + 本轮实测峰值比 0.1778 = 10^(-15/20)） |
| 静音 | `AudioServer.set_bus_mute(get_bus_index("Master"), …)`，**不是**逐 player 调音量；`store.muted` ↔ 总线**双向**同步 | **观测**（`0x4c13a4/0x4c13c7`）+ 实测总线峰值 -200 dB |
| 事件↔音效映射 | **0 条确定**。本轮把"未知"缩小了一步（见 §3），但仍证不到"哪个事件放哪个音" | **未知** |
| 客户端接线 | 3 条**临时的**、代码里带 `PENDING_MAPPING` 标记、文档里标"**自定，非原版**" | **自定**（不是原版行为） |
| 自检 | **181 passed, 0 failed**（基线 146 + 新增 35）；无音频资产时 **175 passed, 0 failed, 10 skipped**（逐条报原因） | **观测** |
| 端到端 | 真开一局 → 按 `Fire!` → `sfx_played=["explosion@0xa0"]`，抓到 32768 帧、峰值 0.20081，附 WAV/PNG 证据 | **观测** |

**一句话**：播放链路（含 `humm` 的 `AudioStreamGenerator` 那条路）已经通了、静音走的是原版的
Master 总线、音量用的是原版实测值；**唯一没解决的是原版最核心的那件事 —— 哪个事件放哪个音**，
而这一点 `17-resources.md` §5.1 本来就判了未知，本轮**没有**编一个出来。

---


## 10. 回放：文件格式与播放器（原 78 / 133）

### 10.1 存在哪

二进制里写死了两条路径（`strings libgraphwarrust.so | grep replay` 可见）：

```
user://replays/                    ← 对局录像
user://graphwar_media/level_replay ← 关卡录像（另一个东西）
```

对应 Rust 模块：`src/graphwar_replay_control.rs`、`src/graphwar_replay_player.rs`；
UI 用 `res://replay_lobby.tscn` / `res://replay_entry.tscn`。

Godot 4 里 `user://` 映射到 `$XDG_DATA_HOME/godot/app_userdata/<项目名>/`
（默认 `XDG_DATA_HOME` = `~/.local/share`），所以：

```
~/.local/share/godot/app_userdata/<项目名>/replays/<unix 时间戳>
```

**本机实测路径**：

| 路径 | 来源 |
|---|---|
| `/home/user/.local/share/godot/app_userdata/Graphwar/replays/` | **真实对局**（本机已有 **375 个文件**） |
| `gw2/.godot-data/godot/app_userdata/gw2-live/replays/` | 我们 harness 自己跑的 |

文件名就是 Unix 时间戳，没有扩展名。

### 10.2 一页结论

| 问题 | 结论 | 级别 |
|---|---|---|
| 回放文件长什么样 | gzip + JSONL，每行 `{"event":{"<事件名>":{…}},"tick":N}` | **观测**（~~400 份~~ **T69：当时读数；冻结快照现 401 份回放**） |
| 事件名/字段名和网络协议是同一套吗 | 是。解析直接复用 `src/_scaffold/protocol.rs` 的 `parse_message` 与 `get_*` | **观测 + 逐位验证** |
| 一局有多少事件 | 真实语料 400 份、**103 104** 条；单局 2 … 1471 条（另有 2 份空回放）——**T69 在 401 份回放上复算：103 183 条 / 单局 max 1471 / 空回放 2 份**（旧数字原文保留） | **观测** |
| 播放按什么推进 | **按 tick**（不是按墙钟/按事件）。60 tick/秒 | **观测**（`14-turn.md`）+ 我们自定的取整规则 |
| 回放的弹道点序列在哪 | **没有**。只有 `FunctionPoints{start_x,start_y,end_x}` | **观测**（~~400 份~~ **T69 复算 401 份**里 0 例带点序列） |
| 那弹道怎么画 | 用内核重算：`GwCore.calculate_path(函数文本, 起点, 队伍方向, "ode"/"normal")`，`mode` **取自这一局的 `FunctionModeInfo`** | 我们的做法（走内核，不绕过） |
| `DiffEqFunction` 局（~~320/400~~ **T69 更正：172/401 份末态为 `DiffEqFunction`（173 份出现过）；`320` 是 `FunctionModeInfo` 事件数，不是局数**）的弹道 | 走 **`Mode::Ode`**（RK4）⇒ 能画了。内核钩子是 `GW2Rebuild.path_calculate_mode(…, mode: String)`，取 `"normal"` / `"ode"`（`05-shot-pipeline.md` 交付，已进 main）；`path_calculate` 的签名一字未动 | **逐位验证**（§5.3 第 7 组、§5.6：4 发 `end_x` 全中） |
| 回放界面长什么样 | **未知**（只有场景名 `replay_lobby.tscn` / `replay_entry.tscn`） | **未知** ⇒ 播放控件我们自定 |
| 播放/暂停/进度 | **我们自定**（原版无观测） | 自定，显式标注 |
| 能播了吗 | 能。真实回放读、解析、按 tick 播、死亡事件生效、弹道由内核重算 | **逐位验证**（§5） |

**新增文件**：`src/graphwar_replay_player.rs`（格式/局面/播放器/对拍 ABI）、`src/_scaffold/replay_inflate.rs`
（纯 Rust gzip+DEFLATE）、`client/src/play/replay_file.gd`（客户端读文件）、
`client/src/play/replay_player.gd`（tick 播放器 + 局面还原）、`16-client.md`（本文）。
**改动文件**（都是"只加"或删占位，没有改既有语义）：`client/src/screens/play_screen.gd`
（回放分支 + 一条隐藏进度行 + **按录像的 `FunctionModeInfo` 选 `normal`/`ode`**）、
`client/src/screens/replay_lobby.gd`（列表数据源）、
`client/src/app/app.gd`（**只删**两处"回放未实现"占位）、
`src/lib.rs`（**两行** `pub mod`）、`client/tools/selftest.gd`（只新增断言）。
微分方程模式的**内核侧**（`src/_scaffold/api.rs` / `src/_scaffold/gdext.rs` / `core_bridge.gd`）由另一条分支
`agent/ode-api` 交付、已进 main，见 `05-shot-pipeline.md` —— 本文只负责"回放里怎么用它"，
**不重复实现**。

---


## 11. 联机层：真的能连服务器（原 134 / 139）

### 11.1 一页结论

| 问题 | 答案 |
|---|---|
| 现在客户端能连服务器吗 | **能**。TCP 真的连、`u16` 大端帧真的收发、7 条状态同步真的解析 |
| `ConnectingPopUp` 还是模拟的吗 | **不是**。`await create_timer(1.2)` 那条假链路已删除；成败都由 socket 事件决定 |
| 连的是谁 | 本轮验证的是**我们自己的服务端**（`examples/serve_match`），不是原版服务器 |
| broker 用上了吗 | 用上了（`Global` 页）。但地址**默认空**：原版默认从 `graphwar.com` 取，本项目不发外网请求 |
| LAN 房间列表真的能用吗 | **能收**（UDP 42968，裸 9 字段 JSON + 换行）。**我们没有广播循环**（原版在 `graphwar_lan_broadcaster_v6.rs`，`src/` 本轮不动） |
| 进去之后能打完一局吗 | **协议层能**：客户端提交函数 + 开火，服务端广播 `FunctionPoints` 等结算报文（§6 有实测）。**界面层不能**：PlayScreen 还按本地规则画（§7） |
| 断线/失败真的走弹窗吗 | **是**。连不上、握手超时、对端关闭三种都落到 `DisconnectedPopUp`（§4.2） |
| 数字 | 客户端自检 **245 → 393**（+148，0 失败 0 跳过）；`cargo test --offline` **296**（未改 Rust） |

---

### 11.2 一页结论

| 问题 | 答案 |
|---|---|
| 联机战场现在是服务端摆的吗 | **是**。士兵 = `room.entities` 里 `kind=="soldier"` 的实体（坐标/队伍/生出来自 `PosInfo`/`TeamInfo`/`LifeInfo`），障碍 = `room.obstacles`（`AddObstacle` 的顺序）。`_spawn_position()` 与内核关卡生成器在联机分支里**不再被调用** |
| 开火还是本地结算吗 | **不是**。走 `session.submit_function(pid,text)` + `session.fire(pid)`，本地不再算命中、不再换手、不再判胜负（那三件事都在服务端） |
| 弹道哪来的 | 服务端只发 `FunctionPoints{start_x,start_y,end_x}`（**没有点序列**）。客户端用**内核**按"函数原文 + 起点 + 方向"复算，方向由 `end_x` 落在起点哪一侧定，画到 `end_x` 为止 |
| 士兵死亡会消失吗 | **会**。`LifeInfo{alive:false}` 与 `LifeQueuedDeath` 都收；联机下阵亡者从绘制列表里去掉（服务端也在 `Match::fire` 里 retain 掉） |
| "我是谁"解决了吗 | **解决了**。服务端补了 `PlayerInfo{player_id,connection_id}`（抓包原文形状，逐字节测试）；拿不到时降级成"按 `TurnInfo` 的玩家假定"并在状态行写明 |
| 顺手修了什么 | **一个真 bug**：`FunctionUpdateRequest` 只写了玩家**第一条** `PlayerState`，于是"谁开火读谁的函数"永远读到默认值 `"0.00"` —— 客户端提交的函数从没真正生效过（以前的端到端只提交 `"0.00"`，看不出来）。**台账见 §10** |
| 三种老模式还好吗 | **好**。回放分支、`_fire_fx` 的 4 处落点、战役/LAN 的本地规则一个字没动；自检 478 条既有断言**全部照过** |
| 数字 | `cargo test --offline` **314 → 315**（+1，`PlayerInfo` 逐字节）；客户端自检 **478 → 529**（+51，0 失败） |

---


## 12. 开火表现与绘制（原 135 / 140）

### 12.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 原版键盘是怎么接的 | `GraphwarFunctionInput` **本身就是 `LineEdit` 的 Rust 子类**，并在自己的 `gui_input` 里处理按键 ⇒ **输入框聚焦时接管键盘**，不是全局按键 | **观测**（§1.1：恢复出的 `.tscn` 属性 + `.so` 字符串） |
| 我们的接线 | `PlayScreen._unhandled_key_input()` **屏幕级接管**（不用先点输入框） | **自定**（原版"会不会自动 `grab_focus`"**未知**；§1.3 写了升级路径） |
| 键位表 | 数字/`.`/括号/五则运算符/字母（大写折小写）、`π`、`√`→`sqrt(`、退格、Delete、←/→/Home/End、回车提交 | 字符集合**推断**（文法认得哪些字符是**逐位验证**的）；映射本身**自定** |
| 光圈的存在 | 有 | **用户口述**（[archive/126-level-obstacles.md](archive/126-level-obstacles.md) §6.3 第 2 条；保留当轮的口述来源） |
| 光圈谁画 | `plane_view.gd`（棋盘上的一切都由它画，分工不变） | — |
| 光圈的状态源 | 谁该开火 = `TurnInfo{player_id, soldier_id}` 那一个；准备好 = **函数非空** | 谁开火**观测**（`07-protocol.md`/`13-ai.md`）；"准备好"的口径**推断** |
| 光圈的半径/颜色/线宽/**闭合时长**/插值 | 1.15 单位 / 玩家色 / 2 画布像素 / 0.18 s / 线性 | **自定**（§2.3 写了要什么证据） |
| tick 频率 | **60 ticks/秒** | **观测**（`14-turn.md` §2，113 个样本） |
| 每 tick 沿弹道前进 | **0.29 棋盘单位**（恒定速度） | **推断**（`14-turn.md` §6/§7：起飞 tick 与爆炸 tick 之差） |
| 弹道"逐 tick 揭示" | 沿 `shot.points` 前缀推进，撞点（`drawn.impact`）是最后一点 | **推断**（协议按 tick 建模：`FunctionActive{active_tick}` / `EffectInfo{start_tick}` / `QueueDestroyObstacle{tick}`） |
| "一次画完 = 回合结束"有没有写死 | **没有**。绘制推进与回合结算互不相干，`GwFireFx.shot_finished` 是留的口 | — |
| 结算时序 | **没改**：仍在 `fire()` 里同步做完（为了不动既有 245 条断言的时序） | **本轮的取舍**（§3.4 给了改法） |
| `bash client/run.sh selftest` | **245 → 280 passed, 0 failed**（+35 条断言，未改/未删任何既有断言） | — |
| `cargo test --offline` | **296**（与起点一致，`src/` 一行没动） | — |
| `bash client/run.sh dump` | `@@KERNEL available=1 hit_test=1 methods=ping,path_calculate,hit_test,level_obstacles,…` | **逐位验证**（内核仍在） |
| 截图 | 光圈开环/闭合、弹道前缀随时间变长（§5.3 有产物与量测） | **观测**（我们自己的截图） |

一句话：**三条都做出来了，且把"哪部分是原版事实、哪部分是我们拍的板"逐条摊开写清了。**

---

### 12.2 一页结论

| # | 问题 | 结论 | 档位 |
|---|---|---|---|
| ① | 准备圈是协议事件还是客户端画的？ | **客户端自绘**：在 `EntityDrawer::draw` 里，`draw_arc` 直接画 3 段弧 | **观测**（§2.2） |
| ② | 画环的函数在哪？ | **`EntityDrawer::draw` = vaddr `0x4b2890`**（Ghidra `0x5b2890`，5984 字节） | **观测**（§2.1 三条独立证据） |
| ③ | 几段？ | **3 段**，方位角**正好相差 2π/3 = 120°** | **立即数观测**（`+2.09439510239`、`+4.18879020479`） |
| ④ | 每段张角多大？ | 半张角 `H`：`min(π/6 + (V−map)/60, 1.07337748998)` ⇒ **30° 起、61.5° 封顶**（单段 60°→123°） | **立即数观测** |
| ⑤ | 环多宽、用什么线宽画？ | `draw_arc(..., width = 0.3, ...)`，**立刻数 `0x1bb2b4` = f32 0x3e99999a = 0.3** | **立即数观测** |
| ⑥ | 抗锯齿？几个折点？ | **关抗锯齿**（`xor %ecx,%ecx`）、**每段 10 个折点**（`mov $0xa,%esi`） | **立即数观测** |
| ⑦ | "张开→闭合"时为什么会转？ | `A0 = V/120` 与 `H = H0 + (V−…)/60` 由**同一个 V** 驱动 ⇒ `dA0 = dH/2` = **15.75°**，与真值图实测的 +15° 吻合 | **立即数观测**（推导）+ **观测**（像素互证） |
| ⑧ | 环的半径？ | **没能静态定死**：运行时取 `PosInfo` 的第 3 个 f64。用"实测外径/内径 = 1.4240"反解得 `R/W = 2.859` ⇒ `R = 0.8576`（W=0.3） | **推断**（比例是观测） |
| ⑨ | 外凸箭头怎么画的？ | 调用点找到了（`EntityDrawer::draw` 三次调 `0x4b9a70`，后者走 `draw_polygon`）；**多边形顶点没解出来** ⇒ 形状用像素量 | **观测**（调用点）/ **推断**（形状） |
| ⑩ | 用户说"4 段" | **量出来是 3 段**：准备态缺口 4 处（0–15°/75–135°/195–255°/315–357°）⇒ 3 段；闭合态箭头实测 2 个（60.5°/180.2°），第 3 个在 300° 被名字与弹道线压住 | **观测**（§3.4） |
| ⑪ | 闭合时机 | 用户实测：**点 Fire 之后**才闭合，不是"表达式非空" | **用户口述**（本轮据此改） |
| ⑫ | 弹道颜色 | **玩家色**（真帧 `#7D6800` = `TEAM_COLORS[0][2]`，与环/箭头/名字同色） | **观测** |
| ⑬ | 弹道线宽 | **2.83 px**（45° 斜线横向跨 4 px ⇒ 4·sin45°）⇒ 我们改成 2.2 画布 px（原来 3.0，粗 1.35×） | **观测** |
| ⑭ | 弹道用什么原语画 | **没扒到**。`draw_polyline` 这个字符串在 `.so` 里**根本不存在**；`draw_line` 的 5 个调用点里没有一个画弹道 | **未知**（§4.5） |
| ⑮ | 速度是按点还是按弧长 | **仍不能判定**。见 §4.4：这个"二选一"其实不是自由度，两种模型只差弦长与弧长之差，但极端陡的段上能差到 4 倍，需要逐 tick 位置才能定 | **推断** |

一句话：**准备圈的画法这次是扒到代码了**（3 段 `draw_arc` + 三个立即数公式），
于是"4 段/1 段弧/半径 1.15/线宽 2 画布 px/半透明"这些我们过去的猜测**全部作废**；
**弹道的绘制原语没扒到**，只有像素证据，本文明确标成推断。

---

### 12.3 实体绘制：`EntityDrawer::draw` 的图元清单（**已进 Rust**）

> 本节补的是 §12.2 的一处空白：§12.2 把准备圈扒成了"3 段 `draw_arc`"，
> 但**箭头（⑨）的形状只是像素量的**、"半径（⑧）静态定不到"、"这个函数到底还画不画别的"没答。
> 本轮把 `0x4b2890` 的**全部绘制调用点**扫完，并把几何落成 `src/entity_drawer.rs`
> （图元描述 + 计算函数，**不调 Godot**）。`cargo test --offline` 全绿（新增 11 条断言，未改/未删既有断言）。

#### 12.3.1 结论表

| # | 问题 | 结论 | 档位 |
|---|---|---|---|
| ① | 这个函数一共画几种原语？ | **两种，共 6 次调用**：`draw_arc` ×3（`0x4b366c`/`0x4b36fd`/`0x4b378a`，GOT 槽 `0x9bc020` → 包装 `0x8abca0`）、实心多边形 ×3（`0x4b30b7`/`0x4b30e8`/`0x4b3119` → `0x4b9a70`） | **观测**（GOT 槽 + 全 `.text` 扫描） |
| ② | 画不画士兵贴图 / 弹道？ | **不画**。`draw_texture_rect`（士兵皮肤/脸/帽）与 `draw_line` 在本函数内调用点 **= 0**。⇒ 这两类是**别的函数**画的，本函数只画"圈 + 箭头" | **观测**（同一张 GOT 表全量比对） |
| ③ | 函数边界 | 体 = `0x4b2890..=0x4b3fea`；`0x4b3feb` 起 `int3` 填充，`0x4b3ff0` 已是下一个函数（TLS 惰性初始化，与绘制无关） | **观测**（`int3` 填充 + 下一条 `push %r15`） |
| ④ | 弧的半径是多少 | **`f32(PosInfo.radius) × 1.5f32`**。`cvtsd2ss` @`0x4b35ba`、`mulss 0x1b9b98` @`0x4b35be`，槽 `0x1b9b98` = `1.5f32` | **逐位（立即数）** |
| ⑤ | 箭头的半径 / 角度 | 同一个 `1.5`：`mulsd 0x19f8e0` @`0x4b3083`（槽 = `1.5f64`）；角度依次取栈槽 `0x170`/`0x168`/`0x180` | **逐位（立即数）** |
| ⑥ | 箭头的顶点 | **向心三角**（详见下）：`P0 = C + r·(cos θ, sin θ)`；`P1 = C + (r+0.5)·(cos(θ−12°), sin(θ−12°))`；`P2 = C + (r+0.5)·(cos(θ+12°), sin(θ+12°))` | **观测**（`0x4b9b13`/`0x4b9b56`/`0x4b9b6e`/`0x4b9b92`/`0x4b9bcf` 五处立即数与指令序） |
| ⑦ | 箭头的张角半宽 / 外沿量 | 半宽 `0.20943951023931953`（= **12°**，两侧各 12°，整口 24°……**更正见下**）；外沿 `+0.5`（槽 `0x19f6d0`） | **逐位（立即数）** |
| ⑧ | 颜色从哪来 | **不是常量**：从哈希表取打包 `u32`（低字节 = R），三通道各 `/255`（`divps` 槽 `0x19c7c0 = {255,255,255,1}`），第 4 通道不参与除法 | **观测**（`0x4b347a` 起 + `divps` @`0x4b34b4`） |
| ⑨ | 箭头颜色几份 | 每个箭头 push **同一个颜色 3 份**（`0x4b9c3c` 起三次 `movupd (%r14)`） | **观测** |
| ⑩ | 三段弧与三个箭头是同一批角度吗 | 弧：`0x170`/`0x168`/**`0x198`**；箭头：`0x170`/`0x168`/**`0x180`** ⇒ 前两个同源，**第三个用了不同的栈槽** | **观测** |
| ⑪ | 为什么第三个不同 | **未知**。`0x198` 是 `A0 + 4π/3`（`0x4b2ebe` 二次累加）；`0x180` 的来源没追出来（可能是 `A0 + 4π/3` 的另一路中间量，也可能差 2π） | **未知** |
| ⑫ | 两组（箭头/弧）会不会同时画 | **未知**。箭头侧在 `0x4b307d` 之后、弧侧在 `0x4b32e2 test %r14b,%r14b` 与 `0x4b34c3 test %bl,%bl` 之后，两处的分支目标都是同一个循环尾 `0x4b37f0`；两个哈希表的语义没解出来 ⇒ **不能断言互斥，也不能断言并存** | **未知** |
| ⑬ | 地址序 | 箭头组（`0x4b30b7`…）在弧组（`0x4b366c`…）**之前** | **观测** |

> **⑦ 的自我更正**：本节初稿写"整口 24°"。按指令 ~~`0x4b9ab8 addsd θ+12°`~~ **T75 更正 + 加强：`0x4b9ab8 movsd xmm0, [0x19fb68]` → `0x4b9ac0 addsd xmm0, [rsp+0x68]`**（`addsd` 在 0x4b9ac0，`0x4b9ab8` 是给 `xmm0` 装常量那一步）。**顺带把常量从 `.rodata` 逐字节读出**：`0x19fb68` = bits `d5eb7bf3e9ceca3f` = **0.20943951023931953 rad = 12.000000°**，`0x19fc80` = bits `d5eb7bf3e9cecabf` = **−12.000000°** ⇒ 「12°」这个结论现在是**立即数级**的，不再只是"两处 addsd"的推断 与
> `0x4b9b74 addsd θ−12°` 两处看，张角半宽是 **12°**（整口 24°）；
> 先前文档里的"6°"是把它当成了半宽的一半，**没有证据**。以两处 `addsd` 的立即数为准。

#### 12.3.2 箭头形状与真帧的独立互证（**推断**，但两条证据同向）

`0x4b9a70` 的指令序（`rdi` = 输出 `PackedVector2Array`，`rsi` = `&Color`，
`xmm0/xmm1` = 圆心，`xmm2` = 半径，`xmm3` = 方位角）：

```text
0x4b9aab  r15 = [0x9bbed0]                  ; sin_cos
0x4b9ab5  call *r15   xmm0 = θ       → (0xa0 = cos, 0xa8 = sin)
0x4b9ab8  xmm0 = 0.20943951023931953 + θ   ; 槽 0x19fb68
0x4b9ad6  call *r15                  → (0x90 = cos, 0x98 = sin)
0x4b9b13  P0 = C + r·(cos θ, sin θ)                      → push   (0x9bc0a0)
0x4b9b56  r += 0.5                                        ; 槽 0x19f6d0
0x4b9b6e  xmm0 = θ + (−0.20943951023931953)               ; 槽 0x19fc80
0x4b9b92  P1 = C + (r+0.5)·(cos(θ−12°), sin(θ−12°))      → push
0x4b9bcf  P2 = C + (r+0.5)·(cos(θ+12°), sin(θ+12°))      → push
0x4b9c3c  颜色 push ×3
0x4b9cc4  call *[0x9bb200]                                ; 实心多边形原语
```

把 §12.2 的真帧量测代进来做交叉检查（**推断**，因为比例尺本身还差 14%，见原 §3.6）：

| 量 | 代码 | 换成像素（用"`width = 0.3` ↔ 实测环带 6.72 px"这把尺，1 单位 = 22.4 px） | 真帧实测 |
|---|---|---|---|
| 环心半径 | `1.5R` | `1.5R × 22.4` | 中心线 **19.21 px**（圆拟合，838/824 点） |
| 箭头外沿半径 | `1.5R + 0.5` | 比环心多 `0.5 × 22.4 = 11.2 px` | 尖端 **31.0 px**，比环心多 **11.8 px** |

两条**互相独立**的量（外/内径比 → `R`；尖端半径 − 环心半径 → `+0.5`）在**同一把尺**下同时对上，
这比原 §3.6 的单点反解可信：`R_draw = 19.21/22.4 = 0.8576`（与原 `R/W = 2.859` 反解一致），
而 `PosInfo.radius = R_draw / 1.5 = 0.5717`。
⚠️ 但"1 单位 = 22.4 px"与"网格线 25.5 px = 1 单位"仍差 14%，**比例尺本身仍是未解的那一项**。

#### 12.3.3 进了 Rust 的东西

`src/entity_drawer.rs`（**不调 Godot**，只产出图元描述）：

| 项 | 内容 |
|---|---|
| 常量表 | `ARC_POINT_COUNT=10`、`ARC_WIDTH=0.3f32`、`ARC_ANTIALIASED=false`、`SEGMENT_STEP_RAD=2.0943951023931953`、`SEGMENT_STEP2_RAD=4.1887902047863905`、`ANGLE_DIVISOR=120`、`HALF_ANGLE_MIN_RAD=0.5235987755982988`、`HALF_ANGLE_MAX_RAD=1.0733774899765125`、`HALF_ANGLE_GROWTH_DIVISOR=60`、`RADIUS_SCALE=1.5`、`ARROW_HALF_SPREAD_RAD=0.20943951023931953`、`ARROW_RADIUS_DELTA=0.5`。每条注释带 `.rodata` 槽地址 |
| 几何 | `segment_angles(V)`、`half_angle(V, base)`、`drawn_radius(pos_radius)`、`arrow_head(C, r, θ)` |
| 图元 | `Primitive::{Arc{center,radius,start,end,point_count,color,width,antialiased}, Polygon{points,colors}}` |
| 入口 | `ring_primitives()` / `arrow_primitives()` / `entity_primitives()`（= 箭头 3 + 弧 3，地址序） |
| 颜色 | `Color::from_packed_rgb(u32)` —— 三通道 `/255`、`a = 1.0`（**推断**：第 4 通道不参与 `divps`，另取常量；与真帧不透明一致） |
| 验收 | `tests/entity_drawer.rs`，11 条；每条期望值都注明来自哪条指令/哪个槽（**回归保护，不是复原证据**，见 `AGENTS.md` §0.2） |

**客户端还没改**：`client/src/play/*.gd` 仍在用它自己的近似画法（`RING_SPIN_DEG` 那套）。
本轮只把**原版事实**落成可查询的数据 + 计算，客户端照着画的接线留到下一轮
（`src/_scaffold/api.rs` / `src/_scaffold/gdext.rs` 的对外暴露也**没做**，因为一旦暴露就要同时改 `client/`，
而 `client/` 本轮明确不动）。

#### 12.3.4 仍未解（诚实清单）

1. **`PosInfo` 是什么**：`0x4b314b call 0x3c62b0`（`graphwar_plane_pos_manager.rs`）返回的
   `{u8 tag, f64 x, f64 y, f64 r}`，`tag == 1` 才继续画。`r` 的**物理含义**（碰撞半径？缩放？）没定。
2. **`V` 是什么时钟**：`0x4b2e10 call 0x519530` 返回 `f64`。§12.2 ⑦ 已经证明 `V` 同时驱动
   方位角与半张角，但 `V` 的**单位与起点**没定 ⇒ 动画时长仍未定。
3. **两个哈希表各存什么**（`map[i]` 的"起始量"、颜色表）。`base` 的语义只到"查不到就取 π/6"。
4. **第三段的角度槽** `0x180` 与 `0x198` 为什么不同（⑪）。
5. **两组是否互斥**（⑫）。
6. **`0x9bb200` 那个槽对应的引擎方法名**：本轮只到"GOT 槽 → `0x4b9a70` 内部、
   在 `PackedVector2Array`×3 + `PackedColorArray`×3 之后调用"；
   原 §2.6 用另一条路（`lea 0x1c2bad "draw_polygon"` + `call 0x3a01a0`）指到 `draw_polygon`，
   **两条路的槽号不同**，不能据此断言就是 `draw_polygon` ⇒ 记为**推断**。
7. **士兵贴图与弹道的绘制函数**（本函数不画）：`draw_texture_rect` 在 `0x4e5400`，
   `draw_line` 的 5 个调用点里没有弹道 ⇒ 仍需单独定位。

---


## 13. 对局流程的六条硬伤（原 143）

### 13.1 一页结论

| # | 用户现象 | 根因（本次定的） | 修法 | 档位 |
|---|---|---|---|---|
| 1 | 函数碰壁没有爆炸效果 | `PlayScreen` **根本没有效果层**：`EffectInfo` 在本地局不存在，联机局只记录不绘制（`16-client.md` §7 的旧账） | 新增 `GwEffectLayer`（`client/src/game/effect_layer.gd`）+ 在**弹道停止点**发 `ExplosionEffect`、在**死者站位**发 `DeathEffect`/`AshEffect` | 效果名/位置/时机 **逐位+观测**；画法 **自定** |
| 2 | 函数一直留到下一次发射 | 曲线没有任何清除点（`fire()` 只会覆盖它） | 弹道**飞到尽头**就 `_plane.clear_path()` | **用户实测**（无二进制判定点，见 §3.3） |
| 3 | 音效缺失 | 事件↔音效映射 0 条确定（`16-client.md` §4.1），本地局连"什么时候该响"都没有 | 按效果事件出声；**槽位**用二进制跳表，**音效身份仍是自定** | 槽位 **逐位**、音效 **自定** |
| 4 | 运动过程中再次发射会打断当前函数 | `fire()` 没有任何"在飞"判断 | `_shot_in_flight` 拦截，并写清拒绝理由 | **观测**（状态机）+ 客户端自定实现 |
| 5 | **还没击中目标就判胜利** | `fire()` 里**同步**做了 `_resolve_shots → _settle_round → _check_match_over`：开火当刻就判胜负、当刻就弹结算框 | 结算**延后到弹道飞完**；死亡在**弹道走到那个点**才落地 | 顺序 **观测**（`14-turn.md`/`07-protocol.md`）+ tick 语义 **观测**（`15-target-life.md`） |
| 6 | 对面是 AI 时卡住不动 | ① 回合推进靠"人类又按了一次 Fire"（`_next_turn()` 只在自己 `fire()` 之后调）；② **轮到 AI 之后没有任何人开火** | 回合推进改为**结算完成时**由 `GwTurnDriver`（规则 = `src/graphwar_turn_manager.rs`）驱动；轮到 AI 就倒计时后由 AI 自己开火 | 轮转规则 **逐位**；AI 的那一发 **自定** |
| 附 1 | 默认士兵数是 1 | `begin_match()` 无条件用玩家表的 `soldiers`（默认 1），**忽略关卡数据** | 战役关按 `10-campaign.md` §7.1 的「我方士兵」列装人 | **逐位 + 运行时**（21/21） |
| 附 2 | 成就/队伍图标过小 | 定位到 `client/src/screens/game_setup.gd:316` 的 `RankIcon` : `custom_minimum_size = Vector2(24, 24)` | **没改**（不在本任务的可改文件里，且原版尺寸无证据）——见 §8 | **未知** |

**新增文件**：`client/src/game/effect_layer.gd`、`client/src/game/turn_driver.gd`、本文。
**改动文件**：`client/src/screens/play_screen.gd`、`client/tools/selftest.gd`（**只加断言**）。
**没动**：`client/src/play/fire_fx.gd`、`client/src/play/plane_view.gd`、`src/`（Rust 一行没改）、
`client/src/app/*`、其它界面。

验证：`cargo test --offline` **333 passed**（一条没变，本轮没动 Rust）；
`bash client/run.sh selftest` **635 passed, 0 failed**（基线 581 → +54，既有断言一条没删没改）。

---


## 14. 我们自定的规则登记（**必须能一条条指出来**）

### 14.1 有意偏离、占位与自定规则（全部登记）

> 判据：凡是"原版行为没有观测证据、由我们决定"的东西，都必须出现在这张表里。

| # | 项 | 我们的做法 | 原版状态 | 影响的界面 |
|---|---|---|---|---|
| 1 | ~~弹道~~ | ✅ **已消除**：`GW2Rebuild.path_calculate` 已暴露并被客户端使用，`source=kernel`，等弦长 0.01（`16-client.md`） | 等弦长 0.01 二分采样 | PlayScreen |
| 2 | ~~命中/致死~~ | ✅ **已消除**：`GW2Rebuild.hit_test` 走 `graphwar_shot_calculator::settle::resolve_points`（掩膜 + 数据字段半径），旧 0.8 近似已删（`16-client.md`）。⚠️ 残留：原版按实体 id 排除射手，`game.rs::fire` 仍有一条 1e-12 位置排除（`15-target-life.md`） | 掩膜逐点采样、穿过即死、友军也会死 | PlayScreen |
| 3 | ~~关卡数据~~ | ✅ **已消除**：21 关标题 / 描述 / 参数（障碍模式、`min_count`、士兵数、目标数、Bot 难度、回合上限）**全部解出**，并与 ~~385 份~~ **T69：当时读数，现 401 份**回放交叉验证 21/21（`10-campaign.md`）。⚠️ 客户端已接入（`10-campaign.md`）；**仅障碍物仍不画**（公式有、原版的随机流没有） | 硬编码在 `level_info()`（`0x4ad380`） | Campaign / JoinLevelPopUp |
| 4 | ~~关卡解锁~~ | ✅ **规则已还原**：`campaign.save` = 单行 `level_<n>`（0 基、**无尾换行**、只增不减、启动不创建），写点在 `0x4183b0`；客户端是否已接入见 `16-client.md` | 同左（`10-campaign.md` 附录 A） | Campaign |
| 5 | **Bot 分队** | 第 1 个 Bot 去对面（team 1），之后按人数奇偶 | 未观测 | GameSetup |
| 6 | **Bot 名字 ↔ 难度** | 固定把 `ChatGPT/Wolfram/Alpha Zordon/Multivac/Deep Blue/Deep Thought` 依次给 0..5 档 | **对应关系未观测**（[16-client.md](16-client.md) §2.1.6 明写），且名字池与难度不是 1:1 | AddBotPopUp |
| 7 | **网络** | 没有网络层：`join_join_ip` 只校验 `host:port`，然后模拟"连接中→断开" | 真实 TCP 握手已复原（`09-network.md`、`src/_scaffold/protocol.rs`），未接进界面 | LanLobby / 三个连接弹窗 |
| 8 | **公网房间列表** | 5 条静态占位（`US Room 1/3/4`、`EU Room 1/2`，名字照抄观测） | 来源未知（`16-client.md` §8） | LanLobby |
| 9 | **聊天** | 只显示在本地，不发网络包 | 走协议（`09-network.md`） | ChatPopUp |
| 10 | **回放** | 列 `user://replays/` 的文件名；不解析、不播放 | 格式已观测（`16-client.md`），播放界面未观测 | ReplayLobby / PlayScreen |
| 11 | **内购/广告** | 广告位保留 60 px 占位条（写"disabled in this build"），内购按钮只提示 | Linux 端本来就没有（用户要求） | 11 个界面有广告条 |
| 12 | ~~音频~~ | 🔶 **链路已还原、尚未接入**：10 个导入产物四道独立检查全部通过；`humm.wav` 由 Rust 侧 hound 解析（`0x50a080`），音量 `-15f`/`-5f`、32767 归一化、静音走 Master 总线（`17-resources.md`）。"有一个文件损坏"已查明是**使用者自己的重建脚本**产物，非游戏资源 | 见 `17-resources.md` | PlayScreen |
| 13 | **结算文案** | 输：`YOU lOST`（原版原文）；赢：`YOU WON`（**占位**，tooltip 注明原文未观测） | 只观测到失败一侧 | EndGamePopUp |
| 14 | **玩家表滚动** | 玩家列表**不用** `ScrollContainer`（原版有） | 原版用 `ScrollContainer` | GameSetup（原因见 §9.1） |
| 15 | **"无对手时 Start"** | 不开始，并且**给一句提示** | 原版是**纯静默**（`archive/22-live-game-harness.md` §5.1） | GameSetup |
| 16 | **键盘编辑语义** | §4.1 那张表（推断） | 未观测 | PlayScreen |
| 17 | **函数输入上限** | 128 字符 | 未观测 | PlayScreen |
| 18 | **字号上限** | 只在小窗口下钳到最小 10 px（不设上限） | 原版无观测 | 全部 |
| 19 | **存档** | `user://gw2_client.cfg`（名字/外观/战役进度） | 原版存档格式未解，我们**不读不写**它 | PlayerScreen / Campaign |
| 20 | **回合时限到点** | 自动换手 | 时间基准已观测（`14-turn.md`），自动换手行为未逐条观测 | PlayScreen |

---


## 15. `graphwar_root_node.rs` 规格（本轮新增：屏表 / 命令总线 / 状态分派）

> **本节解决什么**：`graphwar_root_node.rs` 是 12 个 GDExtension 类里**规模最大**的一个
> （`docs/02` §16.2 类清单第 3 项），`docs/149` 记 23 个可归属函数、0 个已做。
> 本节把 6 个关键函数解到「能照着写」的粒度（其中 `0x3a22f0` **不在**那 23 条里，是无 panic 锚的构造器），并给全**屏名表**与**命令键表**。
>
> **地址口径**：一律 **ELF vaddr**；Ghidra/REA 地址 = 本地址 + `0x100000`（只加一次）。
> 本节所有「函数入口」都用 `analysis/funcstarts_ghidra_va.pkl` 与 REA `procedure_info`
> 交叉验证过；**注意 0x3a5ea8 / 0x3a6038 / 0x3a60dc 都不是函数入口**（见 §15.8 的更正）。

### 15.1 模块函数清单（`fixtures/module_funcs.tsv`，23 条）

```text
0x3a2e10 0x3a54e0 0x3a55e0 0x3a5620 0x3a5660 0x3a5760 0x3aa6a0 0x3aa820
0x3afb00 0x3afcf0 0x3afe90 0x3b00d0 0x3b0830 0x3b4ec0 0x3b56c0 0x3b5910
0x3b5ac0 0x3b5ce0 0x3b6e00 0x3b6ed0 0x3b7020 0x426430 0x433c00 0x4f90b0
```

下面 6 个是「实例装配 / 分发」的主干，本节逐条给规格：

| vaddr | 大小 | 猜的名字 | 档位 |
|---|---|---|---|
| `0x3a22f0` | `0xb20` | **构造/初始化**（把下面各字段一次装配好） | 观测（写入点 §15.3）｜⚠️ 该地址是独立函数入口，但**不在** `fixtures/module_funcs.tsv` 的 23 条里（无 panic 锚） |
| `0x3a2e10` | `0x26d0` | **`_ready()`**（名字是推断）：取 3 个 holder、连 IAP 信号 | 内容=观测／命名=推断 |
| `0x3a5760` | `0x4f40` | **逐帧/事件状态机**（Ghidra 把几十个内联体合成一个函数） | 部分观测 |
| `0x3af850` | `0x2b0` | **广告可见性闸门**（按屏名决定 create/destroy） | 观测 |
| `0x3afcf0` | `0x1a0` | 进屏前的「当前是否对局中」判定 | 推断 |
| `0x3b0830` | `0x4690` | **命令总线**（按钮 `input_text` → 动作） | 观测 |

⚠️ **`0x3a5760` 是 20288 字节、339 条比较、64 个直接调用目标**。Ghidra 把它当**一个**函数，
但它的入口第一屏就在查 `screens["PlayScreen"]`、下半段又在跑状态机——
**它极可能是 `_process()`/`notification()` 级别的总入口 + 大量内联**，不是"一个业务函数"。
本节只给能指到字节的结构，不猜它的 Rust 形状。

### 15.2 屏名表：**15 个值，地址全部逐条量到**

屏名是 `&'static str`，判据 = 代码里的 `lea rsi,[rip±X]` + 紧跟的 `mov edx,len`
（`.rodata` 里字面量**不以 NUL 结尾**，`strings` 会把整段粘成一条，见 `docs/02` §16.1）。
下表 len 都是**指令里的立即数**，不是目测。

| # | 屏名 | vaddr | len | 引用它的函数 |
|---|---|---|---|---|
| 1 | `MainMenu` | `0x19fc70` | 8 | `0x3b0830` ×3 |
| 2 | `Campaign` | `0x19fcc0` | 8 | `0x3a5760`、`0x3b0830` ×3 |
| 3 | `LanLobby` | `0x19f380` | 8 | `0x3b0830` ×2 |
| 4 | `GameSetup` | `0x1bda32` | 9 | `0x3a7cba`(in `0x3a5760`)、`0x3b0830` |
| 5 | `PlayScreen` | `0x1bd92b` | 10 | `0x3a5760` ×5、`0x3b0830` ×5 |
| 6 | `ReplayLobby` | `0x1bdaec` | 11 | `0x3b0830` ×3 |
| 7 | `PlayerScreen` | `0x1bdb2f` | 12 | `0x3b0830` |
| 8 | `JoinIpPopUp` | `0x1bdaf7` | 11 | `0x3b0830` |
| 9 | `AddBotPopUp` | `0x1bdb02` | 11 | `0x3b0830` |
| 10 | `ConfirmPlay` | `0x1bdb0d` | 11 | `0x3b0830` |
| 11 | `ExitPopUp` | `0x1bdb18` | 9 | `0x3b0830` |
| 12 | `JoinLevelPopUp` | `0x1bdb21` | 14 | `0x3b0830` ×2 |
| 13 | `ConnectingPopUp` | `0x1bda23` | 15 | `0x3a5760` |
| 14 | `EndGamePopUp` | `0x1bda3b` | **12** | `0x3a5760` |
| 15 | `DisconnectedPopUp` | `0x1bda73` | 17 | `0x3a5760` |

⇒ **7 个基础屏 + 8 个弹窗 = 15，正好等于 `docs/16` §1 的「15/15 界面」**（观测）。
另有三条**不是屏**但同池的节点名，写实现时别混进去：
`ScreensControl` `0x1bd935`(14)、`IAP_holder` `0x1bd943`(10)、`Ad_holder` `0x1bd94d`(9)
—— 这三个只在 `0x3a2e10`（`_ready`）里各被 `get_node` 一次（观测）。

**屏的持有结构**：`screens: HashMap<&'static str, Gd<Node>>`，落在 `[self+0x1638]`（表）
/ `[self+0x1640]`（bucket mask）/ `[self+0x1650]`（长度）/ `[self+0x1658]`（hash builder）。
判据（观测）：`0x3a57c8` 起是完整的 hashbrown 查找内联体 ——
`lea rdi,[rbx+0x1658]`（hasher）→ `lea rsi,"PlayScreen"; mov edx,0xa` → `call 0x47daa0`（哈希）
→ `shr rsi,0x39` 取高 7 位 → 16 字节 `pcmpeqb` 探测循环 → 命中后 `cmp qword [bucket-0x18],0xa`
（比长度）→ `movabs 0x6572635379616c50`("PlayScre") + `xor word 0x6e65`("en")（比内容）。
`cmp qword [rbx+0x1650],0; je ...` 是「表空则跳过」。
⚠️ **推断**：K 是 `&'static str`（16 字节 `(ptr,len)`，桶步长 40 字节）；V 是 `Gd<Node>`。
缺的证据：命中后的 `upcast_ref` 目标类型（`0x406250` 的第二个实参是类型名字面量，
本轮没逐条解）。

### 15.3 `[self+0xNN]` 字段表（写入点全列，用于还原结构体）

| 偏移 | 大小 | 语义 | 判据（vaddr） |
|---|---|---|---|
| `+0x58` | dword | 开关/计数，**只有 0 与 1 两个值** | `0x3a7005 cmp byte[+0x58],0`、`0x3a7d4c cmp dword[+0x58],1`、`0x3afe f1 cmp dword[rbx+0x70],1`（相邻字段） |
| `+0x60` | 指针 | 交给 `0x41d1f0` 的对象 | `0x3a700f`、`0x3a7d56` |
| `+0x15c8` | qword（低字节=bool） | 主开关：为 0 时 `0x3a5760` 直接走 `0x3a60f0` | 读 `0x3a5789`；写 `0x3a60e6`(0)、`0x3a8ae9`(0)、`0x3b1ff2`、`0x3b398f` |
| `+0x15cc` | dword | **倒计数**（`dec` 一次就跳到 `0x3a60f0`） | `0x3a5796`-`0x3a57a2`、`0x3a61d5`-`0x3a61e1` |
| `+0x15d0` / `+0x15d8` | qword / dword | 一个 `String`+长度的返回值落点 | `0x3a60ad`、`0x3a60b4` |
| `+0x1638…+0x1668` | — | 屏表 `HashMap<&str, Gd<Node>>` | §15.2 |
| `+0x1668` | 指针→单元 | **play 侧控制器**；`[单元+0x10]` 借用标记、`[单元+0x18]` 载荷 | 约 50 处，见 `0x3a6a7f`、`0x3b0b75` |
| `+0x16c8` | 指针→单元 | **另一个控制器/数据对象**，同形状 | `0x3a5f27`、`0x3a6a60`、`0x3b0b49` |
| `+0x1702` | bool | 闸门 A（为 1 时 `0x3a5760` 走 `0x3a60f0`） | 读 `0x3a5774`、`0x3a65f1`；写 `0x3b3996`(1)、`0x3a8af3`(0)、`0x3b4094`(0) |
| `+0x1703` | bool | 闸门 B | 读 `0x3a57ad`、`0x3a61ec`；写 `0x3b2130`(1)、`0x3b3ad4`(1)、`0x3b50d4`(0) |
| `+0x1704` | u8 | **当前屏枚举**，观测到值 0/1/2/3/4；**只在 `0x3b0830` 里被写** | 写 `0x3b0931`(0)、`0x3b0996`(1)、`0x3b3168`(2)、`0x3b08ac`(3)、`0x3b237f`(4)；`0x3a5760` 在 `0x3a6fdc` 按它 `match {1,2,4}` |
| `+0x1705` | u8 | **对局状态枚举**（`GameState`），全库**只有一个写入点** `0x3a8a09`（`mov [rbx+0x1705], r15b`） | 比较：`0x3a6e7e`(=8)、`0x3a7cd8`(=6)、`0x3afd1a`(=6) |

**构造期的初值（观测，`0x3a2b25`-`0x3a2b30`）** —— 这一条把两个枚举的起点钉住了：

```text
0x3a2b25  mov dword [r15+0x15c8], 0
0x3a2b30  mov dword [r15+0x1702], 0x8010000     ; ← 4 个字节一次写
          ⇒ [0x1702]=0x00  [0x1703]=0x00  [0x1704]=0x01  [0x1705]=0x08
```

⇒ **`+0x1704` 初值 1、`+0x1705` 初值 8**。
再结合「`0x3b0830` 把 `+0x1704` 写成 0/1/2/3/4」与「启动默认进 `MainMenu`」，
可以给一条**推断**：`+0x1704` 的 1 = `MainMenu`（缺的证据：把 5 个写点与 5 个
`get_node` 目标一一对上）。`+0x1705` 的 8 则明示它**不是** `docs/14` §2 那个 6 态枚举
（6 态最大下标是 5），实现时要另建一个枚举。

⚠️ **未知（重要）**：`+0x1705` 的**枚举定义**没解出来。已知它被与 `8`、`6` 比较，
而 `docs/14` §2 的状态机只有 6 态（`Setup … EndingGame`）⇒ **值 6 不可能是那 6 个状态之一**，
要么客户端状态机比服务端多几态，要么这个字段不是 `GameState`。
缺的证据：写入点 `0x3a8a09` 的 `r15b` 来源（本轮只追到 `0x3a6f59` 的常量 `6` 与 `0x3afcf0` 的判定）。
**这是本节最大的未决项，实现时不要照抄成「state==6 就是 X」。**

### 15.4 `0x3a2e10` `_ready()`（观测）

- **入参**：`rdi` = self（`GraphwarRootNode`）。
- **取节点**：`get_node("ScreensControl")`（`0x1bd935`）、`get_node("IAP_holder")`（`0x1bd943`）、
  `get_node("Ad_holder")`（`0x1bd94d`），各一次；随后 `upcast_ref` 到具体类
  （`0x1bd8f2`，14 次）——被上抛的类型名在 `0x1c1c5a` / `0x1c1c87` 池里：
  `graphwar_button::GraphwarButton`、`graphwar_function_input::GraphwarFunctionInput`、
  `graphwar_ad_switch::GraphwarAdSwitch`（观测）。
- **连信号**（同池字面量 + `connect` 口径的间接调用）：
  `request_permissions_result`（`0x1bd956`）、`on_request_permissions_result`（`0x1bd970`）、
  `purchase_confirmed`（`0x1bd98d`）、`purchase_denied`（`0x1bd99f`）、
  `VersionLabel`（`0x1bd9ae`）、`process`（`0x1bd9b9`）、
  以及 `0x19c1d0` 池里的 `purchase_pending` / `function_update_limit_info_event` /
  `add_soldier_request` / `entity_removed_event` / `ban_connect…`。
- **写字段**：`+0x1638`（屏表，`0x3a3b71`）、`+0x1668`（`0x3a3249` 起 8 处）、`+0x16c8`（`0x3a3df2`）。
- 档位：**观测**（字面量 + 上抛点）。⚠️ **未知**：`connect` 用的是哪个 GOT 槽（
  `0x9bb030` 未定名，见 `docs/14` §9.2），所以「连的是信号还是 property」是**强推断**。

### 15.5 `0x3af850` 广告可见性闸门（观测，可照写）

```
fn 0x3af850(rdi = &{names: Vec<(&str)>, ad_holder: Option<Gd<AdHolder>>},
            rsi = name_ptr, rdx = name_len, rcx = &bool)
```
- `rbx = [rdi+0x18]`，`test rbx,rbx; je 0x3afaf0`（`0x3af868`）⇒ 没有 `Ad_holder` 直接返回。
- `r15 = [rdi]`；`movdqa xmm0,[r15]; pmovmskb` ⇒ 表头带 16 字节「空位掩码」（`0x3af883`）。
- 遍历：`rbp = [r15+rax*8-0x20]`（名字 ptr）、`r12 = [r15+rax*8-0x18]`（len）（`0x3af928`）。
- 判等：`cmp r12,rdx; jne`（长度先比，`0x3af932`）→ `call *0x9baa10`（三参 memcmp，`0x3af944`）。
- **两个长度 10 的特例**（`0x3af957` 之后）：`0x756f72676b636162`+`0x646e` = **`background`**；
  `0x6572635379616c50`+`0x6e65` = **`PlayScreen`**。
- 命中/未命中都归到 `0x3af8a0`：`upcast_ref`（`0x406250`，"upcast_ref" 长 10）→
  `call *0x9ba978`，`esi = bpl`（来自第 4 个实参那个 `bool`）。
- ⇒ **推断（方向唯一）**：`*0x9ba978` = 设置可见性一类的 bool 成员（`set_visible` 候选）；
  `0x3af850(name, visible)` 决定「这一屏要不要挂广告」。**`PlayScreen` 与 `background`
  被单列**，与 `docs/19` 的「`play_screen` 里没有 `AdContainer`」一致（两路证据独立）。
- `call_deferred` 侧：`create_ad_view`（`0x1bd9c1`）/ `destroy_ad_view`（`0x1bd9cf`）
  **只被本函数引用**（各 1 处，`0x3af9xx` 那两个分支）。
- 调用者：`0x3a7bed`、`0x3a899b`（在 `0x3a5760` 内）、`0x3b3f2b`、`0x3b410f`、`0x3b4257`（在 `0x3b0830` 内）。
  ⚠️ **更正**：`docs/19` §③ 记的「`show_screen` `0x3a5ea8` → create_ad_view `0x3a6038`」
  这两个地址**都不是指令边界**（`0x3a6033` 起是一条 7 字节的 `mov rdi,[rsp+0xe8]`）。
  真实的调用链是 **命令总线/状态机 → `0x3af850` → `call_deferred("create_ad_view"|"destroy_ad_view")`**。
- **未知**：`0x9ba978` / `0x9baa10` 的引擎侧成员名；`Vec` 里到底是 12 个「带 AdContainer 的屏」
  还是 15 个屏名（`docs/19` 的 `.tscn` 清点给 12）。

### 15.6 `0x3b0830` 命令总线（观测：键表逐条量到）

签名（Ghidra）：`ulong FUN_004b0830(long self, ulong *name_ptr, ulong *name_len)`。
参数其实是 `(self, &str)`：`rdx` 是**长度**，函数体第一件事就是
`if (len != 8) { if (len == 0x14) … }`（`0x4b0830.c` 第 128/129 行）。

**入口**：唯一调用点 `0x3a6d7d`（在 `0x3a5760` 内），而且是在一个**循环**里：
`0x3a6d40 cmp dword[r14],3` → `call 0x3faf60`（Variant→&str）→
`0x3a6d7d call 0x3b0830(self, ptr, len)` → 回收。

**键表**：函数体用「先比长度、再比 8 字节立即数」的方式匹配下列键
（下面每条都是把 `movabs/xor` 的立即数按小端还原出来的，**观测**）：

| 键 | 长度 | 判据（反编译行） |
|---|---|---|
| `player_settings` | 15 | `0x4b0830.c:204`（`0x73676e6974746573`+`0x735f726579616c70`） |
| `start_level` | 11 | `:1389` |
| `multiplayer` | 11 | `:1418` |
| `create_game` | 11 | `:1419` |
| `toggle_mute` | 11 | `:1438` |
| `exit_campaign` | 13 | `:1769` |
| `ask_exit_play` | 13 | `:1790` |
| `cancel_add_bot` | 14 | `:1846` |
| `exit_lan_lobby` | 14 | `:1857` |
| `cancel_join_ip` | 14 | `:1874` |
| `add_bot` | 7 | `:1026` |
| `join_ip` | 7 | `:1040` |

⚠️ 与 `docs/16` §1 第 2 条互相印证：**按钮的 `input_text` 就是这套键**（`campaign` /
`add_bot_3` / `fire` / `toggle_names` …）⇒ 本函数就是那个「命令总线」。
**推断**：上面 12 条只是本轮**解到底**的；函数体还有大量 `param_3` 长度分支
（8 / 0x14 / 0xf / 6 / 3 …），键总数应当 >12，**未穷举**。缺的证据：
把 `0x4b0830.c` 的 131 KB 反编译逐分支过一遍（本轮只做了长度分支 + 立即数还原）。

**它做的事**（观测）：
1. 写 `[self+0x1704]`（当前屏）—— 0/1/2/3/4（§15.3）；
2. 写 `[self+0x1702]`、`[self+0x1703]` 两个闸门；
3. 大量 `lea rdi,[rbx+0x1638]` + `lea r14,[rbx+0x1638]`（屏表查找，32 处）后接
   `[self+0x1668]` / `[self+0x16c8]` 的两个控制器；
4. 调 `0x3af850` ×3（广告）、`0x3afcf0`（`0x3b385f`）；
5. `get_node` 到 `PlayerScreen` 下的 `LevelTitleLabel`/`AxisModeButton`/`FunctionModeButton`/
   `TurnModeButton`/`TimeModeButton` 并 `set_button_icon`（`0x1bdb86`，长 15）；
   `unlock_skins`（`0x1bdaaf`）/`purchase_graphwar_support`（`0x1bdabb`）/
   `Waiting for permissions.`（`0x1bdad4`）。
6. 事件名比较池（`pcmpeqb` 16 字节）：`0x19cd70`（`…state_info_event`）、`0x19cef0`
   （`toggle_view_functions`）、`0x19d180`（`cancel_exit_play`/`player_info_event`）、
   `0x19d3e0`（`cancel_connecting`/`function_active_event`）、`0x19dc90`
   （`exit_replay_lobby`/`destroy_obstacle`/…`count_info_event`/`time_mode_info_event`）、
   `0x19e6b0`（`exit_player_sett`/`target_info_event`/`function_active…`/`chat_message_eve`）。
   ⇒ **`0x3b0830` 不只是「切屏」，它还吞掉了一批远程事件名**（观测到串，**推断**为同一
   `match` 的其它分支）。⚠️ 这条与 `docs/14` §9.3「`function_active_event` 只被 `0x3d5260` 引用」
   **不冲突**：`0x3b0830` 引用的是那 16 字节池的**同一段字面量**，属另一处引用点。

### 15.7 `0x3a5760`：状态机骨架 + 与三个外部对象的接线（部分观测）

**入口闸门**（全部观测，`cmp`/跳转地址逐条给）：

```text
0x3a5774  cmp byte [self+0x1702], 0 ; jne 0x3a60f0      ; 闸门 A
0x3a5789  cmp byte [self+0x15c8], 0 ; je  0x3a60f0      ; 主开关
0x3a5796  mov eax,[self+0x15cc]; test; je 0x3a57ad
0x3a57a0  dec eax; mov [self+0x15cc],eax; jmp 0x3a60f0  ; 倒计数一次就收工
0x3a57ad  cmp byte [self+0x1703],0 ; jne 0x3a60f0      ; 闸门 B
0x3a57ba  cmp qword [self+0x1650],0 ; je 0x3a6095       ; 屏表空
0x3a57c8  …查 screens["PlayScreen"]（§15.2）→ 拿到 play 控制器
0x3a5e18  rax = [rip+0x614891] (GOT 0x9ba6b0); cl=[rax+0x14f0]
0x3a5e26  test cl,cl; je 0x3a98c7                       ; 引擎单例未就绪 → panic 路径
0x3a5e36  call *[rax+0x11e0]
0x3a5e3c  取 OS 名 → cmp len,3 + "iOS"(0x4f69/0x53) → 0x3a8db7
0x3a5ebc  再取一次 → cmp len,7 + "Android"(0x72646e41/0x64696f72) → 0x3a8ee0
```

⇒ **推断**：`0x3a5e18`-`0x3a5f00` 这一段是 `OS::get_name()` 的平台判定（iOS / Android），
两处命中分别跳到 `0x3a8db7` / `0x3a8ee0`（媒体相册/权限那套，见同池
`publish_video_to_album` `0x1bd9de`、`publish_image_to_album` `0x1bda0d`、
`Android_mediastore_holder` `0x1bd9f4`、`IOS_album_holder` `0x19c040`）。

**与 `play_screen_control` 的接线**（观测，调用点逐条）：

| 调用点 | 目标 | 传参 |
|---|---|---|
| `0x3a6aaf` | `0x3dcbb0` | `rdi=[[self+0x16c8]+0x18]`、`rsi=[[self+0x1668]+0x18]` |
| `0x3a6d7d` | `0x3b0830` | `rdi=self`、`rsi/rdx = 循环里的 &str` |
| `0x3a6fbf` | `0x3da130`（胜负横幅） | `rdi=[rbx+0x18]`、`rsi=[r14+0x1f8]` |
| `0x3a60dd` | `0x3d9b50`（回放视图） | `rdi=[[self+0x16c8]+0x18]` |
| 4×（`docs/14` §9.1） | `0x3d9b50` | 同上形状 |

**与 `Ad_holder` 的接线**：只有 `0x3af850` 一条路（§15.5），
`+0x1668`/`+0x16c8` 两个控制器都**不直接**碰广告。

**与 `lan_vbox` 的接线**：**观测到的是「没有直接调用」** ——
`tools/callers.py --module graphwar_lan_vbox.rs`（10 个函数）只查到 **1 个外部调用者
`0x500810`（未归属）**，不在 `root_node` 的 64 个直接调用目标里。
`root_node` 与局域网列表的唯一联系是 `get_node("LanLobby")`（`0x19f380`，`0x3b0830` 里 2 处）
⇒ **推断**：`lan_vbox` 是挂在 `LanLobby` 场景里的独立控件，由脚本/引擎驱动，
`root_node` 只负责切屏到它。⚠️ 缺的证据：`Gd` 信号回调（`call_deferred`/`connect` 的闭包）
不在 `call rel32` 里，需要 `tools/ptr_slots.py` 或运行时复核。

### 15.8 三条地址更正（写实现前必读）

1. **`0x3a5ea8` 不是函数入口**。它落在 `0x3a5760`（`0x3a5760…0x3aa6a0`）**内部**。
   `docs/19` §③ 把它当作 `GraphwarRootNode::show_screen` 的入口，那是**文件偏移口径**
   （`0x3a5ea8 - 0x100000 + 0x101000`）——本仓库的 `AGENTS.md` 已记过这个坑。
2. **`0x3a6038` / `0x3a60dc` 也不是指令边界**（`0x3a6033` 起是 7 字节 `mov`）。
   广告链路的正确落点是 `0x3af850`（§15.5）。
3. **`0x3b0830` ≠ `show_screen`**。它匹配的是**小写命令键**（§15.6），屏名在它里面
   只作为 `get_node` 实参出现。真正的「切屏」由它写 `[self+0x1704]` 完成 ——
   所以复现时应当是 **`command(&str) -> 设 current_screen + 显隐 + 广告闸门`** 一个函数，
   而不是「`show_screen(name)` 再进来分派」。

### 15.9 本节没解出来的（照实写）

| 缺口 | 缺什么证据 |
|---|---|
| `[+0x1705]` 枚举定义（值 6 / 8 是什么） | 追 `0x3a8a09` 的 `r15b`；目前只知道 `0x3a6f59` 有过 `mov r15b,6` |
| `0x3b0830` 的**全部**命令键（已解 12 条） | 131 KB 反编译逐分支过一遍 |
| `0x47daa0` / `0x9ba978` / `0x9baa10` / `0x9ba990` / `0x9ba998` 的引擎侧成员名 | 运行时读 GOT 槽（Frida 本轮不可用：`frida_binding.node` 缺失） |
| 屏表 V 的确切类型、`upcast_ref` 的目标类名 | 逐条解 `0x406250` 的第 2 实参 |
| `lan_vbox` 与 `root_node` 的信号级联系 | `ptr_slots` + 运行时 |

---

### 15.10 实现侧：已落码的部分、四条更正、仍未落的（实现轮补充）

> **本节解决什么**：§15.1–§15.9 是**规格**；本节记「规格变成代码」时**逐字节复核**的结果。
> 落地文件：`src/graphwar_root_node.rs`（公开 API）、`tests/graphwar_root_node.rs`（接受验收）。
> **本节新增的每一条都标了档位**；与 §15 旧结论冲突的，以本节为准并写明改了什么。

#### 15.10.1 落码清单（与原版分母对照）

| 原版函数 | 落在哪 | 覆盖程度 | 档位 |
|---|---|---|---|
| `0x3af850` **切屏 + 广告** | `FN_SHOW_SCREEN` / `ScreenSwap` / `screen_swap` / `apply_show_screen` | **纯逻辑全覆盖**（逐分支真值表见 §15.10.4） | 观测 |
| `0x3b0830` 命令总线 | `FN_COMMAND_BUS` / `Command` / `CommandEvidence` / `field::CURRENT_SCREEN` | **12 条键 + 字段写点**；其余分支未过完 | 观测 |
| `0x3a2e10` `_ready` | `FN_READY` / `READY_NODES` / `READY_POOL_LITERALS` | 3 个 `get_node` + 池字面量；**不可执行**（Godot 侧不在本 crate） | 观测 |
| `0x3a22f0` 装配/初始化 | `FN_CONSTRUCT` / `constructor_init_fields` / `CONSTRUCTOR_IMM_STORES` | 初值字 + 8 条立即数写 | 观测 |
| `0x3af700` 按名查屏 | `FN_SCREEN_GET` / `SCREENS_MAP_OFFSET` | 只给「它是 hashbrown 查找 + 表形状」 | 观测 |
| `0x3afcf0` 对局中判定 | `FN_BUSY_CHECK` | **仅地址**，函数体未解 | 推断 |
| `0x3a5760` 状态机 | `FN_STATE_MACHINE` | **仅地址**；只落了「进 `PlayScreen` 那条路」的产物（切屏调用） | 部分观测 |

⇒ **进度口径**（`AGENTS.md` §0 第 2 条）：23 条可归属函数里，**2 条部分落码**
（`0x3b0830`、`0x3a2e10`），**21 条未落码**；另有 3 条**无 panic 锚**的骨干函数
（`0x3a22f0` / `0x3af700` / `0x3af850`）不在那 23 条里，其中 `0x3af850` 已全覆盖。
⚠️ `cargo test` 全绿**不**改变这个分母。

`0x3a5760`（20288 字节 / 339 条比较 / 64 个直接调用目标）**刻意不猜**：Ghidra 把它当
一个函数，但它极可能是 `_process` 级入口 + 大量内联，本文件只写它**可指认的产物**。

#### 15.10.2 逐位钉住的两张表（复核方法与结果）

**做法**：`.rodata` 的 vaddr == 文件偏移 ⇒ 直接按 [`addr`] 读字节；长度用**第二个独立来源**
（使用点的 `mov $len,%edx`/`%r8d`）或**紧邻关系**（`addr + len` == 下一个字面量起点）交叉验证。

屏名（15 条，全部字节复核过；`len` = 字节数）：

| # | 屏名 | `.rodata` | len | 长度立即数所在指令 | 紧邻的下一个字面量 |
|---|---|---|---|---|---|
| 1 | `MainMenu` | `0x19fc70` | 8 | `0x3b3f23` | `0x19fc78`（未解） |
| 2 | `Campaign` | `0x19fcc0` | 8 | `0x3a8993` | `0x19fcc8` = `YOU lOST` |
| 3 | `LanLobby` | `0x19f380` | 8 | `0x3b3e7b` | `0x19f388`（未解） |
| 4 | `GameSetup` | `0x1bda32` | 9 | `0x3a7cc6` | `0x1bda3b` = `EndGamePopUp` |
| 5 | `PlayScreen` | `0x1bd92b` | 10 | `0x3a57d6` | `0x1bd935` = `ScreensControl` |
| 6 | `ReplayLobby` | `0x1bdaec` | 11 | `0x3b3ef0` | `0x1bdaf7` = `JoinIpPopUp` |
| 7 | `PlayerScreen` | `0x1bdb2f` | 12 | `0x3b11fd` | `0x1bdb3b` = `LevelTitleLabel` |
| 8 | `JoinIpPopUp` | `0x1bdaf7` | 11 | `0x3b0a94` | `0x1bdb02` = `AddBotPopUp` |
| 9 | `AddBotPopUp` | `0x1bdb02` | 11 | `0x3b2d6f` | `0x1bdb0d` = `ConfirmPlay` |
| 10 | `ConfirmPlay` | `0x1bdb0d` | 11 | **无**（见更正 ②） | `0x1bdb18` = `ExitPopUp` |
| 11 | `ExitPopUp` | `0x1bdb18` | 9 | **无**（见更正 ②） | `0x1bdb21` = `JoinLevelPopUp` |
| 12 | `JoinLevelPopUp` | `0x1bdb21` | 14 | `0x3b0df8` | `0x1bdb2f` = `PlayerScreen` |
| 13 | `ConnectingPopUp` | `0x1bda23` | 15 | `0x3a6c58` | `0x1bda32` = `GameSetup` |
| 14 | `EndGamePopUp` | `0x1bda3b` | **12** | `0x3a8122`（`mov $0xc,%edx`） | `0x1bda47` |
| 15 | `DisconnectedPopUp` | `0x1bda73` | 17 | `0x3a7555` | `0x1bda84` |

命令键（12 条，全部由**两条窗口立即数**还原；`len` 由第二窗口偏移 `len-8`（7 字节的取 `len-4`）钉死）：

| # | 键 | len | 第一窗口 | 第二窗口 | 第二窗口偏移 |
|---|---|---|---|---|---|
| 1 | `player_settings` | 15 | `0x3b0886` | `0x3b0894` | `0x7` |
| 2 | `start_level` | 11 | `0x3b16b7` | `0x3b16c5` | `0x3` |
| 3 | `multiplayer` | 11 | `0x3b16dd` | `0x3b16eb` | `0x3` |
| 4 | `create_game` | 11 | `0x3b1703` | `0x3b1711` | `0x3` |
| 5 | `toggle_mute` | 11 | `0x3b1729` | `0x3b1737` | `0x3` |
| 6 | `exit_campaign` | 13 | `0x3b1ed4` | `0x3b1ee2` | `0x5` |
| 7 | `ask_exit_play` | 13 | `0x3b1efa` | `0x3b1f08` | `0x5` |
| 8 | `cancel_add_bot` | 14 | `0x3b21d0` | `0x3b21de` | `0x6` |
| 9 | `exit_lan_lobby` | 14 | `0x3b21f6` | `0x3b2204` | `0x6` |
| 10 | `cancel_join_ip` | 14 | `0x3b221c` | `0x3b222a` | `0x6` |
| 11 | `add_bot` | 7 | `0x3b0a50`（4 字节） | `0x3b0a59`（`xor 0x3(%r12)`） | `0x3` |
| 12 | `join_ip` | 7 | `0x3b0a6b`（4 字节） | `0x3b0a74`（`xor 0x3(%r12)`） | `0x3` |

比较形态（**观测**，全部 12 条一致）：
`movabs $<前 8 字节>,%rax; xor (%r12),%rax` → `movabs $<后 8 字节>,%rcx; xor 0x<len-8>(%r12),%rcx`
→ `or %rax,%rcx; je <命中>`。两个窗口的**并集**正好覆盖整条键，所以 `len` 不是抄来的。

#### 15.10.3 四条更正（与 §15 旧结论冲突，以此为准）

**① `EndGamePopUp` 是 12 字节，不是 11**（§15.2 第 14 行已就地改）。
判据有两条且互证：名字内容 12 字节；唯一使用点 `0x3a811b`（`lea`）+ `0x3a8122`
（`mov $0xc,%edx`）。旧表的 11 会切出 `"EndGamePopU"`，`get_node` 永远查不到。

**② `ConfirmPlay`(11) / `ExitPopUp`(9) 没有「代码里用的长度」证据，而且这里有个未解之谜**：
全库只有**一处** `lea 0x1bdb0d`，在 `0x3b3783`，紧跟的长度是 **`0x14 = 20`**；
它随后 `add $0x1638,%rbx`（把 `rbx` 变成**屏表**指针，`0x3b377c`）、`mov %rbx,%rdi`，
再**尾调用** `0x3af700`（按名查屏）。而 `0x1bdb0d` 起的 20 字节正好是
`"ConfirmPlayExitPopUp"`（两个屏名在 `.rodata` 里紧邻）。
⇒ 两种读法都成立，**未定**：(a) 原版这一处的键写成 20 字节，于是查不到、这一支**无动作**；
(b) 屏表里真有一个 20 字节的键（那就不是「15 个屏」）。缺的证据：屏表的**插入点**
（`map.insert` 的 `(ptr,len)` 实参）；拿到插入点就能一次定案。
`ExitPopUp` 更彻底：全库**没有** `lea 0x1bdb18`，只能用 `0x1bdb0d + 11` 得到。

**③ `0x3af850` 的语义是「切屏」，`[rdi+0x18]` 是**屏表长度**，不是广告持有者**（§15.5 已就地更新口径）。
两条独立证据：
1. 同一条 `[rdi+0x18]` 在 `0x3af868` 取出后，`0x3af8d7` 是 `dec %rbx; je <结束>`
   —— 它被当**循环计数**用，不可能是 `Option<Gd<..>>` 的判空；
2. `0x3a57ba` 用**同一个偏移**（`[self+0x1650]` = `0x1638 + 0x18`）判「屏表空，跳过」。
   `0x3af71f` 又用 `+0x20`（= `0x1658`）取 hasher ⇒ 这三处描述的正是**同一张屏表**。
   广告持有者在**第 4 实参**那个 16 字节捕获态的 `+8`：`0x3a7bed` 那个调用点先把
   `%r12(=0)`/`%r14(=0)` 存到 `0x48(%rsp)`/`0x50(%rsp)`、把 `1` 存到 `0x40(%rsp)`
   （`0x3a7bc8`–`0x3a7bd7`），再 `lea 0x40(%rsp),%rcx` 传进第 4 实参。
而函数主体是「屏表逐项 `set_visible(name == 目标)`」⇒ **它就是 `docs/19` §③ 记成
`show_screen` 的那个动作**（旧记的两个入口地址都不是函数边界，§15.8 已说）。
⚠️ 仍然只是**推断**的部分：`call *0x9ba978(gd, bool)` = `set_visible`、
`call *0x9baa20(gd) -> bool` = `is_visible`、`0x39fe10` = 组 `call_deferred` 的 `Variant`。
三者的 GOT 槽都没定名（§15.9 同一缺口）。

**④ 第 7 条命令键是 `ask_exit_play`，不是 `exit_ask_play`**（§15.6 表已就地改）。
立即数是 `0x746978655f6b7361`（`"ask_exit"`）+ `0x79616c705f746978`（`"xit_play"`），
指令 `0x3b1efa` / `0x3b1f08`。词序写反会让这条命令永远不被命中。

#### 15.10.4 `0x3af850` 的完整决策表（观测）

`fn(self, name: &str, capture: &{ +0x00: bool, +0x08: <Godot 对象> })`，对屏表
**每一个条目** `entry`：

| 条件 | 动作（指令） | 可见性 |
|---|---|---|
| `entry == name` 且 `entry != "PlayScreen"` | — | `true`（`0x3afa54` → `0x3af8a7`） |
| `entry == name == "PlayScreen"`，闸门未开 | — | `true`（`0x3afa8e`） |
| 同上，闸门开（`capture[0] && is_visible(PlayScreen)`） | `call_deferred("destroy_ad_view")` @`0x3afad5` | `true` |
| `entry == "background"` 且未命中 | **什么都不做**（`0x3af980` → `0x3af8cd`） | 不变 |
| `entry == "PlayScreen"` 且未命中，闸门未开 | — | `false`（`0x3af9d1`） |
| 同上，闸门开 | `call_deferred("create_ad_view")` @`0x3afa1e` | `false` |
| 其它未命中 | — | `false`（`0x3af8a0`） |

⇒ 一句话：**只有被点名的那个屏可见**；`PlayScreen` 进出对局时顺带拆/建广告；
`background` 完全不动。**顺序**：`call_deferred` 在 `set_visible` **之前**
（两个分支都是先组 `Variant`、再跳回 `0x3af8a7` 写可见性）。
⚠️ 条目**顺序**未知（`HashMap` 迭代序）；本仓库把「顺序」留成调用方的输入。

#### 15.10.5 实现轮新量到的（§15 里没有的）

- **`[+0x1704]`（当前屏）的全部 8 个写入点，全在 `0x3b0830` 内**（原先只知道 5 个值）：
  `0x3b08ac`(3)、`0x3b0931`(0)、`0x3b0996`(1)、`0x3b237f`(4)、`0x3b2caa`(0)、
  `0x3b2e24`(0)、`0x3b3168`(2)、`0x3b3416`(0)。⇒ §15.3「只在 `0x3b0830` 里被写」**成立**。
- **`[+0x1705]`（对局状态）的写入候选值至少 {1, 6, 7, 8}**（§15.9 说“只知道 6”）：
  紧邻 `0x3a8a09` 的跳转前各有 `mov $N,%r15b` —— `0x3a6e7b`=8、`0x3a6f59`=6、
  `0x3a7467`=1、`0x3a7f53`=7、`0x3a89a0`=1（`0x3a7f53` 之后 3 条指令就是
  `jmp 0x3a8a09`，定值最硬）。**枚举定义仍未解**：一个字段至少 4 个值，
  而 `docs/14` §2 的 6 态枚举最大下标只有 5。
- 构造体热路径的其余立即数写（`0x3a22f0`–`0x3a2baa`）：
  `[0x00]=0`、`[0x20]=0`、`[0x90]=3`、`[0xa0]=3`、`[0x40]=0`、`[0x58]=0`、`[0x70]=0`、
  `[0x15c8]=0`（主开关）、`[0x16fc]=0`、`[0x15d8]=0x3b9aca00`（=1e9）。
  ⚠️ 最后一条与 §15.3「`+0x15d8` 是 `String`+长度落点」**两说未合**（登记为未知）。
- `_ready` 的三个 `get_node` 都是**同一个**调用目标 `0x3acb00`，`lea`/长度/调用三地址：
  `ScreensControl` `0x3a3b07`/`0x3a3b16`/`0x3a3b1c`、
  `IAP_holder` `0x3a4129`/`0x3a4138`/`0x3a413e`、
  `Ad_holder` `0x3a41bc`/`0x3a41cb`/`0x3a41d1`。
- `0x3af700` 的**唯一**两处使用：`0x3b2d77`（`("AddBotPopUp", 11)`，表指针来自
  `add $0x1638,%rbx` @`0x3b2d61`）与 `0x3b37a3`（尾调用，见更正 ②）。

#### 15.10.6 仍未落的（诚实清单，与 §15.9 合并去重）

| 缺口 | 缺什么证据 |
|---|---|
| `[+0x1705]` 枚举定义（{1,6,7,8} 各是什么） | `0x3a8a09` 处 `r15b` 的全函数定值分析 |
| `0x3b0830` 其余命令键（已 12 条） | 131 KB 反编译逐分支审计 |
| 屏表的**插入点**与键集（决定更正 ② 的读法） | `map.insert` 的 `(ptr,len)` 实参 |
| `background` 键的来源（全库无字面量、无重定位指向它） | 同上；三者一起解 |
| `0x9ba978` / `0x9baa20` / `0x9baa10` / `0x9ba720` / `0x39fe10` 的引擎侧符号 | 运行时读 GOT 槽 |
| 屏表 V 的确切类型、`upcast_ref` 目标类名 | `0x406250` 第 2 实参逐条解 |
| `HashMap` 的**迭代序**（切屏时 `set_visible` 的调用顺序） | 运行时观测 |
| `0x3a22f0` 是构造器还是 `Clone::clone` | 它的调用点 + gdext 虚表槽 |
| `[+0x15d8]` 的 `1e9` 与「String+长度落点」两说 | 运行时观测该字段的读写 |
| `0x3a5760` 的 Rust 形状 | 按「一个个内联块各自的入口」拆，不是按 Ghidra 的函数边界 |

---

## 16. `graphwar_setup_control.rs` 规格（本轮新增：37 个锚函数 / 四格模式 / 时间档 / 玩家条目）

> **本节解决什么**：`docs/149` 记本模块 **21** 个可归属函数、**0** 个已做，`docs/02` §17 记「未实现」。
> 本轮把这一屏解到"能照着写"的粒度：37 个 `panic::Location` 锚函数**全部登记并按 7 类分工**，
> 其中 **四格模式 / 时间档 / 玩家条目 / Start-Cancel** 四类落进
> `src/graphwar_setup_control.rs`（23 条验收在 `tests/graphwar_setup_control.rs`）。
>
> **地址口径**：本节一律 **ELF 虚拟地址**；Ghidra/REA 地址 = 本地址 + `0x100000`（**只加一次**）。
> 读字节时注意 `.rodata` 与 `.text` 的平移**不一样**（`readelf -SW`：
> `.rodata` Address `0x19c000` = Off `0x19c000`；`.text` Address `0x37b940` = Off `0x37a940`，差 `0x1000`）。
> 把 `.text` 的平移套到 `.rodata` 上，会读出 ` lenVAR_XVAR_YVAR_DYADD` 这种垃圾（本轮真踩过）。

### 16.1 分母：37 / 70 / 21 —— 三个数各有各的口径

| 数 | 含义 | 档位 / 判据 |
|---|---|---|
| **70** | `src/graphwar_setup_control.rs` 的 `panic::Location` 结构体个数（= 矩阵的 `anchors`） | **逐位**：每个 `(file.ptr, file.len)` 槽的 `+8` 必须等于文件名字面量长度（`src/graphwar_setup_control.rs` = 29 字节），`line/col` 是合理正整数 |
| **37** | 引用这些 Location 的指令所在的 Ghidra 函数入口个数（= `fixtures/module_funcs.tsv` 的本模块行数） | **逐位**：37 条与 fixture **逐条相同、同序** |
| **21** | 矩阵的 `orig_funcs`：把"一个函数引用两个模块 Location"（`contested`，本模块 **8** 个）压平到贡献锚点最多的那个模块之后的数 | **观测**（`tools/coverage_matrix.py` 的口径） |

⇒ **本模块自己的分母是 37**，"21"是跨模块去重后的口径；两个数都写进
`LOCATION_ANCHOR_COUNT` / `ATTRIBUTED_FUNCS_AFTER_FLATTENING` 两个常量并在测试里钉住。

#### 16.1.1 ⚠️ `tools/class_probe.py` 的函数归属偏移 `0x1000`（本轮实测的工具坑）

`class_probe` 的 `Index.funcs_ref_slot()` 把 `analysis/xrefs.pkl` 里的**指令虚地址**
又过了一次 `off2va()`：

```python
# tools/class_probe.py（现状）
def funcs_ref_slot(self, slot):
    for t in self.xrefs.get(slot, ()):
        va = self.off2va(t[0])       # ← t[0] 已经是 vaddr，再过 off2va 就 +0x1000
        f  = self.func_of(va)
```

`xrefs.pkl` 的 `(insn_addr, kind, mnemonic, op_str)` 里 `insn_addr` **已经是虚地址**
（`analysis/build_index.py` 用 `md.disasm(blob, t['addr'])` 生成），而 `off2va` 对落在
`.text` 的地址会再加 `0x1000`（`.text` 的 Address 比 Off 大 `0x1000`）。
**后果**：`tools/class_probe.py module graphwar_setup_control` 打印的 `funcs:` 列表
是"真实函数**再高 0x1000**"的那个函数。实测症状：它给出 23 个函数，
与 `fixtures/module_funcs.tsv` 的 37 个**只有 6 个重合**，一眼看像"两份数据打架"。

正确做法（本节全部数据用的就是它）：**直接 `bisect` 虚地址**归属，不要过 `off2va`。
三步复算，结果与 fixture 逐条相同：

1. 取 `.data.rel.ro` 里 `addend == 0x1a4a55`（`src/graphwar_setup_control.rs` 字面量；
   全库**只有这一份**，70 个 `R_X86_64_RELATIVE` 槽**全部**指向它）的
   `R_X86_64_RELATIVE` 槽 = Location 的 `file` 槽（70 个）；
2. 每个槽 `+8` 是长度（必须 = 29），`+16` 是 `(line, col)`；
3. `xrefs.pkl[槽]` 给出**指令虚地址**，直接 `bisect(funcstarts_ghidra_va.pkl, vaddr)` 得函数入口
   ⇒ 37 个，逐条等于 `fixtures/module_funcs.tsv`。

`tools/module_map.py` 早就是对的（`i = bisect.bisect_right(funcstarts, insn_addr) - 1`），
所以 **fixture 可信、`class_probe` 的 `funcs:` 列不可信**（它的 `literals` 列不受影响）。

### 16.2 37 个函数的分工（观测，逐个量过）

`size` = 到下一个 Ghidra 函数入口的距离；`Location 行` = 该函数引用的 `src/graphwar_setup_control.rs:line:col`。
"已落码"指本轮 `src/graphwar_setup_control.rs` 有对应实现。

| # | 函数 | size | Location 行 | 分类 | 档位 | 已落码 |
|---|---|---|---|---|---|---|
| 1 | `0x4b88d0` | 384 | `95:1` | 虚方法/属性胶水（槽 `0x9bb670`） | 观测形状 / 语义**未知** | — |
| 2 | `0x4b8a50` | 384 | `95:1` | 虚方法/属性胶水（槽 `0x9bb678`） | 同上 | — |
| 3 | `0x4bcc60` | 544 | `46:10` | 虚方法/属性胶水（槽 `0x9ba278`） | 同上 | — |
| 4 | `0x4bce80` | 432 | `95:1` | 虚方法/属性胶水（槽 `0x9ba290`） | 同上 | — |
| 5 | `0x4bd030` | 592 | `608:1` | 虚方法/属性胶水（槽 `0x9ba288`） | 同上 | — |
| 6 | `0x4bd280` | 432 | `95:1` | 虚方法/属性胶水（槽 `0x9ba280`） | 同上 | — |
| 7 | `0x4c1e40` | 768 | `178:127,180:49` | 玩家名 `PlayerNameLabel` | 观测 | — |
| 8 | `0x4c2140` | 1712 | `187:121,189:42` | 段位图标 `RankIcon` + `set_texture` | 观测 | — |
| 9 | `0x4c27f0` | 928 | `462:133,464:26` | 事件/属性回调（哪个事件**未知**） | 推断 | — |
| 10 | `0x4c2b90` | 864 | `310:45,312:57` | **模式面板同步**（命令总线 + 列表重建都调） | 观测 | ✅ 四格取值 |
| 11 | `0x4c2ef0` | 5568 | `202:47,204:41,206:49,212:148,227:120,235:120,243:118,251:122` | **士兵图标槽**（`SoldierIconContainer`→`Skin/Face/Hat/EmptyIcon`） | 观测 | ✅ 5 槽 |
| 12 | `0x4c44b0` | 928 | `494:133,496:62` | 事件/属性回调 | 推断 | — |
| 13 | `0x4c4850` | 848 | `474:133,476:49,486:60` | 事件/属性回调 | 推断 | — |
| 14 | `0x4c4c20` | 3888 | `257:133,260:145,267:149,274:145,281:151` | **一行的四个按钮**（换队/踢人/加兵/减兵） | 观测 | ✅ 增删/换队 |
| 15 | `0x4c5b50` | 176 | `263:72` | `impl` 薄壳 | 观测形状 / 语义**未知** | — |
| 16 | `0x4c5c00` | 176 | `277:72` | `impl` 薄壳 | 同上 | — |
| 17 | `0x4c5cb0` | 176 | `284:72` | `impl` 薄壳 | 同上 | — |
| 18 | `0x4c5d60` | 176 | `270:72` | `impl` 薄壳 | 同上 | — |
| 19 | `0x4cf670` | 9776 | `652:127,744:88,745:82,746:88,762:26,781:26` | **接线**（`_ready` 级）：11 个 `get_node` + 3 个信号 + 2 个事件 | 观测 | ✅ 节点名表 |
| 20 | `0x4d1ca0` | 176 | `696:76` | `impl` 薄壳 | 观测形状 / 语义**未知** | — |
| 21 | `0x4d1d50` | 176 | `687:76` | `impl` 薄壳 | 同上 | — |
| 22 | `0x4d1e00` | 96 | `705:76` | `impl` 薄壳 | 同上 | — |
| 23 | `0x4d1e60` | 176 | `669:76` | `impl` 薄壳 | 同上 | — |
| 24 | `0x4d1f10` | 1600 | `728:76` | `GraphwarSetupControl` 泛型体（`contested`→texture_loader） | 观测 | — |
| 25 | `0x4d2550` | 176 | `678:76` | `impl` 薄壳 | 未知 | — |
| 26 | `0x4d2600` | 2416 | `793:82,797:82,802:26` | `GraphwarSetupControl` 泛型体（`contested`→texture_loader） | 观测 | — |
| 27 | `0x4d2f70` | 528 | `772:26` | `GraphwarSetupControl` 泛型体 | 观测 | — |
| 28 | `0x4d3180` | 15936 | `100:45,103:41,128:45,131:41,144:149,161:149,298:149,329:41,356:45,384:75,442:60,450:51,527:51,532:53,536:50,813:137,815:62,824:70,826:68,828:74,831:58` | **列表重建**（Team1/Team2/PlayerList/GameIpLabel，`contested`） | 观测 | — |
| 29 | `0x4d88b0` | 176 | `705:76` | `impl` 薄壳 | 未知 | — |
| 30 | `0x4d8a00` | 256 | `284:72` | `impl` 薄壳 | 未知 | — |
| 31 | `0x4d8d30` | 256 | `263:72` | `impl` 薄壳 | 未知 | — |
| 32 | `0x4d8ff0` | 239 | `687:76` | `impl` 薄壳 | 未知 | — |
| 33 | `0x4d9270` | 256 | `277:72` | `impl` 薄壳 | 未知 | — |
| 34 | `0x4d9370` | 256 | `270:72` | `impl` 薄壳 | 未知 | — |
| 35 | `0x4d9500` | 240 | `696:76` | `impl` 薄壳 | 未知 | — |
| 36 | `0x4d95f0` | 240 | `669:76` | `impl` 薄壳 | 未知 | — |
| 37 | `0x4d96e0` | 320 | `678:76` | `impl` 薄壳 | 未知 | — |

**两条从表里直接读出来的结构**（观测）：

* 第 15–18 / 30–34 两组**行号成对重复**（263/277/284/270 与 669/678/687/696/705/728/772/793），
  且第二组每个都恰好比第一组大 `0x140`–`0x150` 字节、体内无字符串无调用
  ⇒ 这是 gdext `#[godot_api]` 展开出来的**成对薄壳**（`I*` 常量 + 方法体），不是业务函数。
  **语义未知**，本文件不猜它们对应哪个方法。
* 第 1–6 六个函数的入口地址**全都出现在 `.data.rel.ro` 的函数指针槽里**
  （`0x9bb670`/`0x9bb678` 两个相邻槽 + `0x9ba280`/`0x9ba278`/`0x9ba288`/`0x9ba290` 四个）
  ⇒ **观测**：它们是函数指针表（虚方法/回调）里的实现；
  **推断**：是 `Virtual` 的几个 `_ready`/`_process`/`_draw`/`_notification` 之一，
  **缺**"槽序号 ↔ gdext 版本 vtable 顺序"的对齐证据。

#### 16.2.1 `0x4cf670` 的 11 个 `get_node` 实参（逐条，观测）

判据 = `lea rcx,[rip+X]`（`.rodata`）+ 紧随的 `mov edx,<len>`；长度都是指令立即数：

| 节点名 | `.rodata` | len | 用途 |
|---|---|---|---|
| `RoomNameLineEdit` | `0x19ea20` | 16 | 房间名（连 `on_text_change` ← `text_changed`） |
| `AxisModeButton` | `0x1c2eb2` | 14 | 第 1 格：坐标轴模式 |
| `FunctionModeButton` | `0x1c2ec0` | 18 | 第 2 格：`f(x)` / 微分方程 |
| `TurnModeButton` | `0x1c2ed2` | 14 | 第 3 格：顺序 / 同时回合 |
| `TurnTimeButton` | `0x1c39b9` | 14 | 第 4 格：回合时限（**注意**：`JoinLevelPopUp` 里同一个按钮叫 `TimeModeButton`，`docs/16` §2.1.3 已记） |
| `LockButton` | `0x1c39c7` | 10 | 房间上锁 |
| `ChatButtonSetup` | `0x1c39d1` | 15 | 打开聊天 |
| `ChatButtonPlay` | `0x1c39e0` | 14 | 对局里同一个聊天键（同一份 `impl` 复用） |
| `ChatPopUp` | `0x1c39ee` | 9 | 聊天浮层 |
| `ChatBox` | `0x1c39f7` | 7 | 聊天记录 |
| `ChatLineEdit` | `0x1c39fe` | 12 | 聊天输入（连 `on_chat_submitted` ← `text_submitted`） |

另连 `on_visibility_change` ← `visibility_changed`（`0x1c2d1f`/`0x1c39a7`），
并订阅事件 `game_state_info_event`（`0x1c2c05`）、`chat_message_event`（`0x1c3a18`）。

⚠️ **4 个模式按钮没有连 `pressed`**：函数体里连的信号只有 `text_changed`、
`visibility_changed`、`text_submitted` 三个。⇒ **推断**：点模式走按钮的 `input_text`
→ `root_node` 命令总线（`docs/16` §15.6）。缺：`.tscn` 里这 4 个按钮的 `input_text` 值 +
那 131 KB 反编译里对应分支。

### 16.3 四格模式：两张**逐位**表

#### 16.3.1 图标 id 表（`0x4c9190`，函数 size `0x6130`）

这个函数（矩阵记在 `graphwar_texture_loader.rs`，本节只**借用**数据、不声称归属）
把 "id → 纹理" 一条条塞进表里，形态固定：

```text
lea    rdi,[rip+X]        ; X = res://… 字面量
mov    esi,<len>          ; 长度立即数
call   0x4b1c80
mov    edx,<id>           ; id（为 0 时是 xor edx,edx）
call   0x43f7c0
```

全函数 **45** 条 `(path, len, id)`。四格模式用到的 14 条（**逐位**）：

| 类 | id | 路径 | len | `call 0x4b1c80` 处 |
|---|---|---|---|---|
| Axis（`+0x3a`） | 0 | `res://axis_option_0.svg` | 23 | `0x4c9205` |
| | 1 | `res://axis_option_1.svg` | 23 | `0x4c928b` |
| | 2 | `res://axis_option_2.svg` | 23 | `0x4c9314` |
| | 3 | `res://axis_option_3.svg` | 23 | `0x4c939d` |
| Function（`+0x38`） | 0 | `res://fx_option.svg` | 19 | `0x4c9493` |
| | 1 | `res://dx_dy_option.svg` | 22 | `0x4c9519` |
| Turn（`+0x39`） | 0 | `res://turns_sequential.svg` | 26 | `0x4c960f` |
| | 1 | `res://turns_simultaneous.svg` | 28 | `0x4c9695` |
| Time（`+0x3b`） | 0 | `res://turn_30s.svg` | 18 | `0x4c978b` |
| | 1 | `res://turn_1m.svg` | 17 | `0x4c9811` |
| | 2 | `res://turn_2m.svg` | 17 | `0x4c989a` |
| | 3 | `res://turn_3m.svg` | 17 | `0x4c9923` |
| | 4 | `res://turn_5m.svg` | 17 | `0x4c99ac` |
| | 5 | `res://turn_inf.svg` | 18 | `0x4c9a35` |

⚠️ `res://turn_30s.svg` 与 `res://turn_inf.svg` 在 `.rodata` 里**和邻居首尾相接**
（`0x1c3236`、`0x1c328c`），`strings` 会粘成一条；只有按长度立即数切才拿到 18 字节。
同样，`0x962720`（`OnlyMain`）与 `0x962750`（`Timer30s`）在 `.data.rel.ro` 里也是"夹"在
别的结构中间的，判据是槽 `+8` 的长度字段。

#### 16.3.2 名字表（`.data.rel.ro` `0x9626f0`…`0x9627a0`，12 项）

**这是"判别值 → 线上名字"的表**：12 个 `(ptr,len)` 连续排列，表尾紧接
`src/graphwar_name_manager.rs` 的 Location（`0x9627b0`）。**逐位**（addend 与 `+8` 互校）：

| 段 | 判别值 | 名字 | 槽 | 字面量 | len |
|---|---|---|---|---|---|
| Function | 0 | `NormalFunction` | `0x9626f0` | `0x1c640f` | 14 |
| | 1 | `DiffEqFunction` | `0x962700` | `0x1c641d` | 14 |
| Axis | 0 | `NoAxis` | `0x962710` | `0x1c642b` | 6 |
| | 1 | `OnlyMain` | `0x962720` | `0x19f3a0` | 8 |
| | 2 | `EveryFive` | `0x962730` | `0x1c6431` | 9 |
| | 3 | `EveryUnit` | `0x962740` | `0x1c643a` | 9 |
| Time | 0 | `Timer30s` | `0x962750` | `0x19f768` | 8 |
| | 1 | `Timer1m` | `0x962760` | `0x1c6443` | 7 |
| | 2 | `Timer2m` | `0x962770` | `0x1c644a` | 7 |
| | 3 | `Timer3m` | `0x962780` | `0x1c6451` | 7 |
| | 4 | `Timer5m` | `0x962790` | `0x1c6458` | 7 |
| | 5 | `TimerInf` | `0x9627a0` | `0x19f1b0` | 8 |

`TurnMode` 的名字在另一处：`0x957d40` `SequentialTurns`(15)、`0x957d50` `SimultaneousTurns`(17)，
表尾紧接 `src/graphwar_color_manager.rs` 的 Location（`0x957d60`）。**逐位**。

⇒ **三处独立数据同序**：图标 id（0..5）、名字表段内下标（0..5）、`AxisMode` 那 4 条
与运行时 `AxisModeInfo` 的 21/21 对应。所以 `src/graphwar_setup_control.rs` 把
"枚举判别值 = 图标 id = 名字表下标" 当**数据表**实现，并把"判别值就是图标 id"这一步标**推断**。

### 16.4 时间档：时长 / 显示 / 循环

| 档 | 判别值 | 线上名 | 时长 | 进对局时显示的标签 | 档位 |
|---|---|---|---|---|---|
| 30 s | 0 | `Timer30s` | 30 s（1800 tick） | `00:29`（**推断**：同一规则的延伸） | 时长**观测**（抓包）/ 标签**推断** |
| 1 m | 1 | `Timer1m` | 60 s（3600） | `00:59`（**推断**） | 同上 |
| 2 m | 2 | `Timer2m` | 120 s（7200） | **`01:59`** | 时长**观测** / 标签**观测**（真帧） |
| 3 m | 3 | `Timer3m` | 180 s（10800） | **`02:59`** | 同上 |
| 5 m | 4 | `Timer5m` | 300 s（18000） | `04:59`（**推断**） | 同上 |
| ∞ | 5 | `TimerInf` | 无截止 | **未知**（没有观测到它显示什么） | 时长**观测** / 标签**未知** |

* **时长**：真实抓包（`docs/42`，已落地在 `src/graphwar_tick_handler.rs`）。
  `TimerInf` 线上把 `end_of_turn_tick` 发成 `0`。
* **显示规则 = 时长 − 1 秒**，`mm:ss` 两位补零：真帧观测到 `02:59`（3 分钟档）、`01:59`（2 分钟档），
  以及过程中的 `00:04`、`00:00` ⇒ 倒计时从 `时长-1` 走到 `00:00`。
  ⚠️ 30 s / 5 m 两档没有逐帧观测，标**推断**；无限档标**未知**（代码里返回 `None`，**不**编 `inf`）。
* **点击循环**：`docs/16` §2.1.5 的原话是"点击循环"。循环顺序取判别值序
  （依据：图标 id 序 = 名字表序），这一步**推断**；缺"从 5 档再点一次回到 30 s"的观测。

**交叉验证（本轮最有用的一条）**：`docs/16` §2.1.10 的按键实验说
"按 1 次 `TurnTimeButton` ⇒ `01:59`（2 分钟档）、按 2 次 ⇒ `02:59`（3 分钟档）"
⇒ 房间初值必须是 `Timer1m`（判别值 1）。这条与"新建房间首个 `GameInfo` 的
`time_mode="Timer1m"`"（`docs/09-network.md`）**互相独立**，两条都对得上
⇒ `ROOM_DEFAULT_OPTIONS.time = Timer1m` 判**观测**。

### 16.5 初值：新建房间（观测）vs 战役关（逐位）

| 格 | 新建房间（`LanLobby/CreateButton` → `GameSetup`） | 战役第 n 关（`JoinLevelPopUp`） |
|---|---|---|
| Axis | `EveryUnit`(3) | `LEVELS[n].modes.axis`（21 关里 3 出现 10 次、2/1/0 各若干） |
| Function | `NormalFunction`(0) | 0（关 0–15）/ 1（关 16–20，`DiffEqFunction`） |
| Turn | `SequentialTurns`(0) | 0，只有关 11、14 是 1（`SimultaneousTurns`） |
| Time | `Timer1m`(1) | **21/21 都是 5 = `TimerInf`** |

* 新建房间那一列：**观测**（`docs/09-network.md` 新建房间的首个 `GameInfo`）+ 16.4 的按键算术交叉验证。
* 战役那一列：**逐位**（`LEVELS[i].modes` 的四字节来自 `mov dword [rsp+0x58], <imm32>`）。
* **本轮升级**：`docs/10` §7 第 6 条原为**推断**（"5 = `TimerInf` 缺直接证据"）。
  名字表第 `6+5 = 11` 项就是 `"TimerInf"`（`0x9627a0`，**逐位**），
  与运行时 `TimeModeInfo` 21/21 = `TimerInf` 同向 ⇒ **该条升为逐位**。
  ⚠️ `src/graphwar_level_manager.rs` 的注释仍写"推断"（该文件不在本轮可改范围），
  但 `src/graphwar_setup_control.rs::TimeMode::from_level_byte` 已按逐位实现并有测试
  断言 21/21 都是 `TimerInf`。

### 16.6 玩家条目：5 个槽 / 4 个按钮 / 士兵数来自关卡数据

| 项 | 值 | 档位 |
|---|---|---|
| 每行最多几个士兵 | **5** | 观测（`docs/16` §2.1.5 的 `SoldierIconContainer/MarginContainer…5`；空槽画 `res://empty_soldier.svg`） |
| 槽里画什么 | `SkinIcon`/`FaceIcon`/`HatIcon`/`EmptyIcon` 四层 | 观测（`0x4c2ef0` 的 `get_node` 实参） |
| 加/减士兵 | `AddSoldierButton`/`RemoveSoldierButton`，**饱和在 5 / 0** | 观测（按钮存在）+ **推断**（饱和点由槽数推出） |
| 换队 | `ChangeTeamButton`，两队容器 `Team1Container`/`Team2Container` | 观测（容器名逐位）；换到对面 **推断** |
| 踢人 | `RemovePlayerButton` | 观测（按钮存在） |
| 难度档 | 0..=5（`AddBotPopUp` 六个按钮） | 观测（`docs/16` §2.1.6） |
| 战役局士兵数 | `SETUPS[n].soldiers` | **逐位**（`0x476320(mgr, player, N)` 的 `edx` 立即数） |
| LAN 局新玩家初始士兵数 | **未知** | 缺观测。`docs/143` 附 1 的教训：**别把 1 当默认值** |

⚠️ **`GameSetupPlayerEntry` 这个名字是任务书里的叫法，二进制里不存在**：
`GameSetupPlayerEntry` / `PlayerEntry` / `SetupPlayer` 在 `.so` 里 `strings` 全库 **0 命中**。
所以代码里的 `PlayerEntry` 只是"这一行可变状态"的建模，**不是**原版结构体名（已在代码注释里标明）。

### 16.7 Start / Cancel 的屏切换

| 动作 | 去哪 | 档位 / 判据 |
|---|---|---|
| `GameSetup` 的 ` Start ` | `PlayScreen` | **观测**（`Start` → `PlayScreen.visible=1`，`docs/16` §2.1.5） |
| ` Start ` 但**没有对手** | 什么都不做，**也不提示** | **观测**（`docs/16` §2.1.5 + `archive/22-live-game-harness.md` §5.1）。判据"两队都非空"是**推断**（缺每队一人的边界与 3 人 2:1 的观测） |
| `GameSetup` 返回键 | `LanLobby` | **推断**（进入路径唯一观测是 `LanLobby/CreateButton` → `GameSetup`；缺"按下返回键"的观测） |
| `JoinLevelPopUp` ` Start ` | `PlayScreen` | **推断**（`docs/16` §2.1.3 明写未按下验证） |
| `JoinLevelPopUp` ` Cancel ` | `Campaign` | **推断**（这一屏从 `Campaign/<level_n>` 打开是观测；命令总线有 `exit_campaign` 键是逐位） |

⚠️ `docs/16` §14.1 第 15 条（我们自己的客户端"无对手时给一句提示"）与这里的
`SilentNoOp` 冲突：**原版是纯静默**，提示是**自定**行为。

### 16.8 落码清单（`src/graphwar_setup_control.rs`）

| 项 | 内容 | 档位 |
|---|---|---|
| `MODULE_FUNCS[37]` | 37 个锚函数入口（= `fixtures/module_funcs.tsv`） | **逐位** |
| `LOCATION_ANCHOR_COUNT` / `ATTRIBUTED_FUNCS_AFTER_FLATTENING` | 70 / 21 | **逐位** / **观测** |
| `FN_*` 常量 7 个 + `FN_EVENT_CALLBACKS` | 主干函数的地址 + 判据写进注释 | **观测** |
| `AXIS_ICONS` / `FUNCTION_MODE_ICONS` / `TURN_MODE_ICONS` / `TIME_MODE_ICONS` | 14 条图标路径（含长度） | **逐位** |
| `MODE_NAME_TABLE[12]` / `TURN_MODE_NAMES[2]` | 判别值 → 线上名字 | **逐位** |
| `TimeMode`（6 档） | 判别值 / 图标 / 名字 / 时长 / 起始标签 / 循环 | 逐位 + 观测（时长、标签）+ 推断（循环顺序） |
| `AxisMode`/`FunctionMode`/`TurnMode` 的 `ALL`/`next`/`prev`/`icon_path`/`name` | 补在**本文件**（`level_manager` 的类型不动） | 同上 |
| `SetupOptions` | 四格状态 + `room_default()` + `from_level(n)` + `icons()`/`names()`/`timer_label()` | 观测 + 逐位 |
| `PlayerEntry` / `Team` | 5 槽 / 加兵 / 减兵 / 换队 / 难度档 | 观测 + 推断（饱和点、换队方向） |
| `campaign_soldier_count` / `campaign_turn_limit` | 关卡数据直读（修 `docs/143` 附 1 那个"默认 1"的错） | **逐位** |
| `start_action` / `can_start` / `exit_action` / `join_level_start` / `join_level_cancel` | 屏切换 | 观测 + 推断 |
| **未做** | 玩家列表重建（`0x4d3180`，15 936 B）、行构件的节点装配（`0x4c1e40`/`0x4c2140`/`0x4c2ef0`/`0x4c4c20` 的 gdext 调用序列）、事件回呼（`0x4c27f0`/`0x4c44b0`/`0x4c4850`）、24 个 `impl` 薄壳 | 见 16.11 |

### 16.9 就地更正与跨模块结论

1. **`docs/10` §7 第 6 条（`byte3 = 5` 的含义）由推断升为逐位**：名字表 `0x9627a0` = `"TimerInf"`。
2. **`tools/class_probe.py` 的 `funcs:` 列偏移 `0x1000`**（见 16.1.1）。本模块的 37 个函数
   一律以 `fixtures/module_funcs.tsv` 为准；`class_probe` 的 `literals` 列不受影响。
3. **`docs/16` §15.6 第 5 条说 `0x3b0830` 去 `PlayerScreen` 下取
   `LevelTitleLabel`/`AxisModeButton`/…/`TimeModeButton` 并 `set_button_icon`** ——
   这条**归属可疑**：那 5 个节点名只在 `JoinLevelPopUp` 的 `.tscn` 里有
   （`docs/16` §2.1.3），`PlayerScreen` 那一屏的节点名是 `PlayerNameLineEdit`/`PlayerShowcase`/…（§2.1.14）。
   另：§15.6 引的 `0x1bdb86`（长 15）**不是节点名**，是方法名 `set_button_icon`（逐字节核对过）。
   ⇒ **推断**：那次 `set_button_icon` 刷的是 `JoinLevelPopUp` 的四格图标（与本文 16.3 的 id 表是同一套）。
   缺：`get_node` 那个 `NodePath` 的父节点实参。
4. **`GameSetup` 的四格与 `JoinLevelPopUp` 的四格是同一套 id/名字表**：
   两屏的按钮名只差第 4 个（`TurnTimeButton` vs `TimeModeButton`），图标表只有一套（14 条）。
   ⇒ 推断（缺两屏各自的 set 指令）。§15.6 第 5 条若按 3 修正，这条就变成观测。

### 16.10 复现（需要仓库根的原版 `.so` + `analysis/*.pkl`）

```bash
# 0) 地址口径自检：.rodata vaddr == 文件偏移，.text 差 0x1000
readelf -SW ../libgraphwarrust.so | grep -E '\.(rodata|text) '

# 1) 70 个 Location → 37 个函数：bisect 虚地址（不要过 off2va）
#    见 16.1.1 的三步；产物应与 fixtures/module_funcs.tsv 的 37 行逐条相同
../.venv/bin/python - <<'PY'
import bisect, pickle, struct, sys
sys.path.insert(0, '../analysis')
from elf import Elf
E = Elf('../libgraphwarrust.so'); d = E.data
SECS = [(s['addr'], s['offset'], s['size']) for s in E.sections if s.get('addr') and s.get('offset')]
def rd(va, n):
    for a, o, sz in SECS:
        if a <= va < a + sz: return d[o + (va - a): o + (va - a) + n]
rel   = pickle.load(open('../analysis/relocs.pkl', 'rb'))
xrefs = pickle.load(open('../analysis/xrefs.pkl', 'rb'))
starts = sorted(pickle.load(open('../analysis/funcstarts_ghidra_va.pkl', 'rb')))
NAME = b'src/graphwar_setup_control.rs'
# .rodata 的 vaddr == 文件偏移（readelf 自检），所以直接按偏移找字面量
ro = next(s for s in E.sections if s['sname'] == '.rodata')
blob = d[ro['offset']:ro['offset'] + ro['size']]
addr = ro['addr'] + blob.index(NAME)
print('literal @0x%x' % addr)
funcs = set()
for slot, ents in rel.items():
    if any(t == 8 and ad == addr for t, ad in ents):
        if struct.unpack('<Q', rd(slot + 8, 8))[0] != len(NAME):   # 长度自校验
            continue
        for insn_va, kind, mn, ops in xrefs.get(slot, ()):
            i = bisect.bisect_right(starts, insn_va) - 1
            if i >= 0: funcs.add(starts[i])
print('%d functions' % len(funcs))
print(' '.join('0x%x' % f for f in sorted(funcs)))
PY

# 2) 图标 id 表：capstone 扫 0x4c9190..0x4cf2c0 的 (lea rdi, mov esi, call 0x4b1c80,
#    然后 call 0x43f7c0 前的 mov/xor edx) —— 45 条，其中 14 条是四格（本文 16.3.1）

# 3) 名字表：.data.rel.ro 0x9626f0..0x9627b0 逐 0x10 取 addend + 长度（本文 16.3.2）

# 4) 代码侧验收（回归保护，不是复原证据）
cargo test --offline --test graphwar_setup_control
```

### 16.11 本节没解出来的（照实写）

| 缺口 | 缺什么证据 |
|---|---|
| 4 个模式按钮点下去的信号/命令 | `.tscn` 里 `AxisModeButton`/`FunctionModeButton`/`TurnModeButton`/`TurnTimeButton` 的 `input_text`；`0x3b0830` 131 KB 体里的对应分支（已知 12 个键，`docs/16` §15.6） |
| `0x4c2b90` 到底按什么刷图标 | 它体内"哪个枚举 → 哪个 id"的指令级证据（现在只有形状 + id 表两条同向） |
| 6 个函数指针槽方法（`0x4b88d0`…）是谁 | `0x9bb670`/`0x9ba278…` 这几张 vtable 的槽序 ↔ gdext 版本 `Virtual` 方法的对齐 |
| 24 个 `impl` 薄壳的语义 | 同上；另外它们的 `Location` 行号（263/277/284/270…）能反推源文件结构，但没有方法名 |
| 3 个事件回呼（`0x4c27f0`/`0x4c44b0`/`0x4c4850`）处理哪个事件 | 它们体内只引 `GraphwarRootNode` 类型名与 Display panic；缺事件名字面量 |
| `TimerInf` 时计时器显示什么 | 真机进无限档对局的一帧 |
| LAN 局新玩家初始士兵数 | 真机"新玩家进房"后的 `SoldierIconContainer` 截图 |
| 玩家列表重建（`0x4d3180`）的执行序 | 它 15 936 B、211 个直接调用；要先把 `Team1/Team2` 两条分支的节点装配逐条对完 |
| `user://local_ip.config` 里那个 `1` | `0x4d3180` 读它之后的消费者（`docs/10` §7 第 11 条） |
| 名单排序 / 玩家表是否 `ScrollContainer` | 场景层（`.tscn`）证据，不在 `.so` 里 |

---

## 17. `graphwar_game_client.rs` 规格（本轮新增：36 个可归属函数的分类 + 两条命令链）

> **本节解决什么**：`graphwar_game_client.rs` 是全库**归属函数最多**的模块
> （`docs/coverage-matrix.tsv` 的 36 条），但它此前**一条规格都没有**——
> `docs/02` §17 只写了「只有 `docs/archive` 的调用形态观测」，`src/` 里是占位骨架。
> 本节给出：36 条**怎么数出来的**、它们**分成哪 8 类**、其中被解到「能照着写」的三条链
> （命令入口 / 8 种请求事件 / `add_bot_N`），以及**没解出来的诚实清单**。
>
> **地址口径**：一律 **ELF vaddr**；Ghidra/REA 地址 = 本地址 + `0x100000`（只加一次）。
> 本节每个「函数入口」都是 `analysis/funcstarts_ghidra_va.pkl` 的边界，
> 关键几条另外用 `objdump` 逐指令核过（判据里的指令地址就是核过的那些）。
> 落码：`src/graphwar_game_client.rs`（纯逻辑层）+ `tests/graphwar_game_client.rs`。

### 17.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 可归属函数 | **36**（`tools/coverage_matrix.py` 口径），其中 **19** 条同时引用别的模块的 Location（`contested`），**68** 条函数体内引用到本模块的 Location | 观测（脚本可复现） |
| 分类 | **8 类**：请求事件构造 16、连接/后端 5、状态查询 4、对局内动作 3、setup 回调 3、回放/远端 3、命令入口 1、事件装配 1 | 观测（类别名是推断） |
| 模块干什么 | 客户端侧**把动作变成 `Event` 投进发送队列** + **把 14 个 manager 与 3 个事件名接起来** | 推断（依据见 §17.4–§17.7） |
| 命令入口 `0x514a10` | 只认两条键：`start_game`（投 `Event` #31）、`fire`（转 `0x516510`）；其余立即返回 | **观测**（立即数逐条量到） |
| 8 种请求事件 | 判别值 **11/12/16/17/18/19/20/21**，每种**两份实例化**（共 16 个函数），载荷是一个 i32 | **观测**（立即数 + 槽位相邻） |
| `add_bot_0..5` | 六条键 → `0x516970` 收到 **3/10/25/100/250/1000** | **观测**（六个 `mov $N,%esi`） |
| `0x517690` | 订阅 **3** 个事件名 + 装配 **14** 个 manager | **观测**（3 条 `lea`+长度立即数 + 14 个 `call`） |
| 屏名 / 命令总线 12 条键 | **不在本模块**（在 `graphwar_root_node.rs`，§15） | 观测（否定） |

### 17.2 36 这个数怎么来的（可复现）

口径与 `tools/coverage_matrix.py` 完全一致：`core::panic::Location` 的
`(file, line, col)` 从 `.rela.dyn` 的 `R_X86_64_RELATIVE`（addend = 文件名字面量）
还原 → capstone 扫 `.text` 找引用 → 落到 **Ghidra 函数边界** →
一个函数引用多模块时按「锚点数最多、并列取字典序」压平。

复算结果：**本模块 36 条可归属 / 19 条 contested / 68 条函数体内引用到本模块**。
`python3 tools/coverage_matrix.py` 打出的 `orig_funcs` 就是这 36。

⚠️ **和旧数字的差别（就地说明，不改旧文）**：

* `fixtures/module_funcs.tsv` 里本模块有 **68** 行 —— 那是「panic 串启发式」的粗表，
  既不是 36 也不是「模块规模」，而且**不能**用来判函数身份。
* `docs/02-module-map.md` §8 的表把本模块记成 **68 个归属函数 / 311 个引用点**，
  那是**同一套 `module_funcs.tsv` 口径**；§17 又写 **36/59**。
  ⇒ 同一份文档里两个数来自两套口径，**36 是这套脚本的口径**，本节一律用 36。

### 17.3 分类：8 类（每类一句话 + 证据）

| # | 类 | 个数 | 一句话 | 证据（地址 / 调用者 / 字符串） |
|---|---|---|---|---|
| 1 | **请求事件构造** | **16** | 把 `{tag=0x8000…\|判别值, +0x8=i32}` 这条 0x48 字节的 `Event` push 进 `[[self]+0x1f8]` 的 `Vec`（`+0x18`） | 判别值立即数 `0x4d8a4b` 等 16 处；`call *0x9bac80`（`0x3d3530` = `Vec::push`）；槽位 `0x95eff0…0x95f330` 成对；调用者 `graphwar_setup_control.rs` 的 `0x4c4c20`/`0x4cf670`，其体内有 `ChangeTeamButton`/`RemovePlayerButton`/`AddSoldierButton`/`RemoveSoldierButton` |
| 2 | **连接与后端** | 5 | `0x515590`/`0x5175b0` 构造 `Event` **#22 `game_name_request_event`**；`0x515590`/`0x5159a0` 直接 `call` `graphwar_backend.rs`；`0x516370`/`0x518320` 直接 `call` `graphwar_client_connection_handler.rs` | `0x5157d3` / `0x51763e` 的 `movabs $0x8000000000000016`（判别值 22）；直接 `call` 目标：`0x514d80`(`graphwar_backend.rs`，两处 `0x5156eb`/`0x515aa5`)、`0x4592d0` 与 `0x45a340`(`graphwar_client_connection_handler.rs`，`0x5163c7`/`0x518377`) |
| 3 | **状态查询** | 4 | 一律「取 `+0x40` 句柄 → `incq 0x10` → 调内层一次 → `decq`」，内层是 `0x46aa50`/`0x46aea0`/`0x46b180` | `0x516450`/`0x5164b0`/`0x518240`/`0x518400` 的开头 8 条指令；`0x518240` 的槽被 `graphwar_replay_player` `0x3d61a0` 读走 |
| 4 | **对局内动作** | 3 | `0x516510`（`fire` 的落地：调 `turn_manager` 一族 `0x46b740`/`0x46c430`/`0x46b460`/`0x463340`，再 push 一条 `Event`）；`0x516ad0`（收到一段字节后投给客户端）；`0x516fd0` **语义未定，但归属已定 = 本模块**（`src/graphwar_game_client.rs`，6 个 Location 锚，`docs/151` §2.2 附带）| `0x514acd` 调 `0x516510`；`0x3a559c`（root_node `0x3a54e0`：`memcpy` 进 `+0xf8` 缓冲后转给 `0x516ad0`） |
| 5 | **setup 回调** | 3 | `0x516970` = `add_bot_N` 的取值器（六个立即数）；`0x5172d0`/`0x517490` 的槽只被 `graphwar_setup_control` 读 | 六个 `mov $N,%esi`（§17.6）；槽 `0x9bc128`/`0x9bc160` 的使用者 `0x4c44b0`/`0x4d1e00`/`0x4d88b0` |
| 6 | **回放 / 远端** | 3 | `0x3d6080`/`0x3d7380`/`0x3d7630` 体内**同时**引用本模块与 `graphwar_replay_player.rs` 的 Location；`0x3d7380` 还直接 `call` `graphwar_remote_event_handler.rs` 两次 | 归属表 `contested`；`0x3d7380` 的 call 目标 |
| 7 | **命令入口** | 1 | `0x514a10`：根节点命令总线的**兜底分支**，只认 `start_game`/`fire` | §17.4 |
| 8 | **事件装配** | 1 | `0x517690`：3 个事件名订阅 + 14 个 manager 逐个装配 | §17.7 |

分类的可执行版本在 `src/graphwar_game_client.rs` 的 `ORIG_FUNCS`（36 条，带
`vaddr`/`size`/`anchors`/`also_in`），测试断言 8 类之和 = 36、
类名与条数与上表一致。

### 17.4 `0x514a10`：命令入口（**观测**，逐条立即数）

签名 `fn(&self, name: &str)`（`rdx` = 长度）。先比长度、再比字节：

```text
514a17  cmp $0xa,%rdx ; je 514a33          ; len == 10
514a33  movabs $0x61675f7472617473,%rax    ; "start_ga"
514a3d  xor (%rsi),%rax
514a40  movzwl 0x8(%rsi),%ecx
514a44  xor $0x656d,%rcx                   ; "me"   ⇒ "start_game"
514a4e  jne 514a2b                         ; 不中 → 直接返回
514a1d  cmp $0x4,%rdx ; jne 514a2b         ; len == 4
514a23  cmpl $0x65726966,(%rsi)            ; "fire"
514a29  je 514a96
```

两个命中分支：

| 键 | 指令 | 做什么 |
|---|---|---|
| `start_game` | `514a50` 取 `[self+0x1e0]`；空则返回。`514a73` 组 `0x800000000000001f`；`514a84` `call *0x9bac80`（`0x3d3530`） | 把 `Event` #31 `game_start_request_event` push 进该对象的 `Vec`（`r14+0x18`） |
| `fire` | `514a96` `lea 0xe0(%rdi),%rsi`；`514aa6` `call *0x9ba8f0`（`0x91e260` = `Clone::clone`）；`514acd` `call *0x9bc450`（**`0x516510`**），`rdi=&[self+0x1e0]` | 克隆 `[self+0xe0]` 后交给 `0x516510`（语义未解，§17.9） |

**谁调它**（槽 `0x9ba890` 的 5 个引用点，全部是 `call *0x9ba890`）：
`0x3b2266`（`graphwar_root_node` 命令总线 `0x3b0830` 的**兜底分支**，见下）、
`0x3a55f7`、`0x3a5637`、`0x3b6e1e`、`0x3b703e`（四个 `(self,name,len)` 蹦床）。

兜底分支的形状（**观测**，这一段把「命令总线 → 本模块」的接缝钉死了）：

```text
3b2242  mov 0x1668(%rbx),%rbx        ; root 的控制器单元（docs/16 §15.3 的 +0x1668）
3b2249  cmpq $0x0,0x10(%rbx) ; jne … ; 借用标记
3b2254  movq $-1,0x10(%rbx)
3b225c  lea 0x18(%rbx),%rdi          ; 载荷
3b2260  mov %r12,%rsi                ; &name
3b2263  mov %r15,%rdx                ; len
3b2266  call *0x9ba890               ; = 0x514a10
```

⇒ **`docs/16` §15.3 里记成「play 侧控制器」的 `[+0x1668]`，它被调的方法落在
`graphwar_game_client.rs`**（`0x514a10`、`0x515590`、`0x5159a0`、`0x516970`、
`0x516ad0` 都是从这个偏移取出来的）。字段↔模块的对应关系据此收窄一条，**但**
`[+0x1668]` 的确切 Rust 类型仍未证（缺：`upcast_ref` 的目标类名，与 §15.9 同一个缺口）。

### 17.5 8 种请求事件 × 2 份实例化 = 16 个函数（**观测**）

16 个 0xb0–0x140 字节的函数，每个只做一件事。以 `0x4d8a00` 为例（其余同形；
唯一例外是 `0x4d96e0`，它多一次对 `graphwar_setup_control.rs` 的 `0x4d1f10` 调用，语义未定）：

```text
4d8a07  mov (%rdi),%r14          ; self.0 = 绑定单元
4d8a0a  mov 0x8(%rdi),%eax       ; self.1 = i32（请求参数）
4d8a28  mov 0x1f8(%r14),%rbx     ; 内层单元
4d8a4b  movabs $0x8000000000000011,%rax     ; ⇒ 判别值 0x11 = 17
4d8a55  mov %rax,0x10(%rsp)      ; 记录 +0x00 = tag word
4d8a47  mov %eax,0x18(%rsp)      ; 记录 +0x08 = i32
4d8a5f  call *0x9bac80           ; = 0x3d3530 = Vec::push（记录 0x48 字节）
```

| 判别值 | 事件（`docs/07` §7.2） | 实例化 A | 实例化 B | 共用槽 | 锚行 |
|---|---|---|---|---|---|
| 11 | `change_team_request_event` | `0x4c5b50` | `0x4d8d30` | `0x95eff0`/`0x95eff8` | 190 |
| 12 | `remove_player_request_event` | `0x4c5d60` | `0x4d9370` | `0x95f030`/`0x95f038` | 194 |
| 16 | `add_soldier_request_event` | `0x4c5c00` | `0x4d9270` | `0x95f070`/`0x95f078` | 198 |
| 17 | `remove_soldier_request_event` | `0x4c5cb0` | `0x4d8a00` | `0x95f0b0`/`0x95f0b8` | 202 |
| 18 | `axis_mode_change_request_event` | `0x4d1e60` | `0x4d95f0` | `0x95f2b0`/`0x95f2b8` | 206 |
| 19 | `function_mode_change_request_event` | `0x4d2550` | `0x4d96e0` | `0x95f2d8`/`0x95f2e0` | 210 |
| 20 | `turn_mode_change_request_event` | `0x4d1d50` | `0x4d8ff0` | `0x95f300`/`0x95f308` | 214 |
| 21 | `time_mode_change_request_event` | `0x4d1ca0` | `0x4d9500` | `0x95f328`/`0x95f330` | 218 |

四条独立证据：

1. **判别值**是 `movabs $0x80000000000000NN` 的指令立即数，与 `docs/07` §7.2 用
   `0x3d38f0` 的相等测试解出的名字表**逐条相等**（`src/events.rs` 的
   `Event::*ChangeRequest`），两条来源完全独立。
2. **两份实例化共用同一个 panic 锚行**（同一行、列 26）⇒ 同一源函数的两个实例化，
   **不是**两个源函数；8 行 190→218 步长 4 = 源文件里的书写顺序。
3. **槽位相邻**（8 字节步长）⇒ 是「同一张表里的两个方法」，不是两个独立函数指针。
4. **两份的差别只在收尾**：B 多一次 `decq (%rcx)`（`0x4d8a78`）与一次 `0x525f60`/`0x526d80`
   调用 ⇒ **推断**：接收者所有权不同（`&Self` vs `Self`）。缺的证据：两份各自
   调用点的 Rust 签名。

**谁在用它们**（观测）：A 组的 8 张表被 `0x4c4c20`（`graphwar_setup_control.rs`）引用，
B 组的 8 张被 `0x4cf670`（同模块）引用；`0x4c4c20` 体内逐条 `lea` 了
`GraphwarRootNode`(`0x19e490`)、`ChangeTeamButton`(`0x19e030`)、
`RemovePlayerButton`(`0x1c2de5`)、`AddSoldierButton`(`0x19e740`)、
`RemoveSoldierButton`(`0x1c2df7`) ⇒ **推断**：这 8 条请求就是 GameSetup/LanLobby
那排按钮按下时发出去的（缺的证据：闭包经 `call_deferred`/`connect`，不在 `call rel32` 里）。

⚠️ 8 个判别值**不含** 13/14/15（`player_info`/`entity_removed`/`soldier_info`）——
那三个是**广播（info）**不是**请求（request）**，与「这些都叫 `*_request_event`」一致。

### 17.6 `add_bot_0..add_bot_5`：命令总线转给本模块的 6 条键（**观测**）

`graphwar_root_node.rs` 的命令总线 `0x3b0830` 里有 6 条键共用一个模板：
`movabs $0x5f746f625f646461`（`"add_bot_"`）+ 第 9 字节与 `'0'..'5'` 异或比较
（`0x3b1935`-`0x3b19d2`），命中后跳到各自的块，块内形状完全相同：

```text
mov 0x1668(%rbx),%r15          ; 同一个控制器单元
cmpq $0x0,0x1f8(%r15) ; je …   ; 内层为空则跳过
lea 0x1f8(%r15),%rdi
mov $N,%esi                    ; ← 六个不同的立即数
call *0x9baaa0                 ; = 0x516970
```

| 键 | N | `mov $N,%esi` | `call` | 键判据 |
|---|---|---|---|---|
| `add_bot_0` | **3** | `0x3b31b6` | `0x3b31bb` | `0x3b194c`(`xor $0x30`) → `0x3b1953` |
| `add_bot_1` | **10** | `0x3b3674` | `0x3b3679` | `0x3b1966`(`xor $0x31`) → `0x3b196d` |
| `add_bot_2` | **25** | `0x3b3975` | `0x3b397a` | `0x3b1980`(`xor $0x32`) → `0x3b1987` |
| `add_bot_3` | **100** | `0x3b3eb4` | `0x3b3eb9` | `0x3b199a`(`xor $0x33`) → `0x3b19a1` |
| `add_bot_4` | **250** | `0x3b40d4` | `0x3b40d9` | `0x3b19b4`(`xor $0x34`) → `0x3b19bb` |
| `add_bot_5` | **1000** | `0x3b41ec` | `0x3b41f1` | `0x3b19cb`(`xor $0x35`) → `0x3b19d2` |

六个值单调递增 ⇒ **推断**：数字是**该档 bot 的强度/预算**，不是 bot 序号。
缺的证据：`0x516970` 拿这个数做了什么（它转给 `0x46b180`，后者是一次按名查表，
键字面量在 `.rodata` `0x19e1d0`，未解）。

⚠️ 顺带解出的**命令总线新键**（补 `docs/16` §15.6 的 12 条，判据同样是
`movabs`+`xor` 立即数）：`exit_play`(`0x3b1914`→`0x3b2cc9`)、
`add_bot_0..5`（上表）、`save_clip`(`0x3b19d8`→`0x3b19f9`)。
**仍未穷举**（§17.9）。

### 17.7 `0x517690`：事件装配（**观测**）：3 个名字 + 14 个 manager

0xbb0 字节。它对 3 个事件名各做一次「分配闭包环境 → 订阅」：

```text
5179ec  call *0x9ba628            ; __rust_alloc（环境）
5179fc  call *0x9ba630            ; alloc(8,8)
5179b8  mov %rbp,(%rax)           ; 捕获态
5179bb  lea 0x1c64c2,%rsi         ; "connected_to_server_event"
5179cc  mov $0x19,%edx            ; len = 25
5179c2  lea 0x962ba8,%r8          ; 回调
5179d4  call *0x9bac88            ; = 0x3d38f0
```

| 名字 | `.rodata` | len | `lea` / `mov $len` | 判别值 |
|---|---|---|---|---|
| `connected_to_server_event` | `0x1c64c2` | 25 | `0x5179bb` / `0x5179cc` | 7 |
| `player_info_event` | `0x1c6558` | 17 | `0x517a0e` / `0x517a1f` | 13 |
| `entity_removed_event` | `0x1c646d` | 20 | `0x517a5e` / `0x517a6f` | 14 |

⇒ 三个名字经 `0x3d38f0` 变成判别值 7/13/14，与 `docs/07` §7.2 第 7/13/14 行一致。
**`0x3d38f0` 的第一类调用者是「订阅」**：它先按 `len-10` 查 25 项跳表
（`0x3d3909`-`0x3d3928`，跳表 `0x1be9c8`），再在 `HashMap<u64, _>`（entry 步长 `0x38`，
公共尾 `0x3d4c5c`）里插入 —— 也就是 `docs/07` §7.3.2 逐位钉过的那张表。
〔观测；「第一类调用者」= 本模块这 3 处 + 别处，别处未统计〕

同一函数里还**逐个装配了 14 个 manager**（每处一次直接 `call`）：
`graphwar_client_connection_handler`(`0x4599f0`)、`player`(`0x455410`)、
`soldier`(`0x455760`)、`plane_pos`(`0x3c6d30`)、`target`(`0x465910`)、
`team`(`0x3c1fc0`)，以及 life / obstacle / turn / graphics / entity_effect /
computer_player / color / rank 各 1 处（模块名来自归属表，具体 `call` 地址未逐条定位）。
⇒ **推断**：这是客户端的「一次性装配」入口（订阅 3 个事件 + 把 14 个 manager 挂上）。
缺的证据：`0x469xxx`–`0x46bxxx` 那族胶水（取句柄，每个 8-16 条指令）没有锚，不敢起名。

### 17.8 委派入口表：外部怎么进本模块（**观测**）

`call rel32` 与 `.rela.dyn` 指针槽的引用点合起来给出下面这张表（完整版在
`src/graphwar_game_client.rs` 的 `ENTRY_POINTS`，测试断言每条入口都在 36 条清单里、
且调用者不在被调函数体内）：

| 目标 | 调用者 | 是什么 |
|---|---|---|
| `0x514a10` | `0x3b2266` + 4 个蹦床 | 命令总线兜底分支（§17.4） |
| `0x515590` | `0x3b2b84`、`0x3b363a` | 总线里 `JoinLevelPopUp` 那条路（先 `0x5148a0` 收串再调本函数） |
| `0x5159a0` | `0x3b3333`、`0x4f923c` | 总线 + `graphwar_lan_vbox` |
| `0x516970` | 六个（§17.6） | `add_bot_0..5` |
| `0x516ad0` | `0x3a559c`（root `0x3a54e0`）、`0x3b6f9b` | 字节到达：`memcpy` 进 `+0xf8` 缓冲后转发 |
| `0x516450` | `0x3b1c93` | 总线 `save_clip` 附近 |
| `0x5164b0` | `0x3a707a`（在 `0x3a5760` 内）、`0x3b3f6c` | 帧状态机 |
| `0x516370` | 槽被 `0x3a5760`/`0x3b7ac0`/`0x5147f0`/`0x525f60` | 帧状态机 + 本模块 |
| `0x517690` | 槽被 `graphwar_backend` `0x514f20` + 本模块 `0x515590`/`0x5159a0` | 装配（§17.7） |
| `0x518240` | 槽被 `graphwar_replay_player` `0x3d61a0` + 本模块 `0x518400` | 状态查询 |
| `0x518320`/`0x518400`/`0x516fd0` | 槽（见 `ENTRY_POINTS`） | 状态查询 / `0x516fd0` 语义未定（归属 = 本模块，6 个 Location 锚）|

**否定结论（省一类死路）**：本模块 36 个函数里**没有**任何屏名（15 个）、
任何命令总线的 `input_text` 键（12 条）、任何 `set_visible`/`get_node` 字面量。
⇒ 切屏与命令总线**不在这里**，在 `graphwar_root_node.rs`（§15）。
本模块只有 `.rodata` 字面量 3 条（§17.7 的三个事件名）+ 若干 panic 串。

### 17.9 没解出来的（诚实清单）

| 缺口 | 缺什么证据 |
|---|---|
| `0x516510`（`fire` 的落地）语义 | 体内调 `turn_manager` 一族（`0x46b740`/`0x46c430`/`0x46b460`/`0x463340`）并 push 一条 `Event`，但判别值走 `lea`+`add` 编码，未定位；`0x516510:0x51682b` 起还有一串 `.data.rel.ro` 引用（疑似格式化串），未解 |
| `0x516ad0`（字节到达）怎么解析 | 只观测到调用者把 `memcpy` 后的 `(ptr,len)` 交给它；报文解析可能在这里，但没读函数体 |
| `0x516fd0` / `0x5172d0` / `0x517490` / `0x516450` / `0x5164b0` / `0x518240` / `0x518400` | 内层 `0x46aa50`/`0x46aea0`/`0x46b180` 未解（它们都做一次按名查表，键字面量 `0x19cdc0`/`0x19d8c0`/`0x19e1d0` 在 `.rodata` 里是**非 ASCII**数据，不是名字；未定它们是散列表还是别的常量表） |
| `0x515590`/`0x5159a0`/`0x5175b0` | 只知道「构造 `game_name_request_event`」与「调 `graphwar_backend.rs`」；`JoinLevelPopUp` 那条路的 `&str` 语义（`[root+0x16f8]`/`[root+0x16fa]`）未定 |
| `0x3d6080`/`0x3d7380`/`0x3d7630` | contested（同时引用本模块与 `graphwar_replay_player.rs`）⇒ 归属本身有歧义 |
| 命令总线的**全部**键 | 已 12（§15.6）+ 8（§17.6：`exit_play`/`add_bot_0..5`/`save_clip`）；`0x3b0830` 是 0x4690 字节、131 KB 反编译，**未穷举** |
| 屏表的插入点 / `[+0x1668]` 的 Rust 类型 | 与 §15.9、§15.10.6 同一缺口 |
| 本模块与 `graphwar_server_connection_handler.rs` / `graphwar_game_server.rs` 的边界 | `0x51xxxx` 一带还有一批无锚函数（`0x5147b0`/`0x5147f0`/`0x5148a0` 等）与 `0x51a570`（`docs/07` §7.3.4 提到）**归属未定**；本轮没有把它们算进 36。**2026-11 复核（`docs/151` §2.2 附带）**：`locs` 逐个投票后 —— `0x51a570`（`0x97` B）= **`graphwar_local_player_manager.rs`**（2 个锚）；`0x516fd0`/`0x518320`/`0x518400`/`0x516450`/`0x5164b0`/`0x518240`/`0x5172d0`/`0x517490` = **`graphwar_game_client.rs`**（各 2–6 个锚）；`0x5147b0`（`0x40` B）/`0x5147f0`（`0x6e` B）/`0x5148a0`（`0x161` B）**零锚**，仍定不了（`docs/151` §3.4）|

### 17.10 进度口径（按 `AGENTS.md` §0 第 2 条）

| 口径 | 数 | 说明 |
|---|---|---|
| 原版可归属函数（本模块） | **36** | `coverage_matrix.py`，可复现 |
| 有**完整真值表**（能照着写） | **17** | 16 个请求事件构造器 + `0x514a10` 的两条键 |
| 只到「它跟谁打交道」 | **9** | `0x516970`（六个立即数）、`0x517690`（3 名字 + 14 manager）、`0x515590`/`0x5175b0`（#22）、`0x516370`/`0x518320`（调 conn_handler）、`0x516ad0`、`0x516510` |
| 只到「调用图一级」 | **10** | §17.9 第 3 行那 7 个 + 3 个 contested |
| `cargo test` 条数 | 见 §17.11 | **回归保护，不是复原证据** |

⚠️ `docs/coverage-matrix.tsv` 本模块那一行**仍然是 `未做`**：那是
`tools/coverage_matrix.py` 的**生成物**（`status` 由脚本里的手写表 `M` 决定），
本轮没有改它的三个允许文件之外的东西。下一轮把它改成 `观测`（并同步
`ours_file`/`ours_funcs`）需要重跑那个脚本。

### 17.11 落码清单

| 原版 | 落在 | 覆盖程度 | 档位 |
|---|---|---|---|
| 36 个函数的清单 | `ORIG_FUNCS` / `orig_fn` / `class_count` / `Class` / `Role` | 36 条地址+大小+锚+contested | 观测 |
| `0x514a10` | `on_command` / `CommandAction` / `CMD_*` / `*_WINDOW*` / `FIRE_IMM32` | **两条键全覆盖**（含长度关） | 观测 |
| `0x4c5b50..0x4d96e0` | `RequestKind` / `RequestEvent` / `request_event` / `REQUEST_CONSTRUCTORS` / `EVENT_RECORD_SIZE` / `EVENT_TAG_BASE` | **8 种 × 2 实例化的判别值与记录形状** | 观测（载荷语义 = i32，观测；参数含义未知） |
| `add_bot_0..5` | `ADD_BOT_KEYS` / `add_bot_value` / `ADD_BOT_PREFIX` | 六条键 → 六个立即数 | 观测（数字含义 = 推断） |
| `0x517690` | `SUBSCRIBED_EVENTS` / `WIRED_MANAGERS` / `FN_EVENT_SUBSCRIBE` | 3 名字 + 14 manager | 观测（装配结构 = 推断） |
| 外部入口 | `ENTRY_POINTS` / `entry_point` | 19 条入口记录 | 观测 |
| 跨模块调用点 | `DIRECT_CALLS_TO_OTHER_MODULES` / `INDIRECT_CALLS_TO_OTHER_MODULES` | 4 条 `call rel32` + 4 条 GOT 槽调用（含 3 处订阅、1 处 `game_state_manager`） | 观测 |

`tests/graphwar_game_client.rs` 的断言都是**回归保护**；每条右侧的真值要么是
指令立即数、要么是 `.rodata` 字节，测试里逐条注明了地址。

---

## 18. `axis_drawer.rs` / `effect_drawer.rs` 规格（本轮新增：坐标轴网格 + 特效状态机）

> **本篇解决什么问题**：这两个模块是**纯绘制**的，判据只有两种——"调了哪些引擎方法"
> 和"传了什么常量"。本节把两者都钉到指令地址；凡是钉不住的，§18.5 明写未知。
>
> **方法名来源**：`fixtures/name_to_addr.tsv`（`panic::Location` 跨架构 join）给出
> `EffectDrawer::{draw, ready, process}` 与 `EffectData::new` / `step_effect`；
> 本轮在此之上**直接用 arm64 2.0.60 的 `.symtab`**（`readelf -sW`）补齐了 x86 侧
> 没有 Location 锚的那几个函数（`step_effect`、两个 `ready` 闭包、`EffectData::new`）。
> 两侧都是 **2.0.60**（arm64 sha256 `8a612e95…`，x86 sha256 `9a538115…`）。

### 18.1 函数清单（x86 虚地址；Ghidra = +`0x100000`）

| 模块 | arm64 符号（`.symtab`，2.0.60） | arm64 vaddr / size | x86 vaddr / size | 档位 |
|---|---|---|---|---|
| `axis_drawer` | `<AxisDrawer as IControl>::draw` | `0x43b400` / 1492 | **`0x4e05b0`** / `0x670` | 观测 |
| `effect_drawer` | `<EffectDrawer as IControl>::draw` | `0x43c578` / 3356 | **`0x4e1520`** / `0x1090` | 观测 |
| `effect_drawer` | `<EffectDrawer as IControl>::ready` | `0x43d294` / 1204 | **`0x4e25b0`** / `0x480` | 观测 |
| `effect_drawer` | `ready::{{closure}}`（`tick_event`） | `0x43d930` / 708 | **`0x4e2a30`** / `0x320` | 观测 |
| `effect_drawer` | `ready::{{closure}}`（`effect_info_event`） | `0x43d748` / 488 | **`0x4e2d50`** / `0x230` | 观测 |
| `effect_drawer` | `<EffectDrawer as IControl>::process` | `0x43dbf4` / 3004 | **`0x4e2f80`** / `0xb50` | 观测 |
| `effect_drawer` | `EffectDrawer::step_effect` | `0x444d2c` / 992 | **`0x4eb450`** / `0x3cc` | 观测 |
| `effect_drawer` | `EffectData::new` | `0x44486c` / 1216 | **未知** | 仅 arm64 名字 |

两处**容易读错的地方**：

1. `fixtures/name_to_addr.tsv` 里 `effect_drawer` 有 **3 行 `ready`**（`0x4e25b0`/
   `0x4e2a30`/`0x4e2d50`）——那不是三个 `ready` 方法，而是 `ready` 本体 +
   它注册的两个闭包（桥表把 `{{closure}}` 后缀剥掉了）。
2. `step_effect`（`0x4eb450`）的跳表分支在 Ghidra 里被切成了 8 个"函数"
   （`0x4eb52e`/`0x4eb559`/`0x4eb57d`/`0x4eb5ef`/`0x4eb65b`/…）。
   **它们都在 `step_effect` 体内**：从 `0x4eb450` 到共同出口 `0x4eb81c`。
   判据：跳表 `0x1c3bec` 的项直接落在这些地址上。

### 18.2 `AxisDrawer::draw`（`0x4e05b0`）画什么

一次 `draw` 只有三种原语，**没有 `draw_string`、没有贴图、没有圆**：

| # | 原语 | 实参 | 指令 |
|---|---|---|---|
| 1 | `draw_set_transform` | `pos = size × 0.5`、`rotation = 0`、`scale = (W/50, −W/50)` | `0x4e0630..0x4e0667`（槽 `0x9bc018`） |
| 2 | `draw_rect` | `rect = (-25,-15,50,30)`、`color = (1,1,1,1)`、`filled = true`、`width = -1`、`aa = false` | `0x4e069f..0x4e06ca`（槽 `0x9bc028`） |
| 3 | `draw_line` × N | 见下 | `0x4e0775` `0x4e0815` `0x4e089f` `0x4e0944` `0x4e09c6` `0x4e0a74` `0x4e0b02` `0x4e0b62` |

`scale` 的两个分量**都除以 50**（`xmm3 = size.x/50`，`xmm4 = −xmm3`）⇒ 一个棋盘单位在
x、y 上等长（正方形格子），y 方向翻过来。这一点值得单独记：原版**不是**按控件高宽
分别拉伸，而是各向同性，所以 50:30 的棋盘只有在 5:3 的控件里才铺满。

`draw_line` 由 `self+0x18` 的 `axis_mode: u8` 控制（三条比较：`cmp al,3` / `cmp al,2` /
`test al,al`）：

| `axis_mode` | 细网格（1 单位，`0.9` 灰，宽 `0.05`） | 粗网格（5 单位，`0.7` 灰，宽 `0.05`） | 主轴（`0.2` 深灰，宽 `0.075`） | 合计 `draw_line` |
|---|---|---|---|---|
| `0` NoAxis | — | — | — | **0** |
| `1` OnlyMain | — | — | x=0、y=0 | **2** |
| `2` EveryFive | — | 左边界 + 竖直 `-20..=25`（10）+ 下边界 + 水平 `-10..=15`（6）= **18** | 2 | **20** |
| `3` EveryUnit | 竖直 `-25..=25`（51）+ 水平 `-15..=15`（31）= **82** | 18 | 2 | **102** |

细节（都会被断言）：

* 细网格**包含** x/y 为 5 的倍数的位置，也**包含** 0——那几条会被后画的粗线、
  轴线覆盖，但原版**确实发了**（没有 `if x % 5 != 0` 这种跳过）。
* 粗网格把**左边界 `x=-25`** 与**下边界 `y=-15`** 单独画一次，循环体从 `-20`/`-10`
  起（`mov $0xffffffe8` / `mov $0xfffffff2` 之后 `lea ebx,[rax+4]`）。上/右边界没有。
* 主轴**先竖后横**（`0x4e0b02` → `0x4e0b62`）。
* 所有 `draw_line` 的 `antialiased` 都是 `false`（每个调用点前 `xor %edx,%edx`）。

### 18.3 `EffectDrawer`：图元、相位、时长

**图元**（`draw` = `0x4e1520`）：`draw_set_transform` ×1 + 每个元素按相位选一种：

| 相位 | 图元 | 半径 | 颜色（r,g,b） | alpha |
|---|---|---|---|---|
| 0 | `draw_circle` | `0.05` | `(0.6, 0.6, 0.1)` | `max(0,(1−t)×0.9)` |
| 1 | `draw_polygon` | — | `(0.6, 0.6, 0.1)` | `max(0,(1−t/0.9)×0.9)` |
| 2 | `draw_circle` | `0.06` | `(0.7, 0.7, 0.0)` | 同上式 |
| 3 | `draw_circle` | `0.06` | `(0.7, 0.7, 0.0)` | 同上式 |
| 4 | `draw_line` | — | `(0.9, 0.9, 0.1)` | 同上式 |
| 5 | `draw_line` | — | `(0.9, 0.9, 0.1)` | 同上式 |
| 6 | `draw_circle` | `0.06` | `(0.1, 0.1, 0.1)` | 固定 `0.7` |

相位表来自 `draw` 里的相对跳表 `0x1c3b8c`（`movsxd rax,[r13+rax*4]; add rax,r13;
jmp rax` @ `0x4e1932`）：**表里只有 7 项落在本函数内**，第 8 项起跳到 `0x4ea6af`
等别处的地址 ⇒ 相位枚举 7 个值。所有圆/线的 `filled = true`、`width = -1`、
`antialiased = false`。

**元素布局**（`EffectData`，stride `0x30` = 48 字节，`lea r15,[rax+rax*2]` 其中
`rax = len<<4` @ `0x4eb471`）：

| 偏移 | 内容 | 依据 |
|---|---|---|
| `+0x00` | 位置 `(f64, f64)` | `movupd xmm0,[rbx]` @ `0x4eb566`；`movsd` @ `0x4e19cc` |
| `+0x10` | 速度 `(f64, f64)` | `movupd xmm1,[rbx+0x10]` @ `0x4eb56a`；撞障碍后整体清零 @ `0x4eb592` |
| `+0x20` | `start_tick: u32` | `mov ecx,[r14+rbp+0x20]` @ `0x4e1950` |
| `+0x24` | `duration_ticks: u32` | `mov eax,[r14+rbp+0x24]` @ `0x4e1955` |
| `+0x28` | 相位 `u8`（0..=6） | `movzx eax,byte [r14+rax+0x28]` @ `0x4e1932` |
| `+0x2c` | **未知 4 字节** | 未见访问 |

**时长与时间单位**（本节最硬的一条新结论）：

| 量 | 值 | 槽 / 指令 |
|---|---|---|
| tick/秒 | `60.0` | 槽 `0x19f918`，`mulsd` @ `0x4eb481` |
| 物理子步 | **`1/600` s**（`0x3f5b4e81b4e81b4f`） | 槽 `0x19ed20`/`0x19ed28`/`0x19f9f0`；`mulpd` @ `0x4eb56f`；**全二进制只有 `step_effect` 用这个常量** |
| 子步循环条件 | `delta > acc`（f64，不是 tick 计数） | `ucomisd`/`ja` @ `0x4eb628` |
| 相位推进 | `+0x258` = **600 tick** | `add eax,0x258` @ `0x4eb4c2`/`0x4eb530`；arm64 `add wN,wN,#0x258` |
| `tick_event` 的 delta | `1/60` s | 槽 `0x19f2a8`，`0x4e2a30` 引用 |
| 元素存活 | `now <= start + duration` | `cmp edx,r15d; jb 跳过` @ `0x4e195c` |

⇒ **"爆炸动画播多久"由元素自己的 `duration_ticks` 决定**（tick 单位，60 tick = 1 秒）；
`step_effect` 推进的 600 tick 是**相位**节拍（10 秒），不是整段特效的寿命。
`duration_ticks` 的**具体取值**在 `EffectData::new` 里，x86 侧没定位到（§18.5）。

**接线**：`ready`（`0x4e25b0`）用 `GraphwarBackend::subscribe_to_event` 订阅两个事件，
名字字面量就在指令里：

```text
0x4e2802  lea rsi,[0x1c4225]  mov edx,0x11  ; "effect_info_event"
0x4e2893  lea rsi,[0x1c4236]  mov edx,0xa   ; "tick_event"
```

两张闭包 vtable 的实参函数指针（`.rela.dyn` 的 `R_X86_64_RELATIVE` addend）：
`0x95fb70 → 0x4e2d50`（`effect_info_event`）、`0x95fb98 → 0x4e2a30`（`tick_event`，
它调 `step_effect`）。

`process`（`0x4e2f80`）里没有绘制，只有：`Instant::now` → 取当前 tick
（`get_module` 后 `[module+0x58]`）→ `Vec::retain` 丢掉过期元素 →
`CanvasItem::queue_redraw` → `Instant::elapsed`，若 `> 0x3b9aca00`（**1e9 ns = 1 秒**）
则 `_print` 打一行 `src/effect_drawer.rs:507`（槽 `0x1c4240`，24 字节）。

### 18.4 与 `client/` 仿制实现的出入（**不改 client，只登记**）

`client/src/game/effect_layer.gd` 是照协议枚举猜的；拿到代码后**有六处对不上**：

| 项 | 原版（观测） | `client` 当前 | 结论 |
|---|---|---|---|
| 半径 | `0.05` / `0.06` **棋盘单位**（≈ W/50×0.05 px） | `RADIUS_UNITS` = `0.7 … 1.6` | **差 1 个数量级**：原版是"小点"，不是大团 |
| 时长 | `duration_ticks`（tick 计，60 tick = 1 s）+ 相位 600 tick | `LIFETIME` = 0.30–0.90 **秒** | 原版是 tick 制；且相位节拍 = 10 s |
| 颜色 | `(0.6,0.6,0.1)` / `(0.7,0.7,0)` / `(0.9,0.9,0.1)` / `(0.1,0.1,0.1)`，alpha 上限 `0.9` | 自定义暖色四组 | 全部替换 |
| 图元 | `draw_circle` ×4 + `draw_polygon` ×1 + `draw_line` ×2 | `draw_arc` + `draw_circle` + `draw_line` + `draw_rect` | 原版**没有 `draw_arc`、没有 `draw_rect`** |
| 种类数 | `draw` 的相位枚举 **7 个**（协议 4 种 → 内部 7 相位） | 4 种（= 协议枚举） | 协议 4 种是**事件**的分类，不是绘制分支 |
| 运动 | 元素带**速度**，`step_effect` 按 `1/600 s` 积分，撞障碍速度清零 | 无速度、只计时 | 原版特效是**会动**的粒子 |
| 驱动 | `tick_event` 闭包推进；`process` 只 `retain` + `queue_redraw` | `_process(delta)` 里累计 `age` | 推进时钟不是帧间隔，是 tick |

坐标轴一侧**基本对得上**（`client/src/play/plane_view.gd::_draw_grid` 的四档含义、
三种灰阶 `0.9/0.7/0.2` 与白底都与二进制一致），只有三处细节差：

| 项 | 原版 | `client` |
|---|---|---|
| 细网格是否跳过 5 的倍数与 0 | **不跳过**（照发，被上层覆盖） | 跳过（`fmod(x,5)` 与 `x≈0` 时不画） |
| 粗网格边界 | 左边界 `x=-25` + 下边界 `y=-15` 各一条 | 无边界线（边界由 `_draw_border` 另画） |
| 线宽 | `0.05` / `0.075` **世界单位**（随缩放变） | `unit` / `unit*2` **画布像素**（不随缩放变） |

`0.05` 世界单位在 `W=1600` 时是 `1600/50×0.05 = 1.6 px`，`0.075` 是 `2.4 px` —— 与
`client` 的 1/2 px 同量级但不同源；控件尺寸不是 1600 时两者会越差越远。

### 18.5 诚实清单（没解出来的）

1. **`EffectData::new` 的 x86 地址与字段初值**。arm64 里它只被 `effect_info_event`
   闭包调用且已内联，x86 没有 `call rel32` 指向它；arm64 版用了 `rand::random` 和 π
   ⇒ 它是**带随机初值**的构造函数。`duration_ticks` 的真实取值只能从这里拿。
2. **相位 1（`draw_polygon`）的顶点公式**。只读到两组点各乘 `0.2`（槽 `0x19c460`）后
   进 `PackedVector2Array`；逐点的三角函数与排布未复原，`src/effect_drawer.rs` 里
   `Primitive::Polygon` 的 `points` **故意留空**。
3. **相位 4/5（`draw_line`）的端点**。颜色/线宽已定，端点几何公式未逐条读；代码里
   `from`/`to` 都填 `center`，只是占位，不代表原版。
4. **`draw` 里 `self+0x1f8` 的位掩码语义**（`and 0x101` / `test 0x10000` /
   `cmp 0x1000000` @ `0x4e175f..0x4e1783`）：它决定 `scale.y` 的正负。推断与 y 轴朝向
   / 函数模式有关，未证。
5. **`EffectData` 的 `+0x2c`** 那 4 字节：未见任何读写。
6. **`AxisMode` 判别值**：`0=NoAxis … 3=EveryUnit` 是从代码行为（0 一条线都不画、
   3 画最细网格）反推的；`client/src/app/modes.gd` 的 `AXIS_LABELS` 独立给出同一顺序，
   但两者都不是"读到了枚举定义"。

### 18.6 落码清单

| 原版 | 落在 | 覆盖程度 | 档位 |
|---|---|---|---|
| `AxisDrawer::draw` `0x4e05b0` | `src/axis_drawer.rs`：`axis_primitives` / `line_count` / `AxisMode` + 16 条常量 | 三种原语、四种模式、每条线的坐标与颜色宽度 | 观测 |
| `EffectDrawer::draw` `0x4e1520` | `src/effect_drawer.rs`：`frame_primitives` / `effect_primitive` / `Phase` / 12 条常量 | 7 个相位的图元、半径、颜色、alpha | 观测（相位 1 的顶点、相位 4/5 的端点 = 未知） |
| `EffectDrawer::step_effect` `0x4eb450` | `step_effects` / `ticks_for_delta` | 1/600 子步积分、撞障碍清零、`0x5b` 相位推进 | 观测（各相位分支的细节 = 推断） |
| `EffectDrawer::ready` `0x4e25b0` | `SUBSCRIBED_EVENTS` / `READY_SUBSCRIPTIONS` | 两个事件名 + 两张 vtable | 观测 |
| `EffectDrawer::process` `0x4e2f80` | `PROCESS_STEPS` / `TIME_PROBE_*` | 五步 + 1 s 探针阈值 | 观测 |
| `EffectData` 布局 | `effect_data_offset` / `EFFECT_STRIDE` | 0x30 字节里已证的 5 个字段 | 观测 |
| `EffectData::new` | **未落码**（只留 `EffectData::new` 作为显式构造） | — | 未知 |

`tests/axis_drawer.rs`（11 条）与 `tests/effect_drawer.rs`（14 条）的断言都是
**回归保护**；右侧真值要么是 `.rodata` 字节、要么是指令立即数，测试里逐条注明了地址。

---

## 19. `graphwar_button.rs` / `graphwar_long_press_animation.rs` 规格（本轮新增：2.0.60 arm64 符号表定名 + 6 个方法体 + `draw` 全解）

> **本节解决什么**：这两个模块是全库**最难定位**的两个 GDExtension 类 ——
> `fixtures/name_to_addr.tsv` 给 `graphwar_button` 的 5 行全是 `歧义`/`未知`，
> 且它的候选地址**经反汇编核对全是错的**（§19.2）。
> 本节把它们的**真名、x86 地址、方法分派表、状态机、`draw` 的每一步算术**全部钉下来。
>
> **地址口径**：一律 **ELF 虚地址**（`objdump` 口径）。Ghidra/REA 地址 = 本值 + `0x100000`（只加一次）。
> 落码：`src/graphwar_button.rs` + `src/graphwar_long_press_animation.rs`；
> 验收：`tests/graphwar_button.rs`（18 条）+ `tests/graphwar_long_press_animation.rs`（12 条）。

### 19.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 新杠杆 | **同版本（2.0.60）arm64 `.so` 没 strip**：`.reference/x/arm64/lib/arm64-v8a/libgraphwarrust.so` 有完整 `.symtab` | 观测 |
| `GraphwarButton` 的方法 | `init`/`ready`/`process`（`IButton` 虚函数）+ **`button_down`/`button_up`/`pressed`**（`#[func]`，`ready` 里连到同名信号） | **观测**（arm64 真名 + x86 指令） |
| 它的导出属性 | **2 个**：`input_text`、`long_press_input_text`（每个一对 getter/setter，见 §19.6） | 观测（`.rodata` 名字对） |
| 它的状态 | `+0x60/+0x68` 按下时刻；`+0x50/+0x58` 阈值 `0.5 s`；`+0x88/+0x90` 两个 GString；`+0x40/+0x48` 订阅者 `Vec`；`+0x18` 动画节点判别位 | 观测（偏移）+ 推断（字段名） |
| `GraphwarLongPressAnimation` 的方法 | **2.0.60 只有 `draw`**（2024 版有 5 个，见 §19.8 更正） | **观测**（arm64 `.symtab` 全长搜索） |
| 它的状态 | `+0x18` secs / `+0x20` nanos，哨兵 `1e9` = 「没在动画」 | 观测 |
| 动画参数 | `angle = elapsed × 4π`，`angle > 2π` 结束 ⇒ **0.5 s**；两次绘制（黑 `{0,0,0,1}` + 白 `{1,1,1,1}`） | **观测**（逐指令 + `.rodata` 比特） |
| 两个模块的接缝 | `button_down` 写 LPA 的 `+0x18/+0x20`（启动），`button_up` 写哨兵（停止） | **观测**（两侧指令都核过） |
| 还缺什么 | 3 次取值 / 2 次绘制的 **godot API 名**（GOT 槽）；4 个属性存取器的**函数体**；订阅者由谁 `push` | 未知（§19.10） |

### 19.2 名字从哪来；以及 `name_to_addr.tsv` 的 5 条候选**全错**（冲突登记）

```bash
awk -F'\t' '$1=="graphwar_button"' fixtures/name_to_addr.tsv
awk -F'\t' '$1=="graphwar_long_press_animation"' fixtures/name_to_addr.tsv
```

TSV 对这两个模块只给了 **2 条可用信息**：

* `GraphwarLongPressAnimation::draw` = **`0x4d8100`**，`唯一锚`
  （`src/graphwar_long_press_animation.rs:52:55`，4 个双向唯一锚）—— **本条正确，本节采用**；
* 两个模块的 `__register_constants` 各 4 个候选（button：`0x4e0e60`/`0x4e0fe0`/`0x4e8230`/`0x4e83d0`；
  LPA：`0x4bd650`/`0x4bda50`/`0x4d7bc0`/`0x4d7d40`）—— **这 8 个地址全部正确**，
  它们是 gdext 样板簇（§19.3 表末行），只是 TSV 分不出是哪一个。

其余 **5 行（`button_down`/`button_up`/`ready`/`process`/`init`）的候选地址全部错误**。
否掉的判据（可复跑，见 §19.11）：

| 方法 | TSV 候选 | 反汇编事实 |
|---|---|---|
| `button_down`/`button_up` | `0x3afb00` | 体内引用 `src/graphwar_root_node.rs:892:35`、`:894:28` |
| 同上 | `0x3afe90` | 体内引用 `src/graphwar_root_node.rs:868:35`、`:870:28` |
| `ready` | `0x3a2e10` | `graphwar_root_node` 的 `_ready`（§15.4） |
| `process` | `0x3a5760` | `graphwar_root_node` 的状态机（§15.7） |
| `init` | `0x920850` | gdext 通用初始化样板 |

⇒ **以反汇编为准**。真名改用**同版本 arm64 `.symtab`**（两个构建同源，函数集合与调用结构可比；
arm64 地址只用于定名，绝不当作 x86 地址）：

```bash
readelf -sW .reference/x/arm64/lib/arm64-v8a/libgraphwarrust.so | c++filt | grep graphwar_button
# graphwarrust::graphwar_button::GraphwarButton::button_down   @0x448470 (436 B)
# graphwarrust::graphwar_button::GraphwarButton::pressed       @0x448624 (300 B)
# graphwarrust::graphwar_button::GraphwarButton::button_up     @0x448750 (428 B)
# <GraphwarButton as …::IButton>::init                         @0x43eb08 (280 B)
# <GraphwarButton as …::IButton>::ready                        @0x43ec20 (868 B)
# <GraphwarButton as …::IButton>::process                      @0x43ef84 (336 B)
```

### 19.3 x86 定位表（**观测**；每条都给判据）

这 6 个方法**一个 panic 锚都没有**（`src/graphwar_button.rs` 只有 14/83/111 三处，
全被 gdext 样板占用）⇒ 只能靠**跨架构指纹**：

| 方法 | x86 vaddr | x86 B | arm64 B | 比 | 判据 |
|---|---|---|---|---|---|
| `init` | `0x4e3e00` | 288 | 280 | 1.029 | 逐字段写初值（`[+0x68]=0x3b9aca00`、`[+0x58]=0x1dcd6500`、两个空 GString）；紧邻 `ready`/`process`，顺序与 arm64 符号表一致 |
| `ready` | `0x4e3f20` | 896 | 868 | 1.032 | 唯一同时 `lea` `"pressed"`/`"button_up"`/`"button_down"`/`"AnimationRect"` 的函数，且含 `"Upcast failed. This is a bug; please report it."` |
| `process` | `0x4e42a0` | 352 | 336 | 1.048 | `cmp/mov [r+0x68],0x3b9aca00` + `GString::is_empty(+0x90)`，逐句同形 |
| `button_down` | `0x4ef390` | 464 | 436 | 1.064 | 全库**只有它和 `button_up`** 引用 `type_name::<GraphwarLongPressAnimation>()`（`.rodata 0x1c1c13`）；arm64 侧同样只有这两个 |
| `pressed` | `0x4ef560` | 320 | 300 | 1.067 | `[self+0x48]` 当长度、`[self+0x40]` 当指针、步长 `0x10` 的循环 + `GString::fmt(self+0x88)` |
| `button_up` | `0x4ef6a0` | 448 | 428 | 1.047 | 开头 `mov dword [r+0x68],0x3b9aca00`；其余与 `button_down` 同形 |

**gdext 样板簇**（不是游戏代码，但地址可钉住）：

| 锚 | x86 函数 | 说明 |
|---|---|---|
| `graphwar_button.rs:14:10` | `0x4e8020`（528 B） | `#[derive(GodotClass)]` 生成 |
| `graphwar_button.rs:83:1` | `0x4e0e60`/`0x4e0fe0`（384 B×2）、`0x4e8230`（416）、`0x4e83d0`（432） | 两个 `#[godot_api]` 块 × (`__register_methods`,`__register_constants`) |
| `graphwar_button.rs:111:1` | `0x4e8580`（592 B） | `impl IButton` 块 |
| `graphwar_long_press_animation.rs:10:10` | `0x4bd430`（544 B） | 同上 |
| `…:17:1` | `0x4bd650`/`0x4bda50`（432×2）、`0x4d7bc0`/`0x4d7d40`（384×2） | 同上 |
| `…:31:1` | `0x4bd800`（592 B） | 同上 |

**两个架构的 Location 取值完全相同**（`graphwar_button.rs`：14:10 / 83:1 / 111:1；
`graphwar_long_press_animation.rs`：10:10 / 17:1 / 31:1 / 52:55 / 52:86 / 53:56 / 53:87），
因为 `core::panic::Location` 是编译期常量、与指令集无关。

### 19.4 方法名 ↔ 分派表（**观测**）

gdext 的 `#[func]` 与属性存取器**不产生 Rust 符号**，而是「按名字分派」：
每个入口是一个小函数，体内 `lea` 出 `(类名, 方法名)` 两对 `&str`
（`(ptr,len)` 全部自校验过）。`GraphwarButton` 实测 16 个入口：

| x86 vaddr | 大小 | 类名 | 方法名 |
|---|---|---|---|
| `0x4e4400` / `0x4e47f0` | 192 / 240 | `GraphwarButton` | `get_input_text` |
| `0x4e44c0` / `0x4e4700` | 192 / 240 | `GraphwarButton` | `set_long_press_input_text` |
| `0x4e4580` / `0x4e49d0` | 192 / 240 | `GraphwarButton` | `set_input_text` |
| `0x4e4640` / `0x4e48e0` | 192 / 240 | `GraphwarButton` | `get_long_press_input_text` |
| `0x4e4d40` | 192 | `GraphwarButton` | `process` |
| `0x4e4e00` | 192 | `GraphwarButton` | `ready` |
| `0x4ef860` / `0x4efaa0` | 192 / 240 | `GraphwarButton` | `button_down` |
| `0x4ef920` / `0x4efc81` | 192 / 239 | `GraphwarButton` | `button_up` |
| `0x4ef9e0` / `0x4efb90` | 192 / 240 | `GraphwarButton` | `pressed` |

成对的 192/240 是同一模板的两个实例化（ptrcall / varcall），差别只在尾部
（多一次 `drop`）⇒ **推断**：接收者所有权不同（`&Self` vs `Self`）。

另外两处：

* `0x4e4ac0`（640 B）= **属性表**（`__register_exports`）：成对给出
  `input_text` ↔ `get_input_text`/`set_input_text`、
  `long_press_input_text` ↔ `get_long_press_input_text`/`set_long_press_input_text`（§19.6）；
* `0x5009f0`（368 B）= 三个信号方法名的**分派器**（长度关 + 前 8 字节立即数比较）。

### 19.5 `GraphwarButton` 状态机（**观测**：偏移 + 立即数；字段名是推断）

`init`（`0x4e3e00`，写初值段 `0x4e3e5a`–`0x4e3eb3`）逐字段写出：

| 偏移 | 初值 | 含义 | 读它的地方 |
|---|---|---|---|
| `+0x18` | `0` | 动画节点判别位（`Some`=1） | `button_down` 的 `0x4ef3aa`、`button_up` 的 `0x4ef6b1` |
| `+0x38/+0x40/+0x48` | `{0, 8}` / `0` | 订阅者 `Vec<Box<dyn FnMut(&str)>>`（cap=0、悬垂 8、len=0） | `pressed`、`process` |
| `+0x50` | `0` | 阈值 `Duration.secs` | —（本模块无读者，§19.10） |
| `+0x58` | **`0x1dcd6500`** | 阈值 `Duration.nanos` = **500 ms** | —（同上） |
| `+0x60` | （`Instant.secs`） | 按下时刻 | — |
| `+0x68` | **`0x3b9aca00`** | → 换成「没按下」哨兵 `nanos = 1e9` | `process` 的 `0x4e42c9` |
| `+0x88` | `GString("")` | `input_text` | `pressed` |
| `+0x90` | `GString("")` | `long_press_input_text` | `process` |

四个动作（逐句对拍 arm64 同名函数；x86 指令地址在括号里）：

```text
button_down (0x4ef390)
  0x4ef39d  Instant::now()            → [self+0x60]=secs,[self+0x68]=nanos     ← 无条件
  0x4ef3aa  cmp dword [self+0x18],1 ; jne 返回                                ← 没接动画节点就结束
  0x4ef3e2  Instant::now()（第二次）  → [lpa+0x18]=secs,[lpa+0x20]=nanos
  0x4ef420  base_mut() → queue_redraw()

button_up   (0x4ef6a0)
  0x4ef6aa  mov dword [self+0x68],0x3b9aca00      ← **在**判别之前，所以总会释放
  0x4ef6e9  mov dword [lpa +0x20],0x3b9aca00
  0x4ef711  base_mut() → queue_redraw()

process     (0x4e42a0)
  0x4e42bb  GString::is_empty(self+0x90) → 空则返回
  0x4e42c9  cmp dword [self+0x68],0x3b9aca00 → 已释放则返回
  0x4e42d7  mov dword [self+0x68],0x3b9aca00      ← **在**派发之前（一次性）
  0x4e42df  循环 self+0x40/+0x48，用 GString(self+0x90) 逐个回调

pressed     (0x4ef560)
  同形循环，但格式化的字段是 self+0x88，且**不改**状态
```

⇒ **点一下发 `input_text`；按住不放发 `long_press_input_text` 且只发一次。**
`process` **没有**读 `0.5 s` 阈值（它只判「还按着」）；阈值的消费者是长按动画
（`elapsed > 0.5`，§19.8）〔推断：两者是同一个 0.5 s〕。

### 19.6 `ready`：3 条信号 + 1 次按名找节点（**观测**）

```text
0x4e3f4e  lea "pressed"      + 0x4e3f5d  len 7   → Callable::from_object_method → connect
0x4e3fc7  lea "button_up"    + 0x4e3fd6  len 9   → 同上
0x4e4040  lea "button_down"  + 0x4e404f  len 11  → 同上
0x4e410d  lea "AnimationRect" (13 B)             → GraphwarNodes::get_node_by_name_rec → cast
```

信号名与「被连的方法名」是**同一个 **`&str`（同一地址）⇒
`connect("pressed", Callable::from_object_method(self, "pressed"))` 这种写法；
三个名字在 `.rodata` 里首尾相接：`0x1c4258`(7) → `0x1c425f`(9) → `0x1c4268`(11) → `0x1c4273`(13)。

最后那次按名字找的是 **`"AnimationRect"` 节点**（`0x1c4273`），随后 cast 成
`GraphwarLongPressAnimation`（arm64 `ready` 的 `check_rtti` 目标类型名 = 71 字节的
`graphwarrust::graphwar_long_press_animation::GraphwarLongPressAnimation`，x86 在 `0x1c1c13`）。

**两个导出属性**（`0x4e4ac0` 的 24 个 `(str,len)` 立即数还原）：

| 属性 | 名字地址 | getter | setter |
|---|---|---|---|
| `input_text` | `0x1c42ce` | `get_input_text`（`0x4e4400`/`0x4e47f0`） | `set_input_text`（`0x4e4580`/`0x4e49d0`） |
| `long_press_input_text` | `0x1c42d8` | `get_long_press_input_text`（`0x4e4640`/`0x4e48e0`） | `set_long_press_input_text`（`0x4e44c0`/`0x4e4700`） |

⚠️ 这两组存取器的**函数体未解**（只经名字分派，静态拿不到函数指针）。

### 19.7 `GraphwarLongPressAnimation::draw`（`0x4d8100`，1232 B，**全解**）

唯一锚（4 个，两两成对）：`52:55`+`52:86`、`53:56`+`53:87`
⇒ 源码第 52、53 行各有**两个** `.expect()`；二进制里对应 4 条 panic 出口
`0x4d8522`/`0x4d852f`/`0x4d855e`/`0x4d856b`。

```text
4d810d  eax = [rdi+0x20]                          ; 启动时刻 nanos
4d8110  cmp eax, 0x3b9aca00 ; je 4d8514（返回）     ; == 1e9 ⇒ 没在动画
4d811e  [rsp+0x78] = [rdi+0x18] ; [rsp+0x80] = eax ; 组 Instant
4d812e  3 次 godot 取值（GOT 槽，名字不可解）⇒ p0,p1 / s0,s1 / n,c
4d82b2  v48 = s0/10 ; v4c = s1/3 ; v44 = 0.5*v4c ; v10 = s1*0.5 - v44
4d8337  half = n/2（i32，`shr 31`/`add`/`sar 1`）；条件 `(float)half > c`
4d82f3  v8 = 正分支 p0+v48+v44+s0+v10 ／ 负分支 p0-v48-v44-v10
4d8347  y  = p1 + s1*0.5
4d83a0  lea rdi,[rsp+0x78] ; 4d83a5 call *[0x9bafe8]  ; Instant::elapsed()（只吃启动时刻）
4d83fb  (double)nanos / 1e9 + (double)secs         ; = elapsed（f64）
4d8407  ×2 ; ×2 ; ×π                               ; = elapsed × 4π ← 角度
4d8485  draw #1  xmm0=v8 xmm1=y xmm2=v10 xmm3=-0.2 xmm4=angle+0.2 xmm5=2*0.2*v4c+v4c
                rdx=.rodata 0x19cf70（Color{0,0,0,1}）  esi=0x1e ecx=0
4d84ed  draw #2  xmm0=v8 xmm1=y xmm2=v10 xmm3= 0.0 xmm4=angle     xmm5=v4c
                rdx=.rodata 0x19ed00（Color{1,1,1,1}）  esi=0x1e ecx=0
4d8503  if (angle > 2π) [rdi+0x20] = 0x3b9aca00     ; 结束
```

> **T69 更正（2026-11-27）· 原第 6 行把两条指令写成一条（结论"这里取 `Instant::elapsed()`"不变）。**
> 原文：`4d83a0  call *[0x9bafe8] on [rsp+0x78]`。实测 `python3 tools/addr_probe.py dis 0x4d83a0`：
> `0x4d83a0 lea rdi,[rsp+0x78]`、**`0x4d83a5 call qword ptr [rip+0x4e2c3d]`（槽 `0x9bafe8` → `0x8f3a20`）**
> ⇒ `call` 不在 `0x4d83a0`，差 5 字节（已就地改成两行）。

`.rodata` 常量（**原始比特**，改一个就等于宣称二进制变了）：

| 值 | 地址 | 指令 | f32 比特 / f64 比特 |
|---|---|---|---|
| 3.0 | `0x1bb2b8` | `4d82b2 divss`（`s1/3`） | `40400000` |
| 10.0 | `0x1b9530` | `4d82c0 divss`（`s0/10`） | `41200000` |
| 0.5 | `0x1ba128` | `4d82d6 mulss` | `3f000000` |
| 0.2f32 | `0x1ba598` | `4d8423 movss` | `3e4cccd` |
| 1e9 | `0x19eff8` | `4d83fb divsd` | `41cdcd6500000000` |
| π | `0x19fdc8` | `4d840f mulsd` | `400921fb54442d18` |
| 2π | `0x19fab8` | `4d8503 ucomisd` | `401921fb54442d18` |
| `{0,0,0,1}` | `0x19cf70` | 第 1 次绘制的 `rdx` | Color（黑） |
| `{1,1,1,1}` | `0x19ed00` | 第 2 次绘制的 `rdx` | Color（白） |
| `{-0,-0,-0,-0}` | `0x19e880` | `4d8442 movaps` + `xorps` | 取负掩码 |

⇒ **动画时长 = 0.5 s**：`angle = elapsed × 4π > 2π ⇔ elapsed > 0.5`（严格大于；
正好 0.5 s 这一帧还不算结束）。这与 `GraphwarButton::init` 里 `Duration{0, 0x1dcd6500}`
**数值相同**〔推断：同一个常量；缺的证据：把 0.5 s 传给本节点的那条指令〕。

**被调用的 godot API 名未知**（`call *[0x9bc020]` 与 3 次取值全是 GOT 槽，
静态解析不到符号）⇒ 本节只说「两次绘制 + 这些实参」，不猜它们是 `draw_rect` 还是别的。

### 19.8 就地更正三条

1. **`docs/02-module-map.md` §16.3 给本模块的锚地址是旧值**：那行写
   `:52:56`/`:52:86`/`:53:56`/`:53:87` → `0x4d9500`。**实测是 `0x4d8100`**
   （4 个 Location 的引用者只有它一个；`0x4d9500` 是
   `time_mode_change_request_event` 的实例化 B，见 §17.5）。以本节为准。
   同一行的列号也差 1：实测 `52:55`（不是 `52:56`）与 `53:56`/`53:87`。
2. **`docs/02` §18.5 C 表记本模块有 5 个方法**（`draw, process, ready, start, stop`）——
   那是**2024** 版符号表。**2.0.60 的 arm64 `.symtab` 只有 `draw`**
   （`grep -c` 全长搜索，`start`/`stop`/`ready`/`process` 为 0）；
   `trait impl` 也只有 `IControl`（不是 `IButton`）。
3. **`fixtures/name_to_addr.tsv` 对 `graphwar_button` 的 5 行候选全部错误**（§19.2 表），
   本节以反汇编为准并已把冲突登记进 `src/graphwar_button.rs::NAME_BRIDGE_CONFLICTS`。
   同表里两个模块的 `__register_constants` 4 候选地址是**正确的**（= §19.3 的样板簇）。

### 19.9 跨模块接缝：谁驱动长按动画（**观测**）

| 写入方 | 指令 | 写的字段 |
|---|---|---|
| `GraphwarButton::button_down` | `0x4ef3e8` / `0x4ef3ec` | LPA `+0x18` = `now.secs`、`+0x20` = `now.nanos`（**启动**） |
| `GraphwarButton::button_up` | `0x4ef6e9` | LPA `+0x20` = `0x3b9aca00`（**停止**） |
| `GraphwarLongPressAnimation::draw` | `0x4d850d` | 自己 `+0x20` = `0x3b9aca00`（转满一圈后自停） |

`GraphwarButton::ready` 用 `"AnimationRect"` 这个名字把节点找出来并 cast 成本类型
⇒ 场景里长按动画节点的名字就是 `AnimationRect`（[推断] 缺的证据是 `.tscn` 文本）。

### 19.10 本节没解出来的（照实写）

| 缺口 | 缺什么证据 |
|---|---|
| LPA `draw` 里 3 次取值的 API 名与语义（哪一对是位置、哪一对是尺寸） | 全是 `call *[..](%rip)`（GOT 槽），静态解析不到符号；需要 `tools/ptr_slots.py` 补查槽→目标，或运行时打桩 |
| `draw` 的两次绘制是被哪个 API 调用（`esi=0x1e` 是什么） | 同上（`call *[0x9bc020]`） |
| 4 个属性存取器（`get/set_input_text`、`get/set_long_press_input_text`）的函数体 | 只经 `(类名,方法名)` 分派，静态没有函数指针；需要运行时抓 vcall 表 |
| 订阅者 `Vec<Box<dyn FnMut(&str)>>` 由谁 `push` | 本模块 6 个方法里**没有** `push`（已全函数搜索 `+0x40/+0x48` 的写点） |
| `GraphwarButton` 的 `+0x50/+0x58`（`0.5 s` 阈值）的读者 | 本模块 6 个方法里没有读它；需要找到把阈值交给 LPA 的那条指令 |
| `init` 里 `[self+0x00]`/`[+0x10..0x18]`/`[+0x28..0x38]`/`[+0x70..0x88]` 的字段名 | 写了但没读到 ⇒ 未知 |

### 19.11 复现（不依赖本节，任何人可重跑）

```bash
SO=.reference/steam/2026-08-28/libgraphwarrust.so          # sha256 9a538115…
ARM=.reference/x/arm64/lib/arm64-v8a/libgraphwarrust.so

# 1) 真名（x86 被 strip，arm64 没 strip）
readelf -sW $ARM | c++filt | grep -E 'graphwar_(button|long_press)'

# 2) 两个模块的 Location 集合（x86 与 arm64 应完全相同）
../.venv/bin/python tools/coverage_matrix.py --check        # 依赖 Location 管线

# 3) 方法分派表（类名/方法名两对 &str）
objdump -d -M intel --start-address=0x4e4400 --stop-address=0x4e4ee0 $SO

# 4) 状态机的四个动作
objdump -d -M intel --start-address=0x4e3e00 --stop-address=0x4e43f0 $SO
objdump -d -M intel --start-address=0x4ef390 --stop-address=0x4ef860 $SO

# 5) draw 与它的常量
objdump -d -M intel --start-address=0x4d8100 --stop-address=0x4d85d0 $SO
```

### 19.12 落码清单（`src/` 两个文件）

| 原版 | 落在 | 覆盖程度 | 档位 |
|---|---|---|---|
| 6 个方法的名 + 地址 + 大小 | `ORIG_FUNCS` / `orig_fn` | 6 条，含大小比判据 | 观测 |
| arm64 真名 | `ARM64_SYMS` / `arm_sym` | 8 条（含注册数据） | 观测 |
| 3 处 panic 锚 | `SRC_ANCHORS` | 3 条（引用函数逐个列出） | 观测 |
| 5 条 TSV 冲突 | `NAME_BRIDGE_CONFLICTS` | 6 条（含否掉的理由） | 观测 |
| 类名 / 信号 / 节点名 / 属性 | `CLASS*`、`SIGNAL_LINKS`、`NODE_ANIMATION_RECT*`、`PROPERTIES` | 全部 `(ptr,len)` 自校验 | 观测 |
| 状态机 | `Stamp` / `ButtonState` / `Effect` / `button_down` / `button_up` / `process` / `pressed` | 四个动作全覆盖（含哨兵与「一次性」） | 观测（字段名 = 推断） |
| LPA `draw` | `DRAW` / `SpinState` / `geometry` / `draw_plan` / `draw_frame` / `DRAW_CONSTS` | 判定 + 算术 + 两次绘制 + 结束条件 | 观测（API 名 = 未知） |
| LPA 样板簇 | `ORIG_FUNCS` 后 6 条 | 只到「是样板」 | 观测 |

`tests/graphwar_button.rs`（18 条）与 `tests/graphwar_long_press_animation.rs`（12 条）
的断言都是**回归保护**；每条右侧的真值要么是指令立即数、要么是 `.rodata` 比特、
要么是 arm64 符号表真名。

---

## 20. `graphwar_ad_switch.rs` 规格（本轮新增：2 个 getter / 1 个字段 / 6 个函数）

落码：`src/graphwar_ad_switch.rs`；验收：`tests/graphwar_ad_switch.rs`。
地址口径：**ELF 虚地址**（Ghidra = +`0x100000`）；凡是引自 `docs/19-android.md`
的地址都是 **Android arm64**，下表逐条标了。

### 20.1 它不是联机层

`docs/02-module-map.md` §14.4 曾把 `graphwar_backend`(6) 与 `graphwar_ad_switch`(7)
一起归到"广告 / 后端"堆里，**这个归类已被 `docs/19-android.md` 更正**：
`graphwar_backend.rs` 是联机层，与广告无关；广告视图的开合在别的模块里
（命令 → `0x3af850` → `call_deferred("create_ad_view"|"destroy_ad_view")`，见 §15）。

本模块只做一件事：给 GDScript 提供**两个只读判据**（开关 + AdMob 单元 id），
自己**不碰**任何 UI、不发任何请求。

### 20.2 两个导出方法

| 方法 | 名字字面量 | 长度 | 注册闭包 A / B | trampoline A / B | 档位 |
|---|---|---|---|---|---|
| `are_ads_enabled() -> bool` | `0x1c4425` | 15 | `0x4f02b0` / `0x4f0520` | `0x422ab0` / `0x42b7e0` | 观测 |
| `get_ad_unit_id() -> GString` | `0x1c4434` | 14 | `0x4f0370` / `0x4f0430` | `0x42e920` / `0x42e500` | 观测 |

四个闭包都还引用**类名字面量** `0x19e6a0`（长度 `0x10` = 16 = `"GraphwarAdSwitch"`，
`lea` 在 `0x4f02d2` / `0x4f0392` / `0x4f045f` / `0x4f054f`）。
两条方法名与 `docs/18-build.md` §6.5 的扩展 API 导出表一致。

⚠️ 闭包 A/B 与 ptrcall / varcall 的对应关系没有逐指令钉死（`docs/19` §3.0.3 在 arm64
上只说"每个方法各一份 ptrcall + varcall，方法体内联在 `handle_fallible_call` 里"），
所以本仓库的代码里按 A/B 记，不硬指。

### 20.3 唯一的字段：`owned`，偏移 `+0x18`

档位：**逐位（arm64）+ 推断（"该字节就是 owned"）**：

* `are_ads_enabled` 的 ptrcall 实例（arm64 `0x377cf4`）= `borrow_mut` →
  `ldrb w22,[obj+0x18]` → `eor w8,w22,#1` → 写回 out 参数 ⇒ **`!owned`**；
* 初值 `1`：`create` 里 `mov w8,#0x1` 写进该槽。跨类判别器：另一个 Control 派生类
  在同一槽写 `3`，所以该槽是**按类不同的实例字段**，不是 gdext 框架常量；
* 全 `.text` 落在 `[reg,#0x18]` 的字节写共 **167 处**，只有 **2 处**属于本类：
  `GraphwarRootNode::purchase_confirmed`（arm64 `0x3a658c`，写 `1`）与
  `purchase_denied`（arm64 `0x3a61b0`，写 `0`）；
* **没有任何 `graphwar_ad_switch` 函数**写这个字节 ⇒ `owned` 只能由 GDScript 改。

⇒ **首次启动 `are_ads_enabled() == false`**（`owned = true`），
只有 `purchase_denied()` 能把它变成 `true`。Rust 侧**没有**"重新查单 / 从存档读
`owned`"的路径（穷举写点已覆盖）。

⚠️ x86 侧 `!owned` 那一步没有逐指令钉死：`0x422ab0` 在 `0x422b26` 确有一条
`movb $0x0,(%r15)` 写返回槽，但它是"借用成功"分支的常量写，不是取反本身。
缺的证据：x86 上 `ldrb/eor` 那一对的地址（arm64 侧已有）。

### 20.4 38 字节的 AdMob 单元 id

`.rodata` `0x1c43ff`，长度 **38**（arm64 侧 `docs/19` §3.0.3 记的是 `0x19dd6c`，
长度同为 38）：

```text
ca-app-pub-3940256099942544/6300978111
```

全 `.text` 里只有两个函数引用它（`0x42e500` / `0x42e920`），正是
`get_ad_unit_id` 的两个 trampoline ——**这条字面量只为这一个方法存在**。

⚠️ 这是 **Google 官方的测试广告单元**。原版在 2.0.60 的构建里**没有**换成正式 id，
所以"游戏靠广告赚钱"在 Linux 构建里**没有证据**；真正的闸门是
`are_ads_enabled()`，而它的初值是"不显示广告"。

### 20.5 六个函数（全部是 gdext 惰性注册驱动）

`docs/19-android.md` §3.0.3 记「全二进制只有 6 条 `FUNC` 符号」；x86 侧用
`panic::Location` 归属也正好 **6 个**，数量一致：

| vaddr | 跨度 | Location | 形状 |
|---|---|---|---|
| `0x4e5100` | `0x180` | `14:1` | once 锁（`lock cmpxchg`）+ 遍历静态函数指针表 |
| `0x4e5280` | `0x180` | `14:1` | 同上 |
| `0x4e9730` | `0x1b0` | `14:1` | 同上 |
| `0x4e98e0` | `0x210` | `7:10` | 同上 |
| `0x4e9af0` | `0x1a0` | `14:1` | 同上 |
| `0x4e9c90` | `0x250` | `45:1` | 同上 |

六条的**跨度多重集**与 `graphwar_function_input` 的 6 个注册驱动**完全相同**
（`0x180/0x180/0x1a0/0x1b0/0x210/0x250`）⇒ 同一组 gdext 单态化被两个类各实例化一次。

Location 只落在 `7:10`、`14:1`、`45:1` 三行，与 `docs/02-module-map.md` §18 A 表给的
`graphwar_ad_switch.rs` 行范围 `7–45` 一致 ⇒ **原版这个文件极短**（一个字段 +
两个 getter + 一个 `#[godot_api]` impl）。

### 20.6 与广告视图的关系

本模块**不**创建/销毁广告视图。两条 `call_deferred` 的名字（`create_ad_view` 字面量
`0x1bd9c1`、`destroy_ad_view` `0x1bd9cf`）由 `0x3af850` 发出，触发条件见 §15 的闸门表；
`GraphwarRootNode.purchase_confirmed` 在关广告时还会
`Ad_holder.call_deferred("destroy_ad_view", 15)`（`docs/19` §3.0.2）。

⇒ 链路是：**买断（GDScript 回调改 `owned`）→ 命令 / `0x3af850` → `create|destroy_ad_view`**，
中间**不经过**本模块的任何函数。

### 20.7 落码清单

| 原版 | 落在 | 覆盖程度 | 档位 |
|---|---|---|---|
| 6 个函数 | `FUNCTIONS` / `function_at` / `ANCHOR_LINES` / `ghidra` | 6 条地址 + 跨度 + 锚 | 观测 |
| 2 个导出方法 | `EXPORTS` / `MethodRegistration` / `export` | 名字 + 长度 + 4 闭包 + 4 trampoline | 观测 |
| `are_ads_enabled = !owned` | `ads_enabled_from_owned` / `AdSwitch::are_ads_enabled` | 真值表 | 观测（arm64 逐指令）/ 字段名推断 |
| `owned` 偏移与初值 | `OWNED_FIELD_OFFSET` = `0x18` / `DEFAULT_OWNED` = `true` | — | 观测 |
| 唯一写者 | `OWNED_WRITERS` / `MODULE_HAS_NO_OWNED_WRITER` / `purchase_confirmed` / `purchase_denied` | 2 条 | 观测（arm64 穷举） |
| 38 字节单元 id | `AD_UNIT_ID` / `AD_UNIT_ID_LITERAL` / `AD_UNIT_ID_LEN` / `AD_UNIT_ID_REFS` | — | 观测 |
| 广告链在别处 | `AD_VIEW_CHAIN` | 一条指针 | 观测（§15） |
| 未知 | `UNKNOWNS`（3 条） | x86 取反位置 / 6 张表的归属 / 字段名本身 | 未知 |

## 21. `entity_drawer.rs` 全量规格（本轮新增：从 1 个函数补到 10 个；士兵到底在哪画）

### 21.0 一句话

`EntityDrawer` 的 **10 个有源级名字的方法**全部落到 x86 地址并解出算术；
**士兵/靶子不是 `draw()` 画的**——它们是一具实体的 **3 个 `Sprite2D` 子节点
（皮肤 / 脸 / 帽子）+ 1 个 `RichTextLabel` 子节点（名字）**，由 `process` 每帧摆位置，
`draw()` 只负责画**瞄准用的三段弧 + 三个箭头**。这与 `src/entity_drawer.rs` 上一轮
「`draw` 里没有 `draw_texture_rect`」的结论**不冲突**，是把那个空洞填上了。

### 21.1 名字从哪来，地址怎么钉的

* **名字**：2.0.60 Android arm64 **未 strip** 的 `.symtab`
  （`.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so`，18,793 个 `FUNC`）。
  与 `docs/02` §18/§20 用的是同一份物证、同一套 `(file,line,col)` 桥。
* **地址**：Linux x86-64 `2026-08-28/libgraphwarrust.so`。
* **判据不是函数大小**（`docs/02` §19 已证否）。本轮用三类语义指纹，逐条可复核：
  1. `ready`：x86 `0x4b4130` 引用的 8 条字符串
     （`on_resized` `0x1c2a7a`、`upcast_ref` `0x1c2a84`、`resized` `0x1c2a8e`、
     `pos_info_event` `0x1c2a95` … `hat_graphics_info_event` `0x1c2af6`）
     与 arm64 `0x4bab44` 的（`0x1a1380`、`0x1a131b`、`0x1a138a`、`0x1a1391` … `0x1a13f2`）
     **内容与长度逐个相等，且两侧都是同一串连续字面量**。
  2. `update_name_label`：`divss [0x1b9fc8]`（= `50.0f32`）+
     `test 0x10000` / `sete` / `cmp 0x1000000` / `setae` / `and 0x101` / `cmp 0x100`
     这串位测试，与 arm64 `0x4bf690` 的 `lsr #24` / `tst 0x10000` / `csel` / `and 0x101`
     / `cset` / `or` / `tst #1` 同构。
  3. **最强的一条：`process` 的调用多重集**。两侧都恰好各调
     `get_entity_skin_sprite` 2 次、`get_entity_face_sprite` 2 次、`get_entity_hat_sprite` 2 次、
     `get_entity_name_label` 2 次、`update_sprite` **3** 次、`update_name_label` **2** 次。
     一次比对同时钉死 6 个地址，而不是 6 个独立猜测。

### 21.2 地址表（**观测**；x86 虚地址，Ghidra = `+0x100000`）

| 源级名 | arm64 | arm64 B | x86 vaddr | x86 B | 比值 |
|---|---|---|---|---|---|
| `draw` | `0x4b9430` | 5300 | **`0x4b2890`** | 5984 | 1.13 |
| `ready` | `0x4bab44` | 2100 | **`0x4b4130`** | 2144 | 1.02 |
| `process` | `0x4bb508` | 3696 | **`0x4b4b60`** | 4176 | 1.13 |
| `update_sprite` | `0x4bf418` | 632 | **`0x4b9530`** | 736 | 1.16 |
| `update_name_label` | `0x4bf690` | 496 | **`0x4b9810`** | 608 | 1.23 |
| `draw_offset_triangle` | `0x4bf880` | 816 | **`0x4b9a70`** | 1024 | 1.25 |
| `get_entity_hat_sprite` | `0x4bfbb0` | 1236 | **`0x4b9e70`** | 1584 | 1.28 |
| `get_entity_name_label` | `0x4c0084` | 2832 | **`0x4ba4a0`** | 3072 | 1.08 |
| `get_entity_face_sprite` | `0x4c0b94` | 1236 | **`0x4bb0a0`** | 1552 | 1.26 |
| `get_entity_skin_sprite` | `0x4c1068` | 1236 | **`0x4bb6b0`** | 1552 | 1.26 |

外加（**不在** 10 个之列，是 gdext 的构造器）：`IControl::init` = x86 **`0x4b3ff0`**
（arm64 `0x4ba8e4`，608 B）。位置在 `draw` 结束（`0x4b3fea`）与 `ready`（`0x4b4130`）之间，
体内 `call __tls_get_addr` 取对象 id 计数器、`movups` 从 `.data.rel.ro`
（`0x95e2e0` / `0x95e2f0`）搬默认字段值写 `+0x18/+0x28/+0x48/+0x58`。

> `fixtures/name_to_addr.tsv` 里 `update_name_label` 与 `draw_offset_triangle` 两行是
> **`未知`**（全函数体不引用任何 `panic::Location`）。本节把这两个补上了；
> `init` / `__register_constants` 那两行仍是 `歧义`，本轮**没有替人选**。

### 21.3 最重要的一条：士兵/靶子在哪画

**结论：`EntityDrawer` 自己有一棵子节点树，士兵是"贴图子节点"，不是 `draw()` 的图元。**

四个 `process` 取用的子节点，按叠放顺序（`Node::add_child` 先后）：

| # | 节点类型 | 从哪来 | 建好后统一设置 |
|---|---|---|---|
| 1 | `Sprite2D` | `GraphwarTextureLoader::get_skin_texture` | `texture_filter = 4`、`flip_v = true` |
| 2 | `Sprite2D` | `GraphwarTextureLoader::get_face_texture` | 同上 |
| 3 | `Sprite2D` | `GraphwarTextureLoader::get_hat_texture` | 同上 |
| 4 | `RichTextLabel` | `load("res://name_label.tscn")` + `instantiate_as` | `push_font_size` / `push_outline_size` / `push_outline_color` / `push_color` / `append_text` / `pop`×3 |

三个 `get_entity_*_sprite` 在 arm64 上**字节大小完全相同（1236）**，归一化后的指令序列
也完全相同——它们是**同一段"懒建 + 缓存"代码的 3 份副本**，差别只有
①取哪张贴图 ②落在哪个 `HashMap` 字段。每份的流程是：

```text
if let Some(gd) = self.<map>.get(&entity_id) { return Some(gd.clone()) }
let tex = loader.get_<kind>_texture(&info)?;      // Option，None 直接落下界
let sp  = Sprite2D::new_gd();                     // construct_engine_object
sp.set_texture(tex);
sp.set_texture_filter(4);                         // mov w1,#0x4  @0x4bfe10
sp.set_flip_v(true);                              // mov w1,#0x1  @0x4bfe30
self.base_mut().add_child(sp);                     // Node::add_child_full
self.<map>.insert(entity_id, sp.clone());
```

`update_sprite` 反而**不建节点**，只算 `set_scale` / `set_position` / `set_visible(true)` /
`set_flip_h` —— 一个"每帧更新"的纯变换函数。

> ⇒ 上一轮 `src/entity_drawer.rs` 开头写的"**不含** `draw_texture_rect` 与 `draw_line`，
> 所以士兵贴图与弹道由别的函数画"这句**对**，但**后半句不完整**：士兵贴图不是"别的函数用
> `draw_texture_rect` 画"，而是**根本不用 `draw()`，用子节点**。弹道仍然不归本模块（见 §21.10）。

### 21.4 `ready`（`0x4b4130`）：1 个信号 + 6 个后端事件

顺序（arm64 `0x4bab44`，逐调用）:

1. `Callable::from_object_method(self, "on_resized")` —— 名长 10
2. `Object::connect("resized", callable)` —— 信号名长 7
   （x86 `0x1c2a7a` / `0x1c2a8e`＝arm64 `0x1a1380` / `0x1a138a`）
3. `strb 1, [self + 0x108]`（x86 `0x4b41be: mov BYTE PTR [rbx+0x108],0x1`）—— 字段名**推断**
4. 6 × `GraphwarBackend::subscribe_to_event`，**按此顺序**：

| # | 事件名 | 长度 | 处理者（`Gd::cast` 后的回调） |
|---|---|---|---|
| 1 | `pos_info_event` | 14 | 位置广播 → 记 `PosInfo` |
| 2 | `life_info_event` | 15 | 存活/死亡 |
| 3 | `entity_removed_event` | 20 | 实体移除 |
| 4 | `skin_graphics_info_event` | 24 | 皮肤贴图 |
| 5 | `face_graphics_info_event` | 24 | 脸贴图 |
| 6 | `hat_graphics_info_event` | 23 | 帽子贴图 |

（6 条在 `.rodata` 里**首尾相接**：arm64 `0x1a1391/…/0x1a13f2`，长度合计 = 区段长。）
6 个 `Gd::cast` + 6 个 `subscribe_to_event` + 2 个 `Gd::from_obj_sys_weak` 一一对应。

### 21.5 `process`（`0x4b4b60`）：每帧的子节点驱动

```text
"show_names" = <某模块对象 +0xa1 的 bool>        // ldrb w9,[x27,#0xa1] @0x4bb748（身份未知）
tick         = <+0x58 的 u32>                    // ldr w8,[x0,#0x58]    @0x4bb824
if !self.ready_flag(+0x108) { 跳过全部 }

for id in pos_manager.get_all_positions() {              // 3b8348 / 0x3b7a78
    let Some((px, py)) = pos_manager.get_position(id) else { continue };
    let alive = life_manager.get_alive(id);

    if alive && show_names {
        // 可见分支
        skin -> get_entity_skin_sprite(id)?  -> update_sprite(s, util, px, py)
        face -> get_entity_face_sprite(id)?  -> update_sprite(s, util, px, py)
        hat  -> get_entity_hat_sprite(id)?   -> update_sprite(s, util, px, py)
        label = get_entity_name_label(id)?
        -> update_name_label(label, util, px, py, alpha = 1.0)   // d2 = 1.0
    } else if alive {
        // 已知名字子节点：藏起来
        label -> set_visible(false)
    } else if show_names {
        // 死亡分支：三个贴图无条件藏、名字按 death_tick 淡出
        skin -> set_visible(false)
        face -> set_visible(false)
        hat  -> set_visible(false)
        label = get_entity_name_label(id)?
        if let Some(dt) = life_manager.get_death_tick(id) {
            let t = tick.saturating_sub(dt);                 // subs + csel lo @0x4bbb30/34
            if t >= 60 { hide(label) }                        // b.hs @0x4bbb3c
            else {
                alpha = max(1.0 + t/(-60.0), 0.0);            // @0x4bbb40..4c
                update_name_label(label, util, px, py, alpha)
            }
        } else { hide(label) }
    }
}

4 × HashMap::retain(...)      // 0x4bbc54 / 0x4bbc60 / 0x4bbc6c / 0x4bbc78，清掉已消失实体的节点
CanvasItem::queue_redraw()    // 0x7e6da0
```

`update_sprite` 内部会 `set_visible(true)`，所以"可见"分支不需要再自己置 `true`；
`process` 里 **5 次 `set_visible` 全是 `false`**（藏）——这一点与"`process` 负责显示"的
直觉相反，值得记下来。

### 21.6 `update_sprite`（`0x4b9530`）：棋盘单位 → 控件像素

入参：`Control::get_size()` 的 `(w,h)`、`get_team_overview()` 的 packed 色、
`Texture2D::get_width()`、棋盘 `(x,y)`。设 `k = w/50`、`s = ±1`（§21.7 的镜像判据）：

```text
position = ( w/2 + s·k·x ,  h/2 − k·y )
scale    = ( (s·k/60)·(128/tex_w) ,  (k/−60)·(128/tex_w) )   ← 2026-11-26 更正（旧式漏了 x 的 k，见 `docs/06` §58）
flip_h   = x > 0.0
```

常量（**逐位**）:

| 量 | x86 槽 / 指令 | arm64 | 值 |
|---|---|---|---|
| `k` 的除数 | `0x1b9fc8`，`divss` @`0x4b9679` | `mov w8,#0x42480000` | `50.0f32` |
| 贴图基准边 | —（向量第 2 lane）`divps` @`0x4b972e` | `movi v1.2s,#0x43,lsl#24` | `128.0f32` |
| x 方向除数 | `0x19d1b0`，`0x4b972e` | `mov w8,#0x42700000` | `60.0f32` |
| y 方向除数 | `0x1baacc`，`divss` @`0x4b9736` | `mov w8,#-0x3d900000` | `-60.0f32` |
| `0.5` | `0x1ba128` | `fmov s2,#0.5` | — |

`128.0` 在 x86 侧**不是一条独立常量**：它躺在 `0x19c634`（前一个 float `0x19c630` = `0.0`、
后一个 `0x19c638` = `0.0`），因为 arm64 那条 `movi` 立即数也要靠一个 4-float 向量承载，
`shufps …,0x55`（`0x4b9741`）把 lane1 广播出来。**只按"槽里第一个 float"读会读到 0.0。**

`scale.y` 天然为负 ⇒ Godot 屏幕 y 向下、棋盘 y 向上，和 `position.y` 里的减号是同一个翻转。

### 21.7 名字标签：`update_name_label`（`0x4b9810`）与死亡淡出

镜像判据（`update_sprite` 与 `update_name_label` **各算一遍、算式相同**）：

```text
mirror = ((c & 0x101) == 0x100)                     // 绿置位且红不置位
       | ((c & 0x10000) == 0 && (c >> 24) != 0)     // 蓝不置位且 alpha != 0
s = mirror ? -1.0 : +1.0
```

布局（`w,h` = 标签自身 `get_size`；`mw,mh` = `get_minimum_size`；`k = w/50`）：

```text
cx    = w/2 + s·k·x − mw/2
cx'   = max(cx, 0)                              // fcmp/fcsel mi @0x4bf7b4
x_pos = if mw + cx' > w { w − mw } else { cx' } // fcmp @0x4bf7d8（上界）
base  = (h/2 − k·y) + k·(−1.5) − mh/2
alt   = base + (k·1.75 + mh/2)
y_pos = if base < 0 { alt } else { base }       // fcmp/fcsel mi @0x4bf7ec
```

然后 `set_modulate(Color(1,1,1, alpha))` → `set_position_full(x_pos, y_pos, false)`
→ `set_visible(true)`。`alpha` 是第 3 个 `f64` 实参，**只进 modulate**，不影响位置。

⚠️ 注意 `alt` **没有再夹一次**：`base < 0` 只是换一支，`alt` 本身仍可为负
（`w=h=500/300, mw=80, mh=40, y=20` ⇒ `base = −85`、`alt = −47.5`）。

死亡淡出（`process` 内联，不在 `update_name_label` 里）：

```text
t     = tick.saturating_sub(death_tick)     // 0x4bbb30 subs / 0x4bbb34 csel lo
if t >= 60 { 藏 }                            // 0x4bbb38 cmp #0x3c / 0x4bbb3c b.hs
alpha = max(1.0 + t/(−60.0), 0.0)            // 0x4bbb40 ucvtf / 44 fdiv / 48 fadd / 4c fmaxnm
```

`−60.0` 是 **`f64`** 位型 `0xC04E000000000000`（`mov x8,#-0x3fb2000000000000` @`0x4bb850`），
与 §21.6 那个 `f32` `−60.0`（`0xC2700000`）**不是同一条常量**，只是数值相等。

### 21.8 `draw_offset_triangle`（`0x4b9a70`）＝ `draw()` 里的箭头

**这就是上一轮代码里那个"匿名包装 `0x4b9a70`"的真名。** 它画一个图元：

`Object::call("draw_polygon", [PackedVector2Array, PackedColorArray])`

* 方法名 `"draw_polygon"` 长 12：x86 `0x1c2bad` / `mov ecx,0xc` @`0x4b9d41`，
  arm64 `0x1a14a9` / `mov w2,#0xc` @`0x4bfa94`。参数个数 2（`mov r9d,0x2`）。
* 顶点：`P0 = C + r·(cosθ,sinθ)`、`P1 = C + (r+0.5)·(cos(θ+c₂),sin(θ+c₂))`、
  `P2 = C + (r+0.5)·(cos(θ+c₁),sin(θ+c₁))`。`c₁ = +0.20943951023931953`（x86 槽 `0x19fb68`，
  `addsd` @`0x4b9ac0`）、`c₂ = −0.20943951023931953`（槽 `0x19fc80`，`addsd` @`0x4b9b74`）——
  **两个独立槽**，不是取同一个值的相反数。`r += 0.5` 用 `0x19f6d0`（`addsd` @`0x4b9b5c`）。
* 颜色：同一个 `Color` **push 3 份**（x86 `movupd xmm0,[r14]` @`0x4b9c1e/0x4b9c3c/0x4b9c5c`）。

⇒ 既有 `arrow_head` / `arrow_primitives` 的**几何与着色结论一条都不用改**，
本轮只是把名字补上，并把 `arrow_primitives(inp) == 3 × offset_triangle(...)` 写成断言。

### 21.9 与既有 `draw` 结论有无冲突

**没有。** 逐条对账：

| 既有结论（上一轮） | 本轮 | 结果 |
|---|---|---|
| 段角 `A0=V/120`、`±2π/3`、`±4π/3` | 未重解（不在 10 个里） | 不动 |
| 半径 = `f32(radius)×1.5` | 未重解 | 不动 |
| 箭头 = 向心三角，`±12°`、外沿 `r+0.5` | 本轮由 `draw_offset_triangle` 独立复核，逐条相同 | **互证** |
| 颜色 = packed `/255`，3 份同色 | 本轮确认 `draw_polygon` 侧也是 3 份同色 | **互证** |
| `draw` 不含 `draw_texture_rect` / `draw_line` | 仍然不含（全函数体再核过一遍） | 一致 |
| "士兵贴图与弹道由别的函数画" | 士兵贴图**不是**别的函数画的，是**子节点**；弹道仍不归本模块 | **补全**（不是矛盾） |

唯一需要"改口"的是措辞：那句话把"别的函数画"暗示成"别处也是 `draw_*` 图元"，
实际是"**根本不是图元，是节点**"。已在 `src/entity_drawer.rs` 的模块头就地改写。

### 21.10 诚实清单（**未知**）

1. `process` 里"要不要画名字"那个 `bool` 取自某个模块对象的 `+0xa1`
   （`ldrb w9,[x27,#0xa1]` @arm64 `0x4bb748`）——**哪个模块、字段真名 = 未知**。
2. 4 次 `HashMap::retain` 的谓词只看得出是"清掉已消失实体的节点"，
   **"消失"的判据 = 未知**。
3. `process` 里有一个 `TimeProbe`（`Instant::now` / `elapsed` / `std::io::_print`）
   ⇒ 开了帧耗时打印，**格式串未解**（只看到一句 `: dt:` 片段 `0x1918de`）。
4. 4 个 `HashMap` 的字段名（只有偏移：`0xa8` / `0xc0` 等）= **推断**。
5. `ready` 之后 `+0x108` 那个 `bool` 的真名（写成"已就绪"）= **推断**。
6. `SPRITE_TEXTURE_FILTER = 4` 的**数值**是观测（`mov w1,#0x4`），
   "4 == Godot 的 `TEXTURE_FILTER_LINEAR_WITH_MIPMAPS`" 是查文档得来的 = **推断**。
7. **弹道（`draw_line`）不在本模块**。上一轮已扫过全 GOT 表，本轮 `process` / `draw` 的
   直接调用表里也没有画线原语 ⇒ 仍在别的模块（`graphwar_plane` / `graphwar_effect_manager`
   候选，**本轮未证，不替人选**）。

### 21.11 落码清单

| 原版 | 落在 `src/entity_drawer.rs` | 覆盖程度 | 档位 |
|---|---|---|---|
| 10 个方法的地址 | `ENTITY_DRAWER_FUNCS`（名字 + x86 vaddr + arm64 `st_size`） | 10/10 | 观测 |
| `IControl::init` | `ENTITY_DRAWER_INIT_ADDR` = `0x4b3ff0` | 1 | 观测 |
| `ready` 的 1 信号 + 6 事件 | `RESIZED_SIGNAL` / `RESIZED_HANDLER` / `READY_EVENTS` / `READY_FLAG_OFFSET` | 全 | 观测（字符串 + 长度 + 顺序） |
| 子节点树 | `EntityChildNode` / `ENTITY_CHILD_NODES` / `NAME_LABEL_SCENE` / `SPRITE_TEXTURE_FILTER` / `SPRITE_FLIP_V` | 4 类节点 | 观测 |
| 镜像判据 | `team_mirror` / `team_mirror_sign` | 全 | 观测（逐条立即数） |
| `update_sprite` | `sprite_transform` / `SpriteTransform` / 4 个常量 | 全 | 观测 |
| `update_name_label` | `name_label_layout` / `NameLabelLayout` / `PIXELS_PER_UNIT_DIVISOR` | 全 | 观测 |
| 死亡淡出 | `death_alpha` / `DEATH_FADE_TICKS` / `DEATH_FADE_DIVISOR` | 全 | 观测 |
| `draw_offset_triangle` | `offset_triangle`（+ 既有 `arrow_head`） | 全 | 观测 |
| 未知 | `UNKNOWNS`（5 条） | — | 未知 |

`tests/entity_drawer.rs`：既有 11 个测试**一条未改**，新增 8 个（共 19）。
按 `AGENTS.md` §0.2，这些条数**是回归保护，不是复原证据**。

---

## 22. `player_showcase.rs` 规格（本轮新增：4 个方法体 / 10 个函数 / 三层贴图 + 档案字段）

> **本节解决什么**：`player_showcase` 是 12 个 GDExtension 类里**名字最容易被想歪**的一个
> ——"showcase"听着像主菜单的装饰，实际是**玩家名片预览**：一行名字输入框 + 三层贴图
> （皮肤 / 脸 / 帽子）拼出来的头像。本节把它的**10 个函数、18 个 panic 锚、
> 4 个方法体、档案字段偏移、三次绘制的五个实参**全部钉下来。
>
> **地址口径**：一律 **ELF 虚地址**（`objdump` 口径）。Ghidra/REA 地址 = 本值 + `0x100000`（只加一次）。
> 引用的 **arm64** 地址只用于**定名**（2.0.60 的 Android 构建没 strip），绝不当 x86 用。
> 落码：`src/player_showcase.rs`；验收：`tests/player_showcase.rs`（22 条，全部是回归保护）。

### 22.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 它是什么 | **角色外观预览**：`PlayerNameLineEdit`（名字）+ 皮肤/脸/帽子三层贴图 | **观测** |
| 方法体 | 只有 **4 个**：`ready` / `on_text_change` / `process` / `draw`（其余 6 个是 gdext 生成物） | **观测**（arm64 `.symtab`） |
| 画什么 | 三次 `CanvasItem::draw_texture_rect_full`，**不是**多边形 / `draw_circle` / `draw_rect` | **观测** |
| 分层顺序 | **皮肤 → 脸 → 帽子**（后画的压在上面） | **观测**（三次绘制与三次取图配对） |
| 矩形 | `Rect2(0, 0, Control::get_size())` —— 铺满整个控件矩形，**不居中、不裁成正方形** | **观测**（x86 `0x4e5cc3`/`0x4e5ccf`/`0x4e5cd8`） |
| 颜色 | `modulate` 恒为 `.rodata 0x19ed00` = `Color{1,1,1,1}`；`tile=false`、`transpose=false` | **观测** |
| 跟 `graphwar_color_manager` 的关系 | **没有关系**（有界否定，见 §22.9） | **观测** |
| 它读的档案 | 根节点 `+0x16a8` 的 `GraphwarPlayerConfig`：名字 `+0x00`、皮肤 `+0x60`、脸 `+0x78`、帽 `+0x90`、变更计数 `+0xa8` | **观测**（字段名是推断） |
| 它读的贴图源 | 根节点 `+0x16a0` 的 `GraphwarTextureLoader`：三张 HashMap 在 `+0x158`/`+0x188`/`+0x1b8`（间距 `0x30`） | **观测** |
| 它自己的状态 | **只有一个 `u32`**：上次看到的变更计数，偏移 `+0x18` | **观测**（字段名推断） |
| 还缺什么 | `__default_virtual_call` / `class_id` 的 x86 地址；两个 `#[godot_api]` 块各注册了什么；`ready` 为什么取两次同一个节点 | 未知（§22.11） |

### 22.2 名字从哪来：TSV 的 7 行里有 4 行是硬锚

```bash
awk -F'\t' '$1=="player_showcase"' fixtures/name_to_addr.tsv
```

| 方法 | x86 | TSV 判定 | 本节处理 |
|---|---|---|---|
| `draw` | `0x4e5400` | 唯一锚（**7 个**双向唯一 Location，展示锚 `src/player_showcase.rs:72:129`） | **采用** |
| `ready` | `0x4e6480` | 唯一锚（4 个，`:18:129`） | **采用** |
| `process` | `0x4e68f0` | 唯一锚（2 个，`:59:133`） | **采用** |
| `on_text_change` | `0x4efd70` | 唯一锚（2 个，`:31:129`） | **采用** |
| `__register_constants` | 4 候选 | 歧义 | 定到 **`0x4e12e0`**（§22.3，**推断**） |
| `__default_virtual_call` | — | 未知 | 不落地 |
| `class_id` | — | 未知 | 不落地 |

**两条"未知"是真未知，不是没找**：这两个函数**一个 `panic::Location` 都不引用**
（`__default_virtual_call` 是 156 字节的薄壳，`class_id` 是 56 字节的 `once` 读取），
`src/player_showcase.rs` 的 18 个 Location 已经**全部**被另外 10 个函数占满
（21 条指令级引用点 = `fixtures/module_map.tsv` 的 `refs=21`，`functions=10` 也对得上）
⇒ 这两个函数只能靠跨架构指纹落，本轮**没有**做（登记在 `src` 的 `UNKNOWNS` 与冲突表里）。

**为什么 4 条"唯一锚"可信**：`Location` 是编译期常量 `{file, line: u32, col: u32}`（24 字节），
与指令集无关。两侧的 `(file,line,col)` 集合**逐条相同**（`only-arm` / `only-x86` 都为空），
于是 10 个函数在两侧是**双射**——不是靠"函数大小相近"配的。
⚠️ 顺便记一条反例：`draw` 的 x86/arm64 字节比是 **1.59**（3264/2652），
远高于别处记的 1.03–1.07；原因很明确：**x86 把三个取贴图函数内联进了 `draw`**
（`0x4e5717..0x4e5c69` 三段 inlined SwissTable 查表），arm64 则保留成 `bl`。
所以"大小相近"既不是必要条件也不是充分条件。

### 22.3 10 个函数（**观测**；x86 地址 + 两侧字节数 + 角色）

| # | x86 | Ghidra 跨度 | 真实字节 | arm64 | arm B | 角色 | 锚 |
|---|---|---|---|---|---|---|---|
| 1 | `0x4e1160` | 384 | — | `0x43c1bc` | 400 | `__register_methods` | `27:1` |
| 2 | `0x4e12e0` | 384 | — | `0x43c34c` | 400 | `__register_constants`〔推断：左右序〕 | `27:1` |
| 3 | `0x4e5400` | 4224 | **3264** | `0x43fe7c` | 2652 | **`IControl::draw`** | 7 条 |
| 4 | `0x4e6480` | 1136 | — | `0x4408d8` | 1108 | **`IControl::ready`** | 4 条 |
| 5 | `0x4e68f0` | 656 | — | `0x440d2c` | 656 | **`IControl::process`** | 2 条 |
| 6 | `0x4e87d0` | 416 | — | `0x442adc` | 428 | `__inner_init` | `27:1` |
| 7 | `0x4e8970` | 432 | — | `0x442e80` | 448 | `__inner_init` | `27:1` |
| 8 | `0x4e8b20` | 592 | — | `0x443040` | 512 | `__inner_init` | `37:1` |
| 9 | `0x4e8d70` | 528 | — | `0x442c88` | 504 | `#[derive(GodotClass)]` 生成 | `9:10` |
| 10 | `0x4efd70` | 672 | — | `0x448d10` | 704 | **`on_text_change`** | 2 条 |

两处**必须记住的坑**：

* **`0x4e5400` 的真实边界是 `0x4e60bf`**（收尾 `ret` 在 `0x4e60be`），
  `0x4e60bf..0x4e6476` 是**外置冷路径**（`lea "Upcast failed…"(47)` + `core::result::unwrap_failed`），
  Ghidra 因为后面没有新起点把这 240 字节并进了 `draw` 的跨度 ⇒ **跨度 ≠ 函数体**。
* `__register_constants` 那 4 个候选（`0x4e1160`/`0x4e12e0`/`0x4e87d0`/`0x4e8970`）**全部是真函数**，
  它们是**同一个** `#[godot_api]` 块的 4 个生成物。两个 `__register_*` 的 x86 跨度都是 384、
  arm64 都是 400 ⇒ **大小区分不开**，只能按 arm64 符号表的地址序对应 ⇒ 记 **推断**。

### 22.4 18 个 Location → panic 种类（**本节最强的一条证据**）

每个 `(line, col)` 通向一个**具体的 panic 出口**，而 panic 的种类能从被调符号直接读出来
（`core::option::unwrap_failed` / `core::cell::panic_already_borrowed` /
`core::cell::panic_already_mutably_borrowed` / `core::result::unwrap_failed`）。
⇒ `(line, col)` → "这一行在干什么"是**可证**的，不是从行号猜的：

| `(line:col)` | 引用指令（x86） | 归属 | panic 种类 | 说明 |
|---|---|---|---|---|
| `9:10` | `0x4e8f00` | `0x4e8d70` | 样板 unwrap | `#[derive(GodotClass)]`（col 10 = `GodotClass` 的 G） |
| `18:129` | `0x4e67d7` | `0x4e6480` | `Option::unwrap` | 取 `"GraphwarRootNode"` |
| `21:132` | `0x4e684d` | `0x4e6480` | `Option::unwrap` | 取 `"PlayerNameLineEdit"` |
| `22:47` | `0x4e685c` | `0x4e6480` | **共享**借用冲突 | 读档案名字 |
| `27:1`×4 | `0x4e125b`/`0x4e13db`/`0x4e88ed`/`0x4e8aa1` | 1/2/6/7 | 样板 unwrap | `#[godot_api]` 块 A |
| `31:129` | `0x4eff14` | `0x4efd70` | `Option::unwrap` | `on_text_change` 取 root |
| `33:23` | `0x4eff61` | `0x4efd70` | **独占**借用冲突 | `bind_mut()`（计数置 `-1`） |
| `37:1` | `0x4e8ce6` | `0x4e8b20` | 样板 unwrap | `#[godot_api]` 块 B |
| `52:132` | `0x4e686b` | `0x4e6480` | `Option::unwrap` | **第二次**取名字输入框（连线用） |
| `59:133` | `0x4e6ad8` | `0x4e68f0` | `Option::unwrap` | `process` 取 root（列比另外三处多 4） |
| `62:41` | `0x4e6b1d` | `0x4e68f0` | **共享**借用冲突 | 读档案计数 |
| `72:129` | `0x4e60f4` | `0x4e5400` | `Option::unwrap` | `draw` 取 root（**在冷路径里**） |
| `76:38`/`77:38`/`78:37` | `0x4e618e`/`0x4e55f0`/`0x4e619d` | `0x4e5400` | 共享借用 | 皮肤 / 脸 / 帽子的 `String` clone |
| `80:39`/`81:39`/`82:38` | `0x4e61ac`/`0x4e61bb`/`0x4e61ca` | `0x4e5400` | 共享借用 | 三个取贴图调用 |

**列号签名是本节最漂亮的一条判别式**：两组三行里，**第三行都比同组另两行少 1 列**
（`78:37` 对 `76:38`/`77:38`；`82:38` 对 `80:39`/`81:39`）。
少 1 的原因可证：`hat`(3) 比 `skin`/`face`(4) 少一个字符，
`get_hat_texture`(15) 比 `get_skin_texture`/`get_face_texture`(16) 也少一个字符。
⇒ "78 行是帽子、82 行是取帽子贴图"是**推出来的**。这条被写进
`borrow_column_signature()` / `group_column_shortfall()` 并由测试对拍
（`hat_lines_are_one_column_shorter`）。

⚠️ 唯一一条 `Result::unwrap`（消息 47 字节 = `"Upcast failed. This is a bug; please report it."`）
用的是 **gdext 自己文件**里的 Location（x86 `.data.rel.ro 0x853ce8`），
所以本文件的 18 个 Location 里**一条都没有**这个种类（`check_rtti` 的失败口）。

### 22.5 `ready`（`0x4e6480`，1136 B）

```text
44092c  self.base()                      → Gd<PlayerShowcase>
44095c  get_node_by_name(:<root>, "GraphwarRootNode", 16).expect(…)
44097c  root.bind()                      → 共享借用（cell+0x10 +1）
4409b4  self.base()                       （重建一遍 Gd）
440a24  get_node_by_name::<LineEdit>(…, "PlayerNameLineEdit", 18).expect(…)   ← 第一次
440a38  check_rtti("upcast_ref", 10)     ← gdext 固定的 10 字节串，**不是**类名
440a5c  ldp x1,x2,[cell+0x20]            ← 档案名字的 (ptr,len)
440a6c  LineEdit::set_text(名字)
440b04  get_node_by_name::<LineEdit>(…, "PlayerNameLineEdit", 18).expect(…)   ← 第二次
440b40  Callable::from_object_method(self, "on_text_change", 14)
440b58  Object::connect(编辑框, "text_changed", 12, callable)
```

* 三条字面量在 `.rodata` 里**首尾相接**：`0x1c42ed`(18) → `0x1c42ff`(14) → `0x1c430d`(12)。
* **取两次同一个节点是事实**（两个不同的 `get_node_by_name::<LineEdit>` + 两个不同的
  Option unwrap Location `21:132` / `52:132`），不是抄错；**为什么**取两次未知（§22.11）。
* `.expect()` 失败 = **panic**（原版没有"找不到节点就静默跳过"的路径）。

### 22.6 `on_text_change`（`0x4efd70`，672 B）

```text
448d9c  get_node_by_name(:<root>, "GraphwarRootNode", 16).expect(…)
448dbc  root.bind_mut()                  → **独占**借用（cell+0x10 = -1）
448e08  String::from(GString)            ← 新名字
448e14  释放 载荷+0x00 的旧 String（__rust_dealloc）
448e30  写 载荷+0x00 的 (cap,ptr,len)
448e3c  GraphwarPlayerConfig::save(&载荷.名字)
448e40  [载荷+0xa8] += 1                 ← **变更计数 +1**（在 save 之后）
```

⇒ **先存档、再加计数**：`save()` 拿到的已经是新名字，但计数在返回之后才变，
所以同一帧的 `process` 还看不到变化。

### 22.7 `process`（`0x4e68f0`，656 B）

```text
440d6c  CanvasItem::is_visible_in_tree()  ; false ⇒ **直接返回**（连档案都不碰）
440de0  get_node_by_name(:<root>, "GraphwarRootNode", 16).expect(…)
440e00  root.bind()                       → 共享借用
440e48  w21 = [载荷+0xa8]                 ← 档案的变更计数
440e4c  w8  = [self+0x18]                 ← 自己的上一份
440e50  cmp / b.eq → 相等就结束
440e64  base_mut() + CanvasItem::queue_redraw()
440e8c  [self+0x18] = w21                 ← **重画之后**才写回
```

⇒ 本类**只有一个 `u32` 字段（`+0x18`）**。初值 `0` 与 `GraphwarPlayerConfig::new`
里 `str wzr,[sp,#0xa8]` 一致 ⇒ 刚进场景不重画。
计数在三个地方被 `+1`：`on_text_change`、`set_skin`、`set_face`、`set_hat`
（后三个在 `graphwar_player_config.rs`，不在本模块）⇒ **任何外观变化都会让预览重画**。

### 22.8 `draw`（`0x4e5400`，真实 3264 B）

```text
4e5488  get_node_by_name(:<root>, "GraphwarRootNode", 16).expect(…)   （锚 72:129）
        root.bind()                       → 三次 String clone（皮肤/脸/帽，锚 76/77/78）
        loader.bind()                     → 三次取贴图（锚 80/81/82）
4e5cbd  Control::get_size()               → (s0,s1)
4e5cc3  Rect2.position = (0,0)            ← 原点清零，**不居中**
4e5ccf  Rect2.size     = (s0,s1)          ← 铺满整个控件矩形
4e5d2d  modulate = .rodata 0x19ed00 = Color{1,1,1,1}
4e5d77  draw_texture_rect_full(#1)  皮肤   tile=false(ecx=0) transpose=false(r9d=0)   [GOT 9bc248]
4e5ea9  draw_texture_rect_full(#2)  脸     同上
4e5faf  draw_texture_rect_full(#3)  帽子   同上
```

五个实参逐个可指（arm64 同形，`0x4402b0`/`0x44037c`/`0x440444`）：

| 实参 | 值 | 判据 |
|---|---|---|
| `texture` | `Some(t)` 才画 | `Option` 的 tag 判别（arm64 `cmp x24,#1`） |
| `rect` | `Rect2(0, 0, get_size())` | 上面的 `4e5cc3`/`4e5ccf` |
| `tile` | `false` | `xor ecx,ecx` / `mov w3,wzr` |
| `modulate` | `Color{1,1,1,1}` | `.rodata 0x19ed00` / `fmov v0.4s,#1.0` |
| `transpose` | `false` | `xor r9d,r9d` / `mov w5,wzr` |

⚠️ `0x19ed00` 与 §19.7（`GraphwarLongPressAnimation::draw` 第 2 次绘制）**同一个地址**
—— 两个模块共用一个"白"。
缺贴图的那层**不画、也不补占位图元**（`draw` 里没有 `draw_rect`/`draw_circle`/`draw_string`）。

### 22.9 它读谁：根节点的两个"持有单元"，以及它跟颜色表**无关**

`GraphwarRootNode` 上两个**指针→单元**字段（单元 = `RcInner{strong,weak,RefCell{borrow,value}}`，
所以 `[单元]`=强引用计数、`[单元+0x10]`=借用计数、`[单元+0x18]`=载荷）：

| 偏移 | 内容 | 写者（全 `.text` 唯一） | 谁读 |
|---|---|---|---|
| `+0x16a0` | `Rc<RefCell<GraphwarTextureLoader>>`（贴图缓存） | `<GraphwarRootNode as INode>::init`（arm64 `0x39a44c`） | 本模块 `draw`；另有 `EntityDrawer::draw`、`GraphwarSetupControl`、`GraphwarFunctionInput`、`GraphwarLanVBox`、`GraphwarPlayerScreenControl::skin_button_pressed` |
| `+0x16a8` | `Rc<RefCell<GraphwarPlayerConfig>>`（玩家档案） | 同一个 `init`（arm64 `0x39a450`） | 本模块 4 个方法；`GraphwarRootNode` 的 `process_button_pressed`/`purchase_confirmed`/`purchase_denied` |

判据是**穷举写点**：`.text` 里 `str [+0x16a0]` / `str [+0x16a8]` **各只有一条**，
都在 `<GraphwarRootNode as INode>::init`（arm64 `0x399dd0`）里。

⚠️ **就地更正**：本节第一稿把这两条 `str` 记成 `GraphwarRootNode::ready`——
原因是扫描脚本把过长的 trait impl 符号名截断到 95 字符，`…::re_expor` 之后看不见了。
按符号边界复核（`ranges_from_symtab` 的前驱起点）后是 **`INode::init`**，
语义也更合理：两个单元在节点构造时建好，`ready` 不可能是唯一写者。

**`GraphwarPlayerConfig` 的布局**（档位：偏移=观测，字段名=推断）：

| 偏移 | 类型 | 内容 | 证据 |
|---|---|---|---|
| `+0x00` | `String` | **名字** | `on_text_change` 覆盖 `+0x00..0x18`；`ready` 把 `+0x08`/`+0x10` 当 `(ptr,len)` |
| `+0x18` | `String` | "原始"皮肤（`lock()` 写 `yellow`） | `lock()` 里 `str x8,[x19,#0x18]` |
| `+0x30` | `String` | "原始"脸（`lock()` 写 `regular_eyes`） | 同上，12 字节字面量 |
| `+0x48` | `String` | "原始"帽（`lock()` 写 `soldier_helmet`） | 同上，14 字节字面量 |
| `+0x60` | `String` | **皮肤**（当前） | `set_skin` 的 `ldr x1,[x21,#0x60]!` + `str q0,[x21]` |
| `+0x78` | `String` | **脸** | `draw` 的第二个 `(ptr,len)` 对 |
| `+0x90` | `String` | **帽子** | `draw` 的第三个 `(ptr,len)` 对 |
| `+0xa8` | `u32` | **变更计数器**（`new` 清 0；四处 `+1`；`process` 轮询） | arm64 `0x448e40..0x448e54` |
| `+0xac` | `bool` | 锁定/标记位（`lock()` 写 0，`set_skin` 读它） | `ldrb w8,[x0,#0xac]` |

**`Rust String` 在本二进制里是 `(cap, ptr, len)`**（24 字节）——**不是**常见的 `(ptr, cap, len)`：
* 释放序：`on_text_change` 里 `ldr x1,[x19,#0x18]!`（非零才释放）+ `ldr x0,[x20,#0x20]`
  → `__rust_dealloc(x0, x1, 1)` ⇒ `x1` 是 size/cap、`x0` 是 ptr；
* 使用序：`ready` 把 `+0x08`/`+0x10` 当 `(ptr,len)` 传给 `set_text`。
若照搬常见布局，`skin` 的 `len` 会被读成 `cap`。

**三个默认外观名**（`GraphwarPlayerConfig::new` 的字面量，arm64 `0x39152c..0x3915a4`）：

```text
skin = "yellow"           (6)
face = "regular_eyes"     (12)
hat  = "soldier_helmet"   (14)
```

**`GraphwarTextureLoader` 三张表**（间距 `0x30`，每张一个 `HashMap<String, Gd<Texture2D>>`）：

| 外观 | getter（arm64） | 表控制字节 | hasher | 桶/掩码 |
|---|---|---|---|---|
| 皮肤 | `get_skin_texture` `0x40c1cc` | `+0x168` | `+0x170` | `+0x150` |
| 脸 | `get_face_texture` `0x40c0a4` | `+0x198` | `+0x1a0` | `+0x180` |
| 帽子 | `get_hat_texture` `0x40bf7c` | `+0x1c8` | `+0x1d0` | `+0x1b0` |

### 22.9.1 与 `graphwar_color_manager` 的关系：**没有**（有界否定）

本模块 10 个函数的**具名被调者穷举**如下（arm64 `.symtab` 逐条给出，`CALLEES`）：
`get_node_by_name` / `RawGd::bind` / `RawGd::bind_mut` / `Gd::from_obj_sys_weak` /
`Gd::owned_cast` / `RawGd::check_rtti` / `Control::get_size` /
`CanvasItem::draw_texture_rect_full` / `CanvasItem::is_visible_in_tree` /
`CanvasItem::queue_redraw` / `GraphwarTextureLoader::get_skin_texture` /
`GraphwarPlayerConfig::save`。

* 里面**没有**任何 `GraphwarColor` / 颜色表 / 队色 / 段位函数；
* 三次绘制的 `modulate` 是**纯白常量**（`0x19ed00`），不做任何乘法；
* 玩家颜色 / 段位的落点是 `graphwar_player_screen_control` 等别的模块，
  **不经过** `player_showcase`。

⇒ "玩家名片按玩家颜色染色"这个猜想在本构建里**没有证据**；如果要染色，
染色发生在该控件的 GDScript 侧（场景里给 `modulate`），Rust 侧不参与。

### 22.10 与 `client/` 仿制实现的出入（**登记，不改 `client/`**）

⚠️ 按 `AGENTS.md` §0 第 4 条：`client/` 是**改写**，不是原版源码；下面只登记差异，
**本轮不动 `client/`**。

| # | `client/src/play/player_showcase.gd` | 原版（本节证据） | 影响 |
|---|---|---|---|
| 1 | `side = min(size.x, size.y)`，再**居中**成正方形 | `Rect2(0,0,get_size())`——**不裁、不居中** | 容器非 1:1 时两者不同。原版靠外层 `AspectRatioContainer` 保证方形（与 `docs/129` §1.3 的 46.875% 实测一致）；缺的证据：原版 `.tscn` 里这个容器是否恒为 1:1 |
| 2 | `draw_texture_rect(tex, rect, false)`（4 参） | `draw_texture_rect_full(tex, rect, false, WHITE, false)`（5 参） | **等价**（默认 modulate 就是白、transpose=false），但 API 不同 |
| 3 | `set_look(int(p.skin), int(p.face), int(p.hat))`，图标名 `skin_%d` | 原版用**字符串键**（`"yellow"`/`"regular_eyes"`/`"soldier_helmet"`）查三张 HashMap | 客户端的"整数下标 → 名字"映射是**自造**的（映射表在 `docs/17-resources.md`，与本模块无关） |
| 4 | 由 GDScript 显式 `_showcase.queue_redraw()` | 原版 `process` **轮询变更计数**（`+0x18` vs 档案 `+0xa8`）+ 可见性闸门 | 原版连 `set_skin/set_face/set_hat` 也会自动触发重画；客户端靠调用点自觉 |
| 5 | 名字输入框在 `player_screen.gd` 里**动态创建**（`LineEdit.new()`，`max_length = 12`） | 原版按**名字**从根节点找 `PlayerNameLineEdit`（`get_node_by_name`），且它自己 `connect("text_changed")` → **Rust** 的 `on_text_change` → 写档案 + `save()` | 客户端把"改名"写进 GDScript；原版写进 `GraphwarPlayerConfig` 并落盘。`max_length = 12` 在 Rust 侧**没有**证据 |
| 6 | 找不到节点只报错 | `.expect()` ⇒ **panic** | 原版没有"优雅降级"这条路 |

真正需要**改 `client/`** 的两条（留给后续轮次，不在本轮范围）：
第 1 条（改成铺满整个矩形）与第 4 条（改成让 Rust 侧轮询计数器）。

### 22.11 本节没解出来的（照实写）

| 缺口 | 缺什么证据 |
|---|---|
| `__default_virtual_call`（arm64 156 B）与 `class_id`（arm64 `0x438088`，56 B）的 x86 地址 | 两条都**不引用任何 Location**；`class_id` 的 `CLASS_ID` 静态槽（arm64 `0x8b40b0`）在 x86 的地址也没解 |
| 两个 `#[godot_api]` 块（行 27 / 行 37）各注册了什么 | 块 27 有 4 个生成物（2 个 `__register_*` + 2 个 `__inner_init`），块 37 只有 1 个；哪一个是 `#[func]`、哪一个是 `#[signal]`/属性，静态分不出（缺：注册闭包写进 `.data.rel.ro` 的 `(名字,len)` 表项） |
| `ready` 为什么**取两次** `PlayerNameLineEdit` | 两个 unwrap 是事实；中间那 30 行源码（行 23–51）里到底是什么，静态只能看到"取 → set_text → 再取 → connect" |
| `draw` 里 6 个借用点与源码行的**一一对应** | 能证明两组各三次、且每组第三行是帽子（列号少 1）；但"哪一次借用配哪一行"缺（x86 把 `bind` 内联后没有独立调用点） |
| 类名字面量 `PlayerShowcase` 的 `.rodata` 地址与长度 | 注册闭包里没有可自校验的 `(类名ptr, 类名len)` 立即数对；`check_rtti` 拿到的 10 字节串是 gdext 固定的 `"upcast_ref"`，**不是**类名 |
| 四个字段的**源码标识符** | 偏移与读写指令都钉住了；名字是按 `set_skin/set_face/set_hat` 与默认字面量推的。`+0x18`/`+0x30`/`+0x48` 三槽的语义也未定 |
| 原版 `.tscn` 里 `PlayerShowcase` 外层是不是恒 1:1 的 `AspectRatioContainer` | 缺 `.tscn` 文本（`AspectRatioContainer` 只在客户端仿制品里出现过） |

### 22.12 复现（不依赖本节结论，任何人可重跑）

```bash
SO=.reference/steam/2026-08-28/libgraphwarrust.so          # sha256 9a538115…
ARM=.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so   # 2.0.60，**未 strip**

# 1) 真名与真边界（x86 被 strip，arm64 没有）
readelf -sW $ARM | c++filt | grep player_showcase

# 2) 10 个函数 + 18 个 Location 的双射（工具自己做两侧一对一判定）
../.venv/bin/python tools/name_bridge.py module player_showcase

# 3) 四个方法体逐条（x86 用 objdump；arm64 要 llvm-objdump 才有符号名）
objdump -d -M intel --start-address=0x4e5400 --stop-address=0x4e60bf $SO
llvm-objdump -d --no-show-raw-insn --demangle \
  --start-address=0x43fe7c --stop-address=0x4408d8 $ARM

# 4) 「写者唯一」：扫 .text 里 disp ∈ {0x16a0,0x16a8} 的写指令
#    → 各 1 条，都在 <GraphwarRootNode as INode>::init（arm64 0x39a44c / 0x39a450）
```

### 22.13 落码清单

| 原版 | 落在 `src/player_showcase.rs` | 覆盖程度 | 档位 |
|---|---|---|---|
| 10 个函数（名/地址/两侧字节/角色/锚） | `OrigFn` / `FUNCTIONS` / `function_at` / `by_role` / `total_anchor_sites` | 10 条（跨度为 Ghidra 起点表，`draw` 另给真实 3264） | 观测 |
| arm64 真名与真边界 | `ARM64_SYMS` / `arm_sym` / `arm_size_of` / `arm_of` / `ARM64_VIRTUAL_FN` | 12 + 3 条 | 观测 |
| 18 个 Location → panic 种类 | `LocAnchor` / `LOCATIONS` / `locations_of` / `borrow_sites_of` / `borrow_column_signature` | 21 条指令级引用点、18 条去重 | 观测 |
| 节点名 / 方法名 / 信号名 | `NODE_ROOT`…`SIGNAL_TEXT_CHANGED_LEN` / `LITERAL_RUN` / `literal_pair_ok` / `node_name_ok` | 4 条 `(ptr,len)` 全自校验 | 观测 |
| 根节点两个持有单元 | `ROOT_PLAYER_CONFIG` / `ROOT_TEXTURE_LOADER` / `ROOT_UNIT_WRITERS` / `root_unit_writer` | 写者唯一 | 观测 |
| 档案布局与 `String` 三字序 | `CFG_*` / `StringLayout` / `DEFAULT_*` / `UNIT_PAYLOAD` / `UNIT_BORROW` | 偏移全给，字段名推断 | 观测 / 推断 |
| `ready` / `on_text_change` / `process` / `draw` | `READY_PLAN` / `on_text_change_effect` / `Showcase` / `ProcessOutcome` / `DrawCall` / `draw_plan` / `DRAW_ORDER` | 四个方法体的判定与算术全覆盖 | 观测（引擎 API 名 = 观测，见 §22.8） |
| 与颜色表无关 | `CALLEES` / `touches_color_manager` | 有界否定 | 观测 |
| TSV 冲突 | `NAME_BRIDGE_CONFLICTS` / `conflict` | 3 条 | 观测 / 推断 |
| 未知 | `UNKNOWNS`（6 条）/ `DOC_SECTIONS` / `REPRO` | — | 未知 |

`tests/player_showcase.rs`（22 条）的断言都是**回归保护**；每条右侧的真值要么是
指令立即数、要么是 `.rodata` 比特、要么是 arm64 `.symtab` 真名。
本轮 `cargo test --offline`：lib **339**、总计 **645**（+22），doctest 0 条通过。

---

## 23. `graphwar_plane.rs` 规格（最后一个 GDExtension 类）+ 悬案结案：**弹道不是 `draw_line` 画的**

> **本节解决两件事**：① 12 个 GDExtension 类里最后一个 `GraphwarPlane` 的**全部方法落到地址**；
> ② 悬了很久的「弹道（`draw_line`）到底在哪个模块画」——结论是**没有任何模块用 `draw_line` 画弹道**，
> 曲线走的是 **`Line2D` 子节点**，由 `function_drawer` 配置、`GraphwarPlane::draw` 驱动。
>
> **地址口径**：一律 **ELF 虚地址**（`objdump` 口径）。Ghidra/REA 地址 = 本值 + `0x100000`（只加一次）。
> 引用的 **arm64** 地址只用于**定名**（2.0.60 的 Android 构建没 strip），绝不当 x86 用。
> 落码：`src/graphwar_plane.rs`（新，占位→实现）＋ `src/plane.rs`（只搬走 1 个函数）；
> 验收：`tests/graphwar_plane.rs`（18 条，全部是回归保护）。

### 23.0 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 它是什么 | `Control` 子类，棋盘本体：画棋盘框 + 每帧驱动障碍绘制器 + 做脏矩形 + 持 3 个 `FunctionDrawer` 子节点 | **观测** |
| 源级方法数 | **8 个**方法（`draw` / `init` / `ready` / `process` / `on_resized` / `clear_state` / `update_entities` / `obstacle_partial_update_event`）+ **2 个** `ready::{{closure}}`；其余是 gdext 样板 | **观测**（arm64 `.symtab`） |
| 落到 x86 地址 | 8 个方法 **8/8**（5 个 `唯一锚`、3 个靠「调用者集合 + 首尾相接」）；1 个闭包；gdext 入口 6 个（其中 4 个只到**推断**） | 观测 / 推断（逐条标） |
| `draw` 画什么 | **两个**图元：`draw_set_transform` ×1 + `draw_rect` ×1（`Rect2(-25,-15,50,30)`、黑、`filled=false`、宽 `0.2`） | **逐位**（常量槽逐个给了地址） |
| 弹道在哪画 | **不在本类、也不在任何 `draw_*` 图元里**——是 `Line2D` 子节点 | **观测**（穷举 + 有界否定，§23.4） |
| `plane.rs` 搬走了什么 | 只搬 `to_pixel`（1 个函数），`plane.rs` 保留 `pub use` 再导出 ⇒ 既有断言一行未改 | 观测（归属锚） |
| 未知 | 实体 tag `0x28`/`0x29` 的语义、`draw` 里 5 个无锚被调者、`on_resized` 的三个 setter、字段真名 | **未知**（§23.5） |

### 23.1 名字从哪来，地址怎么钉的（三类指纹，可逐条复核）

> ⚠️ **2026-11-07 撤回**：本节曾把 `tools/class_probe.py` 的归属错误归因为「`analysis/xrefs.pkl` 与 `.so` 不是同一次扫描 / pkl 已过期」。**这个判断是错的**，已在 §24.1 更正：
> 实测 `xrefs.pkl` 与本版 `.so` **逐条一致**（5301/5301 个 Location 的引用指令集合完全相同），
> 真因是 `class_probe` 把**已经是虚地址**的引用点又过了一遍 `off2va()` ⇒ 整体 `+0x1000`。
> 本节其余内容（三类指纹、逐条复核方法）仍然有效。

* **名字**：arm64 2.0.60 未 strip 的 `.symtab`（`graphwarrust::graphwar_plane::GraphwarPlane` 下
  有源级名的 `FUNC` 共 8 个方法 + 2 个闭包）。
* **判据不是函数大小**（`docs/02` §19 已证否）。本节用三类：

| # | 指纹 | 一句话 | 定死了谁 |
|---|---|---|---|
| 1 | **`panic::Location` 键集** | 两侧各 **19** 个 `src/graphwar_plane.rs:(line,col)` 键，**一个不多一个不少**；按函数分组后**完全同构**（`draw` 9 键 / `ready` 4 键 / `process` 2 键 / `obstacle_partial_update_event` 1 键 / gdext 入口 4 个共享 `:68:1`） | `draw` `ready` `process` `obstacle_partial_update_event` + `init`（锚在 `obstacle_drawer.rs:37:97`） |
| 2 | **被调者多重集** | 两侧逐个相等：`ready` 3× `subscribe_to_event`；`process` 2× `ObstacleDrawer::update` + 1× `get_team_overview`；闭包 1× `obstacle_partial_update_event` | `ready` / `process` / 闭包 |
| 3 | **调用者集合 + 首尾相接** | arm64 与 x86 的调用者**逐个相同**，且三个函数在两侧都**严丝合缝**：`on_resized`+span = `clear_state`，`clear_state`+span = `update_entities`，`update_entities`+span = `obstacle_partial_update_event` | `on_resized` / `clear_state` / `update_entities` |

第 3 条的具体数字（x86 span 取「到下一个 Ghidra 函数起点的距离」，含对齐填充）：

```text
0x4bddb0 + 0x120 = 0x4bded0   on_resized  → clear_state
0x4bded0 + 0x3a0 = 0x4be270   clear_state → update_entities
0x4be270 + 0x170 = 0x4be3e0   update_entities → obstacle_partial_update_event
```

arm64 侧同样相接：`0x4c3308`+256 = `0x4c3408`，`0x4c3408`+900 = `0x4c378c`，
`0x4c378c`+332 = `0x4c38d8`。

> ⚠️ **本轮不采信 `tools/class_probe.py` 的地址**。它读的是上游 `analysis/*.pkl`，那些 pkl 与
> `2026-08-28` 这份 `.so` **不是同一次构建**：同一行号 `:274:129` 它归 `0x4b7a70`，本轮按
> `.rela.dyn` + capstone 重扫归 `0x4b5df0`；`:218:129` 它归 `0x4b8bd0`，重扫归 `0x4b7a70`；
> `:68:1` 它归 `0x4b2890`，重扫归四个 gdext 入口。**重扫可自证**：`0x95e4f8`（`:274:129`）
> 在整份 `.text` 里只有 **1** 条引用指令（`lea rdi,[rip+0x4a772c]` @ `0x4b6dc5`），落在
> `0x4b5df0..0x4b7380` 之内。
>
> ⇒ 结论：**pkl 那一套（`docs/140`/`149` 时点的 `class_probe`）对本版 `.so` 已经过期**，
> 引用它的旧表要按本节重核。

### 23.2 地址表（**观测**；x86 虚地址，Ghidra = `+0x100000`）

| 源级名 | x86 vaddr | x86 span | arm64 | arm64 B | 判据 |
|---|---|---|---|---|---|
| `draw` | **`0x4b5df0`** | 0x1590 | `0x4bc54c` | 4592 | 键集 9/9 |
| `init` | **`0x4b7380`** | 0x06f0 | `0x4bd73c` | 1336 | `obstacle_drawer.rs:37:97` 双向唯一 |
| `ready` | **`0x4b7a70`** | 0x05a0 | `0x4bdc74` | 1400 | 键集 4/4 + 3× subscribe |
| `ready::{{closure}}` | **`0x4b8210`** | 0x01e0 | `0x4be1ec` | 404 | 两侧都调 `obstacle_partial_update_event` |
| `process` | **`0x4b83f0`** | 0x03f0 | `0x4be534` | 956 | 键集 2/2 + 2× `ObstacleDrawer::update` |
| `on_resized` | **`0x4bddb0`** | 0x0120 | `0x4c3308` | 256 | 唯一游戏内调用者 = `ready`；相接 |
| `clear_state` | **`0x4bded0`** | 0x03a0 | `0x4c3408` | 900 | 调用者 = 根节点 `process` + `process_button_pressed`；相接 |
| `update_entities` | **`0x4be270`** | 0x0170 | `0x4c378c` | 332 | 调用者只有根节点 `process_button_pressed`；相接 |
| `obstacle_partial_update_event` | **`0x4be3e0`** | 0x0150 | `0x4c38d8` | 260 | `graphwar_plane.rs:174:18` 双向唯一 |

gdext 入口（不是原版写的方法，是 `#[gdextension]` 生成的样板）：

| 源级名 | x86 vaddr | arm64 | 判据 |
|---|---|---|---|
| `_::__init::__inner_init(:33:10)` | **`0x4bc490`** | `0x4c1e28` | 观测（唯一锚） |
| `_::__init::__inner_init(:179:1)` | **`0x4bc860`** | `0x4c1c58` | 观测（唯一锚） |
| `__register_methods` | `0x4b2260` | `0x4b8e60` | **推断**（`:68:1` 组内次序 + 等长 384↔400） |
| `__register_constants` | `0x4b23e0` | `0x4b8ff0` | **推断**（同上） |
| `_::__init::__inner_init(:68:1)a` | `0x4bc6b0` | `0x4c2000` | **推断**（组内次序） |
| `_::__init::__inner_init(:68:1)b` | `0x4bcab0` | `0x4c21c0` | **推断**（组内次序） |

> `docs/08` §3 当年记的「`0x4bcab0` 是 Rust lazy static 初始化」= 这一族 `_::__init::__inner_init`
> （`std::sync::OnceLock::initialize` + `Mutex` + panic 路径）。**归属对了，名字现在有了**。

### 23.3 四个方法体（**观测**）

**`init`（`0x4b7380`）**：建 **3 个 `FunctionDrawer`** 并 `add_child`。
arm64 侧 `Gd::default_instance` ×3、`ExAddChild::new` ×3、`Node::add_child_f…` ×3；
x86 侧 `0x4db030` ×3 + 三组 `0x406d20`/`0x407030`/`0x406520`。另有
`Image::create`（arm64）/ `Control::set_c…` 各 1 次，**用途未知**。

**`ready`（`0x4b7a70`）**：一个信号 + 3 个后端事件，与 `EntityDrawer::ready` 同一套写法：

```text
Callable::from_object_method(self, "on_resized")     ; .rodata 0x1c2a7a 长 10  (0x4362f0)
Object::connect("resized", callable)                 ; .rodata 0x1c2a8e 长 7   (0x3a0fb0)
GraphwarBackend::subscribe_to_event ×3 (0x44b7f0)    ; 名字首尾相接：
  add_obstacle_event      0x1c2b32 长 18
  destroy_obstacle_event  0x1c2b44 长 20
  clear_obstacles_event   0x1c2b5a 长 19
```

`ready` 体内还直接调了一次 `on_resized`（`0x4bddb0`）—— 两侧相同，这也是 §23.1 第 3 类的锚。

**`process`（`0x4b83f0`）**：每帧 `ObstacleDrawer::update`（`0x3ee190`）**2 次** +
`GraphwarDrawUtil::get_team_overview`（`0x4be6e0`）**1 次**。没有别的游戏内调用。

**`draw`（`0x4b5df0`）**：47 条直接调用（gdext / std 的辅助调用不计）。其中**只有 4 个目标能定名**
（共 5 个调用点）：`0x4be6e0` `get_team_overview` ×2、`0x519530` `get_fractional_tick`、
`0x456df0` `get_active_functions_on_tick`、`0x498c70` `FunctionDrawer::update_function`。
其余 **11 个**游戏内目标**一个 Location 锚都没有**（无 module 可归，也不替人起名）。
按调用顺序（首次出现）全列如下：

| # | 目标 | 名字 | 说明 |
|---|---|---|---|
| 1 | `0x4be6e0` | `graphwar_draw_util::get_team_overview` | 队伍色（调 2 次） |
| 2 | `0x499050` | `<未定名>` | 体内 `Line2D::set_width` ×2（`0x49911c` / `0x49921c`） |
| 3 | `0x46bb90` | `<未定名>` | — |
| 4 | `0x46a770` | `<未定名>` | — |
| 5 | `0x46b5d0` | `<未定名>` | — |
| 6 | `0x46aa50` | `<未定名>` | — |
| 7 | `0x519530` | `graphwar_tick_handler::get_fractional_tick` | 当前 tick 的小数进度 |
| 8 | `0x456df0` | `graphwar_function_manager::get_active_functions_on_tick` | 本 tick 生效的函数 |
| 9 | `0x3bf010` | `<未定名>` | — |
| 10 | `0x498b70` | `<未定名>` | FunctionDrawer 家族 |
| 11 | `0x498c70` | **`function_drawer::FunctionDrawer::update_function`** | 体内 `Line2D::add_point`（`0x498fab`）+ `set_default_color`（`0x498e30`） |
| 12 | `0x4992b0` | `<未定名>` | 体内 `Line2D::set_default_color`（`0x4993a3`） |
| 13 | `0x4971e0` | `<未定名>` | FunctionDrawer 家族 |
| 14 | `0x4993c0` | `<未定名>` | 体内 `draw_circle` ×5；引用 `"Write a function of x to hit the target"`（`0x1c21a7`） |
| 15 | `0x46abc0` | `<未定名>` | — |

两个图元（逐位）：

```text
draw_set_transform(...)                                         ; 槽 0x9bc018，调用点 0x4b607d
draw_rect(Rect2(-25,-15,50,30), Color(0,0,0,1), false, 0.2, false)
  ; 槽 0x9bc028，调用点 0x4b61ab
  ; Rect2 槽 0x19cc20（与 AxisDrawer 同一个槽）、Color 槽 0x19cf70、
  ; 宽度槽 0x1ba598 = cd cc 4c 3e = 0.2f32；filled: xor ecx,ecx @0x4b61a6；
  ; antialiased: xor r8d,r8d @0x4b61a8
```

**`on_resized`（`0x4bddb0`）**：`Control::set_*` ×3 + `get_*` ×1（都走 GOT 槽，方法名未解），
288 B，无其它调用。**`clear_state`（`0x4bded0`）**：`Node::queue_free` ×2 + `HashMap/Vec` 清理，
并引用 `EntityDrawer` / `EffectDrawer` 两个类名（用途见 §23.5）。
**`update_entities`（`0x4be270`）**：与 `clear_state` 同型但只 `queue_free` ×1。

### 23.4 悬案结案：**弹道不是 `draw_line` 画的**（有界穷举）

**做法**：把 `CanvasItem` 的每个绘图方法名（`.rodata` 的方法名字面量）→ 包装函数 → `.got` 槽
的全链条解出来，然后**穷举** `.text` 里所有对该槽的调用，**两种形态都算**：

* `call *0x…(%rip)`（直接读槽）；
* `mov 0x…(%rip),%reg` + `call *%reg`（寄存器间接，**必须也扫**——`AxisDrawer` 的
  8 个 `draw_line` 里有 2 个是这种形态，只扫前者会漏）。

| 方法名 | 字面量 | 包装 | GOT 槽 | 调用点数 | 调用者 |
|---|---|---|---|---|---|
| `draw_line` | `0x29ef7a` | `0x8abff0` | `0x9bc228` | **10** | `AxisDrawer::draw` `0x4e05b0` **×8**（`0x4e0775` `0x4e0815` `0x4e089f` `0x4e0944` `0x4e09c6` `0x4e0a74` `0x4e0b02` `0x4e0b62`）+ `EffectDrawer::draw` `0x4e1520` **×2**（`0x4e2104` `0x4e2234`） |
| `draw_arc` | `0x19f9d0` | `0x8abca0` | `0x9bc020` | 5 | `EntityDrawer::draw` `0x4b2890` ×3 + `GraphwarLongPressAnimation::draw` `0x4d8100` ×2 |
| `draw_circle` | `0x29ef8c` | `0x8ac690` | `0x9bbfc0` | 9 | `0x4993c0` ×5 + `EffectDrawer::draw` ×4 |
| `draw_polygon` | `0x29ef97` | — | `0x9bc238` | 1 | `EffectDrawer::draw` ×1（`0x4e1d8f`） |
| `draw_rect` | `0x29ef83` | — | `0x9bc028` | 2 | **`GraphwarPlane::draw` ×1**（`0x4b61ab`）+ `AxisDrawer::draw` ×1 |
| `draw_texture_rect` | `0x29efd8` | — | `0x9bc248` | 3 | `PlayerShowcase::draw` `0x4e5400` ×3 |
| `draw_set_transform` | `0x29efe9` | — | `0x9bc018` | 4 | `EntityDrawer` / **`GraphwarPlane`** / `AxisDrawer` / `EffectDrawer` 各 1 |

**有界否定的三条**（每一条都覆盖了整个 `.text`）：

1. **`draw_polyline` / `draw_multiline` / `draw_dashed_line` / `draw_primitive` / `draw_mesh` /
   `draw_string` / `draw_char` 这些方法名在 `.rodata` 里根本不存在** ⇒ 不可能是它们画的
   （与 `docs/00-status` 那条旧结论一致，本轮复跑确认）。
2. **`draw_line` 的 10 个调用点里没有一个是曲线**：8 个在 `AxisDrawer`（网格线，端点/颜色/线宽
   已由 `src/axis_drawer.rs` 逐条落码），2 个在 `EffectDrawer`（爆炸十字，`src/effect_drawer.rs` 已落码）。
   ⇒ **`graphwar_plane` / `graphwar_effect_manager` / `graphwar_draw_util` 三个候选全部排除**
   （`GraphwarPlane::draw` 里 `draw_line` 调用点 = 0；`graphwar_draw_util` 只有 1 个带符号函数
   `get_team_overview` `0x4be6e0`，它不调任何绘图原语；`graphwar_effect_manager` 的
   `add_effect` / `tick` / `new` 三个函数也都不在下面这 7 个里）。
3. **全二进制只有 7 个函数调用过任何绘图原语**：`EntityDrawer::draw`(0x4b2890)、
   `GraphwarPlane::draw`(0x4b5df0)、`GraphwarLongPressAnimation::draw`(0x4d8100)、
   `0x4993c0`（未定名）、`AxisDrawer::draw`(0x4e05b0)、`EffectDrawer::draw`(0x4e1520)、
   `PlayerShowcase::draw`(0x4e5400)。

**那曲线是怎么来的？—— `Line2D` 子节点**（观测）：

| `Line2D` 方法 | GOT 槽 | 调用点数 | 落点 |
|---|---|---|---|
| `add_point` | `0x9bbf98` | **1** | `0x498fab`，在 **`FunctionDrawer::update_function`（`0x498c70`）** 体内（循环里） |
| `set_default_color` | `0x9bbf90` | 2 | `0x498e30`（同一个 `update_function`）+ `0x4993a3`（`0x4992b0`） |
| `set_width` | `0x9bbfa0` | 2 | `0x49911c` / `0x49921c`，都在 `0x499050` 里 |

而 `0x498c70` / `0x499050` / `0x4992b0` **三个都被 `GraphwarPlane::draw`（`0x4b5df0`）调用**。
⇒ 平面的 `draw` 每帧把"当前 tick 的函数"喂给 `FunctionDrawer`，后者往自己的 `Line2D` 里
`add_point`；曲线是**节点**，不是图元。这与 `entity_drawer` 那条"士兵不是图元、是子节点"
（§21.3）是同一个设计取向。

> **推断（未证）**：`update_function` 的入参里有 `get_fractional_tick`（`0x519530`）与
> `get_active_functions_on_tick`（`0x456df0`）⇒ 曲线长度随 tick 增长，像是**开火动画**
> 而不是静态预览。**缺的证据**：`add_point` 那处循环的上界与步长没逐条读；
> 也没有运行时帧对拍（谁能逐帧量 Line2D 的 `points` 就能定案）。

### 23.5 本节没解出来的（照实写）

1. 实体 tag **`0x28` / `0x29`** 各是哪一类（士兵 / 障碍 / 靶子）：`0x4be3e0` 只做枚举判别
   （niche 优化形态），没有类型名字面量可比。
2. `draw` 里 **5 个无 Location 锚**的被调者（`0x499050` `0x4992b0` `0x4971e0` `0x4993c0`
   `0x46bb90`…）的**函数名**：只能确认它们在 `function_drawer` 的地址簇里。
3. `on_resized` 里 3 次 `Control::set_*` 设的是哪三个属性（走 GOT 槽，槽 → 方法名的映射未做）。
4. `obstacle_partial_update_event` 开头那次 `call *0x9bb288`（`0x4be41f`）：入参是 `size`，
   出参直接乘 1000；**是什么转换未定**（`docs/08` §4 记成 `FUN_00a30650`）。
5. `clear_state` 引用 `EntityDrawer` / `EffectDrawer` 类名的用途（只是 `cast` 目标？还是清子节点？）。
6. `GraphwarPlane` 的**字段真名与偏移**：只确证了那个 `Vec` 的三个槽 `+0x50`(cap) / `+0x58`(ptr) /
   `+0x60`(len)。
7. 曲线到底是不是**弹道**（开火轨迹）：见 §23.4 末尾的「推断」。

### 23.6 复现（不依赖本节结论，任何人可重跑）

```text
# ① 两侧的 Location 键集（本节的指纹 1）
python3 - <<'PY'
import sys; sys.path.insert(0,'tools'); import name_bridge as NB
for p in (NB.DEFAULT_ARM64, NB.DEFAULT_X86):
    e = NB.Elf(p); locs = e.locations()
    ks = sorted({k for k in locs.values() if k[0]=='src/graphwar_plane.rs'})
    print(p.split('/')[-3:], len(ks), ks[:4], '...')
PY

# ② draw_line 的槽与全部调用点（含 mov slot,%reg + call *%reg）
#    字面量 0x29ef7a -> 包装 0x8abff0；.rela.dyn 里 addend==0x8abff0 的槽 = 0x9bc228
objdump -d --start-address=0x8abff0 --stop-address=0x8ac1a0 \
        .reference/steam/2026-08-28/libgraphwarrust.so | grep -E '29ef7a|5d1f43f3'

# ③ 三条首尾相接（本节的指纹 3）
python3 - <<'PY'
import pickle
s = sorted(pickle.load(open('analysis/funcstarts_ghidra_va.pkl','rb')))
for a in (0x4bddb0,0x4bded0,0x4be270):
    i = s.index(a); print(hex(a), 'span', hex(s[i+1]-a), '-> next', hex(s[i+1]))
PY
```

### 23.7 落码清单

| 原版东西 | 落在 | 覆盖 | 档位 |
|---|---|---|---|
| 8 个方法 + 1 个闭包的地址 | `PLANE_FUNCS`（名字 + x86 + span + arm64 + 长度 + 判据） | 9/9 | 观测 |
| 6 个 gdext 入口的地址 | `PLANE_GDEXT_ENTRIES` | 6/6 | 观测（2）/ 推断（4） |
| 首尾相接链 | `PLANE_TAIL_CHAIN`（+ 两侧断言） | 4 | 观测 |
| 坐标变换 | `to_pixel`（**从 `src/plane.rs` 搬来**，那边保留 `pub use`） | 1 | 逐位 |
| 脏矩形 | `PixelRect` / `obstacle_rect` / `obstacle_partial_update_event`（含"非 0x28/0x29 就 panic"） | 全 | 观测 |
| `draw` 的图元 | `BOARD_RECT` / `BOARD_COLOR` / `BOARD_WIDTH` / `BOARD_FILLED` / `BOARD_ANTIALIASED` + 两个 GOT 槽 | 全 | 逐位 |
| `init` / `ready` / `process` 的意图 | `FUNCTION_DRAWER_CHILDREN` / `READY_EVENTS` / `RESIZED_SIGNAL` / `RESIZED_HANDLER` / `OBSTACLE_DRAWER_UPDATES_PER_FRAME` + `GraphwarPlane` 意图结构 | 全 | 观测 |
| 未知 | `UNKNOWNS`（6 条） | — | 未知 |

`tests/graphwar_plane.rs`（18 条）与 `src/graphwar_plane.rs` 内的 9 条单测都是**回归保护**；
`src/plane.rs` 的 6 条既有断言**一条未改**（`to_pixel` 变成再导出，`use super::*` 照样拿到）。
本轮 `cargo test --offline`：lib **361**、总计 **707**（+27），doctest 阶段 0 条通过（本仓库无 Rust doctest，
文档里的 shell 一律用 ```` ```text ```` 围栏）。

## 24. 工具修订：`class_probe.py` 的归属列已修复（新扫描器 `tools/loc_xrefs.py`）+ 需要重核的旧结论

> 本节回答三件事：① §23.1 对 `class_probe` 的**归因是错的**——不是 pkl 过期，是代码把
> `off2va()` 套在已经是虚地址的引用点上；② 归属链路已换成**只读目标 `.so` 的独立扫描器**，
> 一条命令复算、并拿 327 个唯一锚与 `fixtures/module_funcs.tsv` 双向交叉验证；
> ③ 全库范围内**哪些旧结论要重核**（4 处确定冲突 + 1 处可结案 + 2 条 TSV 地址 + 1 条标注）。
>
> **地址口径**：本节一律 **ELF 虚地址**（`objdump` 口径）。Ghidra/REA 地址 = 本值 + `0x100000`（只加一次）。

### 24.0 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| v1 的真 bug | `Index.funcs_ref_slot()` / `classes` 把 `xrefs.pkl` 里**已经是虚地址**的引用点又过一遍 `off2va()` ⇒ 每条引用 `+0x1000`，归属整体右漂一个函数 | **逐位**（27.1 三例复算全中） |
| pkl 是否过期 | **没有**。5301 个 Location 的「引用指令集合」与独立新扫描**逐条相同** | **逐位** |
| 新扫描器 | `tools/loc_xrefs.py`：`.rela.dyn` + `.eh_frame` + capstone；**不读任何 `analysis/*.pkl`**，不需要 Ghidra | 观测（可复算） |
| 引用判据 | 4 种形态（R/I/G/D）× 首址/`+8`/`+16`；本版实测 **R=9739，G/I/D=0** | **观测**（`stats` 逐形态报数） |
| 函数边界 | `.eh_frame` FDE（13430 条，覆盖 `.text` **98.35%**，全部起点通过指令边界校验）＋ FDE 外 `call/jmp` 段内目标 63 ＋ 段首 | 观测（可复算） |
| 对 `fixtures/module_funcs.tsv` | **544 行 / 56 个模块逐条相同** | **逐位** |
| 对 `fixtures/name_to_addr.tsv` 的 327 唯一锚 | **324 一致**；2 条地址不在指令边界/已被编译器合并；1 条 TSV 自标「唯一锚」但证据栏写着「消去法」 | **观测**（27.3 逐条列出） |
| 归属变化规模 | 5301 个 Location 里 **5019 个（94.7%）** 的函数归属变了；只有 282 个「碰巧对」（函数体 > `0x1000` 字节，右漂仍落在同一函数内） | **逐位** |
| 要重核的旧结论 | 4 处**冲突**、1 处**可结案**、2 条 TSV 地址、1 条标注；另有 **13 个模块**没有 fixture 兜底 | 27.4 |

### 24.1 真因：不是 pkl 过期，是 `off2va()` 套错了一次（**更正 §23.1**）

§23.1 写的是「`analysis/*.pkl` 与 2026-08-28 这份 `.so` 不是同一次构建 ⇒ 过时」。
**这条归因是错的**，三条反证：

1. 上游 `libgraphwarrust.so` 与 `.reference/steam/2026-08-28/libgraphwarrust.so`
   **sha256 相同**（`9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`）。
2. `xrefs.pkl` 里那一跳**本来就是对的**：
   `xrefs.pkl[0x95e4f8] == [(0x4b6dc5, 'rip', 'lea', 'rdi, [rip + 0x4a772c]')]`，
   而 `0x4b6dc5` 正是 `src/graphwar_plane.rs:274:129` 在整份 `.text` 里的**唯一**引用点
   （与 §23.1 自己的「重扫可自证」一句完全对上——那句话其实已经推翻了「pkl 过期」）。
3. 5301 个 Location 的引用指令集合，与新扫描器**逐条相同**（无一条多、无一条少）。

真因在 `class_probe.py` 自己身上：`xrefs.pkl` 的 `insn_addr` 已经是**虚地址**
（`analysis/build_index.py` 用 `md.disasm(blob, t['addr'])` 生成），而 v1 又过了一次
`off2va()`，`.text` 的「虚地址 − 文件偏移」= `0x1000`：

```python
# tools/class_probe.py —— v1（错误）
def funcs_ref_slot(self, slot):
    for t in self.xrefs.get(slot, ()):
        va = self.off2va(t[0])       # ← t[0] 已经是 vaddr；再套一次 off2va = +0x1000
        f  = self.func_of(va)
```

三例复算（`+0x1000` 后再落到 Ghidra 函数表上，与 §23.1 记录的症状**完全一致**）：

| Location | 引用指令 | 正确函数 | v1 算成 `+0x1000` | v1 归属 |
|---|---|---|---|---|
| `:274:129`（`0x95e4f8`） | `0x4b6dc5` | **`0x4b5df0`** | `0x4b7dc5` | `0x4b7a70` |
| `:218:129`（`0x95e540`） | `0x4b7ee0` | **`0x4b7a70`** | `0x4b8ee0` | `0x4b8bd0` |
| `:68:1`（`0x95e280`） | `0x4b235b` / `0x4b24db` / `0x4bc7cd` / `0x4bcbe1` | **`0x4b2260` / `0x4b23e0` / `0x4bc6b0` / `0x4bcab0`** | `0x4b335b` / `0x4b34db` / `0x4bd7cd` / `0x4bdbe1` | `0x4b2890` / `0x4bd650` / `0x4bda50`（4 个塌成 3 个） |

> `docs/16` §16.1.1 当时的判断**是对的**（就是 `off2va` 平移 `0x1000`，且指出
> `module_map.py` 没这个 bug、fixture 可信）。§23.1 是后来的回退，本节把它改回来。

### 24.2 新扫描器：`tools/loc_xrefs.py`（一条命令复现）

```text
../.venv/bin/python tools/loc_xrefs.py stats        # 判据逐形态计数 + 目标 sha256 + 自检
../.venv/bin/python tools/loc_xrefs.py check-tsv    # 327 个唯一锚交叉验证（27.3）
../.venv/bin/python tools/loc_xrefs.py loc src/graphwar_plane.rs:274:129
../.venv/bin/python tools/loc_xrefs.py slot 0x95e4f8
../.venv/bin/python tools/loc_xrefs.py func 0x4b5df0
../.venv/bin/python tools/loc_xrefs.py dump refs    # 全量 xref TSV
```

只依赖 **Python 标准库 + capstone**。目标 `.so` 用 `--so` / `GW2_TARGET_SO` 指定，
缺省 `.reference/steam/2026-08-28/libgraphwarrust.so`。全量扫描 ≈ 45 s（1 521 067 条指令）。

**覆盖判据（四种引用形态，全部实测计数）**

| 代号 | 形态 | 判据 | 本版命中 |
|---|---|---|---|
| **R** | rip-relative 直引 | 任意指令的 `[rip+disp]`，`insn.end+disp == loc{,+8,+16}` | **9739** |
| **I** | 立即数直引 | 任意指令的立即数操作数 `== loc{,+8,+16}` | 0 |
| **G** | 寄存器携带 | 寄存器先被 `lea r,[rip+X]` / `mov r,[rip+slot]` / `mov r,imm` 赋成该地址，再作 `call *r` / `jmp *r` / 内存基址（**这就是「只匹配 `call *(slot)` 会漏」的那一类**） | 0 |
| **D** | 数据槽携带 | 某个 `R_X86_64_RELATIVE` 数据槽的**值**本身指向该 Location，代码经该槽间接取到 | 0 |

* `G`/`D` 的 0 是**实测值，不是没实现**：`G` 走寄存器污点传播（遇分支/调用/写回即清空），
  `D` 走「全表扫 24501 条 RELATIVE 重定位的 addend 是否落在 Location 集合里」。
  同一套代码对**普通函数指针槽**不是 0：全库 `G` 命中 **3624 条**（其中 128 条落在
  `.data.rel.ro`，即「表基址 + 位移」的间接调用落点，共 79 个地址）——所以
  「`call *[rip+slot]`」与「`mov slot,%reg` + `call *%reg`」两种形态都覆盖了。
* 一个**必须记住的假阳性坑**：本工具第一版在 Location 侧报出「2 条 R 之外的 G 引用」，
  查下去是 `nop dword ptr [rax + rax]` 这类**多字节填充**——寄存器恰好被污点命中。
  现在 `nop` 整体不参与引用判定。**凡是声称「多找到 N 条引用」的工具，都要先把 N 条逐条读过。**
* `+8`/`+16` 两个阶段本版**命中 0**：这个构建里编译器一律 `lea` 结构体首址，
  没有单独取 `len` / `line` 的写法。判据保留，是因为它决定「换个构建还对不对」。

**函数边界（不依赖 Ghidra）**：`.eh_frame` 的 FDE `initial_location + range`
（13430 条，`.text` 内 13426 条，覆盖 `0x5ba84e` / `0x5d3244` 字节 = **98.35%**；
13426 个起点**全部**是最长指令流扫出来的指令边界）＋ FDE 覆盖不到的 `call/jmp` 段内目标
（63 个，`.text` 内 6 个 + `.text` 尾 2 个 + `.plt` 55 个桩）＋ 段首。
合计 **13494 个函数起点**。5301 个 Location 的**全部引用点无一落在 FDE 覆盖之外的缝隙**，
所以归属里没有「最近前驱兜底」的成分。**作为对照**，`analysis/funcstarts.pkl` 是坏的
（最小起点 `0x37b94c` 比真值偏 `0xc`，最大 `0x969054` 越过 `.text` 末尾），本工具不读它。

**两条自洽性检查（都已通过）**

| 检查 | 结果 |
|---|---|
| 与 `analysis/xrefs.pkl` 对打（pkl 只当对照） | 5301 / 5301 个 Location 的引用指令集合**完全相同** |
| 与 `fixtures/module_funcs.tsv` 对打（`module_map.py` 生成，本来就对） | 544 行 / 56 模块**逐条相同**（函数地址集合逐一相等） |

### 24.3 交叉验证：`fixtures/name_to_addr.tsv` 的 327 个唯一锚

`check-tsv` 的判据：TSV 每行断言「`x86_addr` 这个函数引用了 `src_file:src_line`」；
本工具独立算「`(file,line)` → 函数」，检查该行是否落进 `x86_addr` 的 Location 集合。

```text
唯一锚 327 条：一致 324 / 不一致 1 / 起点缺失 2
```

**3 条例外全部查清，没有一条是「新方法算错」**：

| # | TSV 行 | 现象 | 结论 |
|---|---|---|---|
| 1 | `0x4eb86a math_function::remove_offset`（锚 `math_function.rs:52:43`） | **`0x4eb86a` 不是指令边界**：它落在 `0x4eb868 add eax,-3`（3 字节，`…868…86b`）的中间。Ghidra 在这造了个函数头。真正的 FDE 起点是 **`0x4eb830`**，且它确实引用 `math_function.rs:52:43` 与 `:53:43` | **TSV 地址要改成 `0x4eb830`**（`name_bridge.py` 的 Ghidra 边界口径问题，不是归属逻辑错） |
| 2 | `0x4eccb3 math_function::to_string_recursive`（锚 `math_function.rs:285:28`） | `0x4eccb3` 是指令边界，但落在 FDE 函数 **`0x4ec160`**（`to_string`）的体内 —— x86 把 `to_string_recursive` **合并/内联**进了调用者；该 Location 的引用指令 `0x4ece8f` ∈ `0x4ec160` | **地址应记 `0x4ec160`**（或注明「x86 无独立函数，已并入 `to_string`」） |
| 3 | `0x748000 math_function::mutate_function` | 该行 `join_kind` 写 `唯一锚`，但**证据栏自己写着「消去法唯一：无直接一对一锚」**；它展示的锚 `slice/index.rs:1020:51` 在本工具里被 **26 个函数**引用（8 个不同 Location 结构体共用同一行号），根本不唯一 | **标注问题**：这一行不该计入「唯一锚」的 327（地址本身可能仍对，但它不是靠锚定的名） |

⇒ 结论：**324/327 = 99.1% 一致**，且 3 条例外都能指到「函数边界口径」或「TSV 标注」，
没有一条指向「谁引用了这个 Location」这一跳。**这一跳现在可信。**

### 24.4 需要重核的旧结论（清单）

**（a）先看规模**：v1 的 `+0x1000` 平移让 **5019/5301（94.7%）** 个 Location 的函数归属
发生变化，只有 282 个因为「函数体 > 4096 字节」而碰巧落在同一个函数里。
⇒ **凡是引用过 `class_probe` 的 `funcs:` 列的地方，都要按本节重算**；
`literals` 列（字面量地址）**不受影响**（它没用 `off2va`）。

**（b）逐处判定**（`grep -rn class_probe docs/ src/ tools/` 的全部命中 + 受影响的 fixture）

| # | 位置 | 旧说法 | 本工具的新结果 | 判定 |
|---|---|---|---|---|
| 1 | `docs/02` §17.1、`docs/coverage-matrix.tsv` 第 56 行 | `graphwar_obstacle_manager.rs` 的锚函数 = `0x3c64c0 / 0x3f00b0 / 0x3f2480 / 0x3f27d0`（4 个） | **10 个**：`0x3c2bc0 0x3ee190 0x3f11e0 0x3f15b0 0x3f17a0 0x3f19a0 0x3f1b30 0x3f1d30 0x3f20f0 0x3f2360`（= `module_funcs.tsv` 本模块 10 行） | **冲突** |
| 1b | `docs/02` §17.1 的「⚠ 两处证据冲突 ⇒ 文件级对应**未定**」 | `0x4f15b0` 不在本模块锚函数里 | `0x4f15b0` 是 **Ghidra 口径**；ELF 虚地址 **`0x3f15b0` 就是**本模块锚函数之一（`module_funcs.tsv` 里也有它）。**「冲突」是地址空间混用 + v1 平移共同造成的，可以结案** | **可结案**（`混装（待拆）` 的档位由 `docs/02` 维护者定，本节只给证据） |
| 2 | `docs/02` §17.4（`math_function.rs` 行） | 「解析器 `0x4ed670` 的 panic 锚落 `math_function.rs:285:28`（`docs/03`、`class_probe`）」 | `285:28` 全库**唯一**引用指令是 `0x4ece8f` ⇒ 属 **`0x4ec160`**（`to_string`）。`0x4ed670` 自己引的是 `math_function.rs:75:10`（另有一条 regex 池 `350:17`）。v1 把 `0x4ece8f + 0x1000 = 0x4ede8f` 归给了 `0x4ed670` —— **这正是文档那句话的来源** | **冲突**（v1 artifact） |
| 3 | `docs/02` §17.4（`polish_notation_converter.rs` 行）、`docs/coverage-matrix.tsv` 第 94 行 | 「本模块的锚函数是 `0x4f57d0`（`:36:52` / `:116:55`）」 | **`0x4f5450`**（引用指令 `0x4f5789` / `0x4f577c`；`+0x1000` 后正好落到 `0x4f57d0`） | **冲突** |
| 4 | `docs/14`（`0x3dcbf4` 那一节） | 「`class_probe` 记的 Location 结构体锚点是 **233/234/235/236/239/244/250/256**（8 个）」 | 该函数是 **`0x3dcbb0`**，真实 Location 行 **18 个**：`275 278 292 307 310 345 350 351 352 353 354 363 364 365 527 530 535 544`。括号里那 8 个是 v1 归给它的 **17** 行里的一段 —— 逐条对得上，属 v1 artifact | **冲突** |
| 5 | `docs/03` §13.2（「⚠ 一处**工具**冲突」） | 「`97:63` 被 v1 归给 `0x4f57d0`；真正引用指令 `0x4f4974` 落在 `0x4f44c0` 体内（REA 核实）」 | 本工具：`graphwar_function_input.rs:97:63` → **`0x4f44c0`**。v1 会给 `0x4f57d0` | **一致**（当时手工纠对了，可删掉这处「工具冲突」） |
| 6 | `docs/16` §16.1.1 | 真因 = `off2va` 平移 `0x1000`；fixture 可信、`funcs:` 列不可信 | 完全相同 | **一致**（本条是正确诊断，§23.1 是回退） |
| 7 | `docs/16` §23.1 | 真因 = 「pkl 与 `.so` 不是同一次扫描」「pkl 已过期」 | **错**：pkl 与 `9a538115…` 逐条相符，真因是 `off2va` | **冲突（要改）** |
| 8 | `docs/16` §23.2 的地址表（`draw 0x4b5df0` / `ready 0x4b7a70` / 4 个 gdext 入口 …） | 全表 | 本工具逐条复核：**全部一致**（那张表是手算 + REA 得出的，不是 `class_probe` 输出） | **一致** |
| 9 | `src/graphwar_function_input.rs:172`、`src/graphwar_plane.rs:23`、`src/graphwar_setup_control.rs:32` | 「不要直接引用 `class_probe` 的归属」 | 结论对。但 `graphwar_plane.rs:23` 的**理由**（「pkl 与本版 `.so` 不是同一次构建」）要改成「v1 的 `off2va` 平移 `+0x1000`，已在 v2 修复」 | **结论一致 / 措辞需改** |
| 10 | `fixtures/module_funcs.tsv`（544 行 / 56 模块）、`docs/coverage-matrix.tsv` 的**模块行** | `module_map.py` 生成 | 本工具**逐条相同** | **一致**（不受影响） |
| 11 | `fixtures/name_to_addr.tsv`（327 唯一锚） | 地址来自 `name_bridge.py` + Ghidra 边界 | 324 一致；`0x4eb86a`→`0x4eb830`、`0x4eccb3`→`0x4ec160`；`0x748000` 行的 `join_kind` 与证据不符 | **2 条地址 + 1 条标注** |

**（c）13 个模块没有 fixture 兜底** —— 这些模块的函数清单**只可能来自 v1 或手工分析**，
是「最该先重核」的一批。根因：`tools/module_map.py` 写 `module_funcs.tsv` 时有一句
`if not module.startswith("graphwar_"): continue`，所以 12 个非 `graphwar_` 游戏模块
与 `weak_caller.rs` 从来没进过 fixture。本工具给出的正确清单（可用
`tools/loc_xrefs.py dump locs` + `awk` 复算）：

| 模块 | 锚函数数 | 备注 |
|---|---|---|
| `entity_drawer.rs` | **14** | `docs/16` §21 记的是 10 个（按 arm64 符号表 + REA 做的）；本工具多出 6 个地址（`0x4b1f60 0x4b20e0 0x4bbcc0 0x4bbee0 0x4bc090 0x4bc240`）在 §21 里**两种地址口径都没出现** ⇒ 清单可补，**但不判冲突**（§21 用名字而非地址记） |
| `player_showcase.rs` | **10** | 与 `docs/16` §22 列出的地址**完全一致** |
| `effect_drawer.rs` | **11** | `docs/16` §18 覆盖其中若干；6 个地址（`0x4e02b0 0x4e0430 0x4e7870 0x4e7a20 0x4e7bc0 0x4e7e10`）未出现 ⇒ 清单可补 |
| `math_function.rs` | **7** | 见上表第 2 行（`0x4eb830` / `0x4ec160` …） |
| `weak_caller.rs` | **40** | gdext 侧模块，非游戏源码 |
| `axis_drawer.rs` | 6 | 6 个地址（`0x4dcd70 0x4dcef0 0x4e70c0 0x4e7260 0x4e7470 0x4e76c0`）在 `docs/16` §18 里两种口径都未出现 ⇒ 清单可补 |
| `button_manager.rs` | 3 | |
| `function_button_manager.rs` | 2 | |
| `obstacle_drawer.rs` | 2 | |
| `function_drawer.rs` | 1 | |
| `function_history_recorder.rs` | 1 | |
| `polish_notation_converter.rs` | 1 | 见上表第 3 行 → **`0x4f5450`** |
| `server_broker_request_connection.rs` | 1 | |

> 「清单可补」= 本工具能给出完整地址表，但**没有**逐条做 REA 复核；本节只把它标成
> **观测（可复算）**，不替那些章节改结论。谁要写进 `docs/02` 的矩阵，请按
> `dump locs` 重算并保留本节的命令。

### 24.5 本轮同时修的第二个同类小坑（`classes` 列）

`classes` 子命令在「字面量 → 引用它的函数」这一跳也套了 `off2va()`
（`f = self.func_of(self.off2va(off[0]) or 0)`），同一个 `+0x1000`，而且 `or 0`
会把失败静默变成「归到 0 号地址」。v2 改成直接 `refs_to()` + `func_of()`。
`docs/16` §16.1.1 说的「`literals` 列不受影响」是对的，但 `classes` 列**受影响**，
本轮一并修好（`classes` 现在能给出 12 个类型名 × 正确函数集合）。

### 24.6 验证结果

| 命令 | 结果 |
|---|---|
| `../.venv/bin/python tools/loc_xrefs.py check-tsv` | 324/327 一致，3 条例外已逐条解释（27.3） |
| `../.venv/bin/python tools/class_probe.py module graphwar_plane` | `:68:1` → 4 个 gdext 入口、`:274:129` → `0x4b5df0`、`:218:129` → `0x4b7a70`（与 `docs/16` §23.2 一致）；行数 175→232（19 个 Location 不变，`funcs` 段 21→22，多出的是线索 A 修好后新增的字面量行） |
| `cargo test --offline` | **全绿**（本轮未改 `src/`） |
| `python3 tools/coverage_matrix.py --check` | **红**，但**与本轮改动无关**：master 上（干净工作树）同样是红的，且差异行号相同（`docs/coverage-matrix.tsv` 第 10 行、`docs/149` 第 247 行）。实测差异**只有表头 2 行**：`src_files: 46` vs 重算 `47`、`src_tree_sha256` 变化 —— 上一个提交 `c7107934` 新增了 `src/graphwar_module_container.rs` 却没重跑生成器；**96 行模块行逐行相同**。修它要重生成 `docs/coverage-matrix.tsv` + `docs/149-coverage-matrix.md`，不在本轮可改文件范围内 |

## 25. `graphwar_nodes.rs` 规格（本轮新增：从"零锚点未知模块"到 11 个归一化函数 + 40 个节点名）

### 25.0 一页结论

* 这个模块**不造节点**。它是全客户端**唯一的"按名字/按类型找节点"入口**：
  调用方给一个节点名字符串，它从**场景根**开始递归找，找到后**上抛成 `Gd<T>`**。
  `docs/02` §16 当年把它列进"13 个零锚点未知模块"，现在名字与结构都有了。
* **11 个可归属函数 = 同一泛型函数 `get_node_by_name::<T>` 的 11 个单态化。**
  依据是 arm64 2.0.60 `.symtab`：`graphwarrust::graphwar_nodes::GraphwarNodes::
  get_node_by_name::h<hash>` 正好 **11** 条（204/228 字节），`get_node_by_name_rec`
  17 条（772–816 字节），`get_node_by_type_rec` 1 条（636 字节），合计 **29**。
* 三个入口的分工由**具名被调者**直接读出（不是猜）：

| 入口 | 返回 | 具名被调者（arm64 `bl`，逐条解出） | 档位 |
|---|---|---|---|
| `get_node_by_name::<T>(名字)` | `Gd<T>` | `Node::get_tree` → `SceneTree::get_root` → `Gd<T>::owned_cast` → `get_node_by_name_rec::<T>` | 观测 |
| `get_node_by_name_rec::<T>(节点, 名字)` | `Gd<T>` | `Node::get_children_full`、`AnyArray::len`、`Node::get_name`、`StringName` 的 `Display::fmt`、**自递归**、`Gd<T>::owned_cast` | 观测 |
| `get_node_by_type_rec::<T>(节点)` | `Vec<Gd<T>>` | 同上**但换成** `RawVec::grow_one`（无 `get_name`） ⇒ 按**类型**收集、返回**多个** | 观测 |

⇒ `get_node_by_name` 只是**薄壳**（先 `get_tree().get_root()`），遍历孩子的是 `_rec`。

### 25.1 分母：11 怎么来的（可复现，三条判据串起来）

1. `src/graphwar_nodes.rs` 在整份 `.so` 里**只有一个** `panic::Location`：
   `.data.rel.ro` 的 `0x951678` = `{file_len 21, line 8, col 62}`，`file` 指针的
   `R_X86_64_RELATIVE` addend 指向字面量 `src/graphwar_nodes.rs`。
2. 引用它的函数有 **12** 个（`../.venv/bin/python tools/loc_xrefs.py loc src/graphwar_nodes.rs:8:62`）：
   `0x3a2e10` 与 `0x3aaea0, 0x3aafa0, 0x3ab0a0, 0x3ab190, 0x3ab290, 0x3ab390, 0x3ab490,
   0x3ab590, 0x3ab690, 0x3ab790, 0x3ab890`。
3. `0x3a2e10`（`0x26d0` 字节，= `GraphwarRootNode::_ready`）**同时**引用别的模块的 Location，
   按 `coverage_matrix.py` 的 contested 规则记给别的模块 ⇒ **扣掉**，剩 **11**。
   这与 `docs/coverage-matrix.tsv` 里 `graphwar_nodes.rs` 的 `orig_funcs = 11`
   （`contested = 0`）**同一个分母**。

剩下 11 个的大小是 `0xf0`/`0x100`，首尾相接；与 arm64 的 11 个 228 字节单态化一一对应。

⚠️ **档位**：第 1–2 步是**观测**；"11 个 x86 函数 ⇄ 11 个 arm64 单态化"这一步是**推断**——
缺的是"某个 x86 函数 ↔ 某个 `::h<hash>`"的一对一锚（本模块的 Location 只有一个，
天然做不到）。三条旁证：同一 Location、同形（都是 `upcast_ref` + 一个类型专属尾巴）、同数量。

### 25.2 11 个函数体长什么样（x86 逐指令）

每个都是 ~0x100 字节的同一个骨架：

```text
push r15/r14/r13/r12/rbx; sub $0x50,%rsp
%rbx=%r8, %r15=%rcx, %r14=%rdi            ; 实参：out / 句柄两半 / 名字两半
[%rsp+0x20]=%rsi; [%rsp+0x28]=%rdx        ; 把句柄两半钉到栈上
%r12 = lea 0x1bd8f2                       ; "upcast_ref"（10 字节）
call 0x4068f0(&pair, "upcast_ref", 10)    ; ← gdext 的 Gd 操作胶水
call *0x9ba7d0(&name)                     ; 引擎槽
call 0x405a60(&pair, "upcast_ref", 10)
call *0x9ba7d8(&pair)                     ; → Result，判别值 1 = 成功
if disc == 1: call <类型专属尾巴>          ; 0x3ad570 / 0x3ab990 / 0x3ad220 / …
else:         panic(0x951678)             ; = src/graphwar_nodes.rs:8:62
```

* 11 个函数体**唯一的** `Gd` 操作是 `upcast_ref`；panic 字面量是
  `0x1bd8fc`（`%esi = 0x2f = 47` = "Upcast failed. This is a bug; please report it."）。
* 11 个**类型专属尾巴**互不相同（`0x3ad570, 0x3ab990, 0x3ad220, 0x3acb00, 0x3ac770,
  0x3af0a0, 0x3ac3e0, 0x3ae650, 0x3ace90, 0x3ac050, 0x3adc50`）⇒ 11 个不同的 `T`。
* **跨模块观测（本轮顺带解出，29 个模块共用）**：`0x4068f0` / `0x4066c0` 这两个包装
  全 `.text` 里的调用点分别是 181 / 295 个，而它们收到的**名字立即数只有四个**：

| 操作名 | 长度 | `0x4068f0` 次数 | `0x4066c0` 次数 |
|---|---|---|---|
| `clone` | 5 | 93 | 121 |
| `upcast_ref` | 10 | 58 | 117 |
| `cast` | 4 | 18 | 8 |
| `try_with_ref_counted` | 20 | 1 | 1 |

  这四个正是 **godot-rust(gdext) 里 `Gd<T>` 的内建操作** ⇒ 这两个包装是 gdext 的
  `Gd` 绑定胶水，**不是**游戏业务代码。以后任何模块看到 `call 0x4068f0/0x4066c0`
  都可以直接判成"一次 `Gd` 的 clone/cast/upcast"，不必再逐个反编译。
  落码：`src/graphwar_nodes.rs` 的 `GdOp` / `GD_OP_WRAPPER_A` / `GD_OP_WRAPPER_B`。

### 25.3 它按什么键索引：40 个节点名（**这一节最实用**）

判据 = 每个调用点前的 `lea rcx,[rip+X]` + 紧随的 `mov r8d,<len>`；共 **80** 个调用点。
长度是 `.rodata` 字面量的真实字节数，可逐条复核。

| 名字 | len | 名字 | len | 名字 | len |
|---|---|---|---|---|---|
| `AxisModeButton` | 14 | `HatsVbox` | 8 | `PlayerNameLineEdit` | 18 |
| `ChatBox` | 7 | `JoinIpIpLineEdit` | 16 | `RightButtonGrid` | 15 |
| `ChatButtonPlay` | 14 | `LeftButtonGrid` | 14 | `RightReplaysButtonsGrid` | 23 |
| `ChatButtonSetup` | 15 | `LeftReplaysButtonsGrid` | 22 | `RoomNameLineEdit` | 16 |
| `ChatLineEdit` | 12 | `LockButton` | 10 | `ShowGlobalButton` | 16 |
| `ChatPopUp` | 9 | `MuteButton` | 10 | `ShowLocalButton` | 15 |
| `DisconnectedLabel` | 17 | `OffsetLabel` | 11 | `ShowNames` | 9 |
| `FacesVbox` | 9 | `PendingBlock` | 12 | `SkinBlock` | 9 |
| `FireContainer` | 13 | `PlayPauseButton` | 15 | `SkinsVbox` | 9 |
| `FunctionModeButton` | 18 | `PlayerListContainer` | 19 | `Team1Container` | 14 |
| `FxTextureButton` | 15 | `TimerLabel` | 10 | `TurnModeButton` | 14 |
| `GameIpLabel` | 11 | `TurnTimeButton` | 14 | `ViewFunctionButton` | 18 |
| `GraphwarLanVBox` | 15 | `ViewFunctionsLabel` | 18 | `YButton` | 7 |
| `GraphwarRootNode` | 16 | | | | |

交叉验证：其中 `RoomNameLineEdit` / `AxisModeButton` / `FunctionModeButton` /
`TurnModeButton` / `TurnTimeButton` / `LockButton` / `ChatButtonSetup` / `ChatButtonPlay` /
`ChatPopUp` / `ChatBox` / `ChatLineEdit` 这 **11** 条，与 §16.2.1 早已逐条量过的
`.rodata` 地址**完全一致**（两条独立路径）。

**名字 ↔ 单态化（已配对的部分）**：

| 单态化 | 取的名字（调用顺序） |
|---|---|
| `0x3aaea0` | `ShowLocalButton`, `ShowGlobalButton`, `AxisModeButton`, `FunctionModeButton`, `TurnModeButton`, `TurnTimeButton`, `LockButton`, `ChatButtonSetup`, `ChatButtonPlay` |
| `0x3aafa0` | `Team1Container`, `SkinsVbox`, `FacesVbox`, `HatsVbox` |
| `0x3ab190` | `LeftButtonGrid`, `RightButtonGrid`, `FireContainer`, `LeftReplaysButtonsGrid`, `RightReplaysButtonsGrid`, `SkinBlock`, `PendingBlock` |
| `0x3ab290` | `TimerLabel` |
| `0x3ab390` | `ViewFunctionButton`, `PlayPauseButton`, `YButton`, `ShowNames`, `MuteButton` |
| `0x3ab490` | `JoinIpIpLineEdit`, `RoomNameLineEdit`, `ChatLineEdit`, `PlayerNameLineEdit` |
| `0x3ab590` | `GraphwarRootNode`（24 个调用点里 15 个点名它 —— 全客户端最热的取节点操作） |
| `0x3ab690` | `GraphwarLanVBox` |
| `0x3ab790` | `ViewFunctionsLabel` |
| `0x3ab890` | `PlayerListContainer` |
| `0x3ab0a0` | **未读出**（3 个调用点全在 `GraphwarRootNode` 的命令总线 `0x3b0830` 里，配对窗口被挤掉） |

### 25.4 谁在用它（调用方全表，**观测**）

| 单态化 | 直接调用点 | 调用方（去重） |
|---|---|---|
| `0x3aaea0` | 9 | `0x3ef990`(lan_vbox), `0x4cf670`(setup_control `_ready`) |
| `0x3aafa0` | 7 | `0x4d3180`, **`0x4f57d0`(player_screen `load_items`)**, **`0x4f8050`(player_screen `update_buttons_background`)** |
| `0x3ab0a0` | 3 | `0x3b0830`(root_node 命令总线) |
| `0x3ab190` | 17 | `0x3d9b50`/`0x3d9e40`(play_screen 视图切换 ×5 各), `0x4cf670`, **`0x4f8850`/`0x4f8990`/`0x4f8ad0`(player_screen `lock`/`unlock`/`pending`)** |
| `0x3ab290` | 4 | `0x3a5760`, `0x4d3180`, `0x4f2200`, `0x522070` |
| `0x3ab390` | 7 | `0x418820`, `0x4f2200`, `0x522070`(×4), `0x5238c0` |
| `0x3ab490` | 5 | `0x3b0830`, `0x4cf670`(×2), `0x4e6480`(player_showcase `ready` ×2) |
| `0x3ab590` | 24 | `0x4b2890`/`0x4b4130`/`0x4b4b60`/`0x4b5df0`/`0x4b7a70`/`0x4b83f0`(entity_drawer ×6), `0x4c27f0`/`0x4c44b0`/`0x4c4850`/`0x4c4c20`(setup_control), `0x4cf670`, `0x4d3180`, `0x4e1520`/`0x4e25b0`/`0x4e2f80`, `0x4e5400`/`0x4e6480`/`0x4e68f0`/`0x4efd70`(player_showcase), `0x4f2200`, **`0x4f7940`(player_screen `skin_button_pressed`)**, `0x4f90b0`(lan_vbox `process` ×2), `0x4fd4a0` |
| `0x3ab690` | 1 | `0x3ef990` |
| `0x3ab790` | 2 | `0x3dc7f0`(play_screen 订阅), `0x4cf670` |
| `0x3ab890` | 1 | `0x4d3180` |

⇒ 客户端**每一个**界面控制器都从这一个模块拿节点。这解释了为什么它的 11 个函数
个个都带 panic 锚：`get_node_by_name(...).unwrap()` 是**唯一**会失败的取节点方式
（找不到名字就 panic），而 `get_node_by_name_rec` / `get_node_by_type_rec` 返回
`Option` / `Vec`，不 panic。

### 25.5 落码清单（`src/graphwar_nodes.rs`）

| 项 | 内容 | 档位 |
|---|---|---|
| `PANIC_ANCHOR` / `PANIC_LOCATION_SLOT` | `8:62` / `0x951678` | 观测 |
| `GET_NODE_BY_NAME` / `TYPE_TAILS` / `ACCESSORS` | 11 个入口 + 11 个类型尾巴 | 观测 |
| `GdOp` / `GD_OP_WRAPPER_A` / `GD_OP_WRAPPER_B` | gdext `Gd` 的四个操作名 + 两个包装地址 | 观测（穷举 476 个调用点） |
| `NODE_NAMES` | 40 个名字 + 长度 | 观测 |
| `NAMES_BY_ACCESSOR` / `CALLERS` | 名字↔单态化、单态化↔调用方 | 观测 |
| `ARM64_*` | 29 个 arm64 符号的拆分 | 观测 |
| `unknowns()` | 6 条 | — |

**本节没解出来的（照实写）**：

1. **11 个 `T` 分别是什么类型** —— x86 侧只有 11 个互不相同的类型尾巴，没有类型名字符串；
   arm64 符号只有 `::h<hash>`。缺的证据：x86 尾巴体内 `check_rtti` 的 `ClassId` 立即数
   （要先把 `godot_core::meta::class_id` 那张表解出来，目前没人做过）。
   唯一旁证是**用法**（`0x3aafa0` 的实参全是 `*Vbox`/容器、`0x3ab190` 全是 `*Grid`/`*Block`、
   `0x3ab590` 全是 `GraphwarRootNode`）——这是**推断**，不是结论。
2. **11 个 x86 函数对上 `get_node_by_name` 还是 `_rec`** —— 只有"11 == 11"这一条计数论证。
3. **5 个实参的名字已读出、所属单态化未配对**（`lea rcx` 与 `mov r8d` 之间隔了别的 `lea`）。
4. **节点名比较的确切语义** —— `get_node_by_name_rec` 里 `Node::get_name` 之后走
   `StringName` 的 `Display::fmt` 再比较；是 `==` 还是 `format!` 之后比较**未知**
   （`0x44ccc0` / `0x844d00` 两个被调者没有符号）。
5. **`0x9bb310` / `0x9bb318`（`0x4068f0` 内部两个槽）的引擎侧成员名** —— 需要运行时读 GOT。
6. **`0x3ab0a0` 的 3 个实参名字**。

### 25.6 复现（不依赖本节结论，任何人可重跑）

```text
# ① 本模块的 Location 只有一条
../.venv/bin/python tools/loc_xrefs.py loc src/graphwar_nodes.rs:8:62

# ② arm64 的 29 个符号
../.venv/bin/python tools/symtab_dump.py methods graphwar_nodes

# ③ 11 个薄壳体里的名字 + 被调者（x86）
objdump -d --start-address=0x3aaea0 --stop-address=0x3ab990 \
        ../libgraphwarrust.so | grep -E 'lea|call'
#   应看到每条都是 0x1bd8f2("upcast_ref") + 0x951678(panic 锚) + 一个不同的 call 尾巴

# ④ 40 个节点名（本轮的判据）
#    对 11 个入口各自的 call 点，回看 lea rcx,[rip+X] 与紧邻的 mov r8d,<len>
```

## 26. `graphwar_player_screen_control.rs` 规格（本轮新增：8 个函数全定位；**它就是写 `GraphwarPlayerConfig` 的地方**）

### 26.0 一页结论

1. **回答了本轮的核心问题：是。** 玩家页三个外观按钮的回调分别调
   `GraphwarPlayerConfig::set_skin` / `set_face` / `set_hat` —— 这条在 arm64 `.symtab`
   里是**具名的 `bl`**，三对一一对应，**不是**"从行为猜出来的"。
2. `lock()` / `pending()` / `unlock()`**不动档案**，只改两个块的可见性。
3. `load_items()` 是**造按钮**的那个函数（`PackedScene::instantiate_as` +
   `Node::add_child_full` + `Button::set_button_icon`），并把
   `load_skins` / `load_faces` / `load_hats` **全部内联**进来。
4. 顺带结清一条旧"未知"：**`0x9ba978` = `CanvasItem::set_visible`**
   （`docs/14-turn.md` §9.3 与本文 §15.9 曾登记为"需要运行时读 GOT"）。
5. `docs/coverage-matrix.tsv` 里这一格的 `status` 本轮仍写 `未知`/`未做` ——
   因为那张表的 `M` 字典在 `tools/coverage_matrix.py` 里手写，
   改它不在本轮可改文件范围内（见 §26.7）。

### 26.1 分母：8 个函数 + 22 个锚（`fixtures/name_to_addr.tsv` 的 8 条 `唯一锚`）

| # | 函数 | x86 vaddr | size | 锚（`src/graphwar_player_screen_control.rs:line:col`） |
|---|---|---|---|---|
| 1 | `load_items` | `0x4f57d0` | `0x1fa0` | `113:39` + 8 条内联锚 |
| 2 | `hat_button_pressed` | `0x4f77a0` | `0xd0` | `131:28` |
| 3 | `face_button_pressed` | `0x4f7870` | `0xd0` | `127:28` |
| 4 | `skin_button_pressed` | `0x4f7940` | `0x270` | `118:28`、`120:118`、`123:68` |
| 5 | `update_buttons_background` | `0x4f8050` | `0x2e0` | `230:113`、`233:111` |
| 6 | `lock` | `0x4f8850` | `0x140` | `252:107`、`255:113` |
| 7 | `unlock` | `0x4f8990` | `0x140` | `268:107`、`271:113` |
| 8 | `pending` | `0x4f8ad0` | `0x140` | `260:107`、`263:113` |

22 个 `Location` 覆盖的源码行列（观测，`tools/loc_xrefs.py` 从 `.rela.dyn` 的 addend 解出）：

```text
113:39  118:28 120:118 123:68  127:28  131:28
135:103 139:74  156:103 159:74 165:64
183:102 186:73  192:64
230:113 233:111
252:107 255:113   260:107 263:113   268:107 271:113
```

三组"借用 / 解包 / 借用计数溢出"三元组同形：`118:28/120:118/123:68`（`skin_button_pressed`）、
`252:107/255:113`（`lock`）、`268:107/271:113`（`unlock`）、`260:107/263:113`（`pending`）。
`load_items` 占 9 条（自己 `113` + 三个被内联 loader 各 2 条）。

### 26.2 三个按钮改档案（**本节最强的一条证据**，两条独立路径）

| 回调 | x86 | arm64 具名被调者 | 改哪个字段（偏移） | x86 setter（槽的 addend） |
|---|---|---|---|---|
| `skin_button_pressed` | `0x4f7940` | `GraphwarPlayerConfig::set_skin` | 皮肤 `+0x60`（默认 `yellow`） | 槽 `0x9bb6f0` → **`0x417e20`** |
| `face_button_pressed` | `0x4f7870` | `GraphwarPlayerConfig::set_face` | 脸 `+0x78`（默认 `regular_eyes`） | 槽 `0x9bb6e8` → **`0x417d50`** |
| `hat_button_pressed` | `0x4f77a0` | `GraphwarPlayerConfig::set_hat` | 帽子 `+0x90`（默认 `soldier_helmet`） | 槽 `0x9bb6e0` → **`0x417c70`** |

**x86 侧的独立确认**（三个 setter 的体内逐指令）：

```text
0x417c7f  cmp byte ptr [rdi+0xac], 0     ; 解锁标记（=1 才同时更新"原始值"）
          ... 把新 String 拷到 [rbx+0x48]  ; "原始"帽子
          ... 把新 String 拷到 [rbx+0x90]  ; 帽子（当前）
          inc dword ptr [rbx+0xa8]         ; 变更计数器 +1
```

> **T69 更正（2026-11-27）· 块首地址是函数起点，不是第一条指令（字段吻合的结论不变）。**
> `0x417c70` 是槽 `0x9bb6e0` 指向的**函数起点**（FDE `0x417c70..0x417d42`，首条 `push r15`）；
> 上文那句 `cmp byte ptr [rdi+0xac], 0` 实际在 **`0x417c7f`**
> （`0x417c70 push r15 / 0x417c79 mov r14,rsi / 0x417c7c mov rbx,rdi / 0x417c7f cmp …`，已就地改）。
> `+0x48`/`+0x90`/`+0xa8`/`+0xac` 四个偏移实测都对。复跑：`python3 tools/addr_probe.py dis 0x417c70`。

`+0x48` / `+0x90` / `+0xa8` / `+0xac` 与 §22.9 的 `GraphwarPlayerConfig` 布局表
**逐字段吻合**（那一节是从 `GraphwarPlayerConfig::lock` 与 `draw` 反推的，
本节是从三个 setter 反推的 —— 两条独立路径给出同一张表）。
`set_face`（`0x417d50`）写 `+0x78`，`set_skin`（`0x417e20`）写 `+0x60`，同形。

⚠️ **推断**（不影响上面那条结论）：x86 侧这三个 setter 是**经 `.data.rel.ro` 槽间接调用**的
（`call *[slot]`），槽被 `R_X86_64_RELATIVE` 静态写入，addend 就是入口 —— 所以语义确定；
但"为什么没内联"（`#[godot_api]` 方法表？`OnceLock` 初始化？）**未知**。

### 26.3 每个函数的具名被调者（arm64 `.symtab`，逐条解出）

godot/gdext/alloc/panic 那些基础被调者已滤掉，只留说明业务的：

| 函数 | 游戏内具名被调者 |
|---|---|
| `load_items` | `GraphwarNodes::get_node_by_name`(×3), `GraphwarNodes::get_node_by_name_rec`(×2), `GraphwarPlayerScreenControl::insert_button_in_vbox`(×3), `GraphwarTextureLoader::get_skin_texture` |
| `skin_button_pressed` | `GraphwarNodes::get_node_by_name`, **`GraphwarPlayerConfig::set_skin`**, `GraphwarPlayerScreenControl::update_buttons_background` |
| `face_button_pressed` | **`GraphwarPlayerConfig::set_face`** |
| `hat_button_pressed` | **`GraphwarPlayerConfig::set_hat`** |
| `update_buttons_background` | `GraphwarNodes::get_node_by_name`(×2), `GraphwarPlayerScreenControl::update_buttons_background_in_vbox`(×2), `GraphwarTextureLoader::get_skin_texture` |
| `lock` / `unlock` / `pending` | `GraphwarNodes::get_node_by_name`(×2), `CanvasItem::set_visible`(×2) |

`load_items` 另外用到（gdext 侧）：`PackedScene::instantiate_as`(×2)、
`godot_core::tools::save_load::load`(×2)、`Button::set_button_icon`、`Button::set_expand_icon`、
`Control::set_mouse_filter`、`Control::set_force_pass_scroll_events`、`GString::from(&str)`、
`Node::add_child_full` ⇒ **它是"造按钮"的那一个**（按钮 = 现成场景实例化的，不是代码拼的）。

`insert_button_in_vbox` 的被调者（`Node::add_child_full`、`Node::get_children_full`、
`Array::len`、`Gd::owned_cast`、`construct_engine_object`、`FromGodot::from_variant`）
⇒ 它负责"把新按钮插进 VBox 的合适位置"。

### 26.4 `lock` / `pending` / `unlock`：只有可见性（**观测**，逐指令）

| 函数 | `SkinBlock` | `PendingBlock` | `%esi` 来源 |
|---|---|---|---|
| `lock` `0x4f8850` | `1` | `0` | `0x4f88da` / `0x4f8955`（`xor`） |
| `pending` `0x4f8ad0` | `0`（`xor`） | `1` | `0x4f8b62` / `0x4f8bdd` |
| `unlock` `0x4f8990` | `0`（`xor`） | `0`（`xor`） | `0x4f8a22` / `0x4f8a9d` |

三个函数都是"取 `SkinBlock` → `upcast_ref` → `call *0x9ba978(node, bool)`，
再取 `PendingBlock` → `upcast_ref` → `call *0x9ba978(node, bool)`"，
**没有任何**对 `+0x16a8`（档案）的读写 ⇒ 它们不改进度，只改界面。

⚠️ 注意**同名不同物**：`GraphwarPlayerConfig::lock()`（档案模块）会写默认外观
（`yellow` / `regular_eyes` / `soldier_helmet`，§22.9），而
`GraphwarPlayerScreenControl::lock()`（本节）只翻可见性。两个 `lock` 别混。

**就地更正一条旧"未知"**：§15.9 / `docs/14-turn.md` §9.3 把 `0x9ba978`、`0x9baa10`
登记为"引擎侧成员名未知，需要运行时读 GOT"。本轮**不需要运行时**：

* `0x9ba978` 的 `R_X86_64_RELATIVE` addend = **`0x8ab200`**（gdext 生成的方法包装，
  与 `draw_arc` 的包装 `0x8abca0` 同一段）；
* 本模块这三个函数是**唯一**一类"取 2 个节点 + 各调一次 `0x9ba978` + 只传 bool"的函数，
  同一批函数在 arm64 侧具名 `bl` 全部是 `CanvasItem::set_visible`（×2，逐条解出）
  ⇒ **`0x9ba978` = `CanvasItem::set_visible` 的 GOT 槽**。

档位：地址/包装 = **观测**；"槽 ↔ 成员名"= **推断（强）**，缺的证据是 `0x8ab200` 体内
那条 `object_method_bind_ptrcall` 的 method bind 名字。
（`0x9baa10` 是**另一个**槽，本节没碰 —— **2026-11 解出（`docs/151` §2.4）**：它是
`R_X86_64_GLOB_DAT` 的 **`bcmp@GLIBC_2.2.5`**（libc 的 `memcmp`），**根本不是 gdext 成员**，
所以"可见性 setter 候选"这个方向从一开始就是错的。）

⚠️ **本轮对 `0x9ba978` 的独立复核，结论是"没有加强也没有推翻"**：`readelf -r` 读出
addend = `0x8ab200`（与本节一致），但 `0x8ab200` 体内**没有** `set_visible` 字面量 ——
它引用的是 `validated_objectarray_to_variant`（`0x19d710`）。`.rodata` 里**确实**有
`set_visible`（`0x29f00c`，紧邻 `visible` / `set_modulate`），但**没有任何指令直接引用它**
（`tools/addr_probe.py callers 0x29f00c` = 0）：名字表与调用点之间还隔着一层初始化时按名取指针的循环。
⇒ 本节"`set_visible`"仍然只靠 arm64 侧 `bl` 那一条证据，挡位维持**推断（强）**。

### 26.5 结构体：`+0x00` 是档案，`+0x10/+0x18` 是查找起点

8 个函数的第一个实参 `%rdi` 指同一个结构体，两个字段区被用到（**偏移观测 / 字段名推断**）：

| 偏移 | 内容 | 判据 |
|---|---|---|
| `+0x00` | `Rc<RefCell<GraphwarPlayerConfig>>` | `mov %rbp,(%rdi)` → `[%rbp+0x10]` 借用计数检查（`cmp …,0` + `jne panic_already_borrowed`）、`[%rbp+0x18]` = 载荷；三个 `set_*` 与 `lock`/`pending` 都直接对它操作 |
| `+0x10` / `+0x18` | 一个**两字宽**句柄，两半各自做非零检查，作为 `get_node_by_name` 的查找起点 | `lock`/`unlock`/`pending` 只读这两处；`skin_button_pressed` 用它找 `GraphwarRootNode` |

与 §22.9 **不冲突**：根节点 `+0x16a8` 持有同一个 `Rc` 的一份克隆，本模块把这个克隆
**缓存在自己身上**（`+0x00`），所以"写档案"这条路径不必每次都从根节点取。

`skin_button_pressed` 里还有一条值得记的：它**同时也读** `GraphwarRootNode + 0x16a0`
（`0x4f7a60: mov %rcx,(%rdx+0x16a0)` + `0x4f7a70: mov %r14,(%rdx+0x16a0)`）——
即"改完外观还要拿贴图缓存去刷按钮底色"，与 §22.9 那张表里
"`+0x16a0` 的读者包含 `GraphwarPlayerScreenControl::skin_button_pressed`"一致。

### 26.6 `load_items`：三个 loader 已被内联

arm64 `.symtab` 里 `GraphwarPlayerScreenControl` 共 14 个符号，其中
`load_skins` / `load_faces` / `load_hats` **只剩** `::{{closure}}`（各 52 字节）：

```text
0x0044de9c  52  GraphwarPlayerScreenControl::load_faces::{{closure}}
0x0044f5c8  52  GraphwarPlayerScreenControl::load_skins::{{closure}}
0x00450888  52  GraphwarPlayerScreenControl::load_hats::{{closure}}
```

外层函数体已经不在符号表里 ⇒ 被内联进 `load_items`（`0x44ded0`，5880 字节）。
这正面解释了 `fixtures/name_to_addr.tsv` 为什么给它们标
"**未知** — 该函数不引用任何 panic::Location"：**它们已经没有独立函数体了**，
不是"没解出来"。

按内联残留的锚点，三个块大致落在 `135` / `156` / `183` 行（各带一条 `+3~4` 行的第二个锚），
`165` / `192` 两条是 `load_items` 自己的。
⚠️ **推断**：行号 `135 < 156 < 183` 与 `SkinsVbox` / `FacesVbox` / `HatsVbox` 的**先后**
还需要逐段对齐才能定死（本轮只做到"三个块各占一段、且紧邻对应的 `get_node_by_name`"）。

### 26.7 落码清单（`src/graphwar_player_screen_control.rs`）

| 项 | 内容 | 档位 |
|---|---|---|
| `ATTRIBUTED` / `FN_*` | 8 个函数 + 地址 + 大小 | 观测 |
| `ANCHOR_LINES` | 22 个 `(line, col)` | 观测 |
| `ConfigField` / `BUTTON_ACTIONS` | 三个回调 → 三个字段 + 三个 setter + 三个槽 | 观测（setter **经槽间接调用**这一点是推断） |
| `BlockState` / `BLOCKS` | `lock`/`pending`/`unlock` 的两张可见性表 | 观测 |
| `SET_VISIBLE_SLOT` / `SET_VISIBLE_WRAPPER` | `0x9ba978` / `0x8ab200` | 观测（地址）/ 推断（成员名） |
| `NODE_NAMES` / `NODES_BY_FUNC` / `NODE_ACCESSORS_USED` | 本模块用到的 6 个名字 + 3 个 `graphwar_nodes` 单态化 | 观测 |
| `INLINED_LOADERS` / `UNANCHORED_ARM64` | 3 个 closure + 3 个 arm64 符号 | 观测 |
| `GAME_CALLEES` / `LOAD_ITEMS_GODOT_CALLS` | 具名被调者 | 观测 |
| `unknowns()` | 6 条 | — |

**本节没解出来的（照实写）**：

1. **`insert_button_in_vbox` / `update_buttons_background_in_vbox` 的 x86 地址** ——
   arm64 有符号（1012 / 1180 字节），但 2.0.60 x86 侧没有一对一 `Location` 锚，
   `fixtures` 只给到 `歧义`，而且**候选里混着 `graphwar_nodes` 的单态化**
   （那些函数也引用同一个 `src/graphwar_nodes.rs:8:62`）。**不替人选**。
2. **`+0x10/+0x18` 两字宽句柄的确切类型** —— 只知道两半各自做非零检查、被当作查找起点。
   `Gd<T>` 在 gdext 里是 1 字宽，所以 2 字宽**不是**单个 `Gd`；
   缺的证据：`.text` 里找不到唯一写点（可能是 `Base<Node>` + 一个 `InstanceId` 之类的组合）。
3. **三个 setter 为什么走间接调用**（语义不受影响，见 §26.2 的注）。
4. **`0x9bb7c0`（`skin_button_pressed` 里那条间接调用，addend `0x8cac40`）是什么** ——
   它在 `RawGd::bind` 之后被调用、返回 3 个 `dword` 判别值之一
   （`cmp dword ptr [rsp+0x48], 3`），最可能是 `GraphwarTextureLoader` 的一个方法，**未证**。
5. **改完外观谁来 `save()`** —— `GraphwarPlayerConfig::save()` 在
   `player_showcase::on_text_change` 里被直接调用（§22.6），但本模块三个 setter 之后
   **没有** `save` 调用 ⇒ 改外观不立即落盘，落盘靠别处（可能在切屏/退出时）。
   缺的证据：没找到那个唯一时机。
6. **§26.6 的行号与三个 Vbox 的先后**。

### 26.8 复现

```text
# ① 8 条唯一锚（名字 ↔ x86 地址）
awk -F'\t' '$1=="graphwar_player_screen_control" && $7=="唯一锚"' fixtures/name_to_addr.tsv

# ② 22 个 Location 与它们的引用点/归属函数
../.venv/bin/python tools/loc_xrefs.py loc src/graphwar_player_screen_control.rs:118:28
../.venv/bin/python tools/loc_xrefs.py func 0x4f7940

# ③ 三个 setter 的槽 addend（x86）
#    R_X86_64_RELATIVE @ 0x9bb6f0 = 0x417e20, @ 0x9bb6e8 = 0x417d50, @ 0x9bb6e0 = 0x417c70
objdump -d --start-address=0x417c70 --stop-address=0x417e20 ../libgraphwarrust.so
#    应看到 cmp byte [rdi+0xac] / 拷 String 到 +0x48 与 +0x90 / inc dword [rbx+0xa8]

# ④ arm64 侧的具名被调者（本条结论的真正来源）
../.venv/bin/python tools/symtab_dump.py methods graphwar_player_screen_control
#    再用 arm64 反汇编查每个符号的 bl 目标（本轮脚本：解析 .symtab + capstone ARM64）
```

### 26.9 与 `client/` 仿制实现的出入（**登记，不改 `client/`**）

按 `AGENTS.md` §0 第 4 条，这里只登记差异：

| # | `client/src/screens/player_screen.gd` | 原版（本节证据） | 影响 |
|---|---|---|---|
| 1 | 皮肤/脸/帽子点选只改 GDScript 里的本地变量 | Rust 侧 `GraphwarPlayerConfig::set_skin/set_face/set_hat` 直接写档案（`+0x60/+0x78/+0x90`）并 `+0xa8` 变更计数 | 仿制品**没有档案**，所以"关掉游戏再进来外观丢了"这类问题在它身上不存在，也就测不出来 |
| 2 | `SkinBlock` / `PendingBlock` 在桌面端恒 `visible = false` | 原版由 `lock()`/`pending()`/`unlock()` **按内购状态**切换（三张表见 §26.4） | 仿制品只做了"桌面端不显示"这一个特例 |
| 3 | 按钮图标/底色在 GDScript 里直接设 | 原版走 `GraphwarTextureLoader::get_skin_texture` + `update_buttons_background`（§26.3） | 仿制品没有贴图缓存这一层 |

---

## 27. `graphwar_audio_control.rs` 规格（本轮新增：**音效 ↔ 游戏事件**已解；`docs/111` §5.1 的未知项结案）

> 方法的取舍：`docs/111` 已经把"资源清单 / 损坏判定 / 播放 API / 音量常量"做实，
> 唯一没做的是 **§5.1「每个音效对应哪个游戏事件」**（当时标注"缺 `0x4bfe10` 内 match 臂的解码"）。
> 本轮用**未 strip 的 arm64 2.0.60** 的 `.symtab`（源码级函数名）+ x86 侧 `.eh_frame` 函数边界
> + 跨架构尺寸比闸（0.61–1.19）把 9 个函数全部定名，并把那条 match 解干净。
> 代码落在 `src/graphwar_audio_control.rs`，验收在 `tests/graphwar_audio_control.rs`。

### 27.1 一页结论

| # | 结论 | 等级 |
|---|---|---|
| 1 | 模块订阅**四条**事件：`effect_info_event`(44) / `soldier_info_event`(15) / `entity_removed_event`(14) / `game_state_info_event`(30) | **逐位** |
| 2 | 两条独立链互校：`new` 里 4 个 `Box::new(8)` + 4 个 `dyn FnMut` vtable 的 `call_mut` 各自 `adr` 到处理方法 | **逐位** |
| 3 | 三个处理方法按"资源槽"选音，槽 = `self+0x80/+0x90/+0xa0/+0xb0/+0xc0` | **逐位** |
| 4 | 槽 ↔ 文件 = **构造顺序**：explosion / squash / spark / pop / unpop | **逐位** |
| 5 | `effect_info_event` 按 payload `+0x20` 的 u8 分四臂落三槽 | **逐位** |
| 6 | 音量：三个特效槽 `-15.0f`、`pop` 是 `0.0f`、`unpop` 是 `-5.0f`（`docs/111` §4.5 把 `-5.0f` 归给 humm 是**错的**） | **观测** |
| 7 | `game_state_info_event` 的 payload `+0x8` **等于 1** 时清空待播队列 | **逐位** |
| 8 | 静音 = `+0xd0`（用户）`|` `+0xd1`（隐式），**只设 Master 总线** | **逐位** |
| 9 | `docs/111` §5.3 悬着的 `+0xd1` 就是 `set_hidden_muted` 写的那个字节 | **逐位** |
| 10 | 结构体 **0xf0 = 240 字节**（构造助手 `alloc(0xf0,8)`），队列元素 **0x18 = 24 字节** | **逐位** |

### 27.2 函数清单（arm64 名字是符号名，不是猜的）

| 函数 | x86 vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 |
|---|---|---|---|---|
| `process` | `0x4bfe10` / 5052 | `0x4c5040` / 4268 | 170 | `humm` 的 PCM 泵（每帧） |
| `new` | `0x4bf550` / 2230 | `0x4c4964` / 1756 | 245 | 载 6 个资源 + 订阅 4 条 |
| `effect_info_event` | `0x4bf090` / 681 | `0x4c442c` / 712 | 328 | 按 kind 选槽入队 |
| `game_state_event` | `0x4bef20` / 212 | `0x4c42c8` / 212 | 351 | `state == 1` 清队列 |
| `set_muted` | `0x4c11d0` / 578 | `0x4c60ec` / 548 | 362 | 写 `+0xd0` + 总线静音 |
| `set_hidden_muted` | `0x4bf000` / 134 | `0x4c439c` / 144 | — | 写 `+0xd1` + 总线静音 |
| `soldier_info_event` | `0x4bf340` / 188 | `0x4c46f4` / 216 | — | 入队 `pop`（0 dB） |
| `entity_removed_event` | `0x4bf480` / 193 | `0x4c488c` / 216 | — | 入队 `unpop`（-5 dB） |
| `EffectAudioData::new` | `0x4bed70` / 423 | `0x4c4144` / 388 | — | 建一条待播记录 |
| `subscribe_to_events`（4 个闭包） | 内联进 `new` | `0x4c47cc` `0x4c47fc` `0x4c482c` `0x4c485c` | — | 订阅胶合层 |

x86 的 5 个锚（`:170 / :245 / :328 / :351 / :362`）来自 `fixtures/name_to_addr.tsv`；
余下 4 个在 x86 侧无锚，用 arm64 符号名 + 尺寸比（1.07 / 1.15 / 1.12 / 1.09，全在闸内）
+ 每个函数一处独立字节证据定名：

* `set_hidden_muted` = `0x4bf000`：函数第一件事就是 `mov %bl,0xd1(%rdi)`。
* `soldier_info_event` = `0x4bf340`：`lea rdi,[rbx+0xb0]`（选 `pop` 槽）。
* `entity_removed_event` = `0x4bf480`：`lea rdi,[rbx+0xc0]`（选 `unpop` 槽）+ `movss 0x1b9ba0`（-5.0f）。
* `EffectAudioData::new` = `0x4bed70`：`docs/111` §4.2 记的"包住 `set_stream` 的辅助函数"
  ——arm64 侧 6 个调用点（`effect_info_event` ×4、`soldier_info_event` ×1、`entity_removed_event` ×1）
  与文档里"6 次 `set_stream`"逐一对上，**这个名字可以收口了**。

### 27.3 四条订阅与"调用链闭合"

```
new: Box::new(8) ──> 闭包壳 ──> vtable(0x85b0f8/20/48/70) ──[+0x18]──> call_mut ──> 处理方法
```

| # | 事件名 | 长度立即数 | 判别值 | vtable | `call_mut` | 处理方法 |
|---|---|---|---|---|---|---|
| 1 | `effect_info_event` | `0x11`=17 | 44 | `0x85b0f8` | `0x4d5434` | `effect_info_event` |
| 2 | `soldier_info_event` | `0x12`=18 | 15 | `0x85b120` | `0x4d632c` | `soldier_info_event` |
| 3 | `entity_removed_event` | `0x14`=20 | 14 | `0x85b148` | `0x4d560c` | `entity_removed_event` |
| 4 | `game_state_info_event` | `0x15`=21 | 30 | `0x85b170` | `0x4d5f58` | `game_state_event` |

⚠️ 方法名叫 `game_state_event`，**订阅的事件名是 `game_state_info_event`**（30，多 `_info`）。

### 27.4 事件 → 音效（`docs/111` §5.1 的答案）

| 资源槽 | 文件 | 载入顺序 | 触发事件 | 音量 |
|---|---|---|---|---|
| `+0x80` | `res://sounds/explosion.mp3` | 1 | `effect_info_event`，`kind == 0` | `-15.0f` |
| `+0x90` | `res://sounds/squash.mp3` | 2 | `effect_info_event`，`kind == 1` | `-15.0f` |
| `+0xa0` | `res://sounds/spark.mp3` | 3 | `effect_info_event`，`kind == 2` 或其余 | `-15.0f` |
| `+0xb0` | `res://sounds/pop.mp3` | 4 | `soldier_info_event`(15) | `0.0f` |
| `+0xc0` | `res://sounds/unpop.mp3` | 5 | `entity_removed_event`(14) | `-5.0f` |

**槽 ↔ 文件这一列怎么来的（逐位，两条独立链）**

1. **载入顺序**：`new` 里 5 次 `load(path, len)` 依次是 explosion/squash/spark/pop/unpop（`docs/111` §4.4 已列）。
2. **写入顺序**：构造助手（x86 `0x5238c0`，`alloc(0xf0,8)` 后逐字段初始化）把
   源结构体的 `+0x18/+0x28/+0x38/+0x48/+0x58` 搬到载荷的 `+0x80/+0x90/+0xa0/+0xb0/+0xc0`；
   源结构体这五个字段正是按上面 1..5 的顺序写的（`[rsp+0x130]…[rsp+0x108]` 的搬运顺序），
   而**载荷基址 = `rbx+0x18`** 由最后那条 `mov word ptr [rbx+0xe8], 0` 定死
   （`+0xe8-0x18 = payload+0xd0` = 两个静音字节，与 `set_muted` 写的 `+0xd0` 对上）。
3. **读侧**：三个处理方法读的正是 `+0x80…+0xc0`（`effect_info` 四臂、`soldier` 的 `+0xb0`、
   `entity_removed` 的 `+0xc0`），x86 侧 `lea rdi,[rbx+0xb0]` / `[rbx+0xc0]` 同址。

语义自洽：士兵**出现**响 `pop`、**移除**响 `unpop`，三种命中特效响 `explosion`/`squash`/`spark`。

**`effect_info_event` 的分支（逐位）**：先断言判别值 `0x800000000000002c` = 44，
再按 payload `+0x20` 的 u8 分四臂 —— `0 → +0x80`、`1 → +0x90`、`2 → +0xa0`、其余 → `+0xa0`
（`cmp #1 / b.gt / cmp #2 / b.ne` 的骨架，四臂落三槽，与 `docs/111` §4.5 的结构描述一致）。
载荷 `+0x1c` 的 u32 原样带进记录的值字段。
`soldier_info_event` / `entity_removed_event` **不校验判别值**（两侧都是），值恒 0。

### 27.5 队列 / 清空 / 静音 / `humm`

* **队列**：`Vec<EffectAudioData>` 在 `self+0x00`，字段序 **cap / ptr / len** = `+0x00/+0x08/+0x10`；
  元素 **0x18 字节**（`mov w8,#0x18; madd x8, len, x8, ptr`）：
  `{ +0x00 16 字节句柄, +0x10 u32 值, +0x14 bool 已启动 }`。
  `push` 前有一次 `len == cap` 的增长检查（`cmp x20, x8; bl <Vec::grow>`）。
* **清空**：`game_state_event` 读 payload `+0x8` 的 u8，**等于 1** 时 `len := 0` 并按保存的旧 len
  逐个清理（每个元素 +0x8 处的句柄先做有效性检查）。其它状态什么都不做。
* **静音**：`+0xd0`（用户）/ `+0xd1`（隐式），有效值 = `a | b`（`orr w8, w19, w22; and w2, #1`），
  动作是 `AudioServer::set_bus_mute(AudioServer::get_bus_index("Master"), 有效值)`。
  `set_muted` 与 `set_hidden_muted` 是**同一套动作的两个入口**，只差写哪个字节。
* **`humm`**：`FileAccess::get_file_as_bytes` → `hound` 解析 → `AudioStreamGenerator`
  （`set_mix_rate(16000.0f)`、`set_buffer_length(0.1f)`）→ `push_buffer`，
  归一化 `32767.0f`；一帧样本预算 `16000 × 0.1 = 1600`。这条路径**不经过**那 5 个资源槽。

### 27.6 与 `docs/111` 的差异（就地改正）

| # | `docs/111` 原文 | 本轮实测 |
|---|---|---|
| 1 | §4.5 "`humm` 那一路是 -5.0 dB" | **错**：`-5.0f` 在 `entity_removed_event`（`0xc0` 槽）里，对应 `unpop.mp3`；`humm` 走 generator，不是这 5 个槽之一 |
| 2 | §4.4 把 `0x4c01b9`(set_stream) / `0x4c0cba`(play) 记在 `new` 名下 | **错位**：`0x4bfe10` 起 5052 字节是 `process`，这两条落在 `process` 里（`new` 只到 `0x4bfdf0` 一带） |
| 3 | §5.3 "`+0xd1` 由谁写、语义未定" | **结案**：`set_hidden_muted` 写它；与 `+0xd0` 相或后设 Master 总线 |
| 4 | §5.1 "音效 ↔ 事件 未知" | **结案**：见 §27.4 表 |

### 27.7 仍未确定

| # | 项 | 缺什么 |
|---|---|---|
| A | `self+0x60` 那个 16 字节 `Option<Gd<…>>` 的对象身份 | `EffectAudioData::new` 用它做 `set_stream`/`set_volume_db` 的接收者（绑定字符串簇是 `AudioStreamPlayer is_playing set_volume_db get_stream_playback`），但构造路径把它写成 `([rsp], rbp)`、第二字为 0 ⇒ 只能标**推断**；缺一次运行时 hook 打印该句柄 |
| B | `EffectAudioData` 记录的**播放时机** | `process` 里 `play()` 的调用点没有逐指令闭合（`docs/111` §4.4 的地址错位也在这条上）⇒ **推断** |
| C | `tear.mp3` / `humm_2` / `humm_b` / `shepard_2` 的引用 | 仍是负结果（`docs/111` §5.2），本轮没有新证据 |

### 27.8 复现

```text
# 名字与尺寸（arm64 未 strip）
nm -S --defined-only <arm64>/libgraphwarrust.so | grep graphwar_audio_control
# 订阅链：new 里的 adrp/add 指向事件名串；对应 vtable 的第 4 项是 call_mut
#   vtable 地址来自 add x4, x4, #0xf8/0x120/0x148/0x170
# x86 侧函数边界（只读 .so，不需要 Ghidra）
readelf --debug-dump=frames <x86>/libgraphwarrust.so     # .eh_frame 的 FDE
```

---

## 28. `graphwar_graphics_manager.rs` 规格 + **`GraphwarTextureLoader` 到底在哪**（本轮新增：`docs/02` §686 那条"未知"结案）

> 任务是把 `graphwar_graphics_manager`（"22 个完全未知"之一）解出来，
> 并回答 `GraphwarTextureLoader` 的宿主是不是它。**答案：不是**——两者是两个模块。
> 代码落在 `src/graphwar_graphics_manager.rs`，验收在 `tests/graphwar_graphics_manager.rs`。

### 28.1 一页结论

| # | 结论 | 等级 |
|---|---|---|
| 1 | `GraphwarGraphicsManager` 三张表 `HashMap<u32, String>`，在 `+0x18 / +0x48 / +0x78`（步长 **0x30**）= 皮肤 / 脸 / 帽子 | **逐位** |
| 2 | 三个 setter 同形（各 276 B）：写表 + 发 `Skin/Face/HatGraphicsInfo`(51/53/55) | **逐位** |
| 3 | 只订阅两条：`new_connection_event` → `send_all_info_events`；`entity_removed_event` → `handle_entity_removed_event` | **逐位** |
| 4 | `send_all_info_events` 用基数 `0x8000…0033` **加** `0/2/4` 造三个判别值（脸是 `add #2`、帽子是 `orr #4`） | **逐位** |
| 5 | 外观来源只有远端事件：`RemoteEventHandler::handle_{client,server}_remote_event`；另两条旁路是 `GameStateManager::add_target`(skin) / `add_soldier_to_player`(face+hat) | **观测** |
| 6 | **`GraphwarTextureLoader` 属于 `src/graphwar_texture_loader.rs`**（arm64 符号的模块段就是 `graphwar_texture_loader`） | **逐位** |
| 7 | 它持三张 `HashMap<String, Gd<Texture2D>>` 在 `+0x150 / +0x180 / +0x1b0`（同样步长 0x30），表项 **0x28 = 40 字节** | **逐位** |
| 8 | **按名字（`String`）索引**，不是按编号：hash 表 + 逐字节 `memcmp` | **逐位** |
| 9 | 由 `GraphwarRootNode`（`impl INode`）里的**唯一**构造点 `0x39a328` 建一次；`new` **21212 字节** ⇒ 饿汉式一次性加载 | **观测** |

### 28.2 `graphwar_graphics_manager`：6 个函数

| 函数 | x86 vaddr | arm64 vaddr / 字节 | 源码行 |
|---|---|---|---|
| `new` | `0x469390` | `0x49e394` / 396 | 38 |
| `set_skin_graphics` | `0x468c70` | `0x49dd00` / 276 | 60 |
| `set_face_graphics` | `0x468b60` | `0x49dbec` / 276 | 69 |
| `set_hat_graphics` | `0x468a50` | `0x49dad8` / 276 | 78 |
| `send_all_info_events` | `0x468d80` | `0x49de14` / 1036 | 88 |
| `handle_entity_removed_event` | `0x469220` | `0x49e220` / 280 | 108 |

6 个方法名 + 6 个 `panic::Location` 锚双向唯一（`fixtures/name_to_addr.tsv`），
`subscribe_to_events_event_handler` 内联进 `new`（两个闭包 `0x49e338`/`0x49e368`）。

### 28.3 数据形状（逐位）

三个 setter 骨架完全同形，差别只有三处常量：

```text
set_X_graphics(self, player_id: u32, name: &str)
  st = self[8]                        ; 事件通道（+0x10 borrow 标志 / +0x18 emit 入口）
  if st[0x10] != 0 → panic("src/graphwar_graphics_manager.rs")
  event = { tag: 0x8000…|TAG          ; 0x33 / 0x35 / 0x37
            String(cap,ptr,len) @+0x08,
            u32 player_id       @+0x20 }
  emit(st + 0x18, &event)
  map.insert(player_id, name)         ; map = self + 0x18 / 0x48 / 0x78
```

每张表是 hashbrown `HashMap`：
`ctrl@+0, bucket_mask@+8, growth_left@+0x10, items@+0x18, RandomState@+0x20`。
`handle_entity_removed_event` 里三次 `hash(self+0x38 / +0x68 / +0x98)` 正好是
"表基 + 0x20"，**这就是三张表的自证**。

`send_all_info_events`（1036 B）：三个循环，判别值 = 基数 + `k`：
皮肤直接用 `0x8000…33`；脸 `add x19, x9, #2`；帽子 `orr x27, x9, #4`。
（`0x33 | 2 == 0x33`，所以脸那一支**只能**是加法——编译器混用 `add` / `orr` 反而把基数钉死了。）

### 28.4 外观数据从哪来（观测，arm64 全量 `bl` 扫描）

| 调用点 | 所在函数 |
|---|---|
| `0x3e4df4` `0x3e4e84` `0x3e5060` `0x3e50f0` `0x3e5294` `0x3e5324` | `GraphwarRemoteEventHandler::handle_client_remote_event`（`0x3e3ad0`） |
| `0x3e6f34` `0x3e794c` `0x3e7f18` | `GraphwarRemoteEventHandler::handle_server_remote_event`（`0x3e6df0`） |
| `0x4a5868`（skin） | `GraphwarGameStateManager::add_target`（`0x4a5704`） |
| `0x4aaf24` `0x4ab050`（face/hat） | `GraphwarGameStateManager::add_soldier_to_player`（`0x4aaab4`） |

⇒ 名字**只从远端事件**进来（`*_graphics_info_event`），本机不生成。

### 28.5 `GraphwarTextureLoader` 的宿主（问题的正面答案）

arm64 `.symtab` 的模块段直接写着答案：

```text
_ZN12graphwarrust23graphwar_texture_loader21GraphwarTextureLoader3new
_ZN12graphwarrust23graphwar_texture_loader21GraphwarTextureLoader15get_hat_texture
_ZN12graphwarrust23graphwar_texture_loader21GraphwarTextureLoader16get_face_texture
_ZN12graphwarrust23graphwar_texture_loader21GraphwarTextureLoader16get_skin_texture
```

⇒ 它是 **`src/graphwar_texture_loader.rs`**，与 `graphwar_graphics_manager.rs` 平级；
`graphics_manager` 只存 `player_id → 名字`，**贴图本体在 loader**。
`docs/02` §686 把两者混在一起问"谁持有资源表、谁只做加载"，本轮分工是：

* `graphics_manager`：**索引层**（谁穿什么），事件源、三条 info 事件、三张表。
* `texture_loader`：**资源层**（名字 → `Gd<Texture2D>`），三张表 + 3 个 getter + 一次性加载。

**表与索引（逐位）**

| getter | arm64 vaddr / 字节 | 表偏移 | 索引方式 |
|---|---|---|---|
| `get_skin_texture` | `0x40c1cc` / 296 | `+0x150` | `HashMap<String, Gd<Texture2D>>` |
| `get_face_texture` | `0x40c0a4` / 296 | `+0x180` | 同上 |
| `get_hat_texture` | `0x40bf7c` / 296 | `+0x1b0` | 同上 |
| `new` | `0x40c2f4` / **21212** | — | 一次性载入全部 |

三个 getter 同形（296 B）：`items == 0` 快路返回 `None` → `hash(name, state=表基+0x20)`
→ 探 ctrl 字节 → 命中桶比 `len` → `memcmp(key, entry)` → clone 值（8 字节 `Gd`）。
表项 **0x28 = 40 字节**（`mov w25, #0x28`：1 ctrl + 24 `String` + 8 `Gd`，对齐到 40）。
⇒ **按名字索引**（键就是 `res://…` 里的资源名），**不是**按编号。

**创建与所有者（观测）**：`GraphwarTextureLoader::new` 全二进制**只有一个调用点 `0x39a328`**，
落在 `impl INode for GraphwarRootNode`（arm64 `0x399dd0` 起）里；`GraphwarRootNode` 用
`Weak<Rc<RefCell<GraphwarTextureLoader>>>` 持有它（drop 符号里带完整类型路径）。
与既有结论"持有者是 `GraphwarRootNode + 0x16a0`"一致 —— 本轮补上的是**谁调用 `new`**。

**消费者（getter 的全部调用点，观测）**

| getter | 所在函数 |
|---|---|
| skin | `PlayScreenControl::add_player_victory_icon`、`PlayerShowcase`、`PlayerScreenControl::load_items` / `update_buttons_background`、`EntityDrawer::get_entity_skin_sprite`、`SetupControl::update_soldiers` |
| face | `add_player_victory_icon`、`PlayerShowcase`、`load_items`、`EntityDrawer::get_entity_face_sprite`、`update_soldiers` |
| hat | `add_player_victory_icon`、`PlayerShowcase`、`load_items`、`EntityDrawer::get_entity_hat_sprite` |

`EntityDrawer::get_entity_{skin,face,hat}_sprite` 三个**函数名本身**就是 §21/§22
"`EntityDrawer` 从 loader 取三张贴图"的正面证据。

### 28.6 两处需要提醒后来者的歧义

| # | 项 | 现状 |
|---|---|---|
| A | §21/§22 记的"`PlayerShowcase` 自己有三张 `HashMap`（`+0x168/+0x198/+0x1c8`，间距 0x30）" | 这三个偏移**正好等于 loader 三张表的 `items` 字段**（`+0x150+0x18` / `+0x180+0x18` / `+0x1b0+0x18`）。两种读法都能解释字节：① 那是 `get_*_texture` 内联后的表访问被误记成 PlayerShowcase 的字段（**推断**）；② PlayerShowcase 另有一套同形缓存表（**未证**）。**本节不选边** |
| B | `docs/02` §1187 列了 6 个方法（多 `get_chat_texture` / `get_time_mode_texture`） | arm64 `.symtab` 里**只有 4 个**（`new` + 3 个 getter）。缺的两个要么被内联/合并，要么旧表多列 ⇒ **未知** |

### 28.7 复现

```text
nm -S --defined-only <arm64>/libgraphwarrust.so | grep graphwar_texture_loader
# 三个 getter 的表偏移：函数体里 ldr x9,[x0,#0x168/0x198/0x1c8]（= items）
#                       与 add x0,x0,#0x170/0x1a0/0x1d0（= RandomState）
# 构造点：全量反汇编里 bl 0x40c2f4 只有一个（0x39a328，在 GraphwarRootNode 的 INode impl 里）
```

## 29. 靶子 / 特效 / 录像 / 回放 七模块（本轮新增：`docs/123` 的判定点结案 + `video_writer` 不是"猜错的名字"）

> 任务：`graphwar_{target,entity_effect,effect}_manager` / `graphwar_game_recorder` /
> `graphwar_video_writer` / `graphwar_replay_control` / `graphwar_texture_loader`。
> 代码落在同名 `src/*.rs`，验收在 `tests/` 同名文件。
> ⚠️ 本节**只**回答已经能指到地址的部分；推断一律标出来，未知一律列在 §29.7。

### 29.1 一页结论

| # | 结论 | 等级 |
|---|---|---|
| 1 | `target_manager` 是**一张 `HashSet<u32>`**（桶距 4、值类型 `()`），只有 3 个可归属函数 + 被内联的 `add_target` | **逐位** |
| 2 | 它**没有** alive 字段、**没有**任何重置分支 ⇒ `docs/123` §2.5「不在目标管理器里」在指令级成立 | **逐位** |
| 3 | 「打不全就全部复原」的判定点在 **`GameStateManager::queue_end_turn_trigger::{{closure}}`**（arm64 `0x4abc00`）：**回合末**、两队都还有人活着、`self[+0x11d]==1` ⇒ 遍历 `target_manager` 的集合并 `life_manager.set_alive(id, true, 0)` | **观测** |
| 4 | 死亡特效**不是死亡时判定的**：`execute_results` 拿 `entity_effect_map[entity_id]` 当类型、拿**会话级自增计数器**当 `effect_id`（**§33.6 改正了旧稿的「实体 id」**）；**查不到就一条都不发** | **逐位** |
| 5 | ⇒ `AshEffect` / `DeathEffect` 的分界在**实体出生登记**（`EntityEffectInfo`），这解释了 `docs/141` 的 19 例；**登记规则已解到指令**（士兵看皮肤 `bot_` 前缀、靶子恒 `Spark`）——见 §33 | **逐位** |
| 6 | `effect_manager`：登记 + 广播 `EffectInfo`(44)；`tick` 只回收 **`start_tick + 3600 <= now`** 的记录，不发事件 | **逐位** |
| 7 | `EffectType` 四变体判别值 `0..3` = `ExplosionEffect/DeathEffect/SparkEffect/AshEffect`（`.rodata 0x19caf8` 首尾相接） | **逐位** |
| 8 | `game_recorder` 录 **32 条**服务端广播事件（`{"event":…,"tick":N}` 逐行），**`GameStateInfo==EndingGame`** 时落盘到 **`user://replays/<unix 秒>`**（gzip，flate2） | **逐位** |
| 9 | `video_writer` **真的是录视频**：`openh264::Encoder`（H.264）+ `minimp4` 封装 MP4，**60 fps**，轨道名 `Graphwar Clip`，`FileAccess` 一次写完 | **逐位** |
| 10 | `texture_loader` 是 **4 个方法不是 1 个**（矩阵那个 1 是 `panic::Location` 口径的下限）；三张 `HashMap<String, Gd<Texture2D>>` @ `+0x150/+0x180/+0x1b0`，**119 条** `res://*.svg` | **逐位** |
| 11 | `replay_control`：列表**异步**加载（`mpmc` 通道 + 后台线程 `load_game`），四个模式按钮 + `set_button_icon`，`process` 按 tick 推进并重放几何 | **观测** |

### 29.2 (a) 靶子重置的判定点

`docs/123` §3.2 列了三条候选、全部出局；本轮的答案在**另一处**：

```text
GameStateManager::queue_end_turn_trigger::{{closure}}   arm64 0x4abc00 (0x58c)
  turn_count += 1 ; add_event(TurnCountInfo{58, turn_count})        ; 0x4abc20-0x4abc5c
  w23 = if turn_count < self[+0xcc] { 0 } else { self[+0xc8] }      ; 0x4abc60-0x4abc78
  (t1, t2) = get_alive_teams()                                      ; 0x4abc7c
  if (w23 & 1) == 0 && t1 && t2 && self[+0x11d] == 1 {              ; 0x4abc80-0x4abc94
      for id in target_set { life.set_alive(id, /*alive=*/1, 0) }   ; 0x4abea8-0x4abef8
  }
```

* 「谁会写 `LifeInfo{alive:true}`」是反查出来的：全库构造判别值 27 的位置**只有两处**
  （`life_manager::send_all_info_events` `0x497240`、`set_alive` `0x497cb0`）；
  `set_alive` 的全部调用点是 5 个，其中唯一带条件的就是这个闭包；
* 与 `docs/123` §0 的①③④⑤完全一致：**翻 alive + 广播 + 不重建实体 + 不恢复障碍洞**；
* 三个条件里的 `self[+0x11d]`（u8）是**推断**为「一発で全部」关卡的标志位，
  `+0xc8/+0xcc` 与 `(w23 & 1) == 0` 的用意**未定**（见 §29.7）。

**`target_manager` 里没有这条规则**：它连「谁死了」都不存 —— 表项 4 字节、
值类型 `()`，三个可归属函数里唯一写操作是 `remove(&entity_id)`。

### 29.3 (b) 死亡时发哪个特效

`GraphwarGameStateManager::execute_results` 里有两处 `EffectInfo`（44）的生产点：

| 生产点 | `effect_id` | `effect_type` | 语义 |
|---|---|---|---|
| `0x4a89ec` | **自增计数器**（`ldxr/stxr`） | **恒 0** = `ExplosionEffect` | 弹道停止/命中的爆炸 |
| `0x4a8cb0` | **同一个自增计数器**（`0x4a8c68` 的 `ldxr w23,[x28]`）〔§33.6 改正：旧稿误记成「实体 id」〕 | **`entity_effect_map[entity_id]`** | 死亡 |

第二处的查表就是 `GraphwarEntityEffectManager` 的 `HashMap<u32, EffectType>`（桶距 8，
键 `u32` 在 +0、值 `u8` 在 +4）：`hash_one(+0x50, &entity_id)` → 键比较
`subs wzr, w23, w14` → 命中后 `ldurb w21, [x13, #-0x4]`。**未命中分支 `0x4a8c38`
直接释放借用、跳过 `add_event`**。

⇒ **分界条件**：这个实体**出生时**被 `EntityEffectInfo` 登记成什么，死亡就发什么；
没登记就什么都不发。任何 `unwrap_or(DeathEffect)` 都会让 `docs/141` 那 19 例继续错。

**登记规则在 §33 解完了**（士兵：皮肤 `bot_*` ⇒ `Ash`、否则 `Death`；靶子：`Spark`；
迟到的 `SkinGraphicsInfo{bot_*}` 会改写），那里还有 6 个写入点的地址与数据侧 899/953 的复核。

### 29.4 (c) 录像写什么、何时写、写到哪

```text
new       : 32 条订阅 = 24 条 *_info_event + 8 条同样单向广播的
            (entity_removed / remove_team / function_fire / function_active /
             function_points / clear_obstacles / add_obstacle / destroy_obstacle)
            一条 *_request_event 都不订；符号表里只有一个闭包 ⇒ 32 个 Box 同一个类型
on_event  : tick = get_module_wk(self+0x40)[+0x58] ; events.push({tick, event})
            if GameStateInfo(30):
                state == 6 EndingGame ⇒ 上升沿落盘
                state == 1 Setup && 上一条是 6 ⇒ 清空缓冲（新一局）
save_game : DirAccess::make_dir_recursive_absolute("user://replays/", 15)
            path = "user://replays/" + SystemTime::now().duration_since(UNIX_EPOCH).as_secs()
            FileAccess::open(path, WRITE) → GzEncoder(flate2 1.0.30) → 每行
            '{"event":<GraphwarEvent 的 serde 外部标签>,"tick":N}'
```

`EventInfo` = **0x50 字节** = `GraphwarEvent` 0x48 + `tick`（u32 + 对齐）。
写侧（反汇编 + flate2 的 `panic::Location`）与读侧（`src/graphwar_replay_player.rs`
解析 400 份真实回放）**逐字吻合**（T69：当时 400 份，现快照 401 份）。

### 29.5 (d) `video_writer` 到底是什么

**是录像导出，不是别的东西被我们猜错名字。** 被调者符号名把链路钉死：

| 步骤 | 证据 |
|---|---|
| H.264 编码 | `openh264::encoder::Encoder::new`(`0x4499b0`) / `encode_at`(`0x449cb0`) / `EncodedBitStream::write_vec`(`0x449cd8`) |
| RGB→YUV | `openh264::formats::rgb::{Rgb,Rgba}SliceU8::new` + `YUVBuffer::read_rgb` |
| MP4 封装 | `minimp4::Mp4Muxer::init_video`(`0x449550`) / `minimp4::writer::write_mp4`(`0x449564`) / `MP4E_close` |
| 帧率 | `mov w1, #0x3c` = **60** |
| 轨道名 | `.rodata 0x19ddaf` = `Graphwar Clip`（13 字节，`mov w5,#0xd`） |
| 落盘 | `FileAccess::open(path, 2)` + `store_buffer(PackedArray<u8>)` |

构造 `new(w, h, flag)` 把宽高**向上取偶**（`w + (w & 1)`，`0x4499d8`/`0x4499dc`），
存 `+0x14e8/+0x14ec`（原始）与 `+0x14f0/+0x14f4`（取偶）。`minimp4` 自己的
`panic::Location` 也出现在 `write_video` 的 Location 表里 ⇒ 依赖是函数级确认的。

### 29.6 七个模块的函数清单

| 模块 | arm64 方法数 | 可归属（x86 锚） | 本轮落码 |
|---|---|---|---|
| `graphwar_target_manager` | **3**（`new` + 2 闭包）+ 内联 `add_target` | 4 枚锚（`:35:24` `:65:26` `:74:30` `:84:18`） | 全 |
| `graphwar_entity_effect_manager` | **3** + 内联 `add_entity_effect` | 4 枚锚（`:35:31` `:57:26` `:67:30` `:77:18`） | 全 |
| `graphwar_effect_manager` | **5**（含 `EffectType::deserialize`） | 2（`tick` `0x519d80`；`add_effect` 只在内联副本里） | 全 |
| `graphwar_game_recorder` | **3** | 4 枚锚（`:107:105` `:108:41` `:150:81` `:156:74`） | 全（gzip 只做文本侧） |
| `graphwar_video_writer` | **3** | 4 枚锚（`:61:37` `:125:41` `:154:56` `:154:93`） | 结构全；**不产 MP4**（无 openh264） |
| `graphwar_replay_control` | **4** | 2（`process` `0x4c6f40`、`update_replay_list` `0x523410`） | 结构全；时钟字段未解 |
| `graphwar_texture_loader` | **4** | 1 枚锚（`:145:47`，落在 `new`） | 三张表全（值是路径字符串，不是 `Gd`） |

`coverage-matrix` 里记的「1 个可归属函数」= `panic::Location` 口径的**下限**，
不是模块规模：`texture_loader` 的 3 个 getter 一次都不 panic，所以数不到。

### 29.7 未定项（都带地址，可直接接手）

| # | 未定 | 已知 |
|---|---|---|
| 1 | `self[+0x11d]`（u8）是哪个关卡字段 | 必须 `== 1` 才复原；**推断**为「一発で全部」标志 |
| 2 | `self[+0xc8]` / `self[+0xcc]` 与 `(w23 & 1) == 0` | `+0xcc` 参与 `turn_count <` 比较；偶数要求**无解释** |
| 3 | `set_alive` 第三参数（`w3 = 0`） | 第二参数是 `alive`；第三个**未知** |
| 4 | `tick` 取的模块身份 | `get_module_wk::h4ae2b3f89e2f8a81` 被 recorder / turn_manager / function_manager / gsm 共用，读 `+0x58` 当 tick；**推断**为 `TickHandler`（`TypeId` 常量不在符号里） |
| 5 | `video_writer` 第三参数（`+0x14f8` 的 bool） | 设 `EncoderConfig` 的某个字段，字段名没逐条读 |
| 6 | `replay_control::process` 的时钟字段 | 6760 字节，只知按 tick 推进 + 引用 `graphwar_plane.rs:174/179`（会重放几何） |
| 7 | `texture_loader` 里 `ranks/` 与 UI 图标的查询入口 | 加载了 50 张（22 徽章 + 28 图标），**没有任何按名字取它们的方法** |
| 8 | 士兵出生时登记的实体特效类型 | 回放侧可统计，代码侧未定位构造点 ⇒ 不给默认值 |

### 29.8 复现

```text
ARM=.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so
nm -S --defined-only $ARM | grep -E "graphwar_(target|entity_effect|effect)_manager|game_recorder|video_writer|replay_control|texture_loader" | grep -v core3ptr
# 判定点：反查 set_alive(0x497bb0) 的调用点，看 0x4abc00 那段三个条件
# 死亡特效：搜 0x800000000000002C (EffectInfo=44) 的 mov 立即数对 → execute_results 两处
# 录像格式：0x3d8184 里 "user://replays/" + u64 Display + FileAccess::open(...,2)
# 视频：0x4494e4 的 bl 目标全是 openh264/minimp4
# 纹理表：0x40bf7c/0x40c0a4/0x40c1cc 里 ldr [x0,#0x1c8/0x198/0x168] + add x0,x0,#0x1d0/0x1a0/0x170
```

## 30. 最后一批杂项小模块：11 个"至今没定性的东西"逐条结案（本轮新增）

本节处理的是 `docs/02-module-map.md` §18.4 / §17.5 里那批**可归属函数 0~2 个**的模块。
它们每个都不大，但每一个都曾经是"我们知道名字、不知道它是什么"的空白。
**0 个可归属 ≠ 没内容**：`graphwar_game_info` 一整个结构体、`graphwar_event_queue`
全游戏的发件箱，都在这批里。

### 30.0 证据链与新工具（读结论前先看这一节）

本轮**没有**用 Ghidra 伪代码下任何结论，只有三类证据：

| 代号 | 来源 | 怎么复核 |
|---|---|---|
| **A** | **2.0.60 arm64 未 strip 版**的 `.symtab`（`graphwar_crash_reporter` 等 0 锚模块**只在这里有名字**） | `nm -C -S --defined-only $ARM \| grep graphwarrust::<模块>::` |
| **B** | **arm64 `bl` 图**：把 `.text` 按 `bl` 目标聚成 caller/callee（符号表给了函数边界，不需要 FDE） | 见本节 §30.10 的复现命令 |
| **C** | **x86-64 目标**的 `panic::Location` 锚 + `.rodata` 字面量直引 | `../.venv/bin/python tools/loc_xrefs.py loc src/<模块>.rs` |

**为什么必须用 A**：x86 目标被 strip，`docs/02.md` §17 的模块名是从 `.rodata` 残留的
`src/<mod>.rs` 字面量反推的。**而这 11 个模块里有 6 个连一个字面量都没有**：

```text
                       arm64 src/<mod>.rs 字面量     x86 同
graphwar_player_config            0                    0
graphwar_game_info                0                    0
graphwar_event_queue              0                    0
backtracer                        0                    0
function_token                    0                    0
graphwar_crash_reporter           8                    8
```

⇒ 这 5 个模块在 x86 目标上**没有任何字符串可用作搜索键**，只能靠 arm64 的符号名 + 行为指纹
搬回来。这也解释了为什么它们长期停在"未做"：**不是没做，是没有入口**。

（`graphwar_crash_reporter` 的 8 份是唯一的异常值：其它模块各 1 份。它见 §30.3。）

### 30.1 `polish_notation_converter` —— **活代码，而且是解析器的后半段**（旧结论要改）

**问题 a 的答案：活的，删了 `sin(x)^2` 的语义就没了。唯一调用者是 `MathFunction::new`。**

x86 目标 `0x4f5450`（`src/polish_notation_converter.rs:36:52` / `116:55` 两个锚，`逐位`）。
`tools/loc_xrefs.py` 的 `calls` 表里它的调用点有三个：`0x4edd1f`、`0x4f56b3`、`0x4f5721`——
后两个是**自递归**，第一个在 `MathFunction::new`（`0x4ed670`）里。arm64 版同构：
`PolishNotationConverter::reorder_recursive`（`0x44db78`）← `MathFunction::new`（`0x446c4c`）+`0x28c`。

调用点上下文（`逐位`，x86 `0x4edcc9..0x4edd24`）：

```text
4edcc9  mov 0x120(%rsp),%rdx        ; rdx = 输入 token 数 len
4edce9  movq $0x0,0xa8(%rsp)        ; output Vec: cap=0
4edcf5  movq $0x8,0xb0(%rsp)        ;             ptr=8（16 字节对齐的 dangling）
4edd01  movq $0x0,0xb8(%rsp)        ;             len=0
4edd0d  test %rdx,%rdx ; je 跳过     ; len==0 就不调用
4edd12  dec %rdx                    ; end = len-1   ← 闭区间
4edd15  lea 0x90(%rsp),%rdi
4edd1d  xor %esi,%esi               ; start = 0
4edd1f  call 0x4f5450
```

**修正 `docs/03-function-language.md` §13 的口径**：那里写的"解析器 `MathFunction::new` 自己就做分词"
**只对了一半**。它自己做的是**分词**（正则 + `FunctionToken::new`），
但**括号、优先级、缺操作数补 0 全在 `polish_notation_converter` 里**。
分词产物是**中缀**的，且**含两个额外 token：tag 18 `(`、tag 19 `)`**（`逐位`，
`FunctionToken::new` 的单字节跳转表里 `'('` → 18、`')'` → 19）。这两个 tag 在
`docs/03` 的 `0..=17` 表里**没有**，因为它们是**中间表示专用**、转换完就消失。

#### 30.1.1 原版正则（**第一次逐字节拿到**，`逐位`）

`.rodata` 里 77 字节，arm64 `0x19dcb4` 与 x86 `0x1c4347` **逐字节相同**：

```text
[0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e
```

三个可观测后果：

* **交替顺序 = 优先级**：`y'` 在 `y` 前、`exp` 在 `e` 前、`sqrt|log|abs|sin|cos|tan|ln` 全在 `n|e` 前。
* **`5.` 只切出 `5`**：尾部那段 `[0-9]+` 硬性要求数字，孤立的 `.` 被 `find_iter` 丢掉。
* **没有任何"插乘号"**：`2x` 只切出 `2`、`x` 两个 token，中间不补 `*`。

在此之前还有两步**字符串重写**（`逐位`，`MathFunction::new` 开头）：

```text
逐字节 to_ascii_lowercase   （sub w12,w11,#0x41 ; cmp w12,#0x1a ; orr w11,w12,w11）
str::replace("pi", "n")     （0x19dcaf len=2 → 0x19dcb1 len=1）
str::replace("π",  "n")     （0x19dcb2 len=2，字节 CF 80）
```

⇒ `docs/03` 的 "`pi`/`π`/`n` = π" 的**机制**在这里：三者先被折成同一个单字符 `n`，
再由 `FunctionToken::new` 的**单字节**表映射成 `CONST(π)`。`FunctionToken::new` 里残留的
`"pi"` 那一臂（`0x3c0dea`）是**死臂**。

#### 30.1.2 算法：递归找"这一层的根"，**不是** shunting-yard

一个操作符栈都没有。`reorder_recursive(&mut self, start, end)`（`end` **闭区间**）：

1. 在 `[start, end]` 扫一遍，`depth` 数括号（18 `+1`、19 `-1`，`0x4f550c..0x4f551a`）；
2. 只在 **`depth` 最小**的那一层里挑 **`PRECEDENCE[tag]` 最大**的 token 当**根**
   （`0x4f5533`；数值大 = 结合松 = 根）；
3. 根 push 进 `output`（`0x4f5490`），然后：
   * 一元（`neg`=5，或 `sqrt..tan`=9..=16）：**不递归**，`start = root+1` 接着扫
     （`0x4f54ba` 的 `tag-9 < 8`）；
   * 原子/常量（`0/e0007` 掩码 = `{0,1,2,17,18,19}`，`0x4f5688`）：本层结束；
   * 二元：递归左 `[start, root-1]`（`0x4f56b3`）、递归右 `[root+1, end]`（`0x4f5721`），
     **`+`/`-` 缺哪边就补 `CONST 0`**（`0x4f56f7` / `0x4f575f` 的 `movq $0x11`）。

优先级表（`逐位`，`.rodata` `0x1c4838`；`0x1c4888` 是**同一张表的第二份拷贝**，
链接器没合并 —— 别误当成两张不同的表）：

```text
tag  0  1  2   3  4   5   6  7   8   9 10 11 12 13 14 15 16  17
值   2  2  2   7  7   4   6  6   4   3  3  3  3  3  3  3  3   2
     x  y  y'  +  -  neg  *  /   ^  sqrt log ln exp abs sin cos tan const
```

**`docs/03` 里"`^` 左结合"和"`+` 补 `CONST 0`"的机制现在都在这一节了**：

* **平级左结合**：两个二元相遇时判据是 `PRECEDENCE[new] >= PRECEDENCE[best]`
  （`0x4f55ca` `jae`，三档 `+/-`=7、`*/ /`=6、`^`=4）；`>=` ⇒ 后出现的当根 ⇒ 左结合。
* **一元右结合**：一元相遇走的是 `PRECEDENCE[best] < PRECEDENCE[new]`
  （`0x4f5565`/`0x4f557b` `jb`，**严格**小于）⇒ 先出现的当根 ⇒ `sin cos x` = `sin (cos x)`。
* **补洞只对 `+`/`-`**：`0x4f56c7` 的 `cmp $2,%edx`（`tag-3 < 2`）把范围锁死在 tag 3/4。

**新发现（本轮）**：词法器**不产 `neg`（tag 5）**。`FunctionToken::new("-")` 给的是**二元减 4**
（`逐位`，单字节跳转表）。⇒ `-x` 在词法层就是 `(- x)` 两个 token，靠"缺左操作数补 `CONST 0`"
变成 `(- 0 x)`。tag 5 的产生点**本轮未定位**（`未知`；候选 `FunctionRandomizer::mutate_fine_tune`）。

#### 30.1.3 结构体布局（`逐位`，两架构一致；`repr(Rust)` 被重排过）

```text
+0x00 input.cap   +0x08 input.ptr   +0x10 input.len
+0x18 output.cap  +0x20 output.ptr  +0x28 output.len
```

两个 `Vec` 都装**同一个类型**（16 字节 token）⇒ `PolishNotationConverter`
依赖 `function_token`，不是泛型。**没有 `new` 符号**：结构体在 `MathFunction::new` 里就地构造，
所以本模块符号数 = 1。

### 30.2 `function_token` —— **就是那个 16 字节 token，外加一张字符串表**

`FunctionToken` = `{ tag: u64, value: f64 }`，与 `docs/03` §2 的编码、本 crate 的
`Token`/`Function` **同一个东西**。本模块**唯一多出来的**是
`FunctionToken::new(&str)`（arm64 `0x3c0da0`，860 字节，**唯一调用者**
`MathFunction::new`+`0x28c`）—— 把正则切出的**一个片段**变成 token。

顺序（`逐位`）：

1. `parse::<f64>()` 成功 ⇒ `CONST`(17) + 值（`0x3c0dbc` 的 `float_parse`，失败分支 `0x3c0e3c`）；
2. 否则按**长度**分派：`cmp x20,#0x1/#0x2/#0x3/#0x4` 四张表。

| 片段 | tag | 备证 |
|---|---|---|
| `x` `y` | 0 / 1 | 单字节表（`'x'` → `0x3c0ed0`，`x0` 已清零 ⇒ 0） |
| `y'` | 2 | 16 位比较 `0x2779` |
| `+` `-` `*` `/` `^` | 3/4/6/7/8 | 单字节表 |
| `sqrt` | 9 | 32 位比较 `0x74727173` |
| `log` `abs` `sin` `cos` `tan` `exp` | 10/13/14/15/16/12 | 3 字节表 |
| `ln` | 11 | 16 位比较 `0x6e6c` |
| `n` | `CONST(π)` | `0x3c10cc`，`ldr d0` = `0x400921fb54442d18` = 3.141592653589793 |
| `e` | `CONST(e)` | `0x3c1058`，`0x4005bf0a8b145769` = 2.718281828459045 |
| `(` `)` | **18 / 19** | 单字节表 + `0x3c1074` 的 `cinc` |
| `ˆ`(U+02C6) | **8** | 16 位比较 `0x86cb`，**这条以前没有任何文档记过** |
| 其它 | **20** | `mov w0,#0x14`；本 crate 映射成 `None` |

tag **20 = 无效**。因为正则封闭，这一档**不可达**（`逐位` + 推理）。

### 30.3 `graphwar_crash_reporter` —— **崩溃日志的上报端**（**问题 b 的答案**）

**它是什么**：不是"崩溃时抓栈"，而是**把上次留下的崩溃日志发去收集服务器**的组件。
上报（`graphwar_crash_reporter`）与落盘（`backtracer`）**是两个模块**。

三个函数（`逐位` arm64 符号表；0 个 `Location` 锚，所以 x86 只能靠指纹，见 §30.8）：

| 符号 | arm64 | 字节 |
|---|---|---|
| `GraphwarCrashReporter::send_pending_report` | `0x4ca444` | 1136 |
| `GraphwarCrashReporter::resolve_default_address` | `0x4ca8b4` | 980 |
| `GraphwarCrashReporter::clear_report` | `0x4ca340` | 260 |

**上报到哪**（`逐位`）：`resolve_default_address` 里 **`mov w8,#0xa7dc` 出现两次** ⇒
**`CRASH_REPORT_PORT = 42972`**，与 `.rodata` 的 clap 帮助原文
`e.g. 127.0.0.1:42972` 对得上。三级回退：

1. CLI/环境 `--crash_report_address` / `CRASH_REPORT_ADDRESS`
   （clap 名 `crash_report_address`，命令行风格 `crash-report-address`）；
   失败 → `Failed to parse --crash_report_address: `
2. 否则 **全局服务器地址 + 42972**（帮助原文：*"…the game's global server address is
   reused with `CRASH_REPORT_PORT`"*）；全局地址来自
   `https://graphwar.com/graphwar_II_ip.txt`（39 字节字面量，`mov w1,#0x27`）；
   失败 → `Failed to parse global server address for crash reporting: `
3. 都没有 → `Crash report pending but no crash report server address is available.`，
   **什么都不发**，日志留在盘上等下次。

**什么时候装钩子 / 什么时候发**（`观测`，arm64 `bl` 图；这是**问题 b 后半**的答案）：

```text
<GraphwarRootNode as INode>::ready  +0x30  →  backtracer::Backtracer::install_panic_log_hook
<GraphwarRootNode as INode>::ready  +0x44  →  GraphwarCrashReporter::send_pending_report
```

⇒ **每次进主场景**（`ready` 是 Godot 虚函数，会被反复回调）装一次钩子、补发一次上次的日志，
**不是 `main()` 里一次性**。顺序是"先装钩子、再补发"。

**为什么 2024 版完全没有它**（`观测`）：2024-07-30 版 `0 符号 0 字符串`，2026 版有
**8 处** `src/graphwar_crash_reporter.rs:NN` 字面量（其它模块各 1 处，全库唯一）。
⇒ 是**后加的功能**，不是我们漏扫。8 处对应 8 个 panic 分支（`:54/62/65/68/82/87/92/100`）。
**这 8 条为什么没配上 `Location` 结构体**仍未解（`未知`）：它们是
`\x01[\xc0&] src/graphwar_crash_reporter.rs:82 - ` 这种**带长度前缀的拼装串**，
既不被 `lea` 直接引用、也不在 `.data.rel.ro` 的 `(&str,len)` 槽里
（`tools/loc_xrefs.py` 的 `refs_to` 与 `string_slots` 双向都查不到）。
**推断**：它们是 `format_args!` 的**提升常量**（`.rodata` 里的 `Arguments` 片段），
被 `.data.rel.ro` 里一个**非 `(&str,len)`** 形状的槽引用，而本仓库的槽扫描器只认后者。

**五个结局**各有可 grep 的字面量：`Crash report sent to ` / `Failed to send crash report to ` /
`Failed to connect to crash report server at ` / `Failed to clear crash log at ` / 上面那条 pending。

`clear_report`（`逐位`）= **把日志 truncate 成空**：`bl std::fs::write::inner` 之后紧跟
`chrono::Utc::now` + `format_inner`（写失败才拼错误串），时间格式 `%Y-%m-%d %H:%M:%S`。

### 30.4 `backtracer` —— **panic 钩子 → 崩溃日志落盘**（**问题 e 前半的答案**）

**它是什么**：`Backtracer::install_panic_log_hook`（arm64 `0x4becec`，876 字节）
+ 它的闭包（`0x4bf058`，960 字节，**钩子本体**）+ 两个静态量
`CRASH_LOG_PATH`（`0x8b4380`）与 `OS_NAME`（`0x8b43a0`）。
**它不上报**（那是 §30.3），只往 `user://crash_log.txt` 追加。

**有界否定**：arm64/x86 两侧，本模块的 `bl` 目标里**没有** `Backtrace::capture`。
⇒ **名字误导**：它不抓栈，只写日志。这是本轮之前没人验证过的一点。

`OS_NAME` 的**取值**未读出（`未知`）；用途**推断**为区分 Android/Linux/Windows 三份构建。

### 30.5 `graphwar_event_queue` —— **它不是 manager，是全游戏的发件箱**（**问题 c 的答案**）

**为什么不在 25 个 manager 的注册表里**（`观测`）：

1. **持有者不是容器，是 `GraphwarGameClient`**：
   `core::ptr::drop_in_place<RefCell<GraphwarEventQueue>>` 的调用者是
   `GraphwarGameClient::new +0xcdc`（落在 `new` 的恐慌清理段里 ⇒ 局部构造）与 `Rc::drop_slow`。
   其余所有 manager 拿的是 **`Weak<RefCell<GraphwarEventQueue>>`**。
   ⇒ **一个 `Rc` 主人 + 一堆 `Weak` 用户**，不是 `GraphwarModuleContainer` 的成员。
2. **形态不像 manager**：manager 的形态是 `new` + `subscribe_to_events_event_handler`
   + `send_all_info_events`；本模块只有 `add_event` 与 `send_buffer` 两个函数，
   **没有 `new`、没有订阅、没有 `send_all_info_events`**。
3. **它是所有人的出口**：`add_event`（arm64 `0x3d7a40`，276 字节）有 **200 余个**直接调用点，
   覆盖 `game_state_manager` / `function_manager` / `life_manager` / `team_manager` /
   `player_manager` / `soldier_manager` / `turn_manager` / `obstacle_manager` /
   `mode_manager` / `color_manager` / `graphics_manager` / `game_client` / `game_server` /
   `remote_event_handler` / `setup_control` 的每个 `set_*` / `handle_*` / `send_all_info_events`。

**它被谁持有**：`GraphwarGameClient`（`Rc<RefCell<>>`）。

**一条反常如实记录**：`send_buffer`（`0x3d793c`，260 字节）在 `bl` 图里**只有 1 个直接调用者**
——`GraphwarLevelGenerator::generate_level_custom +0x424`。三种解释（**不选定**，标 `推断`）：
被内联进各 `tick` / 走函数指针槽 / 真的只有关卡生成主动冲刷。
要定死需要 `tools/ptr_slots.py` 那类间接派发扫描，**本轮未做**。

### 30.6 `graphwar_mode_manager` —— **3 套模式，不是 4 套**（**问题 d 的答案**）

**它是不是"当前模式的唯一真相"？不是。**

* **它拿 3 套**：`AxisMode` / `FunctionMode` / `TimeMode`（arm64 符号表里三个 setter
  `set_axis_mode` `0x497dc8`、`set_time_mode` `0x497e44`、`set_function_mode` `0x497ec0`，
  各 124 字节，**函数体形状完全相同**：`borrow_mut` → 写 1 字节 → `add_event` ×1）。
  **`TurnMode` 不在这里** —— 在 `graphwar_turn_manager`
  （`GraphwarTurnManager::set_turn_mode`；`TurnMode` 序列化臂 x86 `0x479310`，`docs/07` §5.3.3）。
  ⇒ `docs/16-client.md` §16 的"四格模式"是**界面上的四个按钮**，不是同一个 Rust 结构体。
* **谁写它**（`观测`，`bl` 图）：`set_axis_mode` / `set_function_mode` ←
  **只有** `GraphwarRemoteEventHandler::handle_server_remote_event`；
  `set_time_mode` ← `GraphwarLevelManager::setup_level` + 同上。
  ⇒ 写入方是**服务器遥控**与关卡装载，**UI 按钮不直接写**。
* **为什么权威不在它**：客户端按钮走
  `GraphwarGameStateManager::request_{axis,function,turn,time}_mode_change`
  → 发 18/19/20/21 请求 → **服务器**回 45/46/47/48 Info 才落值（`docs/07` §4）。
  ⇒ 本模块是**服务器状态的副本**。
* 枚举取值**不重抄**：`docs/07` §5.2 已经穷举（`逐位`）。

`0x4b07a0` 上**三个** `__FieldVisitor::expecting` 是同一地址（14 字节的同一函数体）——
链接器把三个枚举的同形小函数合并了，别误读成"只有一个枚举"。

### 30.7 剩下 5 个：logger / draw_util / player_config / campaign_control / game_info

| 模块 | 一句话定性 | 证据 |
|---|---|---|
| `graphwar_logger` | **进程内调试日志 HTTP 端点**：`new` 里 `bl` 到 **`tiny_http::Server::new` ×2** + `to_socket_addrs` ×2；`log` 收的是 **`OsString`**（`RawVec<OsString>::grow_one`）；端口来自 clap `LOGGER_PORT`。`new` ← `RootNode::init`，`log` ← `RootNode::process_button_pressed` | `观测` |
| `graphwar_draw_util` | **不画东西**（上一轮的有界否定升级为正面定性）：`get_team_overview`（arm64 `0x4c3b38`）**4 次** `GraphwarModuleContainer::get_module` + 8 次 `Rc::drop_slow`，0 次 draw API ⇒ 它是"取队伍数据"的容器访问器；7 个调用者全是 `draw`/`process`/`update_*_label`/结算面板 | `观测` |
| `graphwar_player_config` | 8 个函数全定位；`new`→`load`（唯一）、三个 `set_*`→`save`；**`set_skin/face/hat` 没有直接调用者，因为它们是 gdext 导出方法**（`lock` 的调用者里有 `handle_fallible_call`）；`load` 用 `FileAccess::get_as_text` + `trim_matches`、`save` 用**一次** `store_string` ⇒ 文本存档、非 JSON | `逐位`/`观测` |
| `graphwar_campaign_control` | 4 个函数；存的是**字符串**、`get_level_as_int` 再用 `StrSearcher` 抠数字；`show_hide_campaign_levels` 用 `GraphwarNodes::get_node_by_name` + `<u32>::_fmt` 拼节点名按键显隐 | `逐位`/`观测` |
| `graphwar_game_info` | **`GameInfo` 的家在这里，不在 `graphwar_event.rs`**（serde impl 路径 `graphwarrust::graphwar_game_info::_::<impl Serialize for …::GameInfo>`）；0 个可归属函数是因为两个 impl 都在 `_::` 匿名模块下；两条进出口：`serialize` ← `GraphwarLanBroadcasterV6::process`，`visit_str` ← `serde_json::deserialize_struct` ⇒ **LAN 发现是 JSON**，且它是 `GameInfoEvent`（判别值 62）的新类型载荷 | `观测` + `逐位` |

`graphwar_player_config` 的字段偏移沿用 §26 的观测（名字 `+0x00`、皮肤 `+0x60`、脸 `+0x78`、
帽 `+0x90`、变更计数 `+0xa8`）。`+0x10..0x60` 那 80 字节是**解锁表**，
正好解释 8 个函数里为什么有 2 个专管 `lock`/`unlock`。

### 30.8 这 6 个 0 锚模块在 x86 目标上的落点（**证据等级不同，别一锅端**）

| 模块 | x86 候选 | 等级 | 依据 |
|---|---|---|---|
| `polish_notation_converter` | `0x4f5450` | **逐位** | `src/polish_notation_converter.rs:36:52` / `116:55` 两个 Location 锚 |
| `graphwar_draw_util` | `0x4be6e0` | **逐位** | `28:53 / 30:51 / 31:41 / 33:42` 四个锚 |
| `graphwar_campaign_control` | `0x418820` | **逐位** | `94:107` 锚（`get_level_as_int` 的 `StrSearcher` 分支） |
| `graphwar_logger` | `0x3b6c70`（208 字节，只 `bl` 到 memcpy ⇒ **`log`**）/ `0x44dd60`（1584 字节，`bl` 到一组 format 目标 ⇒ **`process` 或 `new`**，未进一步区分） | **逐位**（锚）| `12:37` / `44:64` 两个锚 |
| `graphwar_crash_reporter::send_pending_report` | `0x438220` | **观测** | 函数体直引 `.rodata 0x1c04fb` = `Crash report pending but no crash report server address is available.` |
| `graphwar_crash_reporter::clear_report` | `0x4c5fa0` | **观测** | 2 条指令直引 `user://crash_log.txt`（`0x1c2b89`） |
| `backtracer::install_panic_log_hook` | `0x4b8bd0` | **推断** | 1 条指令直引 `user://crash_log.txt`；体量 0x… 与 arm64 876 字节的比值落在 0.61–1.19 闸内 |
| `graphwar_crash_reporter::resolve_default_address` | `0x4c6520` | **推断** | 被 `0x438220` 直接调用 + `bl` 到 TCP 相关目标；体量 1152 vs arm64 980 = 1.176（闸内） |
| `graphwar_mode_manager` | 6 个锚落在 **21** 个函数上 | **逐位**（锚）| `132:26/133:26/134:26` 三锚同落 **`0x5185a0`**（该函数 `calls` 为空、只在指针表里被用）；其余锚（`79:26`/`97:26`/`113:26`）散落在 20 个函数上，是 **serde 泛型被内联**的结果，**不代表**模块有 20 个函数 |
| `graphwar_event_queue` / `function_token` / `graphwar_player_config` / `graphwar_game_info` | **未定位** | **未知** | 无锚、无独有字符串；要定位必须做 arm64↔x86 的跨架构指纹（被调者多重集 / 常量多重集），**本轮未做** |

`0x5185a0` 的 `calls` 表为空（`callers: NONE`）——它只在**函数指针表**里被用到，
这正是 `AGENTS.md` 说的"直接调用为零不代表没被使用"。

### 30.9 仍然未知（本轮**没**解决的）

| # | 未知 | 缺什么 |
|---|---|---|
| 1 | `neg`（tag 5）的产生点 | 词法器不产它（§30.1.2）；候选 `FunctionRandomizer::mutate_fine_tune` 未逐条读 |
| 2 | `crash_reporter` 那 8 条 `\x01[\xc0&]` 串为什么不是 `Location` 结构 | 需要解 `format_args!` 的提升常量（`Arguments`）布局，本仓库没有该扫描器 |
| 3 | `event_queue::send_buffer` 为什么只有 1 个直接调用者 | 需要 `tools/ptr_slots.py` 类间接派发扫描 |
| 4 | `backtracer::OS_NAME` 的取值 | 静态量内容未读出 |
| 5 | `logger` 的 HTTP 报文格式 | `process`（788 字节）里的 `tiny_http::Response` 构造未逐条解 |
| 6 | `player_config` 存档的**分隔符** | `load` 只知 `trim_matches` + 切分，分隔符字面量未定位 |
| 7 | `campaign_control::show_hide_campaign_levels` 的节点名模板 | 格式化串未逐字节还原 |
| 8 | `GameInfo` 9 个字段里哪 4 个走 `serialize_field`、哪些走 map | `serialize` 的 1264 字节未逐条对齐 |

### 30.10 复现命令

```text
ARM=.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so
X86=.reference/steam/2026-08-28/libgraphwarrust.so

# A. 0 锚模块的名字只在这里
nm -C -S --defined-only $ARM | grep -E "graphwarrust::(polish_notation_converter|backtracer|function_token|graphwar_event_queue|graphwar_crash_reporter|graphwar_mode_manager|graphwar_logger|graphwar_draw_util|graphwar_campaign_control|graphwar_player_config|graphwar_game_info)::"

# B. 谁装钩子 / 谁持有队列：arm64 bl 图（符号表给边界，capstone 扫 bl）
#    → <GraphwarRootNode as INode>::ready +0x30 / +0x44

# C. x86 锚
../.venv/bin/python tools/loc_xrefs.py loc src/polish_notation_converter.rs
../.venv/bin/python tools/loc_xrefs.py func 0x4f5450     # callers/callees + 两个锚

# D. 正则与优先级表（两份二进制逐字节相同）
#    正则 77 字节 @ x86 0x1c4347 / arm64 0x19dcb4
#    优先级 18 项 @ x86 0x1c4838（0x1c4888 是第二份拷贝）
#    bt 掩码 0x3fe27 / 0xffe27 / 0xe0007
```

### 30.11 本轮新增的文件（**`src/lib.rs` 待父 agent 接线**）

新增源码（每个都能指到原版模块，`AGENTS.md` §4 合规）：

```text
src/function_token.rs              原版 src/function_token.rs
src/polish_notation_converter.rs   原版 src/polish_notation_converter.rs
src/graphwar_mode_manager.rs       原版 src/graphwar_mode_manager.rs
src/graphwar_event_queue.rs        原版 src/graphwar_event_queue.rs
src/graphwar_crash_reporter.rs     原版 src/graphwar_crash_reporter.rs
src/backtracer.rs                  原版 src/backtracer.rs
src/graphwar_logger.rs             原版 src/graphwar_logger.rs
src/graphwar_draw_util.rs          原版 src/graphwar_draw_util.rs
src/graphwar_player_config.rs      原版 src/graphwar_player_config.rs
src/graphwar_campaign_control.rs   原版 src/graphwar_campaign_control.rs
src/graphwar_game_info.rs          原版 src/graphwar_game_info.rs
tests/misc_modules.rs              11 个模块的验收（54 条）
```

**需要加进 `src/lib.rs` 的 11 行**（顺序无所谓，放在现有 `pub mod` 块里）：

```text
pub mod function_token;
pub mod polish_notation_converter;
pub mod graphwar_mode_manager;
pub mod graphwar_event_queue;
pub mod graphwar_crash_reporter;
pub mod backtracer;
pub mod graphwar_logger;
pub mod graphwar_draw_util;
pub mod graphwar_player_config;
pub mod graphwar_campaign_control;
pub mod graphwar_game_info;
```

**在接线之前 `tests/misc_modules.rs` 也能跑**：它用
`#[path = "../src/<模块>.rs"]` 直接编译源码，并把依赖的 `crate::Function` / `crate::Token` /
`crate::events::Event` 在测试 crate 根上重导出。接线之后同一份断言仍然成立（会多跑一遍）。

`graphwar_game_info.rs` 只做 `pub use crate::events::{GameInfo, …}` —— **没有搬结构体**：
`docs/02-module-map.md` §17.4 的规矩是"一个文件混了多个原版模块而边界无证据时不猜不搬"，
本轮只登记归属依据（serde impl 路径），搬迁留给专门一轮。

## 31. 技术验证（spike）：`AxisDrawer` 真的注册成了 Godot 节点类

**一句话**：注册、三条实例化路径、属性读写、方法调用 + 复原逻辑执行，**全部通了**；
**但它还不会画** —— 虚方法表（`_draw`）一个都没接。这是"用重建源码跑起游戏"的第一个门槛，
本轮它过了；第二个门槛（虚方法表）是下一个任务。

> 本节所有结论都标了档位。`cargo test` / `client/run.sh selftest` 只算**回归保护**，
> 不是复原证据（`AGENTS.md` §0.2）。

### 31.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/_scaffold/axis_drawer_class.rs` | **新增 800 行**（代码 503 / 文档注释 119 / 空行 66 / 单测 112） | 类注册 + `axis_mode` 属性 + 4 个方法 + 两条「数线」观测点 + 8 条单测 |
| `src/_scaffold/gdext.rs` | +29 / −6 | `SCENE` 级别多注册一个类；`WANTED` 诊断表补上新接口；文件头「当前能力」按现状改写（原文写「还没有注册任何类」，已过时） |
| `src/_scaffold/gdext_class.rs` | +8 / −4 | `CreationInfo4::empty()` 与三个回调类型别名改 `pub`（给新文件复用），**无行为改动** |
| `src/_scaffold/mod.rs` | +1 | `pub mod axis_drawer_class;` |
| `client/tools/spike_class_check.gd` | **新增 139 行** | 验收脚本（23 条断言），headless 跑 |
| `client/tools/spike_axis_drawer.tscn` | **新增 12 行** | 最小场景：一个节点 `type="AxisDrawer"` + `axis_mode = 3` |

`client/` 下**只新增这两个验证文件**，没有改任何既有 `.gd` / `.tscn` / `run.sh`。

### 31.2 a) 能不能注册成功 —— **能**（观测）

```text
$ Godot_v4.7.2-stable_linux.x86_64 --headless --path client \
      --script res://tools/spike_class_check.gd
[gw2-rebuild] axis api resolve: class4=true method=true property=true construct=true \
    set_instance=true sn_new=true from_ctor=true to_ctor=true get_type=true
[gw2-rebuild] registered class AxisDrawer (parent Control)
[gw2-rebuild] registered AxisDrawer members: axis_mode (property), \
    set_axis_mode/get_axis_mode/axis_line_count/axis_line_count_formula (methods)
      before load: GW2Rebuild=true AxisDrawer=true
ok   ClassDB.class_exists("AxisDrawer")
ok   对照组：单例 GW2Rebuild 仍在（没有被这次改动弄坏）
ok   ClassDB.instantiate("AxisDrawer") 非空
ok   实例能当 Control 用（父类正确）
ok   inst.is_class("AxisDrawer") 为真
      engine facts: get_class()=AxisDrawer is_class(Control)=true
      property axis_mode: type=2 usage=6
ok   get_property_list() 里有 axis_mode
ok   axis_mode 默认值 = 0（NoAxis；我方选择，非二进制证据）
ok   set/get axis_mode=3 往返一致
ok   axis_mode=0 -> 枚举 0 条 / 公式 0 条（期望 0）
ok   axis_mode=1 -> 枚举 2 条 / 公式 2 条（期望 2）
ok   axis_mode=2 -> 枚举 20 条 / 公式 20 条（期望 20）
ok   axis_mode=3 -> 枚举 102 条 / 公式 102 条（期望 102）
ok   axis_mode=200（越界）→ 20 条（原版分支）
ok   载入 res://tools/spike_axis_drawer.tscn
ok   场景能实例化出节点
ok   场景节点是 Control
ok   场景节点 is_class(AxisDrawer)
ok   .tscn 里的 axis_mode=3 生效（102 条线）
      add_child 后立刻查: root.is_inside_tree=false node.is_inside_tree=false
ok   节点能挂进场景树（Node 生命周期可用）
ok   AxisDrawer.new() 非空
ok   AxisDrawer.new() 出来的是 Control
ok   新实例的 axis_mode=2 → 20 条
[gw2-rebuild] AxisDrawer 实例被引擎回收（free_instance）
SPIKE 23 passed, 0 failed        # 退出码 0
```

四条实例化/调用路径都过：`ClassDB.instantiate`、`.tscn` 场景加载器、GDScript 的
`AxisDrawer.new()`、以及 `free_instance`（引擎回收时会回调我们）。

**两个必须先知道的坑（本轮各踩一次）**：

1. **`--import` 是前置条件**。第一次跑时 `AxisDrawer.new()` 直接报
   `Parse Error: Identifier "AxisDrawer" not declared in the current scope` ——
   因为 `client/.godot/extension_list.cfg` 还不存在，`--script` 模式下扩展**根本没被加载**
   （`AGENTS.md` 里「改了但没生效」第 1 条）。`--import` 之后同一份脚本立刻通过。
2. **`--script` 模式的 `_initialize()` 跑在 `SceneTree` 根节点进树之前**：那一刻
   `add_child` 只记录父子关系，`is_inside_tree()` 仍是 false，要等一帧（脚本里
   `await process_frame` 之后再断言）。这是引擎时序，不是我们的 bug。

**两条引擎事实（观测，省得下一个人再猜）**：

* 对扩展类，`Object.get_class()` 返回**扩展类名**（`"AxisDrawer"`），不是原生父类（`"Control"`）；
  `is_class("Control")` 同时为真。
* `godot --headless --import` 期间**编辑器也会实例化一次**这个类
  （日志：`[gw2-rebuild] AxisDrawer 实例化成功 (object=0x430e56c0, notify_postinitialize=1)`）
  ⇒ `create_instance` 必须无副作用、可重入，注册必须幂等。

### 31.3 b) 从「纯逻辑」到「真节点」，一个类要补什么

按本轮实测（`axis_drawer_class.rs` 的 503 行代码）拆块，**没有一块是那个类专有的逻辑**，
全是 gdext 宏平时替我们生成的东西：

| # | 块 | 实测行数 | 具体是什么 |
|---|---|---|---|
| 1 | 接口表 | ~75 | 9 个 `get_proc_address` 名字 + 用 `usize` 存的表（`static OnceLock` 要 `Send + Sync`） |
| 2 | 类注册 | ~45 | `CreationInfo4`（**160 字节**，字段序有单测钉住）+ `create_instance`（`classdb_construct_object("Control")` 造真 Control，再 `object_set_instance` 挂 `Box<Instance>`）+ `free_instance` |
| 3 | 方法表 | ~110 | 4 个方法：每个要 `StringName`×(1+参数+返回)、`PropertyInfo` 数组、14 字段的 `ClassMethodInfo`，再加一个 `call_func` |
| 4 | 属性表 | ~75 | `classdb_register_extension_class_property` + `PropertyInfo`；**setter/getter 必须先注册成方法**（顺序不能反） |
| 5 | Variant 读写 | ~50 | 读参数走 `get_variant_to_type_constructor`、写返回走 `from_type_constructor`；**不许**自己猜 `Variant` 的布局 |
| 6 | 回调壳 | ~150 | `catch_unwind` + 空指针/参数个数检查（每个方法 20–40 行） |

⇒ **一个「1 属性 + 4 方法、不画东西」的类 ≈ 500 行**。其中约 300 行与具体类无关，
12 个类必须抽成公共模块（接口表 / Variant 读写 / 注册辅助），否则就是 6 000 行重复。

抽出去之后，每加一个类的**边际**成本（推断，按本轮结构外推）：

* 类 + 实例结构 + 构造/析构：**~60 行**
* 每个方法：**~20 行**（一个 `call_func` + 一条 `add_method`）
* 每个属性：**~10 行**
* 每个虚方法：**~40–80 行**（**未实测**，见 §31.5 风险 1）

按 `docs/18` §6.5 的 12 类 / 25 个暴露方法：**~1 200–1 800 行**能到「全部能实例化、属性可读写、
暴露方法可调用」，**不含**虚方法表。

### 31.4 c) 继续手写 `_scaffold/gdext*.rs`，还是换官方 gdext？

三条**观测**先摆出来：

1. **手写绑定够用**：类的注册、属性、方法、三条实例化路径，只用
   `gdextension_interface.h` 的 9 个函数就打通了，`Cargo.toml` 仍是**零依赖**，
   `cargo build --offline` 照旧可跑。
2. **原版就是 gdext 构建的**：`libgraphwarrust.so` 的 `.rodata` 里有
   `/home/lucas/.cargo/git/checkouts/gdext-067f4b88e7bd088f/477501f/godot-core/src/registry/class.rs`
   这类 `panic::Location` 字符串，配合 `docs/18` §6.5 的
   `Initialize godot-rust (API v4.6.stable.official, runtime v4.7.2…)`。
   也就是说 `IControl` / `GodotClass` / `ImplementsGodotVirtual` / `ImplementsGodotApi`
   这些 trait impl **是 gdext 宏的产物**（`477501f` 是 gdext 的 git checkout 提交号前缀，
   具体 tag 未知——**未知**）。
3. **本机没有 gdext**：`~/.cargo/registry/cache/*/` 里没有 `godot`/`gdext` 任何版本
   （`ls ~/.cargo/registry/cache/*/ | grep -ci godot` = **0**），`CARGO_HOME` 下只有 target 目录。
   换 gdext 要联网，或把 ~50–100 MB 依赖 vendored 进仓库——`cargo build --offline` 那条
   「零依赖」性质当场消失。

**判断（推断，理由即上三条）**：

* **要「源码级还原」就必须走 gdext。** 项目的终点是同一套文件 / 模块 / trait impl
  （`AGENTS.md` §0）。原版每个类上面是 `#[derive(GodotClass)]` + `#[godot_api]`，
  手写绑定产出不了这些 impl 名字，**结构上只会离原文更远**：还原度这一项上，
  手写绑定是减法，不是替代品。
* **要「离线、可读、能跑」就先留手写。** 它已经把最难的第一步（真类 + 真场景实例化）打通，
  客户端现有全部断言都建立在它之上。
* **体积/依赖/可维护性三笔账**（推断）：
  * 依赖：手写 **0** vs gdext **vendored 数十 MB + 首次编译数分钟**；
  * 体积：手写 debug `.so` 18.5 MB（未 strip，含全部复原模块）；gdext 版本会更大（生成绑定），
    但 release 可接受；
  * 可维护性：手写 **~500 行/类且全是裸指针**，gdext 大约 **20–40 行/类**
    （`#[export]` 属性 + `impl IControl::draw`），差一个数量级。

**建议给下一轮的做法**：把这个 spike 当成「手写路线的可行性证明」，
**虚方法表（`_draw`）单独开一轮评估**；一旦决定要做 `_draw`，
就**同一轮把 gdext 引进来**（vendored + `--offline` 仍可验证），
而不是继续手写虚方法表——那是 12 个类 × 每个 40–80 行裸指针代码，且没有任何类型兜底。

### 31.5 d) 做 12 个类，最容易翻车的地方

按「翻车概率 × 修起来的代价」排序：

| # | 风险 | 为什么 | 能先做什么 |
|---|---|---|---|
| 1 | **虚方法表**（`get_virtual_func` + `get_virtual_call_data_func` + `call_virtual_with_data_func`） | `docs/02` §18.3 A 表里 **12 个类全部**带 `ImplementsGodotVirtual` ⇒ 每个类都有虚方法要接（`AxisDrawer` / `EntityDrawer` / `EffectDrawer` 是 `draw`，`GraphwarPlane` 还有 `on_resized`）。ptrcall 参数是裸指针（`Transform2D*` / `Rect2*` / `Color*` / `Ref<Texture2D>*`），签名错一个字节就是段错误，**没有类型检查兜底** | 只做一个 `AxisDrawer::draw`，用截图/selftest 证；成了再谈其余 |
| 2 | **原生父类选错** | 父类决定 `classdb_construct_object` 造什么。A 表的 trait impl 列已经把 11 个类钉住了（见下表），但 **`GraphwarAdSwitch` 没有 `I*` 列** ⇒ 它的父类只能算**未知**，得单独查 | 每个类先落一行「父类 + 证据」再动手 |
| 3 | **属性表对不上原版字段** | 属性名/类型/默认值错 ⇒ `.tscn` 里的值写进去没人读。本轮 `axis_mode` 只到「`self+0x18` 是 `u8` 判别值」这一层**推断**，默认值更是我方选择 | 用 `panic::Location` + 反编译逐字段恢复（`docs/16` §15/§16/§23 已有部分规格） |
| 4 | **StringName / Variant 生命周期与 ABI 布局** | `PropertyInfo.class_name` / `hint_string` 传 NULL **直接段错误**（`docs/116` §3.3 踩过）；`PropertyInfo` 在 x86-64 上是 **48 字节**（有两处 4 字节填充），本轮第一次就按 40 字节写错了，靠单测抓出来；每次 `create_instance` 建的 StringName 不缓存就是泄漏 | 新类必须带 ABI 布局单测（本轮的 `creation_info4_layout_matches_header` / `property_info_layout`） |
| 5 | **`NOTIFICATION_POSTINITIALIZE` 没发** | 官方 gdext 在 `notify_postinitialize=1` 时会补发，我们没做。对挂了脚本、或自己有 `notification_func` 的类可能有可观测差异 | 先在文档标**未知**；等有类挂脚本再处理 |
| 6 | **重复注册 / 编辑器也实例化** | `--import` 期间编辑器真的造了一次实例（§31.2）。注册必须幂等；`deinitialize` 要不要 `classdb_unregister_extension_class` 还没定（本轮没做） | 注册函数加「已注册就直接返回」的守卫；默认构造别碰资源 |
| 7 | **`RefCounted` 派生类的引用计数** | 12 个类里若父类落到 `RefCounted`，还得接 `reference_func` / `unreference_func`，否则可能双重释放 | 先定父类（风险 2），再决定要不要接引用回调 |
| 8 | **构建/加载的三个静默坑** | ① 新增 `.gd`/`.tscn` 后不 `--import` ⇒ 扩展**静默不加载**；② `cargo build` 后不覆盖 `client/libgw2_rebuild.so` ⇒ 跑的是**旧内核**；③ 用 `CARGO_TARGET_DIR` 时 `examples/serve_match` 也要在那里，否则 selftest 的联机段会 skip | 验收命令写进 §31.6，别靠记忆 |

**12 个类的父类（`docs/02` §18.3 A 表的 `gdext trait impl` 列，观测）**：

| 类 | 父类 | 依据 |
|---|---|---|
| `AxisDrawer` / `EffectDrawer` / `EntityDrawer` / `GraphwarLongPressAnimation` / `GraphwarPlane` / `GraphwarSetupControl` / `PlayerShowcase` | `Control` | 都带 `IControl` |
| `GraphwarButton` | `Button` | `IButton` |
| `GraphwarFunctionInput` | `LineEdit` | `ILineEdit` |
| `GraphwarLanVBox` | `VBoxContainer` | `IVBoxContainer` |
| `GraphwarRootNode` | `Node` | `INode` |
| `GraphwarAdSwitch` | **未知** | 只有 `ImplementsGodotApi` / `ImplementsGodotVirtual`，没有 `I*` 列 |

### 31.6 怎么复跑（照抄就能过）

```text
# 1) 编译内核并覆盖进 client/（不覆盖就是在跑旧 .so）
export CARGO_HOME=/home/user/MyProject/gw2/.cargo-home
export CARGO_TARGET_DIR=$PWD/../.cargo-home/target
cargo build --offline
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so

# 2) 首次（以及每次新增 .gd / .tscn 之后）必须先扫一遍，
#    否则 .godot/extension_list.cfg 里没有扩展，--script 模式下扩展不会被加载
export XDG_DATA_HOME=$PWD/.godot-data XDG_CACHE_HOME=$PWD/.godot-cache XDG_CONFIG_HOME=$PWD/.godot-config
/home/user/MyProject/gw2/tools/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --import

# 3) 验收：23 条断言，退出码 0
/home/user/MyProject/gw2/tools/Godot_v4.7.2-stable_linux.x86_64 --headless --path client \
    --script res://tools/spike_class_check.gd
```

`client/run.sh` 没有为它加子命令（本轮不允许改 `run.sh`）；上面三条就是完整步骤。

### 31.7 本轮**没做**的（未做 / 未知，别当成做完了）

* **虚方法表**：类**不画任何东西**。`AxisDrawer::draw` 的三次原语
  （`draw_set_transform` / `draw_rect` / `draw_line`×N）一条都没发。
* `NOTIFICATION_POSTINITIALIZE`、`classdb_unregister_extension_class`、信号注册、
  `RefCounted` 的 `reference/unreference`：全没做。
* `axis_mode` 的**默认值**（我方取 0）与**原版字段名**：**推断 / 我方选择**，不是二进制证据。
* 另外 11 个类：一个都还没注册。

### 31.8 回归（回归保护，不是复原证据）

```text
cargo build --offline        → 绿（3 条 warning 是既有模块的，与本节无关）
cargo test  --offline        → lib 457 passed / 0 failed
                               总计 1448 passed / 0 failed
bash client/run.sh selftest  → SELFTEST 694 passed, 0 failed
```

基线取自 `9ee40e46`：lib **449**（任务书里写的 442 是更早的 master）、总计 **1440**。
本轮新增的 8 条单测全部在新文件里，**既有断言一条都没改、没删**。

---

## 32. 最后 8 个可归属函数：5 个**非 `graphwar_` 前缀**的小模块（本轮新增）

> 这一节收掉进度尺上最后一批"一直被漏在任务书之外"的东西：
> `function_drawer` / `function_history_recorder` / `function_button_manager` /
> `button_manager` / `obstacle_drawer`。五个模块合计 **8 个**可归属函数
> （`1 + 1 + 2 + 2 + 2`），口径与 `docs/coverage-matrix.tsv` 一致。
>
> **地址口径**：`x86` 一律 **ELF 虚地址**（`objdump` 口径），Ghidra/REA 地址 = 本值 + `0x100000`；
> `arm64` 是 **2.0.60 的 Android 构建**，**只用于定名**，绝不当 x86 地址用。
> 唯一的例外是 `procedure_callers`/`procedure_callees` 返回的地址（Ghidra 口径），本节逐处标注。
> 落码：`src/{function_drawer,function_history_recorder,function_button_manager,button_manager,obstacle_drawer}.rs`；
> 验收：`tests/last_five.rs`（**回归保护，不是复原证据**）。

### 32.0 一页结论

| 模块 | 函数（arm64 2.0.60 真名） | x86 落地 | 档位 |
|---|---|---|---|
| `function_drawer` | `remove_function` / `update_function` / `update_transform` / `update_function_fade` / `draw`（5） | **4/5**（只有 `update_function` 带 Location；`draw` 未落地） | 观测（1 个唯一锚）+ 观测（3 个被调者多重集）+ 未知（1 个） |
| `function_history_recorder` | `new` / `handle_function_fire_event` / 订阅闭包（3） | **1/3** | 观测 |
| `function_button_manager` | `find_buttons` / `new` / `new::{{closure}}`（3） | **2/3** | 观测（Location + 被调者 8/8 + 首尾相接） |
| `button_manager` | `find_buttons` / `new`（arm64 无符号）/ `new::{{closure}}`（3） | **2/3**（角色口径 2，见 36.2 的孪生说明） | 观测 1 + 未知 1 |
| `obstacle_drawer` | `update`（1）+ 一条 Location 落在 `GraphwarPlane::init` 体内 | **2/2** | 观测 |

四条"任务问的答案"各占一小节：**a** → §32.3，**b** → §32.4，**c** → §32.5，**d** → §32.6。

### 32.1 名字从哪来：**Android 2.0.60 优先，并与 2024-07-30 对账**

两份未 strip 的构建都带完整 `.symtab`。按 `docs/02` §18 的补注，**优先 Android**（与逆向目标同版本）：

```text
for so in android-2.0.60/libgraphwarrust.so 2024-07-30/libgraphwarrust.so; do
  readelf -sW .reference/steam/$so | awk '$4=="FUNC"' \
    | c++filt --format rust | grep -E 'graphwarrust::(function_drawer|function_history_recorder|
        function_button_manager|button_manager|obstacle_drawer)::'
done
```

本批 5 个模块在 **2.0.60（arm64）** 里的源级符号数：

| 模块 | 源级方法 | 另有 `drop_in_place<…>` |
|---|---|---|
| `function_drawer` | **5** | 2（各 104 B） |
| `function_history_recorder` | **3** | 5（含 `Vec<FunctionData>` 124 B ×2） |
| `function_button_manager` | **3** | 2 |
| `button_manager` | **2**（`new` 被内联，只剩 `find_buttons` + 闭包） | 3 |
| `obstacle_drawer` | **1** | 3（各 268 B） |

**两版不一致只有一处，而且方向明确**：

| 名字 | 2024-07-30（x86，未 strip） | 2.0.60（arm64，未 strip） | 结论 |
|---|---|---|---|
| `FunctionDrawer::clear_functions` | **有** | **无** | 以 2.0.60 为准 ⇒ 2.0.60 里不存在（连内联落点都没观测到）→ **未知** |
| `FunctionDrawer::set_z_index` | **有** | **无** | 以 2.0.60 为准；但 `CanvasItem::set_z_index` 的调用**还在**，在 `update_function` 的"建节点"分支里（arm64 `0x390d04`）⇒ 最可能**被内联** → **推断** |

> 口径提醒：`docs/02` §18 那张"权威名字清单"的标题写的是"2024-07-30 版"，
> 那是因为当时手上只有那份**同架构**文件。**"与 2.0.60 是否一致"这个问题，Android 版更权威。**
> 本节按这条规矩执行，并把上面两行差异记在这里。

### 32.2 八个函数的地址表（全部 **观测**）

| 模块 | 方法 | arm64 2.0.60 | B | x86 vaddr | B | 比值 | 怎么配上的 |
|---|---|---|---|---|---|---|---|
| `function_drawer` | `remove_function` | `0x390a2c` | 276 | `0x498b70` | 256 | 0.93 | 被调者：`queue_free` + `RawTable::remove_entry` |
| | `update_function` | `0x390b40` | 848 | **`0x498c70`** | 992 | 1.17 | **Location 唯一锚** + 6 个被调者逐个相同 |
| | `update_transform` | `0x390e90` | 528 | `0x499050` | 608 | 1.15 | 被调者：`set_width`×2 / `set_scale`×2 / `set_joint_mode`×2 |
| | `update_function_fade` | `0x3910a0` | 276 | `0x4992b0` | 272 | 0.99 | 被调者：`set_default_color`×1 |
| | `draw` | `0x3911b4` | 560 | **未知** | — | — | x86 未定位（有界否定见 §32.3 末） |
| `function_history_recorder` | `handle_function_fire_event` | `0x49d71c` | 596 | **`0x3f0e40`** | 483 | 0.81 | 3 个 Location 键 + `String::clone`/`grow_one` |
| `function_button_manager` | `new` | `0x42464c` | 924 | **`0x3f0270`** | 1088 | 1.18 | 2 个 Location 键 + 被调者 |
| | `new::{{closure}}` | `0x4249e8` | 2040 | **`0x3f06b0`** | 1936 | 0.95 | 8 个 `GraphwarFunctionInput` 方法逐个相同 |
| `button_manager` | `new`（内联体） | 无符号 | — | **`0x3a2e10`** | 9936 | 不适用 | 2 个 Location 键 + **唯一**调用者 `0x52fdf0`（Ghidra 口径） |
| `obstacle_drawer` | `update` | `0x422590` | 4688 | **`0x3ee190`** | 5216 | 1.11 | 6 个 Location 键 + `create_from_data`×2 / `rustc_entry`×3 |
| | （Location 落在）`GraphwarPlane::init` | `0x4bd73c` | 1336 | **`0x4b7380`** | 1776 | — | `obstacle_drawer.rs:37:97` 双向唯一（§23.2） |

比值闸（`0.61–1.19`）**只对"同源方法"用**：`GraphwarPlane::init` 那条是**跨文件**的行归属
（同一函数体里带着两个源文件的 Location），不参与比值判定；`button_manager::new` 的 arm64
对照物被内联，也没有比值。

**7 个 `panic::Location` 槽（`function_drawer` 1 / `function_history_recorder` 3 /
`function_button_manager` 3 / `button_manager` 3 / `obstacle_drawer` 7）逐个落在哪个函数，
写在各自 `src/*.rs` 的 `LOCATIONS` 常量里**，一列 `(line, col, 结构体地址, 引用它的函数)`。

**`button_manager` 的"2 个"与重扫出的"3 个引用者"**：`:29:26` 那个 Location（槽 `0x951660`）
被**两个** x86 函数共用（`0x3aae60` 64 B / `0x3b70b0` 144 B），arm64 侧对应
`new::{{closure}}`（96 B）与 `drop_in_place<…{{closure}}>`（28 B）—— **哪一个是本体没定**
（64/144 都不像 28，也都不像 96）。所以：**角色口径 2 个**（`new` + 闭包），
**地址只钉 `0x3a2e10` 一个**，孪生关系记在 `tests/last_five.rs::eight_functions_and_the_twins` 里。

### 32.3 **a) `function_drawer` 是怎么把曲线画上屏幕的**

**答**：它自己不画 —— 它**持有 `Line2D` 子节点**，每个玩家 id 一条；`GraphwarPlane::draw`
每帧把"本 tick 生效的函数"喂给它，它**只把新增的那几个点** `add_point` 进去。

1. **子节点**：`GraphwarPlane::init`（`0x4b7380`）建 **3 个** `FunctionDrawer` 并 `add_child`
   （arm64 侧 `Gd::default_instance`×3 / `ExAddChild::new`×3 / `Node::add_child_full`×3；
   x86 侧 `0x4db030`×3 —— §23.3）。**这 3 个各管什么，未知**（没有证据能指到）。
   `FunctionDrawer` 自己是 `HashMap<i32, (Gd<Line2D>, usize)>`（`self+0x20`，hashbrown）：
   key = player id（i32），value 第二项是**已写入点数**。
2. **`add_point` 的调用时机**：只在 `update_function`（`0x498c70`）里，而它由
   `GraphwarPlane::draw`（`0x4b5df0`）每帧调一次 —— 同帧还取了
   `graphwar_tick_handler::get_fractional_tick`（`0x519530`）与
   `graphwar_function_manager::get_active_functions_on_tick`（`0x456df0`）（§23.4）。
   ⇒ **曲线随 tick 生长**，是"开火后逐帧画出弹道"的形态（§23.4 那条**推断**在本轮得到加强）。
3. **点数**（§23.4 缺的那条证据，本轮补上）：`0x498d5a` 先比 `new_len` 与"已写入数"，
   **不大于就直接 return**；`0x498f51`/`0x498f60` 各 `<<4` ⇒ 步长 **16 字节/点**；
   `0x498f90`/`0x498f95` 读 `[p]` 与 `[p+8]` 两个 **f64**（`x`、`y`），`cvtsd2ss` 后
   调 `0x498fab` 的 `Line2D::add_point(Vector2, -1)`（`esi = 0xffffffff` ⇒ 追加到末尾）。
   ⇒ **每次调用只 `add_point` 出 `new_len - written` 个点，是增量追加，不是整条重画**；
   函数变短（`new_len <= written`）时**一个点都不加**，曲线不会缩 —— 要缩得靠
   `remove_function` 重建（`0x498b70`，体内 `queue_free`）。
4. `color` 只在**首次建节点**时用一次（`r9d` 的 `&0xff` / `>>8` / `>>0x10` ÷ 255.0 →
   `Color(r,g,b,1)`），随后 `set_default_color`（`0x9bbf90`）+ `set_z_index`。
   `update_function_fade`（`0x4992b0`）再单独改颜色（淡出）。
5. **曲线不是图元**：全库 `add_point` 只有一个调用点（`0x498fab`），而 7 个绘画图元的
   调用点里没有一个是本模块（§23.4 的有界穷举）。

**`draw` 为什么没落地（有界否定）**：arm64 `FunctionDrawer::draw`（560 B）被调者是
`Line2D::get_point_count` + `Line2D::get_point_position` + `CanvasItem::draw_circle_full`
（各 1 处，在循环里）。x86 侧 `draw_circle` 的 GOT 槽 `0x9bbfc0` 全 `.text` 只有 **9** 个
调用点：**5 个在 `0x4993c0`**（那个函数还引用 `"Write a function of x to hit the target"`，
更像函数输入框的绘制）、**4 个在 `EffectDrawer::draw`**（§23.4）。
**没有一个**是"循环里 1 次"的形态 ⇒ x86 侧这个 `draw` 要么被内联进 `GraphwarPlane::draw`、
要么不存在。**结论：未知，不强行落地。**

### 32.4 **b) `function_history_recorder` 的容量与去重**

| 问题 | 结论 | 档位 |
|---|---|---|
| 存多少条 | **没有上限，也没有预留容量**：`new`（arm64 `0x49d9a0`）只 `__rust_alloc(0x48,8)` 造 `RcInner` + `__rust_alloc(8,8)` 造 `WeakCaller`，**没有任何 `0x20*N` 的缓冲区**；推送走 `Vec::push` 语义（x86 侧 `len==cap` 时调 grow，arm64 侧直接 `RawVec::grow_one`）⇒ 从 0 涨、按需翻倍 | **观测** |
| 重复的函数会去重吗 | **不会**。推送路径上**没有**任何"拿新文本和已有条目比"的循环；唯一带键的查找是 `HashMap<i32,_>`（键 = **player id**，不是文本），且只用来取那个 `u32`。⇒ 同一玩家连发同一函数，历史里就是两条 | **观测** |
| 上下键怎么翻 | **本模块里没有**（3 个函数：`new` 只建对象+订阅、`handle_…` 只 push、闭包只 `WeakCaller::call`）。全库也**没有** `Vec<FunctionData>` 的读取点符号（只有 `drop_in_place`）。两份二进制的 `.rodata` 里 **`"ui_up"` / `"ui_down"` 各 0 处**；`GraphwarFunctionInput::process`（arm64 `0x4547a0`，5888 B）与 `gui_input`（`0x455ea0`，1404 B）里**一个箭头键码立即数（`0x4000xx`）都没有** | **未知** |

一条历史记录的布局（**逐位**，x86 `0x3f0e40` 的推送块）：

```text
FunctionData { text: String (24 B) , color: u32 (+0x18) , player: i32 (+0x1c) }  = 32 B
事件闸：*event == 0x8000_0000_0000_0023（即 -0x7fffffffffffffdd）；event+0x20 == i64::MIN ⇒ 直接 return
```

⇒ **诚实的说法**：这个历史**只写不读**（至少在本版观测不到读者）。缺的证据是一次
真机按键 + `LineEdit.text` 的变化；候选落点只剩 `GraphwarFunctionInput::{process,gui_input,force_update_cb}`
（都没读完）。**不把"上下键翻历史"写成结论。**

### 32.5 **c) `function_button_manager` 是干什么的**

**答**：它是**函数输入键盘的按键分发器**，不是"sin/sqrt 快捷插入"那么窄。

* `find_buttons`（arm64 `0x424494`，440 B）：`Node::get_children_full` → `AnyArray::len` →
  `FromGodot::from_variant` → `Gd::owned_cast`，**递归**（体内 `bl` 到自己，`0x4245cc`）；
  非按钮节点**不终止递归**。
* `new`（`0x42464c` ↔ x86 `0x3f0270`）：收按钮，然后给每个按钮挂一个
  **`Box<dyn FnMut(&str)>`**（drop glue 符号见 `src/function_button_manager.rs`）。
* `new::{{closure}}`（`0x4249e8` ↔ x86 `0x3f06b0`）：**整个闭包只调这 8 个**
  `GraphwarFunctionInput` 方法 —— `clear` / `insert_text_at_caret` /
  `delete_token_at_caret` / `delete_token_after_caret` /
  `move_caret_left` / `move_caret_right` / `move_caret_home` / `move_caret_end`
  （另有 3 处 `assert_failed::<usize,usize>`）。
* **按钮文本从哪来**：**不来自本模块的字符串字面量**。闭包入参是 `&str`（按钮把自己的字符串
  交进来）；x86 `0x3f06b0` 引用的字符串**总共 11 条**，逐个列出后**没有一条**是函数名
  （没有 `sin`/`sqrt`/`log`/`pi`），只有 `called \`Result::unwrap()\`…` 与类名
  `graphwarrust::graphwar_function_input::GraphwarFunctionInput`（cast 用）。
  ⇒ **按钮的文本/名字来自场景**（`Graphwar.pck` 里的 `.tscn` 节点），Rust 侧只按文本分发。

> ⚠️ **反例（本轮踩到并记下来）**：Ghidra 把 x86 `0x3f0792` / `0x3b1622` 引用的两段字节认成
> 字符串 `"e_view_functions"`（`0x19cd70`）与 `"toggle_view_func"`（`0x19ceef`），
> 看上去像"信号名/按钮名"。逐指令看，那两条都是 **`pcmpeqb xmm1, [rip-…]`** —— 用的是
> **16 字节 SIMD 常量**，只是恰好落在字符串池里；`0x19ceef` 处真实字节是
> `b"toggle_view_funcy"`（17 字节，第 18 字节 `\0`）。
> ⇒ **"谁引用了某个字符串"不能当"代码里写着这个名字"用**；`strings` × `xref` 组合会骗人。

### 32.6 **d) `obstacle_drawer` 与 `graphwar_plane` 的脏矩形怎么配合**

**答**：**脏矩形由 `graphwar_plane` 决定并持有，`obstacle_drawer` 只是消费者** ——
它连一个矩形参数都没有，只 `Control::get_size()` 拿整张平面的尺寸。

* `ObstacleDrawer::update`（`0x3ee190` ↔ arm64 `0x422590`）**不用任何绘图图元**：把障碍
  **光栅化进一张 CPU 侧 `Image`**（`PackedArray<u8>::op_push_back` / `ffi_index_mut` 填字节），
  再 `ImageTexture::create_from_image`（字面量 `0x1bfc0f`）+ `ImageTexture::update`
  （`0x1bfc20`），`Sprite2D::set_texture`（`0x1bfc8c`，cast 目标字面量 `Sprite2D` `0x19fb58`），
  节点是自己 `ExAddChild::new` + `add_child_full` 建的，按 `Control::get_size()` 设
  `Node2D::set_position` / `set_scale`。障碍数据来自 `GraphwarObstacleManager` 的
  `Mutex<GraphwarObstacleData>`（体内有 `MutexGuard<GraphwarObstacleData>` 与
  `PoisonError<…>` 的 drop glue）。
* **谁决定重画哪块**：`GraphwarPlane::obstacle_partial_update_event`（x86 `0x4be3e0`）
  收到障碍事件后把矩形塞进平面自己的字段（§23.3 / §23.7 的落码：`PixelRect` /
  `obstacle_rect`）。本模块 6 个 Location（`:51 :62 :92 :113 :120 :128`）**没有一个**在做
  矩形运算 —— 全是 `unwrap`/断言类失败路径。
* **每帧调几次**：`GraphwarPlane::process`（`0x4b83f0`）每帧调 `update` **2 次**（§23.3，观测）。
  **为什么是 2 次 —— 未知**；每次体内 `Image::create_from_data` 出现 2 次
  （arm64 `0x422780` / `0x422d1c`），`hashbrown::rustc_entry` 出现 3 次（按 key 缓存节点）。
* ⇒ **"只重画那一块"这个更强的说法，本轮没有逐条读到 —— 标未知**。
  **缺的证据**：对 `update` 的两次入参做运行时抓取（谁能逐帧量 `Sprite2D.texture` 的尺寸就能定案）。

### 32.7 本轮**没**解决的（照实写）

1. `FunctionDrawer::draw` 的 x86 落点（有界否定见 §32.3 末）—— **未知**。
2. `FunctionDrawer` 那 3 个子节点各管什么 —— **未知**（只确证"建了 3 个"）。
3. `FunctionHistoryRecorder` 的读者 / 上下键 —— **未知**（§32.4）。
4. `FunctionButtonManager` 闭包里那 3 处 `assert_failed::<usize,usize>` 比较的是什么 ——
   **推断**（token 下标与文本偏移对齐），缺逐条读。
5. `ButtonManager::new` 里除 `FunctionButtonManager` 外的 53 个被调者：其中 9 个集中在
   `0x4a0810–0x4ae320` 这一簇，**推断**是兄弟管理器，但**一个 Location 锚都没有** ⇒ 不定名。
   `button_manager` 的 `:29:26` 孪生（`0x3aae60` / `0x3b70b0`）哪个是闭包本体 —— **未知**。
6. `ObstacleDrawer::update` 每帧两次的语义差别 —— **未知**（§32.6）。
7. `function_drawer` 的 `clear_functions`（2024 版有、2.0.60 无）连内联落点都没观测到 —— **未知**。

### 32.8 复现（不依赖本节结论，任何人可重跑）

```text
# A. 两侧符号（真名的唯一来源；**Android 优先**）
readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | awk '$4=="FUNC"' \
  | c++filt --format rust | grep -E 'graphwarrust::(function_drawer|button_manager|obstacle_drawer)::'

# B. 五个模块的 Location 全扫（只读 .so，不需要 Ghidra）
../.venv/bin/python tools/loc_xrefs.py loc src/function_drawer.rs
../.venv/bin/python tools/loc_xrefs.py loc src/obstacle_drawer.rs
#    → 输出 (file:line:col, 槽地址, 引用它的函数)；本节的 LOCATIONS 表就是它的副本

# C. a 问的那 6 条指令（增量追加 + 唯一 add_point 调用点）
objdump -d --no-show-raw-insn -M intel --start-address=0x498f44 --stop-address=0x498fb0 \
        .reference/steam/2026-08-28/libgraphwarrust.so
#    0x498f51/0x498f60 的 shl 0x4 = 步长 16；0x498f90/0x498f95 的 movsd = 两个 f64；
#    0x498fa6 的 esi=0xffffffff；0x498fab 的 call [0x9bbf98] = Line2D::add_point

# D. 方法名 → GOT 槽（判断"这个函数调了哪个 Godot 方法"）
#    字面量 set_default_color 0x29f3c5 → 包装 0x8b7a70 → 槽 0x9bbf90
#    set_position 0x29db01 → 0x891e00 → 0x9bc090；set_scale 0x29daa8 → 0x892b50 → 0x9bb238
#    set_joint_mode 0x29f3a8 → 0x8b74f0 → 0x9bbfa8；set_width 0x29f346 → 0x8b7fe0 → 0x9bbfa0
```

### 32.9 落码清单（**`src/lib.rs` 待父 agent 接线**）

```text
src/function_drawer.rs            原版 src/function_drawer.rs
src/function_history_recorder.rs  原版 src/function_history_recorder.rs
src/function_button_manager.rs    原版 src/function_button_manager.rs
src/button_manager.rs             原版 src/button_manager.rs
src/obstacle_drawer.rs            原版 src/obstacle_drawer.rs
tests/last_five.rs                5 个模块的验收
```

**需要加进 `src/lib.rs` 的 5 行**（顺序无所谓）：

```text
pub mod function_drawer;
pub mod function_history_recorder;
pub mod function_button_manager;
pub mod button_manager;
pub mod obstacle_drawer;
```

**接线之前 `tests/last_five.rs` 也能跑**：它用 `#[path = "../src/<模块>.rs"]` 直接编译这 5 个源文件
（五个模块彼此**零依赖**，只用了 `std`，所以不需要在测试 crate 根上重导出任何东西）。
接线之后同一份断言仍然成立（会多跑一遍）。

## 33. 实体特效登记表：`AshEffect` / `DeathEffect` / `SparkEffect` **在出生时定死**（本轮新增：`docs/141` 那 19 例的机制解）

> 任务：`docs/141` §4.4 记着「37 个失败的多发批里，19 个是死亡块**整块**是 `AshEffect`」，
> 并把它归成"我方没有 Ash 发射器"。§29 已经把分界推到"实体出生登记"，
> 但**士兵到底登记什么**当时是空的（§29.7 列为未知）。
> 本轮把 6 个写入点逐个解到指令，并落成 `src/graphwar_entity_effect_manager.rs` +
> `src/game.rs` 的真实行为；同时**改正 §29.3 的一处错**（见 §33.6）。

### 33.1 一页结论

| # | 结论 | 等级 |
|---|---|---|
| 1 | `entity_effect_map` 全库只有 **6 个写入点**，分布在 **4 个**宿主函数里（`add_entity_effect` 本构建**全部内联**，没有独立函数体） | **逐位** |
| 2 | **士兵出生**（`add_soldier_to_player`，arm64 `0x4aaab4`）登记 `DeathEffect`(1)，**但**：皮肤的 `graphics_str` 以 **`bot_`** 开头时登记 **`AshEffect`(3)** | **逐位** |
| 3 | **靶子出生**（`add_target`，`0x4a5704`）恒登记 **`SparkEffect`(2)**（`mov w2, #0x2`），并把皮肤写成 `"target"` | **逐位** |
| 4 | **迟到的皮肤**（`handle_graphics_info`，`0x4aa304`）收到 `SkinGraphicsInfo{bot_*}` 时，会把受影响实体**改写**成 `AshEffect`；非 `bot_` 前缀**什么都不做** | **逐位** |
| 5 | 与**队伍无关**：判定里没有 `get_team` 的结果参与（`0x4aac40` 那次 `get_team` 只用来写 `flip`/颜色） | **逐位** |
| 6 | 死亡结算**照抄表**、查不到**一条都不发**；`effect_id` 仍是**会话级自增计数器**（**改正 §29.3**，见 §33.6） | **逐位** |
| 7 | 数据侧独立复核：全语料 953 条死亡 `EffectInfo` 里 899 条按坐标唯一对上实体，**536/536 `DeathEffect`、363/363 `AshEffect`、54/54 `SparkEffect` 全等于该实体的登记值** | **观测** |
| 8 | `src/game.rs` 已按此改：`Match::new`/`add_target` 做出生登记、`note_skin_graphics` 做迟到改写、`execute_results` 查表（查不到不发） | **逐位** |
| 9 | **对拍口径没变**：`replaydiff::Predictor` 不喂 `SkinGraphicsInfo`，所以 `docs/141` 的 401 份数字**一位不动**（§33.5 有实测与原因） | **观测** |

### 33.2 6 个写入点（这张表的全部写者）

`entity_effect_map` 是 `HashMap<u32 /*entity_id*/, EffectType /*u8*/>`（桶距 8，唯一）。
它的 `insert` monomorphization 是 `hashbrown::map::HashMap::insert::hd46922447724ee7`
（arm64 **`0x466f14`**；`target_manager` 那张值类型是 `()` 的表走 `he15425207191a51e`，
两者**不是**同一份代码）。扫全 `.text` 的 `bl 0x466f14` 只有 6 条：

| # | 宿主函数（arm64） | 调用点 | 登记的类型 | 触发时机 |
|---|---|---|---|---|
| 1 | `GraphwarGameStateManager::add_soldier_to_player` `0x4aaab4` | `0x4ab0d0` | `1 DeathEffect`（皮肤名**为空/取不到**） | 士兵出生 |
| 2 | 同上 | `0x4ab154` | `1 DeathEffect`（皮肤名不以 `bot_` 开头，或长度 ≤ 3） | 士兵出生 |
| 3 | 同上 | `0x4ab2a4` | `3 AshEffect`（皮肤名以 `bot_` 开头） | 士兵出生 |
| 4 | `GraphwarGameStateManager::add_target` `0x4a5704` | `0x4a58d4` | `2 SparkEffect` | 靶子出生 |
| 5 | `GraphwarGameStateManager::handle_graphics_info` `0x4aa304` | `0x4aa464` | `3 AshEffect`（对一批 id 循环） | 收到 `SkinGraphicsInfo{bot_*}` |
| 6 | `GraphwarRemoteEventHandler::handle_server_remote_event` `0x3e6df0` | `0x3e8554` | 照抄收到的 `EntityEffectInfo` | 收到远端登记 |

每一处都是同一段内联体：`mov w8, #<ty>` + `strb w8,[sp,#<payload+0x0c>]` 组
`EntityEffectInfo`（判别值 56，`mov x8,#0x38` / `movk x8,#0x8000,lsl #48`）→
`GraphwarEventQueue::add_event`（`0x3d7a40`）→ `HashMap::insert(key=entity_id, value=ty)`。
**事件载荷里的类型字节与 `insert` 的值是两个独立立即数**，同分支里两者一致 ⇒ 不是看错。

### 33.3 士兵：`bot_` 前缀（`0x4ab060`–`0x4ab270`）

皮肤名取自 `GraphicsManager` 的 `HashMap<u32 /*player_id*/, String>`（桶距 `0x20`，
`0x4aac8c`–`0x4aad48` 查表），命中就 `String::clone` 进一个 `Cow<str>` 槽
（`[sp+0x20..0x38]`，borrowed 用 `capacity` 的高位标记）；取不到就写
`0x8000000000000000`（= `Cow::Borrowed("")`）。随后是三个分支：

```text
0x4ab060  ldr  x20, [sp, #0x20]        ; Cow 的 capacity
0x4ab068  cmp  x20, #0x8000000000000000
0x4ab06c  b.ne 0x4ab0e4                ; ── 空皮肤 ⇒ 写点 1（DeathEffect）
0x4ab0e4  ldp  x21, x8, [sp, #0x28]    ; x21 = ptr, x8 = len
0x4ab0e8  cmp  x8, #0x3
0x4ab0ec  b.hi 0x4ab218                ; ── len ≤ 3 ⇒ 写点 2（DeathEffect）
0x4ab218  ldr  w9,  [x21]              ; 前 4 个字节
0x4ab220  mov  w10, #0x6f62            ; 'b','o'
0x4ab224  movk w10, #0x5f74, lsl #16   ; 't','_'
0x4ab22c  cmp  w9, w10
0x4ab234  b.eq 0x4ab24c                ; ── "bot_*" ⇒ 写点 3（AshEffect）
                                       ; ── 其余 ⇒ 写点 2（DeathEffect）
```

**这与队伍无关**：同一条路径上唯一的 `get_team(player_id)`（`0x4aac40`）结果被
`and w2, w8, #0x1` 送进 `flip`/颜色，没有进入登记的任何一个分支。

### 33.4 靶子与"迟到的皮肤"

* `add_target` 在 `0x4a583c`–`0x4a5858` 现场拼出 6 个字节 `target`（`0x7465` + `0x6174`/`0x6772`
  两个立即数），交给 `set_skin_graphics`，然后在 `0x4a589c`/`0x4a58d0` 两处写 `2`。
* `handle_graphics_info` 的两条闸门：事件 tag 必须是 **51 `SkinGraphicsInfo`**，
  且 `graphics_str` **长度 ≥ 4 且以 `bot_` 开头**（`0x4aa348` 同一对立即数）；
  命中后对一批 id 逐个登记 `3`（循环体 `0x4aa410`–`0x4aa47c`）。

**回放里能直接看到这条链**（`1782640836`）：

```text
tick 20  SkinGraphicsInfo{881,"bot_0"}
tick 20  EntityEffectInfo{880,"AshEffect"} / {881,"AshEffect"} ×2 趟   ← §33.2 写点 5
tick 3464 EffectInfo{885, AshEffect} / {886, AshEffect}                ← 这两人死时的死亡块
```

⇒ 一个玩家开局时若还没选皮肤（登记 `DeathEffect`），等 `bot_N` 的 `SkinGraphicsInfo`
到了，他名下实体的登记会被**改写**；死亡时发的就是这个改写后的值。

### 33.5 落码与**对拍口径**（数字一位没动，原因是硬约束）

`src/` 的改动（都在允许范围内）：

* `graphwar_entity_effect_manager`：新增 `BOT_SKIN_PREFIX`/`TARGET_SKIN`、
  `register_soldier`/`register_target`/`apply_skin_graphics` 三个**登记点**投影；
* `game::Match`：`new` 给入参士兵做出生登记（此刻没有皮肤 ⇒ `DeathEffect`）、
  `add_target` 登记 `Spark`、新增 `note_skin_graphics`（§33.4 那次改写）、
  新增 `entity_effect_of` / `handle_entity_removed`；
  `execute_results` 的死亡块改成**查表**，`None` ⇒ **连 `EffectInfo` 都不发**。

**`docs/141` 的 401 份快照上，before/after 一位没变**：

| 指标（`examples/sim_turns --replay-sim`，401 份定格快照） | before | after |
|---|---|---|
| 结算批内容命中 | 21 / 1080 | 21 / 1080 |
| 结算批**消息种类序列**命中 | 916 / 1080（84.8%） | 916 / 1080（84.8%） |
| 多发批（`>=2` 发）种类序列 | 93 / 130（71.5%） | 93 / 130（71.5%） |
| 完全一致的回放 | 1 / 401 | 1 / 401 |

不是"没改对"，而是**这份口径拿不到皮肤**：`_scaffold::replaydiff::Predictor::new` 只用
`Inputs::scan` 的 `pos`/`alive` 建 `Match`（`Match::new(room, obstacles, soldiers, tick)`），
`SkinGraphicsInfo` / `TargetInfo` 都在**没喂进去**的那一侧。于是每个实体走的都是
"出生时还没有皮肤"这条分支 ⇒ 全部 `DeathEffect` ⇒ 与本轮之前的"写死 DeathEffect"
**输出逐字节相同**。

要看到收益，需要让对拍器把两条**输入**喂进来（`docs/141` 的量纲不变，只是多喂输入）：

```rust
// _scaffold/replaydiff.rs::Predictor::predict，在 cursor 推进的那一段里
"SkinGraphicsInfo" => if let (Some(id), Some(s)) = (m.get_i64("entity_id"), m.get_str("graphics_str")) {
    self.model.note_skin_graphics(id, &s);
},
"TargetInfo" => if let Some(id) = m.get_i64("target_id") { self.model.add_target(id, 2) },
```

**实测（本轮用一次性探针跑过，探针不入库）**：把上面两条喂进去、并把
`Policy.produced_effects` 扩成四类（否则回放的 `AshEffect` 会被当成"我方不产"整类投掉，
这个问题**问不出来**）：

| 口径 | 未喂皮肤 | 喂了皮肤 |
|---|---|---|
| 默认 `Policy`（Ash/Spark 当我方不产） | 多发批 93 / 130 | 93 / 130（Ash 仍被投掉，看不见） |
| 严格 `Policy`（四类都参与比较） | 多发批 **77 / 130** | 多发批 **100 / 130（+23）** |
| 严格 `Policy`，全语料结算批种类序列 | 833 / 1080 | **918 / 1080（+85）** |

⇒ 机制对了：**+23 个多发批**靠"照抄登记表"救回来（`docs/141` 记的 19 例全在这个集合里，
多出的 4 个是"死亡块里 Ash 与 Death 混排"的批）。剩下的差距是死亡集合漏报与爆炸点，
不在本节范围。

### 33.6 **改正 §29.3**：死亡那条的 `effect_id` 是**计数器**，不是实体 id

§29.3 的表格把 `0x4a8cb0` 那处写成"`effect_id` = 实体 id"。本轮逐指令复核后**改成计数器**：

```text
0x4a8c50  ldurb w21, [x13, #-0x4]      ; effect_type ← 表值（u8）
0x4a8c68  ldxr  w23, [x28]             ; w23 ← 会话级原子计数器
0x4a8c6c  add   w8, w23, #0x1
0x4a8c70  stxr  w9, w8, [x28]          ; 计数器 +1
0x4a8c90  mov   w1, w23
0x4a8c94  bl    EffectManager::add_effect   ; ← effect_id = w23
0x4a8cb8  stp   w23, w24, [x29, #-0x48]     ; EffectInfo +0x18 = w23, +0x1c = w24(start_tick)
0x4a8cbc  sturb w21, [x29, #-0x40]          ; EffectInfo +0x20 = effect_type
```

事件基址 `x29-0x60` 与 §29 的 72 字节布局逐字段对上（`+0x00` tag /
`+0x08`,`+0x10` 坐标 / `+0x18` `effect_id` / `+0x1c` `start_tick` / `+0x20` 类型）；
`w23` 在 `0x4a8c68` 被 `ldxr` **覆盖**，所以它此刻只能是计数器。
回放侧同结论：`1782640836` 一批里死者是 877/881/880，三条死亡 `EffectInfo` 的
`effect_id` 是 **884/885/886**（连号），与随后的爆炸 887 共用同一个计数器。

⇒ 我们原来的 `self.next_effect_id` 自增是**对的**；错的是"类型写死 `DeathEffect`"。

### 33.7 未知

| # | 未确定 | 缺什么 | 等级 |
|---|---|---|---|
| 1 | `handle_graphics_info` 里"一批 entity id"的确切来源 | 只解到形状（一张 `HashMap` 查表 + `SpecFromIterNested::from_iter`，`0x4aa398`–`0x4aa3e8`）；是"该玩家名下实体"还是"名下士兵"没有逐条确认 | **未知**（两种读法在本仓库行为相同：我们只有 `Match::soldiers`） |
| 2 | 写点 6（远端处理器）是覆盖还是先比较 | 没逐指令核 | **未知**（不影响本地局） |
| 3 | `bot_` 之外还有没有别的"特殊皮肤" | 全语料只出现 `target` / `bot_0..5` / 人类皮肤三类；**没有**枚举全表皮肤名 | **未知**（回放侧 899/953 全中，没有反例） |

---

## 34. `EntityDrawer` 成了真 Godot 节点（2026-11：第一个垂直切片，72 条 headless 断言全过）

**一句话**：`src/_scaffold/entity_drawer_class.rs` 在 `gdext-bindings` feature 下把
`entity_drawer.rs` 的**纯逻辑**挂成 `Control` 子类 `EntityDrawer`；`spawn_entity(id, x, y)`
真的建出 **3 个 `Sprite2D` + 1 个 `RichTextLabel`**，位置 / 缩放 / 翻面 / 不透明度**全部**来自
复原的算式（`sprite_transform` / `name_label_layout` / `death_alpha`），贴图是程序生成的
8×8 纯色 `ImageTexture`（**不依赖原版 pck**）。headless 实测 **72 条断言全过**。

> 档位（`AGENTS.md` §0.3）：**观测** = 这轮 headless 真跑出来的输出；**推断** = 有依据未证；
> **未知** = 没解出来。`cargo test` / `selftest` 的条数**只是回归保护**，不是复原证据。

### 34.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/_scaffold/entity_drawer_class.rs` | **新增 677 行**（代码 291 / `//!` 82 / `///` 119 / 行内注释 129 / 空行 56） | 类本体 + 程序生成贴图 + 名字标签 + 6 条纯逻辑单测 |
| `src/_scaffold/mod.rs` | +4 | `#[cfg(feature = "gdext-bindings")] pub mod entity_drawer_class;` + 3 行注释 |
| `client/tools/entity_drawer_check.gd` | **新增 296 行**（72 条断言） | headless 验收脚本 |
| `docs/16-client.md` | +本节 | — |

`src/entity_drawer.rs` **一行没动**（仍然零引擎依赖）；`src/lib.rs` 没动；`client/` 下既有
`.gd` / `.tscn` / `run.sh` 一个没改。

### 34.2 a) 能不能建成 —— **能**（观测）

```text
$ cargo build --release --features gdext-bindings
$ cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
$ godot --headless --path client --import
$ godot --headless --path client --script res://tools/entity_drawer_check.gd
Initialize godot-rust (API v4.6.stable.official, runtime v4.7.2.stable.official, safeguards balanced)

ok   ClassDB.class_exists("EntityDrawer")
ok   EntityDrawer 能实例化且是 Control
      drawer.get_class() = EntityDrawer
ok   方法 spawn_entity() 存在                       # 另有 8 个方法逐一断言
ok   属性 team_color 往返一致（255）
ok   属性 texture_size 往返一致（8）
ok   控件尺寸设为 (500.0, 300.0)
ok   spawn_entity(0, 5, 5) 返回 4（建了几个子节点）
ok   子节点个数 == 4（实际 4）
ok   子节点 0 是 Sprite2D（皮肤）
ok   子节点 1 是 Sprite2D（脸）
ok   子节点 2 是 Sprite2D（帽子）
ok   子节点 3 是 RichTextLabel（名字）
      子节点名: @Sprite2D@2 / @Sprite2D@3 / @Sprite2D@4 / RichTextLabel
ok   子节点 0 的 texture 非空
ok   子节点 0 的 texture 是 Texture2D
ok   子节点 0 的贴图是 8×8（8×8）                 # 1、2 同上
ok   三个 Sprite2D 都 flip_v = true（entity_drawer::SPRITE_FLIP_V）
ok   三个 Sprite2D 都 texture_filter = 4（entity_drawer::SPRITE_TEXTURE_FILTER）
ok   三层贴图互不相同（皮肤 / 脸 / 帽子）
      sprite0 position=(300.0, 100.0) scale=(0.266667, -2.666667) flip_h=true
      期望   position=(300.0, 100.0) scale=(0.266667, -2.666667) flip_h=true
ok   位置 == (300, 100)（k=10: 250+10·5, 150−10·5）
ok   缩放 == (16/60, −160/60)（unit = 128/8）
ok   fit_content = true（name_label.tscn）        # scroll_active / autowrap_mode 各一条
ok   初始尺寸 25×40（offset_right / offset_bottom，实际 (25.0, 40.0)）
ok   set_entity_name 后 text == "Bob"（实际 "Bob"）
      label position=(15.0, 16.75)（期望 (15.0, 16.75)）min_size=(0.0, 0.0)
ok   名字标签位置 == name_label_layout 的手算结果
ok   死了 30 刻 ⇒ alpha = 0.5（实际 0.500000）
ok   死了 ≥60 刻 ⇒ alpha = 0 且标签隐藏
ok   第二个实体位置 == (200, 115)
ok   x < 0 ⇒ flip_h = false
ok   queue_free 之后回到 4 个子节点（实际 4）
ok   被移除实体的子节点已经真的被释放（is_instance_valid == false）
      引擎回调: ready=1 process=2 resized=0
ok   _ready 被引擎调到（1 次）
ok   _process 被引擎调到（2 次；实测不用 set_process，Godot 4.7 自己开）
ok   resized 信号真的连上了（on_resized 被调到 1 次）
      放大后 sprite0 position=(600.0, 200.0)（期望 (600.0, 200.0)）
ok   控件放大到 1000×600 ⇒ 位置重摆成 (600, 200)
ok   子节点随父节点一起被回收（没有单独 free）
ENTITY_DRAWER 72 passed, 0 failed        # 退出码 0
```

> 上面是**节选**：省掉了 8 条同形的「方法 X() 存在」与 2 条同形的贴图断言；
> 行尾 `#` 之后是**我加的行内说明**，不是程序输出。逐字全文用 37.7 的命令重跑即可。

六条结论（每条都指到上面某一行）：

| 结论 | 档位 | 证据 |
|---|---|---|
| 类注册成 `Control` 子类，9 个方法 + 2 个导出属性都在 | **观测** | `ClassDB.class_exists` / `get_method_list` / 属性往返 |
| `spawn_entity` ⇒ **子节点数 4**：3×`Sprite2D` + 1×`RichTextLabel` | **观测** | `子节点个数 == 4` + 四行类型断言 |
| `Sprite2D.texture` **非空**、是 `Texture2D`、三层互不相同 | **观测** | 三段 `texture 非空 / 是 Texture2D / 8×8` |
| 位置 / 缩放 / 翻面 = `sprite_transform` 的手算值 | **观测** | `(300,100)`、`(16/60, −160/60)`、`flip_h=true`；放大后 `(600,200)` |
| 名字标签的文本 / 不透明度 / 属性跟着复原逻辑走 | **观测** | `text == "Bob"`、`alpha 0.5 / 0 / 1`、`fit_content` 等四条 |
| `_ready` / `_process` / `resized` 真的被引擎调到 | **观测** | `ready=1 process=2`，`set_size` 后 `on_resized` +1 且位置重摆 |

**这张表能证明的是**「纯逻辑 → 节点树」这条链路通了；**不能**证明士兵长什么样
（贴图是纯色方块、名字文本是脚本给的、`_draw` 的准星没画）。

### 34.3 b) 一个「建 4 个子节点 + 接纯逻辑」的类多少行

先给总数，再给能推广到别的类的拆分：

| 块 | 行数 | 其中代码 | 说明 |
|---|---|---|---|
| 文件头 `//!` 文档 | 94 | 0 | 为什么 / 与原版逐条对照表 / 命令 / 契约 / 五条坑 |
| **注册**（`#[derive]`+`#[class]`+字段+`IControl::init`） | 56 | ~30 | **宏只占 2 行**；剩下是 5 个字段与 `init` |
| 属性 2 个（`team_color` / `texture_size`） | 8 | 8 | `#[export] i64` + 两个默认常量 |
| 虚方法 2 个（`ready` / `process`） | 25 | 15 | `ready` 19 行里 10 行是注释 |
| `#[func]` 9 个 + `texture_for` | 234 | ~150 | spawn 72 / relayout 65 / 名字 18 / 死亡 17 / 计数 20 / remove 13 / on_resized 9 / entity_count 9 / texture_for 11 |
| 「造物」：`solid_texture` + `layer_color` + `new_name_label` | 120 | ~45 | 8×8 `ImageTexture`、三层颜色、`name_label.tscn` 的 6 个属性 |
| `EntityNodes` 结构 | 22 | 8 | 4 个句柄 + 棋盘坐标 + 名字 + 死亡刻 |
| 纯逻辑单测 6 条 | 107 | 60 | 顺序 / 颜色 / 手算位置 / 镜像 / 淡出 / 标签布局 |
| **合计** | **677** | **291** | — |

**能推广的结论**：

* **注册、属性表、方法表、虚方法表一律 0 行**（gdext 宏全包）。对比 §31.3 的手写绑定：
  同一个「1 属性 + 4 方法、不画东西」的类要 **~500 行**手工 ABI 搬运。
* 真正与「建 4 个子节点 + 接纯逻辑」有关的**代码**只有 **~155 行**
  （`spawn_entity` 49 + `relayout` 52 + `remove_entity` 11 + `texture_for` 8 + 两个造物函数 ~35）。
  再往前的纯逻辑（算式、常量、子节点种类表）**一行没写**——全在 `entity_drawer.rs` 里。
* 剩下 136 行代码是**观测点与文档**：9 个方法的 doc、5 条坑的说明、被照抄的原版常量注释。
* 换成 6 条单测（107 行）之后，「类里有没有偷藏第二份算术」这件事有回归保护。

### 34.4 c) 踩到的坑（每条都是本轮实测，不是听说）

1. **`Gd<Node>` 不保活，也不负责释放。** `godot-core` 的 `RawGd::drop` 注释写死：
   「If the held object is manually-managed, **nothing happens**」。节点归**父节点**所有
   ⇒ 缓存句柄只是弱引用；校验脚本第 14 组断言：本类被 `queue_free` 之后，我们手里那个
   `Gd<Sprite2D>` 已经 `is_instance_valid == false`，而**子节点是引擎跟着父节点回收的**
   （我们一行 free 都没写）。所以要删实体，必须自己 `queue_free`（`remove_entity` 就是这么做的）。
2. **句柄失效之后再碰 = panic + 卡死。** 从 GDScript 直接把某个子节点 `free()` 掉，
   再调 `relayout()`：
   ```text
   PROBE before: valid=true children=4
   PROBE after free(): valid=false children=3
   ERROR: [panic godot-core/src/classes/class_runtime.rs:379]  Sprite2D::upcast_ref:
          access to instance with ID 32631686609 after it has been freed
   SCRIPT ERROR: Bug: Invalid call error code 1337.
   ```
   balanced safeguard **检出了**野句柄（不会静默 UB），但那次 `#[func]` 直接失败，
   **进程随后卡住不退出**（60 s `timeout` 才杀掉）。⇒ 句柄与节点必须同生共死；
   本轮**没有**加 `is_instance_valid` 防御（原版也不加），靠「只在自己的 `remove_entity` 里删」。
3. **树外 `add_child` 只记父子关系。** `--script` 模式的 `_initialize()` 跑在根节点进树之前：
   那一刻 `is_inside_tree()` 是 false、子节点的 `_ready` / `_process` 都不会来。
   本类**不依赖**它们（`spawn_entity` 自己调一次 `relayout()`），所以「先 spawn 再进树」
   和「先进树再 spawn」一样能过断言。
4. **`resized` 是 `_ready` 里才连的** ⇒ 树外 `set_size` 不会自动重摆（信号那时还没连）。
   要嘛手动 `relayout()`，要嘛等进树。
5. **不用写 `set_process(true)`。** 本轮把这句**删掉重编**，`process_call_count` 照样是 2
   —— Godot 4.7 对「实现了 `_process` 虚方法」的扩展类会自己开；原版 `ready` 的证据里
   也没有这一句（连完信号、订完 6 个事件后写的是 `+0x108` 那个 bool）。**观测**
   （上一版代码里我们写了它，还写了错注释，本轮删掉并改正）。
6. **借用检查 `E0499` 是这类类的日常**：`self.entities.get_mut(id)` 的借用没结束就调
   `self.relayout()`（它也借 `*self`）⇒ 编译不过。要先用一个块把「改状态」做完。
7. **`--import` 与覆盖 `.so` 两个静默陷阱照旧**（`AGENTS.md` 那三条）：
   新增 `.gd` 后不 `--import`，Godot 静默不加载；`cargo build` 之后不 `cp` 到 `client/`，
   跑的是旧内核。本轮两次都先 `--import` 再断言，才没有出现「改了没生效」的假阴性。

### 34.5 原版节点树的证据（本轮新用到的两条，都不是猜的）

1. **`docs/16` §2.1.10 的运行时 dump**：`GraphwarPlane/@EntityDrawer@N/@Sprite2D@N`、
   `GraphwarPlane/@EntityDrawer@N/<name_label 实例>`；`ShowNames` 那一行还观测到
   `@EntityDrawer@N` 下 **4 个名字 `RichTextLabel`**（visible 1→0）。
   ⇒ ① 一个 `EntityDrawer` 挂在 `GraphwarPlane` 下、**每个实体一个名字标签**（与
   `ENTITY_CHILD_NODES` 的 4 项、每实体 4 个节点一致）；② 三个 sprite **没有名字**
   （`@Sprite2D@N` 是 Godot 自动名）⇒ 本轮也**不显式命名** sprite。
2. **`recovered-src/name_label.tscn`（pck 回收的原版场景）**：`offset_right=25` /
   `offset_bottom=40`、`fit_content=true`、`scroll_active=false`、`autowrap_mode=0`、
   内联 `Theme`（`StyleBoxFlat`：bg/border 全 alpha 0、四边 2px、圆角 20）
   ⇒ 本类的名字标签按这 6 项逐条重建（不加载那个场景，因为 `client/` 里没有它）。

**还没解 / 没做**（诚实清单）：

* `_draw` 的准星（三段弧 + 三个箭头，几何已在 `entity_drawer::ring_primitives`，但本切片没接）；
* `ready` 里那 6 个后端事件（`GraphwarBackend` 还没接到节点层）；
* `entity_removed_event` 触发的清理（`entity_drawer::UNKNOWNS` 第 2 条"消失判据"仍未解）；
* `GraphwarTextureLoader`（本类用程序生成贴图顶替）、`GraphwarPlane` 谁来 `add_child` 本类；
* 名字文本从哪来（原版走名字管理器 / backtracer，不归本模块）。

### 34.6 d) 剩下 10 个类能不能照这个模板批量做 —— **能，但要认清三类差异**

名单按 `docs/18` §6.5 的 12 个 GDExtension 类：减去已落地的 `AxisDrawer`（§31，能注册 + `_draw`）
与本节 `EntityDrawer`，**实剩 10 个**（任务书说 11 个，是把 `EntityDrawer` 自己也算进去的数）。

基类与虚方法一列来自 `src/*.rs` 各文件头 + `docs/02` §17 的 `TRAIT_IMPLS`（**观测**）：

| 类 | 形状 | 照本模板还要补什么 | 风险 |
|---|---|---|---|
| `PlayerShowcase` | `Control` + `IControl::draw`（画三层贴图）+ `ready`（灌名字 + 连信号）+ `process`（可见性闸门） | 补一个 `_draw`；其余与本类几乎一样 | 低 |
| `GraphwarPlane` | `Control` + 画棋盘框 + 每帧驱动障碍绘制器 + 子节点（`@AxisDrawer@N` / `@EntityDrawer@N` / `@Line2D@N`） | 补 `_draw`；**它才是父节点**，要真的 `add_child` 本类 | 中 |
| `EffectDrawer` | 图元 + `EffectData` 状态机（`src/effect_drawer.rs`） | 补 `_draw`（与 `AxisDrawer` 同形，§10 已证 gdext 的 `_draw` 会被调到） | 低 |
| `GraphwarLongPressAnimation` | `Control` + **唯一的虚函数 `draw`**（读自己的启动时刻） | 补 `_draw` | 低 |
| `GraphwarLanVBox` | `VBoxContainer`（`IVBoxContainer`）、**没有任何方法** | 换基类（`#[class(base = VBoxContainer)]`） | 低 |
| `GraphwarButton` | `Button`（`IButton`）+ `pressed` / `button_up/down` / `input_text` | 信号接线（见下）+ 字符串导出属性 | 中 |
| `GraphwarFunctionInput` | `LineEdit`（`ILineEdit`），**没有 `LineEdit` 子节点**（文字状态在 Rust 侧） | 信号接线 + 字符串属性 | 中 |
| `GraphwarSetupControl` | `Control`（`IControl`）+ `on_text_change` / `on_visibility_change` / `on_chat_submitted` / `force_title_update` | 信号接线 + 三个容器的子节点管理 | 中 |
| `GraphwarRootNode` | `Node`（`INode`）+ 屏表 `HashMap<&'static str, Gd<Node>>` + 平台回调（权限 / 内购 / `log`） | 换基类；平台回调只能打桩 | 中（内容未知） |
| `GraphwarAdSwitch` | `Node` + 2 个导出方法（`are_ads_enabled` → bool、`get_ad_unit_id` → String）+ 1 个字段 | **本模板用不上**：两个 `#[func]` 就够 | 低 |

**能批量做的三个理由**（本轮实测支撑）：

1. 注册 / 属性 / 方法 / 虚方法全由宏生成（§31.3 那 500 行手工 ABI 已经不需要了）；
2. 「读引擎值 → 调纯逻辑 → 写回节点」这个循环本轮跑通了两次（`_draw` 的 §10 + 子节点的本节），
   剩下 10 个类的算式同样在 `src/*.rs` 里现成躺着（10 个类里有 **4 个**只需再加一个 `fn draw`）；
3. 验收脚本可以**照抄 `entity_drawer_check.gd` 的 14 个段落**（类/方法/属性 → 子节点/类型 →
   贴图 → 位置 → 文本 → 淡出 → 第二实体 → 移除 → `.new()` → 进树回调 → 尺寸变化 → 回收），
   每类只要改「期望值」与「子节点类型」。

**两个必须注意的「不一样」**：

* **有信号的类**：本切片只连**别人的**信号（`resized` → `on_resized`）。`GraphwarButton` 的
  `pressed` / `button_up/down`、`GraphwarFunctionInput` 的 `on_text_change` / `on_text_submitted`、
  `GraphwarSetupControl` 的 `on_text_change` / `on_visibility_change` 三组，**要么**是连原生信号
  （`pressed` / `text_changed` / `visibility_changed`，本类已验证「连别人」这一条路），**要么**是
  自造信号（`#[signal]` + 生成器 `emit()`）。**哪一种还没有证据**（`docs/02` §17 的 `TRAIT_IMPLS`
  只写了 `IControl` / `IButton` 这类 trait，不含信号）⇒ 自造信号那条路**未验过**。
* **有导出属性的类**：本轮只验了 `#[export] i64`。`GString` / `Vector2` / `Gd<Resource>` 属性的
  导出与往返没验过（**未知**）。

**一个要忍住的诱惑**：不要为了「少踩坑」把 4 张 `HashMap` 合成一个公共 helper。
原版 `EntityDrawer` 就是 4 张表（字段偏移 `+0xa8/+0xc0/…`，名字仍是**推断**），
本节的 `EntityNodes` 已经是**一次化简**（4 个句柄塞一个结构）；下一轮迁 `player_showcase`
时应先按 `docs/16` §22 的证据决定要不要拆回去。

### 34.7 复现（三分钟）

```text
# 1) 打开 feature 构建（默认关闭 ⇒ 关着时 crate 仍然零依赖）
export CARGO_HOME=<工作区>/.cargo-home CARGO_TARGET_DIR=<工作区>/target
cargo build --release --features gdext-bindings --offline
cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so

# 2) 必须先 import（否则扩展静默不加载，`entity_drawer_check.gd` 连类都认不出来）
export XDG_DATA_HOME=$PWD/.godot-data XDG_CACHE_HOME=$PWD/.godot-cache XDG_CONFIG_HOME=$PWD/.godot-config
godot --headless --path client --import

# 3) 验收（72 条断言，退出码 0）
godot --headless --path client --script res://tools/entity_drawer_check.gd

# 4) 回归保护（与本节无关的两条硬要求）
cargo test --offline                          # lib 457 / 总计 1488（当轮；现行 1520）
cargo test --offline --features gdext-bindings # lib 463（457 + 本类 6 条）/ 总计 1494（当轮；现行 1595）
bash client/run.sh selftest                   # 694 passed（默认 feature 的 .so）
```

## 35. 三个「基类不是 `Control`」的类成了真节点（2026-11：`Node` / `VBoxContainer` / 基类未定）

**一句话**：`src/_scaffold/` 下新增三份绑定外壳，把 `graphwar_root_node`（基类 **`Node`**）、
`graphwar_lan_vbox`（基类 **`VBoxContainer`**）、`graphwar_ad_switch`（基类**仍未定**，按 `Node` 落）
挂成**真 Godot 节点类**，用**同一套模板**（只有虚方法块不同）。headless 实测
**117 条断言全过**；三份纯逻辑文件**一行没动**。

> 档位（`AGENTS.md` §0.3）：**观测** = 能指到 arm64 `.symtab` 记录 / 反汇编地址 / 本轮 headless 真跑出来的输出；
> **推断** = 有依据未证（同行写清缺什么）；**未知** = 没解出来。
> `cargo test` / `selftest` 的条数**只是回归保护**，不是复原证据。

### 35.0 这一节回答的三个问题

| # | 问题 | 结论 | 档位 |
|---|---|---|---|
| 1 | **换基类要不要改虚方法 trait？** | **只改 3 处**（trait 名 / `Base<T>` 类型 / `init` 参数类型）；`#[func]` 与 `#[export]` **一个字都不用改** | 观测（三份类真跑） |
| 2 | **`GraphwarAdSwitch` 到底是不是 Godot 类？** | **是**（6 条 arm64 `.symtab` 证据，见 39.4）。**但基类定不出来** —— 缺的正是「它一个虚方法都没覆写」 | 观测（是）/ 未知（基类） |
| 3 | **`GraphwarRootNode` 能不能只做骨架？** | **能**：装配部分不做，但「持有子对象 → 转发一次调用」两条链路都通了（`purchase_confirmed` → `Ad_holder`、`show_screen` → 15 个屏的 `set_visible`） | 观测（headless） |

### 35.1 本轮动了哪些文件

| 文件 | 增/改 | 行数 | 内容 |
|---|---|---|---|
| `src/_scaffold/graphwar_root_node_class.rs` | **新增** | 555 | `Node` 基类骨架 + `ScreenHost` 适配器 + 5 条纯逻辑单测 |
| `src/_scaffold/graphwar_lan_vbox_class.rs` | **新增** | 560 | `VBoxContainer` 基类 + 行投影 + 4 条单测 |
| `src/_scaffold/graphwar_ad_switch_class.rs` | **新增** | 269 | `Node` 基类 + 2 个原版 getter + 3 条单测 |
| `src/_scaffold/mod.rs` | 改 | +9 | 三个 `#[cfg(feature = "gdext-bindings")] pub mod …` + 注释 |
| `client/tools/base_classes_check.gd` | **新增** | 402 | headless 验收脚本（117 条断言） |
| `docs/16-client.md` | 改 | +本节 | — |

`src/graphwar_root_node.rs` / `graphwar_lan_vbox.rs` / `graphwar_ad_switch.rs` **一行没动**
（仍然零引擎依赖）；`src/lib.rs`、其它 `src/*.rs`、既有 `client/*.gd`、`docs/INDEX.md`、
`docs/HANDOVER.md` **都没碰**。

### 35.2 问题 1：换基类要改什么（**实测**，不是推理）

三份文件是**同一个模板**的三个实例。逐项对照如下（左 = 本批真正改动的全部内容）：

| 项 | `Control`（§34 的 `EntityDrawer`） | `Node`（`GraphwarRootNode` / `GraphwarAdSwitch`） | `VBoxContainer`（`GraphwarLanVBox`） |
|---|---|---|---|
| 虚方法 trait | `impl IControl` | **`impl INode`** | **`impl IVBoxContainer`** |
| 基类字段 | `base: Base<Control>` | **`base: Base<Node>`** | **`base: Base<VBoxContainer>`** |
| `init` 参数 | `Base<Control>` | **`Base<Node>`** | **`Base<VBoxContainer>`** |
| 可覆写的虚方法集 | `ready` / `process` / `draw` / `notification` … | `ready` / `process` / `physics_process` / `enter_tree` / `exit_tree` … | **同一套**（`IVBoxContainer` 上溯 `IBoxContainer` → `IContainer` → `IControl`；`VBoxContainer` 自己不新增虚方法） |
| `#[godot_api] impl 类名 { … }` | `#[func]` + `#[export]` | **完全一样** | **完全一样** |
| `#[derive(GodotClass)]` + `#[class(base = …)]` | 同一行 | 同一行（只换 `base =`） | 同一行 |

⇒ **结论**：换基类 = 改「虚方法块」的 3 个类型位置 + `#[class(base = X)]` 那一处。
`#[func]` 方法表、`#[export]` 属性、`#[derive(GodotClass)]` 的字段生成（`init` 之外的
`Default` 兜底）**都与基类无关** —— 三套基类下 headless 实测行为一致（39.7 的第 1、2 组断言）。

两条**本轮实测到的基类差异**（不是模板差异，是引擎差异）：

1. **`VBoxContainer` 会自动纵向排列子节点**（`child0.y = 0`、`child1.y = 28`，观测）。
   这正是原版「显示顺序 = `add_child` 顺序」的机制来源；纯 `Node` 没有这个行为。
   ⇒ 「不排序」这条结论在 `VBoxContainer` 下才**看得见**。
2. **`#[export]` 生成的 setter 会占名字**：`#[export] owned: bool` 自动生成
   `set_owned` / `get_owned`，自己再写一个 `pub fn set_owned` 会 **`E0592` 重复定义**
   （本轮踩到，改名 `write_owned`）。同理 `Base<…>` 字段必须叫 `base`。

### 35.3 12 个类的基类对照表（**本轮新产物**，arm64 2.0.60 `.symtab`）

`docs/02-module-map.md` §18.3 只列到「哪 11 个类有 Godot 基类 impl」。本轮把**基类名**取出来了：
gdext 把 `impl I<Base>` 的路径写进了符号名，所以 `grep 'gen::classes'` 一试即得。

复现（`.reference/steam/android-2.0.60/libgraphwarrust.so`，未 strip）：

```text
readelf -sW libgraphwarrust.so | c++filt | grep "gen::classes" \
  | grep -oE "(graphwarrust::[a-z_0-9]+::[A-Za-z]+).{0,200}?gen::classes::[a-z_0-9]+::" \
  | sed -E 's/(graphwarrust::[a-z_0-9]+::[A-Za-z]+).*gen::classes::([a-z_0-9]+)::/\1  <=  \2/' \
  | sort -u
```

输出（11 行，逐条 = 一个类的基类）：

| 类 | 基类（`gen::classes::` 段） | Godot 类名 | 覆写的虚方法（符号里能看到的） |
|---|---|---|---|
| `AxisDrawer` | `control` | `Control` | —（另有 `__virtual_call` ×3） |
| `EffectDrawer` | `control` | `Control` | — |
| `EntityDrawer` | `control` | `Control` | — |
| `GraphwarButton` | `button` | `Button` | — |
| `GraphwarFunctionInput` | `line_edit` | `LineEdit` | — |
| **`GraphwarLanVBox`** | **`v_box_container`** | **`VBoxContainer`** | **`init`（`0x450a90`）、`process`（`0x450c20`）** |
| `GraphwarLongPressAnimation` | `control` | `Control` | — |
| `GraphwarPlane` | `control` | `Control` | — |
| **`GraphwarRootNode`** | **`node`** | **`Node`** | **`init`（`0x399dd0`）、`ready`（`0x39a6f0`）、`process`（`0x39c8a0`）** |
| `GraphwarSetupControl` | `control` | `Control` | — |
| `PlayerShowcase` | `control` | `Control` | — |
| **`GraphwarAdSwitch`** | **（没有）** | **未知** | **没有** |

最后一行就是本批最难的一条，见 39.4。

### 35.4 问题 2：`GraphwarAdSwitch` 到底是不是 Godot 类

#### 结论一：**是**（档位：观测）. 6 条 arm64 `.symtab` 证据

`readelf -sW libgraphwarrust.so | c++filt | grep ad_switch` 逐条读出来的：

| # | 符号 | 地址 / 大小 | 为什么它是证据 |
|---|---|---|---|
| 1 | `<…GraphwarAdSwitch as godot_core::obj::traits::GodotClass>::class_id::**CLASS_ID**` | `.data` `0x8b40c0`，8 B | 这个静态**定义在** `fn class_id()` 里面 ⇒ `impl GodotClass for GraphwarAdSwitch` 存在 |
| 2 | `<… as cap::ImplementsGodotApi>::__register_methods` | `0x43fb5c`，400 B | 方法表注册驱动（`ImplementsGodotApi` 的 supertrait 是 `GodotClass`） |
| 3 | `<… as cap::ImplementsGodotApi>::__register_constants` | `0x43fcec`，400 B | 常量表注册驱动 |
| 4 | `<… as cap::ImplementsGodotVirtual>::__virtual_call::virtual_fn` | `0x4410f4`，156 B | 虚方法派发 |
| 5 | `<… as UserClass>::__default_virtual_call::virtual_fn` | `0x438194`，156 B | 未覆写虚方法时的兜底派发 |
| 6 | `graphwar_ad_switch::GraphwarAdSwitch::__registration_storage::STORAGE` | `.data` `0x8b41e8`，56 B | 惰性注册库的存储（`__register_*` 用的那把锁+函数表） |

外加 `drop_in_place<GraphwarAdSwitch>`（`0x3ae8cc`，28 B）与 4 个
`graphwar_ad_switch::_::__init::__inner_init`（`0x4439a4` 428 B / `0x443b50` 504 B /
`0x443d48` 448 B / `0x443f08` 512 B）—— 后者的**跨度多重集**与 `GraphwarLanVBox` 的 4 个
`__inner_init`（512/504/448/428）**逐个相同** ⇒ 同一组 gdext 单态化被两个类各实例化一次。

⇒ 「`GraphwarAdSwitch` 不是 Godot 类、只是个纯 Rust 模块被误当成类」这条**被证否**。

⚠️ **容易误判的一步**（这也是本批出发时的假设）：`docs/02` §18.3 与出发任务里说的
「符号表里只有 11 个 `impl GodotClass`，缺 `GraphwarAdSwitch`」，数的是
`<… as GodotClass>::class_id` 这个**函数**符号。12 个类确实只有 11 个 `class_id` 函数，
但**第 12 个 impl 的关联常量 `CLASS_ID` 在表里**（证据 1）。所以正确读法是：

```text
class_id() 这个函数被内联/裁掉了 ≠ impl GodotClass 不存在
（关联常量还留在 .data 里，LOCAL HIDDEN，8 字节）
```

#### 结论二：**基类定不出来**（档位：未知）. 缺什么证据写在这里

一个类的基类在这份 `.symtab` 里**只有一个出口**：`<T as I<Base>>` 这族符号（39.3 那张表）。
它**只在类覆写了至少一个虚方法时才生成** —— 而 `GraphwarAdSwitch` **一个都没覆写**
（`docs/16` §20.5：6 个函数全是惰性注册驱动，没有独立方法体；本批也复核了：
它连 `ready` / `process` 都没有）。一个空的 `impl INode for GraphwarAdSwitch {}` 与
「不写这个 impl」编出来的机器码是同一件事 ⇒ **符号表里不存在能区分基类的东西**。

本轮还试过另外两条静态路子，都**失败**了（写下来省得别人再试）：

| 路子 | 结果 |
|---|---|
| 在 `.rodata` 里找 `"GraphwarAdSwitch"` 再找引用它的指令 | 4 处命中，全是 **`type_name` 游程**（`…GraphwarAdSwitchgraphwarrust::axis_drawe…`，**不以 NUL 结尾**）；全 `.text` 的 `adrp`+`add`/`ldr` 扫完，**没有任何一条指令**指向它们 |
| 在 `.data.rel.ro` / `.rela.dyn` 里找指向类名字符串的指针 | **0 命中**（qword 搜 + 20707 条 `RELA` 的 addend 搜都试了） |

⇒ 类的注册走 `.init_array` → `.data.rel.ro` 的函数指针表，基类名是一个 4–13 字节的
**合并池短串**（`"Node"` / `"Control"` / `"VBoxContainer"`），不跟表就**归属不到某个类**。

**缺的证据（任一条即可定案）**：

1. **静态**：`classdb_register_extension_class` 调用点上传的 `parent_class_name` 实参。
   要跟的是 `__registration_storage::STORAGE`（`0x8b41e8`，56 B）里那张函数指针表，
   逐个 disasm 到 `adrp+add` 的短串 + 长度立即数。
2. **运行时**（更省事）：真机 / 能跑原版 `.so` 的 Godot 4.0 环境里
   `ClassDB.get_parent_class("GraphwarAdSwitch")` 一行就够。本机没有那个环境。

#### 结论三：**本文件按 `Node` 落，并标成推断**

理由三条（也写进了 `graphwar_ad_switch_class.rs` 的文件头）：

* 模块文档 [`graphwar_ad_switch`] 与 `docs/02` §16.2 / `docs/16` §20 一直写 `Node`（同样是**推断**）；
* 实例布局能对上「`base` 字段在最前」的写法：`owned` 在 `+0x18`
  （**逐位（arm64）**，`docs/19` §2.10），而 gdext 的 `Base<T>` 是 24 字节
  ⇒ 源码形状就是 `struct GraphwarAdSwitch { base: Base<…>, owned: bool }`；
  但 **24 字节对所有 gdext 基类都一样**，所以它**区分不了**基类（别拿它当证据）；
* 它不覆写虚方法 ⇒ 基类只影响「父类名」与「能不能挂在某个父节点下」；`Node` 是这一族里最宽的，
  **行为上没有可观测差别**。

⇒ **它需要注册**（不是纯 Rust 模块），基类按 `Node` 落、档位 **推断**。

### 35.5 问题 3：`GraphwarRootNode` 只做骨架也能转发

建出来的子节点树（headless 实测，`build_scene_graph()` 幂等）：

```text
GraphwarRootNode                         ← 本类（Node）
├── ScreensControl                      ← 空 Node 容器（原版 _ready 里 get_node 过）
│   └── MainMenu … DisconnectedPopUp     ← 15 个 Control，名字 = Screen::name()
├── IAP_holder                          ← 空 Node 占位（原版 _ready 里 get_node 过）
├── Ad_holder                            ← **GraphwarAdSwitch**（另一个扩展类）
└── GraphwarModuleContainer
    └── GraphwarBanList …                ← 25 个空 Node，名字 = 模块类名
```

两个 holder 的名字、数量、`get_node` 顺序都来自 `graphwar_root_node::READY_NODES`
（**观测**：3 个 `lea` + 3 个长度立即数 + 3 个 `call 0x3acb00`）。

两条**真的跑通**的转发链：

| 链路 | 做了什么 | 证据 |
|---|---|---|
| `purchase_confirmed()` / `purchase_denied()` → `Ad_holder` | 拿到 `Gd<GraphwarAdSwitch>`，`bind_mut()` 写 `owned` ⇒ 再读 `are_ads_enabled()` 变了 | arm64 `0x3a658c` 写 1 / `0x3a61b0` 写 0（`+0x18` 的**唯一**两个写点，`docs/19` §2.10③） |
| `show_screen(name)` → 15 个屏 | 跑 `graphwar_root_node::apply_show_screen`（`0x3af850` 决策表的纯逻辑版），把 `set_visible` 落到真 `Control` 上；两个单列分支的 `call_deferred` 进流水 | `0x3af850` 的控制流（`docs/16` §15.5）+ 本轮 headless |

**刻意没做**（不猜）：`0x3a5760` 那 20288 字节状态机的主体、`0x3b0830` 命令总线的全部键
（只解到 12 条）、25 个 manager 的**真实**装配（只建同名空 `Node` 占位）、两个
`Rc<RefCell<T>>`（`+0x1668` / `+0x16c8`）、`GraphwarTextureLoader`（`+0x16a0`）。

### 35.6 三个类各自的行为清单（原版 vs 本文件 vs 档位）

| 类 | 原版 | 本文件 | 档位 |
|---|---|---|---|
| `GraphwarAdSwitch` | 2 个 getter（`are_ads_enabled = !owned` / 38 字节 AdMob id）+ 1 个 `+0x18` bool | 同 2 个 getter + `#[export] owned`（**推断**：属性可写）+ `owned_raw` / `owned_field_offset` 观测点 | getter 观测 / 基类与属性**推断** |
| `GraphwarLanVBox` | `VBoxContainer`；每帧把源表投影成行（`load`+`instantiate`+`add_child` 一次），复用行只刷字段，源表没有的行 `queue_free`；**不排序**；Join 走内部 `mpmc` 通道、下一帧才连 | 同一套判据（`LanVBox::sync_rows` + `plan_frame`），但**源表由 GDScript 传**；行节点手工造（`Control` + `RoomName` 标签 + `JoinButton` 按钮）；4 个模式图标没画 | 判据/时序观测；行节点造法是我方选择 |
| `GraphwarRootNode` | 装配屏表 + 2 个控制器 + 贴图加载器 + 一批 manager；`0x3af850` 切屏与广告；`0x3a5760` 状态机；`0x3b0830` 命令总线 | 只做「3 个 holder + 15 个屏 + 25 个占位槽」的形状，与 `0x3af850` 的转发；`ready` / `process` 计数**不猜行为** | 形状与切屏观测；状态机/总线**未做** |

### 35.7 验收：`client/tools/base_classes_check.gd`（**117 条断言，0 失败**）

```text
$ cargo build --release --features gdext-bindings --offline
$ cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
$ godot --headless --path client --import          # 必须先 import，否则扩展静默不加载
$ godot --headless --path client --script res://tools/base_classes_check.gd
Initialize godot-rust (API v4.6.stable.official, runtime v4.7.2.stable.official, safeguards balanced)
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ok   ClassDB.class_exists("GraphwarRootNode")      # 另两个类同形
ok   GraphwarRootNode 能实例化且是 Node
ok   GraphwarLanVBox 能实例化且是 VBoxContainer
ok   GraphwarAdSwitch 能实例化且是 Node
ok   GraphwarLanVBox.is_class("Container")（继承链）
ok   GraphwarLanVBox.is_class("Control")（继承链）
ok   GraphwarAdSwitch **不**实现 ready/process（原版 6 个函数全是注册驱动）
ok   属性 ads_slot 往返一致（true）                 # show_global / owned 同形，共 6 条
ok   show_global = true ⇒ 源 = Broker
ok   owned = true ⇒ are_ads_enabled() = false
      ad_unit_id = "ca-app-pub-3940256099942544/6300978111"（38 字节）
ok   owned 的字段偏移 == 0x18（arm64 逐位）
     期望顺序 = ["RoomEntry_127_0_0_1_35249", "RoomEntry_127_0_0_1_35243", "RoomEntry_127_0_0_1_35241"]
     实际顺序 = ["RoomEntry_127_0_0_1_35249", "RoomEntry_127_0_0_1_35243", "RoomEntry_127_0_0_1_35241"]
ok   子节点顺序 == 传入顺序（**没有**按地址排序）
ok   行节点被**复用**（3 个 instance_id 都没变 ⇒ 没有整页重建）
ok   被清掉的行真的被 queue_free 释放了
ok   press_join 之后请求还在通道里（1 条）
      root 直接子节点 = 4
ok   ScreensControl 下有 15 个屏节点（实际 15）
ok   manager_slot_count() == 25（模块槽）
ok   manager_registration_count() == 22（GraphwarGameClient::new 的注册点）
ok   Ad_holder 的身份是 GraphwarAdSwitch（跨类持有，class_exists 级别的证据）
ok   **转发真的写进了子对象的字段**（Ad_holder.are_ads_enabled() = true）
      show_screen("Campaign") 写了 15 次 set_visible
ok   **转发到了真节点**：ScreensControl/Campaign.visible == true
      deferred_log = ["create_ad_view"]
ok   离开 PlayScreen ⇒ call_deferred("create_ad_view") 被记下
ok   进入 PlayScreen ⇒ call_deferred("destroy_ad_view")
      Node 基类回调: ready=1 process=2；VBoxContainer 基类 process=2
ok   GraphwarRootNode._ready 被引擎调到（1 次）
ok   GraphwarLanVBox._process 被引擎调到（2 次）      # 不写 set_process，Godot 4.7 自己开
      VBoxContainer 排列: child0.y=0.000000 child1.y=28.000000
ok   VBoxContainer 把第 2 行排在 1 行下面（y 递增）—— 基类真的是 VBoxContainer
ok   子对象 Ad_holder 随父节点一起被回收（没有单独 free）
BASE_CLASSES 117 passed, 0 failed                  # 退出码 0
```

> 上面是**节选**（省掉了同形的方法存在性断言与重复的属性往返）；行尾 `#` 之后是我加的说明，
> 不是程序输出。逐字全文用 39.7 的命令重跑即可。

四条结论：

| 结论 | 档位 | 证据 |
|---|---|---|
| 三个类都注册成**正确的基类**，`#[func]` / `#[export]` 在三套基类下行为一致 | **观测** | `is_class(...)` 5 条 + 方法表 26 条 + 属性往返 6 条 |
| `GraphwarLanVBox` 加 3 个子项**顺序 = 插入顺序**，复用行不重建，过期行 `queue_free` | **观测** | 期望/实际顺序两行逐字相同 + `instance_id` 不变 + `is_instance_valid == false` |
| `GraphwarRootNode` **只做骨架也能转发**：`purchase_confirmed` → 子对象字段；`show_screen` → 15 个真节点的 `set_visible` | **观测** | `Ad_holder.owned == true` + `ScreensControl/Campaign.visible == true` |
| `_ready` / `_process` 在 `Node` 与 `VBoxContainer` 两种基类下都真的被引擎调到 | **观测** | `ready=1 process=2` / `process=2`；**没有**任何 `set_process(true)` |

### 35.8 回归保护（与本节无关的两条硬要求）

```text
cargo test --offline                            # lib 457 passed / 总计 1499 passed / 0 failed
cargo test --offline --features gdext-bindings   # lib 475 passed / 总计 1517 passed / 0 failed
bash client/run.sh selftest                      # SELFTEST 694 passed, 0 failed
```

* `457 → 475` 的差 = `-4`（`_scaffold::gdext` 的手写入口在打开 feature 时不编译）
  `+22`（`entity_drawer_class` 6 + `gdext_mod` 4 + 本批 12）；
* `selftest` 的 694 在**两份 .so 下都跑过**：默认 feature 的手写绑定一份、本批的
  `gdext-bindings` 一份 —— 都是 `694 passed, 0 failed`（换绑定层对客户端透明，§34 的结论再次成立）；
* ⚠️ §34.7 里记的「总计 1488 / lib 463」是**上一轮**的数；本轮实测是 **1499 / 475**，
  差的是别的批次加进来的测试，不是本批。条数**不是进度**（`AGENTS.md` §0.2）。

### 35.9 仍未解 / 下一步

1. **`GraphwarAdSwitch` 的基类**（本节最大未决项）：缺 39.4 那两条证据之一。
2. **`GraphwarRootNode` 的 `process` 主体**（`0x3a5760`，20288 B / 339 条比较 / 64 个直接调用目标）
   与命令总线 `0x3b0830` 的**全部**键（只解了 12 条）。
3. **25 个 manager 的真实装配**：本批只按 `graphwar_module_container::MODULES` 建了同名空 `Node`；
   各 manager 的节点形态（哪些真是节点、哪些是 `Rc<RefCell<_>>`）**未知**。
4. **`GraphwarLanVBox` 的源表还不在节点层**：原版每帧直接读模块容器里的
   `GraphwarLanBroadcasterV6` / `GraphwarServerBrokerHandler`（`+0x128` / `+0x240`）；
   本批由 GDScript 把表传进来。要让这条链自洽，得先把那两个 handler 挂成节点。
5. **两个 `Rc<RefCell<T>>`（`+0x1668` / `+0x16c8`）与 `GraphwarTextureLoader`（`+0x16a0`）**
   仍然只有偏移、没有类型。

---

---

## 36. 三个"要信号接线"的类成了真节点 + **自造 `#[signal]` 的结论**（2026-11：155 条 headless 断言全过）

**一句话**：`GraphwarButton`（`Button`）/ `GraphwarFunctionInput`（`LineEdit`）/
`GraphwarSetupControl`（`Control`）三个类都注册成了**真 Godot 节点类**，headless 实测
**155 条断言全过**；本节把 §34.6 留的那个「**自造 `#[signal]` 未验**」结案 ——
**能**，而且三种"信号/回调"机制逐条给了**能/不能 + 证据**：

| # | 机制 | 结论 | 一条证据 |
|---|---|---|---|
| 1 | **自造 `#[signal]`**（`#[signal] fn long_press_finished();` + GDScript `connect`） | **能** | `ok 自造信号 long_press_finished 在 get_signal_list 里`、`ok 机制 1：GDScript 收到自造信号 input_selected("X")` |
| 2 | **连引擎原生信号**（`self.base_mut().connect(…)`） | **能**（三种形态） | `ok ready 把 pressed 连到了自己的同名方法（is_connected 为真）`、`ok ready 连上了 3 条子节点信号（实际 3）` |
| 3 | **外部注册闭包表**（原版 `Vec<Box<dyn FnMut(&str)>>`） | **Rust 侧能原样用；GDScript 交不进来** | `ok 机制 3 原版形态：Box<dyn FnMut(&str)> 收到 "X"` vs `ok subscribe() 的参数类型是 Callable` |

> 档位（`AGENTS.md` §0.3）：**观测** = 本轮 headless 真跑出来的输出；**推断** = 有依据未证；
> **未知** = 没解出来。`cargo test` / `selftest` 的条数**只是回归保护**，不是复原证据。

### 36.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/_scaffold/graphwar_button_class.rs` | **新增 619 行**（代码 326 / 接线代码 268 / 其中单测 58） | `GraphwarButton : Button`，3 条原生信号接线 + 两张回调表 + 2 个自造信号 |
| `src/_scaffold/graphwar_function_input_class.rs` | **新增 545 行**（代码 309 / 接线代码 262 / 单测 47） | `GraphwarFunctionInput : LineEdit`，3 条原生信号（**第 3 条连不上，见 §36.5**）+ 28 条折叠 + `fire` 回调 |
| `src/_scaffold/graphwar_setup_control_class.rs` | **新增 750 行**（代码 465 / 接线代码 383 / 单测 82） | `GraphwarSetupControl : Control`，**连子节点**的 3 条信号 + 四格模式 + 玩家条目 + 4 个自造信号 |
| `src/_scaffold/mod.rs` | **+8**（3 行 `pub mod` + 2 行注释） | 三个类都在 `#[cfg(feature = "gdext-bindings")]` 下 |
| `client/tools/signal_classes_check.gd` | **新增 579 行**（代码 402 / 注释 100 / 空行 77） | 155 条断言的验收脚本 |
| `docs/16-client.md` | +本节 | — |

`src/graphwar_button.rs` / `src/graphwar_function_input.rs` / `src/graphwar_setup_control.rs`
**一行没动**（仍然零引擎依赖）；`src/lib.rs` 没动；`client/` 下既有 `.gd` / `.tscn` /
`run.sh` 一个没改；**没有**新增 `docs/*.md`。

### 36.2 a) 三个类都能注册 + 实例化（观测）

```text
$ cargo build --release --features gdext-bindings
$ cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
$ godot --headless --path client --import
$ godot --headless --path client --script res://tools/signal_classes_check.gd
Initialize godot-rust (API v4.6.stable.official, runtime v4.7.2.stable.official, safeguards balanced)

ok   ClassDB.class_exists("GraphwarButton")
ok   ClassDB.class_exists("GraphwarFunctionInput")
ok   ClassDB.class_exists("GraphwarSetupControl")
--- A. GraphwarButton ---
ok   GraphwarButton 能实例化且是 Button
      btn.get_class() = GraphwarButton
ok   is_class("BaseButton") 为真（父类正确）
--- B. GraphwarFunctionInput ---
ok   GraphwarFunctionInput 能实例化且是 LineEdit
ok   GraphwarFunctionInput 是 LineEdit                       # 17 个方法与 1 个属性逐一断言
--- C. GraphwarSetupControl ---
ok   GraphwarSetupControl 能实例化且是 Control
SIGNAL_CLASSES 155 passed, 0 failed        # 退出码 0
```

三个类**各自**的"和原版对不对得上"（脚本里逐条断言，这里摘关键）：

```text
ok   ready 把 pressed 连到了自己的同名方法（is_connected 为真）      # 原版 SIGNAL_LINKS 第 1 条
ok   ready 把 button_up 连到了自己的同名方法（is_connected 为真）
ok   ready 把 button_down 连到了自己的同名方法（is_connected 为真）
ok   dispatch_log == "X|S"（先点一下的 input_text，后长按的 long_press_input_text；实际 "X|S"）
ok   long_press_emit_count() == 1（一次性，只发一次）
ok   再等 2 帧仍是 1 次（不重复派发）
ok   去空格后的表达式 == "sin(x)"（实际 "sin(x)"）
ok   PI 与 π 原样保留（π→n 在 MathFunction::new 里，不在输入框）
ok   â（0xE2）折成 "a"（实际 "a"）
ok   上标 ²（0xB2）折成 "2"（实际 "2"）
ok   '^' 在条件为真时插入 "^"（实际 "^"）
ok   时限循环到 Timer2m ⇒ 标签 01:59（实际 "01:59"）
ok   第 6 个士兵加不进去（饱和在 5）
ok   没有玩家时**不发** start_requested（原版是纯静默，不给提示）
```

⇒ 三个类的**取值/时序**都是从 `src/graphwar_*.rs` 里调出来的同一份纯逻辑
（`ButtonState` / `strip_spaces` / `intent_for_key` / `SetupOptions` / `PlayerEntry`），
本层一行算式都没复制。**这一点能证明**"纯逻辑 → 节点 + 信号"这条链路通了；
**不能**证明原版 UI 长什么样（子节点是替身、图标是路径字符串、聊天日志只有一行）。

### 36.3 b) **三种机制逐条（本节的核心）**

#### 36.3.1 机制 1：自造 `#[signal]` —— **能**（观测）

四件事全验过：**注册**、**带参**、**GDScript `connect`**、**两条发射路径**。

```text
ok   自造信号 long_press_finished 在 get_signal_list 里
ok   自造信号 input_selected 在 get_signal_list 里
ok   基类 BaseButton 的 pressed/button_up/button_down 三条信号还在     # 没被顶掉
ok   自造信号 input_selected 带 1 个 String 参数（实际 1）
ok   GDScript connect("long_press_finished", cb) 返回 OK（0）
ok   GDScript connect("input_selected", cb) 返回 OK（0）
ok   机制 1：GDScript 收到自造信号 input_selected("X")
ok   机制 1：GDScript 收到长按信号 1 次（实际 1）
ok   GDScript connect("options_changed", cb) 返回 OK（4 个 int 参数）
ok   GDScript 收到 options_changed(3, 0, 0, 2)（实际 [[3, 0, 0, 2]]）
```

两条发射路径**都对**，写法不同（本仓库两个类各用一种，方便以后挑）：

| 写法 | 代码 | 出处 | 结论 |
|---|---|---|---|
| **类型安全生成器** | `self.signals().input_selected().emit(&payload)` | `graphwar_button_class.rs` / `graphwar_setup_control_class.rs` | **能**（`WithUserSignals::signals(&mut self)` 要 `&mut self`） |
| **裸 `emit_signal`** | `self.base_mut().emit_signal("expression_changed", &[payload.to_variant()])` | `graphwar_function_input_class.rs` | **能**，而且**返回 `Error`**（可以记账，`emit_errors()` 是空的） |

三条**坑**（都不报错、只静默出错的那种）：

1. **带参数的信号要传引用**。gdext 把信号参数生成成 `impl AsArg<T>`，`GString` 的 `Pass` 是
   `ByRef` ⇒ `emit(payload)` 编译不过（`E0271: expected ByValue, found ByRef`），必须
   `emit(&payload)`。`i64` 参数没这个问题。
2. **生成器借的是 `&mut self`** ⇒ 发信号那一刻**不能再读 `self` 的字段**。所有要发的值
   必须先算成局部变量（本文件里 `let axis = …; let function = …;` 四行就是为了这个）。
3. **自造信号名不能与基类已有信号同名**。`BaseButton` 已经有 `pressed` / `button_up` /
   `button_down` / `toggled` ⇒ 本类自造的两个只能叫 `long_press_finished` /
   `input_selected`。**但信号名与自己的方法名同名是允许的** —— 原版就是这么用的
   （`connect("pressed", Callable::from_object_method(self, "pressed"))`，信号名与处理函数名
   是**同一个 `&str`**），本轮实测这套写法在 gdext 上照跑（`is_connected` 三条全真）。

#### 36.3.2 机制 2：连引擎原生信号 —— **能**（观测；三种形态都验了）

| 形态 | 谁连谁 | 证据 |
|---|---|---|
| ① 连**自己**的、**同名**方法 | `self.base_mut().connect("pressed", callable(self,"pressed"))`（原版 `GraphwarButton::ready`） | `ok ready 把 pressed 连到了自己的同名方法（is_connected 为真）` ×3 |
| ② 连**自己**的、**不同名**方法 | `connect("text_changed", callable(self,"on_text_change"))`（原版 `GraphwarFunctionInput::ready`） | `ok ready 把 text_changed 连到了 on_text_change（is_connected 为真）` |
| ③ 连**别人的**信号（子节点） | `find_child("RoomNameLineEdit") → node.connect("text_changed", callable(self,"on_text_change"))`（原版 `GraphwarSetupControl` 的 `FN_SETUP_WIRING`） | `ok ready 连上了 3 条子节点信号（实际 3；缺失: "")` + 三条 `is_connected` |

判据一律用 `Object.is_connected(信号名, Callable(节点, 方法名))` —— 它比"计数变了"硬：
计数可能因为别的原因变，`is_connected` 直接问引擎"这条边在不在"。

另外**虚方法**（不是信号）也验了：`_gui_input` / `_process` / `_ready` 都是**引擎自己调的**
（`ok _process 虚方法被引擎调到（3 次）`）。而 `_gui_input` 这条路本轮**第一次真的被驱动了**：

```text
      Input.parse_input_event(ê) : gui_input_call_count 0 -> 1, text="eê"
ok   机制 2'：_gui_input 虚方法**被引擎真的派发了**（Input.parse_input_event ⇒ 0 -> 1）
```

⇒ **headless 里可以造真输入**：`Input.parse_input_event(InputEventKey)` → 主循环 →
`Viewport` → `gui_input`。这条以前只在 `entity_drawer_check.gd` 里靠"等两帧"间接验过
`_process`，现在**键盘事件**也能造。

⚠️ 但注意 `text="eê"`：我们折出来的 `e` 与**基类 `LineEdit` 自己插的 `ê`** 都在。
⇒ GDExtension 覆写 `_gui_input` **不是**"替换基类的处理"，基类照样处理同一次按键。
原版插完字之后有没有 `accept_event()` / `set_input_as_handled()` **没有证据**
（`FN_GUI_INPUT` 只解到"插入 + `call("force_update_cb")`"）⇒ 原版**大概也双插**，
这一条登记为**未知**，别当成"我们多插了一个"。

#### 36.3.3 机制 3：外部注册闭包表 —— **一半能**（这是本轮最需要如实说的一条）

原版 `GraphwarButton` 用的是 `Vec<Box<dyn FnMut(&str)>>`（`+0x38/+0x40/+0x48`），
`GraphwarFunctionInput` 用的是**一个** `dyn` 回调（`[self+0x68]`，按名字调 `"fire"`）。
它们**都不是** Godot 的 `connect`。

| 问题 | 结论 | 证据 |
|---|---|---|
| **这个类型在 gdext 的类里能不能原样写** | **能** | 字段就是 `subscribers: Vec<Box<dyn FnMut(&str)>>` / `fire_native: Option<Box<dyn FnMut(&str)>>`，编译通过、运行时真的被调到：`ok 机制 3 原版形态：Box<dyn FnMut(&str)> 收到 "X"` |
| **GDScript 能不能往里塞闭包** | **不能** | `ok subscribe() 的参数类型是 Callable —— GDScript 交给它的只能是 Callable`；`ok subscribe_native_probe() **没有参数** —— 闭包只能在 Rust 侧构造` |
| **Godot 侧看不看得见这张表** | **看不见** | `ok Vec<Box<dyn FnMut(&str)>> **不在**属性表里（不是 #[export]，Godot 侧不可见）` |
| **替代方案** | `Vec<Callable>` / `Option<Callable>`，`callable.call(&[text.to_variant()])` | `ok 机制 3 替代方案：GDScript 的 Callable 收到 "X"`、`… 收到**带空格的原文**（实际 " s in ( x ) "）` |

**为什么交不进来**（三条，都是可核对的硬事实，不是推测）：

1. 跨 FFI 的**只有 `Variant`**。`Variant` 的类型表是 Godot 定义的固定枚举
   （`Callable` / `Signal` / `Rid` / 内建类型 / `Object`），**没有**"任意 Rust 闭包"这一项
   ⇒ 一个 `Box<dyn FnMut(&str)>` 没有任何一条路能被 GDScript 构造出来。
2. gdext 的 `#[func]` 参数必须实现 `GodotConvert`；`Box<dyn FnMut>` 不实现，也**不该**
   实现（`FnMut` 要 `&mut` 收，跨语言调用的生命周期没有对应的 Godot 语义）。
3. 反过来，GDScript 里能给的**唯一**"可调用物"就是 `Callable`（方法 / lambda / 内建方法）。

**三个必须知道的限制**（都实测过，不是听说的）：

* **闭包不能捕获 `Gd<Self>`**。`reentrancy_probe()` 在 `#[func](&mut self)` 里对同一实例再
  要一次 `bind_mut()`，实测：
  ```text
        reentrancy_probe() = panic: Gd<T>::bind_mut() failed, already bound;
        T = ...GraphwarButton. Details: cannot borrow while accessible mutable borrow exists.
  ok   闭包捕获 Gd<Self> 再 bind_mut() 会 panic（被 catch_unwind 接住）
  ```
  所以本文件的探针闭包捕获的是 `Rc<RefCell<Vec<String>>>` 这一层间接。
  （**这条 panic 被 `catch_unwind` 抓住了**，进程没死 —— 那个 `#[func]` 的返回值就是证据。）
* **表的长度不归引擎管**。`Vec` 只说 Rust 侧有几个，`+0x48` 那个"长度"要自己同步
  （`state.subscribers = subscribers.len() + callables.len()`）。
* **`Callable` 不能当 `#[export]` 属性**（gdext 的 `impl_property_by_godot_convert!` 对
  `Callable`/`Signal`/`Rid` 只生成 `SimpleVar`、**不生成 `Export`**，见
  `godot-core-0.5.5/src/registry/property/mod.rs` 的 `no_export` 分支）⇒ 想暴露给编辑器
  只能用 `#[var]`。§34.6 说「`GString` 属性没验过」，本轮**验了：能**（`ok 属性 input_text
  往返一致（"X"）`），`bool` 也能（`ok 属性 caret_condition 往返一致（true）`）。

#### 36.3.4 机制 3 在 `GraphwarSetupControl` 里**不存在**（照实说）

纯逻辑文件里 `FnMut` / `Box<dyn>` 命中 **0 处**（`grep` 可复核）。原版这一屏只有
3 个 `get_node` + 3 条 `connect`（`FN_SETUP_WIRING`），所以本类的接线**全走机制 2**，
本文件**没有**为它编一张回调表。

### 36.4 c) 每个类"真实接线代码"多少行

先给实测分类（`python` 数的：非空非注释行 = 代码；`mod tests` 之后算单测）：

| 文件 | 总行 | 代码 | 其中**接线**（不含单测） | 其中单测 | `//!` + `///` + `//` |
|---|---|---|---|---|---|
| `graphwar_button_class.rs` | 619 | 326 | **268** | 58 | 226 |
| `graphwar_function_input_class.rs` | 545 | 309 | **262** | 47 | 180 |
| `graphwar_setup_control_class.rs` | 750 | 465 | **383** | 82 | 206 |
| `entity_drawer_class.rs`（§34 的模板，对照） | 677 | 291 | **~155**（§34.3 的口径） | 60 | 330 |

**能推广的结论**：

* **注册 / 属性表 / 方法表 / 虚方法表 / 信号表一律 0 行**（gdext 宏全包）。本轮新增了
  「信号」这一项 —— `#[signal]` 也只占 **1 行**，注册、参数类型、生成器全是宏产物。
* 三个类的接线代码比模板的 155 行**多**，原因不是"接线更复杂"，而是：
  ① 每个类都带**一批单行观测点**（`ready_call_count()` / `pressed_call_count()` /
  `wired_count()` …）：三个类合计 **81 个 `#[func]`，其中 34 个是观测点**
  （`*_count` / `*_captured` / `*_log` 三类，`grep` 可复核）——
  这是 §34 定的规矩（没有计数分不清"引擎没回调"和"回调了但没干活"），不是业务代码；
  ② `GraphwarSetupControl` 多出**替身子节点**（`build_stub_children`，30 行）与
  四格/玩家条目的 `#[func]` 搬运（约 120 行）。
* **纯逻辑仍然一行没复制**：`ButtonState`（4 个判定）、`strip_spaces`、`COMPOSED_FOLDS`、
  `intent_for_key`、`SetupOptions` / `TimeMode::next` / `PlayerEntry` / `start_action`
  **全部**从 `src/graphwar_*.rs` 调过来。

### 36.5 d) 本轮新踩的坑 + **两个新发现**

**坑（都实测过）**

1. **`#[export]` 没有 setter 钩子**（gdext 生成的是直接字段访问）。GDScript 改
   `long_press_input_text` 之后，状态机自己那份拷贝**不会变** ⇒ 第一版当场红了
   （`FAIL long_press_input_text 为空时 process 不派发`）。修法：每次读之前
   `sync_from_properties()`（`process` 每帧一次）。**这是"导出属性 + Rust 侧镜像状态"
   这类类的通用坑。**
2. **`Node::find_child` 的 `owned` 默认是 `true`**（Godot 4.6 的默认参数），而代码里
   `add_child` 建出来的节点 `owner` 是 **null** ⇒ 直接 `find_child(name)` **永远找不到**。
   必须 `find_child_ex(name).owned(false).done()`。gdext 把默认参数生成成
   `…_ex()` builder（`recursive` 也是默认 `true`），**不看文档就会静默返回 None**。
3. **单测里不能碰 `GString`**。`GString::from("x")` 要调引擎的构造函数，`cargo test` 下直接
   panic：`Godot binding accessed before initialization or after deinitialization`
   （`godot-ffi-0.5.5/src/binding/single_threaded.rs:170`）。⇒ 纯 Rust 的那一半（`join_text`）
   必须返回 `String`，到 `#[func]` 边界才 `GString::from`。本轮为此改过一次代码。
4. **虚方法不能用 `Object.call("_gui_input", …)` 从 GDScript 调**：
   ```text
   SCRIPT ERROR: Invalid call. Nonexistent function '_gui_input (via call)' in base 'GraphwarFunctionInput'.
   ```
   而且**当前函数被整个中断**（后面 40 条断言一条都没跑，第一次跑就栽在这里）⇒ 这类实验
   必须**单独一个函数**、放在**全部断言之后**（脚本里的 `_probe_virtual_call()`）。
   顺带一条冷知识：**`_gui_input` 在 `get_method_list()` 里、但 `has_method()` 是 false**
   （虚方法进方法表、不进"可按名调用"的名字表）。
5. **`signal` 是 GDScript 关键字**：`for signal in [...]` 直接 `Parse Error: Expected loop
   variable name after "for"`。改叫 `sig_name`。
6. **`--import` + `cp .so` 两个静默陷阱照旧**（`AGENTS.md` 那三条）。本轮还多一条
   **环境坑**：`client/run.sh` 用 `$here/../..` 找 `tools/Godot_…`，在
   `.agent-work/<topic>/repo` 这种**深一层**的克隆里会指错 ⇒ 跑 selftest 要
   `GODOT=/path/to/Godot_…`（见 §36.7）。

**发现 1（2026-11-29 更正）：`size_changed` 的发射者是根 Window，旧版重建接错了对象**

旧版只核对信号名与处理函数名，就把三条连接全部放在输入框自身。重建客户端出现的
`size_changed: ERR_INVALID_PARAMETER` 和 `wired=2` 仅证明这份重建接线有误，不能推出
“原版这条 connect 必然失败”。该结论以及“原版从 Godot 3 迁移时遗留”的推断均撤回。

**观测证据：Windows 原版 COFF 符号与原指令。** 样本为 `gw2/graphwarrust.dll`，SHA256
`ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`；image base 为
`0x180000000`。`GraphwarFunctionInput` 的 `ILineEdit::ready` 位于 Windows VA
`0x180041bc0`（RVA `0x41bc0`），正常路径的三条连接如下：

| Windows VA | 指令/对象来源 | 连接 |
|---|---|---|
| `0x180041c3f` → `0x180041c6f` → `0x180041cc0` | 调 `Node::get_tree` → `SceneTree::get_root`；把返回的根对象交给 `Object::connect` | root Window 的 `size_changed` → 输入框 `on_size_changed` |
| `0x180041d40` | `WithBaseField::base_mut` 取得输入框自身后调用 `Object::connect` | self 的 `text_changed` → `on_text_change` |
| `0x180041dc2` | 同样取得输入框自身 | self 的 `text_submitted` → `on_text_submitted` |

Windows 构建里尺寸连接实际是第一条。其信号字节在 VA `0x1814ca370`，长度 12；
处理函数名在 VA `0x1814c96e0`，长度 15。`SceneTree::get_root` 返回 `Window`，
`Window` 继承声明了 `size_changed` 的 `Viewport`；`LineEdit` 自身没有该信号。
恢复出的 `main.tscn` 已在主场景里实例化隐藏的 `PlayScreen`，其子节点包含输入框，
所以 `visible=false` 不能解释为延迟到进对局才执行 `_ready`。

当前接线修正保留 `SIGNAL_WIRING` 的三个名字，只将 `size_changed` 的发射者改为根
Window，不改名为 `resized`，不增加伪造信号。`signal_classes_check.gd` 对此检查三条
连接成功、`connect_errors` 为空、root 的真实信号派发使回调计数增加，以及节点释放后
该 root 连接由引擎自动解绑；负对照仍检查 `LineEdit` 自身没有 `size_changed`。
本次集中构建后，`signal_classes_check.gd` 实跑 158 项通过，包含上述真实根信号与自动解绑检查。

**2026-11-29 更正：尺寸数值语义已接入。** 原版在根连接后于 Windows VA
`0x180041cc8` 调 `update_sizes`（VA `0x180035b00`）；`on_size_changed`
（VA `0x1800377c0`）也直接跳到该函数。按该 Windows COFF 函数的指令，初值为
`int(viewport_width) / 30`；文本宽度估计按 UTF-8 字节数乘字号，再乘 f32 `0.55`
（常数 RVA `0x14c846c`，位型 `0x3f0ccccd`）。估计值大于输入框自身宽度时，
字号改为 `int(input_width / (byte_len * 0.55))`，没有自造的最小 10 px 或留白系数。
纯数值体在 `src/graphwar_function_input.rs::update_sizes`；原生 ready、文本变化和根
尺寸回调均写入自身的 `font_size` theme override，当前 GDScript 输入视图也通过桥接
使用同一数值体。`input_size_check.gd` 实跑 7 项通过，覆盖原生回调、实际窗口变化、
Unicode 字节长度、零宽度和当前视图。证据档为**观测（原指令）**；这些回归不构成
全部输入框行为逐位对拍。

**发现 2：headless 里 `Input.parse_input_event` 能驱动 `gui_input`，但会和基类双插**

见 §36.3.2 末尾（`text="eê"`）。这一条的价值是：**以后所有"键盘/鼠标驱动"的类都能在
`--script` 里真验**，不用只靠 `simulate_key` 这种自己造的口子。

### 36.6 三个类各自"没做/未知"的清单（照实写）

| 类 | 没做 / 未知 |
|---|---|
| `GraphwarButton` | 动画节点（`AnimationRect` → `GraphwarLongPressAnimation`）的**两个 `Instant` 字段没写**（那个类还没节点实现）；只 `find_child` 记住"有没有"，**故意不持句柄**（§34.4 坑 2 的野句柄） |
| `GraphwarFunctionInput` | 根 Window 的 `size_changed` 接收路径及初次/回调 `update_sizes` 已按 Windows COFF 接入，数值与验收见 §36.5；token 边界及 `process` 的完整客户端数据流仍未全部接入；`'^'` 的附加条件仍用 `#[export] caret_condition` 显式代替（语义**未知**） |
| `GraphwarSetupControl` | 11 个 `get_node` 里只建 3 个替身；**18 个 gdext 薄壳 + 6 个虚方法胶水 + 3 个事件回调的语义仍然未知**（`src/graphwar_setup_control.rs` 模块头那两张表，本文件**不声称**还原了它们）；4 个模式按钮**按证据不连** `pressed`（原版就没连）；玩家列表 5 个行构件只做数据层，不建行节点 |

### 36.7 复现（五分钟）+ 回归条数

```text
# 1) 打开 feature 构建（默认关闭 ⇒ 关着时 crate 仍然零依赖）
export CARGO_HOME=<工作区>/.cargo-home CARGO_TARGET_DIR=<工作区>/target
cargo build --release --features gdext-bindings --offline
cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so

# 2) 必须先 import（否则扩展静默不加载，脚本连类都认不出来）
export XDG_DATA_HOME=$PWD/.godot-data XDG_CACHE_HOME=$PWD/.godot-cache XDG_CONFIG_HOME=$PWD/.godot-config
godot --headless --path client --import

# 3) 验收（155 条断言，退出码 0）
godot --headless --path client --script res://tools/signal_classes_check.gd
# SELFTEST 风格的汇总行：SIGNAL_CLASSES 155 passed, 0 failed

# 4) 回归保护（三条硬要求）
cargo test --offline                            # lib 457 / 总计 1499（**与本轮之前逐条相同**）
cargo test --offline --features gdext-bindings   # lib 481（= 457 默认 + 6 §34 + 18 本节）/ 总计 1523
# selftest 要**默认 feature** 的 .so ⇒ 重编一次再 cp：
cargo build --release --offline
cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
bash client/run.sh selftest                      # SELFTEST 618 passed, 0 failed, 2 skipped
```

⚠️ **selftest 的条数说明（2026-11-07 第二次更正，这次是 694 对的）**：

`618 passed / 0 failed / **2 skipped**` 与 `694 passed / 0 failed` **不是矛盾，是前置条件不同**——
差的 76 条全在那 2 个被 skip 的套件里，而它们 skip 的唯一原因是**没编 `examples/serve_match`**：

```text
bash client/run.sh selftest
  → 没编 example：SELFTEST 618 passed, 0 failed, 2 skipped
  → 先 cargo build --offline --example serve_match，再跑：SELFTEST 694 passed, 0 failed
```

2026-11-07 18:20 在本仓库实测确认：先把 `serve_match` 编出来，同一份 `client/`、同一个
默认 feature 的 `.so`，得到的就是 **694 passed, 0 failed**。所以 §31 / §34 / `docs/HANDOVER.md`
里写的 694 **没有过期**；需要补的是**这条前置条件**，而不是改数字。

另外两个会把条数弄错的环境陷阱（都实测过）：

* **不要覆盖 `XDG_DATA_HOME`**（例如指到仓库内的 `.godot-data`）——那会把 `user://replays`
  指到空目录，回放相关套件会红（历史记录里出现过 693/1）；
* 依赖 `client/assets/`（用户自己的 `Graphwar.pck` 解出来的）与 `extract_audio.py --import`
  的步骤，缺了也会有套件降级成 skip。

---

## 37. 四个「只多一个 `_draw`」的类成了真 Godot 节点（2026-11：第二～第五个垂直切片，235 条 headless 断言全过）

**一句话**：`EffectDrawer` / `GraphwarLongPressAnimation` / `GraphwarPlane` / `PlayerShowcase`
在 `gdext-bindings` 下各成了一个 `Control` 子类；`_draw` / `_process` 里发出的每一个图元、
每一次状态推进，**实参全部来自 `src/*.rs` 的纯逻辑**（`frame_primitives` / `draw_frame` /
`BOARD_*` / `draw_plan` / `step_effects` / `Showcase::tick`），四个类**没有第二份算术**。
headless 实测 **235 条断言全过**（退出码 0）。

> 档位同 §34：**观测** = 这轮 headless 真跑出来的输出；**推断** = 有依据未证；
> **未知** = 没解出来。`cargo test` / `selftest` 的条数**只是回归保护**，不是复原证据。

### 37.1 本轮动了哪些文件

| 文件 | 增/改 | 行数 | 内容 |
|---|---|---|---|
| `src/_scaffold/effect_drawer_class.rs` | **新增** | 592（类本体代码 239 / 单测 76 / 注释 196 / 空行 49） | 7 个相位 → `draw_circle` / `draw_polygon` / `draw_line`；`step` 走 `step_effects` |
| `src/_scaffold/long_press_animation_class.rs` | **新增** | 484（155 / 85 / 179 / 40） | 两次 `draw_arc`；`_process` + `advance` 推进相位；越过 2π 自己写哨兵 |
| `src/_scaffold/graphwar_plane_class.rs` | **新增** | 495（181 / 64 / 177 / 45） | 3 个占位子节点 + 棋盘框 `draw_rect` + 脏矩形队列 + `resized` |
| `src/_scaffold/player_showcase_class.rs` | **新增** | 665（289 / 75 / 206 / 62） | 读档案 + 3×`draw_texture_rect` + 计数器闸门 + `text_changed` 连线 |
| `src/_scaffold/mod.rs` | +12 | — | 4 个 `#[cfg(feature = "gdext-bindings")] pub mod` + 注释 |
| `client/tools/draw_classes_check.gd` | **新增** | 570（235 条断言） | headless 验收脚本 |
| `docs/16-client.md` | +本节 | — | — |

`src/effect_drawer.rs` / `src/graphwar_long_press_animation.rs` / `src/graphwar_plane.rs` /
`src/player_showcase.rs` / `src/graphwar_player_config.rs` **一行没动**（仍然零引擎依赖）；
`src/lib.rs` 没动；`client/` 下既有 `.gd` / `.tscn` / `run.sh` 一个没改。

### 37.2 四个类各自「真的画出东西了吗」—— 都画了（**观测**）

四个 `ClassDB.class_exists` / `instantiate` / `is_class("Control")` 全过（每个类一条），
下面是**每个类最要紧的那一条**：

```text
--- EffectDrawer
ok   相位 0：_draw 被引擎调到（2 次）
ok   相位 0：每次 _draw 发 1 条 draw_set_transform（2/2）
ok   相位 0：每次 _draw 发 1 个 draw_circle（2/2）
ok   相位 4：每次 _draw 发 1 条 draw_line（3/3）
ok   相位 1：顶点未复原 ⇒ 每次 _draw 记一次 skipped（3/3）
ok   7 个相位分档：圆 4 个（0/2/3/6）、线 2 个（4/5）、多边形 1 个（1）—— 实际 4/2/1
ok   给了 3 个顶点之后真的调了 draw_polygon（3 次，_draw 共 6 次）
ok   每次 _draw 要么画多边形、要么记 skipped，二者之和 == _draw 次数
ok   step(1.0) 推进 60 tick / 相位 2 到期后推进到 3（CircleLargeA → B）

--- GraphwarLongPressAnimation
      angle = 1.256637（期望 0.1·4π = 1.256637）
      draw +3, arc +6（期望 2 倍）
ok   运行中每次 _draw 发 2 条 draw_arc（+6 = 2×3）
ok   没 press 时一条 draw_arc 都不发（原版 0x4d8115）
ok   越过 2π 之后 finished_count ≥ 1（哨兵已写）
ok   结束之后再 _draw 也不发弧了（nanos == 1e9 直接返回）

--- GraphwarPlane
      子节点: Control(@Control@12), Control(@Control@13), Control(@Control@14)
ok   子节点个数 == 3（实际 3）            # 幂等：进树之后 `ready` 没有重复建
      脏矩形 = [570, 370, 630, 430]（期望 [570, 370, 630, 430]）
      plane draw=2 rect=2 process=2 obstacle_updates=4 ready=1
ok   每次 _draw 发 1 条 draw_rect（2/2）
ok   每帧刷 2 次障碍绘制器（4 次 / 2 帧）
ok   `resized` 连上了（on_resized 被调到 1 次）

--- PlayerShowcase
      ready 的 6 步: 取 GraphwarRootNode, 从档案读名字（共享借用）, 取 PlayerNameLineEdit,
                     LineEdit::set_text(名字), 再取 PlayerNameLineEdit, text_changed → on_text_change
      showcase draw=1 texture_rects=3 process=2
ok   第 1 步找不到 GraphwarRootNode（本类没有那个节点；原版这里会 .expect() 失败）
ok   ready 第 4 步把档案里的名字灌进了控件（"Bob"）
ok   ready 第 6 步把 text_changed 连到了 on_text_change
ok   每次 _draw 发 3 条 draw_texture_rect（3 = 3×1）
ok   计数器变了 ⇒ _process 请求重画（1 次）
ok   touches_rank() == false（不读段位 / 队色，有界否定）
      demo 子节点: sprites=yellow, regular_eyes, soldier_helmet label=1
DRAW_CLASSES 235 passed, 0 failed        # 退出码 0
```

> 上面是**节选**：省掉了每个类的 11～21 条「方法 X() 存在」（19 + 11 + 16 + 21 = 66 条）。
> 逐字全文用 39.7 的命令重跑即可。

五条结论（每条都指到上面某一行）：

| 结论 | 档位 | 证据 |
|---|---|---|
| 四个类都注册成 `Control` 子类，方法表齐全 | **观测** | 4×(class_exists + instantiate + is_class) + 66 条「方法存在」 |
| `EffectDrawer` 的 7 个相位各发**恰好**一条图元，多边形在缺顶点时**不调** | **观测** | `4/2/1` 分档 + `skipped == draws` + 占位顶点后 `draw_polygon` 真被调 |
| 长按动画每次 `_draw` 发 **2 条** `draw_arc`，越过 2π 后自己停 | **观测** | `arc +6 = 2×3` + `finished_count ≥ 1` + 停后再 `_draw` 不发弧 |
| 棋盘类建 **3 个**子节点、每帧刷 2 次、脏矩形进出、`resized` 真连上 | **观测** | `子节点 == 3` / `obstacle_updates=4 (2 帧)` / `flushed_total ≥ 1` / `on_resized +1` |
| 名片读档案 + 三层贴图 + 计数器闸门 + 信号连线 | **观测** | 三个默认外观名 + `3×draw` + `redraw_request_count` + `text_changed` 连线 |

**这张表能证明的是**「纯逻辑 → 引擎调用」这条链通了（四类各一种：图元 / 每帧相位 / 子节点 + 脏矩形 / 档案 + 信号）；
**不能**证明这些类长得对：贴图是程序生成的纯色、多边形顶点仍未复原、棋盘上没有曲线和士兵、
`GraphwarRootNode` / `FunctionDrawer` / `ObstacleDrawer` / `GraphwarBackend` 四个类都还不存在。

### 37.3 一处**就地更正**：那两次绘制是 `draw_arc`，不是「两层矩形」

`src/graphwar_long_press_animation.rs` 的 §0 写「画**两层矩形**（黑底 + 白层）」，
§6 把被调 API 记成**未知**（`call *[0x9bc020]`）。本轮按仓库已有的 GOT 槽表把它落定：

| # | 证据 | 内容 | 档位 |
|---|---|---|---|
| 1 | 槽 → 包装 | `draw_arc` 字面量 `0x19f9d0` → 包装 `0x8abca0` → GOT 槽 **`0x9bc020`**（`R_X86_64_RELATIVE` 写入） | **观测** |
| 2 | 调用点 | 全 `.text` 引用 `0x9bc020` 的 `call *…(%rip)` 只有 **5** 条：`EntityDrawer::draw` `0x4b2890` ×3 + `GraphwarLongPressAnimation::draw` `0x4d8100` ×2（`0x4d8485` 黑 / `0x4d84ed` 白） | **观测** |
| 3 | 形参对齐 | 6 个 f32（`xmm0..xmm5`）+ 1 个 int（`esi = 0x1e` = 30）+ 1 个颜色指针（`rdx`）+ 1 个 bool（`ecx = 0`）——与 `draw_arc(center, radius, start_angle, end_angle, point_count, color, width, antialiased)` 的形参表**逐槽对齐** | **观测**（个数/类型）/ **推断**（哪一槽是哪个形参） |

`draw_rect` 的实参是 4 个 f32 + 颜色 + 2 个标量，装不进 6 个 f32 槽；而「旋转角从 0 走到 2π」
这件事本身也只有在**弧**上才有意义 ⇒「两层矩形」那句应当作废（本轮**不改**纯逻辑文件，
只在本节记录；下次动那个文件时请连同 §0 / §6 一起改）。

### 37.4 两处**按证据**与任务书不同（改了什么、为什么）

任务书给这一批的四条指引里，有两条与观测不符。照 `AGENTS.md` §0.3 / §0.6 的规矩**按证据做、
就地写明**：

**(a) 多边形是 `draw_polygon`，不是 `draw_colored_polygon`。**
`docs/16` §18 + GOT 槽表：`draw_polygon | 0x29ef97 | — | 0x9bc238 | 1 | EffectDrawer::draw ×1（0x4e1d8f）`，
全 `.text` 只有这一个调用点；实参是 `(PackedVector2Array, PackedColorArray)`，
而 §18 记到「颜色 = packed/255，**3 份同色**」⇒ 颜色是**每个顶点一份**的数组。
`draw_colored_polygon` 只吃**一个** `Color`，形状对不上。
⇒ 本类调 `draw_polygon`，并把纯逻辑那 1 个颜色按**顶点数**复制（顶点数由调用方给，不硬编码 3）。

**(b) `PlayerShowcase` 原版**没有** 3 个 `Sprite2D` + 1 个标签。**
那是**兄弟类 `EntityDrawer`** 的形状（§21：「士兵不是 `draw()` 画的，是 3 个 `Sprite2D` + 1 个
`RichTextLabel` 子节点」）。`PlayerShowcase` 的 `draw` 是三次 `draw_texture_rect_full` 画在
**自己身上**（arm64 `0x4402b0` / `0x44037c` / `0x440444`），`ready` 里只**取**（不建）一个
`PlayerNameLineEdit`。
⇒ 本类**默认路径 = 证据**（`_draw` 里三次 `draw_texture_rect`）；任务书要的那个形状以
`build_demo_children()` 提供（**显式 opt-in**、文档与代码里都标**非原版**、默认不建），
验收脚本照样断言「3 个 `Sprite2D` + 1 个 `Label`」。
这样「默认跑起来 == 原版形状」，而「任务书要的形状」也有可断言的方法。

### 37.5 每个类多少行 —— 「接引擎」的代码只有 864 行里的三分之一

| 文件 | 总行 | **类本体代码** | 单测代码 | 注释 | 空行 |
|---|---|---|---|---|---|
| `effect_drawer_class.rs` | 592 | **239** | 76 | 196 | 49 |
| `long_press_animation_class.rs` | 484 | **155** | 85 | 179 | 40 |
| `graphwar_plane_class.rs` | 495 | **181** | 64 | 177 | 45 |
| `player_showcase_class.rs` | 665 | **289** | 75 | 206 | 62 |
| **合计** | **2236** | **864** | 300 | 758 | 196 |

对比 §34.3 的 `EntityDrawer`（677 行 / 本体代码 291）：**这四个类加起来 864 行**，
平均每个 216 行——比 §34 那一个还小，因为**注册、属性表、方法表、虚方法表一律 0 行**
（gdext 宏全包），真正要手写的只有「把纯逻辑的返回值搬进 `draw_*` / `add_child` / `connect`」。
四类的纯逻辑（相位跳表、角度算式、棋盘常量、档案偏移、绘制顺序）**一行没写**——全在 `src/*.rs` 里。

### 37.6 本轮新踩的坑（每条都是实测，不是听说）

1. **`step_effects` 会**在验收脚本背后**改相位**。`STATE_TERMINAL_MASK = 0x5b` ⇒ 相位
   0/1/3/4/6 是终态，**2 和 5 不是**；`_process` 每帧调 `step`，只要 `start_tick <= elapsed`
   就换相位（2→3、5→6）。实测现象：给相位 5 建一个元素、等两帧，**3 次 `_draw` 里只有 1 次
   发 `draw_line`**（后两次元素已经变成相位 6 的圆）。
   ⇒ 要断言「**某个相位**画什么」，必须让 `start_tick` 落在**未来**
   （`set_now_tick(1e6)` → `spawn_effect` → `set_now_tick(0)`），否则测的是相位推进。
2. **`60.0 × (1.0 / 60.0)` 在 f64 里截断后是 1 tick，不是 0。** 单测里按「略小于 1」写过一次
   `assert_eq!(ticks_for_delta(1.0/60.0), 0)`，红了；`ticks_for_delta(1.0/600.0)` 才是 0。
   ⇒「一帧等于几 tick」由浮点舍入决定，别用整除猜。
3. **Godot 4.7 的 `LineEdit.set_text()` 不发 `text_changed`**（属性 `text = ...` 也一样）。
   实测：`edit.text = "Carol"` 之后 `on_text_change` 一次都没被调到。headless 里没有键盘，
   要验「信号连对了」只能 `edit.emit_signal("text_changed", "Carol")`。**这条要记住：
   原版这条链是用户输入驱动的，headless 断言的只能是「连线存在且回调正确」。**
4. **`base_mut()` 的独占借用连 `&self` 的方法都挡。** `PlayerShowcase::_draw` 里先
   `let mut base = self.base_mut();` 再在循环里调 `self.texture_for(..)`（`&self`）⇒ `E0502`。
   解法：贴图在 `base_mut()` **之前**一次性取成 `Vec`。这是 §34.4 第 6 条（`E0499`）的孪生坑——
   那次是 `&mut self` 方法，这次连 `&self` 都不行。
5. **`Gd::instance_id()` 返回 `InstanceId`（`.to_i64()`），没有 `Object::get_instance_id()`。**
   gdext 0.5 里 `Gd<T>` 上的是 `instance_id()`；`get_instance_id()` 是 C++ 侧的名字，编译不过。
6. **`PackedStringArray::push` 吃 `&GString`**（`AsArg<GString>` 的 `Pass` 是 `ByRef`）；
   直接传 `GString` 会 `E0271: <GString as ToGodot>::Pass == ByValue` 不满足。
7. **`draw_polygon` 少于 3 个顶点会打印引擎错误**（`CanvasItem::draw_polygon` 的
   `ERR_FAIL_COND_MSG`）。顶点没复原时**不要**「调一下看它抱不抱怨」——本类改成
   `points.len() < 3` 就跳过并记 `polygon_skipped_total`。
8. **跑 `selftest` 时不要覆盖 `XDG_DATA_HOME`。** 实测：手工 `export XDG_DATA_HOME=...` 之后
   `user://replays` 指到了一个含 `client/` 文件的目录，回放列表那条断言直接红
   （`SELFTEST 693 passed, 1 failed`）；用 `run.sh` 自己的默认值就是 **694 / 0**。
9. **音频资产必须「先解、再 import」。** 先 `--import` 后解音频，`GwAudio` 仍然报
   `缺资产`（10 条 audio 断言全变 SKIP，`SELFTEST 686 passed`）；解完**再跑一次** `--import`
   才是 694。/tmp 之外的产物与 `.godot/` 都进了 gitignore，不会污染提交。

### 37.7 复现（三分钟）

```text
# 1) 打开 feature 构建（默认关闭 ⇒ 关着时 crate 仍然零依赖）
export CARGO_HOME=<工作区>/.cargo-home CARGO_TARGET_DIR=<工作区>/target
cargo build --release --features gdext-bindings --offline
cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so

# 2) 必须先 import（否则扩展静默不加载，脚本连类都认不出来）
export XDG_DATA_HOME=$PWD/.godot-data XDG_CACHE_HOME=$PWD/.godot-cache XDG_CONFIG_HOME=$PWD/.godot-config
godot --headless --path client --import

# 3) 验收（235 条断言，退出码 0）
godot --headless --path client --script res://tools/draw_classes_check.gd

# 4) 回归保护（三条硬要求，缺一样都跑不到文档里的数字）
cargo test --offline                           # lib 457 / 总计 1499
cargo test --offline --features gdext-bindings  # lib 488（457 − 手写 gdext 的 4 + 本批 35）/ 总计 1530
bash client/run.sh selftest                    # 694 passed（默认 feature 的 .so；别覆盖 XDG_DATA_HOME）
```

### 37.8 还没做 / 未知（诚实清单）

* **多边形顶点公式**（`effect_drawer` 模块 §5）：只读到两组点各乘 `0.2`。本类**不发明**顶点，
  由调用方给；`polygon_skipped_total` 就是「欠了多少几何」的计数器。
* **`draw_line` 的端点**（相位 4/5）：纯逻辑给的是 `from == to == center` 的退化线段；
  原版端点未复原，本类照发（每次 `_draw` 真的调一次 `draw_line`）。
* **`EffectDrawer` 的 tick 从哪来**：原版读 `GraphwarModuleContainer` 那个模块的 `+0x58`，
  本类自己数（`step(delta)`）。
* **障碍**：`step_effects` 的 `is_obstacle` 恒 `false`——`GraphwarObstacleManager` 还没接。
* **`ready` 的 11 个后端事件**（`EffectDrawer` 2 个 + `GraphwarPlane` 3 个 + `EntityDrawer` 6 个）
  一个都没订：要 `GraphwarBackend` 到节点层。
* **`GraphwarLongPressAnimation` 的三次取值**：API 名与语义仍**未知**；本类用
  `get_position()` / `get_size()` 顶前两对，`n` / `c` 做成导出属性。
* **`GraphwarPlane` 的曲线 / 障碍 / 士兵**：一个都没有。`FunctionDrawer` / `ObstacleDrawer` 类
  还不存在，3 个子节点是 `Control` **占位**（自动名 `@Control@N`，名字里的类名就是"还缺什么"）。
* **`PlayerShowcase` 的贴图加载器**：`GraphwarTextureLoader`（根节点 `+0x16a0`）没有，本类用
  程序生成的纯色 `ImageTexture`；`save()` 也不写盘（headless 验收不该有副作用）。
* **`GraphwarRootNode`**：`PlayerShowcase::ready` 第 1 步真的会失败（`root_lookup_failures`），
  原因是**那棵树里没有那个节点**——类本身在 §35 那一轮就做出来了（`ClassDB.class_exists("GraphwarRootNode")`
  一直为真）。本条原文写的"因为那个类还没做"是误记，已在 §38.9 就地更正。

## 38. `GraphwarRootNode` 真装配：3 个 manager 进容器、Setup 屏 → Game 屏、3 个假士兵（2026-11：86 条 headless 断言全过）

**一句话**：此前 12 个 GDExtension 类是**孤立节点**——`GraphwarRootNode` 里那 25 个模块槽
全是空 `Node` 占位，容器的 `add_module` 一次都没被调过。本节把**能开一局的最小集合**
（`GameStateManager` → `TurnManager` → `PlayerManager`）真装进 `GraphwarModuleContainer`，
并把两张屏接上真节点类：**Setup 屏**（`GameSetup`）= `GraphwarSetupControl`，
**Game 屏**（`PlayScreen`）= `GraphwarPlane` + 它的子节点 `EntityDrawer` + **3 个假实体**
（每个 3 个 `Sprite2D` + 1 个 `RichTextLabel`）。headless 实测 **86 条断言全过**（退出码 0）。

> 档位同 §34/§37：**观测** = 这轮 headless 真跑出来的输出 / 能指到 `docs/02` §22 的指令级证据；
> **推断** = 有依据未证；**未知** = 没解出来。`cargo test` / `selftest` 的条数**只是回归保护**，
> 不是复原证据（`AGENTS.md` §0.2）。

### 38.1 本轮动了哪些文件

| 文件 | 增/改 | 行数 | 内容 |
|---|---|---|---|
| `src/_scaffold/root_wiring.rs` | **新增** | 499（代码 149 / 单测 136 / 注释 162 / 空行 52） | 容器装载器：`TypeId` 注册/取回 + 3 个 manager 的装配 + 槽位三态判据 |
| `src/_scaffold/graphwar_root_node_class.rs` | 改 | +318 / −11 | `ensure_scene_graph` 里装配容器；`GameSetup` / `PlayScreen` 换真内容；10 个 `#[func]` 观测口 |
| `src/_scaffold/mod.rs` | +4 | — | `#[cfg(feature = "gdext-bindings")] pub mod root_wiring;` + 注释 |
| `client/tools/assemble_check.gd` | **新增** | 335（86 条断言） | headless 验收脚本 |
| `docs/16-client.md` | +本节 | — | — |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑生成物 | — | `src_files` 104 → **105**、`src_fns` 2171 → **2209**（只这两个数变了；527 个可归属函数与档位分布一位没动） |

`src/graphwar_*.rs` 的纯逻辑文件、`src/lib.rs`、其它 `*_class.rs`、`client/src/**`、
`client/*.tscn`、任何既有断言**一行没改**。

### 38.2 「按类型查到 3 个」到底查的是什么（本节的核心）

容器是 `HashMap<TypeId, Rc<dyn Any>>`（1 字段 / 48 字节，`docs/02` §22.1 的**否定结论**：
**没有** `+0xNN` 偏移、**没有** 25 个字段）。所以"装配"只有一个动作：

```text
container.add_module::<M>(Rc::new(RefCell::new(M::new(…))))
        ↑ 键 = TypeId::of::<M>()，值 = 那个 Rc<RefCell<M>> 的胖指针
container.get_module::<M>() -> Option<Rc<RefCell<M>>>
        ↑ 命中后经 vtable 第 4 字调 Any::type_id，与 TypeId::of::<RefCell<M>>() 比
```

本节装的 3 个（类型名 = `graphwar_module_container::MODULES` 的**原文**）：

| 容器里的键（原版类型名） | 我方等价类型 | 我方 `new` | 取回后这一轮真的读到了什么 |
|---|---|---|---|
| `GraphwarGameStateManager` | `crate::game::Match`（那个模块"运行实体那一半"） | `Match::new(room, obstacles, soldiers, tick_base)` | 3 个 `Target`（`soldiers.len() == 3`） |
| `GraphwarTurnManager` | `graphwar_turn_manager::TurnManager` | `TurnManager::new()` | 玩家 1 = 2 个士兵、玩家 2 = 1 个、玩家 99 = `-1` |
| `GraphwarPlayerManager` | `graphwar_player_manager::GraphwarPlayerManager` | `GraphwarPlayerManager::new()` | `player_id → connection_id` 2 行 |

验收脚本**逐型**断言（`container_has_module("GraphwarTurnManager")` …），**不数总数**；
同一时刻 `container_has_module("GraphwarBanList")` 必须是 `false`、`container_module_count()`
才是 `3` —— 这一对正反断言就是"判据是 `TypeId` 而不是计数"的证据：

```text
ok   container_module_count() == 3（实际 3）
ok   wired_manager_count() == 3（**按类型查**出来的）
ok   容器里按类型查得到 GraphwarGameStateManager
ok   容器里按类型查得到 GraphwarTurnManager
ok   容器里按类型查得到 GraphwarPlayerManager
ok   没装的 GraphwarBanList 查不到（⇒ 判据是类型，不是数量）
ok   胡编的名字 GraphwarNotARealManager 查不到
ok   取回 GameStateManager ⇒ 里面是 3 个假士兵（实际 3）
ok   取回 TurnManager ⇒ 玩家 1 有 2 个士兵
ok   取回 PlayerManager ⇒ player_id → connection_id 表有 2 行
ok   GraphwarBanList 的槽位状态 = placeholder（**如实标**：没装）
ok   GraphwarNotARealManager 的槽位状态 = unknown（原版 25 型里也没有）
```

槽位三态由 `module_slot_status(name)` 回答，判据是**运行时**的（`assembled` 只在
`get_module::<M>()` 真能取回时给出）：`assembled`（3 个）/ `placeholder`（原版 25 型里
有、我们没装的 22 个）/ `unknown`（原版台账里也没有的名字）。

> ⚠️ **§47 起作废这一段**：§41 已把槽位扩到 22 个，§47 起 `module_slot_status()` 报**四档**
> （`wired` / `layout` / `assembled` / `stub`，判据见 §47.1），不再是三态。旧句保留备查。

⚠️ **装配顺序**（`GameStateManager → TurnManager → PlayerManager`）是**我方选择**（= 任务书顺序），
**不是**观测到的原版顺序：`docs/02` §22.4 只给出两侧 22 条 `add_module` 的**调用序相同**与
尺寸序列，没有做 22 条逐型对齐。原版是否让 `GameStateManager` 与容器里的 `TurnManager`
**共享**同一个实例：**未知**（我方 `Match` 自带一个内部 `TurnManager`，容器里的是另一个）。

### 38.3 两张屏：Setup 屏 → Game 屏（切换仍然走 `0x3af850` 的决策表）

没有新增切屏逻辑：`show_screen(name)` 一直是 `graphwar_root_node::apply_show_screen`
（`0x3af850` 的纯逻辑版，§15）。本节只是把两条屏的内容换成了真节点：

```text
ScreensControl/GameSetup   → GraphwarSetupControl（§35 那个类；四格 / 玩家表 / Start）
ScreensControl/PlayScreen  → Control 容器
    └── GraphwarPlane                 ← 有名字（原版 dump 里就叫这个）
        └── @EntityDrawer@N           ← **不** set_name（原版也没命名，§2.1.10 的 dump）
```

父子关系与命名都是**观测**（`docs/16` §2.1.10 的运行时节点树：
`GraphwarPlane/@EntityDrawer@N/@Sprite2D@N`、`GraphwarPlane/@EntityDrawer@N/<name_label 实例>`）；
"Game 屏 = `PlayScreen`"这一条也是**观测**（同一张表里战场挂在 `PlayScreen/.../GraphwarPlane`）。

```text
ok   show_screen(GameSetup) 遍历了 15 个屏（实际 15）
ok   Setup 屏可见
ok   Game 屏不可见（切屏互斥）
ok   visible_screens() == [GameSetup]（实际 ["GameSetup"]）
ok   show_screen(PlayScreen) 遍历了 15 个屏（实际 15）
ok   Game 屏可见
ok   Setup 屏不可见（切屏互斥）
ok   visible_screens() == [PlayScreen]（实际 ["PlayScreen"]）
ok   Setup 屏是 GraphwarSetupControl（真节点类，不是空 Control）
```

### 38.4 Game 屏里的棋盘与 3 个假实体

```text
ok   Game 屏里 GraphwarPlane 恰好 1 个（实际 1）
ok   棋盘节点名 == GraphwarPlane（原版 dump 里的名字）
ok   棋盘下 EntityDrawer 恰好 1 个（实际 1）
ok   EntityDrawer 是 GraphwarPlane 的**子节点**（原版 dump 如此）
ok   EntityDrawer 是引擎自动名 @EntityDrawer@N（原版没 set_name，实际 @EntityDrawer@19）
ok   EntityDrawer 里有 3 个实体（实际 3）
ok   3 个实体 × 4 个子节点 = 12（实际 12）
ok   实体 1 的 4 个子节点 = 3 Sprite2D + 1 RichTextLabel（实际 3 sprite / label=true）
ok   实体 1 的名字标签文本 == P1-1（实际 P1-1）        # 2/3 同理
ok   贴图子节点是引擎自动名 @Sprite2D@N（原版 dump 如此，实际 @Sprite2D@2）
```

* **假实体**：id `1/2/3`、队伍一两人（`x ≤ 0`）/ 队伍二一人（`x ≥ 0`，照 `Team` 的观测判据）、
  名字 `P1-1` / `P1-2` / `P2-1` —— 坐标与名字都是**我方选择**（原版的名字来自
  `GraphwarNameManager` / backtracer，那条链不通）。
* 这 3 个假实体与容器里 `GraphwarGameStateManager` 的那 3 个 `Target` 是**同一份数据**
  （`root_wiring::DEMO_SOLDIERS`），所以"容器里 3 个士兵"和"屏上 3 个士兵"能对上号。

### 38.5 每帧：Plane 的 `_draw` 真的被调到

```text
      plane: draw=1 rect=1 process=1 ready=1
ok   棋盘在树里且可见（否则 _draw 不会被调）
ok   Plane 的 _draw 被引擎调到（1 次）
ok   每次 _draw 发 1 条 draw_rect（1/1）
ok   Plane 的 _process 被引擎调到（1 次）
ok   EntityDrawer._ready 被引擎调到（1 次）
ok   EntityDrawer._process 被引擎调到（1 次）
ok   进树后棋盘有 4 个子节点（3 个 FunctionDrawer 占位 + 我们的 EntityDrawer，实际 4）
```

`_draw` 只在"该重画"时才来（`CanvasItem` 的语义），所以 2 帧后计数仍是 1 ——
脚本断言的是"**被调到过**（≥1）且计数只增不减"，不是"每帧 +1"。
棋盘进树后补上的 3 个 `@Control@N` 是 `GraphwarPlane::ready` 建的
`FunctionDrawer` **占位**（§37.8 的欠账，本轮没动）。

### 38.6 与原版的差别（逐条，别当成"已复原"）

| 项 | 原版 | 本轮 | 档位 |
|---|---|---|---|
| 装了几个 manager | `GraphwarGameClient::new` **22** 条 `add_module` | **3** | 22 是**观测**（`docs/02` §22.4）；3 是本轮范围 |
| 注册顺序 | 22 条的调用序两侧逐位相同，逐型对齐**没做** | `GameStateManager → TurnManager → PlayerManager` | **我方选择** |
| 容器挂在谁身上 | `root+0x1668`（某 manager 的 `Rc<RefCell<_>>`）→ 该 manager `+0x238`（容器）→ `.borrow().get_module::<X>()` | 容器直接挂在根节点的一个字段上 | 原版**观测**；链接方式不同，**容器语义相同** |
| `Weak` 环 | 各 manager 持 `Weak<RefCell<GraphwarModuleContainer>>`（`get_module_wk` 的实参形态） | 3 个 manager **都不**反向持有容器，`get_module_wk` 这条路没接 | 原版**观测**；本层未用 |
| `GraphwarGameStateManager` | 296 字节的原版结构 | 我方 `game::Match`（带 `RoomState` / `Vec` / AI 状态） | 结构**没有**按字节复原（与 296 一致与否未验证） |
| `PlayScreen` 这一屏 | `play_screen_control`（Rust，模块在 `src/` 有纯逻辑） | 只是一个 `Control` 容器 | 控制器**未**节点化 |
| 屏尺寸 | `.tscn` 的容器布局（`PlayScreen/.../PlaneContainer`） | 写死 `1600×900`（= `client/project.godot` 的视口） | **我方选择** |
| 3 个士兵的坐标 / 名字 / 队伍 | `SoldierInfo` / `TeamInfo` / 名字管理器 | 写死（`DEMO_SOLDIERS` / `DEMO_PLAYERS`） | **我方选择**（假数据） |
| 房间状态 6 字段 | `GameInfo` 抓包 | `demo_room()`，6 个取值照搬 `tests/graphwar_game_state_manager.rs` | 取值**观测**（抓包夹具） |
| 棋盘的 `_draw` | 1 个 `draw_set_transform` + 1 个 `draw_rect` | 同（§37 已做） | **逐位**（常量槽） |
| 3 个贴图的像素 | pck 里的真皮肤 / 脸 / 帽子 | 程序生成纯色 `ImageTexture`（§34 的选择） | **我方选择** |

### 38.7 仍是占位 / 未知（诚实清单）

* **剩下 19 个 manager 一个都没装**：容器里只有 3 个键；`GraphwarModuleContainer` 节点下的
  **25 个空 `Node`** 仍然是占位（`module_slot_status()` 回答的是**容器**里装没装，不是节点树）。
* **`PlayScreenControl` / `SetupControl` 的大部分行为**：本轮只把 `GraphwarSetupControl`
  那个类挂上去（它自己按 §36 的结论只连 3 条信号），四格模式的**按钮点击**原版就没连
  （§36 的 `pressed` 未知项）。
* **`GraphwarRootNode` 的两跳链**（`+0x1668` / `+0x16c8` 的控制器、`+0x16a0` 的贴图加载器）
  **未解**，本轮把容器直接挂根节点，是**替代形状**。
* **事件总线**：3 个 manager 的订阅（`new_connection_event` / `tick_event` …）一条都没接——
  本仓库没有 `GraphwarBackend`/`EventHandler`。`Match::new` 里那 7 个订阅点在 `src/game.rs`
  的注释里已如实标注。
* **回合推进 / 开火**：容器里的 `TurnManager` 与 `Match` 内部那个是**两个实例**，本轮不驱动
  回合（`Match::begin_next_turn` 没有被节点层调用）。

### 38.8 复现（三分钟）+ 回归条数

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=$CARGO_HOME/target
export GODOT=<ws>/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cargo build --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/assemble_check.gd   # 86 passed, 0 failed
```

同轮回归（都在本轮实测）：

| 命令 | 结果 |
|---|---|
| `cargo test --offline` | lib **457** / 总计 **1499**，全绿（与本轮之前**一位不差**） |
| `cargo test --offline --features gdext-bindings` | lib **524** / 总计 **1560**，全绿（`root_wiring` 的 6 条单测只在有 feature 时编译） |
| `python3 tools/coverage_matrix.py --check` | **OK**（改 `src/` 后必须重跑生成器，两个生成物一起提交） |
| `base_classes_check` / `draw_classes_check` / `entity_drawer_check` / `signal_classes_check` | **117 / 235 / 72 / 155** 条，全过（既有断言一条没改） |
| `bash client/run.sh selftest`（缺 `client/assets/`） | **606 passed / 2 failed / 23 skipped**（前置条件：当前 `CARGO_TARGET_DIR` 里**已构建** `examples/serve_match`；没编时是 **530 / 2 / 25**，少的就是联机那 2 条 —— 两条数都对，别当成口径打架） |

⚠️ **selftest 那 2 条失败不是本轮引入的**（这是**观测**，不是推断）：把本轮 3 个 `src/` 文件
`git stash` 掉、重编 `.so` 再跑一次，结果**逐字相同**（`606 passed, 2 failed, 23 skipped`，
同样两条 `FAIL`）。两条都依赖缺失的资产：
`点 Skins 页的第 -1 号皮肤`（皮肤列表为空 ⇒ 下标 `-1`）与
`Cancel = 194 宽 / Start = 218 宽（真帧；实际 184 / 167）`（字体宽）。缺 `client/assets/` 时
拿不到 694 条是**预期**，本节只报实测数字。

### 38.9 就地更正（`§37.8` 的最后一条）

`§37.8` 写「**`GraphwarRootNode`**：`PlayerShowcase::ready` 第 1 步真的会失败
（`root_lookup_failures`），**因为那个类还没做**」——**后半句是错的**（`docs/16` §35 那一轮
就把 `GraphwarRootNode` 这个类做出来了，`ClassDB.class_exists("GraphwarRootNode")` 一直为真）。
`PlayerShowcase` 那一步查的是**场景里的节点实例**（`get_node` 一路上溯），
而验收脚本里根本没把 `GraphwarRootNode` 放进那棵树 ⇒ 它照样找不到。前半句（会失败）不变，
原因改成「**那棵树里没有那个节点**」。本节已按 `AGENTS.md` §0.6 就地更正。

## 39. 用 `recovered-src/` 的 105 个原版 `.gd` 换视图层：清点 + 一个最小试验（2026-11，P3 调研）

> **本篇解决什么问题**：`AGENTS.md` §0 第 4 条给的方向是"**视图层改用反编译出的原版 `.gd`**"。
> 本节回答**换得动吗、能换几个、代价多大、先做哪个**，并附一个已经在 headless 里跑通的最小试验。
>
> **产出是决策依据，不是产品代码**：试验脚本只在 `client/tools/` 下，`client/src/**`、`client/*.tscn`、
> `recovered-src/**` **一行没动**（试验用的副本由 `cp` 产生，验收脚本每次都验"逐字节相同"）。
>
> 档位沿用四档，**推断与观测分开写**：本节凡是"数"都来自 headless 真跑或文件枚举（**观测**）；
> "要不要换""代价多大"是**推断**，缺的证据都写在 §39.9。

### 39.1 一页结论

| 项 | 结果 | 证据 |
|---|---|---|
| `.gd` 总数 | **105** = **52 个游戏脚本**（`recovered-src/` 根） + **53 个插件脚本**（`addons/`） | **观测**（文件枚举；`addons/admob/` 52 + `addons/android_IAPP/` 1） |
| **现在就能直接换** | **40 个**（820 行）＝ **39 个零错误** + **1 个有 3 条引擎报错但功能正常** | **观测**：headless 挂树后按 stderr 归属；C 段对副作用逐条断言（§39.3） |
| **要等 PlayScreen 装配** | **5 个**（149 行） | **观测**：`_ready` 直接报 `Node not found: PlaneContainer` 等 |
| **不能换** | **60 个**（3241 行）＝ 平台桥 **6** + 空文件 **1** + 插件 **53** | **观测**：`Ad_holder.gd` 解析失败；8 个原生类不在 `ClassDB`；PCK 里 **0 个** `.so` |
| 最小试验 | 原版 `AdContainer.gd`（19 行，**一个字节没改**）在我们注册的节点上跑通 | **观测**：`RECOVERED_VIEW 57 passed, 0 failed`，退出码 0 |
| 换 `AdContainer.gd` 的唯一障碍 | **2 个成员**：`signal ad_loaded` + `var ad_size: Vector2i`（`GraphwarAdSwitch` 上没有） | **观测**：D③ 段补齐这 2 个成员后原版脚本原样可用 |
| 结论 | 视图层可以换，**但换来的不是"行为"，是"布局公式"**（40 个里 27 个出现 `add_theme_font_size_override`，其余只干最小尺寸/内边距） | **观测**（逐文件读原文） |

三句话：

1. **能换，而且比想的简单**：52 个游戏脚本里有 40 个是"**只看自己子节点 + 视口宽度**"的布局脚本，
   挂在任何容器上都能跑——不需要 `PlayScreen`、不需要联机层、不需要资产。
2. **换不到行为**：这 40 个一共 820 行，**没有一行是按钮按下去干什么**（那在 Rust 里，
   `play_screen_control` 等模块）。换它们只把**字号/最小尺寸的算式**从"我们猜的"变成"原版的"。
3. **原版 `.gd` 的另一半价值是接口规格书**：`AdContainer.gd` 用两行代码（`.ad_loaded` / `.ad_size`）
   就点名了我们 `GraphwarAdSwitch` 缺的两个成员——这比反汇编更快、更准（**观测**，见 §39.5）。

### 39.2 105 个 `.gd` 的构成（先把分母钉死）

| 组成 | 数 | 是什么 | 证据 |
|---|---:|---|---|
| `recovered-src/*.gd` | **52** | 挂在 25 个游戏场景上的**小控件脚本**（`AdContainer.gd`、`VersionLabel.gd`、`CampaingLevelsButtons.gd` …） | **观测**：`find recovered-src -maxdepth 1 -name '*.gd' \| wc -l` |
| `recovered-src/addons/admob/**` | **52** | AdMob 插件（`class_name AdError` 那批 + 7 个 `sample/` + 编辑器插件 `admob.gd`） | **观测** |
| `recovered-src/addons/android_IAPP/` | **1** | `AndroidIAPP.gd`（Google Play 结算插件） | **观测** |
| **合计** | **105** | | 与 `docs/20-source-recovery.md` §2.1 的 105 个 `.gdc` 一致 |

> 与 `docs/20` §5.1 "105 个脚本里**没有一个是屏幕控制器**"那句对得上：52 个游戏脚本里
> **没有** `play_screen` / `lan_lobby` / `player_screen` 这些名字的控制器，全是小控件。

### 39.3 逐文件结论表 · A：**现在就能直接换**（40 个 / 820 行）

判据（**观测**）：下面每个文件都在 `client/tools/recovered_view_check.gd` 的 B/C 段里
`load()` → `new()` → 挂进场景树 → 等两帧，C 段对可观测副作用做了断言
（字号 / `custom_minimum_size` / theme constant / 子节点数），并且 **stderr 里没有一条
`SCRIPT ERROR` 指向它**。**唯一例外**是 `PlayerTabContainer.gd`：它有 3 条
`ERROR: Parameter "child" is null.`（`set_tab_title` 在页签注册前被调，见 §39.9 第 2 条），
标题照样写进去了 —— 所以它算 ✅，但**不能**算"零错误"。

| 文件 | 类型 | 依赖什么节点 | 能不能直接用 |
|---|---|---|---|
| `VersionLabel.gd`（18 行） | 视图（字号） | 自己的子节点 | ✅ 观测：`font_size = int(视口宽/60)` |
| `LanLobbyTitle.gd`（19） | 视图（字号） | 自己的子节点 | ✅ 观测：`/30` |
| `LanLobbyFontResize.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/40` |
| `MainMenuButtonResize.gd`（18） | 视图（字号） | 自己的子节点 | ✅ `/30` |
| `UnlockButtonSize.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/30` |
| `GameSetupPlayerEntry.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/40` |
| `RoomName.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/30` |
| `ExitButtonContainer.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/30`（场景里用了 14 次） |
| `TimerContainer.gd`（21） | 视图（字号） | 自己的子节点 | ✅ `/30` |
| `FireContainer.gd`（21） | 视图（字号+最小宽） | 自己的子节点 | ✅ 观测：`custom_minimum_size.x = 视口宽×0.07` |
| `FxContainer.gd`（21） | 视图（字号） | 自己的子节点 | ✅ `/60` |
| `OffsetContainer.gd`（21） | 视图（字号+最小宽） | 自己的子节点 | ✅ `×0.09` + `/60` |
| `LobbyButtonContainer.gd`（18） | 视图（字号+最小宽） | 自己的子节点 | ✅ `×0.2` + `/30` |
| `TitleSize.gd`（18） | 视图（字号+最小宽） | 自己的子节点 | ✅ 观测：`/8`（主菜单标题） |
| `CampaingButtonSize.gd`（19） | 视图（字号） | 自己的子节点 | ✅ `/15` |
| `ChatContainer.gd`（18） | 视图（字号） | 自己的子节点 | ✅ `/50` |
| `LevelDescriptionScrollContainer.gd`（18） | 视图（字号） | 自己的子节点 | ✅ `/40` |
| `TurnLimitText.gd`（18） | 视图（字号） | 自己的子节点 | ✅ `/20` |
| `IpPopUpMargin.gd`（25） | 视图（字号+四边 10px） | 自己的子节点 | ✅ 观测：`margin_* = 10` + `/40` |
| `HBoxContainer.gd`（25） | 视图（字号+格子尺寸） | 自己的子节点 | ✅ 观测：`×0.05` + `/30` |
| `ViewFunctionsLabel.gd`（25） | 视图（字号+格子尺寸） | 自己的子节点 | ✅ `/10` |
| `ButtonGrid.gd`（26） | 视图（字号+格子尺寸） | 自己的子节点 | ✅ 观测：子节点 `custom_minimum_size = 视口宽×0.05` |
| `LevelTitleLabel.gd`（15） | 视图（**自己的**字号） | 无 | ✅ 观测：给自己写 `/30` |
| `OffsetLabel.gd`（17） | 视图（自己的最小宽） | 自己的子节点 | ✅ |
| `SoldierIconMarginContainer.gd`（15） | 视图（负 margin） | 无 | ✅ 观测：`margin = -视口宽/100`（64 px 视口下截断成 0，断言退化成"覆盖存在"） |
| `HBoxVictoryIcon.gd`（13） | 视图（负 separation） | 无 | ✅ 观测：`separation = -视口宽/10` |
| `ShowcaseMarginContainer.gd`（14） | 视图（四边 5px） | 无 | ✅ `_ready` 只写 4 个 theme constant |
| `LevelTitleContainer.gd`（11） | 视图（空 `_ready`） | 无 | ✅ |
| `endgame_pop_up.gd`（9） | 视图（空 `_ready`） | 无 | ✅ |
| `PlayerNameLineEdit.gd`（1） | 视图（只有 `extends LineEdit`） | 无 | ✅ |
| `MarginContainer.gd`（50） | 视图（安全区内边距） | `DisplayServer` 安全区 | ✅ 观测：`_process` 里比对 `get_display_safe_area()` |
| `MarginContainerPopUpBack.gd`（35） | 视图（同上） | `DisplayServer` 安全区 | ✅ |
| `ShopButtonsSize.gd`（38） | 视图（递归改子节点最小尺寸） | 自己的子树 | ✅ |
| `OptionsContainer.gd`（13） | 视图（`0.25×父高`） | 自己的父节点尺寸 | ✅ 观测：父高 400 ⇒ `custom_minimum_size.y = 100` |
| `ResizeContainer.gd`（17） | 视图（铺满视口） | 视口 | ✅ 观测：`= 视口尺寸` |
| `PlayerTabContainer.gd`（20） | 视图（三个页签标题） | 需要 **3 个子节点**（页签） | ✅ 观测：标题逐字符等于原版（含 U+2009）；⚠️ 见 §39.9 第 2 条 |
| `ChatBox.gd`（21） | 视图（点一下把焦点给输入框） | `../ChatLineEdit`（**只在 `_gui_input`**，`_ready` 不碰） | ✅ 挂树零错误；点一下才需要那个兄弟节点 |
| `CampaingLevelsButtons.gd`（57） | 视图（**运行时造 21 个按钮**） | 无（自己 `new()` 我们注册的 `GraphwarButton`） | ✅ **观测**：见 §39.5.2 |
| `UnlockButton.gd`（11） | 视图（空 `_ready`，**基类是我们注册的 `GraphwarButton`**） | 无 | ✅ |
| `ViewFunctionsLabel.gd`（25） | 视图（字号+格子尺寸） | 自己的子节点 | ✅ |

> 合计 **40 个 / 820 行**。其中 **27 个**出现 `add_theme_font_size_override`（**观测**），
> **32 个**连 `get_tree().root.size_changed`（**观测**，与 `docs/20` §5.1 "32 处"一致）。

### 39.4 逐文件结论表 · B/C/D：**要等装配 / 不能换**（65 个）

#### B1：要等 `PlayScreen` 装配 —— **5 个 / 149 行**（❌）

| 文件 | 类型 | 依赖什么节点 | 能不能直接用 |
|---|---|---|---|
| `ExtraOptionPad.gd`（21） | 视图（按棋盘余高决定显隐） | `find_parent("*PlayMainHBox")` → `PlaneContainer` / `LeftControls/LeftTopButtonsContainer` | ❌ 观测：`Cannot call method 'get_node' on a null value`（`_ready` 第 4 行） |
| `ViewFunctionPad.gd`（27） | 同上 | 同上 + `PlaneContainer/ExtraOptionsVBox/ExtraOptionsHBox` | ❌ 同一句错误（第 4 行） |
| `ExtraOptionsHBox.gd`（44） | 同上（`item_rect_changed` 驱动） | `../../../LeftControls/LeftTopButtonsContainer`、`../../../PlaneContainer` | ❌ 观测：`Invalid access to property 'item_rect_changed' on null`（第 8 行） |
| `ShowExtraButtons.gd`（38） | 视图（**基类是 `GraphwarButton`**，切图标） | `../../../../PlaneContainer` 及其 3 个子路径 + `res://show_extra_buttons.svg` / `hide_extra_buttons.svg`（**资产不在库里**） | ❌ 观测：第 9 行同一个 null 错误；另外 2 个 SVG 也不在仓库里 |
| `AdContainer.gd`（19） | 视图（广告位高度 = 广告实际高度） | `/root/GraphwarRootNode/Ad_holder` + 它的 `ad_loaded` 信号 / `ad_size` 属性 | ❌ **但只差 2 个成员**：见 §39.5.3，补齐后原样可用 |

#### B2：平台桥 —— **6 个 / 491 行**（🚫 桌面/headless 永远用不上）

| 文件 | 类型 | 依赖什么节点 | 能不能直接用 |
|---|---|---|---|
| `Ad_holder.gd`（66） | 平台桥（AdMob） | `AdView` / `AdSize` / `AdPosition` / `AdRequest` / `AdListener` / `LoadAdError` / `MobileAds` **7 个原生类** + `/root/GraphwarRootNode` | 🚫 **观测**：`load()` 直接**解析失败**（10 条 Parse Error），是 52 个里唯一连编译都过不去的 |
| `IAP_holder.gd`（33） | 平台桥（内购转发） | `$IAP_Android` / `$IAP_IOS` 两个子节点 | 🚫 观测：`Invalid access to property 'purchase_confirmed' on null instance` |
| `IAP_IOS.gd`（94） | 平台桥（iOS 内购） | `InAppStore` 单例 + `root.log()` | 🚫 观测：`Attempt to call function 'log' in base 'null instance'` |
| `android_iap.gd`（254） | 平台桥（Google Play 结算） | `AndroidIAPP` 单例 + `root.log()` | 🚫 观测：`await create_timer(1)` 之后 `run_iapp_billing()` 报同一句 |
| `IOS_album_holder.gd`（22） | 平台桥（存相册） | `AlbumIOS` 单例 + `root.log()` | 🚫 观测：`Node not found: "/root/GraphwarRootNode"` |
| `Android_mediastore_holder.gd`（22） | 平台桥（存相册） | `GodotAndroidMediaStorePlugin` 单例 + `root.log()` | 🚫 同上 |

> 这 6 个的共同点：**都要 `root.log()`**（`/root/GraphwarRootNode` 上的一个方法，我们没实现），
> 而且都只在 `Engine.has_singleton(...)` 为真时才干活 ⇒ 在 Linux/headless 上它们**无事可做**。
> **推断**（缺证据：原版 APK 里这些插件的 `.so` 行为）：它们的完整语义只能在真机上验证。

#### B3：空文件 —— **1 个 / 1 行**（🚫）

| 文件 | 类型 | 依赖什么节点 | 能不能直接用 |
|---|---|---|---|
| `ExtraOptionsVbox.gd`（1 行，只有换行） | —— | 无 `extends` ⇒ 是 `RefCounted` 脚本 | 🚫 **观测**：`new()` 出来的不是 `Node`，挂不到任何节点上；25 个场景里也**没有**引用它 |

#### B4：插件 —— **53 个 / 2749 行**（🚫 永远不能换）

| 目录 | 数 | 是什么 | 能不能直接用 |
|---|---:|---|---|
| `addons/admob/admob.gd` + `version_helper.gd` | 2 | AdMob 的**编辑器插件**（`extends EditorPlugin`） | 🚫 编辑器插件，运行时不存在 |
| `addons/admob/sample/` | 7 | 插件自带的 7 个示例（Banner / Interstitial / Rewarded / Ump …） | 🚫 示例，不是游戏的界面 |
| `addons/admob/src/api/` | 9 | `AdView` / `MobileAds` / `InterstitialAd*` / `RewardedAd*` 的 GDScript 外壳 | 🚫 外壳而已，真正的类在原生插件里 |
| `addons/admob/src/api/core/` | 11 | `AdRequest` / `AdSize` / `AdError` / `ResponseInfo` … 的值类型 | 🚫 同上（`class_name` 只是 TypeScript 式的包装） |
| `addons/admob/src/api/listeners/` | 7 | 回调对象（`AdListener` / `FullScreenContentCallback` …） | 🚫 同上 |
| `addons/admob/src/core/` | 1 | `MobileSingletonPlugin.gd`（自检单例是否在） | 🚫 同上 |
| `addons/admob/src/mediation/` | 1 | `MediationExtras.gd` | 🚫 同上 |
| `addons/admob/src/mediation/extras/{adcolony,meta,vungle}/` | 2 + 1 + 4 | 三家广告聚合的 extras | 🚫 同上 |
| `addons/admob/src/ump/{api,core}/` | 3 + 4 | 欧盟同意书（UMP） | 🚫 同上 |
| `addons/android_IAPP/AndroidIAPP.gd` | 1 | Google Play 结算的 GDScript 外壳 | 🚫 原生插件不在包里 |
| **合计** | **53** | | |

**为什么是"永远"**（两条都是**观测**）：

1. `ClassDB` 里**一个都没有**：`MobileAds` / `AdView` / `AdSize` / `AdPosition` / `AdRequest` /
   `AdListener` / `AndroidIAPP` / `InAppStore` —— 8 个全不在（`recovered_view_check.gd` E 段）。
2. **这些插件的二进制不在 PCK 里**：`recovered-src/MANIFEST.tsv` 的 692 个文件里
   **`.so` 出现 0 次**（`grep -c '\.so' recovered-src/MANIFEST.tsv` → `0`）。
   它们是 Android/iOS 侧的原生库，随 APK/AAB 分发，**不在本仓库能触达的范围内**。

### 39.5 最小试验：原版 `.gd` 挂在我们注册的节点上，headless 跑通

脚本：`client/tools/recovered_view_check.gd`（**57 条断言，退出码 0**）。
原件副本：`client/tools/recovered/*.gd`（52 个，**逐字节等于** `recovered-src/`，A 段每次验）。

#### 39.5.1 先说结论：57 条断言里最要紧的 6 行

```text
ok   A：52/52 个副本与 recovered-src 原文件**逐字节相同**
ok   B：51/52 个原版脚本能在 Godot 4.7.2 里**解析**
ok   ★ CampaingLevelsButtons.gd 造了 21 个按钮（实际 21）
ok   ★ 21 个全是**我们注册的** GraphwarButton
ok   D③：`ad_loaded` 抬起 ⇒ 原版 `_update_size()` 把 custom_minimum_size 写成 (320.0, 50.0)（期望 (320, 50)）
ok   E：AdMob / IAP 的 8 个原生类一个都不在 ClassDB 里（实际在：）
RECOVERED_VIEW 57 passed, 0 failed
```

#### 39.5.2 旗舰：原版 `CampaingLevelsButtons.gd` 驱动**我们注册的** `GraphwarButton`

原版这 57 行里有一句 `GraphwarButton.new()`（关卡按钮是**运行时造**的，`docs/16` §2.1.2 记过）。
试验证据（**观测**）：

```text
ok   ★ CampaingLevelsButtons.gd 造了 21 个按钮（实际 21）
ok   ★ 21 个全是**我们注册的** GraphwarButton
ok   ★ 21 个都进了场景树（child_count = 21）
ok   ★ 名字是原版的 `level_0` … `level_20`（首 level_0 / 末 level_20）
ok   ★ `input_text` 也照原样写进去了（首 level_0 / 末 level_20）
```

⇒ 「**原版视图脚本 + 我们注册的节点类**」这条接缝是通的：`set_name()` / `text` /
`add_theme_font_size_override()` / **`input_text`（我们自造的 `#[export]`）** 全部对得上。
这条比"能 load"强得多：它证明**原版脚本能把命令键灌进我们的按钮**（`input_text` 就是 §1 说的"界面与内核的协议"）。

#### 39.5.3 `AdContainer.gd` 三步：原样 → 有节点无成员 → 补 2 个成员

这是本任务最有决策价值的一段：**原版脚本自己写明了它要 Rust 节点类提供什么**。

| 步 | 环境 | 结果 | 证据 |
|---|---|---|---|
| ① | 什么都不给（`/root/GraphwarRootNode` 不存在） | `_ready` 第 8 行炸 | **观测**：`Invalid access to property 'ad_loaded' on a base object of type 'null instance'` |
| ② | 用**我们注册的** `GraphwarRootNode` 建骨架（它自己会造 `Ad_holder = GraphwarAdSwitch`） | 节点找到了，**成员没有** | **观测**：`Ad_holder` 的类就是 `GraphwarAdSwitch`；它有 `are_ads_enabled()`，**没有** `ad_loaded` / `ad_size`；`_ready` 报 `Invalid access to property 'ad_loaded' on a base object of type 'GraphwarAdSwitch'` |
| ③ | 同一个节点换成 `client/tools/recovered_ad_holder_stub.gd`（`extends GraphwarAdSwitch` + 补那 2 个成员） | **原版脚本一行不改，跑通** | **观测**：`ad_loaded` 一抬 ⇒ `custom_minimum_size == (320, 50)`；`visibility_changed` 一抬 ⇒ `(640, 100)` |

⇒ 结论（**观测**）：`AdContainer.gd` 换不过去**不是**"还缺一整个类"，而是**缺 1 个 signal + 1 个 property**。
这两个成员的名字、类型、语义**全部由原版 `.gd` 自己给出**，不需要再反汇编。

### 39.6 「能直接用」的 40 个到底换来了什么

**换来的**（**观测**，逐文件读原文）：

| 项 | 原版 | 我们现在（`client/src/screens/`） |
|---|---|---|
| 字号公式 | `add_theme_font_size_override("font_size", screen.x / N)`，N 逐控件写死（8/10/15/20/30/40/50/60） | 各屏 `FONT_DIVISOR` + `meta("font_divisor")`，**N 基本对得上**（`main_menu.gd` 就写了 8/30/60） |
| **有没有下限** | **没有**：52 个脚本里 `maxi` / `max(` 出现 **0** 次 | 有：`maxi(10, int(width / font_divisor))`（`screen.gd`），**这是本项目自加的** |
| 触发方式 | 32 个连 `get_tree().root.size_changed`，另有 9 个连 `resized` | 同样是 `size_changed`，**但按屏重算**（`screen.gd` 递归） |
| 最小尺寸 | 逐控件乘固定系数（0.05 / 0.07 / 0.09 / 0.2 / 0.24 / 1.0 …） | 一部分有、一部分是 `GwUI` 里的间距常量 |

**没换来的**（同样是**观测**）：

* **没有任何按钮行为**：40 个文件里没有一处 `connect("pressed", ...)` 之后做业务（只有
  `ShowExtraButtons.gd` / `ChatBox.gd` 两处是切换图标 / 抢焦点，且都在 ❌ 或需要兄弟节点的那一档）。
  按下 `Campaign` 之后干什么，仍然在 Rust 的 `play_screen_control` 里。
* **界面不会"变成原版样子"**：40 个脚本只改**字号 / 最小尺寸 / theme constant**；
  外观来自 `.tscn` + `.tres`（主题/字体）+ 149 个 `.svg`，那些要么没入库（资产），
  要么需要整项目换 `.tscn`（那是另一件事，见 §39.7 第 5 条）。

### 39.7 工作量估计与先后顺序（**推断**，括号里写缺什么证据）

| 批次 | 内容 | 估工 | 缺的证据/前提 |
|---|---|---|---|
| **P0（立即做）** | 给 `GraphwarAdSwitch` 补 `signal ad_loaded` + `var ad_size`；把 `GraphwarRootNode` 做成 autoload（原版就挂在 `/root/GraphwarRootNode`） | **0.5 人日** | 证据已经齐（§39.5.3）；`log()` 也建议一起补（6 个平台桥都要它，**推断** 它是 `print()` 的包装，缺证据：arm64 上那个方法的函数体） |
| **P0（同上）** | `AdContainer.gd` 原样换上去（**观测**：`recovered-src/*.tscn` 里 **12 个场景**各挂 1 个 —— 每个屏都有广告位：main_menu / campaign / lan_lobby / GameSetup / player_screen / replay_lobby / 6 个弹窗） | 含在上面 | 需要那 12 个屏的 `AdContainer` 节点真存在（我们现在只有 `GwUI.ad_slot()` 桩） |
| **P1（半天～1 人日）** | 把 40 个里的 **37** 个纯插入布局脚本挂到现有容器上，删掉 `GwUI` 里那套自造缩放（另 3 个要顺带补结构：`PlayerTabContainer` 要 3 个页签子节点、`ChatBox` 要兄弟 `../ChatLineEdit`、`CampaingLevelsButtons` 要替掉 `campaign.gd` 现造的按钮） | **0.5–1 人日** | 我们的节点**类和名字已经对得上**（`main_menu.gd` 就是 `MarginContainer/VBoxContainer/MarginContainer/Label`，**观测**）；风险是 `maxi(10,…)` 删掉后小窗口字号会变小——**推断** 原版就是会变小 |
| **P2（等装配）** | 5 个 `PlaneContainer` 系的（`ExtraOptionPad` / `ViewFunctionPad` / `ExtraOptionsHBox` / `ShowExtraButtons`） | 等 `PlayScreen` Rust 装配 | 缺 `PlayMainHBox` / `PlaneContainer` / `LeftControls` 这棵树 |
| **不做** | 53 个插件 + 6 个平台桥 | 0 | 原生 `.so` 不在包里（**观测**），桌面端无意义 |
| **另立项** | 整项目换 `.tscn` + `.tres`（31 + 22 个） | 远超本任务 | 要和 Rust 控制器同时换，否则节点路径全变 |

**建议的先后顺序**（一句话版）：

1. **补 `ad_loaded` + `ad_size`**（半天）→ 立刻多换 1 个、并且把 `GraphwarRootNode` 的 autoload 位置定死；
2. **换这批布局脚本**（半天～1 天）→ 纯收益：字号/最小尺寸回归原版，删掉一段自造逻辑；
3. **等 `PlayScreen` 装配完**再换那 4 个棋盘布局脚本；
4. **插件与平台桥不换**，在 `client/` 里保留桩（现状）即可；
5. **不要**在本阶段做"整项目换 `.tscn`"——那是与"控制器迁回 Rust"绑定的大工程。

### 39.8 复现（三分钟）

```text
# 1) 构建带 12 个节点类的扩展（默认 feature 里没有它们）
export CARGO_HOME=<工作区>/.reference/cargo-home CARGO_TARGET_DIR=$CARGO_HOME/target
cargo build --features gdext-bindings --offline
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so

# 2) 新增 .gd 后必须先 import（否则静默不加载，见 §37.6 第 3 条）
export XDG_DATA_HOME=.../.godot-data XDG_CACHE_HOME=.../.godot-cache XDG_CONFIG_HOME=.../.godot-config
godot --headless --path client --import

# 3) 验收（57 条断言，退出码 0）
godot --headless --path client --script res://tools/recovered_view_check.gd

# 4) "哪些文件真的报错"由 stderr 归属（错误行自带脚本路径）：
godot --headless --path client --script res://tools/recovered_view_check.gd 2>err.log
grep -oE 'recovered/[A-Za-z_0-9]+\.gd' err.log | sort -u     # 12 个
```

`err.log` 里被点名的正好 **12 个**（**观测**）：`Ad_holder` / `AdContainer` / `ExtraOptionPad` /
`ExtraOptionsHBox` / `ShowExtraButtons` / `ViewFunctionPad` / `IAP_holder` / `IAP_IOS` /
`android_iap` / `IOS_album_holder` / `Android_mediastore_holder` / `PlayerTabContainer`。
⇒ `52 − 12 = 40` 个"零错误"。§39.3 的 ✅ 表恰好也是 40 行，但**不是同一个集合**：
它在零错误那 40 个里**去掉 `ExtraOptionsVbox.gd`**（它在零错误里，可是空文件、`new()` 不是 Node，
挂不上节点 ⇒ 归 B3）、**加上 `PlayerTabContainer.gd`**（它在那 12 个里，但只是 3 条引擎报错，
功能正常）。39 + 1 = 40，两份清单可以逐条对齐。

### 39.9 未知与诚实清单

1. **`root.log()` 到底是什么**：6 个平台桥 + `GraphwarRootNode` 的 15 个屏切换都在调它。
   现在我们**没有**这个方法（**观测**：`GraphwarRootNode` 的方法表里没有 `log`）。
   **推断** 它是带前缀的 `print()`；**缺** arm64 上那个方法的函数体（地址未定名）。
2. **`PlayerTabContainer.gd` 的 3 条引擎错误是不是原版也有**：我们复现出
   `ERROR: Parameter "child" is null.`（`set_tab_title` 在页签注册前被调）。
   原版同样在 `_ready` 里这么写，**推断** 原版也会打这 3 条；**缺** 原版 APK 的 stderr。
3. **headless 的视口只有 64×64**（**观测**：设 `root.size = (1600,900)`，下一帧被 dummy
   DisplayServer 改回 64×64）⇒ 所有字号断言验的是**公式**，不是 1600×900 下的绝对值。
4. **`ShowExtraButtons.gd` 还缺 2 个 SVG**（`show_extra_buttons.svg` / `hide_extra_buttons.svg`）：
   资产按约定不入库（`client/assets/` 由使用者自己从 PCK 解），所以这个文件即使装配完成也要先有资产。
5. **"零 `SCRIPT ERROR`"不等于"行为正确"**：它只说明 `_ready` 跑到底了。
   40 个里的 34 个只有"字号/最小尺寸"这一条行为，**C 段断言的就是这一条**；
   `MarginContainer.gd` / `ShopButtonsSize.gd` 的完整分支（安全区非零、嵌套容器）**没有覆盖**。
6. **本节的 40/5/60 是"能不能跑"，不是"该不该换"**：`AdContainer.gd` 在 ✅/❌ 之间反复
   （原样 ❌、补 2 个成员后 ✅），计数按**原样**算。若 P0 做完，这个数会变成 **41 / 4 / 60**。

## 40. `FunctionDrawer` 成了真 Godot 节点 —— 棋盘上那 3 个占位子节点换成真类（2026-11：§32 之后唯一的缺口）

**一句话**：`FunctionDrawer` 在 `gdext-bindings` 下成了一个 `Control` 子类——每个 player id 一条
`Line2D` 子节点，`update_function` **只把 `points[已写入数..len]` 逐点 `add_point`**；
`GraphwarPlane` 的 3 个子节点从 `@Control@N` **占位**换成了真的 `@FunctionDrawer@N`。
headless 实测 **132 条断言全过**（退出码 0）。追加判定本身一行没写在本类里——它调的是
`src/function_drawer.rs` 的 `append_window`（§32.3 那条 `0x498d5a` 的 `ja`）。

> 档位同 §34：**逐位** = 与真二进制逐字节/逐位对拍；**观测** = 能指到反汇编地址/指令级读写；
> **推断** = 有依据未证；**未知** = 没解出来。`cargo test` / 本脚本的条数**只是回归保护**，
> 不是复原证据。

### 40.1 本轮动了哪些文件

| 文件 | 增/改 | 行数 | 内容 |
|---|---|---|---|
| `src/_scaffold/function_drawer_class.rs` | **新增** | **532**（类本体代码 216 / 单测 60 / 注释 219 / 空行 37） | `FunctionDrawer : Control`；每 id 一条 `Line2D`；4 个真方法（`update_function` / `remove_function` / `update_transform` / `update_function_fade`）+ 6 个计数 |
| `src/_scaffold/mod.rs` | +5 | — | `#[cfg(feature = "gdext-bindings")] pub mod function_drawer_class;` + 3 行注释 |
| `src/_scaffold/graphwar_plane_class.rs` | 改 | +34/−15 | `Control::new_alloc()` → `FunctionDrawer::new_alloc()`；文件头对照表与契约里"占位 / `@Control@N`"的说法就地改掉 |
| `client/tools/function_drawer_check.gd` | **新增** | **420**（代码 314 / 注释 65 / 空行 41） | headless 验收脚本（132 条断言） |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑 | 1 行 | `src_files` 104→**105**、`src_fns` 2171→**2193**、`src_tree_sha256` 跟着变；**527/527 与每模块行一行没变** |
| `docs/16-client.md` | +本节 | — | — |

`src/function_drawer.rs`（纯逻辑）、`src/lib.rs`、其它 `*_class.rs`、`client/src/**`、`client/*.tscn`
**一行没动**；本类没有第二份追加算术。

### 40.2 验收：132 条 headless 断言全过（**观测**）

```text
ClassDB.class_exists("FunctionDrawer")                     ⇒ true（能 instantiate、is_class("Control")）
第一次喂 10 点 ⇒ 返回 10；Line2D.get_point_count() == 10    ⇒ 10
再喂 12 点（**前 10 个点与第一批全不同**）⇒ 返回 2          ⇒ 点数 12、add_point 次数 12（= 10+2）
   第 0/9 点仍是**第一批**的值、第 10/11 点是第二批 ⇒ 没有重画整条曲线
再喂 5 点（变短）⇒ 返回 0；点数仍 12、add_point 次数仍 12    ⇒ 一个点都没加
GraphwarPlane.build_children() ⇒ 3 个 FunctionDrawer(@FunctionDrawer@7/8/9)  ⇒ 不再是 @Control@N
```

`add_point` 的调用次数用的是本类自己的 `add_point_total()`（**我方**计数，Godot 的
`Line2D::add_point` 没有信号可连）⇒ 它只说明"我们调了几次"；**证明增量的是另外两条**：
① `Line2D.get_point_count()` 从 10 只涨到 12；② `get_point_position(0..9)` 仍是**第一批**喂进去
的点（若整条重画，前 10 个点会变成第二批的值）。脚本里还专门加了一条对照断言
（"第二批前 10 个点确实与第一批不同"），否则这两条会空过。

其余断言的分布（同一份脚本）：

| 组 | 条数 | 关键一条 |
|---|---|---|
| 类注册 / 方法表 / 对照组 | 23 | `FunctionDrawer.get_class() == "FunctionDrawer"`、15 个方法都在 |
| 增量追加（10 → 12 → 5） | 34 | 见上 |
| 多玩家（id 1 / id 2 互不干扰） | 10 | id 2 的颜色按"低字节=R"解出来是**蓝**（`0xff0000` ⇒ `(0,0,1,1)`） |
| `remove_function` + 重建 | 14 | 重建出来的是**新** `Line2D`（instance id 变），点数从 0 重新长 |
| `update_function_fade` | 8 | value 里 `Color` 的 alpha 与 `Line2D.default_color.a` 同时变 0.25，r/g/b 不动 |
| `update_transform` | 12 | 宽度 **0.125**、接点 **2**、`flip=true` ⇒ 缩放 **取负** |
| 边界（空数组 / 超 i32 的 id）+ `FunctionDrawer.new()` | 12 | 空数组**也会建节点**（原版建节点在长度判定之前） |
| `GraphwarPlane` 的 3 个子节点 | 19 | 3 个全是 `FunctionDrawer`，进树后 `ready` 不重建、已喂的点不丢 |

### 40.3 本轮新读出来的证据（**指令级 / 逐位**；其中推断处已逐条标出）

**(a) HashMap 的 value 是 **40 B 三元组** `(Gd<Line2D>, Color, usize)`，不是 §32.3 写的二元组。**
`0x498f13`–`0x498f36` 的插入块（bucket 步长 48 B = 4 B key + 4 B pad + 40 B value）：

```text
0x498f17  mov [bucket+0x08], r11      ; Gd<Line2D> 的指针
0x498f1c  mov [bucket+0x10], r10      ; Gd<Line2D> 的 instance id
0x498f21  movdqa xmm0, [rsp+0x30]     ; 建节点时用 r9d 拼出来的 Color
0x498f27  movdqu [bucket+0x18], xmm0  ; Color（16 B；alpha 在 +0x24）
0x498f2d  mov [bucket+0x28], 0x0      ; usize 已写入数 = 0
```

多出来的 `Color` 就是 `update_function_fade` 要改的那一份，下面 (e) 是它的读者。

**(b) `Line2D::set_width` 的实参是 **0.125**（逐位）。**
`update_transform`（`0x499050`）的两个调用点 `0x49911c` / `0x49921c` 都是
`movss xmm0, [rip-…] # 1baff8`，而 `.rodata 0x1baff8` 的 4 字节是 `00 00 00 3e`：

```text
objdump -s --start-address=0x1baff0 --stop-address=0x1bb000 .reference/steam/2026-08-28/libgraphwarrust.so
 1baff0 63616c6c 4e6f6e65 0000003e 504f5354  callNone...>POST
```

⇒ `0x3e000000` = **0.125f32**。这正是任务书说"宽度取自纯逻辑常量"的那一项——**纯逻辑里没有这个常量**
（`src/function_drawer.rs` 只记了"`set_width`×2"），所以它落在
`src/_scaffold/function_drawer_class.rs::LINE_WIDTH` 里、带着地址，而不是我方挑的数。

**(c) `set_joint_mode` 的实参是 **2**（`LINE_JOINT_ROUND`，观测）。**
`0x499158` / `0x49925a` 的 `mov esi, 0x2`，紧跟 `call *0x9bbfa8`。

**(d) `update_transform` 的 `flip` 分支：`set_scale(两个分量都取负)`（逐位）。**
`0x499080` 载入掩码 `0x19e880`（16 字节全是 `00 00 00 80` = **-0.0**），`0x49908e` 用 `pxor` 把
`xmm2`（那个 `Vector2`）的符号位翻过来；`esi != 0` 的分支用取负后的值，`esi == 0` 的分支用原值
（`0x499235`）。⇒ 签名按被调者的用法读作 `update_transform(x: f32, y: f32, scale: Vector2, flip: bool)`。

**(e) `update_function_fade` 改的是 value 里那份 `Color` 的 alpha。**
`0x499377` 的 `movss [bucket+0x24], xmm0`（`cvtsd2ss` 之后）⇒ 正好是 value 里 `Color` 的第 4 个 f32；
`0x499391` 把整份 `Color` 读回来、`0x4993a3` 调 `set_default_color`（槽 `0x9bbf90`）。

**(f) 建节点时的 `z_index` 来自 `[self+0x40]`，**不是常量**（观测）。**
`0x498c93` 的 `mov r12, rdi` ⇒ `r12 = self`；`0x498dee` 的 `mov r14d, [r12+0x40]` → `0x498e49` 的
`mov esi, r14d` → `call *0x9bb028`（`set_z_index`）。⇒ 这个字段就是 2024 符号表里有、2.0.60 里
**被内联掉的 `FunctionDrawer::set_z_index`** 的宿主（§32.1 那条推断因此更站得住）。
**字段初值未知** ⇒ 本类不设 z_index（`Line2D` 保持默认 0），见 §40.5。

**(g) 布局更正（不改旧节，按 §37.3 的做法记在这里）：纯逻辑说 map 在 `self+0x20`，本轮按指令读到
的是 `self+0x00`。**
`0x498cb9` / `0x498cbd` 的 `mov r14,[r12]` / `mov rax,[r12+8]` 是 hashbrown 的 **ctrl 指针 /
bucket_mask**（随后 `[r14+rdx]` 的 `pcmpeqb` 组扫描；`[r12+0x10]` 在插入时递减 = `growth_left`、
`[r12+0x18]` 递增 = `items`）；`0x498c9e` 的 `lea r15,[rdi+0x20]` 交给 `0x47dec0` 的是 **hash state**
（那个函数从 `[rdi]` 读 16 字节、再 SipHash 一个 4 字节 key）。⇒ `self+0x00` = `RawTable`、
`self+0x20` = `RandomState`、`self+0x40` = `z_index`。
偏移本身是**观测**（指令级）；`0x47dec0` 的符号名**未知**（形状像 `hash_one`，所以"它是 hash state"
是**推断**）。`src/function_drawer.rs` 里那句 `self+0x20` 与
`src/_scaffold/function_drawer_class.rs::FunctionDrawer::lines` 的文档注释已按本节改正。

**(h) 建节点时的颜色字节序是"低字节 = R"（观测）。**
`0x498d74`–`0x498da1`：`movzx ecx, bl`（低字节）→ Color 车道 0、`movzx eax, bh`（次字节）→ 车道 1、
`shr 0x10` + `movzx`（第三字节）→ 车道 2，再 `divps` 除以 `255.0`（`0x19c7c0`），车道 3 取常量槽
`0x19cf70` 的 `1.0`。⇒ `0xff0000` 解出来是**蓝**（r=0, g=0, b=1）——验收脚本与 Rust 单测都钉了这一条。

### 40.4 两处**按证据**与任务书不同（改了什么、为什么）

**(a) "颜色/宽度取自 `src/function_drawer.rs` 里已有常量" —— 这个前提不成立。**
纯逻辑模块里**没有**颜色常量、也**没有**宽度常量（它的常量只有 `POINT_STRIDE` / `POINT_X_OFFSET` /
`POINT_Y_OFFSET` / `ADD_POINT_INDEX` / `ADD_POINT_SLOT` / `ADD_POINT_CALL_SITE` /
`CHILDREN_PER_PLANE` 与地址表）。按证据：
* **颜色在原版里是入参**（`update_function` 的 `r9d`，`GraphwarPlane::draw` 用
  `get_team_overview` 的队色填它）⇒ 本类把它做成 `update_function(player_id, points, color)` 的
  第三个参数，**只在建节点时用一次**，不给默认值（默认值就是发明）；
* **宽度是 `update_transform` 里的常量** ⇒ 从 `.rodata` 逐位读出 **0.125**（见 §40.3b），
  写在 `LINE_WIDTH` 里带地址。

**(b) `new_len` 不再是独立入参。**
原版是 `r8` 一个单独长度，且 `new_len > points.len()` 会走切片越界 panic
（`function_drawer.rs:45:38`，槽 `0x95a270`）。本类取 `new_len = points.len()` ⇒ 那条 panic
分支**按构造不可达**（不变量交给类型）。**不是**删证据：`append_window` 仍是唯一的判定。

### 40.5 还没做 / 未知（诚实清单）

* **棋盘上还是画不出曲线**：3 个子节点是真的 `FunctionDrawer` 了，但 `GraphwarPlane::draw` 里
  那个 `0x456df0`（`graphwar_function_manager::get_active_functions_on_tick`）**没有接**——
  没有东西喂函数点。本类只是"能喂就会画"。
* **`z_index` 的初值未知**（§40.3f）：本类不设。缺的证据是 `self+0x60` 的写入点（`init` 里）。
* **`FunctionDrawer::draw`（arm64 `0x3911b4`）x86 侧仍未定位** ⇒ 本类**不实现 `_draw`**
  （§32.3 的有界否定照旧成立）。
* **`update_transform` 三个入参的含义未知**：`x`/`y`/`scale` 是按被调者 `set_position` / `set_scale`
  的用法起的名字，真正传什么由 `GraphwarPlane::draw` 决定，本切片没接。
* **3 个 `FunctionDrawer` 各管什么仍是未知**（§32.7 第 2 条没有被本轮推翻，也没有被加强）。
* **`add_point_total()` 是我方计数**，不是引擎侧钩子；"增量"的硬证据是 `get_point_count()` 与
  `get_point_position(0..9)` 那几条，脚本里另有对照断言防止空过。
* **过期登记（不改旧节，按 §37.3 的做法记在这里）**：§37.8 那条"`FunctionDrawer` / `ObstacleDrawer`
  类还不存在，3 个子节点是 `Control` 占位"对 `FunctionDrawer` 已经过期——本类存在了；
  `ObstacleDrawer` 仍不存在。§32.3 那句 `HashMap<i32, (Gd<Line2D>, usize)>` 应读作 §40.3a 的三元组。

### 40.6 复现（三分钟）

```text
# 1) 打开 feature 构建
export CARGO_HOME=<工作区>/.cargo-home CARGO_TARGET_DIR=<工作区>/target
cargo build --features gdext-bindings

# 2) 覆盖客户端 .so（不覆盖就还在跑旧内核）
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so

# 3) 必须先 import（否则扩展静默不加载，脚本连类都认不出来）
export XDG_DATA_HOME=$PWD/.godot-data XDG_CACHE_HOME=$PWD/.godot-cache XDG_CONFIG_HOME=$PWD/.godot-config
godot --headless --path client --import

# 4) 验收（132 条断言，退出码 0）
godot --headless --path client --script res://tools/function_drawer_check.gd

# 5) 回归保护（本条分支的实测数，§37.7 那组 488/1530 是更早提交的快照）
cargo test --offline                            # lib 457 / 总计 1499
cargo test --offline --features gdext-bindings  # lib 522 / 总计 1564（基线 518/1560 + 本批 4 条单测）
python3 tools/coverage_matrix.py --check        # OK（本次重跑只动了 src_files/src_fns/src_tree_sha256）
```

## 41. 容器里从 **3 个到 22 个**：`GraphwarGameClient::new` 的注册序**逐条定死**（2026-11）

> 本节做的是 `docs/02` §22.4 留下的那条尾巴：「22 条 `add_module` 的调用序两侧逐位相同，
> 但**哪一条对应哪个型**没做跨架构对齐」。§38 只装了 3 个，而且顺序是**我方挑的**。
> 本节把 22 条的**型**与**序**一起钉到指令上，然后把 22 个全装进容器。
>
> 一句话：**22 条全部定死（档位 `观测`；顺序 `逐位`）**，
> 22 个全部装配进去（**17 个是我方复原类型 + 5 个是零行为空占位**）。

### 41.1 四问四答

| 问题 | 结论 | 档位 |
|---|---|---|
| 22 条各是哪个型？ | **22/22 全部有名字**：每条调用点前一条 `bl` 就是 `<Type>::new`（arm64 `.symtab` 原文，未 strip） | **观测** |
| 顺序对不对？ | 22 条的 `size_of::<RefCell<M>>` 序列在两架构上**逐字相同**（`80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80`） | **逐位** |
| 有没有漏/多？ | 全 `.text` 扫下来进 25 个 `add_module` 单态化的调用点**恰好 44 条** = 客户端 22 + 服务端线程 20 + `GraphwarBackend::start_*` 1 + 1；并集 = 25 | **观测** |
| 有没有重复型？ | 22 条**没有重复型**；客户端不注册的正好是 `GraphwarBanList` / `GraphwarServerConnectionHandler` / `GraphwarGameRecorder`（服务端与 backend 才装） | **观测** |

⚠️ 与 §38.7 的关系：那里写「剩下 19 个 manager 一个都没装」——**本节已过期它**，
改成「22 个全装，其中 5 个是空占位」。旧句不删，按 `AGENTS.md` §0.6 就地标明。

### 41.2 22 条注册序（逐条证据）

`size` = `size_of::<M>()`（= `dyn Any` vtable 的 size 字 − 8，`docs/02` §22.3）；
`arm64 new` = 那个 `<Type>::new` 的地址；`arm64 vt` = `add_module` 里 `adrp/add` 拼出来的
vtable 地址；`arm64 add` / `x86 add` = 该型的 `add_module` 单态化。

| # | 原版类型（arm64 `.symtab`） | `size` | arm64 `new` | arm64 vtable | arm64 `add` | x86 `add` | 我方装配的类型 | 档位 |
|---|---|---|---|---|---|---|---|---|
| 1 | `GraphwarTickHandler` | 72 | `0x40b528` | `0x858b28` | `0x49e870` | `0x469810` | ——（空占位 `TickHandlerSlot`） | 型 `观测` |
| 2 | `GraphwarClientConnectionHandler` | 112 | `0x48b048` | `0x858d68` | `0x49f758` | `0x469950` | ——（空占位） | 型 `观测` |
| 3 | `GraphwarLocalPlayerManager` | 64 | 内联（`0x409eac` `alloc(0x58,8)`） | `0x858cc8` | `0x49f334` | `0x4694f0` | `graphwar_local_player_manager::GraphwarLocalPlayerManager` | 型 `观测` |
| 4 | `GraphwarPlayerManager` | 72 | `0x49d170` | `0x858ca8` | `0x49f260` | `0x469f90` | `graphwar_player_manager::GraphwarPlayerManager` | 型 `观测` |
| 5 | `GraphwarSoldierManager` | 72 | `0x49d590` | `0x858c88` | `0x49f18c` | `0x46a170` | `graphwar_soldier_manager::SoldierTable` | 型 `观测` |
| 6 | `GraphwarPlanePosManager` | 24 | `0x3b89a0` | `0x858c48` | `0x49efe4` | `0x46a0d0` | ——（空占位） | 型 `观测` |
| 7 | `GraphwarGameStateManager` | 296 | `0x4ade6c` | `0x858c08` | `0x49ee3c` | `0x46a210` | `game::Match` | 型 `观测` |
| 8 | `GraphwarFunctionManager` | 32 | 内联（`Rc::new_cyclic_in` `0x40a158`） | `0x858b68` | `0x49ea18` | `0x469db0` | ——（空占位） | 型 `观测` |
| 9 | `GraphwarTargetManager` | 72 | `0x3dae34` | `0x858ce8` | `0x49f408` | `0x46a350` | `graphwar_target_manager::GraphwarTargetManager` | 型 `观测` |
| 10 | `GraphwarTeamManager` | 32 | `0x49960c` | `0x858d08` | `0x49f4dc` | `0x469770` | `graphwar_team_manager::TeamTable` | 型 `观测` |
| 11 | `GraphwarLifeManager` | 72 | `0x4977b8` | `0x858b88` | `0x49eaec` | `0x469b30` | `graphwar_life_manager::LifeState` | 型 `观测` |
| 12 | `GraphwarObstacleManager` | 80 | `0x426300` | `0x858d88` | `0x49f82c` | `0x46a3f0` | ——（空占位） | 型 `观测` |
| 13 | `GraphwarTurnManager` | 32 | `0x49adf8` | `0x858da8` | `0x49f900` | `0x46a030` | `graphwar_turn_manager::TurnManager` | 型 `观测` |
| 14 | `GraphwarEffectManager` | 72 | `0x40bc0c` | `0x858c68` | `0x49f0b8` | `0x469630` | `graphwar_effect_manager::GraphwarEffectManager` | 型 `观测` |
| 15 | `GraphwarModeManager` | 32 | `0x498090` | `0x858aa8` | `0x49e520` | `0x469a90` | `graphwar_mode_manager::GraphwarModeManager` | 型 `观测` |
| 16 | `GraphwarGraphicsManager` | 168 | `0x49e394` | `0x858b48` | `0x49e944` | `0x4698b0` | `graphwar_graphics_manager::GraphwarGraphicsManager` | 型 `观测` |
| 17 | `GraphwarEntityEffectManager` | 72 | `0x3e9f40` | `0x858ba8` | `0x49ebc0` | `0x469d10` | `graphwar_entity_effect_manager::GraphwarEntityEffectManager` | 型 `观测` |
| 18 | `GraphwarComputerPlayerManager` | 72 | `0x4b02a4` | `0x858ac8` | `0x49e5f4` | `0x469e50` | `graphwar_computer_player_manager::ComputerPlayers` | 型 `观测` |
| 19 | `FunctionHistoryRecorder` | 48 | `0x49d9a0` | `0x858be8` | `0x49ed68` | `0x469bd0` | `function_history_recorder::History` | 型 `观测` |
| 20 | `GraphwarNameManager` | 72 | `0x40af68` | `0x858bc8` | `0x49ec94` | `0x46a2b0` | `graphwar_name_manager::GraphwarNameManager` | 型 `观测` |
| 21 | `GraphwarColorManager` | 120 | `0x49cbe8` | `0x858ae8` | `0x49e6c8` | `0x469590` | `graphwar_color_manager::GraphwarColorManager` | 型 `观测` |
| 22 | `GraphwarRankManager` | 72 | `0x498d2c` | `0x858c28` | `0x49ef10` | `0x469ef0` | `graphwar_rank_manager::GraphwarRankManager` | 型 `观测` |

**三条互证**（每一条都能单独复算，见 §41.3）：

1. **调用点的 `bl <Type>::new`**：arm64 未 strip，符号名直接给出型（20 条如此；
   3 号与 8 号的 `new` 被内联/放进 `Rc::new_cyclic` 闭包，见下）；
2. **`add_module` 里的 vtable 第 0 字**：`.data.rel.ro` 的 `R_AARCH64_RELATIVE` addend
   → `drop_in_place<RefCell<module::Type>>` 的符号名；第 1 字 = `size_of::<RefCell<M>>()`
   （= 上表 `size` + 8）；
3. **两架构的尺寸序列**：x86 是 stripped（没名字），但 vtable 的 size 字是**数据字节**，
   22 个读出来与 arm64 逐个相等 ⇒ 位置不会错。

**LLVM 合并 drop glue 的坑（`docs/02` §22.2 预告过，这里实锤）**：4 号 `GraphwarPlayerManager`
与 5 号 `GraphwarSoldierManager` 的 vtable 第 0 字**都指向**
`drop_in_place<RefCell<GraphwarRankManager>>`（与 22 号同一个函数）。
所以**drop glue 名不能单独定名**——必须用调用点的 `<Type>::new` 复核。
反过来，3 号与 8 号的 `new` 不可见（3 号在调用点内联：`0x409eac` 处
`alloc(0x58, 8)`，`0x58 − 0x18 = 64` = 它的 `size`；8 号走 `Rc::new_cyclic_in`），
这两条就**只能靠 drop glue + size**：两者的 drop glue 名唯一，尺寸也唯一。

### 41.3 复算（三条命令，都不依赖本仓库的脚本）

```text
# (1) 22 条「构造函数 → add_module」对：arm64 未 strip，名字直接给
llvm-objdump -d --no-show-raw-insn --demangle \
  --start-address=0x409c70 --stop-address=0x40a9bc \
  <arm64 2.0.60>/libgraphwarrust.so | grep -E "bl\s+0x" | grep -E "add_module|::new"
#   → 22 条 add_module；其中 20 条的前一条正是 `::new`，1 条前一条是 `Rc::new_cyclic_in`
#     （8 号），1 条前面什么都没有（3 号，构造被内联进调用点）

# (2) 每条 add_module 的 vtable（第 0 字 = drop glue 名，第 1 字 = size_of::<RefCell<M>>）
llvm-objdump -d --no-show-raw-insn --start-address=0x49e520 --stop-address=0x49f9d4 \
  <arm64 so> | grep -E "adrp|add .*x3"
readelf -rW <arm64 so> | grep <vtable 地址>      # → drop_in_place<RefCell<..::Type>>

# (3) x86 侧（stripped）：22 条调用序 + vtable size 字，与 arm64 逐字比对
#     调用点 = 0x4694f0 + k*160（k = 0..24）里的 22 个；每条里的 lea rip+disp 给 vtable
#     → size 字读出 [80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80]
```

**这也回答了「要不要用 `tools/sym_match.py` 的尺寸比闸 0.61–1.19」**：
**不需要**。那个闸是给**没有名字**的单态化做候选筛选用的（`docs/02` §18 / [`157`](archive/157-name-matching.md) §36）；
这里 arm64 有名字、且两架构的尺寸**完全相等**（不是比值），比闸强一档。

**全 `.text` 的完整性扫**（防"22 条只是我以为的 22 条"）：把 `.text` 一次性反汇编，
统计所有 `call` 进那 25 个 `add_module` 地址的调用点 ⇒ **44 条**，
按地址聚成两簇：`0x45035d..0x45143f` 共 20 条（服务端线程，含 `BanList` / `ServerConnectionHandler`）、
`0x515658..0x517ee6` 共 24 条（其中 2 条是 `GraphwarBackend::start_*` 各注册一次
`GraphwarGameRecorder`，其余 22 条就是客户端）。22 + 20 − 18（交集）+ 1 = 25，与 §22.4 一致。

### 41.4 落码：22 个槽 = 17 个真类型 + 5 个空占位

`src/_scaffold/root_wiring.rs` 里：

* `Wired`（22 个变体，**顺序 = 上表**）+ `SLOTS: [Slot; 22]`（逐条台账：
  原名 / 模块名 / `size` / arm64 `new` / 我方类型 / 档位）；
* `RootWiring::assemble_demo()` 按上表顺序 22 次
  `container.add_module(Rc::new(RefCell::new(<M>::new(…))))`；
* 判据从"数个数"升级成两档：
  `has()`（`HashMap::contains_key(&TypeId::of::<M>())`）与
  `retrievable()`（真走 `get_module::<M>()`：`hash_one` → 探测 → `Any::type_id` →
  `Rc::downcast`，`docs/02` §22.5 的那条路径）。

**5 个空占位**（`SlotKind::Stub`，`module_slot_status()` 如实回 `"stub"`，**不是** `"assembled"`）：

> ⚠️ **§47 起作废这一段**：档位现在是四档，这 5 个槽的实际档位是
> **`wired` / `layout` / `stub` / `layout` / `wired`**（`TickHandler` / `ClientConnectionHandler` /
> `PlanePosManager` / `FunctionManager` / `ObstacleManager`），理由逐条见 §47.2。
> `SlotKind::Stub` 仍在（那是"容器类型来源"的 5 个），但它**不是档位**。
`TickHandler` / `ClientConnectionHandler` / `PlanePosManager` / `FunctionManager` / `ObstacleManager`。
理由逐个可查：`src/graphwar_tick_handler.rs` 只有 `tick_at` 一个自由函数；
`graphwar_client_connection_handler.rs` 只有 `HandlerField` 偏移表；
`graphwar_plane_pos_manager` / `graphwar_function_manager` / `graphwar_obstacle_manager`
**连文件都没有**（逻辑分别散在 `src/plane.rs` / `src/game.rs` 的自由函数里）。
按 `AGENTS.md` §0 第 3 条，**不把别的模块的类型冒充成它们**
（例如 `SoldierFunctions` 属 `graphwar_function_evolutionator`，不属 `function_manager`）。

**"装进去"不等于"能跑"**：22 个里的 17 个是**空表/默认值**，本轮没接任何事件订阅，
也没驱动任何 manager。`archive/157-name-matching.md` §34 的 `WeakCaller`（各 manager 的弱自句柄）一条都没接。

### 41.5 验收（`client/tools/assemble_check.gd`：86 → **183** 条）

```text
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/assemble_check.gd   # 183 passed, 0 failed
```

脚本总数 **86 → 183（净 +97）**。断言组现在是：

| 断言组 | 现在 | 原来 | 判据 |
|---|---|---|---|
| 6 个新观测口存在 | 6 | 0 | `container_module_live` / `container_live_count` / `container_real_manager_count` / `container_stub_manager_count` / `manager_slot_size` / `manager_impl_type` |
| 容器总数与分档 | 6 | 3 | `container_module_count()==22`、`wired_manager_count()==22`、`container_live_count()==22`、`assembled_manager_total()==22`、真类型 17、空占位 5 |
| **逐槽 4 条 × 22** | 88 | 6 | 键在（`contains`）/ **取回**（`get_module` downcast）/ 槽位状态（`assembled` \| `stub`）/ `impl_type` 与档位一致 |
| 注册序 + 尺寸序列 | 3 | 1 | `container_module_names()` == 22 个名字（原版序）；`manager_slot_size()` 22 个 == §41.2 的 `size` 列；胡编名字 ⇒ `-1` |
| 客户端不注册的 3 型 | 6 | 2 | 每个：`contains == false` + `module_slot_status == "placeholder"` |

净增 = (6−0) + (6−3) + (88−6) + (3−1) + (6−2) = **97**。
既有断言**一条没删**：3 条 `== 3` 只是随范围改成 `== 22`，3 型 × 2 条逐槽断言扩成 22 型 × 4 条。

⚠️ 按 `AGENTS.md` §0.2：**这 183 条是回归保护，不是复原证据**。本节的证据是 §41.3 那三条命令。

### 41.6 仍是推断 / 未知（诚实清单）

| 项 | 档位 | 缺什么 |
|---|---|---|
| 17 个 manager 的**行为** | 未做 | 本轮只"构造 + 注册"（任务书 §4）；空表不会自己动 |
| 5 个空占位的**类型本身** | 未知 → ⚠️ **§47 已改** | §47 起的现状：3 个已可构造（两个 = `156` §46 的原版布局 + 我方表，一个 = `graphwar_tick_handler.rs` 的 `GraphwarTickHandler`），`ClientConnectionHandler` 有**全偏移表**（§47.2），只剩 `PlanePosManager` 仍未知 |
| 各 `new` 的**实参**来自哪 | 部分 `未知` | 例如 `GraphwarGameStateManager::new` 的 4 个实参在 `0x4ade6c` 里，本轮没有逐参数解；我方用演示数据 |
| `GameStateManager` 内部是否**也持** `TurnManager` | 未知 | 与 §38 同一条；容器里是两个独立实例 |
| 21 号之前那 3 条 `subscribe_to_event` | 观测到调用 | `0x409f24/0x409f70/0x409fbc` 三次订阅发生在 3 号 `add_module` 之前；订阅的是谁、订阅了什么事件**未解** |
| `size` 与**我方类型**尺寸的关系 | 必然不等 | 例：`Match` 远大于 296；结构没有按字节复原，本轮**不**做尺寸对拍 |
| 22 条里第 3 号、第 8 号的 `new` | 内联 | 只能靠 vtable 的 drop glue 与 size 定名（两者都唯一）；**没有**独立的构造函数名 |

### 41.7 复现 + 回归条数（本节实测）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target
export GODOT=<ws>/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so   # 不覆盖就还在跑旧内核
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/assemble_check.gd # 183 passed, 0 failed
```

| 命令 | 结果 |
|---|---|
| `cargo test --offline` | lib **457** / 总计 **1512**（当轮；现行 1520），全绿（与 §38 的 1512 **一位不差**） |
| `cargo test --offline --features gdext-bindings` | lib **529** / 总计 **1584**，全绿 |
| `python3 tools/coverage_matrix.py --check` | **OK**（改了 `src/`，两个生成物一起提交） |
| `assemble_check.gd` | **183 passed / 0 failed**（§38 的 86 条 → 183） |

⚠️ 本节**没有**改任何既有断言：`assemble_check.gd` 原有的 86 条全部保留
（只有 `== 3` 那几处随范围改成 `== WIRED.size()`，断言的**意图**不变）。

## 42. 逐轮"接线 / 接节点"记录（第 42–51 节）—— 已整体搬入 archive，这里只留索引

> 2026-11-08 搬迁，**内容未改、节号不变**：原第 42–51 节（10 节 / 2,139 行 / 搬迁前第 7719–9857 行）
> 现在在 [`archive/156-client-rounds.md`](archive/156-client-rounds.md)（第 1–41 节留在本文件）。

| 节（在 [`156`](archive/156-client-rounds.md) 里） | 那一轮把什么接上了 |
|---|---|
| `156` §42–§44 | 曲线真的画出来（喂点的是 `GraphwarPlane::draw`，不是 `0x456df0` 那个取值器）／5314 点真实弹道进 `Line2D`／5 个 manager 从"有键"到"能交互" |
| `156` §45–§47 | `ObstacleDrawer` 成真节点类／两个"字段一个都没解"的管理器（`FunctionManager` 32 B、`ObstacleManager` 80 B）／档位词表四档 `wired`/`layout`/`assembled`/`stub` |
| `156` §48–§49 | 播放屏 3 个"可解"缺口（tick 算式 / `update_transform` 三实参 / 两张颜色表）／6 个真 GDExtension 节点挂进播放屏 |
| `156` §50–§51 | 第二批 6 个 manager 接到 `wired`／`EntityDrawer::draw` 补上（准备圈 3 段弧 + 3 个外凸箭头；**屏幕上看不见的仍是触发**） |

**数字结论留在主文档**（其余全是过程与逐例表）：自检条数只看文首「条数口径」横幅
（现行 **1585 / 1669 / 709**）；`709` 那条（+15）出自 `156` §49.7，`assemble_check.gd` 203→213（§50）、
`entity_drawer_check.gd` 72→118（§51）都是**当轮读数**；逐例表见 [`156`](archive/156-client-rounds.md)。

## 43. 把原版视图脚本真正换进 `client/`：换 24 个 / 跳 15 个（2026-11，任务「gdswap」）

> **本篇解决什么问题**：`docs/16` §39 只回答了"这些原版 `.gd` **能不能**跑"，本篇回答
> "**换不换得进去**"，并且已经换完、跑过全量验收。
> 换进去的是**原版脚本的逐字节副本**（`client/src/views/*.gd` ← `recovered-src/*.gd`，`cmp` 逐个相同），
> 挂载点是 `client/src/ui/gw_views.gd`，被换掉的**仿制品**是各屏里那套自造的字号/尺寸算式
> （`GwScreen._apply_size_recursive()` 的 `maxi(10, 宽/N)` 与各屏自己的 `apply_font_scale()` 尾巴）。

### 43.1 先复现那份"40 个可直接换"的清单：**口径对不上**（就地更正）

三条**观测**，都能用一条命令复现：

1. **"40 个"是行数，不是文件数。** §39.3 的表有 **40 行**，但只有 **39 个不同文件名**
   —— `ViewFunctionsLabel.gd` 在两处出现（表里第 21 行与第 40 行，两行内容相同）。
   `sed -n '/^### 39\.3/,/^### 39\.4/p' docs/16-client.md | grep -oP '^\| `\K[A-Za-z0-9_]+\.gd' | sort -u | wc -l` → **39**。
   所以 §39.3 的"40 个 / 820 行"应按 **39 个文件**读（那份 820 行里 `ViewFunctionsLabel.gd` 的 25 行被数了两次）。
2. **§39.3 的判据和本任务的判据不是同一件事。** §39.3 说的是"**这个原版脚本单独挂进 headless 树能不能跑、
   有没有可观测副作用**"（`client/tools/recovered_view_check.gd` 的 B/C 段）；本任务的判据是
   "**`client/` 里有没有同名仿制品、接口对不对得上**"。
   按后者复现（`find client -name <那 39 个文件名>`，排除 `client/tools/recovered/` 这份试验副本）：
   **只有 1 个命中** —— `client/src/screens/endgame_pop_up.gd`。
   而它**不是**那个脚本的仿制品：原版 `endgame_pop_up.gd` 是 9 行、`_ready` 空的 `Control` 视图脚本；
   我们这个是 205 行的 `EndGamePopUp` 控制器。**同名，不同角色。**
3. 由此得到的**真接缝**：不是"同名文件"，而是"**同名同类型的节点**"。我们这半边本来就不是按原版文件名
   组织的（界面是 `client/src/screens/*.gd` 里照 `.tscn` 逐节点搭出来的），而各屏的注释里**早就写好了**
   要挂哪个原版脚本（`main_menu.gd` 的节点表上就标着"← 挂 TitleSize.gd"）。
   ⇒ 本节按"**原版 `.tscn` 的节点路径 → 我们树里的同名同类型节点**"执行，判据三条：
   ① 能从原版 `.tscn` 里读出该脚本挂在**哪个节点**（路径 + 类型）；
   ② 我们树里有**同名同类型**的节点；
   ③ 挂上之后 `client/tools/*.gd` 全量 + `selftest` 一条不退。
   原版侧的对应关系这样取（**观测**，可复跑）：解析 `recovered-src/*.tscn` 的
   `[ext_resource type="Script" …]` + 每个 `[node]` 的 `script = ExtResource(…)`，按 `parent=` 累路径。

### 43.2 换了哪些：**24 个文件 / 79 个运行实例**

`client/src/views/` 里 24 个 `.gd` 全部与 `recovered-src/` **逐字节相同**
（`for f in client/src/views/*.gd; do cmp "$f" "recovered-src/$(basename $f)"; done` ⇒ 24 个全过），
运行时实例数由一次 headless 遍历数出来（**观测**：实例化 `scenes/main.tscn`、等 6 帧、
对每个 `GwViews.owns(node)` 的节点按脚本名计数）：

| 原版脚本 | 实例数 | 原版 `.tscn` 里挂在哪个节点 | 我们挂在哪儿 |
|---|---:|---|---|
| `MarginContainer.gd` | 7 | 8 个界面的**根** `MarginContainer` | `GwUI.frame()`（main_menu 自己挂） |
| `ExitButtonContainer.gd` | 14 | 14 个场景的 `ExitButtonContainer` | `GwUI.exit_pair()`（与 §39.3 "场景里用了 14 次"吻合） |
| `LanLobbyTitle.gd` | 11 | 标题/队名/开关外层 `MarginContainer` | `GwScreen.build_header()`、game_setup 的 3 个角标 + 2 个队名、lan_lobby 的 Local/Global、player_screen 的 NAME |
| `LanLobbyFontResize.gd` | 4 | 表头四列 / 房间行四列 | lan_lobby 的 `_header_cell()` 与 `_room_entry()` |
| `IpPopUpMargin.gd` | 18 | 弹窗里的文案行/按钮壳（margin 10 + 字号 宽/40） | 五个弹窗的 `_ip_margin()`、player_screen 的输入框外层、join_level 的说明与两键 |
| `MarginContainerPopUpBack.gd` | 6 | 6 个弹窗的安全区层 | confirm_exit / connect_popups / endgame / join_level 的 overlay（add_bot 那条见 §43.3） |
| `MainMenuButtonResize.gd` | 2 | 主菜单两列 `VBoxContainer` | main_menu 左右两列 |
| `TitleSize.gd` | 1 | 主菜单标题外层 | main_menu 标题外层（字号 宽/8、子节点最小宽 = 整屏宽） |
| `VersionLabel.gd` | 1 | 主菜单版本号外层 | main_menu 版本号外层（宽/60） |
| `FireContainer.gd` | 1 | play_screen 的 `FireContainer` | play_screen 的同名节点（子节点最小宽 = 宽×0.07） |
| `TimerContainer.gd` | 1 | play_screen 的 `TimerContainer` | 同上（字号 宽/30） |
| `FxContainer.gd` | 1 | play_screen 的 `FxContainer` | 同上（字号 宽/60） |
| `OffsetContainer.gd` | 1 | play_screen 的 `OffsetContainer` | 同上（最小宽 宽×0.09、字号 宽/60） |
| `RoomName.gd` | 1 | GameSetup 的 `RoomName` HBox | game_setup 的 `RoomName`（字号 宽/30） |
| `LobbyButtonContainer.gd` | 1 | lan_lobby 底栏 `HBoxContainer` | lan_lobby 底栏（每个子节点宽 = 屏宽×0.2、字号 宽/30） |
| `PlayerTabContainer.gd` | 1 | player_screen 的 `TabContainer` | 同名 `TabContainer`（三个页签标题 + 字号 安全区宽/30） |
| `PlayerNameLineEdit.gd` | 1 | `PlayerNameLineEdit` | 同名 `LineEdit`（原版就是空壳脚本） |
| `ShowcaseMarginContainer.gd` | 1 | 展示块外层 | 同名节点（四边 margin 5） |
| `UnlockButtonSize.gd` | 1 | `SkinBlock/…/HBoxContainer` | Unlock 那一行（字号 宽/30） |
| `ChatContainer.gd` | 1 | chat_pop_up 的 `ChatContainer2` | 同名 `VBoxContainer`（字号 宽/50） |
| `ChatBox.gd` | 1 | chat_pop_up 的 `ChatBox` | 同名 `RichTextLabel`（点一下把焦点给 `../ChatLineEdit`） |
| `HBoxVictoryIcon.gd` | 1 | endgame 的胜利者图标行 | 同名 `HBoxContainer`（separation = −宽/10） |
| `LevelTitleLabel.gd` | 1 | join_level 的 `LevelTitleLabel` | 同名 `Label`（字号 宽/30） |
| `LevelDescriptionScrollContainer.gd` | 1 | join_level 的说明 `ScrollContainer` | 同名节点（子节点字号 宽/40） |
| **合计** | **79** | | |

**怎么证明它真在跑**（不是只 `load()` 成功）：headless 视口恒为 **64×64**，所以原版算式给出的就是
`int(64/N)`。实例化主场景后逐节点读回来（**观测**，本轮探针，已删除，命令形状见下）：

```text
TitleSize        → Label      font_size = 8   （64/8，我们的旧实现是 maxi(10,8)=10）
MainMenuButtonResize → 4 个按钮 font_size = 2 （64/30，旧的 10）
VersionLabel     → Label      font_size = 1   （64/60）
LobbyButtonContainer → 4 个子节点 custom_minimum_size = 12.80（64×0.2）
LanLobbyFontResize   → font_size = 1（64/40）；LanLobbyTitle → 2（64/30）
FireContainer    → 子节点 min = (4.48, …)（64×0.07）；OffsetContainer → min 5.76（64×0.09）、字号 1（64/60）
IpPopUpMargin    → 字号 1（64/40）；ChatContainer → 字号 1（64/50）
```

⇒ **24 个文件里 24 个都有可观测的、与算式逐值吻合的效果**；没有一个是"挂上去等于没挂"。

### 43.3 跳了哪些：15 个（逐个理由）

| 原版脚本 | 为什么跳 | 档位 |
|---|---|---|
| `CampaingLevelsButtons.gd` | 它运行时 `GraphwarButton.new()`（**扩展类**）造 21 个按钮；我们的 21 个关卡按钮是 `GwButton`（负责把命令送进 `App`）。`selftest` 断言"Campaign 生成 21 个关卡按钮"（`child is GwButton`）与每个 `level_N` 的 `text`/`input_text` ⇒ 换上去类就变了、命令不再派发、断言全崩 | **观测**（读原版源码 + 读断言） |
| `ShopButtonsSize.gd` | `selftest` 断言格子边长 = `max(32, (安全区宽/2−50)/3)`（**32 这个下限是我们自加的**）；原版没有下限，headless 64 宽下算出来是 **−6** ⇒ 15 条断言会失败 | **观测**（原版无 `max`，`docs/16` §39.6 已记） |
| `GameSetupPlayerEntry.gd` | `extends MarginContainer`，原版是 `team1_entry.tscn` 的**根**；我们的玩家行是 `GwUI.hbox()` 现搭的 `HBoxContainer` ⇒ **类型不符**，`set_script` 直接被引擎拒绝 | **观测**（引擎报 `Script inherits from native type 'MarginContainer', so it can't be assigned to an object of type 'HBoxContainer'`） |
| `SoldierIconMarginContainer.gd` | 原版挂在 team entry 的 5 个图标 `MarginContainer` 上（负 margin = −宽/100）；我们行内图标是 `_icon_box()` 现搭的 `AspectRatioContainer` 链 ⇒ 没有同名同类型节点 | **观测** |
| `OptionsContainer.gd` | 公式对得上（`custom_minimum_size.y = 0.25×父高`），但**时序对不上**：原版只连 `self.resized`，我们的 `_update_options_height()` 另有"弹窗隐藏、父高为 0 时用真值兜底"这一支，而 `selftest` 正是在未布局时读这个值。换上去要先删兜底并重验 —— 本轮**没做**，登记为下一步 | **推断**（未实测，缺一次"删兜底后断言是否仍过"的运行） |
| `ButtonGrid.gd` | 4 个 `GridContainer`（左右键盘 + 两排回放键）。我们的 `_make_grid()` 是"先建 holder 并 `add_child`、再 `_fill_grid()` 填键"，键是**进树之后**才有的 ⇒ 要换必须把 `_make_grid()` 拆成"建 → 填 → 挂 → add"，属结构调整，本轮未做 | **观测** |
| `HBoxContainer.gd` | 同上（回放键那一行），且它的效果与 `ButtonGrid.gd` 完全重复（都是给子节点设 `0.15x/3` 的最小尺寸 + `x/30` 字号） | **观测** |
| `ViewFunctionsLabel.gd` | `extends RichTextLabel`，但 `update_child_sizes()` 是给**子节点**设字号/最小尺寸 —— `RichTextLabel` 没有 `Control` 子节点 ⇒ 挂上去等于空操作；它自己的字号原版根本没设 | **观测**（读原版源码） |
| `TurnLimitText.gd` | 原版挂在 `OptionsContainer/AspectRatioContainer4`（回合上限数字）；我们的 join_level 只有 4 个模式格，没有第 5 个读出格 | **观测** |
| `CampaingButtonSize.gd` | **没有任何 `.tscn` 引用它**（观测：31 个 `.tscn` 的 `ExtResource(Script)` 全解析出来，这 5 个名字一次都不出现）⇒ 原版是 Rust 控制器运行时 `new()` 的；client 里没有对应节点 | **观测** |
| `LevelTitleContainer.gd` | 同上 | **观测** |
| `OffsetLabel.gd` | 同上（它的字号/最小宽由 `OffsetContainer.gd` 写，后者**已换**） | **观测** |
| `ResizeContainer.gd` | 同上 | **观测** |
| `UnlockButton.gd` | 同上，且它 `extends GraphwarButton`（扩展类）—— 我们的 Unlock 按钮是 `GwButton` | **观测** |
| `endgame_pop_up.gd` | 唯一同名文件，但它是**我们的 205 行控制器**，不是那个 9 行视图脚本的仿制品（§43.1 第 2 条） | **观测** |

> 另外 `add_bot_pop_up.gd` 里那一处 `MarginContainerPopUpBack.gd` 也**跳了**：原版那个位置是
> `MarginContainer`，而我们的 `_band()` 一律建成 `HBoxContainer`（引擎实测拒绝挂载）。
> 该文件本身仍然算"换了"——它在 confirm_exit / connect_popups / endgame / join_level 四处有挂点。

### 43.4 两个真踩到的坑（都会**静默**失效，必须写下来）

1. **`set_script()` 在节点已经进树之后调用，`_ready` 不会补发。** 实测（headless，同一棵树里对照）：
   `add_child()` 之后挂 `MainMenuButtonResize.gd` 的 `VBoxContainer`，子 `Label` 字号停在主题默认
   **16**；先挂再 `add_child()` 的是 **2**（= 64/30）。原版脚本的 `_ready` 里才有
   `size_changed.connect(...)` 与首次 `update_sizes()` ⇒ 挂晚了这个脚本**一次都不会跑**，
   而且没有任何报错（只有"字号看起来还是旧的"）。
   现在 `GwViews.attach()` 会在 `node.is_inside_tree()` 时 `push_error`，把这个坑变成响亮的失败。
2. **子节点必须**先**就位。** 这些脚本的 `_ready` 都只遍历**当次**的 `get_children()`。
   先 `add_child(容器)`、再往里塞子节点 ⇒ 容器进树时子节点还是空的，脚本算的是空集。
   本轮的写法统一成"**建节点（不挂父）→ 填子节点 → `GwViews.attach()` → `add_child()`**"；
   少数子节点确实要在进树后才补的地方（`IpPopUpMargin` 的按钮壳、说明栏的 `TextEdit`），
   用 `call_deferred("update_child_sizes")` 复用**原版自己的**刷新函数（不是我们另写一份算式）。
3. 连带教训：**"换了"和"没换"在 headless 里看起来可以一模一样**（断言只看效果，不看谁写的）。
   所以本轮对每个挂点都做了"实例化主场景 → 逐个 owned 节点读回字号/最小尺寸 → 与算式逐值比对"的探针
   （§43.2 的 79 个实例就是这么数出来的）。

### 43.5 验收（本轮全量，命令都能原地复跑）

| 项 | 本轮值 | 说明 |
|---|---|---|
| `client/tools/*.gd` 全量 | **2018 passed / 0 failed / 12 个脚本 rc=0** | 与改动前**逐条相同**：`assemble 213`、`base_classes 117`、`curve_on_screen 96`、`draw_classes 235`、**`entity_drawer 118`**、**`function_drawer 132`**、`gdext 24`、**`obstacle_drawer 116`**、**`plane_on_screen 96`**、`recovered_view 57`、`signal_classes 155`、`spike 23` |
| `selftest` | **636 passed / 0 failed / 2 skipped** | ⚠️ **就地更正**：`docs/00-status.md` §0 与本轮任务书写的是 **709**，本机在 master（2e69ed5e）与本分支上**都**是 636（2 skip = 没编 `examples/serve_match`）。709 这个数**当前复现不出来**，改按实测 636 记 |
| `cargo test --offline` | **1620 passed / 0 failed / 1 ignored** | 与任务书一致（本轮没动 `src/`） |
| 三轴（分母 1080 批） | `fire` **647** 内容 / **1075** 种类；`batch` **647** / **1075**；`batch_conv` **637** / **1075** | 前两轴与任务书一致；`batch_conv` 内容命中实测 **637**（`docs/00-status.md` 记的是 633，差 4 批，未追因，就地记） |
| 延迟段（`batch` 轴） | 死亡集合 **366 / 385**（漏报 0）、挖洞点 **207 / 294** | 与任务书一致 |
| `stderr` | 与改动前**逐行相同**（12 个检查脚本 + selftest 全比过） | 没有新增 `SCRIPT ERROR` / `WARNING` |

复跑：

```bash
export XDG_DATA_HOME=<WS>/.agent-work/<topic>/xdg/data XDG_CACHE_HOME=… XDG_CONFIG_HOME=…
godot --headless --path client --import          # 加了 client/src/views/*.gd 之后**必须**跑
godot --headless --path client --script res://tools/entity_drawer_check.gd    # 12 个同理
godot --headless --path client -- --selftest
cargo test --offline
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive fire  --policy default --json f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive batch --policy default --json b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir <快照> --drive batch --policy strict --json c.jsonl
python3 tools/bit_exact_attrib.py --json b.jsonl
```

### 43.6 换来了什么、还没换来什么（与 §39.6 一致，别重复期待）

* **换来了**：这 24 个节点的**字号/最小尺寸/内边距**现在由**原版代码**给出，我们的
  `maxi(10, …)` 下限与各屏自己那份除数表已经删掉（`GwScreen._apply_size_recursive()` 见到
  `GwViews.owns(node)` 就整棵跳过）。**风险已落地**：小窗口下字号会真的变小（原版就是没有下限）。
* **没换来**：仍然**没有任何按钮行为**（那在 Rust 控制器里）。视图层"看起来一样"≠ 复原了行为。
* **没换来**：外观（字体/主题/`.svg`）没变 —— 本轮一个 `.tres`/资产都没动。

### 43.7 遗留 / 未做（下一步按这个顺序）

1. `OptionsContainer.gd`：删掉 `join_level_pop_up.gd` 里 `_update_options_height()` 的真值兜底，
   改挂原版脚本，重验 `selftest` 那条"`0.25 × 父高`"断言（本轮**未验证**）。
2. `ButtonGrid.gd` + `HBoxContainer.gd`：把 `play_screen._make_grid()` 拆成"建 → 填 → 挂 → add"，
   4 个网格 + 4 排回放键一起换。
3. `GameSetupPlayerEntry.gd` / `SoldierIconMarginContainer.gd`：需要先把玩家行改回
   `team1_entry.tscn` 的形状（根 = `MarginContainer`），这属于**结构**改动，不在"换脚本"范围内。
4. `CampaingLevelsButtons.gd` / `UnlockButton.gd`：卡在 `GwButton`（我们的派发层）与扩展类
   `GraphwarButton` 之间 —— 要么把命令派发下沉进扩展类，要么承认视图层用我们的按钮。
   这条与"控制器迁回 Rust"是同一件事。
5. **`selftest` 里 709 那个数**要查清（本机两处都是 636）；`batch_conv` 的 633 → 637 也要追一下差在哪 4 批。

## 44. 士兵/靶子不再是纯色方块：`GraphwarTextureLoader` 三张表接上 `client/assets/` 的真贴图（2026-11，任务 37）

> ⚠️ 任务书写的是"用 §51"，但 §51 已被任务 33（`EntityDrawer::draw`）占用 ⇒ 本节是 **§44**。

**一句话**：`EntityDrawer` 的三个 `Sprite2D` 从"程序生成的 8×8 纯色 `ImageTexture`"变成
"**按名字查 `GraphwarTextureLoader` 的三张表 → `res://skins|faces|hats/<名>.svg` →
`res://assets/<dir>/<名>.ctex` 的真贴图**"；取不到（没有 assets / 名字不在表里）才退回纯色。
验收脚本 `client/tools/entity_drawer_check.gd` **118 → 160** 条断言，两个方向都钉住。

### 44.0 先说没做到的（免得被下面那张表误导）

| # | 项 | 现状 | 档位 |
|---|---|---|---|
| 1 | **谁给名字**（`skin`/`face`/`hat`） | 原版是 `ready` 里订的三个 graphics 事件（51/53/55）写进 `HashMap<i32, String>`（`+0x30`）；本类**没有事件通道**，改由调用方 `set_entity_look()` 给，默认值 = 玩家档案的三条默认字面量。**播放屏已接上**（2026-11-08 协调者接力）：`_sync_entities()` 里对 `id ≥ TARGET_ID_BASE` 的实体调 `set_entity_look(id,"target","no_face","no_hat")`，士兵走默认三件套 | 原版链路=**观测**；"谁喂"=**我方接线**（不是观测到的原版路径） |
| 2 | **靶子**的外观 | `res://skins/target.svg` 就在皮肤表里（`SKINS` 数组第 6 个）。播放屏现在按 **id ≥ `TARGET_ID_BASE`(1000)** 判靶子并显式设 `target/no_face/no_hat`（**我方接线**）。⚠️ 自检那局**没有靶子**，所以这条只跑了代码路径、未在本局触发（自检里是 1 条 `SKIP`，不是静默通过） | 贴图=**观测**；"哪个是靶子"=**我方接线** |
| 3 | 贴图本体从哪来 | 仓库里**不放任何图片**（`AGENTS.md` 硬规矩 3）。真贴图 = 使用者自己 pck 解出的 `client/assets/**.ctex`（gitignore）；缺了就退化 | **观测**（`.ctex` 头 `GST2` 读出的尺寸） |
| 4 | 三张表**共享**那一层 | 原版是 `GraphwarRootNode +0x16a0` 上的**一个** `Rc<RefCell<GraphwarTextureLoader>>`（`INode::init` arm64 `0x39a44c` 构造，6 个模块共用）；本类每实例一份 | **我方化简**（根节点还没接这一层） |
| 5 | `ranks/`（22）与 28 个 UI 图标 | loader 的 `new` **也加载它们**，但**没有任何 getter**按名字取（模块文档 §5 = 未知）⇒ 本轮只接三张有 getter 的表 | `new` 里加载=**观测**；查询入口=**未知** |
| 6 | `get_chat_texture` / `get_time_mode_texture` | `docs/02` 列过这两个名字，arm64 `.symtab` 里**没有**这两个符号 ⇒ 本轮不实现（`docs/02` §1187 的旧账，仍然**未知**） | **未知** |

### 44.1 原版到底按什么名字取图（**这是本任务①的答案**）

**答案：按 `String` 名字，不按玩家 id、不按队色、不按编号。** 三类贴图各有一张
`HashMap<String, Gd<Texture2D>>`，键是资源名本身（`"yellow"` / `"regular_eyes"` / `"soldier_helmet"`）。

完整链路（每一跳都能指到地址；x86 = Linux `2026-08-28/libgraphwarrust.so` 的 vaddr，Ghidra 再加 `0x100000`）：

| # | 跳 | 地址 / 证据 | 档位 |
|---|---|---|---|
| 1 | 玩家档案的三条**默认**外观名 | `GraphwarPlayerConfig::new` 的字面量 `yellow` / `regular_eyes` / `soldier_helmet`，arm64 `0x39152c..0x3915a4`（`src/player_showcase.rs` 的 `DEFAULT_SKIN/FACE/HAT` 已落码） | **观测** |
| 2 | 名字进"哪个玩家"的索引 | `GraphwarGraphicsManager::set_skin_graphics` x86 `0x468c70` / `set_face_graphics` `0x468b60` / `set_hat_graphics` `0x468a50`：写 `HashMap<u32 player_id, String>`（`+0x18` / `+0x48` / `+0x78`，间距 `0x30`），并发 `*_graphics_info_event`（判别值 **51 / 53 / 55**） | **观测**（`src/graphwar_graphics_manager.rs` §2） |
| 3 | 名字进 `EntityDrawer` | `EntityDrawer::ready` x86 `0x4b4130` 订 6 个事件，其中第 4/5/6 个就是 `skin|face|hat_graphics_info_event`（`.rodata` `0x1c2a95..0x1c2af6`） | **观测** |
| 4 | 名字 → 这个实体的贴图 | `get_entity_skin_sprite` x86 **`0x4bb6b0`**（arm64 `0x4c1068`）：先按**实体 id** 在自己的 `HashMap<i32, String>`（`+0x30`，表项步长 `0x20`、键在 `-0x20`、串在 `-0x10/-0x8`）里取名字 —— 本轮反汇编复核：`cmp -0x20(%r8),%r12d` 比 id、`mov -0x10(%r8),%rsi` / `-0x8(%r8),%rdx` 取 `(ptr,len)` | **观测** |
| 5 | 名字 → `Gd<Texture2D>` | 紧接着 `cmpq $0x0,0x168(%r13)`（= 表 `+0x150` 的 `items` 槽）→ `mov 0x150(%r13),%rdx` / `0x158(%r13),%rcx`（桶/控制字节）→ `lea 0x170(%r13)` 当 hasher ⇒ **这就是内联进来的 `get_skin_texture`**（表 `+0x150`，`+0x170` 是 hasher）；脸/帽子同形：`+0x180/+0x1a0`、`+0x1b0/+0x1d0`，arm64 三份 getter = `0x40c1cc` / `0x40c0a4` / `0x40bf7c`（各 296 B） | **观测** |
| 6 | 谁把这些贴图装进三张表 | `GraphwarTextureLoader::new`（arm64 `0x40c2f4`，**21212 B**；x86 侧 `0x4d3180` 是**推断**，见 `src/graphwar_texture_loader.rs` §1）：119 次「名字 + `res://...svg`」成对出现，全部装进表 | **观测**（arm64 符号）/ **推断**（x86 地址） |
| 7 | 装到节点上 | 三个 `get_entity_*_sprite` 里：`Sprite2D::new_gd()` → `set_texture` → `texture_filter = 4`（arm64 `0x4bfe10`）→ `flip_v = true`（arm64 `0x4bfe30`）→ `add_child` → 存进 `HashMap<i32, Gd<Sprite2D>>` | **观测** |
| 8 | 真机上长什么样 | 节点树 dump：`GraphwarPlane/@EntityDrawer@N/@Sprite2D@N.texture = res://skins/yellow.svg` / `faces/regular_eyes.svg` / `hats/soldier_helmet.svg`；Bot 用 `skins/bot_N.svg` / `faces/no_face.svg` / `hats/no_hat.svg` | **观测**（§2.1.10） |

⇒ **"原版就是纯色 + 名字"这个假设被证否**：原版画的是真贴图（第 8 条是运行时 dump，不是推断）。
本轮据此把纯色降级成**兜底**。

### 44.2 三类贴图各自怎么来 / `client/assets/` 里缺什么（**不修，只列**）

`new` 的名字表现在落在 `src/graphwar_texture_loader.rs`（`SKINS` 23 / `FACES` 17 / `HATS` 28），
`path_of()` 拼出 `res://<dir>/<名>.svg`。本机 `client/assets/`（= 使用者 pck 解出来的 148 个资产）对照：

| 表 | 名字数 | assets 里有 | **缺** | 多出来的（loader 表里没有） |
|---|---|---|---|---|
| `res://skins/` | 23 | 25 | **0** | `cyan`、`reference` |
| `res://faces/` | 17 | 18 | **0** | `reference` |
| `res://hats/` | 28 | 28 | **0** | — |
| `res://ranks/` | 22 | 22 | **0** | — |
| UI 图标（`res://*.svg`） | 28 | 全部在 | **0** | `basic_soldier`、`empty_soldier`、`add_bot_option` 等控件图 |

⇒ **三张表 68 个名字一个不缺**。两个注意点：

1. **`bot_0`…`bot_5` 同时出现在 skins 与 faces 两张表里**（同名不同图）⇒ 缓存键必须是
   `(种类, 名字)`，光用名字会串表（本类的 `textures: BTreeMap<(u8, String), Gd<Texture2D>>`）。
2. 原版 `.rodata` 里那条笔误 `res://hats//no_hat.svg`（双斜杠）**不修**；`HATS` 表按名字去重后
   `no_hat` 只剩一条正常路径，所以我们的候选路径里不会出现双斜杠。

### 44.3 接上了什么（`src/_scaffold/entity_drawer_class.rs`）

```text
名字（EntityLook: skin/face/hat）
  → crate::graphwar_texture_loader::{get_skin_texture,get_face_texture,get_hat_texture}   ← 原版三张表（纯逻辑）
  → path_of(): res://skins|faces|hats/<名>.svg
  → asset_candidates(): res://assets/<dir>/<名>.{ctex,png,webp,svg}                       ← 本客户端（.ctex 是 pck 解出的容器）
  → FileAccess::file_exists → ResourceLoader::load → try_cast::<Texture2D>()
  → Sprite2D::set_texture（+ texture_filter=4 / flip_v=true，两个原版常量）
  → 任一步失败 ⇒ solid_texture(texture_size=8, layer_color)：**纯色兜底 + push_warning 点名缺什么**
```

新增的 `#[func]`（全是**观测口/接线口**，不是原版方法）：

| 方法 | 干什么 | 谁会用 |
|---|---|---|
| `set_entity_look(id, skin, face, hat) -> bool` | 改这个实体的三张外观名，并重贴三张图 + 重摆（`tex_w` 变了） | 播放屏（未接）/ 验收脚本 |
| `entity_look(id) -> PackedStringArray` | 读回三条名字 | 断言 |
| `sprite_texture_path(id, layer) -> String` | 该层贴图的 `resource_path`（**兜底 = 空串**） | 断言"真贴图 vs 纯色" |
| `texture_stats() -> PackedInt64Array` | `[加载成功, 退化纯色, 缺失名字数]` | 断言 |
| `missing_assets() -> PackedStringArray` | 缺哪些（`"skins/yellow"` 这种，去重保序） | 断言 + 报给用户 |
| `assets_available() -> bool` | `<assets_root>/MANIFEST.tsv` 在不在（**与 `client/src/ui/assets.gd::available()` 同判据**） | 断言 / 诊断 |

导出的 `assets_root`（默认 `res://assets`）是**我方接线**：设成空串 = "这台机器没有 assets"，
验收脚本靠它在**任何**机器上都能验退化分支（原版没有这个属性——贴图由根节点上那**一个** loader 统一加载）。

### 44.4 `update_sprite` 那条 `unit = 128/tex_w` 现在真的起作用了

原版 `update_sprite`（x86 `0x4b9530`）对**每一层**读**它自己**贴图的宽度：

```text
scale = ( (s·k/60)·(128/tex_w) , (k/−60)·(128/tex_w) )       k = size.x/50、s = 队伍镜像符号 ±1
> ⚠️ **2026-11-26 更正**：x 分量原来写成 `s/60`、漏了 `k` ⇒ 精灵恒 2.13 px 宽。见 `docs/06` §58。
```

以前三层都是 8×8 纯色 ⇒ `unit` 恒 16 ⇒ 这条"每层各读各的"**从来没有被测到过**。
现在真贴图宽度不一样（皮肤 512、`faces/no_face` 128、帽子 512），三层 `scale` 就**必须**不同：
`512 ⇒ unit 0.25`、`128 ⇒ unit 1.0`。§44.5 第 15.1 组就是钉这一条。

> 尺寸来源：`.ctex` 头 `GST2` 的 `width/height`（`skins/*`、`faces/*`（除 `no_face`）、`hats/*` = 512²；
> `faces/no_face`、`ranks/*`、`basic_soldier`、`empty_soldier` = 128²）。**观测**（读二进制头，不是猜）。

### 44.5 断言：`entity_drawer_check.gd` 118 → **160**（+42）

| 组 | 验什么 | 条数 |
|---|---|---|
| 3（改） | 三个 `texture` 非空 / 是 `Texture2D`；`sprite_texture_path` 与 `texture.resource_path` 一致 | 9 |
| 3（分支） | **有 assets**：三条路径 = `res://assets/{skins/yellow,faces/regular_eyes,hats/soldier_helmet}.ctex`、都 512×512；**没有**：`resource_path` 为空、8×8 | 6 |
| 3（统计） | `texture_stats()` = `[3,0,0]`（有 assets）/ `[0,3,3]`（没有） | 1 |
| 15.1 | Bot 外观 `bot_2`/`no_face`/`no_hat`：三条路径、两条宽度 512/128、**两层 `scale` 不同**（各读自己的 `tex_w`） | 10 |
| 15.2 | **没有 assets**（`assets_root=""`）：`assets_available()==false`、照样 spawn 4 个、三层纯色 8×8、`resource_path` 空、`missing_assets()` 点名三个、换外观仍退化且不崩 | 9 |
| 15.3 | **名字不在表里**：`no_such_skin` ⇒ 皮肤层退化但脸/帽仍真贴图、`missing_assets()` 点名、不存在的 id 返回 false | 6 |

两个方向都被钉住（**任务书②**）：

* **能取到** ⇒ `texture != null`、`is Texture2D`、`resource_path = res://assets/**.ctex`（真 `.ctex`，512²）；
* **取不到** ⇒ `texture != null`（仍是 `ImageTexture`）、`resource_path == ""`、8×8、日志里点名缺什么。

缺资产时的日志（**不是**红字错误，是 `push_warning`，且**每个名字只打一次**）：

```text
WARNING: EntityDrawer: 没有资产目录（assets_root 为空）⇒ skins/yellow 退化成纯色；把 assets_root 设回 "res://assets" 再跑 tools/extract_assets.py 就能拿回真贴图
WARNING: EntityDrawer: 缺少贴图资产 ranks/rank_0（res://assets 下没有 ranks/rank_0.ctex/png/webp/svg）⇒ 退化成纯色
WARNING: EntityDrawer: 名字 "no_such_skin" 不在 GraphwarTextureLoader 的 skins 表里（退化成纯色）
```

### 44.6 回归（本轮实测，命令可复跑）

| 项 | before | after | 命令 |
|---|---|---|---|
| `entity_drawer_check.gd` | 118 | **160** | `godot --headless --path client --script res://tools/entity_drawer_check.gd` |
| `assemble_check.gd` | 213 | **213** | 同上换脚本 |
| `plane_on_screen_check.gd` | 96 | **96** | 同上 |
| `obstacle_drawer_check.gd` | 116 | **116** | 同上 |
| `selftest`（四前置齐） | 712 | **712** | `godot --headless --path client -- --selftest` |
| `cargo test --offline` | 1620 | **1620** | 本文件整个不参与编译（`gdext-bindings` 才编）⇒ 条数不变 |
| `cargo test --offline --features gdext-bindings` | — | **+5 条**（`asset_candidates_only_swap_the_extension` / `every_table_name_maps_to_candidates` / `default_look_is_the_player_config_triple` / `texture_kind_matches_the_three_loader_tables`） | — |
| `python3 tools/coverage_matrix.py` | `src_fns` 2571 | **2588** | 生成物：`docs/coverage-matrix.tsv` + `docs/149-coverage-matrix.md` |

### 44.7 本轮没解决的（诚实清单）

| 项 | 档位 | 缺什么证据 |
|---|---|---|
| **谁在什么时候调 `set_entity_look`** | **未知** | `graphics_info_event` 的载荷语义已知（`player_id` + 名字），但"实体 id ↔ 玩家 id"要在播放屏那侧接（`client/src/**` 不在本轮允许改动清单） |
| 原版 `new` 里 **load 失败**时的默认贴图 | **未知** | `21212 B` 里只看出"逐个 `load` 后插表"，失败分支没解 ⇒ 我们用纯色兜底（**我方选择**，不是原版行为） |
| `ranks/` 与 28 个 UI 图标的查询入口 | **未知** | 模块文档 §5：没有 getter，存储位置没证 |
| `get_chat_texture` / `get_time_mode_texture` | **未知** | arm64 `.symtab` 没有这两个符号（`docs/02` §1187 的旧账） |
| `texture_filter = 4` 的**语义** | **推断** | 数值是观测（`mov w1,#0x4`）；"4 == `LINEAR_WITH_MIPMAPS`" 是查 Godot 文档 |
| 画出来与原版**逐像素**一致 | **未知** | headless 无渲染器；本轮的断言只到"贴图是哪张、尺寸多少、`scale` 算得对不对" |

## 45. 最后一个 `stub` 解开了：`GraphwarPlanePosManager`（24 B / 3 字段）——它**不是**坐标换算，是位置表（2026-11，任务 36）

> 本节对应 `dispatch/36-plane-pos-manager.md`（分支 `agent/plane-pos-manager`）。
> ⚠️ **小节号就地更正**：任务书写"`docs/16` 现在最大 §50，你用 §51"。**§51 已经被任务 33 用掉了**
> （`EntityDrawer::draw` 的 3 段弧），所以本节是 **§44**。

**一句话**：§47.2 / §47.3 / §47.7 三处「`PlanePosManager` 24 B 布局**未知**、连文件都没有」从本节起
**作废**——三个字段逐条落到指令上，**三份构建（arm64 2.0.60 / x86 Linux 2.0.60 / Windows 2.0.60 DLL）
的偏移序列逐条相同**；布局与**已复原的行为**（位置表 + `PosInfo` 事件的两个方向）写进
`src/graphwar_plane_pos_manager.rs`（**原版模块名**），`size_of == 24` 由**编译期硬闸**与逐字段
`offset_of!` 单测钉死 ⇒ 容器里**一个 `stub` 都不剩**（`stub` **1 → 0**）。

> 档位口径同 `156` §42 / §44 / §46：**逐位** = 与真二进制逐字节/逐位对拍；**观测** = 能指到反汇编
> 地址 / 指令级读写；**推断** = 有依据但未证；**未知** = 没解出来。
> `cargo test` / `assemble_check.gd` 的条数**只是回归保护**，不是复原证据。

### 45.0 先说"没做到"的，以及**两条被证伪的任务书前提**

| 项 | 现在 | 档位 |
|---|---|---|
| 24 B 的**字段布局** | **全部解开**（3 字段，见 §45.2） | **观测**（三构建交叉验证） |
| 内层 `GraphwarPlanePosData`（48 B） | **解开**：一张 `HashMap<u32, 24 B POD>`（§45.4） | **观测**（尺寸/偏移/桶步长） |
| 位置表 + 事件的**两个方向** | **已落码**并逐条对拍（§45.3 / §45.6） | **观测** |
| 值类型的**精确写法**（`[f64;3]` vs 元组 vs 命名结构体） | 仍是**推断**（24 B POD 是观测） | **推断**（缺"有人把这三份当 f64 算"的指令） |
| `get_all_positions` 的**顺序** | **未知**（= `RawTable` 散列序，原版没有排序调用） | **未知** |
| 订阅的**注册**（`&mut GraphwarEventHandler`） | **没接**：本 crate 没有 `GraphwarEventHandler` 的实现 ⇒ 订阅名以常量 `SUBSCRIBED` 记录 + 单测钉死 | 我方差异 |

**就地更正 1（前提被证伪，`AGENTS.md` §0.6）**：任务书 §1 写「它的用途…`PlanePos` 的坐标换算
（世界坐标 ↔ 像素）——`GraphwarPlane` 的 `update_transform` 三实参就是它在管」。**这条是错的**：

* `FunctionDrawer::update_transform`（`0x499050`）**全 `.text` 只有 1 个调用点**：`0x4b6147`，
  在 **`GraphwarPlane::draw`（`0x4b5df0`）** 体内；三个实参是**就地算出来的**——
  `0x4b60ce call 0x8925f0`（`Control::get_size()` → w/xmm0、h/xmm1）→ `0x4b60f6 mulss xmm1,xmm0(0.5)`
  （y = h/2）→ `0x4b6100 mulss xmm0,xmm2(w)`（x = w/2）→ `0x4b6104 divss xmm2,50.0`（scale = w/50）；
  `flip` 来自 `0x4b60e3 call 0x4be6e0`（`get_team_overview`）的位组合。**这一段里没有一次
  `PlanePosManager` 调用**。
* **正对照**（证明不是"扫法坏了"）：同一条 `addr_probe.py callers` 对 `get_position`（`0x3c62b0`）
  给出 **35** 个调用点（`EntityDrawer::draw` `0x4b2890`、`0x4b4b60` 都在列），
  `GraphwarPlane::draw`（`0x4b5df0`）**不在**这 35 个里。
* ⇒ 32 号（§48.2）那三个实参**本来就是原版值**（`w/2`、`h/2`、`w/50`），**不需要**改；
  `client/src/**` 与 `_scaffold/graphwar_plane_class.rs` 本轮**一行没动**。

**就地更正 2（模块用途）**：它**不是**"坐标换算"，是**位置表**：`HashMap<u32, 24 B POD>`
（键 = 实体 id，值 = `(pos_x, pos_y, radius)`）+ `PosInfo` 事件的入/出两端。
`px = 20x + 500` 那条换算属于 **`graphwar_plane.rs`**（`obstacle_partial_update_event` `0x4be3e0`，
锚 `src/graphwar_plane.rs:174:18`），与本节无关——`docs/02` §17.1 那一行也一并改正了。

**就地更正 3（符号数）**：`docs/02` §17 的模块表写本模块 **9** 个符号；`readelf -sW` 实测 **8**
（6 个公开方法 + 2 个闭包）。多出来的 1 个是把 `GraphwarPlanePosData` 的某个**内联副本**算进去了。

### 45.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/graphwar_plane_pos_manager.rs` | **新增** | 模块文档（方法表 / 24 B 布局表 / 事件流 / 内层 48 B / 更正 / 未知）+ `GraphwarPlanePosManager` / `GraphwarPlanePosData` + **6 条 `const` 硬闸**（尺寸 3 + 偏移 3）+ **5 条单测** |
| `src/lib.rs` | **+1 行** | `pub mod graphwar_plane_pos_manager;`（任务书 §5 允许的那一行） |
| `src/_scaffold/root_wiring.rs` | 改 | ①第 6 槽 `PlanePosManagerSlot`（空标记 → `PlanePosManagerSlot(Rc<RefCell<GraphwarPlanePosManager>>)`）；②`our_type` 从 `—` 改成真类型；③档位 `stub` → `wired`；④四档计数 `10/2/9/1` → **`11/2/9/0`**；⑤`plane_pos_manager()` 取回口；⑥`interaction_selftest` 加第 ⑫ 段 **9 条**；⑦单测：改 3 条（四档表 / 反面档位 / 幂等条数 65→74）、加 1 条（槽里是真类型 + 换输入读回跟着变）；⑧§3 逐槽事实表那一行按新事实重写 |
| `client/tools/assemble_check.gd` | 改 | ①`WIRED_TIER[6]` = `wired`；②`TIER_TALLY` `{11,2,9,0}`；③`EMPTY_IMPL` 只剩 `ClientConnectionHandler`；④`PACKAGED_TIER` 第 6 项 = `wired`；⑤`expected_probe` **65 → 74** 条；⑥"只剩 1 个真 stub" → **"一个都不剩（0）"**；⑦**新增 4 条** `plane_pos.*` 专项断言。**既有 213 条一条没删**（六处是等价替换） |
| `docs/02-module-map.md` | 改 | §17.1 归属行（混装待拆 → **已有独立实现**）、§17 符号数 9 → 8、方法表补 arm64 地址 + 内层 3 个 + 2 个闭包 |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑 | `src_files` 109→**110**、`src_fns` 2571→**2590**、`src_tree_sha256` 跟着变；**527/527 与每模块行一行没变** |
| `docs/16-client.md` | +本节 | — |

❌ **没动**：`src/game.rs`、别的 manager 的行为、`client/src/**`、`dispatch/`、
`fixtures/guardrails.json`、`src/_scaffold/graphwar_plane_class.rs`（更正 1 证否了"三实参来自它"，
所以那个文件**不该改**）、`src/_scaffold/graphwar_root_node_class.rs`（禁区；里面两处旧注释
仍写着"`stub` = 零行为的空占位"与"只剩 1 个 stub"，是 `*_class.rs` 的老账，见 §45.8）。

### 45.2 `GraphwarPlanePosManager` = **24 字节 / 3 字段**（`观测`）

| 偏移 | 宽 | 类型 | 证据（指令地址；三构建见 §45.5） | 档位 |
|---|---|---|---|---|
| `+0x00` | 8 | `Weak<RefCell<GraphwarPlanePosManager>>` | 构造点把 **`RcBox` 指针本身**写进该槽：arm64 `0x4199a0` `stp xzr, x20, [x20, #0x10]`（第 2 字 = `RcBox+0x18` = `m+0x00`）、x86 `0x523356` `mov [r14+0x18], r14`；`new` 里 `Weak::clone`（`cmn`/`ldr [x+8]`/`adds`/`str`）塞进两条订阅闭包：arm64 `0x3b89d0`–`0x3b89ec`、x86 `0x3c6d5f`–`0x3c6d69`（`cmp r15,-1` / `inc [r15+8]`）；析构 = 弱计数 `-1`，归零 `dealloc(ptr, 0x30, 8)`：arm64 `0x4b306c`–`0x4b30b0`、DLL `0x180064139`–`0x180064168` | **观测** |
| `+0x08` | 8 | `Rc<RefCell<GraphwarEventQueue>>` | `set_position` 读它 → `+0x10` 是 `RefCell` 借用位（写 `-1`）→ `+0x18` 当 `&mut GraphwarEventQueue` 传给 `add_event`：arm64 `0x3b8200` `ldr x20,[x20,#8]` → `0x3b8234` `bl 0x3d7a40`（`.symtab` 名 = `GraphwarEventQueue::add_event`）；x86 `0x3c656b` `mov r14,[r14+8]` → `0x3c65ad`（GOT `0x9bac80` → `0x3d3530`）；`send_all_info_events` 同（arm64 `0x3b869c`）。析构做**非原子** `-1` + `Rc::drop_slow`（arm64 `0x4b308c` → `0x41a4b8`；DLL `0x180064149` `decq` → `0x1801431a0`）⇒ 是 `Rc` 不是 `Arc` | **观测** |
| `+0x10` | 8 | `Arc<Mutex<GraphwarPlanePosData>>` | **4 个数据方法的第一句**都是读它：arm64 `0x3b7f70`（get_position）/ `0x3b8180`（set_position）/ `0x3b83xx`（get_all_positions）/ `0x3b87c4`（handle_entity_removed_event）；x86 `0x3c62c3` `mov r12,[rsi+0x10]` / `0x3c64e8` / `0x3c66ae` / `0x3c6b69`。`ArcInner` = `{strong@0, weak@8, Mutex@0x10}`，锁字 `+0x10`、中毒位 `+0x14`、数据 `+0x18`；析构做**原子** `-1` + `Arc::drop_slow`（arm64 `0x4b30cc` `ldxr/stlxr` → `0x45f358`；DLL `0x180064176` `lock decq` → `0x18007f540`）⇒ 是 `Arc` | **观测** |

**尺寸的两条独立证据**（都不依赖 §22.3 的 vtable 表）：

1. `RcBox<RefCell<GraphwarPlanePosManager>>` 的分配常量 = **`0x30` = 48 = 24 + 24**
   （arm64 `0x419900` `mov w0,#0x30`，错误路径 `0x4199dc` 的 `handle_alloc_error(0x30)`；
   x86 `0x523269` `mov edi,0x30`；DLL `0x180141347` `mov $0x30,%ecx`）；
2. **释放侧**同一个常量：arm64 `0x4b30a8` `mov w1,#0x30; mov w2,#8; bl __rust_dealloc`、
   DLL `0x18006415d` `mov $0x30,%edx`。构造与释放两条路都指 `0x30` ⇒ `size_of::<M>() = 24`。

### 45.3 事件流：订 2 / 发 1 / 处理 1（`观测`）

```text
new(event_handler: &mut GraphwarEventHandler, event_queue: Rc<RefCell<GraphwarEventQueue>>)
    -> Rc<RefCell<GraphwarPlanePosManager>>                    arm64 0x3b89a0 / x86 0x3c6d30 / DLL 0x1800da460
  ├─ Rc::new_cyclic_in(...)      arm64 0x3b89bc / x86 0x3c6d3f / DLL 0x1800da46d
  │    └─ 闭包体（构造 M）: arm64 0x4198e0（412 B）/ x86 0x523250 / DLL 0x180141330
  ├─ subscribe_to_events_event_handler(&mut event_handler)   ← **内联在 new 里**，两条订阅：
  │    ├─ "new_connection_event"  → send_all_info_events        闭包走 WeakCaller::call_0
  │    └─ "entity_removed_event"  → handle_entity_removed_event 闭包走 WeakCaller::call
  └─ Rc 强计数 +1 后返回         arm64 0x3b8a84–0x3b8a90
```

| 方向 | 事件 | tag | 证据 |
|---|---|---|---|
| **订** 1 | `new_connection_event` | 5 | `.rodata` arm64 `0x19b2ac`（`x2 = 0x14` = 20 B）/ x86 `0x1be298`；`0x3b8a2c` / x86 `0x3c6db2` 都调 `GraphwarEventHandler::subscribe_to_event`（arm64 `0x486bc8` 有 `.symtab` 名） |
| **订** 2 | `entity_removed_event` | 14 | arm64 `0x19b2c0` / x86 `0x1be2ac`；`0x3b8a80` / x86 `0x3c6e03` |
| **发** | `pos_info_event` | **26** | arm64 `0x3b8214` `mov x8,#0x1a; 0x3b8218 movk x8,#0x8000,lsl #48`（`set_position`）、`0x3b86a0/0x3b86ac`（`send_all_info_events`）；x86 `0x3c659f` `add r12,0x1b`（r12 = `0x7fff…ffff`） |
| **处理** | `entity_removed_event` | **14** | arm64 `0x3b87b4` `mov x9,#0xe; movk #0x8000,lsl #48`（不等就 `panic!("explicit panic")`，字符串 `0x19b29e` 14 B）；x86 `0x3c6b58` `lea rax,[r13+0xf]` |

**哪条订阅接哪个处理器**（x86 `.data.rel.ro` 的**重定位 addend**，`readelf -r` 直读，不是猜）：

```text
第 1 次 subscribe（"new_connection_event"）描述符 0x952b70
     reloc 0x952b88 -> 0x3c7170 ... 0x3c7189 lea -> 0x3c6a10  send_all_info_events
     reloc 0x952b90 -> 0x3c6d10 ... 0x3c6d1f lea -> 0x3c6a10  同上
第 2 次 subscribe（"entity_removed_event"）描述符 0x952b98
     reloc 0x952bb0 -> 0x3c71e0 ... 0x3c71fc lea -> 0x3c6b40  handle_entity_removed_event
     reloc 0x952bb8 -> 0x3c6cf0 ... 0x3c6d02 lea -> 0x3c6b40  同上
```

`PosInfo` 的**载荷**（两架构一致）：`{ tag@+0, pos[0..2]@+8, pos[2]@+0x18, id@+0x20 }`
（arm64 `0x3b821c`–`0x3b8224`；x86 `0x3c658b`–`0x3c659b`）。⇒ 值 = `(pos_x, pos_y, radius)`，
键 = `entity_id`，与线格式 `{"PosInfo":{"entity_id":..,"pos_x":..,"pos_y":..,"radius":..}}`
（`src/_scaffold/protocol.rs`，来自真实报文）逐字段对齐。

### 45.4 内层 `GraphwarPlanePosData` = 48 B = 一张 `HashMap<u32, 24 B POD>`（`观测`）

`ArcInner<Mutex<GraphwarPlanePosData>>` 的分配常量 **`0x48` = 72 = 16 + 8 + 48**
（arm64 `0x419988`、x86 `0x52330d`、DLL 释放路径 `0x180141470`）⇒ 内层 **48 B**。

| 偏移 | 是什么 | 证据 |
|---|---|---|
| `+0x00` | `RawTable.ctrl` | arm64 `0x3b7fdc` `ldp x9,x8,[x22,#0x18]`（x9 = ctrl = Data+0x00） |
| `+0x08` | `RawTable.bucket_mask` | 同上（x8 = Data+0x08） |
| `+0x10` | `RawTable.growth_left` | `RawTable` 既有布局（同 `156` §46.4 口径，未单独观测） |
| `+0x18` | `RawTable.items` | arm64 `0x3b7fb4` `ldr x8,[x22,#0x30]` + `cbz`；x86 `0x3c630c` `cmp qword [r12+0x30],0` |
| `+0x20` | `RandomState`（16 B） | arm64 `0x3b7fc0` `add x0,x22,#0x38` → `bl BuildHasher::hash_one`；x86 `0x3c6318` → `0x47dec0` |

**桶步长 = 32**（键 4 B → 对齐 8，值 24 B）：arm64 `0x3b8008` `sub x13,x9,x13,lsl #5`、
`0x3b800c` `ldur w14,[x13,#-0x20]`（键 u32）、`0x3b805c`+`0x3b8058`（值 16 + 8 = 24 B）；
x86 `0x3c6377` `shl r10,5`、`0x3c6381` `cmp ebp,[r9-0x20]`、`0x3c63c3`+`0x3c63bb`。

**值没有析构**（`insert` / `remove_entry` 之后一条 drop 都没有：arm64 `0x3b81dc`–`0x3b81ec`、
`0x3b8828` 之后直接解锁）⇒ 值是 POD，不是 `Vec`/`String`。
**`GraphwarPlanePosData::new`** 只在 DLL 有独立副本 `0x1800cd770`，而且**被 LLVM 与
`GraphwarTeamData::new` 合并成同一份**（两个型都是"空 HashMap"）：`0x1800cd778` 读
`RandomState::new::KEYS` 那个 `thread_local` → `0x1800cd7a6` `movups %xmm0,0x20(%rsi)`
（`k0/k1` 落在 **+0x20**），空表常量写 `+0x10` / `+0x00`。

### 45.5 三向交叉验证：偏移序列逐条相同

| 偏移 / 常量 | arm64 2.0.60 | x86 Linux 2.0.60 | Windows 2.0.60 DLL |
|---|---|---|---|
| `+0x00` 弱自句柄（构造写入） | `0x4199a0` | `0x523356` | `0x1801413xx`（同形 `stp`/`mov`） |
| `+0x00` `Weak` 析构 | `0x4b306c` | `drop_in_place<RefCell<M>>`（`0x4a5…` 区段） | `0x180064139` |
| `+0x08` 事件队列（读） | `0x3b8200` / `0x3b869c` | `0x3c656b` / `0x3c6a..` | `0x1800d9…` / `0x1800da1…` |
| `+0x08` `Rc` 析构 | `0x4b308c` | —（同一 glue） | `0x180064149` |
| `+0x10` `Arc` （4 个方法第一句） | `0x3b7f70` / `0x3b8180` / `0x3b83xx` / `0x3b87c4` | `0x3c62c3` / `0x3c64e8` / `0x3c66ae` / `0x3c6b69` | `0x1800d9b…` / `0x1800d9d…` / `0x1800d9f…` / `0x1800da2…` |
| `+0x10` `Arc` 析构（原子） | `0x4b30cc` | —（同一 glue） | `0x180064176` |
| `RcBox` 大小 `0x30` | `0x419900` | `0x523269` | `0x180141347`（+ 释放侧 `0x18006415d`） |
| `ArcInner` 大小 `0x48` | `0x419988` | `0x52330d` | `0x180141470`（释放侧） |
| 发 `PosInfo`(26) | `0x3b8214` / `0x3b86ac` | `0x3c659f` | 同一常量（`0x800000000000001a`） |
| 收 `EntityRemoved`(14) | `0x3b87b4` | `0x3c6b58` | —（同 tag） |
| 桶步长 32 / 键 u32 | `0x3b8008` / `0x3b800c` | `0x3c6377` / `0x3c6381` | — |
| 订阅名 2 条（各 20 B） | `0x19b2ac` / `0x19b2c0` | `0x1be298` / `0x1be2ac` | 同两条（`0x1800da4c6` 起） |

**"不一致"的一处要解释**：x86 Linux 侧 `new` 的构造体是独立函数 `0x523250`
（`Rc::new_cyclic_in` 的单态化），而 arm64 侧它在 `0x4198e0`、DLL 侧在 `0x180141330`——
**函数边界不同、偏移序列相同**，所以不影响结论。这也是"只按函数地址对齐会配错函数"的例子
（`AGENTS.md` §0 第 5 条）。

复算命令（三条，互不依赖）：

```text
readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | grep graphwar_plane_pos_manager
grep -E "graphwar_plane_pos_manager" fixtures/name_to_addr.tsv
objdump -t .reference/windows/graphwarrust-2.0.60.dll | grep GraphwarPlanePos   # VA = 0x180001000 + 值
```

⚠️ **COFF `Value` 是节内偏移**：`new` 的 0xd9460 → `0x1800da460`；本节最初把 `0xcc770`
算成 `0x1800c1770`（错），正确的是 `0x1800cd770` —— 少加/多加 0x1000 会**安静地**读到别的函数。

### 45.6 落码：布局 + 行为进原版模块文件，`size_of` 有硬闸

1. **`src/graphwar_plane_pos_manager.rs`**（原版模块名，`AGENTS.md` 硬规矩 4）：

   ```rust
   pub struct GraphwarPlanePosManager {
       pub self_weak: Weak<RefCell<GraphwarPlanePosManager>>,   // +0x00
       pub event_queue: Rc<RefCell<GraphwarEventQueue>>,        // +0x08
       pub data: Arc<Mutex<GraphwarPlanePosData>>,              // +0x10
   }
   const _: () = assert!(std::mem::size_of::<GraphwarPlanePosManager>() == 24);
   const _: () = assert!(std::mem::size_of::<GraphwarPlanePosData>() == 48);
   const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, event_queue) == 0x08);  // 三处
   ```

   单测 5 条：布局（尺寸 + 三个 `offset_of!`）、内层 48 B（含 `(u32,[f64;3])` = 32 的桶步长）、
   事件 tag（26/14 + 与 `graphwar_life_manager` 的同名常量同值）、写读回/全表/删除、
   弱自句柄指向自己、`Arc` 强计数。
2. **行为**：`new`（`Rc::new_cyclic` 形状照原版，返回 `Rc<RefCell<Self>>`）、`get_position`、
   `set_position`（先解锁再发事件，逐指令同序）、`get_all_positions`、`send_all_info_events`、
   `handle_entity_removed_event`（只认 tag 14；原版 panic，我方返回 `Err`）。
3. **容器槽**：`PlanePosManagerSlot`（空标记）→ `PlanePosManagerSlot(Rc<RefCell<GraphwarPlanePosManager>>)`，
   `SlotKind` 仍是 `Stub`（容器类型是 `_scaffold` 包装，与 `TickHandlerSlot` 同一口径 ⇒
   `container_stub_manager_count()` 仍报 5、`container_real_manager_count()` 仍报 17，**这两个数没动**）。
   `our_type` 从 `"—"` 变成 `graphwar_plane_pos_manager::GraphwarPlanePosManager`
   ⇒ `assemble_check.gd` 的 `EMPTY_IMPL` 只剩 `ClientConnectionHandler`。
4. **档位**：`stub` → **`wired`**（容器 + 订 2 发 1 处理 1 都指到指令 + 9 条交互断言）。
   四档计数 `10/2/9/1` → **`11/2/9/0`**，**22 个槽里一个 `stub` 都不剩**。

### 45.7 验收（本节实测，可从干净树重跑）

| 命令 | 本节实测 | 改前（`CG@3f2d82d`，同一条命令/同一构建目录） |
|---|---|---|
| `cargo test --offline` | **1625**，全绿 | **1620**（本节 +5：新模块 5 条单测） |
| `cargo test --offline --features gdext-bindings` | **1716**，全绿 | **1710**（+5 单测 +1 `root_wiring` 新单测；这个基线是按"1716 − 6"推的，不是单跑出来的） |
| `python3 tools/coverage_matrix.py --check` | **OK**（527 / 527 一行未变；`src_files` 109→110、`src_fns` 2571→2590） | OK |
| `python3 tools/check_doc_refs.py` | **OK** | OK |
| `assemble_check.gd` | **217 passed / 0 failed**，退出码 0 | **213** |
| `entity_drawer_check.gd` | **118** | 118 |
| `plane_on_screen_check.gd` | **96** | 96 |
| `obstacle_drawer_check.gd` | **116** | 116 |
| `curve_on_screen_check.gd` / `draw_classes_check.gd` / `function_drawer_check.gd` | **96 / 235 / 132** | 96 / 235 / 132 |

**`assemble_check` 的 `+4` 构成**（既有 213 条一条没删，六处是**等价替换**）：
`plane_pos.position` / `plane_pos.tag` / `plane_pos.subs` / `plane_pos.after` 各 1 条。
被替换的六处：`WIRED_TIER[6]`、`TIER_TALLY` 的四档计数、`EMPTY_IMPL`、`PACKAGED_TIER[6]`、
"只剩 1 个真 stub"（1 → **0**）、`expected_probe` 的 65 → 74 与两条文案。

⚠️ 三条驱动轴（`fire` / `batch` / `batch_conv`）与延迟段**本节没跑也不该动**：本轮只加一个
**新 manager 槽**、没有碰任何几何/弹道/状态机代码（`cargo test` 默认轴 1620 → 1625 全是新单测
可以佐证）；三条轴的数字以协调者合并后的四件套为准。

### 45.8 仍是推断 / 未知（诚实清单）

| 项 | 档位 | 缺什么证据 |
|---|---|---|
| 值类型的**精确写法** | **推断**（`[f64;3]`） | 24 B POD 是**观测**（无析构 + 步长 32）；但没有任何一处把三份当 f64 参与算术（全程只搬），"是 `[f64;3]` 而不是任意 24 B POD"缺铁证 |
| 三个 f64 的**语义**（`pos_x`/`pos_y`/`radius`） | **推断** | 依据是载荷与线格式 `PosInfo` 的字段逐一对应（真实报文）；没有点对点的数值验证 |
| `get_all_positions` 的**顺序** | **未知** | 就是 `RawTable` 迭代序（散列序），原版无排序调用；跨进程不确定 |
| 订阅**注册**这一层 | **我方差异** | 本 crate 没有 `GraphwarEventHandler`，订阅名以常量 `SUBSCRIBED` 记录 + 单测钉死；`new` 不去注册 |
| 谁调 `set_position` | **观测**（`graphwar_remote_event_handler` `0x3e2830` 内 `0x3e3347`；另一个 `0x465a70`，`locs` 投 `graphwar_level_generator.rs`） | — |
| **消费方**（本管理器 → 画面） | **观测**（`get_all_positions` 的调用点里有 `EntityDrawer::draw` `0x4b2890`、`0x4b4b60`；§51.0 第 1 条另证：原版填"准备态表"的就是 `pos_info_event`） | `src/_scaffold/entity_drawer_class.rs` 目前用自己那套坐标，**没接**本表 ⇒ "准备圈的位置真的来自这里"只到"原版是这么读的"这一层 |
| `graphwar_root_node_class.rs` 的**两处旧注释** | 过期未改 | 那是 `*_class.rs`（合并纪律 A-1 的禁区）；`module_slot_status()` 的"`stub` = 零行为的空占位"与 `container_stub_manager_count()` 的"空占位"仍带旧口径。函数名也别按档位读：它数的是 `SlotKind::Stub` = **5**，不是档位 `stub` = **0** |

### 45.9 复现（干净树）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target36
cargo test --offline                                   # 1625，全绿
cargo test --offline --features gdext-bindings         # 1716，全绿
python3 tools/coverage_matrix.py                       # 重跑生成物（改了 src/ 必须跑）
python3 tools/coverage_matrix.py --check               # OK
python3 tools/check_doc_refs.py                        # OK
cargo build --offline --features gdext-bindings        # 客户端内核
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
grep -a -c line_instance_id client/libgw2_rebuild.so    # 必须是 3（判据：.so 真的是新的）
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/assemble_check.gd   # 217 passed, 0 failed
```

**结构断言在哪儿**：`src/graphwar_plane_pos_manager.rs` 顶部 6 条 `const _: () = assert!(…)`
（3 条尺寸：manager 24 / data 48 / `HashMap<u32,[f64;3]>` 48；3 条偏移：`0x00`/`0x08`/`0x10`），以及文末 `mod tests`
的 `layout_matches_the_original_24_bytes` / `inner_data_is_one_hashmap_of_48_bytes`
（逐字段 `offset_of!`）。

## 46. 位置表接进 `EntityDrawer`：`get_all_positions` → **排序** → 画（2026-11，任务 41）

> 本节对应 `dispatch/41-get-all-positions.md`（分支 `agent/get-all-positions`，基于 `CG@6deb1c0`）。
> ⚠️ **小节号就地更正**：任务书 §1 写"`docs/16` 现在最大 53 号，你用 54 号"，并且说地址链"见 53 号那节"。
> 实测 `docs/16` 现在最大是 **§45**（§42–§51 已整体搬进 `archive/156-client-rounds.md`，编号不变），
> **根本没有 53 号那一节** ⇒ 本节是 **§46**；任务书要的那条地址链**本轮自己重新解**（§46.2，逐条带地址）。
> 本节里出现的 `§46.x` / `§47.x` / `§51.x` 若讲的是"函数管理器布局 / 槽位四档 / 准备圈三段弧"，
> 指的都是 **archive 那份**（搬迁前的编号），不是本节。

**一句话**：原版 `EntityDrawer::draw`（x86 `0x4b2890`）确实在 `0x4b2e32` 调
`GraphwarPlanePosManager::get_all_positions`、在循环里 `0x4b314b` 逐 id `get_position` 取三份 f64。
第八轮只做到"知道原版这么读"（§45.8 最后一行），本轮把它**接到我们自己的绘制里**：
`_draw` 与 `relayout` 都改读这张表，**先按 id 升序再画**（原版用散列序，无排序调用）。

### 46.0 先说"没做到"的，以及**一条被证伪的任务书前提**

| 项 | 现在 | 档位 |
|---|---|---|
| 位置表怎么接 | `_draw` / `relayout` 读 `positions_sorted()`（= `get_all_positions` + id 升序），`x/y/radius` 来自表 | 原版读表 **观测**；**顺序是我方差异** |
| 表的**取回路径** | **没接**：原版 `[root+0x1668] → [+0x238] 容器 → get_module`，本任务不许改 `root_wiring.rs` / `graphwar_root_node_class.rs` ⇒ 本类**自己持有一份真类型的 manager**，由 `pos_set_position` 写 | **我方接线差异**（不是"从容器取回的那一份"） |
| 门（哪具士兵才画） | 原版是 `get_alive`(`0x454950`, LifeManager) + `is_on_turn`(`0x462b50`, TurnManager)（**本轮新证**）；本类用 `prep` 成员近似 | 原版**观测**；我方**推断** |
| 时钟 `V` | 原版来自 `GraphwarTickHandler::get_fractional_tick`（`0x519530`，同一段 `0x4b2dc3` 取模块），位置表里**没有时钟** ⇒ 本类仍取 `prep` 的 `V` | 原版**观测**；我方**推断**（表里有、`prep` 里没有 ⇒ `V = 0`） |
| 值的语义（`pos_x/pos_y/radius`） | 沿用 §45.8：**推断**（与线格式 `PosInfo` 字段一一对应，但没有点对点的算术验证） | **推断** |

**被证伪的前提（`AGENTS.md` §0.6 就地更正）**：任务书写"`get_all_positions` 的地址链见 §53"。
**`docs/16` 没有 53 号那一节**（最大 §45）⇒ 这条链只能重新解，本轮解出来的结果就是 §46.2 那张表；
它比任务书多给了**两个门函数**（`get_alive` / `is_on_turn`），也顺便否掉了"`draw` 只靠自己的两张哈希表"
这一读法（§45 的"准备态表"其实就是这两个门 + 一个 `HashMap<i32,f64>` 起始量）。

### 46.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/graphwar_plane_pos_manager.rs` | 改（+2 个方法 +1 条单测 + 一节文档） | 新增 §八"读表接口"（地址链 + 原版无排序的证据 + 两个排序接口）；`get_all_positions_sorted()` / `positions_sorted()`（**先调原版方法再排序**）；单测 `sorted_read_is_independent_of_insertion_order` |
| `src/_scaffold/entity_drawer_class.rs` | 改 | ①新字段 `pos_manager: Rc<RefCell<GraphwarPlanePosManager>>`；②导出开关 `pos_table_enabled`（默认 `true`）；③`draw()` 的循环改用 `rings_for_frame()`；④新函数 `rings_for_frame()`；⑤`relayout()` 里按表覆盖棋盘坐标（只影响本帧，不写回）；⑥8 个 `pos_*` `#[func]`（写表 2 + 观测 6）；⑦文件头对照表/契约补行 |
| `client/tools/entity_drawer_check.gd` | 改（**既有 160 条一条没删**） | 新增第 16 组（位置表，39 条）+ 8 条方法存在性断言 + 3 个纯函数 helper（`_ids_ascending` / `_same_id_set` / `_same_ids`）；原第 16 组"回收"顺延成第 17 组（只改注释编号） |
| `docs/16-client.md` | +本节 | — |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑 | `src_files` 不变（没有新文件），`src_fns` 与 `src_tree_sha256` 跟着涨（+2 个方法） |

❌ **没动**：`src/entity_drawer.rs`（算术一行没改）、`src/game.rs`、`client/src/**`、`dispatch/`、
`fixtures/guardrails.json`、`src/_scaffold/root_wiring.rs`、`src/_scaffold/graphwar_root_node_class.rs`、
`src/_scaffold/graphwar_plane_class.rs`（那三个归并行任务 42）。

### 46.2 位置表怎么接的（**①**：地址链 + 三个改动点）

**原版这条链**（全部 ELF 虚地址；`EntityDrawer::draw` 的 FDE = `0x4b2890..0x4b3feb`，5983 B）：

```text
0x4b2b08  mov  rbx, [r12+0x238]   ; r12 = [root+0x1668]（根节点的游戏客户端单元）
0x4b2b24  lea  rdi, [rbx+0x18]    ; &RefCell<GraphwarModuleContainer>
0x4b2b28  call 0x46ad30           ; GraphwarModuleContainer::get_module::<GraphwarPlanePosManager>
                                  ;   （同段还有 8 个 get_module：Life 0x46c2c0 / Turn 0x46b740 /
                                  ;    LocalPlayer 0x46c430 / ComputerPlayer 0x46b460 /
                                  ;    Soldier 0x46a770 / Graphics 0x46be70 / Color 0x46b5d0 /
                                  ;    TickHandler 0x46aa50）
0x4b2dc3  call 0x46aa50           ; get_module::<GraphwarTickHandler>
0x4b2e10  call 0x519530           ; GraphwarTickHandler::get_fractional_tick ⇒ V
0x4b2e2f  mov  rsi, rbp           ; rbp = Manager RcBox + 0x18 = &GraphwarPlanePosManager
0x4b2e32  call 0x3c66a0           ; get_all_positions(&Manager, &mut Vec<u32>)
0x4b2e88  lea  rax, [rcx+rax*4]   ; 元素 4 B ⇒ Vec<u32>（键 = 实体 id）
0x4b3135  mov  r15d, [rcx]        ; 循环头：**按 Vec 原序**取 id
0x4b314b  call 0x3c62b0           ; get_position(id)（None ⇒ 0x4b3155 跳过）
0x4b315b  movsd xmm0, [rsp+0x80]  ; pos[0] → [rsp+0xb0]
0x4b316d  movsd xmm0, [rsp+0x88]  ; pos[1] → [rsp+0xa8]
0x4b317f  movq  xmm0, [rsp+0x90]  ; pos[2] → [rsp+0x60]（描边半径 = 它 × 1.5f32）
0x4b3199  call 0x454950           ; GraphwarLifeManager::get_alive(id)   ← 门 1（本轮新证）
0x4b31ac  call 0x462b50           ; GraphwarTurnManager::is_on_turn(id) ← 门 2（本轮新证）
```

> **T69 更正（2026-11-27）· `0x4b317f` 是 `movq` 不是 `movsd`（结论"pos[2] 当描边半径"不变）。**
> 实测 `python3 tools/addr_probe.py dis 0x4b3140`：`0x4b315b movsd xmm0,[rsp+0x80]` →
> `0x4b316d movsd xmm0,[rsp+0x88]` → **`0x4b317f movq xmm0,[rsp+0x90]`**。前两条确是标量 double 载入，
> **第三条是 SSE 整数搬移 `movq`**（按 bit 搬、不做 double 解释）——与"它被当描边半径、再乘 1.5f32"自洽。

同一张表的**第二个读点**：`EntityDrawer::process`（x86 `0x4b4b60`）在 `0x4b4f24` 调
`get_all_positions`、`0x4b5004` 调 `get_position`，拿到的 x/y 给 `update_sprite` 用。

**"原版没有排序"的证据**：`0x4b2e32`（取表）到 `0x4b3130`（循环头）之间共 5 条 `call` =
`get_all_positions` 自己 + 1 条 `BuildHasher::hash_one`（`0x47dec0`，查 `map[i]` 用）+ 3 条箭头
绘制（`0x4b9a70`）；没有 `slice::sort*` / `sort_unstable*` 的调用点，循环直接从 `Vec` 的第 0 个
元素开始。⇒ 顺序 = `RawTable` 散列序（§45.8 的 `未知` 那一条仍然成立，**只是现在我们不依赖它**）。

**我们这边三个改动点**（都在 `entity_drawer_class.rs`，`grep rings_for_frame` 就能定位）：

| # | 位置 | 读什么 | 行数量级 |
|---|---|---|---|
| 1 | `rings_for_frame()`（`_draw` 的循环源） | `pos_manager.borrow().positions_sorted()` → `Vec<(u32,[f64;3])>`；`prep` 只提供门 + `V`/`base` | ~30 行（含文档） |
| 2 | `relayout()` 的实体循环 | 同一张表的快照，按 id 命中就把这一帧的棋盘坐标换成表里的 | ~7 行 |
| 3 | 8 个 `#[func]` | `pos_set_position` / `pos_remove` / `pos_count` / `pos_ids_raw` / `pos_ids_sorted` / `pos_get_position` / `pos_drawn_ids` / `pos_event_count` | ~120 行（含文档） |

**代偿路径**（任务书 ④）：**保留**。`pos_table_enabled = false`，或**表是空的**，就回到
`prep` 自己那套坐标（`set_ring` 填的，`play_screen.gd::_sync_entities` 走的就是它）——
这条路径与上一轮**逐字相同**（`BTreeMap` 天然 id 升序）。理由是屏幕上现在只有它：
本任务不许改 `client/src/**`，所以客户端**没有**调用 `pos_set_position` 的地方；
一把删掉就会"准备圈画面上没有了"（`AGENTS.md` 合并纪律 3b 记过的同类事故）。

### 46.3 排序：为什么必须自己排，以及"两顺序插入 → 结果一致"（**②**）

`get_all_positions` 返回的是 `HashMap` 的键集，**顺序是散列序**（跨帧、跨进程都不定）。
原版直接照这个顺序画；我们一旦也照抄，同一帧的内容一样但**发出顺序**会抖，
`last_arc` / `last_polygon` 这类观测口就没法断言，帧间图元顺序也抖。
⇒ 本轮加两个方法（**原版没有**，`src/graphwar_plane_pos_manager.rs` 文件头的 8.2 节）：

```rust
pub fn get_all_positions_sorted(&self) -> Vec<u32>          // get_all_positions() 的 id 升序
pub fn positions_sorted(&self) -> Vec<(u32, PlanePos)>      // 逐 id get_position（原版那个 None 跳过）
```

排序键 = **实体 id 升序**（`sort_unstable`，id 唯一 ⇒ 稳定）。

**断言（两处，都是"两顺序插入 → 结果一致"）**：

| 位置 | 条数 | 断言内容 |
|---|---|---|
| `src/graphwar_plane_pos_manager.rs::tests::sorted_read_is_independent_of_insertion_order` | **1 条**（含 5 组 `assert_eq!`） | 6 对 `(id, [f64;3])` **正序插 vs 逆序插** ⇒ ① `get_all_positions_sorted()` 都等于 `[1,2,3,4,7,9]`；② `positions_sorted()` 逐字节相等；③ id 与自己的三份 f64 不错位；④ 排序不改集合（长度 = 原版 `get_all_positions().len()`）；⑤ 空表排出来还是空表 |
| `client/tools/entity_drawer_check.gd` 第 16 组（headless，真引擎） | **39 条**（其中本条的 5 条：`pos_drawn_ids()` 升序 / 两实例 `pos_drawn_ids()` 相同 / **9 条 `draw_arc` 的 12 个实参逐条相同** / `pos_ids_sorted()` 升序 / 原序集合相同） | 两个实例：同一批 3 条 `PosInfo`（id 2,0,1 与 1,0,2）⇒ 画出来的 id 顺序都是 `[0,1,2]`，且 9 条弧的 `cx,cy,r,start,end,折点,线宽,AA,rgba` 逐条一致 |

headless 里另外钉了两件"不是排序、但同一条接线"的事：
**圆心/半径真的来自表**（`set_ring` 故意写 `(0,0)`、半径 `0.25`，断言弧心 = 表里 (0,4) 的投影
`(250,110)`、半径 = `1.0×1.5×k = 15 px`），以及**门真的在起作用**（表里加一条 `id 7` 但不进准备态
⇒ 弧数仍 9，不画它）。

### 46.4 验收（本节实测，命令都能原地复跑）

| 命令 | 本轮 | 改前（同一条命令 / 同一个 `CARGO_TARGET_DIR`） |
|---|---|---|
| `cargo test --offline` | **1629**，全绿 | **1628**（+1：新单测） |
| `cargo test --offline --features gdext-bindings` | **1724**，全绿 | **1723**（同一构建目录、把新单测 `--skip` 掉实测） |
| `python3 tools/coverage_matrix.py --check` | **OK** | OK |
| `python3 tools/check_doc_refs.py` | **OK**（rc=0） | OK |
| `entity_drawer_check.gd` | **199 passed / 0 failed** | **160**（用 `HEAD` 的旧脚本 + 同一个新 `.so` 实测） |
| `assemble_check.gd` | **217 / 0** | 217 |
| `plane_on_screen_check.gd` | **96 / 0** | 96 |
| `obstacle_drawer_check.gd` | **116 / 0** | 116 |
| `function_drawer_check.gd` / `draw_classes_check.gd` / `curve_on_screen_check.gd` | **132 / 235 / 96**，全 0 failed | 同 |
| `base_classes_check.gd` / `signal_classes_check.gd` / `gdext_check.gd` | **117 / 155 / 24**，全 0 failed | 同 |
| `selftest`（`-- --selftest`，前置齐） | **714 passed / 0 failed / 1 skipped** | 714 / 0 / 1 |

**`entity_drawer_check` 的 +39 构成**（既有 160 条一条没删，只有注释编号顺延）：
8 条方法存在性（`pos_*`）+ 31 条第 16 组断言。31 条逐段：表空/初值 3（实例 + `pos_count` + `pos_drawn_ids` 空）/
写入表 3（三条 `pos_set_position`）/ 读表 6（`pos_count` / `pos_ids_raw` / `pos_ids_sorted` 升序 /
集合不变 / `pos_get_position` / `pos_event_count`）/ 准备态 1 / 表驱动弧数 2 / 圆心与半径 2 /
门 2（加一条不进准备态的 id 7 + 弧数不动）/ 两顺序一致 3 / 代偿路径 3 / `relayout` 读表 2 /
删表 3 / 回收 1 = **31**，+8 = **39**。

**三条驱动轴**（与客户端无关，改的全是 `gdext-bindings` 下的类 + 一个 manager 的读接口）：

```text
replay_attrib --drive fire  --policy default : 内容命中 647 / 1080
replay_attrib --drive batch --policy default : 内容命中 647 / 1080
batch_conv --policy strict                   : 种类序列 1075 / 1080；内容命中 637 / 1080（变好 128 批 / 变差 0）
```

⚠️ **口径差异写在明处**：护栏记的是 **647/1075、647/1075、637/1075**（分母 1075），本轮用的输入
目录是 `.reference/replays/gw2-replays-snapshot/replays`（403 个文件、读失败 117 ⇒ 286 份可读），
跑出 **1080** 个结算批。**分子逐条相同**（647 / 647 / 637，种类序列 1075），分母差 5 是输入集合
不同，不是回归；这三条轴与本节改动**没有代码路径**（改的是 `_scaffold` 的节点类与 manager 的
读接口，`src/game.rs` 一行没动）。

### 46.5 仍是推断 / 未知（诚实清单）

| 项 | 档位 | 缺什么证据 |
|---|---|---|
| **门的等价性**：`prep` 成员 ≈ `get_alive ∧ is_on_turn` | **推断** | 两个门函数是**观测**（`0x454950` / `0x462b50`），但"本类 `prep` 的成员集合 = 这两个门同时为真的集合"是**我方定义**；要证它得把 `GraphwarLifeManager` / `GraphwarTurnManager` 接进绘制侧 |
| `V`（时钟） | **推断** | 原版是 `get_fractional_tick`（`0x519530`）的返回值；本类没有 tick handler，表里也没有时钟 ⇒ 表里有的实体用 `prep` 的 `V`；`prep` 里没有的实体**不画**（门不满足，见上一行） |
| 表的**取回路径** | **我方差异** | 原版 `root+0x1668 → +0x238 容器 → get_module`（`0x4b2b28`）；本类自己持一份 ⇒ "同一张表"只保证**类型与语义**，不保证**是容器里那一份**。要接得改 `root_wiring.rs` / `graphwar_root_node_class.rs`（归任务 42） |
| 值的语义（`pos_x/pos_y/radius`） | **推断** | 同 §45.8：与线格式 `PosInfo` 逐字段对齐，但没有一处把三份当坐标参与算术 |
| 散列序**具体长什么样** | **未知** | 本轮只在 headless 里观察到一次（3 个 id 的原序是 `[1,2,0]`），跨进程不可依赖；刻意**不**对"原序"写断言 |
| `draw` 里那 9 个 `get_module` 各自**干什么** | 部分**观测** | 只有 `PlanePos`（`0x46ad30`）与 `TickHandler`（`0x46aa50`）在 `draw` 里有确定的读点；其余 7 个的用途未逐个解（Life/Turn 两个由门函数反推） |

### 46.6 复现（干净树）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target41
cargo test --offline                                   # 1629，全绿
cargo test --offline --features gdext-bindings         # 1724，全绿
python3 tools/coverage_matrix.py                       # 重跑生成物（改了 src/ 必须跑）
python3 tools/coverage_matrix.py --check               # OK
python3 tools/check_doc_refs.py                        # OK
cargo build --offline --features gdext-bindings        # 客户端内核
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
grep -a -c line_instance_id client/libgw2_rebuild.so   # 必须是 3（判据：.so 真的是新的）
"$GODOT" --headless --path client --import             # 解完资产必须再 import 一次
"$GODOT" --headless --path client --script res://tools/entity_drawer_check.gd   # 199 passed, 0 failed
```

**结构断言在哪儿**：`src/graphwar_plane_pos_manager.rs` 的
`sorted_read_is_independent_of_insertion_order`（两顺序插入 ⇒ 快照一致），以及
`client/tools/entity_drawer_check.gd` 第 16 组（真引擎：表驱动 9 条弧 + 两插入顺序逐条一致）。

## 47. 两个"输入端"从代偿换成真链路：`pos_info_event`(26) 与 graphics 51/53/55（2026-11，任务 42）

**一句话**：两条链路的**逐环节地址都解出来了**，而且解出来的形状跟旧文档不一样 ——
`EntityDrawer` 在 `ready` 里订的那 6 个事件**不带数据**，它们只把 `+0x108` 置 1；
真正的位置与外观是 `draw` / `process` / `get_entity_*_sprite` **每帧回表里拉**的。
本轮把这条"事件只置脏 + 消费方拉表"的通道在**内核侧**接通并做了 headless 对拍
（`entity_drawer_check.gd` 160 → **197** 条）；播放屏那两处代偿**仍在原处**
（`client/src/**` 是禁区），但它们现在有真链路可以顶替，缺的只是"谁来驱动那一帧"。

### 47.0 先纠正三条任务书前提 + 三条旧说法（`AGENTS.md` §0.6）

| # | 说法（出处） | 实测 | 证据 |
|---|---|---|---|
| 1 | 任务书让读 `docs/16` 的「50.6 / 52.0 / 53」三节 | 本分支 `docs/16` **最大是 §45**：旧的 50–51 两节已整体搬进 [`archive/156-client-rounds.md`](archive/156-client-rounds.md)（本文件 §42 那张索引表），PlanePosManager 的 24 B 是**§45**（不是 53） | 本文件目录 |
| 2 | "填 `prep` 表的是 `ready` 订的 `pos_info_event`"（archive 156 §51.0 第 1 条、本文件 §45.x 的"消费方"一行） | **不成立**。六次 `subscribe_to_event` 传的是**同一个闭包**，函数体只有一句 `self[+0x108] = 1`（x86 `0x4b4990` / arm64 `0x4bb378`）。位置是 `draw`/`process` **直接读** `GraphwarPlanePosManager` 的表 | **观测**（§47.2） |
| 3 | "`EntityDrawer` 自己有 `HashMap<i32,String>`（`+0x30`）存外观名"（本文件 §44.0 第 1 条、`entity_drawer_class.rs` 文件头） | 本轮能指到的取图路径上**没有这张表**：`get_entity_*_sprite` 每次**当场** `get_module::<GraphwarGraphicsManager>` 再查那三张表（`+0x18/+0x48/+0x78`）。旧说法要么指错了偏移、要么指了一条没观测到的旁路 ⇒ **按本轮的路径为准** | **观测**（§47.3） |
| 4 | `GraphwarGraphicsManager` 的表键叫 `player_id`（`src/graphwar_graphics_manager.rs` 模块文档 §2） | 线格式的字段名是 **`entity_id`**（`{"SkinGraphicsInfo":{"entity_id":229,"graphics_str":"yellow"}}`，`src/_scaffold/protocol.rs` 逐位）⇒ 键空间与 `PlanePosManager` / `EntityDrawer` **同一个**（实体 id）。"player_id" 只是形状推断，已在模块文档就地改正 | 报文**逐位** |

### 47.1 两条链路各自通到哪一环

| 链路 | 生产 | 通道 | 订阅 | 消费 | 结论 |
|---|---|---|---|---|---|
| `pos_info_event`(26) | `PlanePosManager::set_position` | 共享 `GraphwarEventQueue` + `EventHandler::process_events` | `EntityDrawer::ready` 6 条里的第 1 条（闭包只置 `+0x108`） | `draw` / `process` **拉位置表** | **全链通**（内核侧接上、headless 验过）；缺"谁来每帧调 `pump`"（播放屏是禁区） |
| graphics 51/53/55 | `GraphicsManager::set_{skin,face,hat}_graphics` | 同一条队列 | `ready` 6 条里的第 4/5/6 条（**同一个**闭包） | `get_entity_{skin,face,hat}_sprite` **拉外观表** | **全链通**（同上）；靶子分支靠"外观表里有 `entity_id → target`"这一条，不再靠 `id ≥ 1000` 猜 |

### 47.2 `pos_info_event`(26)：逐环节地址

```text
① 收报 → 落表   graphwar_remote_event_handler   x86 0x3e2830
                  载荷 {tag@+0, pos[0..1]@+8, pos[2]@+0x18, id@+0x20}  @0x3e32d4..0x3e32ee
                  get_module::<PlanePosManager>  x86 0x46c9e0            @0x3e32f4
                  GraphwarPlanePosManager::set_position  x86 0x3c64c0    @0x3e3347
② 写表 + 发事件   set_position（arm64 0x3b8160）
                  HashMap::insert → 解锁 → add_event(PosInfo=26)
                  x86 0x3c65ad → GOT 0x9bac80 → 0x3d3530   (arm64 0x3b8234 → 0x3d7a40)
                  另一条生产点：graphwar_level_generator x86 0x465a70 @0x465f85
③ 派发           GraphwarEventHandler::process_events   arm64 0x486970
                  （调用者：GraphwarGameClient::process、GameLevelManager::setup_level*、
                    ReplayPlayer::inject_events、game_server_thread）
④ 订阅           EntityDrawer::ready  x86 0x4b4130 / arm64 0x4bab44
                  GraphwarBackend::subscribe_to_event  x86 0x514b40 / arm64 0x406e80
                    → GraphwarEventHandler::subscribe_to_event  arm64 0x486bc8
                  名字 "pos_info_event"（len 14）  .rodata x86 0x1c2a95
⑤ 闭包           x86 0x4b4990 / arm64 0x4bb378——**六条订阅共用同一个**
                  唯一副作用： x86 0x4b4a13 `mov byte [rax+0x108],1`
                              arm64 0x4bb3fc `strb w10,[x8,#0x108]`
                  描述符（.data.rel.ro）x86 0x95e318 / 0x95e340 / 0x95e368 /
                                       0x95e390 / 0x95e3b8 / 0x95e3e0
                    每个 = {0x4d9d50(ret=无 drop), 0x18, 8, 0x4d8b00, 0x4b4990(调用)}
⑥ 消费（真读表） EntityDrawer::draw     x86 0x4b2890
                  get_fractional_tick 0x519530 @0x4b2e10      → V
                  get_all_positions   0x3c66a0 @0x4b2e32
                  逐 id get_position  0x3c62b0 @0x4b314b
                    pos[0] → [rsp+0xb0] @0x4b315b            ← 环心 x
                    pos[1] → [rsp+0xa8] @0x4b316d            ← 环心 y
                    pos[2] → [rsp+0x60] @0x4b317f            ← pos_radius
                  EntityDrawer::process x86 0x4b4b60：同两个调用 @0x4b4f24 / @0x4b5004，
                    读脏标志 @0x4b503b，末尾清 0 @0x4b5409
⑦ 怎么拿到 manager  节点 → GraphwarRootNode +0x1668（Rc<RefCell<GraphwarBackend>>）
                  → Backend +0x220（Rc<RefCell<容器>>，RcBox 数据从 +0x18 起 ⇒ 指令里是 +0x238）
                  → get_module::<M>（draw/process 里是 0x46c2c0）
```

**⇒ 结论（`观测`）**：`pos_info_event` 是**脏信号**；`prep` 表的三样东西
（环心 x/y、`pos_radius`、`V`）在 `draw` 里就是位置表的三个 `f64` 加 `get_fractional_tick`。

### 47.3 graphics 51/53/55：逐环节地址

```text
① 收报 → 写表+发事件  GraphwarGraphicsManager::set_skin_graphics  x86 0x468c70 / arm64 0x49dd00
                      set_face_graphics                         x86 0x468b60 / arm64 0x49dbec
                      set_hat_graphics                          x86 0x468a50 / arm64 0x49dad8
                      x86 0x468ccf `lea rax,[r12+0x33]`（tag 基数 0x33=51）
                      x86 0x468cde `call *GOT 0x9bac80 -> 0x3d3530`（add_event）
② 谁调 setter        graphwar_remote_event_handler  x86 0x3e2830（client）/ 0x3dee00（server）
                      game_state_manager::add_target        x86 0x46f310
                      game_state_manager::add_soldier_to_player x86 0x474a10
③ 订阅               EntityDrawer::ready 的第 4/5/6 条（名字 .rodata 0x1c2ac6 / 0x1c2ade / 0x1c2af6）
                      闭包 = 与 pos_info **同一个** 0x4b4990（只置 +0x108）
④ 消费（真读表）      EntityDrawer::get_entity_skin_sprite  x86 0x4bb6b0 / arm64 0x4c1068
                      get_module::<GraphicsManager>  x86 0x46a8e0 @0x4bb7a7（arm64 0x4c115c）
                      内联 get_skin_graphics(entity_id)：表 +0x18 ⇒ 指令里读 [RcBox+0x30]/[+0x48]
                      再查 loader 的皮肤表（+0x150，items 在 +0x168）@0x4bb8f7
                      GraphwarTextureLoader::get_skin_texture  arm64 0x4c1270
                      → Sprite2D::set_texture  arm64 0x421574
                      get_entity_face_sprite x86 0x4bb0a0：表 +0x48 ⇒ 读 [RcBox+0x60]
                      get_entity_hat_sprite  x86 0x4b9e70：表 +0x78 ⇒ 读 [RcBox+0x90]
```

**⇒ 结论（`观测`）**：外观名**不经过** `EntityDrawer` 的任何字段；它每次取图都从
`GraphwarGraphicsManager` 的三张表里按同一把键（`entity_id`）查。
⇒ **靶子分支**不再需要"按 id 判靶子"：靶子的外观也走 `set_skin_graphics(target_id,"target")`
（原版由 `game_state_manager::add_target` 那条旁路补一次，x86 `0x46f310`）。

### 47.4 落码：接上了哪一段、还剩哪一段是代偿

| 环节 | 本轮状态 | 文件 |
|---|---|---|
| 共享事件队列（一条，而不是 22 个槽各一条） | **接上**：`assemble_demo_with_queue` 把同一个 `Rc<RefCell<GraphwarEventQueue>>` 交给容器里的 manager 与总线 | `src/_scaffold/root_wiring.rs` |
| `GraphwarEventHandler`（订阅表 + 派发） | **替身**：`KernelBus`（`subscribe` / `pump` / `delivered`）。原版那个类型在 `src/` 里没有实现 | 同上 |
| 生产端：`set_position` / `set_*_graphics` | **真方法**（本轮只加了"事件落 outbox"这一步，见下） | `graphwar_graphics_manager.rs` |
| 订阅端：6 条事件 | **接上**：`EntityDrawer::kernel_subscribe()`（原版 `ready` 里那 6 次 `subscribe_to_event`） | `entity_drawer_class.rs` |
| 脏标志 `+0x108` | **接上**：`kernel_dirty`（投递置位、`pump` 末尾清 0，与原版 `0x4b4a13` / `0x4b5409` 同序） | 同上 |
| 消费端：`prep` 表 ← 位置表 | **接上**：`kernel_pump()` 每帧拉 `get_all_positions`/`get_position`（`PosInfo` 的三个 `f64` 就是环心 x/y + 半径） | 同上 |
| 消费端：外观 ← 三张表 | **接上**：同一次 `pump` 里拉三张外观表 → 走**与 `set_entity_look` 同一份** `apply_look` | 同上 |
| **播放屏那两处代偿** | **仍在**（`client/src/**` 禁区）。它们是 `_sync_entities()` 里的 `set_ring(...)` 与 `id ≥ 1000 ⇒ set_entity_look(...)`。真链路一旦被驱动，`pump` 的 `retain` 会把这些代偿值**覆盖掉**（§47.5 的 16.4 就是这条的断言） | `client/src/screens/play_screen.gd`（未改） |
| **谁来每帧驱动 `kernel_pump`** | **还没接**：原版是 `GraphwarGameClient::process` 逐帧调 `process_events` + `EntityDrawer::process` 自己拉。本层没有 game client 节点 | ⇒ 见 §47.6 第 1 条 |

**本轮唯一动的 `*_class.rs`**：`entity_drawer_class.rs` 的**一个连续区块**
（`// 内核事件通道（任务 42）` 标记起，到 impl 结束），加上 `set_entity_look` 里
把"换装"那半段抽成 `apply_look`（纯重构，行为不变）。没有第二处改动。

### 47.5 headless 断言（`client/tools/entity_drawer_check.gd` 160 → **197**，+37）

新增的第 16 节把整条链**真跑一遍**（不是读常量）：

| 组 | 断言 | 含义 |
|---|---|---|
| 16.0 | `kernel_subscribe() == 6` | 6 条订阅名都进了 `0x3d38f0` 的表（名字 ↔ 判别值同源） |
| 16.1 | 写位置表后 `ring_count() == 0`、`kernel_dirty() == false` | **事件不是数据**：没 `pump` 之前一个环都不画 |
| 16.2 | `pump()` 后 `ring_count() == 1`、`kernel_pulled() ≥ 1`、脏标志回 false、最后一条投递是 **26** | 投递 → 拉表 → 清脏 |
| 16.3 | `last_arc(0)` 的圆心 == 位置表 `(5,5)` 的投影、半径 == `pos_radius×1.5×k`、`V=0` ⇒ 张开态 ∓π/6 | 拉到的东西**真的进了 `_draw`** |
| 16.4 | 手工 `set_ring(-5,-5,9,60)` 之后再来一次"事件 → 拉表" ⇒ 圆心/半径被位置表 `(6,-3,1.0)` **覆盖** | **代偿让位给真链路** |
| 16.6 | 三条 graphics 事件（51/53/55）⇒ `entity_look(0) == [target, no_face, no_hat]` | 外观也走"写表 + 事件 → 拉表" |
| — | `kernel_set_clock(0.0)` / `kernel_clock_source() == "override"` | 时钟是**摆**进去的（见 §47.6 第 2 条） |

**A/B（同一台机子、同一套环境，基线 = `6deb1c0` 的 `.so`）**：
`entity_drawer_check` **160 → 197**（+37；静态看 `ok()` 调用点 129 → 166 也是 +37；
没有 `client/assets` 时两侧各少 8 条既有资产断言 ⇒ 152 → 189），
`assemble_check` **217 → 217**，`plane_on_screen_check` **96 → 96**，
`obstacle_drawer_check` **116 → 116**，`selftest` **653 / 0 / 3 → 653 / 0 / 3**（不变）。
⇒ 新增断言 37 条，旧断言一条没删、没改。

靶子分支：本节的实体 id = 0（士兵），外观名给的是 `target/no_face/no_hat`。
**为什么不在自检里造真靶子**：靶子的 id 空间（`TARGET_ID_BASE`）与"谁是靶子"是播放屏的约定，
内核侧的 `Match` 里那 3 个 `Target` 并没有走 `PlanePosManager`/`GraphicsManager`；
本轮验的是"**外观表里出现 `entity_id → target` 就会换图**"这一条，
也就是原版 `add_target` 那条旁路的**结果**，而不是重造一遍实体。

### 47.6 仍是推断 / 未知（诚实清单）

| # | 项 | 档位 | 缺什么 |
|---|---|---|---|
| 1 | **谁逐帧驱动 `pump`** | **已定位（任务 43；本层仍未接）** | 原版是 **`GraphwarGameClient::process` = x86 `0x518400`**（§48.1 四条证据），`0x515dc0` 那次 `call` 是 `call *GOT 0x9bc468`、目标就是独立函数 `0x518400`——§47.6 原写的"x86 未定位 / 是内联体"**不成立**，已按 §48.0 就地改正。泵在它体内的 **60 Hz 定步循环**里（§48.3/§48.5）。本层要接它仍得改 `client/src/**`（禁区） |
| 2 | tick handler 的基准 | **我方差异** | `assemble_demo` 给的是 `(0,0)`（`fixtures/ticks.tsv` 口径，供 `tick.at_500ms=30` 用），于是 `get_fractional_tick()` 是 epoch 量级 ⇒ `V` 不可用。原版 `new` 的实参是 `SystemTime::now()`。本层给了一个**摆时钟**的口子（`kernel_set_clock`，同 `graphwar_plane_shape::set_fractional_tick`） |
| 3 | `PosInfo` 三个 `f64` 的**单位** | **推断**（未变） | `draw` 里它们直接进 `sprite_transform` 那条投影（`k = size.x/50`），没有第二段换算；但"表里存的就是棋盘坐标"仍是推断（§45.6） |
| 4 | `map[i]`（`H` 的起始量）来自哪张表 | **未知** | `draw` 在 `0x4b34d3`–`0x4b35ae` 读的第二个哈希表还没解；本层仍由 `set_ring_base` 给 |
| 5 | `process` 里 `+0x108` 到底门控哪一段 | **推断**：`0x4b5044` 之后是"建实体节点/取子节点"那一段（`get_entity_skin_sprite` `0x4bb6b0` 与 `update_sprite` `0x4b9530` 都在其下游） | 没有把整段 `process` 的控制流解完 |
| 6 | 事件派发的**队列方向** | **我方接线** | 原版出站队列 → socket → 对端 → `handle_*_remote_event` → `process_events`；本层没有网络层，`pump()` 把出站事件**直接回灌**（省掉的只是那圈 socket，两端方法都是真的） |
| 7 | `GraphwarGraphicsManager` 的 `+0x08`"事件通道"类型 | **未知**（模块文档 §5 同） | 本层用 `outbox` 承接（`Vec<Event>`），没有按字节复原那一格 |

### 47.7 复现（干净树，全部可原地复跑）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target42
cargo test --offline                                     # 1630，全绿
cargo test --offline --features gdext-bindings           # 1729，全绿（含 KernelBus 的 3 条单测）
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/entity_drawer_check.gd   # 197 passed / 0 failed
"$GODOT" --headless --path client --script res://tools/assemble_check.gd        # 217 / 0
"$GODOT" --headless --path client --script res://tools/plane_on_screen_check.gd # 96 / 0
"$GODOT" --headless --path client --script res://tools/obstacle_drawer_check.gd # 116 / 0
"$GODOT" --headless --path client -- --selftest                                 # 见下面那条环境说明
python3 tools/coverage_matrix.py                          # 改了 src/ 必须重跑
python3 tools/coverage_matrix.py --check
python3 tools/check_doc_refs.py
```

**selftest 的环境依赖（本节实测，如实记）**：本工作区是**新克隆的 worktree**，
`client/assets/`（gitignore）与 `~/.local/share/godot/app_userdata/Graphwar/replays/`
都不在 ⇒ 第一次跑是 **549 passed / 3 failed / 26 skipped**，三条失败全是"没有真贴图/真肤列表"：
`点 Skins 页的第 -1 号皮肤`、`外观：皮肤层贴图来自真资源（实际 ）`、按钮宽度（字体/真帧）。
把主仓库的 `client/assets/` 拷进来、并 `cargo build --example serve_match`（自检按
`CARGO_TARGET_DIR` 找它）之后：**653 passed / 0 failed / 3 skipped**（剩下 3 条 skip 是回放样本与
两个联机用例——快照 `replays/` 不在本机）。⇒ **0 failed**；条数差 714−653 全部来自环境
（回放快照 + 那 61 条只在快照在场时才跑的用例），不是本轮改动。

**地址复算（三条，互不依赖）**：

```text
../.venv/bin/python tools/addr_probe.py dis 0x4b4130        # ready：6 条名字 + 6 个描述符槽
../.venv/bin/python tools/addr_probe.py callers 0x3c64c0    # set_position 的 2 个直接调用点
readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | grep -E \
  "graphwar_event_handler|GraphwarPlanePosManager"
# ⇒ GraphwarEventHandler::process_events 0x486970 / ::subscribe_to_event 0x486bc8
#   GraphwarPlanePosManager::set_position 0x3b8160 / draw 侧的两个 getter 见 §47.2
```

## 48. 谁每帧驱动事件泵：`GraphwarGameClient::process` = **x86 `0x518400`**，泵挂在 **60 Hz 定步循环**里（2026-11，任务 43）

**一句话**：`GraphwarGameClient::process` 的 x86 地址是 **`0x518400`**（4 条互不依赖的证据，见 §48.1）；
它不是"每帧把事件派发一遍"，而是**每帧进来一次、在里面按 1/60 秒的定步追赶**：
`get_time_to_tick` 说"欠一个 tick" ⇒ `GraphwarGameClient::tick()` + **`GraphwarEventHandler::process_events()`**
（= 我方 `KernelBus::pump` 的原版对应物），一直追到不欠为止。⇒ 事件泵的**真实频率是 60 Hz**，
由引擎的 `_process` 每帧推、用**墙钟**（`Instant::now`）定步，**与帧率无关**（实测帧率 50–82 fps 时 tick 恒 60/s）。

### 48.0 先纠正 §47.6 第 1 条（本轮实测，`AGENTS.md` §0.6）

| # | 旧说法（§47.6 第 1 条，原地已改） | 本轮实测 | 证据 |
|---|---|---|---|
| 1 | "原版是 `GraphwarGameClient::process`（arm64 符号；**x86 未定位**，`0x515dc0` 里那两个 `call` 是内联后的 ReplayPlayer/GameClient `process`，没单独符号）" | **不成立**。`0x515dc0`（`GraphwarBackend::process`）里那次调用是 `call *0x9bc468(%rip)`（GOT 槽），槽里就是**独立函数 `0x518400`**；`0x518400` 有 3 个 `(file,line,col)` 双向唯一锚（`src/graphwar_game_client.rs:130:41 / 130:86 / 132:28`），另有 Windows 同 ISA 同名函数与 arm64 符号各一份同形证据 | **观测**（§48.1） |

> 顺带纠正 `src/graphwar_game_client.rs` §7 的同一行（"`0x518400` … 都是「取 `+0x40` 句柄 → 递增引用 → 调内层一次 → 递减」"）：
> 那句话只描述了**前 8 条指令**；函数的真实主体是 §48.3 那个定步循环。本任务不改 `src/`（只允许动
> `src/_scaffold/root_wiring.rs` 的注释），所以**那一行留给后续轮就地改**。

### 48.1 身份：`GraphwarGameClient::process` = x86 `0x518400`（四条独立证据）

| # | 证据 | 内容 | 档位 |
|---|---|---|---|
| A | **Location 锚**（`fixtures/name_to_addr.tsv` 第 266 行） | arm64 名 `GraphwarGameClient::process` 经 `panic::Location` 的 `(file,line,col)` join 到 `0x518400`，`join_kind=唯一锚`，**3/3 个双向唯一锚**（130:41、130:86、132:28） | 观测 |
| B | **Windows 2.0.60 同名 + 同 ISA + 逐指令同形** | PE 符号 `_ZN12graphwarrust20graphwar_game_client18GraphwarGameClient7processE` @ RVA `0x133390`（`fixtures/windows_name_to_addr.tsv` 第 405 行 → Linux `0x518400`，3/3 锚）。两侧**指令序列逐条同形**（§48.3），而且 Windows 侧的 4 个被调者**都有真名**：`get_module` / `GraphwarTickHandler::get_time_to_tick` / `GraphwarGameClient::tick` / `GraphwarEventHandler::process_events` | 观测（结构对拍） |
| C | **arm64 未 strip 符号同形** | `GraphwarGameClient::process` @ arm64 `0x40ac00`（344 B）；体内四个 `bl` 目标全有名字，与 x86 的四个被调者一一对应（§48.3） | 观测 |
| D | **x86 体内唯一性** | 全 `.text` 里 `call 0x519450`（`get_time_to_tick`）只有 3 处：`0x4500c0`（`game_server_thread`）两处 + **`0x518400` 一处**（`0x518484`）；`0x518400` 的 FDE 边界 `0x518400..0x518527`（`0x127` B；`fixtures` 记的 `0x130` 是到下一个函数起点的距离）与它的 3 个 Location 锚同体 | 观测 |

**正对照（证明"扫法有效"，`AGENTS.md` 合并纪律 A.4）**：

```text
../.venv/bin/python tools/addr_probe.py callers 0x519450   # ⇒ 3 处（0x451ba3 / 0x4524da / 0x518484）
../.venv/bin/python tools/addr_probe.py callers 0x518400   # ⇒ call rel32 0 处；GOT 槽 0x9bc468 两个站点
../.venv/bin/python tools/addr_probe.py callers 0x4b2890   # 已知函数（EntityDrawer::draw）⇒ 槽 0x9bb7a8 命中
```
第一个/第三个命令都**非空** ⇒ "`call rel32` 为 0"不是"没人调"，而是"走 GOT 槽"（`AGENTS.md` 间接调用第 1 条）。

### 48.2 逐环节地址：引擎 `_process` → … → 事件泵

x86（ELF 虚地址；Ghidra = +`0x100000`）：

```text
① 引擎 idle frame 的虚函数派发
   GraphwarRootNode 的 gdext `__virtual_call(name, hash)`  x86 0x40cdc0
     0x40ce62  movabs rax,0x737365636f72705f     ; "_process"（len 8）
     0x40ce6e  cmp [rdi],rax ；0x40ce74 xor ebx,0x1647d661   ; 名字 + 哈希 双判据
     0x40ce7e  mov rbx,[GOT 0x9ba9e8]            ; ⇒ 0x3aa9a0（process 的 vcall 入口）
     （"_ready" 分支 ⇒ GOT 0x9ba9f0 = 0x3aaa60，标签 "ready"）
② `_process` 的 gdext 入口 shim（自带 {类名, 方法名} 诊断对）
   x86 0x3aa9a0：0x3aa9c2 类名 'GraphwarRootNode'(0x19e490,len 0x10)
                 0x3aa9d7 方法名 'process'(0x1bd9ba,len 7)
                 0x3aaa17 call 0x42a8a0
③ typed vcall：取 delta:f64 + 绑定实例（`Gd` → `&mut T`）
   x86 0x42a8a0：0x42a8bf movsd xmm0,[rax]      ; delta
                 0x42a8d1 call 0x4b0f20          ; 实例绑定（panic 串里带类名）
                 0x42a914 call *GOT 0x9ba898     ; ⇒ 0x3a5760
④ GraphwarRootNode::process(delta)   = <GraphwarRootNode as INode>::process
   x86 0x3a5760（FDE 0x3a5760..0x3aa696；arm64 0x39c8a0 / 16984 B）
     0x3a6a16/0x3a6a23  cmp dword [root+0x90],3 / [root+0xa0],3   ；两个门（字段语义未解）
     0x3a6a30  rbx = [root+0x1668]                ; Rc<RefCell<GraphwarBackend>>
     0x3a6a4e  call *GOT 0x9ba938                 ; ⇒ GraphwarBackend::process
⑤ GraphwarBackend::process   x86 0x515dc0
     0x515dd1  cmp qword [rdi+0x1e0],0 ; je 出   ; Option<GraphwarGameClient> 为空就不往下走
     0x515de3  cmp dword [r12],2 ; je 0x515df5   ; mode==2 ⇒ 跳过 ReplayPlayer
     0x515df0  call 0x3d7380                     ; ReplayPlayer::process
     0x515df8  call *GOT 0x9bc468                ; ⇒ **GraphwarGameClient::process**
⑥ GraphwarGameClient::process   **x86 0x518400**（FDE 0x518400..0x518527，0x127 B；表记 0x130）
⑦ 泵：GraphwarEventHandler::process_events   x86 0x3d3630（arm64 0x486970，114 个 bl 站点里的 1 个）
```

配套（都在同一条链上，逐条可复算）：

| 地址 | 名字 | 怎么钉住的 |
|---|---|---|
| `0x518400` | `GraphwarGameClient::process` | 本文 §48.1 四条 |
| `0x515dc0` | `GraphwarBackend::process` | `fixtures/name_to_addr.tsv`（79:51）+ `src/graphwar_backend.rs` |
| `0x3a5760` | `GraphwarRootNode::process`（= `INode::process` 的虚函数体） | 56 个 Location 锚（`fixtures/name_to_addr.tsv` 第 38 行）；arm64 名 `<… as INode>::process` 0x39c8a0 |
| `0x519450` | `GraphwarTickHandler::get_time_to_tick` | arm64 名（`tools/arm64_sym.py find get_time_to_tick`）＋ `src/graphwar_tick_handler.rs` 的字段表 |
| `0x518240` | `GraphwarGameClient::tick` | `fixtures/name_to_addr.tsv`（139:41，消去法唯一） |
| `0x3d3630` | `GraphwarEventHandler::process_events` | `fixtures/name_to_addr.tsv`（`src/graphwar_event_handler.rs:467`）；arm64 0x486970 同形 |
| `0x46aa50` | `get_module::<GraphwarTickHandler>` | `src/graphwar_module_container.rs` 的槽表（`get: 0x46aa50`） |

### 48.3 `0x518400` 的逐指令读法（x86 全文 + arm64 命名对照）

x86（`tools/addr_probe.py dis 0x518400`，节选；`self` 在 `rdi`）：

```text
51840b  mov  r15,[rdi+0x40]        ; r15 = Rc<RefCell<容器>> 的 RcBox
51840f..51842c  RefCell::borrow    ; cmp isize::MAX → 越界 panic(130:86)；[r15+0x10] += 1
518430  lea  rdi,[r15+0x18]        ; &容器数据
518434  call 0x46aa50              ; get_module::<GraphwarTickHandler>()（返回 Rc<RefCell<..>>）
51843c  test rax,rax ; je panic    ; unwrap（130:41）
51844c  dec  [r15+0x10]            ; drop 外层 Ref
518450  add  r14,0x18              ; r14 = tick handler 数据（RefCell value）
518458  mov  r13,[GOT 0x9baf38]    ; ⇒ 0x518240 GraphwarGameClient::tick
51845f  mov  rbp,[GOT 0x9baef8]    ; ⇒ 0x3d3630 GraphwarEventHandler::process_events
518470  cmp  qword [r12+0x10],0 ; jne panic(132:28)     ; 循环头：RefCell::borrow_mut
518478  mov  qword [r12+0x10],-1   ;   （borrow 标志置 -1）
518484  call 0x519450              ;   GraphwarTickHandler::get_time_to_tick()
518489  inc  qword [r12+0x10]      ;   （解借用）
51848e  cmp  edx,0x3b9aca00        ;   返回的 Duration.nanos == 1e9 ？ ⇒ **哨兵 = "欠一个 tick"**
518494  jne  5184a3                ;   不欠 ⇒ 出循环
518496  mov  rdi,rbx ; call r13    ;   ① GraphwarGameClient::tick()
51849c  mov  rdi,r15 ; call rbp    ;   ② GraphwarEventHandler::process_events()   ← **事件泵**
5184a1  jmp  518470                ;   回到循环头（一帧欠多个 tick 时在这里追赶）
```

arm64 同形（`llvm-objdump`，**被调者全有真名**，等于给 x86 那段当注解）：

```text
40ac38  bl  <GraphwarModuleContainer::get_module>            ; 0x4a0ab4
40ac40  cbz x0 → unwrap_failed
40ac70  bl  0x40b298 <GraphwarTickHandler::get_time_to_tick>
40ac78  cmp w1,w22 (=0x3b9aca00) ; b.ne 0x40ac9c（出循环）
40ac8c  bl  0x40a9bc <GraphwarGameClient::tick>
40ac94  bl  0x486970 <GraphwarEventHandler::process_events>   ; rdi = self+8
40ac98  b   0x40ac60                                          ; 循环
```

Windows 同形（`tools/pe_dis.py dis 0x133390`，节选）：`call get_module` → `call get_time_to_tick` →
`cmp edx,0x3b9aca00` → `call GraphwarGameClient::tick` → `call GraphwarEventHandler::process_events` → 回循环头。
三份构建（Linux x86-64 / Windows x86-64 / Android arm64）**形状一致**。

**`delta` 参数没被用**：x86 全文不读 `xmm0`、arm64 全文不读 `d0` ⇒ 定步的时基是
`GraphwarTickHandler` 里的**墙钟**（`std::time::Instant::now`，0x8f3a10），不是引擎给的 delta。

**`get_time_to_tick` 的哨兵**：它返回 `Duration`（`rax`=秒，`edx`=纳秒）。两条"欠账"路径
（x86 `0x5194f3` / arm64 `0x40b354`）把纳秒写成 **`1_000_000_000`**（合法 `Duration` 不可能出现的值）
⇒ 调用方的 `cmp edx,0x3b9aca00` 就是"该 tick 了"。一个 tick = `0xfe502a` = **16,666,666 ns = 1/60 s**
（同常量在 `GraphwarTickHandler::tick` 0x519840 的加法里）。

### 48.4 运行时（frida，两次独立运行）：`process` **每帧 1 次**，泵 **60 Hz**

工具：`tools/frida_process_chain.js` + `tools/frida_process_chain.py`（本轮新增，**只读**，
`Interceptor.attach` 记「每秒次数 / 线程 id / 返回地址」）。跑法见 §48.8；
构建 = `.reference/game/libgraphwarrust.so`（sha256 `9a538115…bed187`，与逆向目标逐字节相同）。

**一段实测（对局中，1 s 窗口；`tid` 16 = 引擎主线程，293 = `game_server_thread`）**：

| 钩子（RVA） | 次数/秒 | 线程 | 返回地址（= 调用点） |
|---|---|---|---|
| `0x3a5760` `RootNode::process` | **52** | 16 | `0x42a91a`（= gdext typed vcall 里 `call *GOT 0x9ba898` 的下一条） |
| `0x515dc0` `Backend::process` | **52** | 16 | `0x3a6a54`（= `0x3a6a4e` 的下一条） |
| `0x518400` `GameClient::process` | **52** | 16 | `0x515dfe`（= `0x515df8` 的下一条） |
| `0x518240` `GameClient::tick` | **60** | 16 | `0x51849c`（= process 循环体内） |
| `0x3d3630` `process_events` | 120 | 16:60 / 293:60 | 客户端 `0x5184a1`（= 泵调用点）/ 服务端 `0x451be5` |
| `0x519450` `get_time_to_tick` | 292 | 16:112 / 293:180 | `0x518489`(112) / `0x451ba8`(120) / `0x4524df`(60) |

三条结论（都不依赖我的算式，直接读表）：

1. **`process` 与帧回调 1:1**：`RootNode::process = Backend::process = GameClient::process = 52`，
   **14 个对局窗口里 14 个逐秒相等**（只有切关窗口 `seq 14` 不等 —— 那一秒是
   `wait_for_players` 的忙等在推 `process`，见下）。返回地址只有 `0x515dfe` 一个
   ⇒ **每帧一次、且只从 `GraphwarBackend::process` 进来**。
2. **泵是 60 Hz 定步，不是帧率**：帧 52/s（`root_iv` 均值 19.2 ms）时 `tick` 仍 **60/s**；
   另一轮帧 82/s 时 `tick` 也是 60/s。客户端 `get_time_to_tick` = `112 = 52 帧 + 60 个 due tick`
   ——正是"每帧进循环 1 次 + 每个到期 tick 再判 1 次"的算术。稳态窗口 `tick` 落在 **59–61/s**
   （`seq 19–28`，均值 60.0）；两个掉帧窗口（`seq 16/18`，帧 33–34 fps、平均 29 ms/帧）是 **57/62**，
   差的那几拍就是"tick 只能在 `process` 里补"的直接后果。
3. **线程归属**：客户端这条链全程在引擎主线程；多出来的 180 次/秒 `get_time_to_tick` 与 60 次/秒
   `process_events` 来自 `game_server_thread`（`0x4500c0`，它自己也有一个同样的定步循环）。

**主菜单阶段**（同一轮，前 14 个窗口）：`RootNode::process = Backend::process`（≈100/s），
`GameClient::process` / `tick` / `process_events` / `get_time_to_tick` **全 0**
—— 因为 `[backend+0x1e0]`（`Option<GraphwarGameClient>`）为空，与 `0x515dd1` 那条 `je` 一致。

**另一个调用者**（非每帧）：进对局前的准备阶段，`0x516fd0`（arm64 名 `wait_for_players`）里
`call rbp`（rbp = `[GOT 0x9bc468]`）+ `sleep(Duration::new(0,1_000_000))`（`0x517189` 置 `rdi=0`、`0x51718d` 置 `esi=0xf4240`，`0x517192` 调 GOT 槽 `0x9bbcf8` → `0x906f70`；1 ms）
组成忙等循环，把 `process` 拉到 110/s（实测该窗口 `GameClient::process n=127`，站点 `0x51718b:110`）。

**调用栈**（frida `Backtracer.FUZZY`，在 `0x518400` 入口抓，`libgraphwarrust.so` 内一律 RVA）：

```text
0x515dfe  ← 0x3a6a54  ← 0x42a91a  ← 0x3aaa1c  ← Graphwar.x86_64+0x1345ef9  ← libc.so.6+0x10079d  ← …
（Backend::process）（RootNode::process）（typed vcall 0x42a8a0）（shim 0x3aa9a0）（引擎，符号已 strip）
```

### 48.5 ③ `KernelBus::pump` 应该挂在哪（结论）

**挂在 `0x3d3630`（`GraphwarEventHandler::process_events`）的位置**，也就是：

```text
GraphwarGameClient::process(delta):            // 0x518400，每帧一次（引擎 _process 推）
    let tick = modules.get_module::<GraphwarTickHandler>();
    loop {
        if !tick.get_time_to_tick().is_overdue() { break }   // 0x519450，nanos==1e9 哨兵
        self.tick();                                          // 0x518240
        <事件泵>();                                            // 0x3d3630  ← **pump 挂这里**
    }
```

四条要点（每条都能指回上面）：

1. **不是"每帧直接 pump"**：泵在 **60 Hz 定步循环**里（`0x5184a1`），帧率 50–82 fps 时泵仍是 60 Hz。
2. **要有追赶（catch-up）**：一帧欠 N 个 tick 就转 N 圈（`0x5184a1 jmp 0x518470`）；不能"每帧补一次"。
3. **时基是墙钟**：`Instant::now()`（`0x8f3a10`），不是引擎的 `delta`（`process` 两架构都不读 delta 寄存器）。
   ⇒ 我们那边 `KernelBus` 需要的时钟应当是同一种"墙钟 + 1/60 s 累加器"，`src/graphwar_tick_handler.rs`
   的 `get_time_to_tick()` / `NANOS_PER_TICK` 已经是这套（只差"谁来转这个循环"）。
4. **挂载点必须与 `tick` 同一个循环体、同一线程**：`tick`（发 `TickEvent`/`TickRequest`）与泵的先后顺序是
   **tick 先、泵后**（`0x518499` → `0x51849f`）；顺序反了会让本 tick 产生的事件晚一个 tick 才被订阅者看到。

### 48.6 我们要改的清单（3 处，全部在禁区内或待后续轮）

| # | 位置 | 改什么 | 为什么现在没改 |
|---|---|---|---|
| 1 | `src/graphwar_game_client.rs` | 加 `process(&mut self, _delta: f64)`：照 §48.3 的循环，内部调 `graphwar_tick_handler::get_time_to_tick` + `tick()` + 事件泵回调 | 本任务允许改的文件不含它（`src/game.rs`、`client/src/**` 同理） |
| 2 | `src/_scaffold/root_wiring.rs` | 给 `KernelBus` 加 `drive_frame()`（= 上面那个循环的宿主：`while overdue { tick_handler.tick(); bus.pump(); }`） | 本轮只允许**改注释**；已在 `KernelBus::pump` 的 doc 里写清位置与频率 |
| 3 | `client/src/**`（播放屏那一帧） | 在 `_process(delta)` 里调 2 的 `drive_frame()`，**删掉**现在两处代偿（`set_ring` / `id ≥ 1000 ⇒ set_entity_look`） | `client/src/**` 是禁区 |

⇒ 结论同 §47.4 的最后一格：**通道已经通了，缺的是"每帧推一次"的宿主**；宿主就是 `0x518400`，
它的**泵挂在 60 Hz 定步循环里**，不是每帧直挂。

⚠ **本轮连"注释版"的第 2 处也没落**：`tools/coverage_matrix.py --check` 把 `src/` 全树的 sha256
记在 `docs/coverage-matrix.tsv` 里 ⇒ **只要动 `src/` 任何一个字节**（包括注释）就必须重跑
`coverage_matrix.py` 并一起提交那两份生成物，而它们不在本任务允许改的文件里。所以本轮把"驱动方式"
整段写在这里（+ `docs/02` §36），代码侧留给下一轮**连同 `process` 实现一起**落。

### 48.7 仍是推断 / 未知（诚实清单）

| # | 项 | 档位 | 缺什么 |
|---|---|---|---|
| 1 | `0x3a5760` 里 `[root+0x90]`/`[root+0xa0] == 3` 两个门控什么 | **未知** | 只观测到"等于 3 才往下"，没有把两个字段的写点解出来；实测路径上恒成立（`Backend::process` 与 `RootNode::process` 逐秒相等） |
| 2 | `get_time_to_tick` 用 `nanos==1e9` 当哨兵的**源码写法** | **推断** | 反汇编只有"两条欠账路径返回 1e9"这一条观测；源码里更像 `Option<Duration>`/`bool` 两种写法之一，未定 |
| 3 | `GraphwarRootNode::process` 的 `_process` 是否受 `process_mode`/暂停影响 | **未知** | 只观测到"主菜单与对局中都每帧被调"；没测暂停/切后台 |
| 4 | `0x42a8a0` 里 `call 0x4b0f20` 的具体语义（实例绑定） | **推断** | panic 串写着「attempted to access a non-current mutable borrow of type: `graphwarrust::graphwar_root_node::GraphwarRootNode`」⇒ 是 gdext 的实例绑定；未逐条读 |
| 5 | 引擎侧（`Graphwar.x86_64`）调用点 | **未知（符号已 strip）** | 栈上是 `Graphwar.x86_64+0x1345ef9`，只有偏移；要指到 `SceneTree::process`/`Main::iteration` 得先给 Godot 二进制做函数边界 |
| 6 | `delta` 从不被用是否也适用于 `EntityDrawer::process` 等其它节点 | **未知** | 本任务只逐条读了 `0x518400` |

### 48.8 复现（全部可原地复跑）

```text
# ① 身份（静态）
$PY tools/addr_probe.py dis  0x518400        # x86 全文：循环头 + 两个 call + 哨兵比较
$PY tools/addr_probe.py callers 0x518400     # call rel32 0；GOT 槽 0x9bc468 两个站点（0x515df8 / 0x517000）
$PY tools/addr_probe.py locs 0x518400        # 3 个锚，全落 src/graphwar_game_client.rs
$PY tools/arm64_sym.py dis 0x40ac00 --n 0x160   # 需 OBJDUMP=llvm-objdump（GNU objdump 不解 arm64）
$PY tools/pe_dis.py dis 0x133390            # Windows 同名同形（ImageBase 0x180000000，这里印的是 RVA）
$PY tools/pe_dis.py at 0x134690             # ⇒ GraphwarEventHandler::process_events

# ② 运行时（真游戏 + frida；本机必须 Popen+attach，spawn 会把游戏挂死）
$PY tools/frida_process_chain.py --out .agent-work/run/process_chain.jsonl --menu 5 --match 10
#   stderr 每秒一行：[tally NN] dt=… RootNode::process n=… Backend::process n=… GameClient::process n=…
#   JSONL 里还有每个钩子的线程与返回地址；--extract 可摘成入库小样本（本轮**不**入库，运行时产物）

# ③ 回归
cargo test --offline          # 1631（本任务不改 src/ 逻辑，只加注释）
$PY tools/check_doc_refs.py   # rc=0
```

## 49. `EntityDrawer` 的门控从「`prep` 近似」换成真查询：`get_alive`(0x454950) + `is_on_turn`(0x462b50)（2026-11，任务 46）

**一句话**：原版 `EntityDrawer::draw`（x86 `0x4b2890`）画谁不画谁，由
`LifeManager::get_alive`（x86 **`0x454950`**）与 `TurnManager::is_on_turn`（x86 **`0x462b50`**）
两个查询决定。本轮把两个函数的**语义逐条读出来**——`get_alive` 读的是第一张生命表的
状态字节（`1` 活 / `0` 死 / `2` 查不到），`is_on_turn` **既不是**"当前回合方"**也不是**
"本回合已开火"，而是 **`id ∈ 当前士兵集合 ∪ 本回合玩家集合`**——并在 `EntityDrawer`
的节点壳里接上**真查询**：从 `KernelBus` 的容器里 `get_module` 取回两份 manager
（`0x46c2c0` / `0x46b740`），`_draw` 逐 id 调它们。**拿不到 manager / 开关关掉 /
位置表为空**时，门回落上一轮的 `prep` 成员近似（一条没删）。`entity_drawer_check`
**236 → 292**（既有 236 条一条没改）。

### 49.0 两个门控的语义（任务书 ① 的两句话 + 证据档）

| 门 | 函数（vaddr / FDE / 大小） | 语义（`观测`） | 任务书里的猜想 | 证据档 |
|---|---|---|---|---|
| 1 | `GraphwarLifeManager::get_alive` **`0x454950`**（`0x454950..0x454b32`，482 B） | 按 `u32` id 查**第一张表**（`+0x18`）里的 8 字节值，返回**值里的第 1 个字节**；查不到**返回 `2`**。`1` = 活、`0` = 死、`2` = 查不到。**不读**排队死亡表（`+0x48`） | "是活着还是未被排队死亡？" ⇒ **前者**：读的只是 `set_alive` 无条件写的那张表，排队死亡表只有 `mode == 1` 才写、`get_alive` 从不碰 | **观测** |
| 2 | `GraphwarTurnManager::is_on_turn` **`0x462b50`**（`0x462b50..0x462c07`，183 B） | **`id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`**：先查 soldiers（`0x462b64` 取 / `0x462b85` 比），不中再查 players（`0x462bac` 取 / `0x462bd5` 比），命中返 `1`，都不中返 `0`（`0x462bfe xor ebx,ebx`） | "是当前回合方，还是本回合已开火？" ⇒ **都不是**：是**两个集合的成员判定**；玩家 id 本身也在集合里 | **观测** |
| 门在 `draw` 里怎么用 | `0x4b3199 call get_alive` → `0x4b32e2 test r14b,r14b` / `0x4b31ac call is_on_turn` → `0x4b34c3 test bl,bl`；两处 `je 0x4b37f0`（循环尾） | 两个门**同时为真**才画。门 1 判的是**整字节非零**（`2` 也算过），与 `turn_manager` 轮转那条 `0x463fbb test $0x1`（`2` 不算活）**不是同一条判据** | — | **观测** |

`get_alive` 的指令级证据（x86 2026-08-28，`addr_probe.py dis 0x454950`）：

```text
0x4549a9  mov   r14b, 2              ; 查不到时的默认返回值 = 2
0x4549ac  cmp   qword [r12+0x30],0   ; 第一张表的 len（空表快路径 0x454a62）
0x4549c2  call  0x47dec0             ; hash(id)，桶在 +0x18 / +0x20 / +0x38
0x454a5c  movzx r14d,[rcx+r8*8-4]    ; 命中 ⇒ 取"值"的第 1 个字节
（对照 0x454b40 set_alive：0x454b9f `lea rdi,[rbx+0x18]` **无条件**写第一张；
  0x454bb9 `cmp r14d,1` / 0x454bc7 `call 0x442330` 才碰 +0x48 那张 ⇒ get_alive 不读它）
```

`is_on_turn` 的指令级证据（`addr_probe.py dis 0x462b50`）：

```text
0x462b64  call 0x463460          ; GraphwarTurnManager::get_current_turn_soldiers → Vec<u32>
0x462b85  cmp  [rdi+rcx], ebx    ;   id == soldiers[i]？
0x462bac  call 0x463340          ; GraphwarTurnManager::get_current_turn_players → Vec<u32>
0x462bd5  cmp  [rdi+rcx], ebx    ;   id == players[i]？
0x462bde  mov  bl, 1             ; 命中
0x462bfe  xor  ebx, ebx          ; 两个集合都不中
```

两个 getter（`0x463460` / `0x463340`）只是 `Mutex` 锁住 `TurnData` 后转发给
`GraphwarTurnData::get_current_turn_soldiers`（**`0x4628d0`**）/ `get_current_turn_players`
（**`0x4627c0`**）；这两个函数按 `TurnData[+0x58]`（回合模式位）分两支（同一个函数里
两条生成不同形状的代码，不是两个函数）：

| `TurnData[+0x58]` | players 集合 | soldiers 集合 | 证据 |
|---|---|---|---|
| `== 0`（顺序回合） | **单元素**：玩家表 `[+0x8]` 那个 `Vec` 的第 `[+0x18]` 个（当前玩家） | **单元素**：该玩家 entry 的 `soldiers[cursor]` | `0x462846`–`0x46286f` / `0x4629de`–`0x462ab0` |
| `!= 0`（同时回合） | 玩家表 `[+0x28]` 哈希表的**全部键**（`0x4627e9`–`0x462844`；collect 适配器 `0x46282c call 0x3c03b0`，取键在 `0x3c0484 mov eax,[r13+rax*8-0x28]`） | 每个 entry 的 `soldiers[cursor]`（`0x46290b`–`0x4629d3`；`0x4629bc mov ebx,[rax+rdi*4]`，空 `Vec` 在 `0x46299f` 跳过） | 同上 |

⇒ **`is_on_turn` 的真值表随回合模式变**：同时回合下"所有登记玩家 + 每个玩家的当前士兵"都为真；
顺序回合下只有"当前玩家 + 它当前的那个士兵"为真。**本仓库的 `TurnManager` 是"每玩家一个游标"
那张表**（= 同时回合的数据形状），没有 `+0x58` mode 字段、也没有顺序回合的"当前玩家游标"
⇒ 本层实现的是**同时回合那一支**，在 `SequentialTurns` 下是原版的**超集**（见 §49.5 第 1 条）。

### 49.1 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/graphwar_life_manager.rs` | 改（+1 个纯函数 +1 条单测） | 新增 `is_drawable_alive_byte(state) = state != 0`：把 `draw` 门 1 的 `0x4b32e2 test r14b,r14b` 落成代码，并在文档里写清它与 `is_alive_byte`（`& 1`）**不是同一条判据** |
| `src/graphwar_turn_manager.rs` | 改（+3 个查询方法 +3 条单测 + 模块文档 §6） | `get_current_turn_players`（`0x4627c0`）/ `get_current_turn_soldiers`（`0x4628d0`）/ `is_on_turn`（`0x462b50`），全部只读；模块文档 §6 记两支语义 + 本层的缺口 |
| `src/_scaffold/entity_drawer_class.rs` | 改 | ①`GateManagers`（两个 `Rc<RefCell<…>>`）+ `passes()`；②导出开关 `gate_query_enabled`（默认 `true`）；③`rings_for_frame` 走真查询 / 回落 `prep` 两支；④`kernel_clock()`（`V` 取 tick handler）；⑤14 个 `gate_*` `#[func]`；⑥文件头对照表 / 契约补行 |
| `client/tools/entity_drawer_check.gd` | 改（**既有 236 条一条没删**） | 新增第 18 组（门控，**+56** 条：14 条方法存在性 + 3 条写表 + 39 条断言） |
| `docs/16-client.md` | +本节 | — |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑 | `src_fns` / `src_tree_sha256` 跟着涨（2665 → **2689** 条 `fn`：14 个 `gate_*` + `kernel_clock` + `GateManagers::passes` + turn_manager 3 个 + life_manager 1 个） |

❌ **没动**：`src/entity_drawer.rs`（算术一行没改）、`src/game.rs`、`client/src/**`、`dispatch/`、
`fixtures/guardrails.json`、`src/_scaffold/root_wiring.rs`、别的 `*_class.rs`。

### 49.2 怎么接的（**几行、读什么**）

`_draw` 的循环源仍是 [`rings_for_frame`]，只在**门**这一处分了两支（`entity_drawer_class.rs`，
`grep gate_source` 定位）：

| # | 位置 | 读什么 | 行数量级 |
|---|---|---|---|
| 1 | `GateManagers::passes(id)` | `life.borrow().get_alive(id_u32)` 过 `is_drawable_alive_byte`；再 `turn.borrow().is_on_turn(id)` | ~12 行（含文档） |
| 2 | `gate_attach()` / `gate_detach()` | `KernelBus → wiring() → life_manager() / turn_manager()`（= 原版 `0x4b2b28` 那段 `get_module` 的类型版） | ~20 行 |
| 3 | `rings_for_frame()` | 表非空时：**attach 过 + 开关开** ⇒ 逐 id 调 `passes`；否则逐 id 看 `prep` 成员 | 改 ~20 行 |
| 4 | `kernel_clock()` | 真查询那一支的 `V` = `get_fractional_tick`（原版 `0x4b2e10`），经 `KernelBus` 取 | ~6 行 |
| 5 | 14 个 `gate_*` `#[func]` | 观测口 9（`available` / `enabled` / `set_enabled` / `source` / `queried` / `alive` / `on_turn` / `current_players` / `current_soldiers`）+ 生产者 5（`attach` / `detach` / `set_alive` / `set_turn` / `advance_turn`） | ~150 行（含文档） |

**和原版的差别（写清）**：

* **manager 怎么拿到**：原版 `draw` 里 `[root+0x1668] → backend+0x220 → 模块容器 → get_module`
  （`0x4b2b28`，Life `0x46c2c0` / Turn `0x46b740`）。本层没有那条对象图，改从
  `_scaffold::root_wiring::KernelBus` 的容器里**按类型取回**（仍是同一次 `get_module`，
  取回的是容器里那一份 `Rc`）⇒ **我方接线差异**，不是"从根节点取回来的那一份"。
* **开关**：原版没有。`gate_query_enabled`（默认 `true`）只是"允许走真查询"；
  **真正决定的是 `gate_managers` 是否为 `Some`**。默认 `None` ⇒ 门回落 `prep`，
  **与上一轮逐字相同**。理由：播放屏（`client/src/**`，禁区）还没有把生命/回合状态喂进容器，
  一把默认接上会让准备圈少东西（`AGENTS.md` 合并纪律 3b 记过同类事故）。
* **`V` 与 `base`**：真查询那一支 `V` 走 `get_fractional_tick`（原版同源），`base` 仍只由
  `set_ring_base` 给（`map[i]` 来源仍 `未知`，§47.6 第 4 条没变）。

### 49.3 headless 断言（`client/tools/entity_drawer_check.gd` 236 → **292**，+56）

第 18 组把整条门控**真跑一遍**（新实例、真 manager、真 `_draw`；实体 id 取 10/11/12，
另加玩家 id 9001 本身）：

| 组 | 断言 | 实测（headless 输出） |
|---|---|---|
| 0 | 14 个 `gate_*` 方法存在 | 全在 |
| 1 | 没 attach ⇒ `gate_available() == false`、`gate_source() == "prep"`、开关默认 `true` | 是 |
| 2 | 位置表 3 条 + 准备态 3 条 ⇒ **拿不到 manager 时三具全画按 `prep`**（回落断言） | `[10, 11, 12]` |
| 3 | attach 成功；`set_alive` 后 `gate_alive(10)=1 / (11)=0 / (99)=2` | 是 |
| 4 | `set_turn(9001,[10,11,12])` 后 `get_current_turn_soldiers() = [1,3,10]`（演示玩家的 1/3 + 新的 10）、`get_current_turn_players() = [1,2,9001]`；`is_on_turn(10)=true / (11)=false / (9001)=true` | 是（集合里**有演示玩家**，所以断言用 `has` 而不是逐元素相等） |
| 5 | **活着+轮到 ⇒ 画**；**死了 ⇒ 不画**；**活着但没轮到 ⇒ 不画** | 第一帧只画 `[10]`（3 段弧） |
| 6 | **门控输入变化 ⇒ 下一帧跟着变**：`gate_advance_turn(9001)`（跳过死的 11）⇒ 当前 12 | 只画 `[12]` |
| 7 | **门 1 判整字节**：把玩家 id 9001 放进位置表（`get_alive == 2`、`is_on_turn == true`） | 画 `[12, 9001]` |
| 8 | **manager 不可用 ⇒ 回落 `prep`**（`gate_detach`） | `gate_source=prep`，画 4 个 `[10,11,12,9001]` |
| 9 | **开关关掉 ⇒ 回落 `prep`**；再打开 ⇒ 回到门控 | 关：4 个；开：`[12,9001]` |

`ok()` 计数：新增 **56** 条（14 条方法存在性 + 3 条写表 + 39 条断言），既有 236 条**一条没改**。

### 49.4 验收（本节实测，命令都能原地复跑）

| 命令 | 本轮 | 改前（同一条命令 / 同一个 `CARGO_TARGET_DIR`） |
|---|---|---|
| `cargo test --offline` | **1635**，全绿 | **1631**（+4：life_manager 1 条、turn_manager 3 条） |
| `cargo test --offline --features gdext-bindings` | **1734**，全绿 | 同一构建目录实测 **1730**（用 `--skip` 把 4 条新单测滤掉） |
| `python3 tools/coverage_matrix.py --check` | **OK** | OK |
| `python3 tools/check_doc_refs.py` | **OK**（rc=0） | OK |
| `entity_drawer_check.gd` | **292 passed / 0 failed** | **236 / 0** |
| `assemble_check.gd` | **217 / 0** | 217 |
| `plane_on_screen_check.gd` | **96 / 0** | 96 |
| `obstacle_drawer_check.gd` | **116 / 0** | 116 |
| `function_drawer_check.gd` / `draw_classes_check.gd` / `curve_on_screen_check.gd` | **132 / 235 / 96**，全 0 failed | 同 |
| `base_classes_check.gd` / `signal_classes_check.gd` / `gdext_check.gd` | **117 / 155 / 24**，全 0 failed | 同 |
| `selftest`（`-- --selftest`，四前置齐） | **714 passed / 0 failed / 1 skipped** | 714 / 0 / 1 |

**三条驱动轴**（与客户端无关：改的是 `_scaffold` 的节点类 + manager 的只读查询，
`src/game.rs` 一行没动）：

```text
replay_attrib --drive fire  --policy default : 内容命中 647 / 1080
replay_attrib --drive batch --policy default : 内容命中 647 / 1080
batch_conv --policy strict                   : 种类序列 1075 / 1080；内容命中 637 / 1080（变好 128 批 / 变差 0 批）
```

⚠️ **口径**：护栏记的是 647/1075、647/1075、637/1075（分母 1075）；本轮输入目录是
`.reference/replays/gw2-replays-snapshot/replays`（403 个文件、读失败 117 ⇒ 286 份可读），
跑出 **1080** 个结算批 —— **分子逐条相同**（647 / 647 / 637，种类序列 1075），分母差 5 是
输入集合不同，不是回归（同 §46.4 的记法）。

### 49.5 仍是推断 / 未知（诚实清单）

| # | 项 | 档位 | 缺什么 / 影响 |
|---|---|---|---|
| 1 | **`is_on_turn` 的回合模式分支** | **已知差异** | 二进制按 `TurnData[+0x58]` 分顺序/同时两支；本层只有同时回合那一支（每玩家一个游标）。⇒ 在 `SequentialTurns` 下原版只让"当前玩家 + 其当前士兵"为真，本层会把**所有**玩家的当前士兵都判真。缺：`+0x58` mode 字段与它的写者（`set_turn_mode` `0x462d20` / `get_turn_mode` `0x462c10` 未接）+ 顺序回合那条"当前玩家游标"（`[+0x8]/[+0x10]/[+0x18]`） |
| 2 | **门仍然默认走 `prep`** | **我方接线（有意）** | `gate_managers` 默认 `None`；要 `gate_attach()` 才真查。缺：播放屏侧把生命/回合状态喂进容器（`client/src/**` 是禁区）⇒ 默认画面与上一轮**逐字相同**，不能写成"门控已复原到画面" |
| 3 | `prep` 成员 ≈ 门的**等价性** | **推断**（原 §46.5 第 1 条，未变） | 回落分支仍用"`prep` 成员 = 两个门同时为真"这条我方定义；要证它得让播放屏的生产者接进来 |
| 4 | manager 的**取回路径** | **我方接线差异** | 原版 `root+0x1668 → backend+0x220 → 容器`；本层 `KernelBus`（thread-local）→ 同一个 `RootWiring` 容器 ⇒ 类型与实例同一份，**对象图不同** |
| 5 | `get_alive == 2` 为什么在门里算"可画" | **未知** | `test r14b,r14b` 只说"非零就过"；"查不到"的实体（未上场士兵 / 靶子 / 别的实体）该不该画，`draw` 的其余控制流还没解完 → 本层照二进制实现，**不替它加 `& 1`** |
| 6 | `V`（真查询那一支） | **推断** | 用 `get_fractional_tick`（`0x519530`）同源，但容器里 tick handler 的基准是 `(0,0)`（epoch）⇒ 角度不可用；验收用 `kernel_set_clock(0)` 摆时钟（**我方接线口**） |
| 7 | `base`（`map[i]`） | **未知**（未变） | 仍由 `set_ring_base` 给；真查询那一支 `prep` 里没有的实体 `base = None` |

### 49.6 复现（干净树）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target46
cargo test --offline                                     # 1635，全绿
cargo test --offline --features gdext-bindings           # 1734，全绿
python3 tools/coverage_matrix.py                         # 改了 src/ 必须重跑生成物
python3 tools/coverage_matrix.py --check                 # OK
python3 tools/check_doc_refs.py                          # OK（rc=0）
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
grep -a -c gate_attach client/libgw2_rebuild.so          # 4（判据：.so 真的是新的）
"$GODOT" --headless --path client --import               # 解完资产必须再 import 一次
"$GODOT" --headless --path client --script res://tools/entity_drawer_check.gd   # 292 passed / 0 failed
```

**地址复算（三条，互不依赖）**：

```text
../.venv/bin/python tools/addr_probe.py dis 0x462b50   # is_on_turn：两个集合的并集
../.venv/bin/python tools/addr_probe.py dis 0x454950   # get_alive：默认 2、命中取值字节
../.venv/bin/python tools/addr_probe.py dis 0x4628d0   # get_current_turn_soldiers：两支 +0x58
```

## 50. `TurnData[+0x58]` 解开了：那是 `TurnMode` 字节；顺序回合分支「当前玩家 + 它当前那个士兵」（2026-11，任务 50）

**一句话**：46 号留下的"顺序回合那一支没建模"本轮补上。`TurnData[+0x58]` 是 **1 字节的
`TurnMode`**（`0` = `SequentialTurns`、`1` = `SimultaneousTurns`，判别值与变体名由 serde
`Serialize` 里那两条字面量钉住）；顺序支返回的是「**出场序表 `[current]` 那一个玩家**」+
「**它的 `soldiers[cursor]`**」，两个游标都由 `GraphwarTurnData::set_turn`（x86 `0x4638f0`）
写；本轮把模式、出场序表、当前玩家游标与 `set_turn` 全部建模进
[`TurnManager`]，`is_on_turn` 不再在 `SequentialTurns` 下多画。`entity_drawer_check`
**292 → 358**（既有 292 条一条没改）。

### 50.0 `TurnData[+0x58]` 是什么（任务书 ① 的答案）

**`TurnMode` 单字节**（`观测`）：

| 字节 | 变体 | 证据 |
|---|---|---|
| `0` | `SequentialTurns` | `0x4627e3` / `0x4628fc` `cmp byte ptr [rsi+0x58], 0` + `je` → **顺序支**（单玩家 + 单士兵）；serde `0x3cbf70` 的 `!= 1` 分支取 `'SequentialTurns'`（15 B，`0x1c18d5`） |
| `1` | `SimultaneousTurns` | 同一对 `cmp` 的 `!= 0` 走向（全玩家 + 各自当前士兵）；serde `0x3cbfcd cmp byte [r14],1` + `je` 取 `'SimultaneousTurns'`（17 B，`0x1c18e4`） |

指令级证据（x86 2026-08-28，vaddr）：

```text
0x462c10  GraphwarTurnManager::get_turn_mode
          0x462c4e movzx eax, byte ptr [r14+0x70]   ; r14 = ArcInner ⇒ data+0x58（Mutex 在 +0x10、data 在 +0x18）
0x462d20  GraphwarTurnManager::set_turn_mode
          0x462d6e mov   byte ptr [r14+0x70], sil   ; 写同一个字节
          0x462d9a movzx eax, byte ptr [r14+0x70] / 0x462dae call add_event
                                                    ; ⇒ 还把新值发一条事件（tag 0x2f = 47 = TurnModeInfo）
0x3cbf70  impl Serialize for TurnMode（serde derive 落在本模块）
          0x3cbfcd cmp byte ptr [r14], 1
          0x3cbfd3 lea rdx,'SimultaneousTurns' (ecx=0x11)
          0x3cbfe1 lea rdx,'SequentialTurns'   (ecx=0x0f)
0x1c18ad  'new_connection_event' / 'entity_removed_event' / 'SequentialTurns' / 'SimultaneousTurns'
          ↑ 四串连排；`GraphwarTurnManager::new` 0x4637fc 取的就是前两串（同模块 .rodata 簇）
```

**初值** = `0`（`SequentialTurns`）：**Windows 2.0.60** 同版本同名函数
`GraphwarTurnData::new`（RVA `0x4a6f0`）`mov byte ptr [rsi+0x58], 0`。ELF 侧的构造函数没有
单独定位（`TurnData` 在 `Arc<Mutex<…>>` 的分配路径里初始化）⇒ 这一条的证据档是
**观测（跨构建，同版本）**，不是 ELF 逐位。

**写者**（谁改模式）：`set_turn_mode` `0x462d20` 的三个调用族 ——

```text
0x3e41ae  远端事件处理器（graphwar_remote_event_handler，tag 47 TurnModeInfo）
0x4500c0  graphwar_game_server（房间模式变更）
0x476730  graphwar_game_state_manager（"无参翻转"：get_turn_mode → xor al,1 → set_turn_mode）
0x49ae2b / 0x4a6eb0 / 0x4a7e1d  其余三处（模块未归属，未逐条解）
```

`graphwar_level_manager` 里那份同名 `TurnMode`（关卡模式字节 `+0x3a`）判别值相同
（`SequentialTurns = 0`）—— 两侧互相旁证。Windows 符号里**只有**
`graphwar_turn_manager..TurnMode` 的 serde impl（`level_manager` 没有）⇒ **旁证**该类型
原本定义在 turn manager 模块，关卡那边是 `use` 过去的。

### 50.1 顺序回合那一支返回什么（任务书 ② 的答案）

| getter | 顺序支（`+0x58 == 0`）返回 | 指令 |
|---|---|---|
| `get_current_turn_players` `0x4627c0` | **单元素** = 出场序表 `[current]`：`[+0x8]` 指针、`[+0x10]` 长度、`[+0x18]` = **当前玩家游标**（`usize`）。表空 ⇒ **空 `Vec`** | `0x462846 mov rax,[rsi+0x10]` / `0x46284d je 0x462878` / `0x46284f mov rdi,[rsi+0x18]` / `0x462856 jae panic` / `0x462858 mov rax,[rsi+8]` / `0x46285c mov ebp,[rax+rdi*4]` |
| `get_current_turn_soldiers` `0x4628d0` | **单元素** = 玩家表里 `players[current]` 那条记录的 `soldiers[cursor]`；该记录不存在 ⇒ 空 `Vec`（**不换人**，不回落别的玩家） | `0x4629de`–`0x4629fc` 取同一个 id；`0x462a03` 玩家表空判；`0x462a6d` 查表；`0x462a9e`/`0x462aa7`/`0x462ab0`/`0x462ab4` = `soldiers[cursor]` |

**游标在哪 / 谁写**（`观测`）——`GraphwarTurnData::set_turn`（x86 **`0x4638f0`**，
`esi = player_id: u32`、`edx = soldier_id: u32`）：

```text
0x463957/0x463970  在出场序表里线性找 player_id（data+0x8 ptr / +0x10 len）
0x463a77/0x463a7a  命中第 rcx 个 ⇒ mov [rbx+0x30], rcx     ; rbx = ArcInner ⇒ data+0x18 = 当前玩家游标
0x463997/0x4639a3  未命中 ⇒ 追加到表尾（len+1），游标 = 新位置      ; 出场序 = **first-seen 顺序**
0x4639ab test r14d,r14d ; je 0x463a8b                      ; soldier_id == 0 走"删记录"
0x463a8b…0x463aaa  HashMap::remove(player)（0x486f20）      ; **整条记录删掉，但出场序表那一格不删**
0x463ba0 cmp [rax+rcx*4], r14d ; 0x463c5d mov [r13-8], rcx ; 士兵已在表里 ⇒ 游标 = 它的位置（去重）
0x463bc6 mov [rax+rbp*4], r14d ; 0x463bd2 mov [r13-8], rbp ; 否则追加，游标 = 新位置
0x463c09 lea rax,[r14+0x2c] / 0x463c17 call add_event       ; ⇒ 发 {player_id, soldier_id}（tag 0x2b = 43 = TurnInfo）
```

**喂它的人**：远端事件处理器 `0x3e2830` 的一支 —— `0x3e3131 mov ebp,[rbx+8]` /
`0x3e3134 mov r14d,[rbx+0xc]` / `0x3e3170 call 0x4638f0` ⇒ 载荷就是
`TurnInfo{player_id, soldier_id}` 那两个 `u32`。

⇒ **顺序回合的"当前玩家"= 最近一次 `TurnInfo` 公告的那个玩家**（不是轮转游标、不是 id 排序、
不是坐标）。"它的当前士兵"= 它最近一次被公告的那个士兵（表内去重后的位置）。

`handle_entity_removed_event`（`0x463580`）只删玩家表那条记录（`0x486f20` + 释放 `Vec`），
**不碰出场序表**（0x463580 体内没有对 `+0x8/+0x10/+0x18` 的写）⇒ 与 `set_turn(…, 0)`
是同一种不对称。

### 50.2 本轮动了哪些文件

| 文件 | 增/改 | 内容 |
|---|---|---|
| `src/graphwar_turn_manager.rs` | 改（`TurnMode` + `PlayerTurns::announce` + 4 个字段 + 8 个方法 + 8 条单测 + 模块文档 §7） | `TurnMode`（`byte()`/`from_byte`/`from_known_byte`）；`TurnManager` 加 `order`/`current`/`mode`/`sequential_fallback`；`turn_mode`/`set_turn_mode`/`set_turn`/`turn_order`/`current_player`/`sequential_state_available`/`sequential_fallback`/`set_sequential_fallback`；两个 getter 按 `+0x58` 分两支 |
| `src/_scaffold/entity_drawer_class.rs` | 改 | 8 个 `gate_*` `#[func]`（`turn_mode` / `set_turn_mode` / `announce_turn` / `turn_order` / `current_player` / `sequential_state` / `sequential_fallback` / `set_sequential_fallback`）+ 注释更新（`gate_current_*` 不再写死"同时回合那一支"） |
| `client/tools/entity_drawer_check.gd` | 改（**既有 292 条一条没删**） | 新增第 18b 组（**+66** 条：8 条方法存在性 + 58 条断言） |
| `docs/16-client.md` | +本节 | — |
| `docs/coverage-matrix.tsv` / `docs/149-coverage-matrix.md` | 重跑 | `src_fns` 跟着涨（+8 个 `fn`：7 个方法 + `PlayerTurns::announce`） |

❌ **没动**：`src/entity_drawer.rs`、`src/game.rs`、`client/src/**`、`dispatch/`、
`fixtures/guardrails.json`、`src/_scaffold/root_wiring.rs`、别的 `*_class.rs`、
`src/graphwar_level_manager.rs`。

### 50.3 怎么建模的（含**回落开关**，我方接线写清）

```text
TurnData[+0x8]  ptr  ┐
TurnData[+0x10] len  ├─→ TurnManager::order   （只由 set_turn 追加，first-seen 去重）
TurnData[+0x18] 游标 ───→ TurnManager::current
TurnData[+0x58] 字节 ───→ TurnManager::mode    （#[default] SequentialTurns，= 二进制初值 0）
玩家表 entry 的 soldiers[cursor] ──→ PlayerEntry.turns（同一个 PlayerTurns，announce 会去重+移游标）
```

| 决定 | 内容 | 为什么 |
|---|---|---|
| **`order`/`current` 只由 `set_turn` 喂** | `add_player`（我方的轮转模型入口，二进制没有这个函数）**不**碰它们 | 照二进制：出场序表唯一的写者就是 `set_turn`（`0x463997`）；`add_player` 填的是玩家表 |
| **回落开关** `sequential_fallback`（默认 `true`） | 顺序支拿不到"当前玩家"（`order` 空 / 游标越界，即还没人 `set_turn`）时，回落到同时支全集 = 46 号的旧行为；关掉则**逐字二进制**（空 `Vec`，`0x46284d je`） | `set_turn` 的真生产者（`graphwar_remote_event_handler` `0x3e2830`）本层还没接；一把关掉会让画面一具都不画（`AGENTS.md` 合并纪律 3b 记过同类事故） |
| **`TurnMode` 是新定义的一份** | `graphwar_level_manager` 里另有同名同判别值的一份（关卡 `+0x3a`），本轮**允许改的文件**不含那个模块 ⇒ 两份并存 | 合并类型要动禁区；Windows 符号（只有本模块带 serde impl）**旁证**原版只有一份 |
| **未知玩家按 `Team::One` 建记录** | 二进制的这条记录里**没有队伍**（队伍在 `player_manager`），本层把 `team` 挂在同一条 `PlayerEntry` 上 | 模型限制，**不是证据** |

### 50.4 headless 断言（`client/tools/entity_drawer_check.gd` 292 → **358**，+66）

第 18b 组（新实例、真 manager、真 `_draw`；位置表 10/11/12/14/9001/9002，生命 10 活 /
11 死 / 12 活 / 14 与两个玩家 id 查不到 = 状态 `2`）：

| 段 | 断言 | 实测（headless 输出） |
|---|---|---|
| 0 | 8 个 `gate_*` 方法存在 | 全在 |
| ① | 默认 `gate_turn_mode() == 0`（= `TurnData::new` 初值）、出场序表空、`gate_current_player() == -1`、`gate_sequential_state() == false`、回落开关默认 `true` | 是 |
| ① | **回落断言 A/B**：顺序支缺状态 ⇒ 回落到同时支全集（players 含 9001 与演示玩家 1；soldiers 含 12），`is_on_turn(12) == true` | 是 |
| ② | **原版语义**：关掉回落 ⇒ players/soldiers 都是**空集**（`0x46284d` / `0x4629e2`）、`is_on_turn(12) == false`、**一具都不画**（`pos_drawn_ids()` 空） | 是 |
| ③ | `set_turn_mode(1)` ⇒ 同时回合：players = 玩家表全部键；`set_turn_mode(2)` 被拒；`set_turn_mode(0)` 回顺序 | 是 |
| ④ | `set_turn(9001, 12)` ⇒ 出场序表 `[9001]`、游标 9001、players `[9001]`、soldiers `[12]`；`is_on_turn(9001/12)=true`、`(10)=false`、**`(演示玩家 1)=false`**（同时回合下它是 true ⇒ 收窄的判据）；画面只画 `[12, 9001]` | 是 |
| ⑤ | 再登记 9002 并 `set_turn(9002, 14)` ⇒ 出场序表 `[9001, 9002]`、游标换人、soldiers `[14]`、`is_on_turn(12)=false`；画面 `[14, 9002]` | 是 |
| ⑥ | `set_turn(9002, 0)` ⇒ players 仍 `[9002]`（出场序表不删）、soldiers **空**（记录被删）、`is_on_turn(9002)=true` 而 `(14)=false` | 是 |
| ⑦ | **宽窄对照（同一张表、同一套生命）**：顺序回合画 `[12, 9001]`；切同时回合画 **4 具** `[12, 14, 9001, 9002]`；切回顺序又只画 `[12, 9001]` | 是 |
| ⑦ | 状态齐了 ⇒ 回落开关关不关都不影响（仍 `[12, 9001]`） | 是 |

`ok()` 计数：新增 **66** 条（8 条方法存在性 + 58 条断言），既有 292 条**一条没改**。

### 50.5 验收（本节实测，命令都能原地复跑）

| 命令 | 本轮 | 改前（基线 `CG@65463cd`） |
|---|---|---|
| `cargo test --offline` | **1646**，全绿 | 1638（+8：turn_manager 8 条新单测） |
| `cargo test --offline --features gdext-bindings` | **1745**，全绿 | **1737**（同一个 `CARGO_TARGET_DIR`，用 8 个 `--skip` 把新单测滤掉实测） |
| `python3 tools/coverage_matrix.py --check` | **OK** | OK |
| `python3 tools/check_doc_refs.py` | **OK**（rc=0） | OK |
| `entity_drawer_check.gd` | **358 / 0** | 292 / 0 |
| `assemble_check.gd` / `plane_on_screen_check.gd` / `obstacle_drawer_check.gd` | **217 / 96 / 116**，全 0 failed | 同 |
| `function_drawer_check.gd` / `draw_classes_check.gd` / `curve_on_screen_check.gd` | **132 / 235 / 96**，全 0 failed | 同 |
| `base_classes_check.gd` / `signal_classes_check.gd` / `gdext_check.gd` | **117 / 155 / 24**，全 0 failed | 同 |
| `recovered_view_check.gd` / `spike_class_check.gd` | **57 / 23**，全 0 failed | 同 |
| `selftest`（`-- --selftest`） | **625 passed / 3 failed / 24 skipped** | **625 / 3 / 24（逐条相同）** |

⚠️ **selftest 的口径**：护栏记的是 714/0/1skip（那台机器 `rsc/` 资产与真回放目录齐全）。
本机缺这两样 ⇒ 24 条 skip（音频 / 回放 / 原版存档）与 3 条**既有**失败（Skins 页贴图、
`Cancel`/`Start` 按钮真帧宽度、皮肤层贴图）。这三条在**改前的干净树**上**逐条相同**
（同一个 `CARGO_TARGET_DIR` 同口径实测：549/3/26 是没编 `serve_match` 时的数，
补上 example 后就是 625/3/24）⇒ **本轮没引入新失败**。

**三条驱动轴**：本轮一行都没碰 `src/game.rs` / `src/entity_drawer.rs`（只改 turn_manager 的
只读查询与 `_scaffold` 的节点壳）⇒ 与 46 号同口径不变：`fire 647` / `batch 647` /
`batch_conv` 种类序列 `1075`、内容命中 `637`。

### 50.6 仍是推断 / 未知（诚实清单）

| # | 项 | 档位 | 缺什么 / 影响 |
|---|---|---|---|
| 1 | `set_turn` 发的那条事件的**包装层编码** | **推断** | tag 由 `0x7fff…ffff + 0x2c` 反推为 43（`TurnInfo`）、payload 两个 `u32` 观测；`add_event`（`0x3d3530`）内部未逐位解 |
| 2 | `+0x58` 的初值 | **观测（跨构建）** | ELF 侧 `GraphwarTurnData::new` 未单独定位；用的是 Windows 2.0.60 同版本同名函数（`0x4a6f0` `mov byte [rsi+0x58], 0`） |
| 3 | 出场序表的**其它使用者** | **未知** | 只观测到 `set_turn` 写、两个 getter 读 `[current]`；`next_turn`（`0x463da0`）走玩家表（HashMap），不是这张表 ⇒ 是否还有别的消费者没查 |
| 4 | 顺序回合下**轮转**怎么走 | **未知**（未变） | `next_turn` 的玩家遍历顺序仍是 HashMap 迭代序（`docs/47`）；本层的 `begin_turn`/`next_shooter` 仍是"由调用方指玩家"的形状 |
| 5 | 本层的 `set_turn` 生产者 | **我方缺口** | 远端事件处理器（`0x3e2830` 那一支）没接 ⇒ 客户端里没人喂 `set_turn`；回落开关因此默认开 |
| 6 | `get_alive == 2` 为什么算可画 | **未知**（未变，46 号 §49.5 第 5 条） | 本轮没动它 |
| 7 | `TurnMode` 两份定义并存 | **我方结构差异** | 合并要动 `src/graphwar_level_manager.rs`（禁区） |

### 50.7 复现（干净树）

```text
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<ws>/.agent-work/<你的>/target50
cargo test --offline                                     # 1646，全绿
python3 tools/coverage_matrix.py                         # 改了 src/ 必须重跑生成物
python3 tools/coverage_matrix.py --check                 # OK
python3 tools/check_doc_refs.py                          # OK（rc=0）
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
grep -a -c gate_announce_turn client/libgw2_rebuild.so   # 4（判据：.so 真的是新的）
"$GODOT" --headless --path client --import               # 解完资产必须再 import 一次
"$GODOT" --headless --path client --script res://tools/entity_drawer_check.gd   # 358 passed / 0 failed
```

**地址复算（四条，互不依赖）**：

```text
../.venv/bin/python tools/addr_probe.py dis 0x462d20   # set_turn_mode：写 data+0x58 + 发事件
../.venv/bin/python tools/addr_probe.py dis 0x462c10   # get_turn_mode：读 data+0x58
../.venv/bin/python tools/addr_probe.py dis 0x4638f0   # set_turn：出场序表 + 两个游标
../.venv/bin/python tools/addr_probe.py dis 0x4628d0   # 顺序支：players[current] 的 soldiers[cursor]
../.venv/bin/python tools/pe_dis.py func 'GraphwarTurnData::new'   # Windows：初值 +0x58 = 0
```

## 51. 60 Hz 定步 `process` 循环落进内核：`0x518400` 的循环体 + `KernelBus::drive_frame`（2026-11，任务 47）

**一句话**：§48 查清的那条循环**已经在 `src/` 里跑起来了**——`graphwar_game_client::process`
逐指令对应 x86 `0x518400`：**墙钟时基**（不读 delta）、**欠几个 tick 转几圈**、每圈
**先 `tick()` 后 `process_events()`**；宿主是 `KernelBus::drive_frame(delta)`（`src/_scaffold/root_wiring.rs`），
它 tick 的是**容器里那台** `GraphwarTickHandler`（= `EntityDrawer` 读 `V` 的同一台）。
⚠️ **没接到播放屏**（`client/src/**` 是禁区，见 §51.6）。

### 51.1 落地位置（文件 / 函数 / 行号）

| # | 位置 | 对应原版 | 档位 |
|---|---|---|---|
| 1 | `src/graphwar_game_client.rs:743` `pub fn process<L: ProcessLoop + ?Sized>(host, _delta) -> FrameTicks` | `GraphwarGameClient::process` x86 `0x518400`（循环体 `0x518470`–`0x5184a1`） | **观测**（逐指令，§48.3） |
| 2 | `src/graphwar_game_client.rs:689` `pub fn tick_is_due((u64,u32)) -> bool` | `0x51848e` 的 `cmp edx,0x3b9aca00` + `0x518494` 的 `jne` | **观测**（立即数 `0x3b9aca00`） |
| 3 | `src/graphwar_game_client.rs:700` `pub trait ProcessLoop`（`time_to_tick` / `tick` / `process_events`） | 三个被调者：`0x519450` / `0x518240` / `0x3d3630` | **观测**（GOT 槽 `0x9baf38` / `0x9baef8`）＋**我方接口** |
| 4 | `src/graphwar_game_client.rs:717` `pub struct FrameTicks { probes, ticks, pumps }` | 原版 `process` **没有返回值** | **我方观测值** |
| 5 | `src/_scaffold/root_wiring.rs:2106` `impl ProcessLoop for KernelBus` | 宿主的三件事 | **我方接线**（⚠️ `_scaffold::root_wiring` 整个模块本来就被 `#[cfg(feature = "gdext-bindings")]` 门控 ⇒ 宿主与它的 6 条单测只在这个 feature 下编，见 §51.3 的数字口径） |
| 6 | `src/_scaffold/root_wiring.rs:2165` `KernelBus::drive_frame(delta)` | `GraphwarBackend::process` `0x515dc0` → `0x518400` 那一跳（**每帧一次**） | **我方接线**（原版宿主是节点） |
| 7 | `src/_scaffold/root_wiring.rs:2240` `anchor_tick_handler_to_now` | `GraphwarTickHandler::new` `0x519690` 的 `base = SystemTime::now()` | **观测**（`new` 的实参形状）＋只在总线这条路用（§51.5 第 6 条） |
| 8 | `src/_scaffold/root_wiring.rs:3112` `KernelProcessHost`（`#[class(base=RefCounted)]`，**只在 `--features gdext-bindings` 下编**） | 原版**没有**这个类 | **我方验收外壳** |
| 9 | `client/tools/process_loop_check.gd`（新，49 条断言） | —— | **验收工具** |

### 51.2 语义怎么对到 `0x518400`（逐指令 → 一行代码）

| x86 | 本层 | 说明 |
|---|---|---|
| `51840b`…`518434` `get_module::<GraphwarTickHandler>` | `KernelBus::time_to_tick` → `wiring.tick_handler()` | 仍是**按类型从容器里取**（`0x46aa50`），不是另存一份 |
| `518484 call 0x519450` | `ProcessLoop::time_to_tick()` | 读容器里那台 handler 的 `get_time_to_tick()` |
| `51848e cmp edx,0x3b9aca00` / `518494 jne` | `tick_is_due()` + `if !due { break }` | 哨兵 `1e9` = 欠一个 tick |
| ~~`518496 call r13`~~ **T75 更正：`0x518499 call r13`**（`0x518496` 实为 `mov rdi, rbx`）（`0x518240`） | `ProcessLoop::tick()` | `handler.tick()`：`TickEvent` + 每 60 个一条 `TickRequest` |
| ~~`51849c call rbp`~~ **T75 更正：`0x51849f call rbp`**（`0x51849c` 实为 `mov rdi, r15`）（`0x3d3630`） | `ProcessLoop::process_events()` → `KernelBus::pump()` | 投递给订阅者 |
| `5184a1 jmp 518470` | `loop { … }` | **追赶**，不是"每帧最多补一次" |
| 全程不读 `xmm0`（arm64 不读 `d0`） | `_delta` 参数被忽略 | 时基是 handler 里的 `SystemTime::now` |

`probes`（`get_time_to_tick` 次数）按 §48.4 的实测口径应等于**帧数 + due tick 数**：
`0x518484` 在循环头，每圈一次、出循环前再探一次。本层的两条断言（Rust
`probes_equal_one_plus_ticks`、gd `last_probes == 1 + last_ticks`）就在钉这条算术。

### 51.3 断言（before → after）

| 组 | before | after | 说明 |
|---|---|---|---|
| `cargo test --offline` | 1638 | **1648**（+10） | `graphwar_game_client::process_loop_tests` **10** 条 |
| `cargo test --offline --features gdext-bindings` | 1737 | **1753**（+16） | 同上 + `_scaffold::root_wiring::process_host_tests` **6** 条 |
| `client/tools/process_loop_check.gd` | （新文件）0 | **49** | headless，真引擎 + gdext 内核 |
| `entity_drawer_check.gd` | 292 | **292**（不动，本轮实测 rc=0） | 任务书要求本文件不许动（并行任务 50 在用） |
| `assemble_check.gd` | 217 | **217**（实测 rc=0） | 未改 |
| `plane_on_screen_check.gd` | 96 | **96**（实测 rc=0） | 未改 |
| `obstacle_drawer_check.gd` | 116 | **116**（实测 rc=0） | 未改 |
| `selftest.gd` | 714 passed / 0 failed / 1 skipped | **714 / 0 / 1**（实测 rc=0） | 未改；跑法见 §51.7（**不是** `--script`） |

**本轮踩到的坑（写下来给下一个人）**：`GraphwarTickHandler::new(0, 0)` 的基准是 **epoch**。
假宿主如果不先摆钟，`now - base` 就是"56 年"，`process` 会追 **17 亿** 圈 ——
本轮第一条单测就是这么挂死的（`cargo test` 打出 `has been running for over 60 seconds` 才暴露）。
⇒ 任何新宿主都必须保证基准正确：`KernelBus` 在 `install_kernel_bus` 里重锚（§51.5 第 6 条），
测试里必须用 `set_elapsed_nanos` / `set_clock_ns` 把钟摆上。这条也是"原版为什么不慌"的答案：
原版 `new` 的实参就是 `SystemTime::now()`。

三条**任务书点名**的断言（gd 脚本里，逐条都过了）：

```text
喂 1 秒（一次 drive_frame(0.0)，墙钟 set_elapsed_nanos(1e9)）⇒ last_ticks == 60、last_pumps == 60
喂 2.5 个 tick（41 666 665 ns）⇒ last_ticks == 2，且 time_to_tick_nanos() == 8 333 333（留下 0.5）
先 tick 后泵：订阅 tick_event 后同一次 pump 里就投递 2 条 TickEvent(0)（delivered_tags == [0,0]）
```

外加 6 条同族断言：`1/60 s ⇒ 1 tick`、`掉 3 个 tick 的帧下一帧补回 3 圈`、
`60 帧 × 半 tick ⇒ 30 tick`（帧率无关）、`delta=0 与 delta=1e6 圈数相同`、
`probes == frames + ticks`、`fractional_tick() == 60.0`（与 `EntityDrawer` 的 `V` 同源）。

### 51.4 "先 tick 后泵"是怎么证的（不是读代码说的）

读代码只能证明"我们照这个顺序写"；gd 断言证的是**可观测后果**：

1. 把 `tick_event`（判别值 0）订阅上（`GraphwarEventHandler` 的一类订阅名，`0x3d38f0` 的表里有）；
2. 摆墙钟推进 2 个 tick，`drive_frame(0.0)`；
3. **同一次** `pump` 投递出来的事件里就有 2 条 `TickEvent`（`delivered_tags == [0, 0]`），
   且 `queue_len() == 0`（没有留给下一帧）；
4. 紧接着再推一帧（不欠账）⇒ `delivered_count` 不涨（不存在"迟到一个 tick 的事件"）。

⇒ 若顺序反了（先泵后 tick），第 3 步这一帧会投递 **0** 条，事件要等下一帧才出现。
这条在 Rust 侧还有一个更强的版本：`tick_runs_before_process_events` 断言
泵看到的 `tick` 计数**已经涨过**、且泵那一刻发件箱里**已经有**这条 tick 的产出。

### 51.5 与 `0x518400` 的**差异**（做不到 / 故意不同的地方，逐条）

| # | 项 | 原版 | 本层 | 档位 / 缺什么 |
|---|---|---|---|---|
| 1 | **第二个调用者 `wait_for_players`** | `0x516fd0` 里 `call [GOT 0x9bc468]` + `sleep(1 ms)` 忙等，把 `process` 拉到 **110/s**（实测 `0x51718b:110`） | **没有移植**。`drive_frame` 只有"每帧一次"这一条用法 | **未知**：`0x516fd0` 的函数体没逐条读（§7 的诚实清单里仍记 Undetermined），我方也没有"准备阶段"那个宿主 |
| 2 | **播放屏每帧调用** | 引擎 `_process` → `RootNode::process` → `Backend::process` → `GameClient::process` | `drive_frame` **仍然没有运行时调用者**。`client/src/**` 的禁区已在任务 54 放开（§52），但**评估后决定不接**：接了没有消费者、且会静默改掉 `EntityDrawer` 读的 `V`（同一台 tick handler）—— 三条理由与实测数见 §52.5 | **我方接线缺口（有明确理由）**：播放屏那两处代偿（`set_ring` / `id ≥ 1000 ⇒ set_entity_look`）还在 |
| 3 | **`Backend::process` 的两个门** | `0x515dd1` 先判 `[backend+0x1e0]`（`Option<GraphwarGameClient>`）非空；`0x515de3` 判 `mode==2` 跳过 `ReplayPlayer::process` | `drive_frame` 无条件转循环 | 门控属于 `graphwar_backend.rs`（**不在**本任务允许改的清单里）；本层没有 `Option<GameClient>` 这块状态 |
| 4 | **"欠账"哨兵** | `get_time_to_tick` 欠账时返回 `Duration{ nanos: 1e9 }`（合法值不可能出现） | `graphwar_tick_handler::get_time_to_tick` 把下溢**夹成 `(0,0)`**（原版那条路走 `panic!`）；`tick_is_due` 因此把 `(0,0)` 也当"到期" | **我方差异（可测）**：帧边界**正好**压在 tick 边界时，本层比原版**早一帧** tick；总 tick 数不变（原版晚一帧补上）。墙钟下概率 0，测试里是**故意**用它把"1 秒 ⇒ 60"钉成确定值 |
| 5 | **`tick` 的事件去向** | `GraphwarTickHandler::tick` 直接 push 进**共享** `GraphwarEventQueue`（`+0x38`） | 本层 handler 只有 `outbox`；宿主在**泵之前**搬进共享队列 | **我方接线**（tag/顺序不变）。这也正是"先 tick 后泵"在本层能成立的前提 |
| 6 | **tick handler 的基准点** | `new`（`0x519690`）里 `base = SystemTime::now()` | `assemble_demo_with_queue` 给 `(0,0)`（epoch，为了 `tick.at_500ms=30` 那个抓包口径）；**只有 `install_kernel_bus` 这条路**用 §51.1 第 7 条重锚到安装时刻 | **我方接线**。不重锚的后果不是"差一点"：`now-base` 是 56 年 ⇒ 一帧要追 17 亿个 tick（死循环），`V` 也是垃圾量级 |
| 7 | **线程** | 引擎主线程（frida：`RootNode/Backend/GameClient` 全 `tid=16`） | 调用者线程（gdext 主线程）；thread-local 总线本身绑线程 | 同一线程内一致；**未测**跨线程 |
| 8 | **返回值** | `process` 返回 `()` | 返回 `FrameTicks`（`probes/ticks/pumps`） | 纯观测值，不影响行为 |

### 51.6 诚实清单（仍是推断 / 未知）

| # | 项 | 档位 | 缺什么 |
|---|---|---|---|
| 1 | `get_time_to_tick` 的**源码写法**（哨兵 vs `Option`） | **推断** | 反汇编只给出"两条欠账路径返回 1e9"（§48.7 第 2 条），原版源码的写法未定 |
| 2 | 本层"帧边界正好压 tick 边界"的处理 | **我方选择** | 原版在那个点上不 tick（`nanos==0` 不是 1e9）；本层分不开，见 §51.5 第 4 条 |
| 3 | 掉帧上限 | 原版**未观测到**上限（循环没有计数/上限的痕迹） | 本层也没有上限；基准点错（epoch）时就是死循环 ⇒ 所以必须由宿主保证基准正确（§51.5 第 6 条） |
| 4 | `wait_for_players` 的忙等周期 110/s 的用途 | **未知** | 未读 `0x516fd0` 的函数体；不知道它为什么不用帧回调 |

### 51.7 复现

```text
# ① 单测（不碰引擎）
cargo test --offline --lib -- process_loop_tests process_host_tests   # 16 条

# ② headless（真引擎 + gdext 内核）
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/process_loop_check.gd   # PROCESS_LOOP 49 passed, 0 failed

# ③ 其余 headless 护栏（每个脚本都是独立进程；`--import` 之后才有资产缓存）
"$GODOT" --headless --path client --script res://tools/entity_drawer_check.gd    # 292 passed
"$GODOT" --headless --path client --script res://tools/assemble_check.gd         # 217 passed
"$GODOT" --headless --path client --script res://tools/plane_on_screen_check.gd  #  96 passed
"$GODOT" --headless --path client --script res://tools/obstacle_drawer_check.gd  # 116 passed

# ④ selftest：**主场景**跑的，不能用 `--script`（那样会报
#    "doesn't inherit from SceneTree or MainLoop"，因为 selftest.gd 是 `extends Node`）；
#    回放样本放在 `$HOME/.local/share/godot/app_userdata/Graphwar/replays`（selftest 不走 XDG）
"$GODOT" --headless --path client -- --selftest                                  # 714 / 0 / 1skip

# ⑤ 静态证据（§48 已给，原地可复跑）
$PY tools/addr_probe.py dis 0x518400
```

## 52. 播放屏的**流程**搬进 Rust：胜负判定 + 射手轮转（2026-11，任务 54）

**一句话**：`client/src/screens/play_screen.gd` 里那两块"根据状态决定做什么"的流程
（**胜负判定**与**回合射手轮转 + 同时回合收集**）原本各有一份 **GDScript 重复实现**
（`client/src/game/level_rules.gd` **219 行** + `client/src/game/turn_driver.gd` **121 行** = **340 行**），
现在**两份 `.gd` 已删除**，决定权回到 Rust；播放屏只剩"递数据进去、读结论出来"。

### 52.1 边界（搬什么 / 留什么）

判据照 `dispatch/54` §1：**Rust 负责状态与流程，GDScript 只负责摆节点与画。**

| 进 Rust（本轮的） | 留 GDScript（本轮没动的） |
|---|---|
| "这局结束了没有、谁赢"（胜负判定） | 胜负文案怎么排版（`_status()` 那一行） |
| "轮到谁开火"（射手轮转，逐位 `0x463da0`） | 倒计时标签文本（`_update_timer_label`） |
| "同时回合制下本回合齐了没有"（收集阶段） | 底下的 `_shot_queue`（弹道数据本身，是绘制输入） |
| 规则标签（打靶关/对战关/both）、回合上限 | 关卡规则字符串的**显示** |

### 52.2 落地位置（文件 / 函数）

| # | 位置 | 对应原版 | 档位 |
|---|---|---|---|
| 1 | `src/graphwar_play_screen_control.rs` §5 `LevelRules::evaluate`（+ `LevelKind` / `MatchState` / `Verdict` / `TARGET_TEAM`） | 判据 `0x473520`（`get_alive_teams`）+ 两入口 `0x475a64`/`0x475a80`/`0x475a88`（`0x4759f0`）+ 胜方字节 `0x478133`–`0x478236`（`turnstate::winner_byte`） | **逐位**（数值表）/ 入口顺序见 §52.6 |
| 2 | `src/_scaffold/play_flow_class.rs` `GwLevelRules`（GDExtension `RefCounted`） | 原版客户端**没有**这个类；旧 `.gd` 的 `GwLevelRules` 是仿制品 | **我方外壳** |
| 3 | `src/_scaffold/play_flow_class.rs` `GwTurnDriver`（同） | `GraphwarTurnManager::next_turn`（`0x463da0`）+ `RoundCollection`（收集阶段） | 轮转 **逐位**；收集 **观测** |
| 4 | `src/graphwar_turn_manager.rs`（**未改**，被复用） `PlayerTurns::next_shooter` / `RoundCollection` | `0x463f40`–`0x463f58`（先自增再取）/ `0x463fc7`–`0x463fca`（最多 `len` 次）/ `0x463fb6`（`call 0x454950` + `test $0x1`）/ `0x464016`（哨兵 0） | **逐位** |
| 5 | `client/src/screens/play_screen.gd`（只删流程留视图） | —— | —— |
| 6 | `client/tools/play_flow_check.gd`（新，**61 条断言**） | —— | **验收工具** |

### 52.3 两块流程的 before → after

| 块 | 原文件 | before | after | Rust 落点 | 证据 |
|---|---|---|---|---|---|
| **A. 胜负判定** | `client/src/game/level_rules.gd` | **219 行** | **0**（删） | `LevelRules::evaluate` + `GwLevelRules` | `0x473520`（枚举生命表逐实体问活、按队伍置两位）、`0x475a64`（上限）、`0x475a80`/`0x475a88`（两队各一条 `je END`）、`0x475bac`（`mov BYTE [self+0x120],6`）；胜方字节表 `0x478133`–`0x478236`。**观测**：401 份回放 / 217 次 `EndingGame` 全部符合"有一队零活实体"；靶子 127/127 是 `Team2`（`docs/150` §Q1） |
| **B. 射手轮转 + 同时回合收集** | `client/src/game/turn_driver.gd` | **121 行** | **0**（删） | `GwTurnDriver` → `graphwar_turn_manager` | `index=(index+1)%len`（`0x463f40`–`0x463f58`）、`dec/jne`（`0x463fc7`–`0x463fca`）、判活 `& 1`（`0x463fb6`）、全灭 0（`0x464016`）；`docs/98` 三局逐发吻合。收集顺序：130/130 批按公告顺序（`docs/14-turn.md`） |

播放屏本体：`client/src/screens/play_screen.gd` **3061 → 3080 行**（`+63 / −44`，净 **+19**）。
**它不是"变短了"，而是"删了 44 行流程、加了 63 行（其中 33 行是注释与 `level_state()` 的诊断形状）"** —— 逐项：

| 函数 | before | after | 变化 |
|---|---|---|---|
| `_reset_turn_driver()` | 16 | 8 | 归组循环（11 行）搬进 `GwTurnDriver.setup_flat` |
| `_all_alive_players_shot()` + `_shot_owners()` | 8 + 6 | **删** | 换成 `_simultaneous_announced()`（只递"谁该交"）+ Rust 的 `round_submit()` |
| `_next_turn()` | 27 | 26 | 判活闭包 → `_alive_flags()` 数组；轮转本体在 Rust |
| `_active_soldier()` | 30 | 32 | 读 `current_shooter()`；保留联机兜底（服务端给 `TurnInfo`） |
| `_check_match_over()` | 30 | 31 | 只**应用** Rust 的 `evaluate()` 结论 |
| `_commit_shot()`（同时回合支） | 35 | 41 | "齐了没有"改问 `round_submit()`（`RoundCollection`） |

### 52.4 接口变化（GDScript 侧要改的四处，都不是改名）

1. `GwLevelRules.for_campaign()/for_versus()/for_match()`（静态）→ `GwLevelRules.new()` + `from_*()`。
   **GDExtension 类不支持 GDScript 的静态 `static func` 语义**（`GDScriptNativeClass` 里找不到），
   所以改成"先 `new()` 再初始化"。
2. `r.turn_limit` / `r.targets_planned` / `r.level_index`（字段）→ `r.turn_limit()` 等方法（属性要写 getter，本轮直接用方法）。
3. `GwTurnDriver.SOLDIER_ID_NONE`（常量）→ `td.soldier_id_none()`（扩展类不注册 const）。
4. `next_shooter(alive: Callable)` → `next_shooter(alive: Array[bool])`：Rust 侧不接 GDScript 闭包（每次判活要跨语言回调，且 `Callable` 的调用在 gdext 里没有零成本路径）。语义不变：按**士兵下标**判活。

⚠️ **编号换算**：原版 `soldier_id` 是实体 id，`0` 是"全灭"哨兵（`0x464016`），
而 `PlayerTurns::add` 拒收 0；界面侧用的是**士兵下标**（从 0 起）。
`GwTurnDriver` 在进出各换一次（内部 id = 下标 + 1），回 GDScript 时全灭/空表一律 `-1`。

### 52.5 `KernelBus::drive_frame` 能不能接到播放屏 `_process`？—— **能，本轮没接**

`dispatch/54` 说"你这轮可能正好把它接上"。**实测结论：技术上三行就能接，但本轮故意没接**，
理由是"接了也验不了，而且会静默改掉另一个模块的读数"。证据（`play_flow_check.gd` 第 5 组，真引擎里跑出来的）：

```text
摆 1 个 tick 的墙钟 ⇒ drive_frame 转 1 圈
喂 1 秒（1e9 ns）  ⇒ 下一帧追上 59 圈（合计 60 tick）
fractional_tick()  == 60.0   ← 与 EntityDrawer 读的 V 是**同一台** GraphwarTickHandler
last_probes == 1 + last_ticks（0x518484 在循环头）
```

⇒ "宿主每帧调一次"这条路是**通的**（`KernelProcessHost.drive_frame` 已经挂在扩展里）。
不接的三条理由：

1. **没有消费者**：播放屏的曲线揭示仍按帧 `delta` 推（`_advance_curve`），不是按 tick 推。
   原版是 `GraphwarPlane::draw` 的喂点循环每帧读 `get_fractional_tick`（§43.6(d) 第 2 条缺口），
   那条链**没接**；现在接 `drive_frame` 只会白转 tick。
2. **会静默改掉 `EntityDrawer` 的 `V`**：两边读的是容器里**同一台** tick handler（§51.1 第 5 条）。
   播放屏一旦 `install_kernel_bus()` 并开始推进，`EntityDrawer` 的 `fractional_tick` 就从
   "没有通道 ⇒ 0.0" 变成一个真实读数 —— 这属于**行为变更**，而手上没有真帧能证明它是对的。
3. **没有真帧可对**：`EntityDrawer` 的准备圈相位依赖 `V`，接了之后画面上"圈转到哪"会变，
   而我们没有原版逐帧样本（`docs/143` §9 已登记同类缺口）。

⇒ 记在 §52.6 第 5 条（缺口），接的时候必须**同时**接"曲线按 tick 揭示"，否则等于把一个
时钟接到没有齿轮的轴上。

### 52.6 诚实清单（还留在 GDScript 的流程 + 缺什么证据）

> ⚠️ **2026-11 任务 67 就地更新**（下表是 54 号当时的现状，**别当现行清单读**）：
> 第 **1** 条（弹道生命周期）与第 **4** 条（回合超时）已经搬走，
> 第 **3** 条（AI 回合）搬了闸门与瞄准、**判据仍是我方自定**；
> 第 **2 / 5 / 6 / 7 / 8** 条原样留着。现行清单与证据见 **§53.6**。

| # | 还没搬的流程（仍在 `play_screen.gd`） | 行数量级 | 档位 | 缺什么 |
|---|---|---|---|---|
| 1 | **弹道生命周期**：`_begin_shot` / `_advance_presentation` / `_apply_kills_up_to` / `_on_shot_arrived` / `_finish_round` / `flush_shot` | ~200 | 死亡时机 **观测**（`LifeQueuedDeath{tick}` == `EffectInfo.start_tick`，`docs/65`）；"飞完才判胜负" **推断** | 原版由 `FunctionDrawer`/`GraphwarPlane::draw` 按 `V` 推；本屏按帧 delta 推 ⇒ 需要先把 §52.5 的 tick 链接上，否则"搬过去"只是把同一个猜测换个语言写 |
| 2 | **"打不全就全部复原"**（`_apply_target_reset` → `GwTargetSet.settle_shot`） | ~40 | **推断**（用户实测 + `docs/123` §2.2 的形状结论） | 语料 397 份回放里 **0 次部分命中** ⇒ 没有真值；且**判定条件与内核那份不同**：`graphwar_target_manager::should_reset_targets` 是 `(turn_clamped&1)==0 && team1_alive && team2_alive && flag==1`，客户端的 `settle_shot` 是"打掉的 ≠ 全部"。两边**没有**对齐证据，所以本轮不动它（动了就是把两份不同的规则合成一份错的） |
| 3 | **AI 的回合**（`_tick_bot_turn` / `bot_take_turn` / `_bot_aim_expression`） | ~80 | **我方自定**（原版是 `aigen` 进化器，`docs/AI.md`） | 没有证据可搬；`graphwar_function_evolutionator.rs` 已在 `src/`，但"AI 什么时候开火"的原版时序未知 |
| 4 | **回合超时自动换手**（`_process` 里的 `_time_left`） | ~15 | `turnstate::should_auto_fire`（`0x470989`–`0x4709ec`）**观测**，但**没接线** | 原版判据是 `end_of_turn_tick`（服务端给的截止 tick），我们没有服务端；`Match` 上也没有 `[+0x11c]` 那一位（`docs/14` §11.3） |
| 5 | **每帧 tick 驱动**（§52.5 的 `drive_frame`） | 3 行接线 | **我方接线** | 见 §52.5 三条 |
| 6 | **联机局全套**（`_online_*` / `_fire_online` / `_draw_online_shot`） | ~400 | 服务端权威（`docs/134`/`docs/139`） | 不属于本屏：换手/胜负/弹道都来自服务端报文，本屏只是收 |
| 7 | **回放驱动**（`_replay_*` / `_begin_replay` / `_replay_tick`） | ~380 | `graphwar_replay_player.rs` 已复原；本屏的播放控制（tick/seek/速度）**我方自定** | 原版回放界面的控制器行为未观测（`docs/133` §4.2） |
| 8 | **关卡靶子/障碍布局**（`_target_positions` / `_level_obstacles`） | ~30 | 数目 **逐位**（`docs/118` §7.1）；坐标**我方自定** | 原版随机生成，没有每关固定坐标（`docs/118` §8 #16） |

`LevelKind`（打靶关/对战关/both）现在是**纯标签**（`docs/150` §3）：判定只有一条
"某队没有存活实体 ⇒ 结束"，靶子算 `Team2` 的成员。这一点由 §52.3 的真相表钉住。

### 52.7 断言（before → after）

> ⚠️ **任务 67 之后**：`cargo test` 1671→1691 / 1777→1797、`play_flow_check` 61→135、
> headless 合计 1744→1818、`selftest` 仍是 714 / 0 / 1 skip。见 §53.7。

| 套件 | before | after |
|---|---|---|
| `cargo test --offline` | 1659 | **1666**（+7：`graphwar_play_screen_control::tests` 新增 7 条） |
| `cargo test --offline --features gdext-bindings` | 1764 | **1772**（+8：同上 + `play_flow_class::tests` 1 条） |
| `client/tools/play_flow_check.gd`（**新**） | — | **61 passed / 0 failed** |
| 其余 13 个 headless 脚本 | 1683 | **1683**（逐项不变：49/366/217/96/116/235/96/132/117/155/57/23/24） |
| headless 合计（14 个脚本） | 1683 | **1744** |
| `selftest`（四前置齐） | 714 / 0 / 1 skip | **714 / 0 / 1 skip**（断言**一条没删**；改了 6 处调用形态，见 §52.4） |

### 52.8 复现

```text
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd    # PLAY_FLOW 61 passed
"$GODOT" --headless --path client -- --selftest                              # 714 / 0 / 1skip
cargo test --offline --lib -- play_screen_control                            # 7 条真相表
```

## 53. 播放屏的**弹道生命周期**搬进 Rust：从"每帧判断"到"事件驱动"（2026-11，任务 67）

**一句话**：`play_screen.gd` 里"根据游戏状态决定做什么"的第三块 —— **弹道生命周期**
（准备态 → 发射 → 飞行 → 命中/越界 → 结算）—— 的**判据**搬进了 Rust；GDScript 只剩
"递数据 / 读揭示点数 / 按事件摆节点"。顺带把 **回合超时**与 **AI 回合闸门**也搬了过去。
本轮**没有**搬联机与回放驱动（缺证据，§53.6 #5/#6）。

### 53.1 边界（照 `dispatch/67` §2，沿用 54 号）

| 进 Rust（本轮） | 留 GDScript（本轮没动的） |
|---|---|
| "哪条命中**什么时候**落地"（点序号队列） | 把命中表算出来（`_judge_shots`：调内核 `hit_test`） |
| "弹道**飞完了没有**"（揭示点数 >= 总点数） | 揭示点数怎么读（读真 `Line2D` 的点数） |
| "这一发**结算过没有**"（每发只收一次回合） | 结算之后做什么（靶子复原 `_apply_target_reset`、判胜负 `_check_match_over` 只应用结论） |
| "回合数 +1"（`TurnCountInfo.turn_count` 的本地对应物） | 状态行/倒计时**文本**怎么排版 |
| "到点该自动开火了没有"（`0x470989` 的三个合取项） | 秒数怎么画成 `MM:SS` |
| "AI 什么时候动手"（思考倒计时闸门，**我方自定**） | 特效节点/音效槽位 |

### 53.2 落地位置（文件 / 函数）

| # | 位置 | 对应原版 | 档位 |
|---|---|---|---|
| 1 | `src/graphwar_play_screen_control.rs` §6 `ShotLifecycle`（`begin` / `advance` / `flush` / `land_all` / `settle` / `abort` / `snapshot`） | `execute_results`（`0x472470`）的**死亡块** `0x472814`–`0x472872` + `handle_tick`（`0x470840`）的状态推进 | 命中排队 **观测（指令级）**；"飞完才判"**推断** |
| 2 | 同文件 §7 `TurnClock`（`turn_duration_ticks` / `end_of_turn_tick` / `advance` / `seconds_left` / `decide`） | `handle_tick` ②：`0x470989`–`0x4709ec`（`cmp BYTE [self+0x120],2` / `get_end_of_turn_tick` `0x462ec0` / `cmp now,end` / `cmp BYTE [self+0x11c],0` → `call fire_functions` `0x470eb0`） | **观测**（谓词本体早已落在 `turnstate::should_auto_fire`，本轮补"流程"） |
| 3 | 同文件 §8 `BotTurn` + `bot_aim_expression` | **没有原版对应物**（原版是 `aigen` 进化器） | **我方自定** |
| 4 | `src/_scaffold/play_flow_class.rs` `GwShotFlow` / `GwTurnClock` / `GwBotTurn` | 原版客户端**没有**这三个类（54 号那三个同理） | **我方外壳** |
| 5 | `client/src/screens/play_screen.gd`（只删流程、留视图） | —— | —— |
| 6 | `client/tools/play_flow_check.gd`（**61 → 135 条断言**） | —— | **验收工具** |

⚠️ **文件归属（2026-11-26 已按证据搬正）**：原版这台状态机**不叫这个名**——它是
`graphwar_game_state_manager.rs` 的 `handle_tick`（`0x470840`）+ `execute_results`
（`0x472470`）。67 号落地时**暂时**放在 `graphwar_play_screen_control.rs`
（理由：54 号把 `LevelRules` 放在那里、且当时 `src/game.rs` 在别的任务手里不许改）。
**现在搬了**：`tools/class_probe.py func 0x470840` / `func 0x472470` 显示两个函数的
`panic::Location` 都在 `src/graphwar_game_state_manager.rs`
⇒ 按 `AGENTS.md` 铁律「文件名就是证据」，`ShotLifecycle`（及 `ShotPhase` / `KillKind` /
`PlannedKill` / `ShotEvent` / `SettleOutcome` / `LifecycleSnapshot`）整体搬进
`src/graphwar_game_state_manager.rs` §6；`play_screen_control.rs` 1754→**1396** 行、
GSM 527→**883** 行，`cargo test` **1762 / 0** 一位不动。
⚠️ **`LevelRules` 仍在 `play_screen_control.rs`**：它的归属**没有**新证据（胜负判定那条线
对应哪个原版函数未定），按铁律 2 **不搬**（`docs/02` §17.4）。

### 53.3 三块流程的 before → after

| 块 | 原位置 | before | after | Rust 落点 |
|---|---|---|---|---|
| **A. 弹道生命周期** | `_begin_shot` / `_advance_presentation` / `_apply_kills_up_to`(38 行) / `_on_shot_arrived` / `_finish_round` / `flush_shot` / `_reset_shot_state` | 直接写状态机：`_pending_kills` 队列、`_pending_target_kills` 队列、`_logic_settled` 闩、`_kills_this_shot` 计数、`_turns_used` 计数 | 三件只剩"递数据 / 执行事件"：`_flow.begin(...)` → `_flow.advance(reveal)` → 按事件摆节点；`_apply_kills_up_to` **删**（换成 `_apply_shot_events` 事件执行器） | `ShotLifecycle` |
| **B. 回合超时** | `_process` 里 `_time_left -= delta; if <= 0: _next_turn(true)` + `_update_timer_label` | 自己数秒、到点**只换手**（与原版不符：原版是 `call fire_functions`） | `_turn_clock.advance(delta)` + `decide(in_flight, running)` → `"auto_fire"` ⇒ **按原版打出去**，打不出去才兜底换手 | `TurnClock` |
| **C. AI 回合闸门** | `_tick_bot_turn` / `bot_take_turn` 里的 `_bot_think_left` + `_bot_aim_expression`(16 行) | GDScript 自己数 0.6 s、自己算 `%.6f*x` | `_bot.tick(delta, can_fire)` / `_bot.arm()` / `_bot.disarm()` / `_bot.aim_expression(pos, team, others)`；`_bot_aim_expression` **删** | `BotTurn` + `bot_aim_expression` |

播放屏本体：**3080 → 3070 行**（代码行 2123 → 2090，注释 767 → 800）。
本轮**确实变短了**（−10 行），但别把行数当成果：删掉的是 38 行落地循环 + 16 行瞄准 +
散落的 6 处状态字段，加回来的是 38 行的**事件执行器**（按 `kind` 分支摆节点）与
Rust 侧的证据注释。判据不是行数，而是 §53.4 那张"GDScript 里还剩几个状态分支"的表。

| 函数 | before | after | 变化 |
|---|---|---|---|
| `_apply_kills_up_to` | 38 | **删** | 判据进 `ShotLifecycle::land_until`（按点序号、去重、计数） |
| `_apply_shot_events` | — | 38 | **新**：只按 `kind`（`soldier_killed`/`target_killed`/`arrived`）摆节点 |
| `_begin_shot` | 13 | 21 | 递 `total_points`/两张命中表/停止点/`already_settled` |
| `_advance_presentation` | 18 | 17 | 一行 `_flow.advance(_curve_reveal())` |
| `_on_shot_arrived` | 24 | 23 | 结算问 `_flow.settled()` |
| `_finish_round` | 6 | 5 | 闩在 Rust |
| `_reset_shot_state` | 20 | 16 | 状态归零在 `_flow.reset()` |
| `_settle_round` | 19 | 22 | 回合 +1 读 `_flow.settle()` 的 `turns_used` |
| `_bot_aim_expression` | 16 | **删** | 进 `bot_aim_expression`（Rust） |
| `_tick_bot_turn` | 13 | 13 | 一行 `_bot.tick(...)` |
| `_process`（超时段） | — | — | 三个合取项 + 闩在 `TurnClock::decide`；到点动作按原版改成**开火** |
| `_update_timer_label` | 15 | 18 | 本地读 `_turn_clock.seconds_left()`，联机仍读 `_time_left` |

### 53.4 GDScript 里还剩哪些"根据游戏状态决定做什么"的分支

| 分支 | 为什么还在 | 档位 |
|---|---|---|
| `fire()` 的 5 条早退（回放/在飞/阵亡/轮到 AI/空函数） | **输入护栏**，不是流程：它决定"这次按键要不要理"，原版由 `GameStateInfo` 状态机拦；本屏没有那台机器，只有 `_shot_in_flight` 镜像 | **我方投影**，缺"客户端本地状态机"这一层证据 |
| `_apply_shot_events` 的 `match kind` | **事件类型 → 视图动作**（摆哪个特效、置谁的 `alive`）。不是"游戏状态 → 做什么" | 视图分派 |
| `_apply_target_reset`（打不全就全部复原） | 判定条件与内核那份**不同**且没有真值（`docs/131` §4、§52.6 #2）⇒ **本轮故意不动** | **推断** |
| `_check_match_over` / `_settle_round` 的"应用结论" | 只读 `_rules.evaluate()` / `_flow.settle()` 的结果去排版、结束局 | 应用层 |
| `_process` 里的 `_online_mode` / `_replay_mode` 分叉 | 联机与回放**本轮不做**（缺证据，§53.6 #5/#6） | 登记 |

⇒ 真正的"状态机"（准备 → 发射 → 飞行 → 命中/越界 → 结算）**已经不在 GDScript 里**：
阶段、待落地队列、已结算闩、回合计数全部在 `ShotLifecycle`。

### 53.5 证据（逐条能指到地址或真报文）

| 结论 | 证据 | 档位 |
|---|---|---|
| 命中**按弹道点序号**排队、按序号取点落地 | `0x472814`: `mov 0x10(%rax),%r13`（记录 `+0x10` = 点序号）→ `shl $0x4,%rcx` → `movdqu -0x10(%rdx,%rcx,1)`（16 字节/点，取 `points[idx-1]`） | **观测（指令级）** |
| 死亡块的 tick = `[模块+0x58] + X/30 + 60` | `0x472ce6`: `mov eax,0x88888889 / imul r13 / shr r13,0x24 / lea edx,[r12+r13] / add edx,0x3c`（除以 **30**，不是 60） | **观测** |
| 同一批死亡按 `start_tick` 升序 | `docs/14` §7.3：**106 / 106** 批 | **观测** |
| 死亡效果落在**死者站位**（不是弹道停点） | `docs/15` §1.2：`DeathEffect.pos == PosInfo` 逐位相同（两例） | **观测**（真报文） |
| 爆炸点在弹道**停止点** | `docs/14` §12.1（503/503）、`docs/31` §2 | **观测** |
| "飞完才判胜负" | `docs/143` §3 + 用户实测；**缺**逐帧样本 | **推断** |
| 超时判据三个合取项 | `0x470989`–`0x4709ec`（状态 `[+0x120]==2` / `now >= end_of_turn_tick` / `[+0x11c]!=0`）→ `call 0x470eb0 fire_functions` | **观测** |
| 回合时长六档 | `docs/14` §3.3.2（`Timer30s/1m/2m/3m/5m` 实测、`TimerInf` 线上发 `0`） | **观测** |
| 超时后"再判一次"的**我方闩** | 原版靠 `fire_functions` 改状态自锁；我们开火可能失败（输入框空），会每帧重试 ⇒ 本层加"本回合只自动开火一次" | **我方选择** |
| AI 何时开火 | 原版是 `aigen` 进化器，**时序没有任何观测** | **我方自定** |

### 53.6 诚实清单（本轮之后**仍然**留在 GDScript 的流程）

| # | 还没搬的 | 量级 | 档位 | 缺什么 |
|---|---|---|---|---|
| 1 | **"打不全就全部复原"**（`_apply_target_reset` → `GwTargetSet.settle_shot`） | ~20 行 | **推断** | 语料 397 份回放 **0 次部分命中**；且判定条件与 `graphwar_target_manager::should_reset_targets` 不一致（§52.6 #2 原样保留） |
| 2 | **`_judge_shots`**（命中纯计算） | ~65 行 | 内核 `hit_test` 已**逐位** | 它只是"调内核 + 拼下标表"；要搬得先让内核直接吃 `GwTargetSet` 的实体表，那是 `graphwar_shot_calculator` 的接口问题，不属于本屏 |
| 3 | **每帧 tick 驱动**（`drive_frame`） | 3 行接线 | 我方接线 | 同 §52.5 三条理由（在本屏没有消费者、会静默改 `EntityDrawer` 的 `V`、无真帧可对） |
| 4 | **联机局全套**（`_online_*`） | ~400 行 | 服务端权威 | 本轮不做（`docs/134`/`docs/139`） |
| 5 | **回放驱动**（`_replay_*`） | ~380 行 | 我方自定 | 本轮不做（`docs/133` §4.2） |
| 6 | **关卡靶子/障碍布局**（`_target_positions` / `_level_obstacles`） | ~30 行 | 数目 **逐位**，坐标**我方自定** | 原版随机生成，没有每关固定坐标（`docs/118` §8 #16） |
| 7 | **`fire()` 的输入护栏**（5 条早退） | ~12 行 | 我方投影 | 缺"客户端本地 `GameState` 投影"这一层的证据（原版靠服务端状态机） |

⚠️ 本轮**没有**碰 `src/game.rs` 的结算（65 号拥有它），也没有动 `fixtures/`。

### 53.7 断言（before → after）

| 套件 | before | after |
|---|---|---|
| `cargo test --offline` | 1671 | **1691**（+20：`graphwar_play_screen_control::lifecycle_tests`） |
| `cargo test --offline --features gdext-bindings` | 1777 | **1797**（+20，同上；外壳类不写 `#[func]` 单测，见文件头） |
| `client/tools/play_flow_check.gd` | 61 | **135**（+74：3 个类的方法表 + 生命周期 6 组 + 时钟 4 组 + AI 闸门 2 组 + 源码回流检查 18 条） |
| 其余 13 个 headless 脚本 | 1683 | **1683**（逐项不变） |
| headless 合计（14 个脚本） | 1744 | **1818** |
| `selftest`（四前置齐） | 714 / 0 / 1 skip | **714 / 0 / 1 skip**（一条断言没删；只改了读的字段名，见 §53.8） |

### 53.8 接口变化（GDScript 侧要改的）

1. `_begin_shot(shot)` → `_begin_shot(shot, already_settled := false)`：多一个"本地不结算"标志
   （压平模式与联机用）。总点数取 **`drawn`**（截断后那条）—— 取 `points`（采样全量）
   会让"揭完"永远等不到。
2. `fire()` 的返回值 `void` → `bool`：超时自动开火要判"这一发到底交出去没有"。
3. `_judge_shots()` 的命中记录多一个 `index`（**士兵下标**）：Rust 侧不持有 GDScript 字典，
   只拿下标认人；`_apply_shot_events` 用 `_soldiers[index].alive = false` 落死亡。
4. `_on_shot_arrived()` / `_finish_round(shot)` 改成 `_on_shot_arrived(phase, stop)` / `_finish_round()`
   —— 它们现在由**事件**驱动，不再自己去读 `_pending_shot`。
5. `level_state()` 里几个诊断键改名：`kills_this_shot` → `soldiers_landed`、
   `target_kills_this_shot` → `targets_landed`（语义没变，只是"这张表在 Rust 里"）；
   新增 `lifecycle`（`GwShotFlow.snapshot()`）与 `turn_clock`（`GwTurnClock.snapshot()`）。
6. `_turns_used` **这个变量没了**：`level_state()["turns_used"]` 与 `_check_match_over()` 都读
   `_flow.turns_used()`。

### 53.9 复现

```bash
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<你的私有 target>
cargo build --offline --features gdext-bindings        # ← 必须最后跑这一档，否则 .so 是没 gdext 的那份
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd   # PLAY_FLOW 135 passed
"$GODOT" --headless --path client -- --selftest                             # 714 / 0 / 1skip
cargo test --offline --lib -- graphwar_play_screen_control                  # 30 条（含 20 条生命周期）
```

⚠️ **踩过的坑（本轮实测）**：`cargo test --offline --lib` 用**默认 features** 构建，
它会把 `$CARGO_TARGET_DIR/debug/libgw2_rebuild.so` 覆盖成**没有 gdext-bindings** 的那份；
先 `cp` 再 `cargo test` 就会让 Godot 拿到旧内核（本轮的报错是
`Parse Error: Too many arguments for "begin()" call. Expected at most 4 but received 5`）。
**先测、最后 build gdext、再 cp。**

---

## 54. 三个 `assembled` manager 升 `wired`：`Rank` / `Name` / `LocalPlayer`（2026-11，任务 74）

> 依据 [`161-manager-gaps.md`](161-manager-gaps.md)（9 格升档清单）与 `dispatch/74`。
> 本轮**只做 3 格**，按"静态可解 × 影响面 ÷ 成本"排序的第 1–3 名；`GameStateManager` 不碰
> （不是缺证据，是卡 `src/game.rs` 禁区）。

### 54.1 判据回顾：`wired` 要三件

`wired` = **① 已接容器 + ② 事件流两个方向都指到指令 + ③ 有最小交互断言**
（判据原文在 `src/_scaffold/root_wiring.rs` 的"槽位复原档位"一节）。
三格都是 ① 早就成立，本轮补的是 ②③——**② 的地址是本轮自己在 x86 上逐条复核的**
（上一轮 `docs/161` §3 给的是 arm64 侧 + 跳板名，本轮补 x86 的 `subscribe`/`add_event` 调用点与 vtable）。

### 54.2 三格的地址级证据（x86，全部本轮复跑过）

| 槽 | `new` / 构造点 | 订阅（调用点 → 闭包 vtable `+0x20` → 跳板 → 处理器） | 发布（`add_event` 点） |
|---|---|---|---|
| 22 `RankManager` (72 B) | `0x454f30`（call 点 `0x517edb`） | `new_connection_event`(len 0x14) `0x454fb5` → `0x9567d8+0x20`=`0x454f10` → `0x454d80`；`entity_removed_event` `0x455006` → `0x956800+0x20`=`0x454ef0` → `0x454e80` | `0x454e35`（整表重播，`[rsp+8]=1`、`pshufd` 换 key/value）/ `0x45511f`（`set_rank`，`cmp edx,1` 分叉**之后**，两路共用）——都是 tag **67** |
| 20 `NameManager` (72 B) | **`0x519100`**（call 点 `0x517e63`；`alloc 0x60`） | `new_connection_event` `0x519209` → `0x9627e0+0x20`=`0x5190c0` → `0x518f10`；`entity_removed_event` `0x519255` → `0x962808+0x20`=`0x5190e0` → `0x519030` | `0x518fe5`（重播）/ `0x5193e8`（`set_name`）——tag **60** |
| 3 `LocalPlayerManager` (64 B) | **内联**在 `0x517690`（`0x51792a alloc 0x58`，无独立符号） | `connected_to_server`(len **0x19**) `0x5179d4` → `0x962ba8+0x20`=`0x51a730` → `0x51a570`；`player_info`(len **0x11**) `0x517a27` → `0x962bd0+0x20`=`0x51a710` → `0x519f40`；`entity_removed` `0x517a77` → `0x962bf8+0x20`=`0x51a6f0` → `0x51a610` | **59** `@0x51a170` / **50** `@0x51a247` / **52** `@0x51a31e` / **54** `@0x51a3f5` / **66** `@0x51a451`（5 连发，全部 `lea rax,[rbp+imm]`，`rbp = isize::MAX`）；**8** `@0x51a5bb`（`handle_connected_to_server` 重入队） |

`handle_entity_removed_event`（Rank `0x454e80` / Name `0x519030` / LocalPlayer `0x51a610`）**体内零 `add_event`**
⇒ 三格的"删一条"都**不发**事件，代码侧也照此（`outbox` 不 push）。

### 54.3 补上的三个字段级结论（上一轮登记的缺口）

1. **Name 的 72 B 布局 + 基址口径（`docs/161` G1）结案**：盒是 `alloc 0x60`
   （RcInner 16 + `RefCell<M>` 80），`M` 基 = 盒 + `0x18`；`M+0x00` 自句柄 / `+0x08`+`0x10` 两个构造实参 /
   `+0x18` 表（ctrl/mask/growth/items，32 B）/ `+0x38` `RandomState`（**16** B，两个 `u64`，
   写点 `0x5191a5`/`0x5191a9`）。上一轮说"`+0x38`→`+0x48` 有 8 字节没写点"是**把 16 字节的
   hasher 当成了 8 字节**，其实 72 B 每个字节都有写点。
2. **LocalPlayer 的 `+0x20` 槽**（上一轮"语义未知"）= **`Weak<RefCell<Self>>` 自句柄**
   （写点 `0x517965` `mov [rax+0x38], rax`，`rax` 就是盒基）。同批把 64 B 的 8 条写入点排全：
   `+0x00/+0x08/+0x10` = `Vec<u32>` 的 cap/ptr/**dangling=4**/len（`Vec::<u32>::new()`），
   `+0x18` connected（构造只清 4 字节）、`+0x1c` connection_id（构造**无**写点，首次在 `0x51a593`）、
   `+0x28` 事件队列 `Rc`（`0x51a596`/`0x51a5a9` 当队列用）、`+0x30` 一个 `Weak`、`+0x38` 第三个实参。
3. **"5 条请求的触发条件"**（`docs/161` §2 第 3 行）= **五道门，且请求内部没有逐条判据**：
   `0x519f58` tag==13、`0x519f68` `connected==1`、`0x519f71` `connection_id` 相等、
   `0x519f9d` 旧 `len==0`（"第一次"）、**`0x519fb1`→`0x51a058`**（本轮新发现：`M+0x30` 那张表里
   已有该 `player_id` 就直接收尾）。`0x51a170`–`0x51a451` 是一条直线，中间没有再跳回收尾的 `jcc`。
   ⚠️ 第五道门那张表（key = `player_id`、entry **120 B**）的语义**未知**，登记为 `docs/161` G7；
   **我方没有复现它**（照抄未知语义 = 把猜测写成行为，见 `graphwar_local_player_manager.rs` 类型文档）。

### 54.4 代码落点

| 文件 | 改动 |
|---|---|
| `src/graphwar_rank_manager.rs` | `subscribed` / `outbox` / `take_outbox` / `outbox_len` / `handle_new_connection_event`；`set_rank` 两条路都 push `Event::RankInfo`；模块文档 §7（x86 事件流）/ §8（复跑） |
| `src/graphwar_name_manager.rs` | 同上（`Event::NameInfo`）；`RC_BOX_SIZE` / `SELF_WEAK_OFFSET` / `HASHER_SIZE` 三个常量 + 模块文档 §7（布局结案）/ §8（事件流）/ §9（复跑） |
| `src/graphwar_local_player_manager.rs` | 同上（`Event::NewPlayerRequest` + 5 条 `MetadataRequest::event()`）；模块文档 §8（64 B 布局）/ §9（事件流 + 五道门）/ §10（复跑） |
| `src/_scaffold/root_wiring.rs` | `Wired::status()` 三个臂；`WIRED_TIER_COUNT` 11→**14**、`ASSEMBLED_TIER_COUNT` 9→**6**；三个 getter；`interaction_selftest` 加 **29** 条读数（`rank.*` 9 / `name.*` 8 / `local_player.*` 12） |
| `client/tools/assemble_check.gd` | `WIRED_TIER` 三槽 + `TIER_TALLY` 14/2/6/0 + 期望串 74→**103** 条 + **+9** 条交互断言（每格 3 条，分别指 订阅 / 发布 / 状态） |
| `docs/161-manager-gaps.md` | §0 档位分布、§2 三行 ✅、新增 §2.1、§4 G1 结案 + 新 G7、§5/§6 标完成、§7 C5/C6 两条就地更正、§9 验收数字 |

### 54.5 观测口（我方自造，原版没有）

`RootWiring::interaction_selftest` 现在覆盖 **14** 个 manager、**103** 条 `名字=值`。
三格各自的读数都**按同一套口径**写：每个块里至少有 **一条订阅**（`*.subs`）、
**一条发布**（`*.emitted` / `*.outbox_after_replay` / `*.tags`）、**一条状态**（`*.rank_of` /
`*.name_of` / `*.present_after` / `*.ids*`）——这正是"升档意味着真的接上了"的最小证明。

⚠️ **幂等口**：`local_player.*` 那一段末尾把 `connected` / `connection_id` / `player_ids`
**复位**到"没连上"。原版没有这个操作，纯粹是探针的可重复入口（`assemble_check` 会连调两次比对）；
`rank.*` / `name.*` 不需要复位（末尾各自删掉自己写的那一行）。

### 54.6 断言 before → after

| 套件 | before | after |
|---|---|---|
| `cargo test --offline` | 1694 | **1710**（+16） |
| `cargo test --offline --features gdext-bindings` | 1800 | **1816**（+16） |
| `client/tools/assemble_check.gd` | 217 / 0 | **226 / 0**（+9） |
| headless 14 个脚本合计 | 1818 | **1827**（其余 13 个逐项不变） |
| `selftest` | 714 / 0 / 1 skip | **714 / 0 / 1 skip** |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637** |

### 54.7 遗留 / 未做（下一步该干什么）

1. **`Rank` 的 `+0x08` 是否进序列化**（`docs/161` G3）**仍开**：`set_rank` 造的载荷是三个 dword
   （`+0x08` flag / `+0x0c` rank / `+0x10` player），而 `docs/07` §3.3 记的线上体只有两个字段。
   定案要么读序列化那张跳转表的 67 臂、要么抓一次真实报文 —— **不阻塞** `wired`（档位不要求布局轴）。
2. **`LocalPlayer` 的第五道门那张表**（G7）语义未知；我方**没有**实现它，
   所以"同一个 `player_id` 第二次 `player_info` 该不该再发 5 连发"这件事我方行为与原版**可能不同**。
3. 剩 6 个 `assembled`：`Soldier`（`add_soldier` 指纹锚）/ `Graphics`（168 B 的 `0xa8` 之后）/
   `ComputerPlayer`（要抓 bot 局）/ `FunctionHistoryRecorder`（先裁 33/35 口径）/ `Color`（`+0x10`）/
   `GameState`（⛔ 禁区 `src/game.rs`）。排序见 `docs/161` §6。
   ⚠️ **2026-11-09 任务 77 之后只剩 2 个**（`ComputerPlayer` / `GameState`），其余四格已在 §55 升 `wired`。
4. 本轮**没有**碰 `client/src/**`、`src/game.rs`、`src/lib.rs`、`dispatch/`、`fixtures/`。

## 55. 再升 4 格：`Color` / `Soldier` / `Graphics` / `FunctionHistoryRecorder`（2026-11，任务 77）

> 依据 [`161-manager-gaps.md`](161-manager-gaps.md) §2/§6 与 `dispatch/77`。
> 上一轮（§54）把 `Rank` / `Name` / `LocalPlayer` 升完，剩 6 格；本轮做**静态可解的四格**，
> 留 `GameState`（⛔ `src/game.rs` 禁区）与 `ComputerPlayer`（要抓一次 bot 局的 `BotData.state`）。
> 档位分布 **14 / 2 / 6 / 0 → 18 / 2 / 2 / 0**。

### 55.1 四格的地址级证据（x86，全部本轮复跑；arm64 只用来定名）

| 槽 | `new`（构造点） | 订阅（调用点 → 闭包槽 `+0x20` → 处理器） | 发布（`add_event` 点 → tag） |
|---|---|---|---|
| 21 `ColorManager` (120 B) | `0x465620`（call 点 `0x517e9f`；建盒 `0x524140`，`alloc 0x90`） | `new_connection_event`(len 0x14) `0x4656a5` → `0x957dc0+0x20`=`0x465600` → `0x465460`；`entity_removed_event` `0x4656f6` → `0x957de8+0x20`=`0x4655e0` → `0x465570` | `0x464fb6`（`add_team_color`）/ `0x465517`（整表重播）——tag **61**；`0x465570` 体内零 `add_event` |
| 5 `SoldierManager` (72 B) | `0x455760`（call 点 `0x517af8`；建盒 `0x522890`，`alloc 0x60`） | `new_connection_event` `0x4557e5` → `0x956980+0x20`=`0x455740` → `0x455570`；`entity_removed_event` `0x455836` → `0x9569a8+0x20`=`0x455720` → `0x4556d0` | `0x455616`（整表重播）——tag **15**；`0x474ba5`（`add_soldier`，内联进 `0x474a10`）——tag **15**；级联 `0x444fd0`——tag **14** |
| 16 `GraphicsManager` (168 B) | `0x469390`（call 点 `0x517d73`；建盒 `0x522710`，`alloc 0xc0`） | `new_connection_event` `0x469415` → `0x958330+0x20`=`0x469350` → `0x468d80`；`entity_removed_event` `0x469466` → `0x958358+0x20`=`0x469370` → `0x469220` | three setters：`0x468cde`(**51**)/`0x468bce`(**53**)/`0x468abe`(**55**)；整表重播 `0x468eac`/`0x468fe6`/`0x469122` = 51/53/**55** |
| 19 `FunctionHistoryRecorder` (48 B) | `0x3f10a0`（call 点 `0x517e27`；`alloc 0x48`） | `function_info_event`（`0x1bfccd`, len **0x13**）`0x3f115a` → `0x955050+0x20`=`0x3f1080` → `0x3f0e40` | **零**（`0x3f0e40` 体内无 `add_event`）——"发 0 条"是**正面证据** |

### 55.2 四个字段级结论（上一轮登记的缺口）

1. **`Color` 的 `+0x10`（`docs/161` G2）= 容器弱引用**：`Weak<RefCell<GraphwarModuleContainer>>`。
   建盒 `0x524237` 写入；调用点 `0x517e8c` 按**弱计数**（`[r15+8]`）+1（同批的 `0x517e83` 按**强计数**
   `[r14]` +1 = 事件通道 Rc）。本模块 4 个函数对 `M+0x10` **零读点**（同一扫描能看到
   `+0x18/+0x30/+0x38/+0x48/+0x60/+0x68`，所以是有界否定）。⇒ 120 = `0x18` 头 + `0x30` 占用表 + `0x30` 队池表。
2. **`Soldier` 的 `add_soldier`（G4）**：x86 侧**没有独立函数**，正文内联进
   `GraphwarGameStateManager::add_soldier_to_player`（`0x474a10`，`panic::Location` 命中
   `src/graphwar_soldier_manager.rs:65:26`），块 `0x474b38–0x474bab`。**它发 `SoldierInfo`(15)**：
   `0x474b50` 原子计数器（`0x9c10c0`）发一个新兵 id 当 **key**、`ebp`（owner）当 **value** 插入
   （`0x474b65`），再 `0x474b8d movabs 0x8000…000` + `0x474b97 add rax,0xf` → `0x474ba5` 发 (15)。
   ⇒ **键值极性 = 士兵 → 主人**（观测），旧文档的"默认广播/推断"升级为观测。
   ⚠️ 这条同时暴露 `tools/addr_probe.py tags` 的**盲区**：`movabs 0x8000…000 + add rax,N` 被记进 tag 0，
   所以按 tag 数点数会漏掉它（`docs/161` C10）。**任务 83 已修**（认第四形态）：tag 0 2235 → **2106**、
   tag 15 45 → **46** 处，`0x474b8d` 现在由工具直接归到 tag 15 ⇒ 本节这条结论**不变**，且可复跑。
3. **`Graphics` 的 168 B（旧说法"`0xa8` 之后还有 `0x30` 字节"）是错的**：`0xa8 = 168` 正好是
   `size_of`，三张表 `+0x18/+0x48/+0x78` 各 `0x30` 铺到 `+0xa8` 结束；没解的是**表前面**的 `0x18` 头
   （`+0x00` 弱自句柄 / `+0x08` 事件通道 Rc / `+0x10` 容器 Weak，建盒 `0x522710` 逐条写）。
   第三处重播 tag 也逐位复核完：`0x469035 movabs 0x8000…033` + `0x46903f or rdx,4` = **55**，
   三支共用提交代码（`0x46910e` 从 `rsp+0x10` 取 tag）⇒ 这才是"字面量扫描只看到基址"的原因。
4. **`FunctionHistoryRecorder` 的 33/35 裁决（G5）= 35**：订阅名串 `0x1bfccd` = `function_info_event`
   （全文唯一引用点）+ 处理器闸 `isize::MAX+0x24` = `0x8000…0023` = 35；`function_fire_event`(33) 的串
   只有 2 个引用点（都在名字↔tag 表里）、tag 33 的 3 处 materialize 也**没有订阅者**
   〔任务 83 四形态复扫：tag 33 仍**恰好 3 处** `0x3cab13/0x3caba7/0x470f3a` ⇒ 不变〕。
   ⇒ 常量改名 `EVENT_FUNCTION_INFO_TAG`（值仍是 35），旧名 `EVENT_FIRE_TAG` 留作别名
   （`tests/last_five.rs` 在用，本任务不许改 `tests/`）。48 B 布局同批解出：
   `Vec`（cap/ptr/len 三个字）+ 弱自句柄 + 事件通道 + 容器 Weak。

### 55.3 代码落点

| 文件 | 改动 |
|---|---|
| `src/graphwar_color_manager.rs` | 头三字常量（`SELF_WEAK_OFFSET`/`EVENT_QUEUE_OFFSET`/`CONTAINER_WEAK_OFFSET`/`HEADER_SIZE`）+ `subscribed`/`outbox` + `handle_new_connection_event` + `take_outbox`/`outbox_len` + 3 条内联测试 |
| `src/graphwar_soldier_manager.rs` | `subscribed`/`outbox`（元素是**本模块的** `SoldierEvent`，因为 `tests/` 里那份 `#[path]` 编译不带 `events.rs`）+ `handle_new_connection_event` + `handle_entity_removed_event_emitting` + 2 条内联测试；§2 的"Mutex/锁字"就地更正 |
| `src/graphwar_graphics_manager.rs` | 头三字常量 + `subscribed` + `handle_new_connection_event` + 2 条内联测试；§2.1/§2.2 补第三处重播与 168 B 切法 |
| `src/function_history_recorder.rs` | `EVENT_FUNCTION_INFO_TAG`（+旧名别名）/ `SUBSCRIPTIONS` / `subscribed` + `outbox`（元素是**空枚举** ⇒ 编译期钉住"发 0 条"）/ `handle_function_info_event` 三道闸 / `clear_for_probe` / 3 条内联测试；文档 §裁决 |
| `src/_scaffold/root_wiring.rs` | `Wired::status()` 四个臂、`WIRED_TIER_COUNT` 14→18、`ASSEMBLED_TIER_COUNT` 6→2、`interaction_selftest` 四段（+32 条）、22 槽台账单测、`color_manager()`/`history()` 取回口 |
| `client/tools/assemble_check.gd` | `WIRED_TIER` 四槽 + `TIER_TALLY` + 期望探针表（135 条）+ **12 条**新断言（四格各 3 条：订阅 / 发布 / 状态） |

### 55.4 观测口（我方自造，原版没有）

`RootWiring::interaction_selftest` 现在覆盖 **18** 个 manager、**135** 条 `名字=值`
（本任务 +32：`color.*` 8 / `soldier.*` 7 / `graphics.*` 9 / `history.*` 8）。
每格仍是"一条订阅 + 一条发布 + 一条状态"的最小组合。

⚠️ **幂等口**：`soldier.*` 用固定 id 让 `add_soldier` 落在**同一行**（表长不变）；
`graphics.*` / `color.*` 末尾各自删掉自己写的那一格；`history.*` 末尾 `clear_for_probe()`
（原版这条 `Vec` 只写不删 ⇒ 那个 `clear` 是**验收侧的重置**，不是复原行为）。

### 55.5 断言 before → after

| 套件 | before | after |
|---|---|---|
| 档位分布 | 14 / 2 / 6 / 0 | **18 / 2 / 2 / 0** |
| `cargo test --offline` | 1710 | **1730**（+20 = 新增内联测试 10 条 × 两个编译单元） |
| `cargo test --offline --features gdext-bindings` | 1816 | **1836**（+20） |
| `client/tools/assemble_check.gd` | 226 / 0 | **238 / 0**（+12） |
| headless 14 个脚本合计 | 1827 | **1839**（其余 13 个逐项不变） |
| `selftest` | 714 / 0 / 1 skip | **714 / 0 / 1 skip**（跑 1 次就过） |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637** |

### 55.6 遗留 / 未做

1. **`FunctionHistoryRecorder` 的消费点仍未知**（上下键翻历史）：全库没有 `Vec<FunctionData>` 的读取点，
   两份二进制的 `"ui_up"`/`"ui_down"` 也搜不到 ⇒ 要么真机抓一次按键，要么接受"只写不读"。
   **不阻塞** `wired`（档位只要求订阅/发布/断言）。
2. **`FunctionData.color` 到底是"颜色"还是"段位"**：处理器查的那张表在**某个模块的 `+0x18`**，
   `Color` 的占用表与 `Rank` 的表都在这个偏移 ⇒ 取的是哪个模块仍**未定**（缺 `0x46e580` 的 TypeId 归属）。
   本字段仍是**推断**。
3. **`Color` 的随机流口径**：原版起点用一次 `random::<u64>()`、兜底三次 `random::<u8>()`（线程局部 ChaCha）；
   我方用 `SeqRng` 替身，只验判定规则。要逐位复现"第 n 个玩家拿到什么颜色"必须接真 ChaCha 流。
4. **`Graphics` 的贴图侧**在 `GraphwarTextureLoader`（另一个模块），本任务没碰。
5. `ComputerPlayer` 仍是 `assembled`（要抓一次 bot 局的 `BotData.state`）；`GameState` 仍卡 `src/game.rs` 禁区。

## 56. 回放的**驱动**搬进 Rust：`GwReplayDriver` —— 按 **tick** 推进，不按帧（2026-11，任务 81）

**一句话**：`play_screen.gd` 里"回放怎么往前走"的那一层 —— **tick 时钟 / 事件泵 / 结算批落地 /
"事件类型 → 重画哪层"的分派** —— 搬进了 Rust（`src/_scaffold/replay_driver.rs` +
`replay_driver_class.rs` 的 `GwReplayDriver`）；判据不是我们的手感，而是 **`docs/06` §44 量到的
`pumps ≡ ticks`**：原版的事件泵**只在 tick 那一圈里跑**，所以**按帧写的驱动天然是错的**。
GDScript 只剩"递 `delta` / 读报告里的三个重画标志 / 摆节点"。

本轮**只做回放驱动**。联机、关卡坐标、`_judge_shots`、「打不全就全部复原」、`drive_frame` 接线
**原样保留并登记**（§56.6）——`dispatch/81` §1 也是这么派的。

### 56.1 边界（沿用 54/67 号）

| 进 Rust（本轮） | 留 GDScript（本轮没动的） |
|---|---|
| **定步累加器**：`dt → n 个 tick`，余数留下 | 把 `delta` 从引擎交进来（`_process(delta)`） |
| **事件泵**："泵几次"由 tick 数决定，`pumps ≡ ticks` | —— |
| **消费顺序**：`事件.tick <= 当前 tick`，按文件顺序 | —— |
| **结算批**（`CalculatingResults` → `ExecutingResults` → 延迟段）在哪一拍落地 | 结算那一拍**画什么**（本轮：只更新状态行，不动节点） |
| **事件类型 → 重画哪一层**（`dirty_actors/layout/shot`） | 真的去重摆实体 / 重铺障碍 / 重画弹道 |
| 局面累加（`ReplayState`，原版模块，**早就**在 Rust） | 读局面摆节点（`_sync_entities()` 等） |
| 播放控制（`play/pause/toggle/seek/step_event`） | 三颗播放键的**图标与禁用态** |

判据仍是 `dispatch/81` §2 那句：**GDScript 里不许再出现"根据游戏状态决定做什么"的分支**。
本轮删掉的那条正好是"根据事件类型决定做什么"——它虽然属于视图分派，但**与"谁消费事件"绑在一起**：
两份消费顺序就是两份真理（旧的 24 行 `match` 在 `_apply_replay_events` 里）。

### 56.2 落地位置（文件 / 类型 / 接口）

| # | 位置 | 内容 | 档位 |
|---|---|---|---|
| 1 | `src/_scaffold/replay_driver.rs`（800 行） | 纯逻辑 `ReplayDriver`：定步累加器、`drive_frame` / `drive_ticks`、结算批、`PumpReport`；**17 条 `#[cfg(test)]` 断言** | 节奏 **观测**（§44）；界面时序 **我方自定** |
| 2 | `src/_scaffold/replay_driver_class.rs`（557 行） | `GwReplayDriver`（`#[class(base=RefCounted)]`，43 个 `#[func]`）：路径/加载、局面查询、批表、驱动、播放控制 | **我方外壳**（原版没有这个类） |
| 3 | `src/_scaffold/mod.rs` | 两个 `pub mod` + 一句"这是什么"（纯逻辑不带 `#[cfg]`，所以 `cargo test` 直接测；外壳类在 `gdext-bindings` 下） | —— |
| 4 | `client/src/screens/play_screen.gd` | 只改回放那一段（§56.4）：建驱动器、递 `dt`、按三个标志摆节点 | —— |
| 5 | `client/tools/play_flow_check.gd` | **135 → 183 条**（+48：第 10–16 组） | **验收工具** |

⚠️ **文件归属（诚实标注）**：原版这一层的**真名未知**。`docs/78` §1 只给出两个模块名
（`graphwar_replay_player.rs` 读盘 + 局面累加 / `graphwar_replay_control.rs` 回放列表屏），
而 `graphwar_replay_control::process`（`0x4c6f40`，8784 字节）里**播放时钟的具体形态没解**
（那份模块文档 §4 自己写着"未知"）。所以：**局面累加**用原版模块 `graphwar_replay_player.rs`
（现成的，一个字没改）；**驱动**放在 `_scaffold`，因为它没有可指认的原版函数归属。
等哪天 `0x4c6f40` 的时钟被逐条读出来，这个类应当并回 `graphwar_replay_control`。

### 56.3 按 tick 怎么走：§44 的五条真值 → 代码落点 → 断言

| # | `docs/06` §44 的真值（5 次运行 / 12 856 个 tick，**观测**） | 本实现的落点（`replay_driver.rs`） | 钉它的断言 |
|---|---|---|---|
| 1 | tick 率恒 **60.00/s**（帧率 30→67 五档全中，70 s 零漂移） | `TICK_PERIOD_NS = 16_666_666`（`:73`）+ `accum_ns` 整数累加 | `period_gives_sixty_ticks_per_second`（60 s ⇒ 3599–3600 tick）；`play_flow_check`「200 ms = 12 tick」 |
| 2 | **`pumps ≡ ticks` 逐帧严格相等** | `drive_ticks_inner`（`:422`）：`for _ in 0..n { tick(); pump(); }` —— 泵在循环体**里面** | `pumps_equal_ticks_and_zero_tick_frames_pump_nothing`；`play_flow_check` 逐帧比 `report.ticks == report.pumps`（120 帧，0 帧不符） |
| 3 | 默认帧率下 **10.9% 的帧一个 tick 都不推**（`0:507`） | `drive_frame`（`:365`）：`n == 0` ⇒ 记 `zero_tick_frames` 并**直接返回**（一次都不泵） | 同一条测试的 `zero_tick_frames == 60`（120 帧 × 1/120 s）；`play_flow_check` 同名断言 |
| 4 | 长帧追赶**无上限**（SIGSTOP 1 500 ms ⇒ 单帧 **91** 圈） | 循环里**没有任何计数/限幅**；`MAX_FRAME_NS` 只是 f64 溢出护栏（3600 s） | `long_frame_catches_up_without_cap`（1.5 s ⇒ 90 tick）；`play_flow_check`「> 60，旧 `.gd` 必挂」 |
| 5 | 顺序恒 **`TP`**（tick `0x518499` → 泵 `0x51849f`） | 同上：一个循环体里先 `ticks += 1` 再 `pumps += 1`（`stats` 分开记，能自查） | `stats().pumps == stats().ticks`（两条独立的计数） |

**两处刻意的偏离（都写进代码注释与 §56.6）**：

1. **`delta` 我们读了**。原版不读（§44.5 指令层 0 处 `xmm` + 行为层 `--fixed-fps 10` 双证），
   原版读的是 `GraphwarTickHandler::get_time_to_tick` 的**墙钟**；headless 里没有墙钟，
   读墙钟会把每条断言变成竞态。⇒ `dt` 只当墙钟的**替身**，并且提供确定性原语
   `drive_ticks(n)`（`GDScript` 侧 `advance_ticks`）。**节奏**仍服从上表五条。
2. **"对局中"门用的是 `playing`**，不是原版 `[backend+0x1e0]`（`0x515dd1`，菜单 28 个 1 s
   窗口实测 0/s）。回放屏没有"对局"概念，我们拿"用户按了播放"当同一件事。

**结算批**（`docs/136` §2 的窗口形状，401 份冻结语料上量过）：
批切分**没有第二份实现** —— 直接借 `replaydiff::split_batches`，本文件只把它的**消息下标**
换成 **tick**（`:486`）。为什么换 tick：内核播放器的游标是"内核解析器"的下标，批切分是
"replaydiff 解析器"的下标，两套解析器**不保证下标相同**（一个有 `skipped_lines`、一个直接报错）；
`tick` 是两份解析器里同一个数。落地判据在 `settle_due`（`:460`）：`exec_tick <= 当前 tick` 的批
**按序全记**——长帧一次跨三批时 `settled == [0,1,2]`，**不跳批**。
跳转（`seek`）走 `resync_batches`（`:479`）：越过的批**直接算已结算但不报**（跳转不是"驱动"）。

### 56.4 GDScript 侧 before → after

**代码行**（去掉注释与空行；同一口径两头都量过）：

| 函数 | before | after | 变化 |
|---|---|---|---|
| `_apply_replay_events` | **23**（遍历事件 + `match kind` 三组） | **10** | 三个 `dirty_*` 布尔 + 结算计数；分派表进 `ReplayDriver::mark_dirty`（`:445`） |
| `_replay_tick` | 7（`advance_dt` → 非空才派发） | 5 | 一行 `advance_dt(dt)` + 一行派发 |
| `_begin_replay` | 49 | 48 | 建 `GwReplayDriver` 代替 `GwReplayPlayer.setup(f)`；路径过 `ProjectSettings.globalize_path` |
| `_replay_sync_actors` | 18 | 18 | 数据来源换成 `_replay.actors()`（形状一致，一行没改） |
| `_replay_draw_shot` | 38 | 40 | 颜色/函数文本改问驱动器（`has_color`/`color_of`/`function_of`/`soldier_owner`） |
| `_replay_status_text` | 12 | 14 | 多报"批 x/y（相位）" |
| `replay_state()` | 20 | 26 | 多给 `phase` / `batches` / `batches_settled` / `batch_note` / `stats` |
| `_replay_draw_last_shot` | 7 | 7 | 读 `last_shot()`（`state.shots[...]` 的取法进 Rust） |
| `_on_replay_button` | 14 | 14 | 只是命令转给驱动器 |

播放屏本体：**3 068 → 3 093 行**（代码行 2 099 → **2 094**，注释 780 → **810**，空行 190 → 190）。
⚠️ **净行数是 +25，不要说"文件变短了"**：删掉的是 13 行 `match` 分派，加回来的是 6 行结算计数，
再把"为什么这么写"的证据注释补到 `AGENTS.md` §0 第 5 条的要求。**判据不是行数**，是这张表：
真正退场的是**那份 426 行的 GDScript 局面机不再被播放屏调用** —— `_replay.advance_dt` 现在打的是
Rust，`_replay.state.*` / `_replay.file.*` / `_replay.obstacles_for_view()` / `_replay.mode_indices()`
在播放屏里**已归零**（`play_flow_check` 第 16 组逐条钉住）。

### 56.5 三处接口上的说明（GDScript 侧要改的）

1. **`advance_dt()` 的返回值从"事件数组"变成"报告字典"**：
   `{frames, ticks, pumps, events, kinds, dirty_actors, dirty_layout, dirty_shot, settled, tick,
   cursor, batches_settled}`。`kinds` 仍**逐条**给事件名（自检要拿它跟独立扫描比对）。
2. **`load(path)` 只认原生路径**：`user://` / `res://` 是 Godot 的方案，换算留在视图层
   （`ProjectSettings.globalize_path`）。内核不解释 Godot 的 URI。
3. **`load()` 之后时钟停在第一条事件的 tick 上、并把那一拍消费掉**（旧实现是显式
   `seek(first_tick)`）；`seek()` 仍是"从头重放"（保证局面恒等于 `state_at(tick)`）。
4. **`GwReplayPlayer` 那份 `.gd` 还在**（426 行）。播放屏已不再用它，但 `selftest.gd`
   仍用它做 canonical 的三端对拍，而 `client/src/play/*.gd` 不在本任务允许改的范围内
   ⇒ **两份实现暂时并存**，登记在 §56.6 第 1 条。

### 56.6 诚实清单（本轮之后**仍然**留在 GDScript / 没搬的）

| # | 还没搬的 | 量级 | 档位 | 缺什么 |
|---|---|---|---|---|
| 1 | **`GwReplayPlayer` 本体**（`client/src/play/replay_player.gd`，426 行）—— 与内核 `graphwar_replay_player.rs` 重复的局面机 | 426 行 | **我方重复** | 播放屏已不用它；剩 `selftest.gd` 在用。**下一轮**：把 selftest 的那 6 条对拍改打 `GwReplayDriver`，然后删掉这份 `.gd`（`client/src/play/` 不在本轮允许改的范围内） |
| 2 | **联机局全套**（`_online_*`） | ~400 行 | 服务端权威 | 与 §53.6 #4 同一条（`docs/134`/`docs/139`），本轮未动 |
| 3 | **关卡靶子/障碍坐标**（`_target_positions` / `_level_obstacles`） | ~30 行 | 数目 **逐位**、坐标**我方自定** | 与 §53.6 #6 同一条（`docs/118` §8 #16） |
| 4 | **`_judge_shots`**（命中纯计算） | ~65 行 | 内核 `hit_test` 已**逐位** | 与 §53.6 #2 同一条 |
| 5 | **「打不全就全部复原」**（`_apply_target_reset`） | ~20 行 | **推断** | 与 §53.6 #1 同一条（语料 397 份 **0 次**部分命中） |
| 6 | **`drive_frame` 接线**（`KernelBus` 的 60 Hz 定步） | 3 行 | —— | 与 §53.6 #3 同一条。**本轮没接**（`root_wiring.rs` 归 79 号；`src/game.rs` 禁区） |
| 7 | **原版回放界面的时序与控件** | —— | **未知** | `docs/78` 只给出场景名；`0x4c6f40` 的播放时钟没解 ⇒ 本轮驱动是**我方自定**，只有**节奏**借了 §44 的真值 |
| 8 | 回放里的**特效**（`EffectInfo`）只记不画 | —— | 推断 | 与联机那条同一个缺口（`GwPlaneView` 没有特效图层，`docs/139` §7） |

⚠️ 本轮**没有**碰 `src/game.rs` 结算、`fixtures/`、`dispatch/`、`root_wiring.rs`、
`assemble_check.gd`、`graphwar_local_player_manager.rs` / `graphwar_computer_player_manager.rs`。

### 56.7 断言（before → after）与复现

| 套件 | before | after |
|---|---|---|
| `cargo test --offline` | 1730 | **1747**（+17：`_scaffold::replay_driver::tests`） |
| `cargo test --offline --features gdext-bindings` | 1836 | **1853**（+17，同上；外壳类不写 `#[func]` 单测） |
| `client/tools/play_flow_check.gd` | 135 | **183**（+48：第 10–16 组，见文件头表） |
| headless 14 个脚本合计 | 1839 | **1887**（其余 13 个逐项不变：assemble 238 / base 117 / curve 96 / draw 235 / entity 366 / function 132 / gdext 24 / obstacle 116 / plane 96 / process 49 / recovered 57 / signal 155 / spike 23） |
| `selftest` | 714 / 0 / 1 skip | **714 / 0 / 1 skip**（跑 **2** 次都过；第一次因为 `examples/serve_match` 没编而多 2 条 skip，编出来就回到 714） |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637**（`replay_attrib --drive fire|batch --policy default`、`batch_conv --policy strict`，快照 401 份） |
| 档位分布 | 18 / 2 / 2 / 0 | **18 / 2 / 2 / 0**（`docs/coverage-matrix.tsv` 只变了 `src_tree_sha256` 与文件/`fn` 计数：111/3009 → 113/3112） |

```bash
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<你的私有 target>
cargo test --offline                                   # 1747
cargo test --offline --features gdext-bindings         # 1853（这一档**最后**跑，否则 .so 没 gdext）
cargo build --offline --features gdext-bindings --example serve_match   # selftest 的四前置之一
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd   # PLAY_FLOW 183 passed
"$GODOT" --headless --path client -- --selftest                             # 714 / 0 / 1skip
cargo test --offline --lib -- replay_driver                                 # 17 条
```

⚠️ 又踩了同一串坑（记下来省下一个人半小时）：**`export A=1 B=$A/...` 在同一句里 `$A` 是空的**
⇒ `HOME=/home`、`XDG_DATA_HOME=/data`，回放目录找不到、存档写不进去，一跑 `selftest` 就是
638/7failed（看着像回归，其实是环境）。**分两句 export**。

### 56.8 这条线的证据等级（能给什么、不能给什么）

| 结论 | 证据 | 档位 |
|---|---|---|
| tick 率 60/s、`pumps ≡ ticks`、0-tick 帧、追赶无上限、顺序 `TP`、`delta` 不读 | `docs/06` §44（5 次运行 / 12 856 tick / 8 个钩子 / 正负对照） | **观测** |
| tick ↔ 60 Hz | `docs/35` §2（113 个 `TickReply` 样本） | **观测** |
| 批窗口形状（`CalculatingResults`→`ExecutingResults`→延迟段）与批内顺序 | `docs/136` §2 + `replaydiff::split_batches` 在 401 份语料上的统计 | **观测** |
| 局面累加（哪条事件改哪个字段） | `docs/133` §3 + 三端同格式对拍（§5） | **推断** |
| 驱动的**界面时序**（几帧一次、按哪个键做什么） | —— | **我方自定**（原版未观测） |
| "驱动按 tick 走"这件事在**我们的客户端**里成立 | 17 条 cargo 断言 + 48 条 headless 断言（其中第 14 组与第 15 组是**两份独立实现**互比：Rust 驱动 vs 本脚本自己扫回放文本；`canonical` vs 旧 GDScript 局面机逐字符） | **回归保护**（`AGENTS.md` §0.2：不是复原证据） |

> 一句话别读错：**节奏是观测来的，"回放该这么播"仍然是我方自定**。
> 本轮真正钉死的是"**泵必须跟着 tick 走**"这一条 —— 它同时被 §44 的运行时和本轮的断言固定住，
> 而"每帧泵一次"那种写法现在会在 headless 里直接红。

---

## 57. 退役旧回放局面机：`replay_player.gd` 426 → 65 行，selftest 13 条改打 `GwReplayDriver`（2026-11，任务 84）

`dispatch/84` 的一句话：**内核里有两份局面机** —— `src/graphwar_replay_player.rs`（原版模块）
与 `client/src/play/replay_player.gd`（426 行 GDScript 副本）；81 号把驱动的流程搬进 Rust（§56）
之后，后者只有 `selftest` 还在用，就成了纯维护负担。本轮把它退役。

顺序是**硬要求**（`dispatch/84` §1 提醒②）：**先把旧实现的期望值固化成夹具 → 再改 selftest →
最后删代码**。反过来做的话，"新实现等于旧实现"这件事就只剩新实现自己在说。

### 57.1 固化的夹具：`fixtures/replay_player84.txt`（21 个键 / 48 行）

| 列 | 是什么 |
|---|---|
| **来源** | **只由旧实现算出来**：`GwReplayFile.load_path(样本)` → `GwReplayPlayer.new().setup(f)`，再按 `selftest.gd` 第 3、4 组**同一串调用**取值 |
| **样本** | `$HOME/.local/share/godot/app_userdata/Graphwar/replays/1793897298`（= `.reference/replays/gw2-replays-snapshot/replays/1793897298`；104 条事件，tick 1..2276） |
| **生成** | `"$GODOT" --headless --path client --script res://tools/_gen84.gd -- --write`（**一次性脚本，未入库**；`-- --verify` 拿夹具回头核旧实现 ⇒ `FIXTURE_CHECK keys=21 mismatches=0`） |
| **格式** | `key<TAB>value`；`#` 开头注释、空行忽略；值里不含制表符 |
| **里面是什么量** | **时钟 7 个**：`first_tick`(1) / `last_tick`(2276) / `tick_after_setup`(1) / `tick_after_half_second`(31) / `tick_after_pause_1s`(31) / `tick_after_2x_half_second`(91) / `tick_delta_2x_half_second`(60)；**局面 10 个**：tick **550 / 1000 / 2168 / 2169 / 2276** 各一组 `canonical_tick_<t>` 与 `cursor_tick_<t>`（游标 81 / 84 / 101 / 102 / 104）；**生死 2 个**：`alive_232_tick_2168`(1) / `alive_232_tick_2169`(0)；**事件步进 2 个**：`next_event_tick_from_tick_1`(2) / `prev_event_tick_from_that_tick`(1) |

取值那一段（旧类被删之后，要复核就从 git 历史里把它捞出来重跑这段）：

```gdscript
var p := GwReplayPlayer.new().setup(f)
p.play(); p.advance_dt(0.5);                      # → tick_after_half_second
p.pause(); p.advance_dt(1.0);                     # → tick_after_pause_1s
p.speed = 2.0; p.play(); p.advance_dt(0.5);       # → tick_after_2x_half_second
p.seek(550); p.canonical(); p.cursor              # → canonical_tick_550 / cursor_tick_550
p.seek(2169); bool(p.state.alive.get(232, true))  # → alive_232_tick_2169
p.seek(1); p.step_event(); p.step_back_event()    # → next_event_tick_from_tick_1 / prev_…
```

`canonical` 那 5 行里 tick 550/2168/2169/2276 与 §56 三端对拍过的四个串**逐字符相同**
（`diff` 0 处）⇒ 夹具没有把三端对拍的价值丢掉（Python `tools/replay_state.py` / 内核 C ABI / 旧 `.gd` 三方同格式）。

### 57.2 selftest 那 13 条 before → after（`_test_replay_player()` 第 3、4 组）

⚠️ `dispatch/84` 写的是"那 6 条"（16 轮报告的口径），**实际是 13 条**：第 3 组 5 条播放模型 +
第 4 组 8 条局面。**全改、一条不剩、判据一条不改**，只是被验的实现从 `.gd` 换成驱动：

| # | 原来打 `GwReplayPlayer` | 现在打 `GwReplayDriver` | 期望值取自夹具的键 |
|---|---|---|---|
| 1 | `player.current_tick()` | `tick()` | `tick_after_setup` |
| 2 | `player.last_tick` | `last_tick()` | `last_tick` |
| 3 | `play(); advance_dt(0.5)` | `play(); advance_dt(0.5); tick()` | `tick_after_half_second` |
| 4 | `pause(); advance_dt(1.0)` | `pause(); advance_dt(1.0); tick()` | `tick_after_pause_1s` |
| 5 | `speed=2.0; play(); advance_dt(0.5)` | `set_speed(2.0); play(); advance_dt(0.5)` | `tick_after_2x_half_second` |
| 6 | `seek(550); canonical()` | `seek(550); canonical()` + `cursor()` | `canonical_tick_550` / `cursor_tick_550` |
| 7 | `seek(2168); canonical()` | 同左 | `canonical_tick_2168` / `cursor_tick_2168` |
| 8 | `seek(2169); canonical()` | 同左 | `canonical_tick_2169` / `cursor_tick_2169` |
| 9 | `state.alive.get(232)` | `actors()` 里 id=232 的 `alive` | `alive_232_tick_2168` / `_2169` |
| 10 | `seek(2276); canonical()` | 同左 | `canonical_tick_2276` / `cursor_tick_2276` |
| 11 | 往回跳 vs 新建播放器 | 往回跳 vs 新建**驱动器**，且**都**等于夹具 | `canonical_tick_1000` / `cursor_tick_1000` |
| 12 | `step_event()` | `step_event()` | `next_event_tick_from_tick_1` |
| 13 | `step_back_event()` | `step_back_event()` | `prev_event_tick_from_that_tick` |

13 → **15** 条 `_expect`：多出的两条是**夹具可读**（21 键）与**驱动可载入**（`load()` 成功）；
其余 13 条一一对应，第 6–11 条顺带把 `cursor` 也钉住（夹具里两件都固化了，判一次就够）。
`GOLDEN_TICK_*` 四个常量**从 selftest 里删掉**（唯一真值来源改成夹具，不留第二份）。

### 57.3 删了什么 / 为什么文件没有整份消失（**任务前提被证伪**）

`client/src/play/replay_player.gd`：**426 → 65 行**（`git diff --numstat` = `+27 / −388`）。
删掉的是**局面机本体**：`state` 字典与 `_reset_state()`、`apply_event()` 的 20 个 `match` 分支（覆盖 23 类事件）、
`canonical()`、`advance_dt / advance_to / seek / step_event / step_back_event`、
`actors() / obstacles_for_view() / target_positions() / mode_indices() / team_index() / summary()`、
`GwReplayFile` 依赖与 tick 时钟常量 `TICKS_PER_SECOND`。

**留下的只有 4 个纯查表静态函数**（`axis_index / function_index / turn_index / time_index`：
字符串进、整数出，无状态、无副作用、不看回放）。原因不是"顺手留"，而是**删不动**：

> `client/src/screens/play_screen.gd`（本轮**禁区**）`_begin_replay()` 第 2170–2173 行还有
> 4 处活调用 `GwReplayPlayer.axis_index(...)` / `function_index` / `turn_index` / `time_index`。
> **实测**（整份文件移走 → `--import` → `--quit-after 5`）：
> ```
> SCRIPT ERROR: Parse Error: Identifier "GwReplayPlayer" not declared in the current scope.   ×4
> ERROR: Failed to load script "res://src/screens/play_screen.gd" with error "Parse error".
> ```
> ⇒ **整个播放屏解析失败**（`selftest` 会在几百条上同时红）。

⇒ 完全删除必须同时改播放屏那 4 行（改成调驱动侧同一张表），那是**另一个任务**。
本轮在允许范围内做到"局面机归零"，并把这条登记进 §57.8 #1。

> **89 号已完成**（2026-11-10）：那 4 行改成问 `GwReplayDriver` 的静态查表函数，
> `client/src/play/replay_player.gd` **整份删除**（66 → 0 行）—— 见 **§59**。

### 57.4 新增的"旧局面机不许长回来"断言（`play_flow_check.gd` 第 17 组，2 条）

| 判据 | 现在的实现 |
|---|---|
| **方法表** | `GwReplayPlayer` 若还在，**不许**有这 16 个：`setup / advance_dt / advance_to / apply_event / canonical / seek / step_event / step_back_event / actors / obstacles_for_view / target_positions / current_tick / progress / finished / mode_indices / team_index` |
| **源码** | `res://src/play/replay_player.gd` 若还在：**≤ 80 行**，且不含 `func apply_event` / `func canonical` / `func advance_dt` / `func _reset_state` / `"obstacles": []` / `"shots": []` / `TICKS_PER_SECOND` |

`dispatch/84` 的「要做什么」第 4 条原话是"加一条 headless 断言：**旧类名已不存在**"。这一条**做不到**（同上：禁区里的 4 处调用），
所以退一格成"旧**局面机**已不存在"：类名还在，但它已经没有任何局面/时钟能力 ——
而且只要有人把其中任何一块加回来，上面两条就红。

> **89 号**把这两条**升级**成更强的判据（类不存在 + 文件不存在 + `client/src/**` 里
> 可执行引用 0 处 + 18 个用例逐值复现旧表）—— 见 §59.4。上表"≤ 80 行"这条已不适用。

### 57.5 行为一致性：**逐位相同**，不是近似

| 对拍 | 量 | 结果 |
|---|---|---|
| `seek(t)` 逐 tick | 旧 `.gd` `canonical()` vs 驱动 `canonical()`；`t` = **117 个**（全部事件 tick ∪ 每 25 tick ∪ 550/1000/2168/2169/2276） | **0 处不同** |
| 同 117 个 tick | 旧 `cursor` vs 驱动 `cursor()` | **0 处不同** |
| `advance_dt` 序列 | 44 帧（40×0.5 s + 1.0 + 0.25 + 2×(1/60)）后逐帧 `current_tick()` vs `tick()` | **0 处不同** |
| 夹具自核 | 21 个键 vs 旧实现现值（`--verify`） | **keys=21 mismatches=0** |

⇒ 判据要的每一个量都是**逐字符/逐位相同**（`canonical` 是 `%.6f` 文本，比的是**字符串**）。

**唯一一处已知偏离（不是本轮引入、也碰不到判据）**：旧 `advance_dt()` 把 `dt` **夹到 1.0 s**，
驱动**不夹**（§56 文件头第 2 条已登记）。本轮把它量了出来：

```text
dt=0.50  old_tick=31   new_tick=31    same
dt=1.00  old_tick=61   new_tick=61    same
dt=1.50  old_tick=61   new_tick=91    DIFF   ← 旧实现夹到 1.0 s（60 tick）
dt=2.00  old_tick=61   new_tick=121   DIFF
```

selftest 用的最大 `dt` 就是 1.0 s ⇒ 这条偏离**碰不到任何断言**。按 `dispatch/84` §5，
本轮**没有**把它"顺手修成一致"（那是语义改动，要另开任务）。

### 57.6 残留引用（`grep` 全仓，2026-11-10）

| 位置 | 是什么 | 处置 |
|---|---|---|
| `client/src/screens/play_screen.gd:2170–2173` | **4 处活调用** `GwReplayPlayer.axis_index(...)` 等 | ⚠ 禁区，未动；这是 §57.3 留下的**唯一**理由 |
| `client/src/screens/play_screen.gd:291–292` | 注释"那份 `.gd` 还在…自检仍在用它做 canonical 的三端对拍" ⇒ **已过期** | ⚠ 禁区，未动（本轮改后自检**不再**用它） |
| `client/src/app/app.gd:328` | 注释"播放/暂停由 `GwReplayPlayer` 自己接管" ⇒ 81 号起就已过期 | ⚠ 不在允许范围 |
| `client/src/play/replay_file.gd:34` | 注释"见 `GwReplayPlayer` 的游标模型" ⇒ 游标模型已删 | ⚠ `client/src/play/**` 本轮只许删 |
| `client/src/play/replay_player.gd` 自身 | 4 个纯查表函数 + 说明（65 行） | **保留**（§57.3） |
| `client/tools/*.gd`、`src/_scaffold/replay_driver_class.rs:20` | 断言表 / 注释里的历史名 | 保留（都是"已退役"的判据与说明） |

`client/src/play/` **没有空**（还剩 `function_input / keyboard_input / player_showcase /
replay_file / replay_player`），所以没有目录要清。

> **89 号后**：上表第 1 行已解（4 处调用改成问驱动）、第 2 行已清（`play_screen.gd:291–292`
> 的注释改成"已整份删除"）、第 5 行已删（文件不存在，`client/src/play/` 因此**少了一个文件**，
> 仍剩 4 个 + 2 个 `.uid`）；第 3 行（`app.gd:328`）与第 4 行（`replay_file.gd:34`）
> **仍不在允许改的范围内**，重新登记在 §59.6。

### 57.7 断言（before → after）与复现

| 套件 | before | after |
|---|---|---|
| `cargo test --offline` | 1753 | **1753**（本轮**没改任何 `.rs`**：只改 GDScript + 加夹具） |
| `cargo test --offline --features gdext-bindings` | 1859 | **1859**（同上） |
| `selftest`（`-- --selftest`） | 714 / 0 / 1 skip | **716 / 0 / 1 skip**（+2，见 §57.2） |
| `client/tools/play_flow_check.gd` | 183 | **185**（+2：第 17 组） |
| headless 14 个脚本合计 | 1890 | **1892**（其余 13 份逐项不变：assemble 241 / base 117 / curve 96 / draw 235 / entity 366 / function 132 / gdext 24 / obstacle 116 / plane 96 / process 49 / recovered 57 / signal 155 / spike 23） |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637**（`batches` 1080、`kind_seq` 1075 同；401 份冻结快照） |
| manager 档位 | 19 / 2 / 1 / 0 | **19 / 2 / 1 / 0**（本轮不碰任何 manager；`docs/161-manager-gaps.md:414` 未动） |
| `coverage_matrix.py --check` / `check_doc_refs.py` | OK | **OK**（`src/` 一个字没动） |

```bash
export RUSTUP_HOME=<ws>/.reference/rustup
export CARGO_HOME=<ws>/.reference/cargo-home
export CARGO_TARGET_DIR=<你的私有 target>
export GODOT=<ws>/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cargo test --offline                                   # 1753
cargo test --offline --features gdext-bindings         # 1859（**最后**跑，否则 .so 没 gdext）
cargo build --offline --features gdext-bindings --example serve_match
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd   # PLAY_FLOW 185 passed
"$GODOT" --headless --path client -- --selftest                            # 716 / 0 / 1skip
```

⚠️ **本轮撞到一条 selftest 的既有 flake（不是本轮引入，已 A/B 证实）**：连跑到第 3 次时
LAN 大厅那两条会**成对**红 —— `本地房间列表初始为空（实际 1）` 与
`底部 Join IP 宽度 = 屏宽×0.2（LobbyButtonContainer.gd，期望 12.8）`。
A/B：把本轮改动全部 `git stash` 回基线（426 行旧局面机仍在）连跑 **4** 次 ⇒ **第 3 次同样红这两条**
（712 passed / 2 failed），其余 3 次 714/0/1；本轮改动连跑 **9** 次 ⇒ 第 3、7 次红这两条
（714 passed / 2 failed），其余 7 次 **716/0/1**。两边的总数差恒等于 +2（本轮新增的两条），
**红的是同两条、同一组（LAN 大厅）**，与回放无关。成因未查（嫌疑：跨进程 LAN 发现残留 ⇒
两条同时红）。⇒ **`selftest 714/0/1` 这个护栏在"连跑"姿势下仍有 1/4~1/5 的假红**，
复核时先看是不是这两条（`docs/18` §10.3 的种子钉死只治了关卡生成那一条，治不了这条）。

### 57.8 遗留 / 未做

| # | 项 | 状态 | 缺什么 |
|---|---|---|---|
| 1 | `replay_player.gd` **整份删除** | 只剩 4 个纯查表函数（65 行） | 播放屏 `_begin_replay()` 那 4 行（`client/src/screens/play_screen.gd`，本轮禁区）改成调驱动侧同一张表 ⇒ 之后可整份删 |
| 2 | `play_screen.gd:291–292` / `app.gd:328` / `replay_file.gd:34` 的**过期注释** | 未改 | 同上（禁区 / 本轮只许删）；文字见 §57.6 |
| 3 | selftest 的 **LAN 大厅 flake**（2 条成对红，≈1/4） | 已 A/B 定位到**基线也有** | 另开任务（本轮允许范围里没有它） |
| 4 | `advance_dt` 的 `dt > 1.0 s`：旧实现夹、驱动不夹 | **刻意偏离**（§57.5） | 要改语义就另开任务（`dispatch/84` §5 明令不许"顺手修成一致"） |
| 5 | 回放界面的时序与控件 | **未知** | 与 §56.6 #7 同一条（`0x4c6f40` 的播放时钟没解） |

> **89 号后**：#1 已完成（`replay_player.gd` 整份删除）、#2 只剩 `app.gd:328` /
> `replay_file.gd:34` 两处注释（禁区，§59.6）；#3/#4/#5 **不变**。

## 58. **此处故意不接**：`KernelBus::drive_frame` 不进播放屏（决策 + 触发条件），并把它钉成会红的断言（2026-11-10，任务 85）

> 数字与实测证据在 [`06-verification.md`](06-verification.md) **§49**；本节只写**客户端这一侧**的结论、
> 不许再动的地方、以及下一轮怎么接着做。
> 相关前史：§44（原版节奏真值）、§48（那条循环的逐指令形态）、§52.5 / §53.6（两次评估后没接）、
> §56（回放已经改成按 tick 推）、§57（旧回放局面机退役）。

### 58.1 结论

**不接。** `client/src/screens/play_screen.gd` 的 `_process` 里**不出现** `drive_frame`，
`src/_scaffold/...` 那两处候选接线点（Rust 根节点的 `process`、播放屏的 `_process`）**本轮一处都没动**。

一句话判据：**接线会改"读数"，不会改"画面"**（`docs/06` §49.1 实测：内核钟从 0.49 推到 60，
画出来的准备圈弧**逐位没变**），而**可见时序的真缺口在消费者**——
曲线的揭示仍走 `_advance_curve(delta)` 的**帧累加**（`play_screen.gd:1038`），
原版那条路是 `get_fractional_tick`（`0x519530`）每帧喂 `GraphwarPlane::draw` 的喂点循环。
先把驱动接上 = 屏幕上什么都没变、`frames()/ticks()` 却从 0 变成每秒 +65/+60，
**下一个人会以为曲线是 tick 驱动的**。这种"看起来接上了"比"诚实地空着"贵得多（`AGENTS.md` §0 第 6 条）。

### 58.2 `V` 到底是哪一支（本轮实测，替换 §52.5 第 2 条的措辞）

| | 谁在供 `V` | 生产里会不会走到 | 依据 |
|---|---|---|---|
| **代偿支**（现在走的） | `set_ring(id, …, v=_curve_tick)` + `set_ring_base(id, _curve_tick)`（`play_screen.gd:1246–1249`） | **会** | `_curve_tick` 是帧 delta 累加、每发重置、到 `_curve_final_tick` 饱和的**假钟** |
| **真查询支** | `EntityDrawer::kernel_clock()` → `KernelBus::fractional_tick()`（`entity_drawer_class.rs:1288`，原版 `0x4b2e10`） | **不会**：要求"位置表非空 **且** 门 attach"，生产里两者都没有 | `client/src/**` 72 个 `.gd` 里 0 处 `pos_set_position`/`kernel_push_position`/`gate_attach` |

⇒ §52.5 说的"接上会静默改 `V`"要**拆成两半**：**读数**会被改（`fractional_tick` 0 → 60·t），
**画面**不会改。而"把 V 单独接到内核钟"有确定后果：`H = min(π/6 + (V − base)/60, 1.0733775)`，
`base` 还是 `_curve_tick`（≈1）⇒ H **立刻饱和**，准备圈永远全开（实测张开 1.0472 → 2.1468 rad）。
**V 与 base 是一对相位**，只能同一支钟、同一改动里换。

### 58.3 触发条件（写成可执行的三条 + 一条会红的断言）

```text
T1  V 与 base 同时换支：`set_fractional_tick(_, _curve_tick)` / `set_ring(…, _curve_tick)` /
    `set_ring_base(_, _curve_tick)` 三处实参同时不再用 `_curve_tick`，
    或 EntityDrawer 位置表出现生产写入者（`kernel_push_position`；原版在 0x3e3347）
T2  门有对应物：在**联机局**与**回放局**各量一次 0x518400 的每秒次数
    （原版门 = `0x515dd1` 判 `[backend+0x1e0]`；我方只有 `_running`，而它在联机/回放也为真）
T3  生产路径出现 `tick_event` 的订阅者（否则泵只是在抽干队列：实测无订阅者时投递 0 条）

落地顺序（**别跳步**）：T1 → 同一改动里加 `if <对局中>: drive_frame(delta)` → 再删 `_advance_curve` 的累加。
先删后接会有一帧两倍速；先接后删 = 两只钟并存一版。
```

`client/tools/play_flow_check.gd` **5.1 组的最后一条**就是 T1 的 tripwire：T1 一到它变红并指回本节。
同一处还有两条**不许悄悄改**的前提断言：播放屏里没有 `drive_frame`、曲线仍按帧 delta 推。

### 58.4 本轮新增/改动的断言（回归保护，不是复原证据）

| 脚本 | 组 | 新增 | 条数 |
|---|---|---|---:|
| `client/tools/process_loop_check.gd` | 第 9 组「生产路径不接驱动」 | ① 生产源码扫描（`client/src/**` 72 个 `.gd`，0 命中；正对照 = 本脚本自己在调 `drive_frame`）② 无订阅者时泵照跑但队列被抽干、投递 0 条 ③ **接上之后 5 个读数变成什么**（65 帧 / 1 秒 ⇒ 60 tick、60 泵、125 探针、5 帧 0 tick） | **49 → 66** |
| `client/tools/play_flow_check.gd` | 5.1 / 5.2 组 | V 的三处实参、位置表无生产者、T1 tripwire、**弧逐位不变**、正对照**饱和**（`last_arc` 的 12 个实参） | **185 → 199** |

**变异测试**（证明这两组不是"永远绿"）：在 `_process` 里插一行 `drive_frame` ⇒
`PROCESS_LOOP 64 passed, 2 failed` / `PLAY_FLOW 198 passed, 1 failed`；把 `set_ring` 的实参改成 `0.0`
（假装 T1 到达）⇒ `PLAY_FLOW 197 passed, 2 failed`（含 tripwire）。两处还原后全绿。

### 58.5 遗留 / 未做

| # | 项 | 状态 | 缺什么 |
|---|---|---|---|
| 1 | 播放屏 `_process` 接驱动 | **故意不接**（本节） | §58.3 的 T1/T2/T3 |
| 2 | 曲线揭示改成"按 `fractional_tick`" | 未做（`_advance_curve` 仍是帧 delta） | 原版喂点循环（`GraphwarPlane::draw` 的喂点段）逐条读出来 |
| 3 | `EntityDrawer` 位置表的生产写入者（原版 `0x3e3347`，远端事件处理器） | 未接 | `graphwar_remote_event_handler` 那个模块 |
| 4 | 原版 `base`（`map[i]`）的写入者 | **未知**（§46.6） | 与 §58.2 的"同一支钟"是同一件事，先解它 |
| 5 | 回放里同时有两个 tick 源会不会打架 | **推断**（`GwReplayDriver` 自己按 tick 推） | 跨线程观测（原版服务端线程另有 60/s 的泵，`0x451be5`） |

## 59. 退役收尾：`replay_player.gd` **整份删除** —— 播放屏那 4 行改成问 Rust（2026-11-10，任务 89）

`dispatch/89` 的一句话：84 号把旧回放局面机删到只剩 4 个**纯查表静态函数**，
唯一挡住整份删除的是 `client/src/screens/play_screen.gd::_begin_replay()` 里那 4 行
`GwReplayPlayer.axis_index(...)` 等（84 号时 `client/src/screens/**` 是禁区）。
本轮把那 4 行改掉，文件整份消失。

### 59.1 那 4 行改成了什么（选项 A：搬进 Rust）

| 行（`_begin_replay()`） | 84 号 | 89 号 |
|---|---|---|
| 轴档 | `GwReplayPlayer.axis_index(String(snap.axis_mode))` | `GwReplayDriver.axis_index(...)` |
| 函数档 | `GwReplayPlayer.function_index(...)` | `GwReplayDriver.function_index(...)` |
| 回合制档 | `GwReplayPlayer.turn_index(...)` | `GwReplayDriver.turn_index(...)` |
| 时限档 | `GwReplayPlayer.time_index(...)` | `GwReplayDriver.time_index(...)` |

**为什么是 A（Rust）而不是 B（视图层小工具类）**：

1. **表的内容本来就是 Rust 的东西。** 档位下标 = **线上枚举的声明顺序**，那张唯一的权威表是
   `src/_scaffold/protocol.rs::WIRE_VALUE_ENUMS`（`docs/07` §5.2：serde `unknown_variant` 的
   指令形状穷举出 **8 张 VARIANTS 表**，全 `.text` 没有第 9 张 —— **逐位**）。
   新实现**不抄名字**：`wire_index(enum_name, value)` 在表里取**位置**即下标。
   放 GDScript = 那 14 个字符串的**第二份**，正是 84 号刚删掉的那种重复。
2. **方向一致**：`§56`/`§57` 的结论是"回放流程归 Rust"，本轮延续；且**没有**引入新的
   GDScript 局面机（任务书 §2 明令）。
3. **成本最低**：4 个 `#[func]` 是**静态**纯函数（字符串进、整数出，无状态、不看回放），
   播放屏只换了类名一个词，`_begin_replay()` 的其余 48 行一字未动。

落点：

| 文件 | 内容 |
|---|---|
| `src/_scaffold/replay_driver.rs` | `wire_index()` + `axis_index / function_index / turn_index / time_index`（纯逻辑，`cargo test` 直接测） |
| `src/_scaffold/replay_driver_class.rs` | 4 个 `static #[func]`（透传；`GwReplayDriver` 的 `#[func]` 43 → 47） |

**兜底与旧表逐值相同**（这一点是行为一致性，不是新设计）：不认识的字符串
⇒ 轴 `3`（`EveryUnit` = `GwModes.AXIS_DEFAULT`）/ 函数 `0` / 回合制 `0` / 时限 `5`（`TimerInf`）。
旧 `.gd` 的两个三元表达式与两个 `match` 尾 `return` 就是这个数，**原样搬过来**。

### 59.2 这张表本身的证据（本轮**没有**新增证据，只是换了落点）

* **"名字 → 下标"**：`WIRE_VALUE_ENUMS` 的顺序 = 枚举声明顺序（`docs/07` §5.2，**逐位**）；
  另用 `repr(u8)` 的 `crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode}` 与
  `graphwar_turn_manager::TurnMode` 对拍（`mode_index_matches_wire_enums`，14 个名字逐项）。
* **"下标 → 界面档位"**：`docs/133` §3.3（400 份真实回放里 4 个字段的全部取值与出现次数）+
  `docs/92` §6 的连点观测。⚠️ 这一步是 **观测 + 推断**（没有直接观测到原版把
  `AxisModeInfo` 的字节喂给哪个按钮档位），84 号登记过，本轮未改判。

### 59.3 断言：84 号的两条升级成五条（`play_flow_check.gd` 第 17 组）

| # | 判据 | 84 号 | 89 号 |
|---|---|---|---|
| 1 | 类在 `ClassDB` 里不存在 | "存在但不许有 16 个局面方法" | **不存在**（`ClassDB.class_exists == false`，类又回来直接红） |
| 2 | 源文件不存在 | "≤ 80 行、无局面写法" | **`FileAccess.file_exists == false`**（`res://src/play/replay_player.gd`，0 行） |
| 3 | `client/src/**` 里**可执行**引用 0 处 | — | 逐行扫 **71** 个 `.gd`（删掉一份之后是 71；84 号时是 72），**整行注释跳过**（"这文件删了"写进注释最有价值）；命中即红 |
| 4 | 第 3 条的正对照 | — | 同一个扫描器必须扫到 `GwReplayDriver`（实际 **6 处**）⇒ 0 命中才有效（`AGENTS.md` A.4） |
| 5 | 旧表被**逐值**接上 | — | `REPLAY_MODE_CASES` **18 个用例**（14 个已知取值 + 4 个兜底），期望值**来自旧实现**（删文件前抄下来） |

**变异测试**（证明这几条不是永远绿；两处都还原后再跑）：

| 变异 | 结果 |
|---|---|
| 往 `play_screen.gd` 末尾插一行 `const _TMP89_MUTANT := GwReplayPlayer` | `PLAY_FLOW 205 passed, 1 failed`，点名 `res://src/screens/play_screen.gd:3097` |
| 把 `["time_index", "Timer5m", 4]` 改成 `5` | `PLAY_FLOW 205 passed, 1 failed`，`time_index(Timer5m)=4≠5` |

### 59.4 数字（before → after）

| 套件 | before | after | 备注 |
|---|---|---|---|
| `cargo test --offline` | 1753 | **1756** | +3：`mode_index_tests`（旧表逐值 / 兜底 / 与 `repr(u8)` 对拍） |
| `cargo test --offline --features gdext-bindings` | 1859 | **1862** | 同上，同一批 +3 |
| headless 14 个脚本合计 | 1923 | **1930** | 只有 `play_flow` 变：199 → **206**（+4 新入口断言、+3 第 17 组）；其余 13 份**逐项不变**（assemble 241 / base 117 / curve 96 / draw 235 / entity 366 / function 132 / gdext 24 / obstacle 116 / plane 96 / process 66 / recovered 57 / signal 155 / spike 23） |
| `selftest` | 716 / 0 / 1 skip | **716 / 0 / 1 skip** | 本文件**没改**（禁区）；连跑 2 次干净 |
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637** | 引擎逻辑一字未动；`batches` 1080、`kind_seq` 1075 同 |
| `coverage_matrix.py --check` | OK | **OK**（重跑生成物） | `src_fns` 3119 → **3131**（`_scaffold` 里新增 12 个 `fn`）、`src_tree_sha256` 变 |

```bash
export CARGO_HOME=<ws>/.reference/cargo-home CARGO_TARGET_DIR=<你的私有 target>
export GODOT=<ws>/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cargo test --offline                                     # 1756
cargo test --offline --features gdext-bindings           # 1862（**最后**跑，否则 .so 没 gdext）
cargo build --offline --features gdext-bindings --example serve_match   # selftest 的两条联机用例要它
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd   # PLAY_FLOW 206 passed
"$GODOT" --headless --path client -- --selftest                            # 716 / 0 / 1skip
# 三轴（401 份冻结快照）
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive fire  --policy default --json f.jsonl  # 内容命中 647
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive batch --policy default --json b.jsonl  # 内容命中 647
cargo run --release --offline -q --example batch_conv   -- --dir <快照> --policy strict                                   # 内容 637 / 种类 1075
```

⚠️ **一个操作坑（本轮实测）**：跑 `selftest` 时要 `export CARGO_TARGET_DIR`，否则它找不到
`examples/serve_match` ⇒ 两条联机用例**自跳过**（`640 passed / 0 failed / **3** skipped`）。
那不是红，但会让人误读成"selftest 退步 76 条"。

### 59.5 客户端还能不能起

`--import` 干净（无 Parse Error）；随后 14 个 headless 脚本全绿（上面 1930 条），
`selftest` 716 条全绿 ⇒ `play_screen.gd` 与整个 `client/src/**` 解析正常、
`GwReplayDriver` 的 4 个**静态**方法在 GDScript 里两种调用姿势都通
（`GwReplayDriver.axis_index("EveryUnit")` 直接调 = 3；实例 `call("axis_index", …)` = 3）。
"静态 `#[func]` 能不能被 GDScript 直接调"**本轮实测确认可以**（`godot` 0.5 / 4.7.2；
`about()` 早就在用同一形状，但之前没有任何调用点，等于没验过）。

### 59.6 残留引用（`grep` 全仓，2026-11-10 本轮）

| 位置 | 是什么 | 处置 |
|---|---|---|
| `client/src/screens/play_screen.gd:291–292` | 84 号登记的过期注释（"那份 `.gd` 还在…自检仍在用它做三端对拍"） | ✅ **已清**：改成"已在 89 号整份删除" |
| `client/src/play/replay_player.gd` | 文件本身 | ✅ **已删**（66 → 0 行；`client/src/play/` 剩 4 个 `.gd` + 2 个 `.uid`） |
| `client/src/app/app.gd:328` | 注释"播放/暂停由 `GwReplayPlayer` 自己接管"（81 号起就过期） | ⚠ **不在允许改的范围内**（允许清单里没有 `client/src/app/**`）⇒ 登记 |
| `client/src/play/replay_file.gd:34` | 注释"见 `GwReplayPlayer` 的游标模型"（游标模型 84 号已删） | ⚠ `client/src/play/**` 本轮**只许删** ⇒ 登记 |
| `client/tools/selftest.gd:2139 / 2243` | 注释里的历史说明（夹具来源） | ⚠ `selftest.gd` 是禁区 ⇒ 登记（都是注释，`#` 开头） |
| `client/src/screens/play_screen.gd:2117` | 注释里的历史说明（"旧实现在这里建…，89 号整份删除"） | 保留（**故意**：历史就该写在这一行旁边） |
| `client/tools/play_flow_check.gd`、`src/_scaffold/replay_driver*.rs` | 断言表 / 说明里的历史名 | 保留（判据与出处） |

⇒ `client/src/**` 的**可执行**引用 0 处；剩余 4 处全是注释，3 处在本轮禁区。

### 59.7 遗留 / 未做

| # | 项 | 状态 | 缺什么 |
|---|---|---|---|
| 1 | `app.gd:328` / `replay_file.gd:34` / `selftest.gd` 的过期注释 | 未改 | 需要下一轮把这三处列进允许清单（纯注释，零风险） |
| 2 | "下标 → 界面档位"这一步 | **观测 + 推断**（§59.2） | 直接观测：原版把 `AxisModeInfo` 落到 `TurnTimeButton`/`AxisModeButton` 档位的运行时证据（回放里换模式后按一下 UI 反查） |
| 3 | `docs/133` §3.3 的取值分布是否仍是最新 | 沿用 84 号的 400 份样本口径 | 快照语料是冻结的 401 份，没有新样本 ⇒ 分布不变 |
| 4 | `GwReplayDriver` 的 `#[func]` 现为 47 个（43 + 4） | 已改 | 若将来把"模式表"独立成一个 `GwWireModes` 类（按原版模块名归位）更贴近原版分层，但**原版没有这个类名的证据** ⇒ 本轮不猜 |

## 60. `GraphwarGameStateManager` 的事件层搬出 `src/game.rs`：3 个处理器 + 7 条订阅（2026-11-10，任务 95）

**一句话**：最后一格 `assembled` 的**位置问题**解决了 —— 7 条订阅（`SUBSCRIBED_EVENTS`）+
发件箱/入件（`GsmEvents`）+ **3 个真有实体的处理器**搬进 `src/graphwar_game_state_manager.rs`，
容器里装的仍是 `game::Match`（**没加壳**），三轴一位未动；但**档位仍是 19 / 2 / 1 / 0**，
因为复核发现另外 **4/7 个处理器在我方一行实现都没有**（缺的是**行为**，不是位置）。

### 60.1 判据与前提的证伪

任务 86 的结论是"卡 `src/game.rs` 禁区、缺的是实现位置不是证据"。任务 95 只放开"搬移"，
于是先复核前提："`src/game.rs` 里现有 **7 处** `fn …handler` / `handle_tick` 形态的实现"
—— **不成立**：

```text
grep -nE "fn .*handle" src/game.rs          → 2 处（handle_tick / handle_entity_removed）
+ note_skin_graphics（名字里没有 handle）    → 共 3 处
```

另外 4 个处理器（`new_connection` `0x477140` / `connection_removed` `0x477540` /
`function_points` `0x4758b0` / `chat_message` `0x473d00`）在 `src/` 里**一行都没有**，
不是"写在别处的同一个逻辑" ⇒ 本轮**不搬、也不写**（写就是**新行为**，越了"只许搬移"的红线）。

### 60.2 搬了什么（函数体一字未改）

| 处理器 | 原地址 | 原位置 | 现位置 |
|---|---|---|---|
| `handle_tick` | `0x470840` / 816 B | `Match::handle_tick`（`src/game.rs`） | `src/graphwar_game_state_manager.rs` 的 `impl Match` |
| `handle_graphics_info`（`skin_graphics_info_event`） | `0x4741a0`（arm64 `0x4aa304`） | `Match::note_skin_graphics` | 同上 |
| `entity_removed` 的处理器 | `0x476a20` | `Match::handle_entity_removed` | 同上 |

搬过去的三处**只多了一行** `self.events.deliver(...)`（入方向：这条事件真的到了这个处理器）。
`src/game.rs` 侧只留 `// 原版边界：…（已搬走，见 …）` 的横幅与一个 `pub events: GsmEvents` 字段 +
`new()` 里一行初始化 —— 那是**事件层本身的落点**（86 号说的"要加 `outbox`"就是它），不是新行为。

### 60.3 事件层的形状

```text
src/graphwar_game_state_manager.rs
  SUBSCRIBED_EVENTS[7]  ← 名字 / 判别值 / 原版处理器名 / 订阅点 0x477c92… / 处理器入口 / 体内 add_event 数 / 我方有没有实现
  GsmEvents { subscribed, outbox, delivered } + take_outbox / outbox_len
  impl Match { handle_tick, note_skin_graphics, handle_entity_removed, subscribed_events, take_outbox, outbox_len, delivered_events }
```

7 条订阅、10 处 `add_event` 的分布是**本轮自己复跑**的（不再抄 86 号的表）：

```bash
$PY tools/addr_probe.py --so ../.reference/game/libgraphwarrust.so dis 0x477bc0 | grep -c "slot 0x9bac88"   # 7
for a in 0x470840 0x477140 0x476a20 0x477540 0x4758b0 0x4741a0 0x473d00; do … grep -c "slot 0x9bac80"; done
# → 1 4 1 2 1 1 0（合计 10，与 86 号逐条相同）
```

三个**判别值**也读出来了：`0x470a49` → 30 `GameStateInfo{1}`、`0x476bbe` → 44 `EffectInfo`、
`0x4742b9` → 56 `EntityEffectInfo{id, 3=Ash}`。⇒ 订阅方向 7/7 落进代码；发方向只有
`handle_tick` 那一类（到期的 `DestroyObstacle`(41)）真的落地，另外两处**没有接**（照实记 `0`）。

### 60.4 数字（本人重跑，私有 target；`src/game.rs` 只减不增）

| 项 | 改前 | 改后 |
|---|---|---|
| 三轴 `fire` / `batch` / `batch_conv` | 647 / 647 / 637 | **647 / 647 / 637**（每搬完一轮都重跑） |
| `cargo test --offline` | 1756 | **1761**（+5：新文件的 5 条 inline 测试） |
| `cargo test --offline --features gdext-bindings` | 1862 | **1867**（同上） |
| `client/tools/assemble_check.gd` | 241 / 0 | **244 / 0**（+3：`game_state` 的 订阅 / 发布 / 状态） |
| 交互读数（`manager_probe_selftest`） | 145 条 / 19 个 manager | **151 条 / 20 个 manager**（+6 条 `game_state.*`） |
| headless 14 个脚本合计 | 1930 | **1933**（只有 `assemble_check` 241→244，其余 13 个逐项不变） |
| `selftest` | 717 / 0 / 1 skip | **717 / 0 / 1 skip**（`selftest.gd` **没动**） |
| 档位分布 | 19 / 2 / 1 / 0 | **19 / 2 / 1 / 0**（不升，理由见 §60.5） |

### 60.5 为什么仍不升档

`wired` 的判据是"接容器 + **事件流两个方向都指到指令** + 有最小交互断言"。
本轮 ① ③ 都齐了（① 一直齐、③ 从 0 → 6 条），② 只有**订阅方向**落地：

* 4/7 个处理器**没有实现**（要写新行为）；
* 已实现的 2 个登记表处理器（`entity_removed` / `skin_graphics_info`）在原版体内**各发 1 条**
  事件（44 / 56），我方**不发**。

⇒ 把这一格报成 `wired` 就是"把 4 个没写的处理器当成已接"。判断与缺口都写在
[`161-manager-gaps.md`](161-manager-gaps.md) §2.4，下一轮要做的四件事也在那里。

### 60.6 两处**超出允许清单**的改动（都不是行为）

| 文件 | 改了什么 | 为什么必须改 |
|---|---|---|
| `src/lib.rs` | **+1 行** `pub mod graphwar_game_state_manager;` | 新文件的模块声明；不加这一行文件根本不编译（任务书的允许清单漏了这一行，按"新增复原模块"的最小需求补） |
| `tools/coverage_matrix.py` | 把新文件加进 `graphwar_game_state_manager.rs` 那条映射（`mod()` 的 ours 元组） | 否则新文件的函数**不属于任何模块**，两份生成物会漏报 —— 生成物的正确性由 `--check` 保证 |

> `docs/coverage-matrix.tsv` 与 `docs/149-coverage-matrix.md` 已按 `COVERAGE_MATRIX_UPSTREAM`
> 指向 `.reference/upstream` 重跑；`--check` 通过。该模块行现在是
> `src/game.rs+src/turnstate.rs+src/graphwar_game_state_manager.rs`，`ours_funcs` 119 → **136**。

## 61. 客户端第一次拿到**像素级真值**：主菜单 0 像素差；回放列表/回放屏/播完三屏不过 —— 缺的是**元素**不是"差一点"（2026-11-10，任务 94）

> 判据与全部数字在 [`docs/06` §53](06-verification.md)。本节只写**客户端侧要改什么**、以及哪些
> 结论还**没有**证据。工具：[`tools/frame_capture.py`](../tools/frame_capture.py)（采一侧）、
> [`tools/frame_diff.py`](../tools/frame_diff.py)（三层判据）。
> 门槛预注册：[`fixtures/frame_diff_thresholds.txt`](../fixtures/frame_diff_thresholds.txt)
> （sha256 `9cc9fcda…`）+ 增补 1（`6933d288…`）。**门槛在跑之前提交，跑完没改**。

### 61.1 一句话

以前客户端的所有断言都是**结构级**（节点在不在、字段对不对）；本轮把原版真帧和我们的帧
放到同一把尺子（L1 尺寸/主色 → L2 6×4 分区 → L3 逐像素）下量，第一次得到：

| 屏 | 结论 | 差在 |
|---|---|---|
| 主菜单 | **像素级一致**（0/2 227 200 像素，跨 3 次运行同 sha256） | —— |
| 回放列表 `ReplayLobby` | 不过 | **行的列集合不同**：我方多"文件名""大小×2"，少"关卡名"，日期没秒，图标按钮是**空框** |
| 回放播放屏 `PlayScreen`（回放模式） | 不过 | **士兵精灵 / 靶子 / 名字标签 全没画出来**；键盘与 Fire 还在；多了状态行；棋盘几何差 248/353 px |
| 播完（等 45 s） | 不过 | **原版不自动播放**（45 s 只动了 270 px 光标），我方直接跑到 `tick 2276/2276` |

⇒ 这三屏**不是"配色/字号差一点"**：最差块的平均色差 20.9–235.3 / 255，逐像素最大差 255。
主菜单能对上，说明**资产、字体、锚点那套基础设施是对的**；差的是**回放模式这一条线**。

### 61.2 回放屏：我方与原版的版式对照（同一份回放 `1793897298`）

| 位置 | 原版 | 我方 | 归属（改哪儿） |
|---|---|---|---|
| 左侧 | `⏮ ▶ ⏭` 三个**回放控制键** | 完整**表达式键盘**（C/π/e、数字、运算符 24 键） | `play_screen.gd` 没有"回放模式版式"这一层：键盘是常驻的（`LeftControls`）；原版回放屏把它换成三个播放键 |
| 右上 | 3 个竖排按钮（棋盘预览 / 皮肤 / 录像） | `Fire!` + 键盘右列 | 同上 |
| 底部 | `f(x) =` ＋ **大号函数文本** ＋ 修正常数 | `00:00 f(x) =` 输入框 ＋ **状态行**「回放 Level 0 / tick 124/2276 / 事件 64/104 / 播放中」 | 状态行是我方**自造**的（原版没有），它把 `f(x)=` 那行挤成了输入框 |
| 棋盘白底 | `x 303–1575`、`y 198–959`（1273×762），轴线交点 `(939,578)` | `x 303–1638`、`y 131–1140`（1336×1010），交点 `(971,931)` | 左锚点 `303` 两边相同 ⇒ **水平锚点对、垂直尺寸/锚点不对**（回放模式下平面的高度约束要按原版再定一次） |

### 61.3 缺元素：士兵 / 靶子 / 名字标签

同一帧里，我方**画了**准备圈的 3 个红箭头（虚线弧 + 箭头，位置比原版偏右上约 55 px），
但**没画**：

* 士兵精灵（帽子 / 脸 / 身体三段贴图 + 手脚），原版尺寸约 50 px 宽；
* 士兵名字标签（`cmdgz`，字体与位置在原版帧里很清楚）；
* 靶子（蓝环 + 红心双层圆）。

⇒ **能确定的事实**：实体表里"有这具士兵"（否则准备圈不该画出来），但**精灵与标签没落地**。
**不能确定的**：这是"实体表没喂给 `EntityDrawer`"还是"喂了但贴图/缩放算错"或"画到视口外"。
`client/tools/entity_drawer_check.gd` 里的 13 条断言是**自洽**的（喂它输入、看它发什么图元），
它证明不了"屏幕上有没有"—— 这正是本轮补上的那一层。**待查**：在回放模式下把
`EntityDrawer` 的输入表（实体数 / 皮肤 / 位置 / 队伍色）打出来，和原版帧里的位置对一次。

### 61.4 时钟：`load()` 之后该不该自己走

原版进回放屏后**停住**（45.0 s 只变了 270 个像素，bbox 是输入框光标那条 3×90 的竖条），
▶ 仍是"播放"图标；手工按下 ▶ 之后弹道才从下往上逐点揭示。
我方 `GwReplayDriver.load()` 的时钟停在第一条事件的 tick 上并**立刻开始按 60 tick/s 推进**（§56.5 第 3 条）。

⇒ 这是 `docs/06` §53 里 S3/S4 两屏"不过"的**直接原因**，也是"同一 tick 对拍"卡住的地方。
**要改的是 `GwReplayDriver` 的初始播放状态**（`load()` 之后应处于暂停），但**证据只有画面**
（原版停在载入态 + 按 ▶ 才动），**没有**指令级证据说明它内部的 `playing` 标志初值
⇒ 这条按 `观测` 记，改之前先看 §56.6 第 7 条（原版播放时钟 `0x4c6f40` 未解）。

### 61.5 诚实清单（本轮**没有**证明的）

| # | 没证明的 | 缺什么 |
|---|---|---|
| 1 | "缺士兵/靶子"是渲染层还是数据层 | 回放模式下 `EntityDrawer` 输入表的运行时打印（headless dump 也行，但要和真帧位置对） |
| 2 | 回放模式该不该有键盘 | 原版**结构**证据（节点树）没有，只有真帧；`docs/78` 的场景名不覆盖这一层 |
| 3 | 棋盘几何在**联机/战役**模式下对不对 | 战役关卡位置**不可复现**（`docs/06` §53.5 第 1 条），本轮拍不了同局面对拍 |
| 4 | 引擎补丁版（4.7.0 vs 4.7.2）对像素的贡献 | 用原版 `Graphwar.x86_64` 跑我方工程做同引擎对照（未做） |
| 5 | 主菜单"0 像素"能否推广到别的屏 | 只有主菜单这一屏做到了；其余三屏差得很远，**不能**推 |

### 61.6 复跑

见 [`docs/06` §53.8](06-verification.md) 的 4 条命令（两侧采集 → 三层判据 → 门槛 sha 自检 → 快照 403 份复核）。
两侧都是**同一条点击串**驱动（`xdotool`），没有任何"手工对准"的步骤；截图**不入库**（只入库 TSV 数字）。

## 62. 客户端侧接线：回放屏**载入即暂停** + 回放版式 + 底部只读函数框（2026-11-26，任务 T4）

> 真帧证据与逐元素数字在 **`docs/06` §55**（那一节是验收，本节是**怎么接的**）。
> 只讲客户端的三处改动：`client/src/screens/play_screen.gd`、
> `client/src/play/function_input.gd`、`src/_scaffold/replay_driver_class.rs`（只加一个快照键）。

### 62.1 `_begin_replay()`：不 `play()`、时钟放到"载入态"，曲线按 tick 揭示

改前：`_realize_replay_state()` → `_replay.play()` → 界面上按 60 tick/s 自己走完
（§53.4 ④ 就是这个差异）。改后三句：

```gdscript
var load_tick := _replay_load_tick()      # = 第 1 个结算批的 exec_tick（本样本 558）
if load_tick != int(_replay.tick()):
    _replay.seek(load_tick)
_replay.pause()
```

* **为什么不是 `first_tick`**：`with_replay` 把时钟停在 `first_tick`(1)，而这份回放的位置
  （`PosInfo`）全在 tick 6 ⇒ 停在 1 时 `actors()` 是**空表**，屏幕上没有士兵也没有靶子。
  真帧上原版载入态是有它们的。载入 tick 的可证区间是 [550,615)（详见 `docs/06` §55.2），
  实现取"第一批 `exec_tick`"（`_replay_load_tick()`，一处可改）。
* **曲线揭示量**：以前 `_set_curve()` 在回放模式直接把 `_curve_tick = _curve_final_tick`
  （"这一发已经打完了，只是重画出来"）⇒ 载入态就把整条弹道画了出来。现在
  `_replay_curve_tick()` 返回 `回放 tick − active_tick`（夹到 0..揭完），`_advance_curve()`
  在回放模式**不走墙钟**，改由 `_replay_advance_curve()` 每走一个 tick 推一格。
  `active_tick` 是 `FunctionActive{active_tick}` 事件（`ReplayState.active_tick`）——
  `GwReplayDriver::snapshot()` 新增了这一个键（`src/_scaffold/replay_driver_class.rs`），
  GDScript 侧没有第二份。
* **状态行**：`ReplayStatusBar` / `ReplayTickLabel` / `ReplayProgress` 三个自造节点**保留但永不显示**
  （`_set_replay_layout()` 里写死 `visible = false`），读数改走 `replay_state()`（新增
  `active_tick` / `curve_tick` / `curve_total` / `curve_reveal` / `layout` 五个键，都不进画面）。

### 62.2 `_set_replay_layout(on)`：一块开关，全部按 `play_screen.tscn` 的静态结构摆

| 节点 | 回放模式 | 依据 |
|---|---|---|
| `LeftButtonGrid` / `RightButtonGrid` 的持有者（`_make_grid` 造的 MarginContainer） | `visible = false` | 真帧没有键盘 |
| `FireStack`（Fire 按钮那一摞） | `visible = false`，但 `HBoxContainer` 那**一行保留 96 px** | 真帧右上角是空的、可是右三键的 y 只有按"顶行 96 + 居中"才对得上（429 vs 实测 433） |
| `LeftReplaysButtonsGrid` 的三个键 | 96×96，`icon` = `skip_backward_option` / `pause_option`↔`play_option` / `skip_forward_option` | `.tscn` 的 `icon=` + `GwIcons.FIXED` |
| `RightReplaysButtonsGrid` | **竖排**三颗 337×96（`custom_minimum_size` = `w*0.175521` = 原版 8 空格文本撑出来的宽） | `.tscn`：无 `columns` 的 GridContainer = 1 列；`text = "        "` |
| `ReplayGridRowPad`（左列，新增的空 Control） | `custom_minimum_size.y = key + 4` | 真帧：`LeftReplaysButtonsGrid` 有 6 个 child / `columns = 3`，第一行**占位但看不见**（机制未知，见 `docs/06` §55.3 第 2 条） |
| `TimerLabel` | 文本清空（**容器保留**） | 真帧：`00:00` 没有字符，但 `f(x)=` 仍从 x169 起（TimerContainer 那 140 px 还在） |
| `ShowExtraButtons` / `ChatButtonPlay` | `disabled = true`（灰面 + 暗图标 = 主题的 disabled 皮肤） | 真帧：这两颗是 `#383838`/`#888888`，另两颗是 `#1A3B2D`/白 |
| `ReplayStatusBar` | 恒 `visible = false` | `.tscn` 里没有这个节点 |

**顺序就是几何**（这条踩过一次，写下来）：原版 `LeftControls` / `RightControls` 的 child 顺序是
`[…][展开垫][键盘 grid][回放 grid][展开垫]` —— 回放块夹在**两个**展开垫中间才是竖直居中。
我方原来把回放块加在**最后一个** child 位置，两个展开垫把它一路推到屏幕底部（实测 y 964 vs 原版 581）。
另外 `GwUI.vbox()` 默认 `size_flags_vertical = EXPAND_FILL`，给"贴内容高度"的块用之前必须退回 `SIZE_FILL`。

**`ShowExtraButtons` 的两个坑**：① `.tscn` 里它是 `text = "     "`（五个空格 ⇒ 与返回键同宽 146），
我方以前是空文本（96 宽）⇒ 顶上四个开关整组右移 35 px；② `icon_alignment` 默认 LEFT，与"5 个空格 +
`expand_icon`"一起用时 Godot **不给图标留宽度** ⇒ 图标一个像素都不画（现在显式写 CENTER）。

### 62.3 `GwFunctionInput.read_only`：只读态按"不可编辑"画（颜色 + 底色 + 光标）

原版回放屏的函数框是**不可编辑**的，真帧上：文字 `(120,128,125)`、底色 `(17,33,27)`、光标 3×90。

* 文字色 = Godot 默认 `LineEdit/colors/font_uneditable_color` `(0.875,0.875,0.875,0.5)`
  叠在底色上（`120=17+206·0.5` 等三条同时成立）；`graphwar_theme.tres` 没有覆盖这个键；
* 底色：主题的 `LineEdit/styles/normal` 是 `bg_color = (0.6,0.6,0.6,**0**)`（透明）⇒
  `#11211B` 那层**不是主题给的**，是控件自己画的；不画它 `frame_diff` 的 L1
  「第一主色占比差」差 **5.735 pp**（门槛 2.0 pp，这一条单独就把 L1 判死）；
* 光标：主题 `LineEdit/constants/caret_width = 3`，真帧高度 90 px（输入框 98 高、上下各留 4）。

三处都在 `client/src/play/function_input.gd` 的 `_draw()` 里，由新开关 `read_only` 分支
（`play_screen.gd::_set_replay_layout()` 里与版式一起开关）。**非回放路径一个像素没变**
（`read_only = false` 时颜色/底色/光标都还是原来那套）。

### 62.4 实体：数据层已接、渲染层是 `src/entity_drawer.rs` 的缺陷（本任务未修）

* `_sync_entities()` 现在做三件事（都能在 `client/tools/replay_entity_dump.gd` 的 dump 里读到数字）：
  ① 士兵/靶子都 `spawn_entity`（靶子的来源是 `_replay.target_positions()`，**不是**一条缺失的
  `set_targets()` 调用）；② 外观从回放的 `Skin/Face/HatGraphicsInfo` 读
  （`_replay.graphics("skin"/"face"/"hat", id)` → `set_entity_look()`，本样本士兵 =
  `face_paint_2 / asian / asian_hat`）；③ 回放模式**不填 `prep` 表** ⇒ 准备圈箭头不画
  （真帧：原版棋盘上 0 个纯红像素）。
* **渲染层画不出来**：`entity_drawer::sprite_transform` 的 x 缩放是 `(s/60)·(128/tex_w)`
  （⚠ 2026-11-26：这行是**错的公式**，已修成 `(s·k/60)·(128/tex_w)`，见 `docs/06` §58；
  修好后 face 精灵 26×26 已画出来，**仍缺 hat / body 两个部件与名字标签**）
  ⇒ 精灵宽度恒为 `128/60 = 2.13 px`（与 `size`、与贴图尺寸都无关），真帧是 46×37 px。
  这条公式来自 x86 `update_sprite`（`0x4b9530`）的读数，但**它画不出真帧**；而
  `tests/entity_drawer.rs` 与 `client/tools/entity_drawer_check.gd` 都在同一条公式上自洽断言
  ⇒ 又一次"自写断言只证明自洽"（`AGENTS.md` §0.5）。修它要动 `src/entity_drawer.rs` +
  两处既有断言，**超出 T4 的授权**，故只留诊断（`docs/06` §55.5 / §55.8 第 2 条）。

### 62.5 `selftest.gd` 里被**改掉的 4 条旧断言**（条数不变：717 → 717）

它们断的正是被真帧推翻的"我方自定交互"，不是回归保护的一部分，逐条写明：

| 旧断言 | 新断言 | 为什么 |
|---|---|---|
| 「进入回放即**开始播放**（我们自定的交互）」 | 「进入回放即**暂停**：`playing=false` 且 5 s 墙钟后 tick 不动」 | 原版不自动播放（§53.4 ④ + 本次 `docs/06` §55.0 ①） |
| 「回放进度条**可见**（我们自定）」 | 「自造的 `ReplayStatusBar` **不显示**」 | 原版底部只有一行（§53.4 ③） |
| 「回放状态显示当前 tick」读 `ReplayTickLabel.text` | 改读 `replay_state()["tick"]`（不进画面的只读接口） | 同上 |
| 「tick 550 的弹道由内核重算出来（>1 点）」 | 挪到「tick 700（> `active_tick` 615）」 | 揭示量现在跟 tick 走；550 那一刻**一个点都不该画** |

另外 `client/tools/play_flow_check.gd` / `entity_drawer_check.gd` 等**一个字没动**。

## 63. 回放列表（S2）行结构按原版重做：五段 = [录制时间(带秒·UTC)] [关卡名] [4 个模式图标] [▶]；**整屏 0 像素差**（2026-11-25，`dispatch/T5`）

### 63.1 结论与改动面

`client/src/screens/replay_lobby.gd` 的 `_entry()` **整段重写**（原来是 5 个自造列：文件名 /
日期+字节 / 6 个空框 / ▶ / 字节），现在按 `recovered-src/replay_entry.tscn` 的 21 个节点逐段照抄：

```text
HBoxContainer(separation 4)
├ ScrollContainer / MarginContainer(NameContainer, LanLobbyFontResize.gd) / Label(ReplayName) ← 录制时间(UTC,带秒)
├ MarginContainer(GameNameContainer) / Label(GameName)                                        ← 关卡名
├ MarginContainer(ModeContainer) / HBoxContainer(OptionsContainer) / [空][AR×4][空]        ← 4 个模式图标
├ AspectRatioContainer(ratio 1, stretch_mode=1, align_h=END) / GwButton(PlayReplayButton)  ← ▶
└ MarginContainer                                                                          ← 尾部等宽占位
```

视觉效果：`docs/06` §56.0 一页结论（L1 2.204 → **0.0**；L2 5 块 → **0**；L3 91 625 px /
4.1139 % → **0 px / 0 % / max|Δch| 0**；`y>237` 的 18 块仍 0 像素差）。

### 63.2 新增的 Rust 侧：`GwReplayMeta`（列表行要的两样东西都只在回放内容里）

| 文件 | 作用 | 证据档 |
|---|---|---|
| `src/_scaffold/replay_meta.rs` | 抽 `GameNameInfo.game_name` + 四个模式枚举（**取最后一个**）、文件名时间戳 → UTC 字符串 | 字段选择 **观测**（真帧 `Level 0`/`Level 16`、第 2 行 `dy/dx` 图标）；"原版整份还是头部解压" **未知** |
| `src/_scaffold/replay_meta_class.rs` | GDExtension 类 `GwReplayMeta`（`read` / `game_name()` / `mode_icons()` / `format_utc()` …） | 搬运层，无新逻辑 |
| `src/_scaffold/mod.rs` | 两行 `pub mod` | — |

**没有第二份 DEFLATE**：解压复用 `_scaffold/replay_inflate.rs`，解析只在头部 64 KiB 内进行
（403 份语料上"头部结果 == 整份结果"逐份成立，复跑命令见 `docs/06` §56.3）。

### 63.3 客户端侧改了什么

| 文件 | 改动 |
|---|---|
| `client/src/screens/replay_lobby.gd` | `_entry()` 重写；`_recorded_at()`（文件名→UTC 到秒）；`_meta_for()`（带缓存）；`_scale_game_label()`（原版 `GameNameContainer.gd` 的 宽/40 + 宽×0.24）；`_rescale()`；返回键 `ClipButton` 补 `clip_children`（见 §63.6）；行节点挂 `replay_path`/`replay_ts` 元数据 |
| `client/src/play/replay_file.gd` | `list_dir()` 每项多一个 `ts`（文件名解析出的 unix 时间戳，非数字名字为 `-1`）——**只加字段，旧键全在** |
| `client/tools/selftest.gd` | **只改一个查找辅助函数**（`_replay_play_button`：按 `ReplayName` 文本 → 按行 `replay_path` 元数据）；**断言一条没动**（见 §63.7） |
| `tools/frame_capture.py` | **只改 `REPLAY_ROW1_PLAY['ours']` 一个数**：`(1619,124)` → `(1813,133)`（行版式变了，▶ 跟着移到与原版同位置；`--flow replay` 的其它逻辑、`original` 那个键都没动） |
| `fixtures/replay_lobby_targets.txt` | **新增（先于任何改动单独提交）**：列 bbox 目标 + 容差 ≤8 px + 三条不变项 |

### 63.4 顺手纠正的一条旧注释（**本项目文档纪律要求的"就地改正"**）

旧 `replay_lobby.gd` 文件头写着：

> 房间名/四个模式**不在列表里解析**：那要把每份 gzip 整个解压一遍（400 份 ≈ 64 MB），
> 打开回放时才有那个信息。列表里只给文件名 + 字节数 + 录制时间。

**这条与观测矛盾**，已删并改写：① 原版真帧里 400 份级别（本轮 2 份）的列表**照样显示关卡名**；
② 语料实测 403 份 gzip **1.09 MB** / 明文 **10.67 MB**，整轮解压+解析 403 份在 debug 构建下
**515.9 ms**（`docs/06` §56.3），"64 MB"这个数字本身也不对。现在由 Rust 侧逐文件读一次。

### 63.5 本客户端没有 `GameNameContainer.gd` 视图脚本，所以行为是"照抄"而不是"挂原版"

`client/src/views/` 里只有 `LanLobbyFontResize.gd`（第 1 列挂它 ✓），**没有** `GameNameContainer.gd`。
原版那份脚本的两条逻辑（`custom_minimum_size.x = 屏宽×0.24`、字号 = 屏宽/40）在
`replay_lobby.gd::_scale_game_label()` 里照抄实现。**没做**的：给它单独建一份
`client/src/views/GameNameContainer.gd`（需要改 `views/` 目录，不在本任务允许的文件清单里；
等下一轮统一处理时删掉 `_scale_game_label()` 即可）。

### 63.6 发现的**既有缺陷**：返回键 `ClipButton` 少了 `clip_children = 2`（建议统一修）

* 现象：S2 行改完后仍剩 **152 个差异像素**（`max|Δch|=22`），全在返回键四个弯角；
  原版弯角是底色 `(14,37,28)`，我方是面板色 `(26,59,45)`。
* 根因：`GwUI.exit_pair()`（`client/src/ui/ui.gd`）里 `AnimationRect`（面板色 `ColorRect`）
  是 `ClipButton` 的子节点；原版 `.tscn` 给 `ClipButton` 写了 `clip_children = 2`
  （`CLIP_CHILDREN_ONLY`）⇒ 子节点被裁进按钮圆角形状，弯角露底色。
* 影响面：**每一屏的返回键**（主菜单没有返回键，所以它一直是 0 像素差，掩盖了这条）。
* 本轮处置：`ui.gd` 不在允许改的文件里 ⇒ 在 `replay_lobby.gd::build()` 里就地补一条
  （带注释与证据）。**建议下一轮在 `exit_pair()` 里统一加这一行**，然后把 `replay_lobby.gd`
  里那段就地补丁删掉。

### 63.7 selftest：改的是"怎么找那一行"，不是断言

`client/tools/selftest.gd::_replay_play_button()` 原来用 `ReplayName` 标签的**文本 = 文件名**
来找回放行。本轮 `ReplayName` 按原版显示**录制时间**，这个选择器就失效了（实测：
辅助函数不改的话 selftest 是 `654 passed / 7 failed`，失败的全是"按播放 → 进 PlayScreen"之后的断言，
因为按钮根本没被点到）。改法：行节点挂 `replay_path` 元数据，辅助函数按它匹配。

* **断言零改动**：`717 passed / 0 failed / 1 skipped`、`missing=0`（claimed 0 / degraded 0 / silent 0）；
* 对照：把本分支的 GDScript 全部 `git stash` 掉再跑，同样是 `717 / 0 / 1 skip`（基线一致）。

### 63.8 遗留 / 未做（诚实清单）

| # | 没做的 | 原因 / 缺什么 |
|---|---|---|
| 1 | **只解压头部**（不是"整份解压 + 头部解析"） | 要一个能中途返回的 inflate；现有解码器只有"整份"入口，另写一份 = 第二份 DEFLATE（禁止），而 `replay_inflate.rs` 不在允许改的文件里。替代保证：64 KiB 上限下 403/403 与整份同结果 |
| 2 | 原版到底整份还是头部解压 | **未知**：这条读取路径在 `libgraphwarrust.so` 里未定位（本轮没做指令级取证） |
| 3 | 原版 `GraphwarButton` 的最小尺寸规则 | **推断**：真帧五个按钮都是 67×67，本轮由"行高 67 + 两个 AspectRatioContainer 的 stretch 模式"得到同样结果，没有给按钮钉死尺寸；Rust 侧算法无证据 |
| 4 | 4 个图标的**枚举→图标**对照的指令级证据 | 本轮用"回放枚举名 → `GwIcons` 键"的映射（`replay_meta.rs::mode_icons()`），依据是真帧两行图标不同 + `docs/118` §7.1 / `docs/92` §6 的档位顺序；**没有**从二进制里读出这张表 |
| 5 | 关卡名/模式缺失时原版画什么 | **未知**：冻结语料里没有"没有这些事件的非空回放"样本可对照；我方选择"留空不猜" |
| 6 | S3/S4（回放屏/播完屏） | 不在本任务范围（`docs/16` §61.4 已指出根因）；本轮这两屏的数一个都没变（41.328 % / 52.460 %） |

## 64. 战役选择屏 / 关卡弹窗：两处**源码级**修正让两屏做到**逐像素相同**（2026-11-26，任务 T6）

> **编号**：本节现为 **62 号**（t6 先合）；**t4 合并时**会顺延为 **64 号**（t4=62、t5=63、t6=64），
> 届时正文引用一起改。当前 master 的编号是连续的（§61 → §64 本节 → §63 = t5 的回放列表行）。
> 正文里对它的引用都写成
> `docs/16` 的 62 号，重编时一并改）。
>
> 前情：`fixtures/frame_diff_thresholds.txt` 那套三层判据（§61 / `docs/06` §53、§54）此前只覆盖回放流四屏。
> 本轮把**静态两屏**（`campaign` 战役选择屏、`level_popup` 关卡弹窗）拉进真值，并且**直接做到 0 像素** ——
> 与主菜单同级。改动**只有两处**，都在公共件里；每一处都能指到"原版帧里的哪个元素/坐标"。

### 64.1 一页结论

| # | 改了什么 | 文件/函数 | 原版帧里的证据 | 档 |
|---|---|---|---|---|
| 1 | 返回键两个按钮加 `clip_children = 2` | `client/src/ui/ui.gd` `GwUI.exit_pair()` | `recovered-src/campaign.tscn` 里 `ClipButton` / `LongPressButton` 都写着 `clip_children = 2`；真帧里返回键**圆角外侧**是页面底色 `#0E251C`（我方原来是面板色 `#1A3B2D`），两屏各 **152 px**、max\|Δ\|=22 | **观测**（真帧）+ **逐位**（`.tscn`） |
| 2 | 21 个关卡数字的主题补四档字色 | `client/src/ui/theme_factory.gd` `campaign_level_theme()` | 真帧里同一枚 `0` 三态 = `(223,223,223)` / `(242,242,242)` / `(255,255,255)`，我方原来三态全 `255`；`campaign` 屏差 **3827 px** 全在这一枚数字上 | **观测**（真帧 + 引擎默认主题查询；**机理=推断**） |

改后：`campaign` 与 `level_popup` 两屏 **0 像素、max\|Δ\|=0**、24 块全 0
（`fixtures/frame_diff_results_static.tsv` / `frame_diff_blocks_static.tsv`，详见 `docs/06` §57）。

### 64.2 改 1：`clip_children = 2` —— 返回键圆角外侧那 152 px

**现象**（`docs/06` §57.3 第 2 条）：两屏左上角 `[0,0]..[~150,~96]` 上各有 **152 px** 不同，
全部在返回键四个圆角**外侧**：原版是页面底色 `(14,37,28)`，我方是面板色 `(26,59,45)`
（`(0,0)` 这一枚的 max\|Δ\| 就是整个屏幕的 max\|Δ\|=22）。8 个角 × 19 px 左右 = 152。

**根因**：`GwUI.exit_pair()` 里那层深绿底是 `AnimationRect`（`ColorRect`，**方角**满矩形）。
原版同样有这一层（`campaign.tscn` 的 `ClipButton/AnimationRect`，`show_behind_parent = true`、
`anchors_preset = 15`、`color = Color(0.101961, 0.231373, 0.176471, 1)`），但原版那两个按钮节点上
都有一行我方漏掉的属性：

```text
[node name="ClipButton" type="GraphwarButton" ...]
clip_children = 2
```

`clip_children = 2` = `CanvasItem.CLIP_CHILDREN_AND_DRAW`（4.7.2 实测枚举：`DISABLED=0 / ONLY=1 /
AND_DRAW=2`）：**子节点按父节点自己画出的形状（= stylebox 的圆角矩形）裁**，于是方角 `AnimationRect`
在四个圆角外侧被裁掉，露出页面底色。我方补上同一个值即可。

⚠️ **踩过的坑（记下来）**：第一版写成了 `CanvasItem.CLIP_CHILDREN_ONLY`（=1，名字更像"只裁子节点"），
结果**整枚按钮自己的黑边与箭头都不见了**（`max|Δ|` 直接跳到 229，L2 多出 1 块超限）——`ONLY` 在
4.7.2 里不会把节点自己画出来。**必须照 `.tscn` 的数 2 写 `AND_DRAW`**：名字会骗人，`.tscn` 不会。

两个按钮都补（`ClipButton` 有子节点、`LongPressButton` 没有；后者照抄是为了源码级对齐）：

```gdscript
clip.clip_children = CanvasItem.CLIP_CHILDREN_AND_DRAW    # = 原版 .tscn 的 clip_children = 2
...
press.clip_children = CanvasItem.CLIP_CHILDREN_AND_DRAW
```

影响面：`GwUI.exit_pair()` 是**公共件**（8 个界面的返回键都用它）。回放流四屏复跑后**每屏恰好少
152 px**、超限块数一个没变（`docs/06` §57.6 逐项列出）⇒ 这是纯修正，没有连带变化。

### 64.3 改 2：21 个关卡数字的**字色**是引擎默认主题的三档，不是 app 主题的白

**现象**：`campaign` 屏 3979 px 差异里 **3827 px** 是那一枚 `0`：字形/字号/位置逐像素相同
（边缘抗锯齿覆盖率两侧都是 42 %），**只有颜色不同** —— 原版 `(223,223,223)`，我方 `(255,255,255)`。
`level_popup` 帧里同一枚数字（在弹窗面板左外侧、被面板右缘裁到 x=242）原版是 `(242,242,242)`。

**为什么两屏颜色不同**：本轮用一次性探针（`HOME`/display 独立，**不改仓库脚本**）对**原版**量了
5 个鼠标状态 —— 223（normal）/ 242（hover）/ 255（pressed）。`level_popup` 帧里鼠标**还压在**那枚
被弹窗绕开的按钮上 ⇒ 底屏按钮停在 hover 态 ⇒ 242。完整表在 `docs/06` §57.4。

**这三个数是什么颜色**：用同一个 Godot 4.7.2 查引擎默认主题：

```text
ThemeDB.get_default_theme().get_color("font_color",         "Button") = (0.875, 0.875, 0.875, 1)   # ×255 = 223
                             ...("font_hover_color",   "Button") = (0.95,  0.95,  0.95,  1)         # = 242
                             ...("font_pressed_color", "Button") = (1,1,1,1)                     # = 255
                             ...("font_focus_color",   "Button") = (0.95, 0.95, 0.95, 1)
```

⇒ 原版这 21 个 `GraphwarButton` 的**字色走的是引擎默认主题**。我方的字色为什么是白的：我方这 21 个
按钮是**真 Godot `Button`**，正常继承我们的 app 主题（`GwThemeFactory.build()` 里
`Button/font_color = 白`）。**推断**（缺证据）：原版那个 Rust 类 `GraphwarButton` 取字色时没走完整
theme 链、落到了默认主题 —— 反汇编没做，**登记为未知**。

**修法（为什么不动全局 app 主题）**：主菜单（`menu` 屏）已经 0 像素，它的按钮白字是**对的**；
把 app 主题的 `Button/font_color` 改成 0.875 会立刻把主菜单打破。所以只在**关卡数字那份主题**
（`campaign_button_theme_2.tres` 的复刻 = `GwThemeFactory.campaign_level_theme()`）上显式写四档：

```gdscript
t.set_color("font_color",         "Button", Color(0.875, 0.875, 0.875, 1.0))   # 223（真帧 normal）
t.set_color("font_hover_color",   "Button", Color(0.95,  0.95,  0.95,  1.0))   # 242（真帧 hover）
t.set_color("font_pressed_color", "Button", Color(1.0,   1.0,   1.0,   1.0))   # 255（真帧 pressed）
t.set_color("font_focus_color",   "Button", Color(0.95,  0.95,  0.95,  1.0))   # 默认主题同值（未单独观测）
```

`font_disabled_color = Color(0.87451, 0.87451, 0.87451, 0)` **不动**：它来自恢复出的
`campaign_button_theme_2.tres`（逐字节），alpha=0 正是"锁住的关卡数字看不见"的来源
（真帧里 21 格只显示解锁的那一枚 `0`）。

### 64.4 每处改动 → 原版帧里的哪个元素 / 哪个坐标

| 改动 | 原版帧里的元素 | 画面坐标（1920×1160） | 改前差值 |
|---|---|---|---|
| `clip_children = 2`（两个返回键按钮） | 左上角返回键 `ExitButtonContainer/{ClipButton,LongPressButton}` 的**圆角外侧** | 4 个角：`x∈[0,~14] / [~146,160]`、`y∈[0,~14] / [~82,96]`（两屏同样位置） | 152 px / max\|Δ\|=22 |
| 关卡数字四档字色 | 关卡网格第 0 格 `Control/level_0`（`CampaingLevelsButtons.gd` 运行时造的第 0 个按钮） | 字身 bbox `x 200..278, y 187..271`；点击锚点 `(241,228)` | 3827 px / max\|Δ\|=32 |

**没有改**的东西（对照）：标题 `CAMPAIGN`（`x 850..1219, y 20..76`）、页脚 `AdContainer`、
关卡网格几何（字号 = 宽/15、x 步长 = 宽/8、y 步长 = 宽/4）、弹窗面板矩形与 `Cancel` / `Start`
按钮 —— 改前这些就已经逐像素相同（L2 的 24 块里除 `0,0` 外全是 0）。

### 64.5 没做到的 / 仍然未知

1. **原版字色的机理**：只观测到"三态真帧 = 默认主题三档"，**没有**反汇编证据证明 Rust 侧取色路径
   ⇒ 推断/未知（同 `docs/06` §57.7 第 1 条）。
2. **存档状态只测了两种（无存档 / `level_20` 全解锁），"部分解锁"没测**：两种都 0 像素
   （补测数字见 `docs/06` §57.5），但 `level_7` 那种"8 枚可见 + 13 枚 alpha=0"的混合态没采过样。
3. **`level_popup` 里的 242 属于底屏按钮的 hover 残留**：两侧现在一致所以 0 像素，但"弹窗不挡那个
   位置的鼠标"这件事本身没有被测试（只是同一套点击串下的副作用）。
4. 其它分辨率 / DPI **没有**覆盖（本轮固定 1920×1160、无 WM、llvmpipe）。

### 64.6 复跑

见 `docs/06` §57.8（两侧 `--flow static` + `frame_diff.py --screens campaign,level_popup`）。
本条的两个改动都是 `.gd`，**不需要**重编 `libgw2_rebuild.so`，也不需要 `--import`（没有新文件）。

## 65. 原版回放播放时钟的**指令级形状**落回客户端：`ReplayDriver` 该照什么改（**只写建议，本轮没动代码**）（2026-11-26，任务 T12 / `task-9`）

> **编号说明**：任务书写的是用 `## 68.`，但 `tools/check_doc_refs.py` 要求本文件小节编号**连续**
> （本轮到达时最大是 `## 64.`）⇒ 用 **§65**；任务书/报告里写的「第 68 节」一律指本节。

> 静态指令 + 真机读数全部在 [`docs/06` §63](06-verification.md)（那一节是验收，本节只讲**客户端侧含义**）。
> 工具：[`tools/replay_clock_disasm.py`](../tools/replay_clock_disasm.py)（静态）、
> [`tools/frida_replay_clock.py`](../tools/frida_replay_clock.py)（真机）、
> 真值表 [`fixtures/replay_clock_observations.tsv`](../fixtures/replay_clock_observations.tsv)。
> ⚠️ 本节**没有**改任何代码：`src/**` / `client/**` 都是本轮禁区（任务书 §3）。

### 65.1 §56.6 第 7 条（"原版回放界面的时序与控件 = 未知"）现在降到什么档

| 子问题 | §56.6 #7 当时的档 | 本轮之后 | 依据 |
|---|---|---|---|
| 播放时钟的**形状** | **未知** | **观测（指令 + 真机）** | §63.2/§63.3：`GraphwarTickHandler` = `(secs,nanos)` 三元组 + `tick:u32`，每 tick `+16_666_666 ns` |
| **载入即暂停**的机制 | **观测**（只有真帧：45 s 0 px） | **观测（指令 + 真机）** | §63.4 ④ + §63.5：`is_paused() = (pair#3.nanos != 1e9)`；载入后 5.61 s/3.00 s **0.00 tick/s** 且标记已置 |
| 载入停在**第几 tick** | **推断**（区间 `[550,615)`，取 558） | **观测（真机实测 558）** | §63.5 A/E：`tick=558` + `inject(0,558)` |
| ⏮/⏭ **一步多大** | **未知** | **观测（指令 + 真机）** | §63.5 C：跳上/下一个**检查点**，本样本 `[558,1290,1492,2225,2276]`；跳完即暂停 |
| **推进速率** | **观测**（§44 借的 60.00 tick/s，是**对局**的时基） | **观测（回放屏自己的时基，60.03–60.30）** | §63.5 A/B：同一个 `GraphwarTickHandler`，实测 60.0 |
| 回放屏的**版式/控件** | **观测**（T4/T6 的像素级） | 不变（仍是 `观测`） | §55 / `docs/16` §62 |
| `0x4c6f40` 里有没有时钟 | 旧文档暗示"时钟在这个函数里" | **证伪：没有** | §63.1 #2：188 个 call 无一指向时基/播放器（91/94 间接调用能解 GOT 目标） |

⇒ 一句话：**§56.6 #7 那条"未知"只剩"版式"那半截早就是观测；"时序"这半截本轮封口**。
建议下一轮把 §56.6 #7 的档位由 `未知` 改成 `观测（指令 + 真机，§63）`，并把 §56.2 的
"⚠️ 文件归属（诚实标注）"那段里"`graphwar_replay_control::process` 里播放时钟的具体形态没解"**删掉或改写**
——那句话被本轮证伪了（时钟不在那个函数里）。

### 65.2 我方 `ReplayDriver` 与原版形状的**对照**（不改代码，只列表）

| # | 原版（本节真值） | 我方现状（`src/_scaffold/replay_driver.rs`，§56 记录） | 差在哪 | 建议（下一轮谁接手谁做） |
|---|---|---|---|---|
| 1 | 时基 = **墙钟**（`Instant::now()`）驱动的定步，`delta` **从不被读** | 定步累加器 **读引擎 `dt`**（§56.3 偏离 1，理由是 headless 没有墙钟） | **刻意偏离**，且理由仍然成立 | **保持偏离**。但注释里要补一句"原版的时基在 `GraphwarTickHandler`（`0x519840`/`0x519450`），周期立即数 `16_666_666`"，别再写"未解" |
| 2 | 一 tick = **`16_666_666 ns`**（不是我方写的 `16_666_666` 吗？） | `TICK_PERIOD_NS = 16_666_666`（§56.3 表 1） | **一致**（巧合也是巧合地对了） | 不改。可在断言注释里加"原版同一常数在 `0x51986c` 立即数" |
| 3 | 载入 = **跳到 `checkpoints[0]` 这个 tick**（`go_to_first_checkpoint` 会直接写时基 `tick`；真机走的 `go_to_next_checkpoint` 版本跳到同一个 558） | `load()` 后时钟停在"第一条事件的 tick"、然后 §62 改成"第 1 个结算批的 `exec_tick`"= 558 | **数值上一致**（558） | 把"第 1 个结算批的 `exec_tick`"这个**间接**口径换成**直接**口径：**"回放文件里的检查点表第 0 项"**（真机读到的就是 `[558,1290,1492,2225,2276]`）。前者是巧合对了，后者是原版语义 |
| 4 | 载入/跳转之后 = **暂停**，而且暂停是**时基的一个 `(secs,nanos)` 标记**（`nanos==1e9` ⇔ 未暂停） | `load()` 之后 `playing=false`（§62 的改法） | **语义一致、表示不同**（我方是 bool） | 我方**不需要**照抄这个表示（它是原版时基类型的一部分）；但 `ReplayDriver` 的文档里要写清"原版没有 `playing: bool`，`is_paused()` 是 `nanos != 1e9` 的派生量"，否则下一个人会以为我们漏了一个字段 |
| 5 | ⏮/⏭ = **跳上/下一个检查点 + 把中间事件全部注入 + 停** | `seek(tick)` / `resync_batches`（§56.3 表 5 的"跳转"） | 我方有 `seek`，但**没有"检查点表"这个概念** | 新增（建议）：`ReplayDriver::checkpoints() -> &[u32]` + `seek_next_checkpoint()` / `seek_prev_checkpoint()`，语义照原版（二分、注入到目标、停在目标）。检查点 = 回放里 `Checkpoint` 那类事件的 `tick`（本样本 5 个，真机读数即上表） |
| 6 | 播放头 = **`u32` tick**（回放器每帧从时基镜像过来） | `tick: i64`（`ReplayEvent.tick` 是 `i64`） | 类型不同 | **不改**：`i64` 更安全（`docs/133` §2.3 记了 7 份回放有 tick 回退），但要在注释里写明"原版是 `u32`，溢出/回退行为未测" |
| 7 | 回放屏控制器的 `process`（`0x4c6f40`）= **纯 UI**，不做时钟 | `client/src/screens/play_screen.gd` 的 `_replay_tick` 递 `dt` | 结构不同（我方把驱动放在视图层） | 长期方向见 §56.2 的文件归属表；本轮**不改**，只登记"`0x4c6f40` 里没有时钟"这个事实 |

### 65.3 三件**不要**照抄的东西（容易抄错）

1. **不要**把 `nanos == 1e9` 那个哨兵搬进我方类型。它是原版 `Duration` 不变式的"合法空洞"被拿来当 `None` 用
   （`Duration` 要求 `nanos < 1e9`，恰好 `1e9` 就空出来了）。我方用 `bool` 更清楚；照抄只会让下一个人以为
   "1e9 是个魔法数，要小心"——它是原版的实现细节，不是**行为**。
2. **不要**把"跳转即暂停"当成"跳转后清空时钟"。原版跳转**改的是播放头**（`go_to_first_checkpoint` 直接
   `mov dword [rbx+0x58],edx`），时基的排程对也跟着走到新位置；"暂停"只是把 pair#3 记成本刻。
3. **不要**以为 ⏭ 是"前进一帧/前进 N tick"。它跳到**下一个检查点**，而检查点是**回放文件里的事件**
   （本样本 5 个：`558 / 1290 / 1492 / 2225 / 2276`），跟"一屏/一回合"都不是同一个概念。
   §61.4 里"⏭ 一次跳多少"这个问题（当时无答案）现在有答案了：**一个检查点的距离，本样本 202–511 tick**。

### 65.4 复跑

见 [`docs/06` §63.9](06-verification.md)（静态 3 条 + 真机 1 条 + 折表 1 条）。本节没有代码改动，
不需要重编 `libgw2_rebuild.so`、不需要 `--import`、也没有新的像素门槛。
## 66. 视图层的现状（2026-11-26，任务 T10）：27 份是**原版字节**、25 份仍是我们写的，逐份理由在台账里

> 前情：§39 回答"这些原版 `.gd` **能不能跑**"，§43 回答"**换不换得进去**"（换了 24 份、跳 15 份）。
> 本节回答第三问：**现在这 52 份各自的归属是什么、剩下来的每一份卡在哪**。
> 全部数字的唯一来源 = [`fixtures/view_layer_ledger.tsv`](../fixtures/view_layer_ledger.tsv)（52 行 × 7 列），
> 验收读数见 `docs/06` §62。

### 66.1 一句话现状

| 类别 | 份数 | 在我方客户端里的状态 |
|---|---:|---|
| **原版字节 + 已接线** | **27** | `client/src/views/*.gd`（24 份 §43 + 3 份本轮），`cmp` 与 `recovered-src/` 逐字节相同；运行时 **82 个实例**（§43.2 的 79 + 本轮 3，逐文件数一位不差），由 `GwViews.attach()` 挂到节点上 |
| 仍是我们写的 | **25** | 分三块：**9 份是红线**（别人的屏正在改，其中 6 份已"只差一行 attach"）、**7 份是包内死文件**（根本不该接线）、**9 份有真缺口**（平台桥 7 + `ShopButtonsSize` 1 + `SoldierIconMarginContainer` 1；`endgame_pop_up` 既是死文件又缺 Rust 侧，见 §66.3） |

⚠️ **"原版字节在场"≠"行为已复原"。** 这些视图脚本全是**布局/字号**（`size_changed` → 写
`font_size` / `custom_minimum_size` / `margin`），**一个按钮行为都没有** —— 行为在 Rust 控制器里
（`play_screen_control` / `graphwar_root_node` 那些模块）。所以本节只能说"某个节点的字号/内边距现在由原版代码给"，
不能说"这一屏复原了"。

### 66.2 本轮的 3 份新换（本地挂着，不是"加了个文件"）

| 原版脚本 | 挂在哪 | 为什么之前没换 / 这次为什么能换 | 验到什么 |
|---|---|---|---|
| `OptionsContainer.gd` | `join_level_pop_up` 的 `OptionsContainer` | §43.7 第 1 条就是要"删掉我方 `_update_options_height()` 的兜底再挂"。这次按 `GwViews` 的规矩重建节点（建 → 填 → 挂 → `add_child`）并删掉整份自写算式 | selftest 的 `min.y == 0.25×父高` 过；`level_popup` 像素 **0.000 %** |
| `TurnLimitText.gd` | `join_level_pop_up` 的 `AspectRatioContainer4` | §39.4 当时判"我方没有第 5 个读出格"——**数错了**：原版第 4 格（`AspectRatioContainer4`）自己挂着这份脚本，我方节点名/顺序逐字相同 | `TimeModeButton.font_size = 64/20 = 3`；像素 **0.000 %** |
| `GameSetupPlayerEntry.gd` | `game_setup` 玩家行里包 `PlayerNameLabel` 的 `MarginContainer` | §43.3 判"玩家行是 `HBoxContainer` ⇒ 类型不符"——**读错了节点**：该脚本 `extends MarginContainer`，原版挂在行的**第 5 个孩子**上，就是我方包名字的那个 `MarginContainer` | `PlayerNameLabel.font_size = 64/40 = 1`（换前是 `maxi(10, 64/30)=10`）；`game_setup` **无像素真值**，未验像素 |

三份共同的写法约束（都会**静默**失效，必须记住）：

1. `set_script()` 对**已经进树**的节点**不补发** `_ready` ⇒ 必须"建节点 → 填子节点 → `GwViews.attach()` → `add_child()`"；
2. 原版脚本的 `_ready` 只遍历**当次**的 `get_children()` ⇒ 子节点必须**先就位**；
3. 挂上之后那棵子树归原版管：`GwScreen._apply_size_recursive()` 见到 `GwViews.owns(node)` 就整棵跳过
   （我方那套 `maxi(10, 宽/N)` 不再碰它）。本轮 `GameSetupPlayerEntry` 正是靠这条把 `w/30` 换成 `w/40` 的。

### 66.3 还没换的 25 份：按缺口分类（细节在台账 `need` 列）

| 缺口 | 份数 | 说明 |
|---|---:|---|
| **A. AdMob / IAP 平台桥** | 7 | 包里**一个原生插件二进制都没有**（`.so/.aar/.jar/.gdap` 全空）⇒ `Ad_holder.gd` 解析都过不去；另外 5 份第一行就要 `/root/GraphwarRootNode` + 它的 `log()`（我方主场景根是 `Main`）。**这是"包里没有"，不是"我们没复原"** |
| **B. play_screen 组（红线）** | 7 | `ButtonGrid` / `ExtraOptionPad` / `ExtraOptionsHBox` / `HBoxContainer` / `ShowExtraButtons` / `ViewFunctionPad` / `ViewFunctionsLabel`。节点名我逐个核对过**都在**，只差 `attach`（`ButtonGrid`/`HBoxContainer` 还要把 `_make_grid()` 拆成四步；`ShowExtraButtons` 另卡"扩展类按钮 + 2 个 `.svg` 资产"）。等 t7 的 S3 归零提交之后再动 |
| **C. 别的屏（红线）** | 2 | `GameNameContainer`（`replay_lobby.gd`，刚做成整屏 0 像素）、`CampaingLevelsButtons`（`campaign.gd`，另卡 `GwButton` ↔ `GraphwarButton` 派发） |
| **D. 包内死文件** | 7 | 31 份原版 `.scn` **零引用**（严格前缀 grep）：`CampaingButtonSize` `ExtraOptionsVbox`（1 字节空文件）`LevelTitleContainer` `OffsetLabel` `ResizeContainer` `UnlockButton` `endgame_pop_up` |
| **E. 被既有断言挡住** | 1 | `ShopButtonsSize`：原版无下限，`selftest.gd:717` 把 `maxf(32, …)` 写进期望值（headless 64 px 下原版算出 −6） |
| **F. 结构 + 无真值** | 1 | `SoldierIconMarginContainer`：原版每槽 4 个叠放的 `TextureRect` + 负 margin；我方每槽 1 个合成图标，且 `game_setup` 屏没有像素真值 |
| **G. Rust 侧未接** | （与 D 同一份） | `endgame_pop_up.gd`：9 行空壳、那份 `.scn` 的根节点**根本没脚本**，内容由 `src/graphwar_play_screen_control.rs` 的 `0x3d9000`/`0x3da130` 填。**在那两个函数接到节点层之前，我方 211 行仿制控制器必须保留**——它是现在唯一让弹窗有内容的东西 |

> 计数口径：A–F **7 + 7 + 2 + 7 + 1 + 1 = 25**（G 说的是其中 `endgame_pop_up` 的**真正缺口**，不是第 26 份）。

### 66.4 这一节改变了什么（对旧文档的更正，逐条）

1. **§43.3 / §43.7 第 3 条**：`GameSetupPlayerEntry.gd` 的"类型不符"是**读错节点**（该挂的是包名字的
   `MarginContainer`，不是行根 `HBoxContainer`）⇒ 已换，前提作废。
2. **§39.4 / §43.3**：`TurnLimitText.gd` 的"没有第 5 个读出格"是**数错**（第 4 格自带这份脚本）⇒ 已换。
3. **§43.3**：`CampaingButtonSize` / `LevelTitleContainer` / `OffsetLabel` / `ResizeContainer`
   的"原版是 Rust 运行时 `new()` 的"是**推断**，本轮用两条硬证据收紧成"**包内零引用**"：
   ① 31 份 `.scn` 原始字节里零命中；② `.so` 的 84480 行字符串表里 `res://*.gd` **0 次**
   ⇒ 没有证据表明 Rust 按路径加载过 GDScript。**这不等于证明作者没用它们**，只等于"没有任何加载证据"。
4. **§43.7 第 1 条**（`OptionsContainer`）已做完；**第 3 条**（玩家行结构）前提作废、而且
   `GameSetupPlayerEntry` 这一半其实不需要改结构就能换；**第 2 条**（`ButtonGrid`+`HBoxContainer`）
   与**第 4 条**（`CampaingLevelsButtons`+`UnlockButton`）**仍未做**，原因没变（红线 / 派发层）。

### 66.5 复跑

见 `docs/06` §62.5（含"27 份 `cmp` + 台账复算 + 三档验收 + 像素"的完整命令）。
⚠️ 本轮新增了 3 个 `.gd` ⇒ **必须** `godot --headless --path client --import` 一次，
否则 Godot 静默不加载（`docs/18` 的那条老坑）。
## 67. `tools/frame_capture.py --flow match`：**对局屏**怎么采（脚本化协议服务器 + 两侧同一份剧本）（2026-11-26，任务 T8）

> 数字、逐元素差异与结论在 `docs/06` §60。本节只讲**怎么用**这个 flow、两侧怎么起、已知限制。
>
> **编号说明**（照 §64 的先例如实记）：任务书让我写 **66 号**（预设另一名 teammate 的客户端改动先合、
> 占掉 65）。但本分支上 `tools/check_doc_refs.py` 要求小节编号**连续**，所以这里落 **65**；
> 若合并时别人的那节先占 65，则本节顺延为 **66**，正文引用一并改。

### 67.1 它解决的问题

`--flow campaign/replay/static` 覆盖的屏都不需要"服务端"：战役关卡的落点**不可复现**（`docs/06` §53.5 第 1 条），
所以对局屏（准备圈 / 棋盘 / 回合 HUD）一直没有真值。`--flow match` 把局面钉死在**一份写死的事件序列**上：

```text
tools/match_serve.py（服务器）  ← 读 fixtures/frame_match_events.txt，**原样发**，不改一个字节
        ↓ UDP 42968（LAN 发现，裸 9 字段 GameInfo + "\n"）
        ↓ TCP 46702（u16 大端长度 + {"<EventName>":{…}}）
client（原版真机 或 我方 client）→ 对局屏
frame_capture 每屏 3 帧、间隔 1.2 s → tools/frame_diff.py（既有三层判据，未改）
```

`--flow match` **只新增分支**：`campaign` / `replay` / `static` 三支一字未改，`tools/frame_diff.py` 一字未动。

### 67.2 两侧各一条命令（服务器由采集脚本自己起，**不要**另开一个终端起）

```bash
export MAIN=/home/CG/Myprojects/graphwar2-rebuild
export WT=$MAIN/.agent-work/cg/wt-t8
export CARGO_HOME=$MAIN/.reference/cargo-home
export CARGO_TARGET_DIR=$WT/.cargo-target
export GODOT=$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT
W=$WT/.agent-work/frames

python3 tools/frame_capture.py --side original --flow match --out $W/match-orig --display-num 83
python3 tools/frame_capture.py --side ours     --flow match --out $W/match-mine --display-num 84

python3 tools/frame_diff.py --orig $W/match-orig --mine $W/match-mine --screens match_ready,match_play \
  --out fixtures/frame_diff_results_match.tsv --blocks-out fixtures/frame_diff_blocks_match.tsv
```

为什么必须一条命令跑完一侧：本机每条 bash 命令是独立 PID namespace（§53.7 第 2 条），
所以**Xvfb → 脚本化服务器 → 游戏 → 截图**都在 `frame_capture.py` 这一个进程树里起。
`--side ours` 还需要 `client/libgw2_rebuild.so` 已就位（`cargo build --features gdext-bindings` 后拷进去）+ 跑过一次 `--import`。

### 67.3 新增开关（都有默认值，不传就和既有三支完全无关）

| 开关 | 默认 | 说明 |
|---|---|---|
| `--flow match` | — | 新增的这一支：`match_ready`（S7 准备态）→ `match_play`（S8 对局中） |
| `--match-fixture` | `<repo>/fixtures/frame_match_events.txt` | 剧本（预注册文件，含 `[meta]` + 两个 `[phaseN:屏名]`） |
| `--match-tcp-port` | `46702` | 脚本化服务器的 TCP 端口；**必须**与 fixture `[meta] tcp_port` 一致，否则 LAN 广播里的 `address` 指向错的地方 |
| `--match-udp-port` | `42968` | LAN 发现端口（原版 LAN 大厅绑这个口，观测值） |
| `--match-server-duration` | `300` | 服务器进程最长活多久（秒） |

点击脚本（两侧同一串坐标，`steps_for('match', side)`）：

```text
主菜单 Play(1344,622) → 等 2.5 s
LAN 列表第 1 行 Join(1842,209) → 等 3.0 s          ← 这一发之后服务器已经把 phase1 发完了
拍 match_ready 3 帧（间隔 1.2 s）
touch <out>/phase2.trigger → 等 5.0 s              ← 服务器看到触发文件才发 phase2（比 sleep 稳，不会与截图抢时间）
拍 match_play 3 帧
```

`(1344,622)` 与 `(1842,209)` 是**原版真机**实测坐标（`docs/06` §48.8 的点击串）；我方主菜单与原版**整屏 0 像素差**
（`docs/06` §53.0 ①），LAN 列表第 1 行的 `Join` 本轮实测也落在同一格 ⇒ 两侧用同一串坐标。

### 67.4 服务器怎么说话（`tools/match_serve.py`）

* **LAN 发现**：UDP 裸 9 字段 `GameInfo` + 结尾 `"\n"`，每 0.5 s 一次（变体 C，`docs/06` §48.2 ①：
  加事件外壳的 `{"GameInfo":…}` 会被真客户端丢弃）。`address` 字段用 `127.0.0.1:<tcp_port>`；
* **对局 TCP**：`u16` 大端长度 + 一个 JSON 对象（`docs/09` §1.1）。收 `NewConnectionRequest` 后发 `[phase1]`，
  再等触发文件 → 发 `[phase2]`；
* **`TickReply`**：客户端 1 Hz 发 `TickRequest`，服务器回 `TickReply{current_tick}`。
  tick 轴**不是我编的**：`[meta] tick_phase1=6`（真回放里快照那段的 tick）、`tick_phase2=550`（第一发的 tick）、`tick_hz=60`。
  **这一条决定原版的弹道会不会动**：没有它时 S8 里没有弹道（见 `docs/06` §60.2.1）；
* **逐帧发送日志**：`--out` 指定的 JSONL，每帧一条 `{t, type, phase, index, name, bytes, payload}`，
  另有 `config`（含 `fixture_sha256`）/`listening`/`recv`/`summary`。
  **两侧 `fixture_sha256` 相同**就是"喂的是同一份字节"的证据。

单独跑（调试用）：

```bash
python3 tools/match_serve.py --fixture fixtures/frame_match_events.txt \
  --out $W/serve.jsonl --trigger-file $W/phase2.trigger --side debug --duration 120
# 另一个终端（同机）真客户端进 LAN 大厅点 Join 即可；触发文件不出现时可用 --auto-phase2 12 兜底
```

### 67.5 已知限制（都在 `docs/06` §60.8/§60.9 有更细的记录）

1. **一次只服务一"侧"**：LAN 发现要绑 `UDP 42968`，同机同时跑两个实例会互抢 ⇒ 两侧**分两次**跑，
   靠"同一份 fixture + 同一份 sha256"保证可比（`--connections N` 只为客户端重连准备，不是给两侧同时用的）。
2. **弹道相位不可对齐**：原版动画吃服务端 tick（`TickReply`），我方客户端**不发** `TickRequest`、不吃服务端 tick
   ⇒ S8 只能比形状/位置/配色，不能比"同一 tick"。
3. **剧本只有一份局面**（真回放 `1793897298` = `Level 0`：1 士兵 + 1 靶子、无障碍）。要多士兵/障碍/2 人对局，
   换一份真回放的事件流进 fixture 即可，管线不用改。
4. **我方三帧同 sha256**（S7）：我方准备圈不随时间动 —— 这是"我方没接那条链"，不是采集问题。
5. 本轮**没有**用 `--game-arg` 传地址（地址走 LAN 广播就够了；原版的 CLI 参数是死的，`docs/06` §48.1）。

## 68. 客户端侧接线：回放屏的**右列宽 / 底栏高 / 函数框只读态 / 士兵外观与名字标签**（2026-11-26，任务 T7）

> 真帧证据、逐块数字、改前改后三层判据在 **`docs/06` §59**（那节是验收，本节是**怎么接的**）。
> 本节只讲 `client/` 侧的接线，面向"读 `client/` 的人"。

### 68.1 `play_screen.gd::_set_replay_layout()`：右列宽与底部行的两个实参

回放模式把键盘 / Fire / 状态行藏掉之后，**两处尺寸**必须显式钉，否则整块棋盘会错 1–2 px
（`docs/06` §59.1 的四个数）：

```gdscript
# ① 右三键的最小宽度 = 原版 .tscn 那串空格的宽度（八个空格 + 主题左右各 3 px 边 = 230）
(b as Control).custom_minimum_size = Vector2(_replay_button_width(), key)
# ② 右列宽 337 = 键盘 RightButtonGrid 的天然最小宽（它不画出来，但宽度还参与计算）
_right_grid.visible = false                       # 高度归 0
_right_grid_holder.visible = true                 # 但 holder 仍然 visible…
_right_grid_holder.custom_minimum_size = Vector2(_right_grid_natural_w, 0.0)   # …宽度钉 337
```

* **为什么不是 `visible = false` 了事**：Godot 的 `Container` 会把 `visible=false` 的子节点
  从最小宽/最小高里**整根剔掉**（本机实测）。原版在真帧上是"键盘不画、但右列还是 337"，
  这一条**没有源码证据**（记 **未知**），所以这里按观测复现，并把它关在一个函数里。
* `_replay_button_width()` 不写死 337：它按 `.tscn` 的 `text = "        "`（8 空格）与
  `ButtonGrid.gd` 的 `font_size = screen_size.x / 30` 现算 advance + `2 * PANEL_BORDER`。
  **同一把尺子的旁证**：五个空格的 `ShowExtraButtons` 算出来 146，与真帧逐项相同。
* 底栏高**不在这一层写**：它由函数输入框的最小高决定（见 68.2）。

### 68.2 `play/function_input.gd`：按 `LineEdit` 的规则量、按 `LineEdit` 的样式盒画

原版 `GraphwarFunctionInput` 是 **`LineEdit` 的 Rust 子类**（`src/graphwar_function_input.rs`
文件头：`ILineEdit` + 自绘文字状态、无 `LineEdit` 子节点），所以它**不是**"随便一个 Control"：

| 项 | 规则（引擎行为 + 主题） | @1920 的读数 |
|---|---|---|
| 最小高 | `字体高 + 样式盒的上下 content_margin` | 可编辑 90+2·3 = **96**；只读 90+2·4 = **98** |
| 只读态样式 | `graphwar_theme.tres` **没有** `LineEdit/styles/read_only` ⇒ 落到 **Godot 默认主题**：`bg (0.1,0.1,0.1,0.3)`、**只有下边框 2 px**、content_margin 4 | 真帧输入框内部 = (17,33,27)（三通道验算见 `docs/06` §59.2-A） |
| 文本基线 | `content_top + (内容高 − 字体高)/2 + font_ascent` | 墨迹 y1087..1149（改前高 3 px） |
| 光标高 | 内容矩形 = `size.y − 上下 content_margin` | 3×90 @y1066..1155 |

`read_only` 的 setter 里会 `update_minimum_size()`：只读/可编辑两态的样式盒不同 ⇒ 最小高
98/96 也不同，**开关这个状态必须让父容器重排**。`play_screen.gd` 侧只给宽度
（`Vector2(key*2, 0)`），高度**不许**再写死 —— 改前就是拿"左上键宽 96"当输入框高，
于是底栏 96、`PlayMainHBox` 1060、棋盘整体下移 2 px。

### 68.3 回放屏的士兵与名字标签：id、颜色、摆位

`_sync_entities()` 现在做四件事（都在 `docs/06` §59.3 有帧/运行时证据）：

1. `spawn_entity(id, x, y)`：士兵的 id 是**数组下标**（`EntityDrawer` 只认 i32，没有"种类"）；
2. 外观：`_replay.graphics("skin"/"face"/"hat", <回放实体 id>)` → `set_entity_look()`。
   ⚠️ 必须用**回放自己的实体 id**（本样本 230），**不是**数组下标 —— 改前拿下标去问，
   永远查不到 ⇒ 士兵一直穿 `spawn_entity` 的默认三件套；
3. 名字：`set_entity_name()` + **`set_entity_name_color(id, 队色)`**。真帧上名字笔画色 =
   那名士兵 `ColorInfo` 的颜色（本样本 `(125,104,0)`）⇒ 用这个玩家自己的队色，不是
   `EntityDrawer` 那个全局 `team_color`。颜色来源**未解**（记 **推断/我方接线**）；
4. 准备圈：回放模式**不填 `prep` 表**（原版回放屏棋盘上 0 个纯红像素）。

名字标签的**位置**在 Rust 侧（`_scaffold/entity_drawer_class.rs::relayout()`），
摆位算法的第一个实参是 **`EntityDrawer` 自己的尺寸**（`k = w/50`），不是标签自己的尺寸 ——
改前传错这个实参，标签被夹到控件左上角（跑出棋盘外，等于"没有名字"）。

### 68.4 没接的东西（读 `client/` 的人会问的三条）

* `GraphwarGraphicsManager` 那条**事件链**（`Skin/Face/HatGraphicsInfo` 的 51/53/55 事件）
  仍然没接：外观与名字颜色都是播放屏**按局面代填**的（`docs/16` §44.0 的同一笔账）。
* 名字标签的描边宽（`outline_size = 4`）是**推断**（取自同工程 `ViewFunctionsLabel` 的
  `[outline_size=4]`），原版给 name_label 设描边的那条调用没找到。
* 回放屏右三键（存截图/存摘要/存片段）的**语义**本来就未观测，本轮只动它们的图标对齐。
## 69. **弹道不是绘图原语画的**：`Line2D` 子节点 + 逐点 `add_point`，揭示量 = `(fractional_tick − active_tick) × 30`（2026-11-26，任务 T14）

> 结的是 `docs/00` §3「弹道用什么原语画」和本节 §12.2 ⑭ 那条 `未知`。
> 一次性复算：`tools/unknowns_report.py --only plot`（产物 `fixtures/unknowns_plot.tsv`）。
> 本节所有地址是 **ELF vaddr**（= RVA）；⚠ 不要 `±0x100000`（那只是 Ghidra/REA 反编译文本的口径，
> 见 `AGENTS.md`「地址空间」）。

### 69.1 一页结论

| # | 问题 | 结论 | 档 |
|---|---|---|---|
| ① | 弹道用哪个 CanvasItem 绘图原语？ | **一个都不用**。全二进制（**整文件字节扫描**，不是 `strings`）里 `draw_polyline` / `draw_multiline` / `draw_dashed_line` / `draw_primitive` / `draw_mesh` / `draw_colored_polygon` / `draw_string` / `draw_char` **各 0 命中** ⇒ 不存在 | **逐位**（负结果 + 正对照） |
| ② | 那曲线是怎么出来的？ | **`Line2D` 子节点**：`Line2D::add_point` 全 `.text` **只有 1 处引用**（`0x498f6e`），在 `FunctionDrawer::update_function`（**`0x498c70`**，Location `src/function_drawer.rs:45:38`）体内，`0x498fab` 上是那个循环里的间接调用 | **观测**（GOT 槽 + 全 `.text` 扫描） |
| ③ | 谁喂它？ | `GraphwarPlane::draw`（**`0x4b5df0`**，`src/graphwar_plane.rs`）每帧调 `0x498c70` **+** `0x499050` / `0x4992b0` / `0x4993c0`（三者都只有它一个直接调用者） | **观测** |
| ④ | 一帧揭示几个点？ | `reveal = min(points.len, (fractional_tick − active_tick) × 30.0)`，`(double)→usize` 带饱和（`<0 ⇒ 0`、`>2^64 ⇒ usize::MAX`） | **观测 + 立即数逐位** |
| ⑤ | 线宽/接头/颜色 | `Line2D::set_width(**0.125**)`（f32 槽 `0x1baff8`）、`set_joint_mode(**2** = ROUND)`、`set_default_color(打包 u32 三通道 /255)`、`CanvasItem::set_z_index`（值取 `self+0x40`） | **立即数逐位** |
| ⑥ | 与真帧线宽 2.83 px 对得上吗？ | **同量级**：`0.125 × 20 px/单位 = 2.5 px`，`2.83` 是"45° 斜线横向跨 4 px × sin45°"的**估算**，不是线宽本身 | **推断**（缺逐帧量 `Line2D.width × 节点 scale` 的运行时数据） |
| ⑦ | `EntityDrawer::draw`（`0x4b2890`）画弹道吗？ | **不画**。它只画 `draw_arc`×3 + 实心多边形×3（走 `0x4b9a70`），**零** `draw_line` / `add_point` 调用 | **观测** |

一句话：**原版把弹道做成"`Line2D` 节点 + 每帧把新点 `add_point` 进去"，不是每帧重画一条折线。**
所以我们客户端现在用 `draw_line`/`draw_polyline` 仿制的那条线，**抗锯齿、端点、拐角（joint）、
线宽单位（节点 scale 内的 0.125）全都跟原版不同** —— 这是像素保真的根因，不是"差几个参数"。

### 69.2 证据链（逐条可复跑）

```text
# ① 整文件字节扫描：这些名字在 .so 里根本不存在（0 命中）
$GW2_TARGET_SO 全文件扫：draw_polyline / draw_polyline_colors / draw_multiline /
  draw_multiline_colors / draw_dashed_line / draw_primitive / draw_mesh /
  draw_colored_polygon / draw_string / draw_char / set_point_position /
  clear_points / set_begin_cap_mode / set_end_cap_mode / set_points
# 存在的只有（写成 (类名, 方法名) 常量对，gdext 生成的包装）：
#   draw_line 0x29ef7a / draw_rect 0x29ef83 / draw_circle 0x29ef8c /
#   draw_polygon 0x29ef97 / draw_texture_rect 0x29efd8 / draw_set_transform 0x29efe9 /
#   draw_arc 0x19f9d0（单独一片）/ Line2D: add_point 0x29f39f, set_width 0x29f346,
#   set_default_color 0x29f3c5, set_joint_mode 0x29f3a8, get_point_count 0x29f3b6, …
```

字面量 → 包装 → GOT 槽 → 调用点的全表（`tools/unknowns_report.py --only plot` 直接打印，
**正对照** = `draw_arc`：`0x19f9d0 → 0x8abca0 → 槽 0x9bc020 → 5 处调用，其中 3 处在 `0x4b2890`**）：

| 方法 | 字面量 | 包装 | GOT 槽 | 引用/调用点 | 落在哪个函数 |
|---|---|---|---|---|---|
| `draw_line` | `0x29ef7a` | `0x8abff0` | `0x9bc228` | 9（含 1 处 `mov slot,%rbp` 供 2 次寄存器间接调用） | `AxisDrawer::draw` `0x4e05b0` ×8、`EffectDrawer::draw` `0x4e1520` ×2 |
| `draw_rect` | `0x29ef83` | `0x8ac350` | `0x9bc028` | 2 | `GraphwarPlane::draw` `0x4b5df0` ×1（棋盘边框 `0x4b61ab`）、`0x4e05b0` ×1 |
| `draw_circle` | `0x29ef8c` | `0x8ac690` | `0x9bbfc0` | 9 | `0x4993c0` ×5、`0x4e1520` ×4 |
| `draw_polygon` | `0x29ef97` | `0x8aca10` | `0x9bc238` | 1 | `EffectDrawer::draw` `0x4e1520`（`0x4e1d8f`） |
| `draw_texture_rect` | `0x29efd8` | `0x8ad590` | `0x9bc248` | 3 | `PlayerShowcase::draw` `0x4e5400` ×3 |
| `draw_set_transform` | `0x29efe9` | `0x8ad940` | `0x9bc018` | 4 | `0x4b2890` / `0x4b5df0` / `0x4e05b0` / `0x4e1520` 各 1 |
| **`add_point`** | **`0x29f39f`** | **`0x8b7210`** | **`0x9bbf98`** | **1**（`0x498f6e mov rbp,[rip+0x523023]` → 间接调用 `0x498fab`） | **`0x498c70`（`function_drawer.rs:45`）** |
| `set_width` | `0x29f346` | `0x8b7fe0` | `0x9bbfa0` | 2（`0x49911c` / `0x49921c`） | `0x499050` |
| `set_default_color` | `0x29f3c5` | `0x8b7a70` | `0x9bbf90` | 2（`0x498e30` / `0x4993a3`） | `0x498c70` / `0x4992b0` |
| `set_joint_mode` | `0x29f3a8` | `0x8b74f0` | `0x9bbfa8` | 2（`0x49915d` / `0x49925f`，参数 `esi=2`） | `0x499050` |

**调用方向**（`tools/unknowns_probe.py fn <addr>`）：

* `0x498c70`（`update_function`，span `0x3e0`）唯一直接调用者 = `0x4b5df0`（`0x4b69ec`）；
* `0x499050` / `0x4992b0` / `0x4993c0` 唯一直接调用者也都 = `0x4b5df0`（`0x4b6147` / `0x4b6a0e` / `0x4b6bd8`）；
* `0x4b5df0`（`GraphwarPlane::draw`，span `0x1590`）**直接调用者 0**，只经槽 `0x9bb7f0` 被调（`0x42937a` in `0x429320`）
  —— 那是 `CanvasItem::_draw` 虚方法派发，即**引擎每帧回调**。

### 69.3 揭示公式（`0x4b5df0` 内，`0x4b67a0`–`0x4b6815`）

```text
0x4b67a0  mov   eax, dword ptr [r12 - 4]      ; 「本 tick 生效函数」表里的一个 u32 字段（起爆 tick，**语义推断**见 §69.5）
0x4b67a8  cvtsi2sd xmm0, rax
0x4b67ad  movsd xmm1, qword ptr [rsp + 0x130] ; = get_fractional_tick()（0x519530，本帧的小数 tick）
0x4b67b6  subsd xmm1, xmm0                    ; elapsed = fractional_tick − active_tick
0x4b67ba  mulsd xmm1, qword ptr [0x19ef90]    ; × 30.0        ← f64 常量，立即数逐位
0x4b67c2  cvttsd2si rax, xmm1                 ; Rust `as usize`：先截断，再按下面两条饱和
0x4b67e9  ucomisd xmm1, 0 / 0x4b67f3 cmovae r13, rdx     ; < 0     ⇒ 0
0x4b67f7  ucomisd xmm1, [0x19f008] = 2^64    / 0x4b6806 cmova r13, -1 ; > 2^64 ⇒ usize::MAX
0x4b680a  mov   r12, qword ptr [rsp + 0x138]  ; r12 = points.len()
0x4b6812  cmp   r12, r13 / 0x4b6815 cmovb r13, r12       ; reveal = min(len, elapsed×30)
```

⇒ **每 tick 揭示 30 个采样点**。与 `docs/04` 的采样弦长 `0.01`、`docs/16` §12.1「每 tick 前进
0.29 棋盘单位」交叉：`30 × 0.01 = 0.30`，与 0.29 的实测差 = 最后一段不满 0.01 的残段。
（这一条交叉**不是**独立证明：两条都还没在真机帧上逐帧对拍过 ⇒ 见 §69.5。）

喂进 `0x498c70` 的六个参数（`0x4b69d4`–`0x4b69ec`）：`rdi` = drawer 对象、`esi` = soldier id、
`rdx` = 点数组（每点 16 字节 = 两个 f64）、`rcx` = `points.len`、`r8` = 上一行算出的
`reveal`、`r9d` = 打包颜色（`b` / `g<<8` / `r<<16`，`0x4b69be`–`0x4b69d1`）。
`0x498c70` 内部：按 id 在 `self` 的 `HashMap` 里取/建 `Line2D`（`0x498caa call 0x47dec0` = 哈希，
`0x498ce5` 起是探测循环），`set_default_color`（`0x498e30`）、
`set_z_index`（`0x498e46`）、然后 `for p in points[prev..reveal] { Line2D::add_point(p) }`（`0x498f80`–`0x498fb4`），
最后把 `entry[+0x20] = reveal` 记成下一帧的起点（`0x498fb6`–`0x498fbb`，`r14` = entry+0x28）
——**所以它是"只追加、不重画"**。
越界（`reveal > rcx`）走 `0x498fd1` 的 `panic::Location function_drawer.rs:45`（切片越界检查）。

### 69.4 对客户端的具体含义（像素保真）

1. **别再逐帧 `draw_line` 重画整条弹道**。原版是 `Line2D` 子节点、逐点追加：
   抗锯齿由 `Line2D` 的纹理/AA 模式决定，**拐角是 ROUND joint**（`set_joint_mode(2)`），
   线宽是**节点局部单位 0.125**（再乘节点 `scale`），不是画布像素。
2. 节点的 `position` / `scale` 每帧由 `0x499050` 设（`Node2D::set_position` 包装 `0x892890`、
   `Node2D::set_scale` 包装 `0x892b50`；后者在两个分支里分别传 `+scale` 与 `−scale`，
   参数 `esi∈{0,1}` 选分支 —— 镜像/翻转，**哪一队镜像**没定，见 §69.5）。
3. 起点/朝向：`add_point` 的第一个点是 `points[prev]`，第 2 个参数 `esi = -1` = 追加。
4. **`EntityDrawer::draw` 不画弹道**（§12.3.1 的"不画"这次补上了正向证据：
   它体内 `draw_line` / `add_point` 的引用数 = **0**）。

### 69.5 仍未证的（照实写）

1. **`[r12-4]` 那个 u32 是不是 `FunctionActive.active_tick`**：只看得出它来自
   `get_active_functions_on_tick`（`0x456df0`）返回的表；与 `docs/07` 的 `FunctionActive{owner_id,active_tick}`
   对上是**推断**（缺：读那张表的构造点）。
2. **真机帧上"逐点长出来"没有对拍**：公式是观测，`Line2D` 的实际 `points` 数组逐帧没读
   ⇒ 缺的证据 = 运行时 hook `Line2D::add_point` / 读 `points`（frida 脚本已有基础，
   见 `tools/frida_*.js`）。**下次手段**：在 `0x498fab` 下断，记 `(tick, reveal)` 序列，
   与回放里的 `FunctionActive.active_tick` 对拍。
3. **`set_scale` 的正负号选择**（`esi` 那个参数）语义未定：只在 `0x4b6147` 一处调用，
   `esi = dl`，来自 `0x4b6114`–`0x4b612b` 那一小段位运算（看着像"要不要翻转"）。
   **缺**：那一小段的输入含义（谁给了那个 bool）。
4. **`0x4993c0`（5 次 `draw_circle` + 引用 `"Write a function of x to hit the target"`）到底是干嘛的**：
   它也被 `0x4b5df0` 每帧调，且没有 Location。**未知**。
5. **`set_z_index` 的取值 `self+0x40`** 是什么（每兵图层序？）—— 未追。

### 69.6 复跑

```bash
export GW2_TARGET_SO=$PWD/.reference/game/libgraphwarrust.so
$PWD/.reference/venv/bin/python tools/unknowns_report.py --only plot        # 打印全链 + 正对照
$PWD/.reference/venv/bin/python tools/unknowns_probe.py chain add_point     # 任意方法名的全链
$PWD/.reference/venv/bin/python tools/unknowns_probe.py dis 0x498c70 --len 0x3e0
$PWD/.reference/venv/bin/python tools/unknowns_probe.py dis 0x4b67a0 --len 0x90
```

## 70. `EndingGame` 之后**没有**结算弹窗：联机模式下这条链在我方根本不存在（2026-11-26，任务 T18 / `task-15`）

> 判据与真值的完整记录在 **`docs/06` §68**（三层判据、逐元素归因、对 `docs/00` 那条 "~9.8 %" 的裁决）。
> 本节只写**客户端侧**：真机真值长什么样、我方卡在哪几行、要接哪几处、哪些是**推断**。
> ⚠️ 本轮硬红线：`client/**` **一行都没改**（另一名 teammate 正在改 `session.gd`）——本节**全部是测量与建议**。
> ⚠️ 编号说明：任务书（`specs/T18` §4）预分配的是 `## 71.`，本节**落 70** —— 因为
> `tools/check_doc_refs.py` 要求 `## NN.` **连续无空洞**，而 rebase 到当时的 master 后
> `docs/16` 最新是 **69**（`## 68` = T7、`## 69` = T14）⇒ 下一个空号是 70。
> 这与 T7 拿 68（预分配 65）、T14 拿 69 是同一条惯例。若 T17 的 `## 70` 先落，
> 合并时把两条重编成 70/71 即可，内容不用动。

### 70.0 一句话

用真回放的收场三条（`LifeInfo{232,false}` → `TurnCountInfo{2}` → `GameStateInfo{EndingGame}`）喂两侧：
**原版弹出填满的 `EndGamePopUp`，我方停在同一个对局屏上、什么都不弹。**
原因不是"画错了"，是**没有这条路**：`EndGamePopUp` 这张界面存在、也画得出来（selftest 里
`report_match_result()` 能把它弹出来），但**联机**模式下 `EndingGame` 这条事件**接不到**它。

### 70.1 四处阻断点（逐行，`master 5b9795b`）

| # | 位置 | 现状 | 后果 |
|---|---|---|---|
| 1 | `client/src/net/session.gd:314`（`"EndingGame"` 分支） | `room["ending"]=true; phase="ended"; ended.emit("EndingGame")` | 事件本身**收到了**，也**正确**地当成"正常结束"（不是断线） |
| 2 | `client/src/net/net.gd:119`（`_on_session_ended`） | `ended.emit(reason)` | 只是转发，没有副作用 |
| 3 | `client/src/app/app.gd:577`（`_on_net_ended`） | `print("[gw2/net] match ended (%s)")` + `online = false` | **到头了** —— 没有任何界面动作 |
| 4 | `client/src/screens/play_screen.gd:3008`（`"EndingGame"` 分支） | `_online_ending = true` + 一句 `_status(...)` | `_online_ending` 全文**只被赋值、从不被读**（3 处：`352` 声明 / `2754` 复位 / `3008` 赋值）⇒ 死变量 |

另外两处把"本地结算"那条路也堵死了（它们是**故意的**，但正好把联机收场漏掉）：

* `play_screen.gd:1752` `_on_shot_arrived()`：`if phase == "online": return` —— 联机弹道落地后**不结算**；
* `play_screen.gd:2123` `_check_match_over()`：`if _online_mode: return` —— 联机**不做本地胜负判定**
  （理由是对的：`docs/131` 说胜负只能有一个真相源 = 服务端）。⇒ 而唯一的
  `open_popup("EndGamePopUp")` 就在这条路的下游（`app.gd:738`，在 `report_match_result()` 里）。

**全网 `open_popup("EndGamePopUp")` 只有一个调用点**（`app.gd:738`），它的上游只有两个：
`play_screen._check_match_over()`（联机被挡）与 `client/tools/selftest.gd:1367`（测试）。
⇒ **联机模式下不存在任何通路**。这是**观测**（读代码），并被真机真帧复核（§70.2）。

### 70.2 真机那一侧长什么样（这是判据，不是"应该"）

原版同一份剧本、同一时刻的帧（1920×1160，三帧 sha256 相同 ⇒ 静止屏），逐像素量出来的：

| 元素 | 实测 | 与既有文档的关系 |
|---|---|---|
| 结算面板 | **(483,235) 956×691**，不透明，底色 `#1A3B2D`，近黑描边 + 圆角 | 与 `docs/130` §3.4 从 `.tscn` 推的**完全一致**（当年是逐位级，现在有真机复核） |
| 面板**不压暗背景** | 原版自己的 `endgame_popup` vs `match_play`：面板**外**只差 10 489 px（0.67 %，是第二发弹道残迹） | 新增事实：所以"整屏百分比"必然把对局屏的既有差异一起算进去 |
| 标题 | **`YOU WON`**，`title_theme`（Eraser 手写体），白字 ink bbox **327×60**（x 797..1123, y 248..307） | `.tscn` 静态是 `YOU lOST`；胜方侧运行时会改写成 `YOU WON` |
| 胜利者头像 | **只有 1 个格子显示**（Team1 只有玩家 229）：黄脸 `#FFCC00` **251×199** + 橙斗笠 `#FFBE33` **376×204** + 红带 `#960000`；合并 ink bbox **376×281**（x 762..1137, y 439..719） | **`docs/130` §4.2 的"543 px 大头像"推断作废**：格子可以是 543 px，但**画出来的头像只有 376×281**（3 张 TextureRect 按自己尺寸叠画，不跟格子拉伸） |
| 底部文案 | **`Team 1 Victory!`**，白粗体，ink bbox **309×38**（x 805..1113, y 882..919） | 与 `.tscn` 静态字号 **40** 一致 |

⚠️ 我方 `endgame_pop_up.gd:31` 的 `SLOT_ROW_FRACTION = 0.5`（行高 ×0.5 ≈ **271 px** 的格子）**比真值小**：
真帧里头像墨迹就是 **376×281**，光斗笠宽度（376）就超了 271。⇒ 下一轮按 `376×281` 反推，
别再沿用 271（本轮只登记，**不改代码**）。

### 70.3 要接哪几处（**建议**，本轮没动代码）

按 `src/graphwar_game_server.rs` / `docs/07` §8 的语义，"服务端发 `EndingGame`"= **正常结束**，
不是断线（`app.gd:576` 的注释自己也这么写）。所以最小接线是：

1. `app.gd::_on_net_ended()`：**不要只 print** —— 应该像 `report_match_result()` 那样
   `open_popup("EndGamePopUp")`，并**先把胜负/胜方写进 `last_result`**。胜方从哪来？
   * 联机时服务端**不发**胜方字段（`GameStateInfo{EndingGame}` 只有状态），
     所以胜方只能像原版那样**由客户端按自己的生命表算**（原版 `set_state(EndingGame)` 里
     `0x478136 call get_alive_teams` → `[self+0x11f]`，四行表见 `docs/14` §11.4）——
     我方 `turnstate::winner_byte(t1_alive, t2_alive, turn_limit_set)` **已经复现了那张表**
     （`src/turnstate.rs:190`），接线时直接用它，不要再造一个判据；
   * `get_alive_teams` 的口径要按**我方已有的生命表**（`play_screen._online_lives` + `_targets`），
     注意靶子与士兵**同表**（`docs/14` §11.5）。
2. `play_screen.gd`：`_online_ending` 这个死变量要么**删掉**，要么真被读——
   推荐后者：`_on_shot_arrived()` 里 `phase == "online"` 那一支**在 `_online_ending` 为真时**
   走收尾（而不是无条件 `return`）。
3. ⚠️ **别把"服务端关连接"翻成断线弹窗**：`net.gd::_on_session_closed` 现在无条件
   `disconnected.emit` ⇒ `DisconnectedPopUp`。真服务器在 `EndingGame` 之后会关连接，
   所以**已经正常结束**的会话关连接时**不该**弹"你已断开"。
   本轮实测到过这个假象：把服务器换成默认 `--collect 8 s`（发完 phase3 就关连接），
   我方画面变成 `You have been disconnected.` + `Ok` —— 而**原版**同一条件仍是结算弹窗。
   ⇒ 接线时必须区分"`ended` 之后的关闭"与"意外断线"。

### 70.4 这一屏的判据（照抄即可复现）

门槛仍是 `fixtures/frame_diff_thresholds.txt`（`9cc9fcda…`，一个数没改）；
数字入库 `fixtures/frame_diff_results_endgame.tsv` + `frame_diff_blocks_endgame.tsv`：

| 屏 | 判定 | 跨侧差异像素 | L1 | L2 超限块 |
|---|---|---|---|---|
| `match_ready` | 不过（L2，4 块） | 141 591（6.3574 %） | 过 | 4（最差 `(0,5)` 5.71） |
| `match_play` | 不过（L2，3 块） | 151 872（6.8190 %） | 过 | 3（最差 `(2,2)` 22.19） |
| **`endgame_popup`** | **不过（L1 主色/均值）** | **749 142（33.6360 %）** | **不过**（\|Δmean\| 60.055/53.303/60.830；主色 `#1A3B2D` vs `#FFFFFF`） | 18（最差 `(2,3)` **213.054**） |

**下一轮改完接线之后，这一屏的验收目标**（可执行的判据，不用再讨论口径）：

1. 我方截图上必须出现 `(483,235) 956×691` 的不透明面板，且该区第一主色 = `#1A3B2D`；
2. 标题行白字 ink bbox ≈ **327×60**、底部文案 ≈ **309×38**、头像内容 ≈ **376×281**；
3. 面板外只剩 `match_play` 那一批已知版式差异（§60.5 那几项），**不能**再引入新的整块差异。

### 70.5 遗留 / 未做

1. **没接线、没验证"接上就同屏"** —— 本轮红线。上面 §70.3 是**推断**（读代码 + 真值），不是实测。
2. 只有一种收场（Team1 胜 / 1 个胜利者）。**对战关（`YOU lOST`）、平局（胜方字节 2）、10 格全满**
   都没有真值；换一份真回放的收场尾部进 `fixtures/frame_endgame_events.txt` 就能采，管线不用改。
3. "弹窗在收到 `EndingGame` 之后第几帧出现"没量（本轮单点采样，`--endgame-wait` 可调）。
4. `_online_ending` 这个死变量是**本轮新发现的**；它连注释都没有，`docs/143` §5 想要的那条
   "结算完成前不结束"因此**只做了一半**（记了标记、没人读）。

## 71. 客户端"收到线上事件之后干什么"：原版是 `GraphwarRemoteEventHandler`（`0x3e6df0`），我方此前**没有这一层**；本轮补成 `GwNetEvents` 桥 + `session.gd` 的实体模型修正（2026-11-26，任务 T17）

> 数据与像素结论在 `docs/06` §67（含逐块表与两侧复跑命令）。本节只讲**客户端侧怎么接的**。

### 71.0 断点在哪

```text
服务端报文 ──TCP u16 大端长度 + JSON──▶ GwNetLink ──▶ GwNetSession._on_frame
                                                         │
                                    解析（GwNetFrame）/ 记账（session.room）
                                                         │
     ❌ 这里断了：原版是 GraphwarRemoteEventHandler::handle_server_remote_event
        （x86 0x3e6df0 / arm64 0x3e2830，switch 落在 tag-2）→ 22 个 manager 的 setter
        ⇒ 复原出来的 GraphwarPlanePosManager / NameManager / GraphicsManager /
          TargetManager / EntityEffectManager / EffectManager / ColorManager /
          ColorManager / TurnManager / ModeManager / FunctionManager / TeamManager /
          SoldierManager / PlayerManager / LifeManager / ObstacleTable 一个字节都收不到
```

`docs/02-module-map.md` §17 把 `graphwar_remote_event_handler.rs` 记成"只落了枚举与名字表、
171 个锚点的分发/订阅行为未实现（混装待拆）" ⇒ 客户端侧这条链路**从来没有接通**。
所以以前"缺 12 个事件处理器"只是**症状**：即使把那 12 个分支写进 `session.gd`，数据也到不了绘制层。

### 71.1 接法（三段，每段职责单一）

| 段 | 文件 | 职责 | 有没有第二份语义 |
|---|---|---|---|
| ① 解析 + 我方模型 | `client/src/net/session.gd`（`_apply`） | 线上字段 → `room` 的那几张表（界面层要读的） | 有（但只是"我方模型"，**不是**游戏规则） |
| ② 派发 | 同文件 `_feed_managers()` + `GwNetEvents`（`src/_scaffold/net_events_class.rs`） | 线上字段 → **复原 manager 的具体方法**（一事件一方法，落点逐条带地址） | **没有**：不重算任何规则 |
| ③ 消费 | `EntityDrawer` / `EffectDrawer` / `GraphwarPlane` …（既有类） | 从 manager 表拉数据画 | 有（`play_screen.gd` 的两处代偿还在，见 §71.4） |

`GwNetEvents` 的用法（GDScript）：

```gdscript
var ev := ClassDB.instantiate("GwNetEvents") as RefCounted   # 懒建，跨局复用
ev.call("reset")                                             # 装内核通道（幂等）
ev.call("pos_info", 230, -5.156306989169929, -9.889980889323086, 0.5)
#   → 返回这次调到的 manager 方法（"plane_pos_manager::set_position"），空串 = 这条没有落点
ev.call("dump")                                              # 各表快照（自检/取证）
```

`entity_removed` 是**扇出**：一次调用落到 9 个 manager 各自的 `handle_entity_removed_event`
（每个 manager 的模块文档里都有自己那条订阅，顺序固定，`cargo test` 有断言钉住）。

### 71.2 `session.gd` 的实体模型修正（**这条直接改了像素**）

| 改之前 | 改之后 | 后果 |
|---|---|---|
| `_ensure_entity()` 默认 `kind = "soldier"` | 默认 `kind = ""`；只有 `SoldierInfo` 造 soldier、`TargetInfo` 标 target | 玩家实体 229 与已删除的士兵 231 不再变成"停在 `(0,0)` 的士兵" |
| `TeamInfo` 无条件建实体 | **不建实体**（`TeamInfo` 的 `entity_id` 也可能是"玩家自己"） | 同上；棋盘正中那具假士兵 + 假准备圈消失 |
| `EntityRemoved` / `RemoveTeam` 没处理器 | 真的从 `entities`、玩家的 `soldiers`、边表里删 | 死人不复活、圈不再落到尸体上 |
| `ColorInfo` 是 `pass` | 记账（原版 `color_manager::set_color` 是**直接采纳**服务端颜色） | 界面层还没读（§71.4 第 3 条） |
| 没有"先到的事实"这一层 | 新增边表 `targets/teams/names/look/colors/entity_effects/effects/shots/active_ticks` | 事件乱序（`TeamInfo` 比 `SoldierInfo` 先到）也不丢信息 |

**为什么准备圈以前画在棋盘正中**（t8 §60.5 只记了现象）：`_soldiers` 原来是 `[229, 230, 231, 232]`
（四个"士兵"，前两个在原点），`play_screen::_refresh_plane()` 的 `_active_soldier_idx` 来自
`_turn_driver.first_shooter(alive)` ⇒ 取**第一个活着的** = 下标 0 = 实体 229 = `(0,0)`。
本轮之后 `_soldiers = [230]`，圈落在射手身上（**观测**：两侧真机真帧）。

### 71.3 复跑（怎么自己验这一层）

```bash
MAIN=/home/CG/Myprojects/graphwar2-rebuild; WT=$MAIN/.agent-work/cg/wt-t17
export CARGO_HOME=$MAIN/.reference/cargo-home
export CARGO_TARGET_DIR=$WT/.cargo-target          # 单独一行
export GODOT=$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT
cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/
HOME=$WT/.fakehome "$GODOT" --headless --path client --import     # 少这一步 Godot 静默不加载
# ① 映射表 + 落表结果（不碰引擎，纯 Rust）
cargo test --offline --features gdext-bindings net_events
# ② 两侧像素（流程与数字见 docs/06 §67.4）
python3 tools/frame_capture.py --side ours --flow match --out $WT/.agent-work/v/match-mine --display-num 96
```

### 71.4 遗留（三条都需要改 `play_screen.gd`，本轮按任务书**没改**）

1. **靶子图层**：`_begin_online()` 里 `_targets = GwTargetSet.new()` 之后**从不填** ⇒ 联机局画不出靶子。
   数据已经在 `session.room["targets"]`（+ 对应 `PosInfo`）；最小改法是在 `_begin_online()` 里
   `_targets.setup(...)` 一次。**副作用**：靶子以前被当成士兵画出来（错得"像"），改完之后那块会
   从"错元素"变成"缺元素"——`docs/06` §67.5 的 `(1,3)` 块就是这么变差的，别只看总数字。
2. **名字标签**：`_online_player_name()` 读 `app_node.state.players[pi].name`（= 本地 profile 名），
   **不读** `room["names"][entity_id]`（`NameInfo` 的真值 `cmdgz` 已经落在那里、也进了
   `GraphwarNameManager`）。原版方向是标签文本从 `NameManager` 拉（`docs/16` §44 那条链）。
3. **id 空间**（总根因）：`_sync_entities()` 给 `EntityDrawer` 的 id 是**士兵下标**与
   `TARGET_ID_BASE+tid`，而事件/manager 用的是**实体 id**。⇒ 外观/名字/颜色即便全部进了 manager
   也**没有消费者**。要么播放屏改用实体 id，要么在桥里加一张"下标 → 实体 id"的别名表并由播放屏填。

### 71.5 并入 master 之后的重测（同一棵树上的对照）

`docs/06` §67.10 是这一节的数字版：把 `session.gd` 换回 master 版再拍一次，**别的都不动**，
得到 `match_ready` 7.2565 % → **6.4459 %**（L2 超限 6 → 4）、`match_play` 7.6648 % → **6.8788 %**（6 → 3）。
也就是说：本轮这一层（事件派发 + 实体模型）单独值 **−0.81 pp / −0.79 pp**；
`Fire!` / 键盘 / `f(x)` 行 / 右下偏移量几块**一格都没变**（那些要改播放屏的版式与字体）。

## 72. 剩余 13 屏第一次有像素真值：**四个小弹窗本身几乎逐像素相同**，残差全在 LAN 大厅 / GameSetup / 对局屏三块底图；附 6 条**客户端视角**的发现（2026-11-26，任务 T20）

> 数字与逐屏归因在 `docs/06` **§69**（含入库 TSV `fixtures/frame_diff_results_rest.tsv` / `frame_diff_blocks_rest.tsv`）。
> 本节只写**客户端侧**：这批差异分别落在哪个文件/哪个函数上，以及采集过程中发现的 6 条
> "我方行为与原版不同"的观测。**本轮不改客户端一行**（任务约定），所以下面全是**待办**，不是已完成。

### 72.0 一页结论

| # | 结论 | 证据 |
|---|---|---|
| ① | 13 屏里只有 `join_level_popup` 逐像素过（0 px）；其余 12 屏不过，但 **L1 13/13 全过**（尺寸/全局均值/第一主色都对）| `docs/06` §69.3 |
| ② | **弹窗不是问题**：`add_bot` 面板 1 px、`connecting`/`disconnected` 面板四角 38 px（`max\|Δ\|≤15`）、`join_ip` 面板 179 px、`confirm_exit` 面板 1 725 px、`chat_popup` 聊天条带 136 px | `docs/06` §69.4 |
| ③ | 残差几乎全在**三块底图**：LAN 大厅表区（33 213 px，在两屏里一位不差地重复出现）、GameSetup（90 801 px）、对局屏（§60.5 已归因）| 同上 |
| ④ | 最便宜、最该先改的 4 条：`GLOBAL_ROOMS` 一条名字 + 行序、`Start` 的 `disabled`、默认玩家名 `user`→OS 登录名、LAN 表头三列右移 | §72.1 |
| ⑤ | 发现 6 条**行为**差异（不是版式）：聊天浮层盖住顶栏开关、默认名硬编码、`Start` 被 disabled、缺本机地址、Connecting 2 s 自超时、Global 占位行内容 | §72.2 |

### 72.1 逐屏 → 落到哪个文件/函数（下一轮直接照这张表派活）

| 屏 | 差异比例 | 归因 | 客户端侧落点（**待改，本轮没改**）|
|---|---|---|---|
| `lan_lobby_local` | 1.4912 % | 版式：表头三列右移 **+17 / +35 / +53 px**，行内模式图标 **−4…−11 px**（`Players` 列与 `Join` 列本身对齐）| `client/src/screens/lan_lobby.gd` 的**表头行**（`NameContainer/PlayersContainer/ModeContainer` 的 `size_flags_stretch_ratio` 与标签对齐）+ 行内 `ModeContainer` 的四个 `AspectRatioContainer` |
| `lan_lobby_global` | 3.3492 % | 数据：四行内容/行序错（原版 `US Room 1 / US Room 2 / EU Room 2 / EU Room 1`；我方 `US Room 3 / EU Room 1 / EU Room 2 / US Room 2`）+ 上一条的版式 | `lan_lobby.gd::GLOBAL_ROOMS`（`client/src/screens/lan_lobby.gd:66`）—— **一条名字错（`US Room 3` 原版没有）+ 行序不同** |
| `player_skins` | 0.0850 % | 字串：NAME 输入框 | `client/src/app/store.gd:72`（`"name": "user"` 硬编码）——原版取 **OS 登录名**（本机 `CG`）；整页其余**逐像素相同** |
| `player_faces` | 0.1378 % | 同上 + 卡片边缘灰阶（`(20,510)` 原版 `(55,55,55)` vs 我方 `(31,31,31)`，`max\|Δ\|=61`）| 同上；边缘灰阶在 `client/src/ui/theme_factory.gd` 的 `shop_theme`（`Button/styles/normal` 的边框/阴影）|
| `player_hats` | 0.1378 % | 同 `player_faces`（数值一模一样）| 同上 |
| `game_setup` | **7.1054 %** | 缺元素 2 处 + 版式 2 处（详见下行）| `client/src/screens/game_setup.gd` |
| —— 玩家行 | 23 746 px | 原版 `X 0 CG [+] 🍈🍈 [−] [→]`；我方 `X user [小+] 🍈 [小−] [小→]` | 缺 **rank 数字**、**少一个 melon**、`+`/`−`/`→` 三键**没有底板**（`_player_row()` 一带）|
| —— 底部排 + Start + 地址 | 121 711 px | ① 左下角**本机地址文本整条缺失**；② 整排与 `Start` 纵向偏低（`Start` 压到 1105 起）；③ `Start` 是 **disabled 外观** | ① `game_setup.gd` 没有"本机地址"这个 `Label`（原版从 `start_graphwar.sh` 那台服务器取 `ip:port`）；②③ `_bottom_row()` / `Start` 按钮的 `disabled = not state.can_start()` |
| `add_bot` | 4.0770 % | **底图**（GameSetup）；弹窗本身 **1 px** | 不用改 `add_bot_pop_up.gd`；改 `game_setup.gd` 就会掉 |
| `join_ip` | 1.8327 % | 底图 LAN 大厅 + 输入框四角（179 px）+ 底部 ` Join IP ` 按钮 **hover 态** 5 075 px | `client/src/screens/connect_popups.gd` 的 `LineEdit` 圆角（`StyleBoxFlat` 的 `corner_radius`）+ LAN 大厅底排按钮的 hover 主题 |
| `connecting` | 1.4965 % | 弹窗本身四角 38 px（`max\|Δ\|=9`）+ 底图 | 基本不用改；见 §72.2 ⑤ 的超时行为 |
| `disconnected` | 1.4965 % | 同上（四角 38 px，`max\|Δ\|=15`）| 同上 |
| `confirm_exit` | 5.1297 % | **底图**（对局屏），弹窗只占 1 725 px / 1.5 % | 不用改 `confirm_exit_pop_up.gd`；改对局屏（§60.5 的清单）|
| `chat_popup` | 6.9948 % | 浮层第二条带 136 px；多出的是**我方叠在白板上的两串白字** | `client/src/screens/chat_pop_up.gd`（消息区初始内容）+ 对局屏的名字标签接线（§60.5）；另见 §72.2 ① |
| `join_level_popup` | **0** | 逐像素相同 | 不用改 |

### 72.2 采集过程中发现的 6 条**客户端行为**差异（不是版式，都是真帧上看到的）

1. **我方 `ChatPopUp` 是整屏浮层，把顶栏那颗 `toggle_chat` 开关盖住了**（原版不盖：原版聊天浮层打开后，
   顶栏那排开关仍然**亮**、还能再点一次把聊天关掉）。证据：同一串点击 `(1013,48)` 在原版能关掉聊天、
   在我方点不到那颗键（我方帧里那颗键被压暗，属浮层内）。**影响**：预注册写的点击次序在我方走不通，
   本轮改成"先拍退出框再开聊天"（`docs/06` §69.6 坑 4）。
   ⇒ 待查：`chat_pop_up.gd` 的根节点是否 `set_anchors_preset(PRESET_FULL_RECT)` 且 `z_index` 高于
   `PlayScreen` 的 `ExtraOptionsVBox`（原版是 `ScreensControl` 的**兄弟**节点、聊天层在**顶栏之下**的画法）。
2. **默认玩家名硬编码 `user`**（`client/src/app/store.gd:72`）⇒ 玩家页 NAME 输入框、GameSetup 玩家行、
   聊天里的名字全跟着错（原版取 **OS 登录名** = 本机 `CG`）。这一条**一次能修三屏**的差异。
3. **`Start` 被做成 `disabled`**：原版无 Bot 时按钮是**正常态**、点了**静默无操作**（`docs/22` §5.1），
   我方把 `can_start()` 直接接到 `disabled` ⇒ 外观与状态都不对（`game_setup.gd` 的 `_start_game` 附近）。
4. **GameSetup 左下角缺"本机地址 `ip:port`"** 那条 `Label`（原版有，`192.168.31.224:41329`；端口每次随机）。
5. **我方 `ConnectingPopUp` 约 2 s 自己就切到 `DisconnectedPopUp`**（噪声地板 0.7131 %：第 2/3 帧已经不是 Connecting）；
   原版**不超时**（实测 >10 s 仍停在 Connecting）。⇒ 握手超时的时长要有出处，不能自定。
6. **Global 页四行占位**：`GLOBAL_ROOMS` 一条名字（`US Room 3`）原版真帧里没有，且行序与原版不同
   （原版 `US Room 1 / US Room 2 / EU Room 2 / EU Room 1`）。这一页原版**离线时也画这四行固定内容**（真帧），
   所以它可以做到更接近 —— 但这四行的**来源**（是否 hardcode 在原版 Rust 里）**未知**，本轮只记观测。

### 72.3 复跑（客户端侧注意：三件必须就位）

```bash
WS=/home/CG/Myprojects/graphwar2-rebuild; WT=$WS/.agent-work/cg/wt-t20
export CARGO_HOME=$WS/.reference/cargo-home
export CARGO_TARGET_DIR=$WT/.cargo-target
export GODOT=$WS/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/     # ← 不拷 = 跑旧内核，且不报错
$GODOT --headless --path client --import                 # ← 不 import = 新 .gd 静默不加载
python3 tools/frame_capture.py --side ours --flow setup --out $WT/.agent-work/v/setup-mine --display-num 102
```

* 我方客户端的 `HOME` 必须可写（`tools/frame_capture.py` 会给它一个新建空目录）；
  `client/assets/` 必须已用 `python3 tools/extract_assets.py` 从 `Graphwar.pck` 解出来（仓库不含媒体文件）。
* 完整 6 条 flow 的两侧复跑命令在 `docs/06` **§69.7**（照抄即可）。

### 72.4 遗留 / 未做

1. **客户端一处也没改**（任务约定"只测量 + 归因"）：§72.1 的 12 行全是**待办**。
2. 只测了一个局面（`fixtures/frame_match_events.txt` 的 S7）；`confirm_exit` / `chat_popup` 的底图残差只对这一个局面成立。
3. 没测"换过皮肤之后"的 Faces / Hats（本轮都是默认 `yellow`）。
4. **`ChatPopUp` 的 z 序/浮层范围**只从"点不到那颗开关"反推出"我方浮层盖住顶栏"，
   具体是哪个节点/哪一层挡住**没有 dump**（**推断**：`chat_pop_up.gd` 的根节点满屏 + `z_index` 高于顶栏）。
5. 断线后原版停在哪一屏**仍未观测**（我方是"回主菜单"，`app.gd` 里已标"自定"）；本轮只拍到 `DisconnectedPopUp` 本身。


## 73. 客户端侧：回放屏的**准备圈**（三段弧）怎么接；光标 3 px 的落点；`EntityDrawer::draw` 的坐标系定死了（2026-11-26，任务 T21）

> 本节只写**客户端侧**的接线与语义（算术在 `src/entity_drawer.rs`，指令证据在
> `docs/06` §71）。前情：§68（t7）把回放屏的右列宽 / 底栏高 / 无框输入框 / 士兵外观与名字标签接上，
> 跨侧差异压到 0.217 %；本节补的是**准备圈**那条链路的一个接线缺口。

### 73.1 一条定死的坐标系：`EntityDrawer::draw` 的实参是**棋盘单位**

`0x4b2890` 的第一条图元是 `draw_set_transform`（槽 `0x9bc018`，调用点 **`0x4b2af8`**）：
`pos = size × 0.5`、`rotation = 0`、`scale = (mirror ? −k : k, −k)`、`k = size.x / 50`
（`0x4b2a80 divss [0x1b9fc8]`，`0x1b9fc8 = 0x42480000`）⇒ 之后所有
`draw_arc` / `draw_polygon` 的坐标都是**棋盘单位**。`GraphwarPlane::draw`（`0x4b5df0`）与
`AxisDrawer::draw`（`0x4e05b0`）**同一条**（前者的调用点 `0x4b607d`）。

这一条同时解释了两件旧账：

* `entity_drawer_class.rs` 里"准星坐标单位是**推断**"那条可以撤了 —— 是棋盘单位，**观测**；
* 旧实现把 `0.3` 的线宽与角度**原样**当像素送进屏幕坐标系 ⇒ 环只有 0.3 px 宽（看不见）、
  而且方位是上下镜像的。现在按原版发一条 `draw_set_transform`，实参保持棋盘单位。

```text
@export show_ring_arrows : bool   # 默认 true（= 与上一轮逐字相同）
last_transform() -> PackedFloat64Array   # [pos.x, pos.y, scale.x, scale.y]（rotation 恒 0）
```

### 73.2 回放屏为什么**要**画准备圈（旧注释是被证伪的）

旧注释（`play_screen.gd::_sync_entities`）写"回放模式不画准备圈（原版真帧：棋盘上 0 个红箭头）"。
真帧复测把这句话说准了：**红箭头确实没有，但三段弧有**（`docs/06` §71.1-B 的圆拟合）。
两件事一起看才通：

| 图元 | 回放真帧 | 闸门（指令） |
|---|---|---|
| 3 段 `draw_arc`（半径 `pos_radius×1.5`、宽 `0.3`、H=π/6、A0=V/120） | **有** | 弧侧 `0x4b32e2 test %r14b,%r14b` |
| 3 个 `draw_polygon`（外凸箭头） | **无**（径向直方图 r>23.3 px 为 0） | 箭头侧 `0x4b2fc0 cmp [rax+rdx],ebx` / `0x4b2fc3 je 0x4b37f0`：id 不在 `[[rsp+0x120]+0x20]` 那张 `Vec<u32>` 里 ⇒ 整块跳过。**那张表是什么 = 未知** |

⇒ 播放屏在回放分支：`set_ring` + `set_ring_base`（`V = base = _replay.tick()`）+ `show_ring_arrows = false`。
`V` 的语义（`0x4b2e10 call 0x519530` = `get_fractional_tick`）与真帧反解出的 **558**
（= 载入 tick，[`docs/06-verification.md`](06-verification.md) §63.0⑥ 的真机读数）独立吻合 —— 这也是"回放播放头就是那个 tick"的第三个旁证。

**门没解出来之前只能按观测选**：环画给"回放里所有活着的士兵"（原版是 `get_alive` ∧ `is_on_turn`，
回放侧没有 turn 状态源）。本样本 1 具士兵 ⇒ 与真帧一致；多士兵回放**可能多画**。
环色 = 这具士兵自己的队色（`team_color` 只有一个 ⇒ 异色多士兵会同色，**我方化简**）。

### 73.3 光标：3 px 落在哪里，以及"它为什么永远对不准"

* **落点**：真帧 `x1182..1184 × y1066..1155`。左边界 = 文本 advance 的 x
  ⇒ 引擎画的是 `Rect2(caret_x, top, 3, 90)`，**不是居中的 3 px 线**（旧实现画线 ⇒ `1181..1183`，偏 1 px）。
  已改 `client/src/play/function_input.gd::_draw`。
* **闪烁**：`recovered-src/play_screen.tscn` 的 `GraphwarFunctionInput` 节点上逐位写着
  `caret_blink = true` + `caret_force_displayed = true` ⇒ 按引擎默认周期（`caret_blink_interval`
  默认 **0.5 s**）闪。旧实现只在"归零"那一刻 `queue_redraw()`，而那一刻相位在"亮"的半周期
  ⇒ **每次重画都画亮的**（看上去常亮、实际从不熄灭）。已按半周期翻边重画。
* ⚠️ **相位逐运行随机**：同一台机、同一份冻结回放，**原版自己两轮**拿到的是两种帧
  （一轮 `replay_play` 亮 / `replay_end` 灭；另一轮两屏都灭）。所以 `tools/frame_diff.py` 的
  L3 `max|Δch| ≤ 8` 在这两屏上**没有可复现的解** —— 每轮约 1/2 概率多出 270 px / `max|Δch| = 238`。
  这不是接线问题，**不去凑相位**（理由见 `docs/06` §71.5-B）。

### 73.4 回放屏残余（客户端侧还没做的三件）

逐块数字与理由见 `docs/06` §71.3 / §71.6，这里只记"改哪个文件"：

| 项 | px | 动手的地方 |
|---|---|---|
| 修正常数标签偏右 17 px | 1 788 | `play_screen.gd::_replay_draw_shot` 的 `_offset_label.text` 与 `OffsetContainer` 的最小宽。**机制未知**，别按"凑像素"改 |
| 名字标签的字形被 1.279× 放大糊掉 | ~1 100 | `play_screen.gd::_fit_canvas` 的 `Control.scale` 画布模型（拆掉它 = 六个类按实尺寸画，`PIXEL_OFFSET`/`PX_PER_UNIT`/`CURVE_SCALE` 三个绝对常量都要改成按 `size` 推） |
| `f(x)=` 图标 77×27 → 81×30 | 636 | `play_screen.gd::build()` 的 `_fx_button`：原版结构是 `FxContainer → AspectRatioContainer(stretch_mode=1) → FxTextureButton`（`text` 九个空格 + `expand_icon = true`），T4 的简化把 AR 那层省了。**会改 FxContainer 最小宽 ⇒ 挪动已对齐的输入框文本**，没做 |

## 74. 按真值修三屏（客户端侧）：三个**时序/取值**错误，一处结构性列宽，GameSetup 重做玩家行（2026-11-26，任务 T25）

> 像素数字与逐项证据在 `docs/06` **§75**（含入库 TSV `fixtures/frame_diff_results_rest.tsv`）。
> 本节只写**客户端侧**：改了哪个文件、哪一行、为什么、以及复跑时会再踩的坑。

### 74.0 一页结论

| 屏 | 改前 | 改后 | 落在哪个文件 |
|---|---|---|---|
| `player_skins` | 0.0850 % | **0 %（逐像素过）** | `client/src/app/store.gd`（默认玩家名）|
| `player_faces` / `player_hats` | 0.1378 % | **0.0528 %** | `client/src/app/store.gd`（名字）；圆角灰阶那一项**没做成**（见 73.4）|
| `game_setup` | 7.1006 % | **1.2465 %** | `client/src/screens/game_setup.gd`（4 处：底排脚本、`Start` 外观、玩家行重做、行内留白）|
| `lan_lobby_local` | 1.4912 % | **0.1352 %** | `client/src/screens/lan_lobby.gd`（表头时序 + 行内列宽）|
| `lan_lobby_global` | 3.3492 % | **0.6003 %** | 同上（数据那部分**不能也不该**改，见 73.3）|

### 74.1 三个"看起来是版式、其实是时序/取值"的错误

1. **`GwViews.attach()` 挂晚了 ⇒ 原版视图脚本静默不跑**（踩了两次，都是同一个根因）
   * `lan_lobby.gd`：`GwViews.attach(join_head, "LanLobbyFontResize.gd")` 写在
     `join_head.add_child(ghost)` **之前**，而 `join_head` 那时**已经在树里**（`header.add_child(join_head)`
     在 attach 之前）⇒ `_ready` 立即跑，`for node in get_children()` 遍历到**空集** ⇒ 那颗 ghost 按钮
     停在主题默认字号 24，最小宽度 68 px（真值 136）⇒ 表头三格多出 71 px 可分配宽度，
     按 1 : 0.1 : 1 分掉 = **`Room Name` +17 / `Players` +35 / `Game Mode` +53 px**。
   * `game_setup.gd`：底排 `HBoxContainer` 里的 `LobbyButtonContainer.gd` 也是 `add_child` 之后才 attach
     ⇒ 脚本没跑 ⇒ 三个子节点都没有 `custom_minimum_size = (384,0)`、`Start` 也没吃到字号 64
     ⇒ `Start` 只有 44 px 高、整排跟着矮一截（真帧 384×96）。
   * **改法固定**：`var row := GwUI.hbox(...)`（**先不挂父节点**）→ 建子节点 → `GwViews.attach(row, ...)`
     → `parent.add_child(row)`。`client/src/ui/gw_views.gd` 里对"已经进树"这种情况有 `push_error`，
     但**只在客户端的 `game.log` 里**（`<out>/game.log`），`tools/frame_capture.py` 不当失败 ⇒
     复跑时若看到某块"改了没反应"，先去 grep 这行：`ERROR: GwViews: ... 已经在树里`。

2. **`PlayersContainer` 缺结构性最小宽度**（`lan_lobby.gd::_room_entry()`）
   * 行内这一列只有一个数字（`1` / `0`，文本最小宽度 29 px），可真帧那一列**固定 111 px**，
     且两种文本**一样宽** ⇒ 不是文本撑出来的。
   * 反解（Godot 的分配规则）：`(1920 − 3×4 − 144) = 1764` 按 1 : 0.1 : 1 分 = 840 / 84 / 840，
     `84 < 111` ⇒ 这一列被顶到 111，其余两列各让 13.5 ⇒ **826.5 / 111 / 826.5**；
     此时四个模式图标中心 = 1151.25 / 1289.6 / 1428 / 1566.4，与真帧**逐个数吻合**。
   * 取整实测：`111` 时四个图标各差 1 px，**`112` 时逐个精确** ⇒ `custom_minimum_size = (112, 0)`。
   * ⚠️「原版为什么是 111」**没有证据**（`game_room_entry.tscn` 里这一列没有 `custom_minimum_size`，
     行是 Rust `GraphwarLanVBox` 建的）⇒ 代码注释里标**推断**。

3. **默认玩家名硬编码**（`store.gd`）：原版取 **OS 登录名**（真帧 `CG` = 本机 `USER`/`LOGNAME`/`id -un`）。
   新增 `static func os_login_name()`（`USER` → `LOGNAME` → `USERNAME`，取不到返回空串，**不**退回自造值），
   `DEFAULT_NAME` 在 `_static_init()` 里算。Godot 4 的 `OS` 单例**没有** `get_login_name`，只有
   `get_environment()` —— 这是为什么只能读环境变量（`USER`/`LOGNAME` 在本机与 login name 实测同值）。

### 74.2 GameSetup：`_player_row()` 按 `.tscn` 结构 + 真帧尺寸重做

`recovered-src/team1_entry.tscn` 给的是**节点形状**（16 个子节点：4 个
`AspectRatioContainer → GraphwarButton(text = "    ", icon, expand_icon)`、`RankIcon`、
包 `PlayerNameLabel` 的 `MarginContainer`（挂 `GameSetupPlayerEntry.gd` = 宽/40）、
行里那句 `Label text = "     "`、5 个 `MarginContainer`（挂 `SoldierIconMarginContainer.gd` 的**负 margin**）…），
但**尺寸**只在真帧里：行高 67（= 名字 Label 在 48 px 下的最小高度）⇒ `AspectRatioContainer`
的 `stretch_mode = 1`（高度控宽度）⇒ 四个键全是 **67×67**。逐元素真帧表在
`game_setup.gd::_player_row()` 的注释里（含 `RankIcon` 墨迹 23×36、两颗士兵墨迹共 67 px、
那句 5 个空格 = 105 px、行尾留白 11 px）。

两个**反算**（都不是照抄 `.tscn` 能得到的，必须量）：
* **`RankIcon` 的盒子**:= `(65, 行高)`：`ranks/rank_0.svg` 的画布留白很大，墨迹只占盒子宽 39 % / 高 53 %
  （实测：盒子 23×36 时墨迹只有 9×19）。
* **士兵槽 = 66 px 盒子 + `margin_left/right = -屏宽/100 = -19 px`**：负 margin 让相邻两颗叠起来
  （真帧两颗 34 px 的墨迹并成 67 px）。原版这一层的脚本 `SoldierIconMarginContainer.gd` 在
  `recovered-src/` 里有、但**不在** `client/src/views/` 那 27 份里（那份清单不能自己加第 28 个）
  ⇒ 把那**一行**公式照抄进 `game_setup.gd`，注释里写明出处。

**默认士兵数没改（仍是 1）**：真帧上原版每人 **2 名**士兵，本轮试过把
`game_state.gd::add_human()` 改成 2 —— GameSetup 能到 **1.0486 %**，但自检
"③ 我方全灭 ⇒ `own_wiped` / 人类负"两条立刻红（按每人 1 兵构造的），**回退**。
另外 `game_state.gd` **不在本任务允许改的文件清单里**。⇒ 保留 1.2465 %，这条登记成遗留。

### 74.3 `lan_lobby.gd::GLOBAL_ROOMS` **没改**（附证伪过程）

`docs/06` §69.4 说这一页是"一条名字错 + 行序错"，据此可以照真帧把占位行改对。**本轮实测否定它**：

| 采集 | 原版真帧四行 |
|---|---|
| T20（§69.4）| `US Room 1` / `US Room 2` / `EU Room 2` / `EU Room 1` |
| T25（本轮）| `EU Room 1` / `US Room 2` / `US Room 4` / `EU Room 2` |

内容与顺序都变了（本轮出现了 T20 那次没有的 `US Room 4`）⇒ 这四行是**原版连真 broker 拿的实时房间表**，
名字随在线房间变、顺序**推断**是 `HashMap<SocketAddr, GameInfo>` 的迭代序（每进程不同）。
⇒ 照某一帧改 `GLOBAL_ROOMS` 只是"拟合某一次快照"，**不是复原**（下一个采集日就全错）。
所以：**版式那 16 100 px 归零、数据那 13 369 px 留着**，要"过"只能真连 broker（`docs/115`）。

### 74.4 `_entry_card()` 试过、回退了（faces/hats 的 1176 px 没做成）

已定位：`shop_button_entry.tscn` 里画 3 px 黑边的只有 **`SkinBackgroundButton` 与 `Button` 两层**，
白卡层（`GraphwarButton` + 白 `ColorRect`）**不描边** ⇒ 圆角那一圈 AA 被合成 **2 遍**；
我们给白卡也用了 Skins 页那份"白底 + 3 px 黑边"⇒ **3 遍**，圆角处更黑
（真帧 `(20,510)` 原版 `55,55,55` vs 我们 `31,31,31`）。
⇒ 试了"白卡不描边"（`player_screen.gd::_entry_card()`）：**0.0528 % → 0.0550 %、`max|Δ| 61 → 83`**，
外圈 AA 反而变亮（原版最外那一圈还有点黑），**比原来差 ⇒ 已回退**（`git checkout player_screen.gd`）。
根因是 **Rust `GraphwarButton` 的圆角矩形抗锯齿细节**（`docs/archive/137` §7 记"未知"），
而 `docs/129` §3.2 已证明我们单据 `StyleBoxFlat` 的 AA 与它逐像素相同（Skins 页 0 px 即证据）
⇒ 差别只可能在"几层怎么叠"。要继续挖：给三层各做一个"只画这一层"的开关分别拍帧。

### 74.5 复跑（客户端侧三件必须就位）

```bash
WS=/home/CG/Myprojects/graphwar2-rebuild; WT=$WS/.agent-work/cg/wt-t25
export CARGO_HOME=$WS/.reference/cargo-home CARGO_TARGET_DIR=$WT/.cargo-target HOME=$WT/.fakehome
export GODOT=$WS/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT
cargo build --offline --features gdext-bindings
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/     # ← 不拷 = 跑旧内核，且不报错
$GODOT --headless --path client --import                 # ← 新工作树缺 client/.godot/ ⇒ 空白的帧
python3 tools/frame_capture.py --side ours --flow setup --out $WT/.agent-work/v/setup-mine --display-num 142
grep -n "GwViews\|ERROR" $WT/.agent-work/v/setup-mine/game.log   # ← 原版脚本挂载失败的**唯一**痕迹
```

### 74.6 遗留（需要别条线/lead 决定的）

1. **本机地址 `ip:port`（2661 px）**：数据不在客户端（不开对局 TCP 监听、不做 UDP 广播，
   `App.local_room["address"]` 恒空）⇒ 要么实现房主广播 + 监听，要么接受这一格空着。
2. **`Start` 的"静默无操作"**：外观已改成正常态；`app.gd::_start_game()` 在不能开始时仍会
   `notify(...)`，原版是静默（`docs/108` §7 登记的有意偏离）⇒ **属交互决定，本轮没动**。
3. **标题字形 AA（12 794 px）**：GameSetup 改后剩下的最大单项，属字体/MSDF 管线。
4. **`add_human()` 默认 2 兵**：会影响"LAN 建房那一局的自机"士兵数，`play_screen` 那条线若对本值
   有隐含假设需知会（本轮 `selftest` / headless 全绿）。

## 75. 客户端侧：对局屏 S7/S8 的**消费端**接线（id 空间 / 靶子 / 名字 / 队色 / `Fire!` 字号 / 右下偏移量）+ 回放光标的**节奏**（2026-11-26，任务 T26 / `task-23`）

> 验收数字与逐块表在 `docs/06` §76（本节只写**客户端这边动哪个文件、为什么这么动、怎么复跑**）。
> 预注册判据：`fixtures/play_screen_final_targets.txt`（先于代码改动单独 commit）。

**一句话**：T17 把 11 个事件处理器接进了 `GwNetEvents`，但**消费端没接** —— 播放屏交给
`EntityDrawer` 的 id 是"士兵下标"，而事件/manager 说的是**实体 id**；靶子层从不填；名字读本地
profile；颜色用界面自定色表；`Fire!` 的字号覆盖被自己多插的一层容器挡住；右下偏移量只有开火后才写。
本节把这六条**在客户端这一侧**一条条接上，并给两条"看起来像小事、其实是真 bug"的发现
（`FireContainer.gd` 只遍历**直接**子节点、`Screen._apply_size_recursive` 会**遍历整棵树**）。

### 75.1 六个消费端的接法（都在 `client/src/screens/play_screen.gd`，一个文件）

| # | 函数 | 关键一行 | 为什么是这一行 |
|---|---|---|---|
| ① | `_sync_entities()` | `var eid := int(s.get("entity_id", s.get("id", i)))` | 联机 `entity_id` / 回放 `id` / 本地局才退回下标。**这一个键**决定"manager 里的事实能不能被画出来" |
| ① | `_sync_entities()` 的 `ring_ids` | 键用 `eid` | 环的键与 `want` 必须同口径，否则 `want.has(i)` 在联机局**全 miss**（环一个都画不出来） |
| ① | `_on_online_message()` | 五条外观事件 → `_refresh_plane()` | 这些事件**晚于** `begin_match()` 到（本剧本：`begin_match` 在事件 35，名字/三张图在 36..42）⇒ 建屏那一刻 `room` 的边表还是空的，而且之后**没有任何东西**会再读它 |
| ② | `_build_online_targets()`（新，30 行） | `_targets.setup(positions)` + `_target_entity_ids` | `GwTargetSet` 只存"位置 + 生死"，`target_id` 是**下标**；而绘制/manager 要**实体 id** ⇒ 必须留一张映射 |
| ② | `_view_targets()` | 联机分支返回 `_target_entity_ids[idx]` | 与 ① 同一个 id 空间 |
| ② | `_look_for()` | 缺项按种类补默认（靶子 `target/no_face/no_hat`） | `set_entity_look()` 是**三件一起换**的：传空串会让那两层精灵落到"纯色兜底"（实测靶子变成 55×55 蓝方块 2 970 px） |
| ③ | `_online_entity_name()`（新） | `names[eid]` → `names[player_id]` → profile 兜底 | 本样本 `NameInfo` 只有 `{229:"cmdgz"}` 一条，而射手是玩家 229 名下的**士兵 230** ⇒ 只查 `names[eid]` 会查空 |
| ③ | `apply_font_scale()` | 撤掉 `EntityDrawer` 那层的 `normal_font_size` 覆盖 | 见 §75.3 |
| ④ | `_online_entity_color()`（新） | `colors[eid]` → `colors[player_id]` → 本队色表 | 同上：`ColorInfo` 只有玩家实体那条；这个值同时喂名字笔画色与环色（真帧上两处**同色**） |
| ⑤ | `build()` 的 Fire 行 | `fire_margin.add_child(clip/fire)`，不再套 `Control("FireStack")` | 见 §75.2 |
| ⑥ | `_refresh_offset_label()`（新，45 行） | `c = y0 − f(x0)`（空函数 ⇒ `c = y0`） | 原版标签跟的是**本地输入框 + 当前射手**；旧实现"手改清空 / 开火后写内核这一发的修正"两处都在跟别的东西 |

### 75.2 两个"看起来像小事"的真 bug

**① `FireContainer.gd` 只遍历直接子节点。** 原版 `.tscn` 里 `FireContainer` 的直接子节点就是
`ClipButton` + `FireButton`；`FireContainer.gd::update_sizes()` 是

```gdscript
for node in get_children():
    node.custom_minimum_size = Vector2(screen_size.x * 0.07, 0.0)
    node.add_theme_font_size_override("font_size", screen_size.x / 30)
```

我方 `build()` 多插了一层 `Control("FireStack")` 当叠放容器 ⇒ 字号只写到了那个**空容器**上，
两颗按钮一直用主题默认 `default_font_size = 24`（原版是 屏宽/30 = **64**）。真帧判据：
`(1636,4)-(1916,112)` 里近白像素 原版 **2 357** / 我方 **261**；去掉中间层后我方 **2 357**（逐值），
该 ROI 差异 3 098 → **10 px**。
⚠️ 这也是 T25 那条"`GwViews.attach()` 必须在 `add_child()` 之前"的**同族陷阱**：
原版视图脚本的 `_ready` 只跑一次，**它遍历谁、什么时候跑**都得与实际结构对上。

**② `Screen._apply_size_recursive()` 会遍历整棵树。** 它给**所有** `Label/Button/LineEdit/TabContainer`
写 `font_size`、给**所有** `RichTextLabel` 写 `normal_font_size = 宽/N × 0.85`。
`EntityDrawer` 里每具实体的名字标签就是 `RichTextLabel` ⇒ 对局屏里被写成 ~68 px
（实测名字墨迹 **202×60 px**，原版 **73×47**）。而原版那一层是 `name_label.tscn` 的 `RichTextLabel`、
字号取**主题默认 24**。回放屏"看着对"只是因为它的标签在 `apply_font_scale()` **之后**才
`spawn_entity` —— **顺序碰巧**，不是设计。现在在 `apply_font_scale()` 里显式撤掉那层覆盖，两屏定死。

### 75.3 回放光标的节奏（`client/src/play/function_input.gd`）

* 引擎 `LineEdit.caret_blink_interval`（主题默认 **0.5 s**）是**翻边间隔**：亮 0.5 / 灭 0.5、**整周期 1.0 s**。
* 我方 T21 的写法把它当"半周期"（`_caret_blink < 0.5 × 0.5`、回绕在 0.5）⇒ 周期 **0.5 s**，快一倍。
  本轮改回 1.0 s（`caret_on()` = `_caret_blink < CARET_BLINK_INTERVAL`、回绕在 `2 × interval`）。
* **没有**改成常显：原版真帧**同屏内就有两态**（`replay_play_1` 灭、`_2/_3` 亮，差 270 px = 3×90 的光标矩形）
  ⇒ "`caret_force_displayed = true` ⇒ 常显"这个推论**被实测推翻**（细节与两轮 sha 表见 `docs/06` §76.1）。
  若要常显，`caret_on()` 改成 `return true` 一行；代价是两屏各 +270 px（0.1858 % → 0.1979 %），已实测。

### 75.4 复跑（客户端侧最小集）

```bash
export MAIN=/home/CG/Myprojects/graphwar2-rebuild
export WT=$MAIN/.agent-work/cg/wt-t26
export HOME=$WT/.fakehome
export GODOT=$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT

# ① 新工作树第一次：必须 import（否则我方帧全空白，见 docs/06 §76.8 第 1 条）
$GODOT --headless --path client --import

# ② 回放两屏（我方两轮，看光标稳定度）+ 两侧对拍
python3 tools/frame_capture.py --side ours --flow replay --seed-replays --out $WT/.agent-work/v/rm1 --display-num 156
python3 tools/frame_capture.py --side ours --flow replay --seed-replays --out $WT/.agent-work/v/rm2 --display-num 157
#   判据：6 张帧两轮 sha256 **逐字节相同**（本轮改后成立；改前 replay_end_3 两轮不同）

# ③ 对局两屏（**必须**走私有 netns 包装器：宿主 UDP 42968 被别人泄漏占用时，
#    直接跑会一直拍到 LAN 大厅；理由与包装器内容见 docs/06 §76.7/§76.8）
bash .agent-work/cap_in_netns.sh --side original --flow match --out $WT/.agent-work/v/mo --display-num 196
bash .agent-work/cap_in_netns.sh --side ours     --flow match --out $WT/.agent-work/v/mm --display-num 197
python3 tools/frame_diff.py --orig $WT/.agent-work/v/mo --mine $WT/.agent-work/v/mm \
    --screens match_ready,match_play --out $WT/.agent-work/v/match.tsv \
    --blocks-out $WT/.agent-work/v/match_blocks.tsv --json $WT/.agent-work/v/match.json
```

### 75.5 客户端侧的遗留（与 `docs/06` §76.5 同一张表，这里只列"动哪个函数"）

| 项 | 量 | 动哪里 |
|---|---|---|
| 棋盘格线整体错 1 px / 多一层虚线片段 | 13 006 px | `_fit_canvas()` 的 `Control.scale` 取整（`docs/06` §58.3） |
| 左上 返回/确认 两键的圆角与图标边缘 | 13 413 px | 那两颗键的 stylebox 底板 / 图标尺寸（不在本轮六项） |
| 左右键盘字形 | 15 723 + 21 674 px | 字体栅格化（既知项，`docs/06` §59/§62） |
| `f(x)=` 图标 636 px | 636 | `build()` 的 `_fx_button`：原版是 `FxContainer → AspectRatioContainer(stretch_mode=1) → FxTextureButton`，我方省了 AR 那层。**会挪动已对齐的输入框**，不做 |
| 修正常数标签横向 10 px | ~1 100（两屏） | `OffsetContainer` 的容器几何 / 底栏 HBox 分配。本轮量准（17→10 px）并排除 LEFT 对齐、前导空格两条（见 `docs/06` §76.6） |
| 准备圈箭头 **3 个 vs 原版 2 个** | 环 ROI 内 | `show_ring_arrows` 开关 + `entity_drawer::entity_primitives` 的箭头条数（缺"条数由哪个量决定"的证据） |

## 76. 客户端侧：`EndGamePopUp` **接通** —— 联机收场从"什么都不弹"到 **面板区 0 px 差**（2026-11-26，任务 T27 / `task-24`）

> 判据、三层数字、逐块表、复跑命令在 **`docs/06` §77**；预注册的屏名/事件序列是既有的
> `fixtures/frame_endgame_events.txt`（**一个字节没动**）。本节只写**客户端这边动了哪几行、
> 为什么这么动、还剩什么**。
> 原版 = `.reference/game/{Graphwar.x86_64,Graphwar.pck,libgraphwarrust.so}`（2.0.60，内嵌 Godot 4.7.0）；
> 我方 = `client/` + `libgw2_rebuild.so`（Godot 4.7.2）。地址一律 **vaddr**；证据档按 `AGENTS.md` §0.3 标。

**一句话**：`docs/16` §70 定位的"四处阻断点"里，**第一处的前提是错的** —— 那条分支从来
没执行过（线上原文不是事件名 `EndingGame`）；把它改对之后，"收场 → 结算框"这条路才第一次真的存在，
并且**一次成型**：面板 `(483,235) 956×691` 的区域里两侧 **0 像素差**（改前 98.96 % 不同），
标题 / 头像三层贴图 / 底部文案的**逐色块像素数都对上了**。

### 76.0 一页结论

| # | 改哪 | 改前 | 改后 | 档 |
|---|---|---|---|---|
| ① | `net/session.gd`：**收场事件按线上原文识别** | `match kind:` 里有一条 `"EndingGame"` 分支，而**没有任何报文叫这个名字** ⇒ `phase` 从不变成 `"ended"`、`ended` 信号从不发出 | `GameStateInfo{game_state:"EndingGame"}` → `_end_session()`（置 `ending`/`phase="ended"`、发 `ended`、可重入保护） | **观测**（fixture/回放原文；`docs/06` §77.1） |
| ② | `net/net.gd`：**正常结束后的关连接不算断线** | `_on_session_closed` 无条件 `disconnected.emit` | `_ended` 之后忽略（第二道闸；**第一道闸在 ① 的 `phase="ended"`** —— `session._on_link_closed()` 直接 return） | **观测**（8 s 关连接的复采里 `disconnected` 一次都没出现） |
| ③ | `app/app.gd::_on_net_ended()` | 只 `print` + `online=false` | **先**算胜负写 `last_result` → `open_popup("EndGamePopUp")` → 音效；**不**拆战场、**不**走 `_on_net_disconnected()` | **观测**（真机真帧，`docs/06` §77.3） |
| ④ | `app/app.gd::online_result()`（新） | 没有这条路 | 从 `room["entities"]` 读每队"还有没有活实体" → **调内核** `GwEndGame.winner_byte()` = `turnstate::winner_byte`（`0x478133`–`0x478236`）→ 字节翻队伍号 | **逐位**（四行表）+ **观测**（本局字节 0，与真帧 `YOU WON` / `Team 1 Victory!` 一致） |
| ⑤ | `screens/endgame_pop_up.gd`：文案 + 展示位 | 文案**我方编的**（注释写着"胜利一侧原文未观测"），还带自定强调色；头像用 `skin_<下标>`，脸/帽子按 `-1` 隐藏 | 文案来自内核 `VICTORY_TEXTS`（`.rodata` 6 条，`0x1bf91e` 起）经 `GwEndGame.label_texts()` 选出；**白字**（不覆盖颜色）；头像三层吃**线上外观事件**的路径（`skins/face_paint_2` / `faces/asian` / `hats/asian_hat`） | **观测**（改后 ink bbox、逐色块像素数与原版相同） |
| ⑥ | `screens/endgame_pop_up.gd::build()` | 面板没有 `z_index` | `frame.margin.z_index = 5`（**原版 `.tscn` 就是这个值**） | **观测**（不写这一行：士兵精灵/名字/靶子画在面板**之上**） |
| ⑦ | `screens/play_screen.gd`：`_online_ending` 这个**死变量** | 全文 3 处：声明 / 复位 / 赋值（`"EndingGame"` 分支，同样从不命中）—— **从不被读** | `GameStateInfo{EndingGame}` 置位；读点在 `_on_shot_arrived()` 的联机分支：弹道落地才收尾，不飞就当场停屏（`_running=false`，只挡输入/时钟，不动画面） | **观测**（读代码 + 运行时） |
| ⑧ | `src/_scaffold/endgame_class.rs`（新，`GwEndGame`） | 无 | 只搬两样已复元的东西：`turnstate::winner_byte` 与 `graphwar_play_screen_control::VICTORY_TEXTS`（+ `VictoryBanner::text()`） | 搬运层；**没有第二套判据** |

> ⚠️ ①③ 是**语义改动**，不只是"接线"：① 让 `phase` 真的到 `ended` 状态（原来永远到不了），
> ③ 让 `EndingGame` 第一次有界面动作。改完 `match_ready` / `match_play` 的数字**持平**
> （6.1893 % → 6.1892 % / 6.4608 % → 6.4592 %，`docs/06` §77.3），所以"接线顺带弄坏对局屏"没有发生。

### 76.1 根因更正：线上事件的**名字**不是 `EndingGame`

`docs/16` §70.1 第 1 行写的是「`session.gd:314`（`"EndingGame"` 分支）→ 事件本身**收到了**」。
**这一句是错的**（本轮就地更正，`AGENTS.md` §0.6）。证据（**观测**）：

* `tools/frame_capture.py` 发的是 `fixtures/frame_endgame_events.txt` 的**原样字节**，那一节的末行是
  `{"GameStateInfo":{"game_state":"EndingGame"}}`（另见 `docs/07` §3.3 的 74/74 事件表 ——
  `EndingGame` 是 `GameStateInfo.game_state` 的**取值**，不是事件名）；
* `client/src/net/frame.gd::parse_message()` 把 JSON 的**唯一键**当 `kind` ⇒ `kind == "GameStateInfo"`；
* 所以 `match kind:` 里那条 `"EndingGame"` **一次都没命中**（`session.gd` 与 `play_screen.gd` 各有一条，
  两条都死）。⇒ `ended` 信号从未发出、`phase` 从未变 `"ended"`。
* **正对照**：同一套匹配里 `"GameStateInfo"` 分支是活的（`room["game_state"]` 一直在更新，界面状态行会显示它）。

这一条同时解释了 `docs/06` §68.2.1 那个"拍到断线弹窗"的现象：那时 `phase` 还是 `"started"`，
服务器一关连接就被翻成 `disconnected` —— 是**旧 bug 的下游**，不是管线问题（管线仍然需要
`--collect 120` 才是"同一条件"，见 `docs/06` §77.5，但 8 s 也不会再弹错东西了）。

### 76.2 数据从哪来（三条，逐条标档）

| 展示元素 | 来源 | 档 |
|---|---|---|
| `SelfVictoryLabel` / `TeamVictoryLabel` 的**字面量** | `src/graphwar_play_screen_control.rs::VICTORY_TEXTS`（6 条，`.rodata` `0x1bf91e` 起；`"YOU lOST"` 的 `l` 是小写）、`VictoryBanner::text()` | **观测** |
| 两条文案**选哪一条** | 字节 `0`/`1` + "我在哪队" → `GwEndGame.label_texts()`。**"字节 0 且我在 Team1 ⇒ `YOU WON` + `Team 1 Victory!`"是观测**（本轮真机真帧就是这个组合）；输/平两行是**推断**（字面量都是观测的，缺"哪种结局走哪条"的指令证据，`0x3da130` 里那几处分支的输入未解） | 见左 |
| 胜利者头像三层贴图 | `room["look"][eid]`（`SkinGraphicsInfo`/`FaceGraphicsInfo`/`HatGraphicsInfo` 的**原样字符串**）→ `res://{skins,faces,hats}/<名>.svg`，与对局屏 `play_screen._look_for()` **同一批名字**；缺项按默认 `yellow/regular_eyes/soldier_helmet` 补 | **观测**（改后逐色块像素数 = 原版：黄底 24 455、斗笠 24 437、红带 3 404） |
| **几个格子**（展示位数量） | 现在 = 胜方**每个士兵一个**（本局 Team1 只有玩家 229 / 士兵 230 ⇒ 1 格） | **推断**（本样本"玩家数 1 = 士兵数 1"，分不开两种口径；见 §76.6） |
| 胜负**字节** | `turnstate::winner_byte(t1_alive, t2_alive, turn_limit_set)`（`0x478133`–`0x478236` 四行表，`docs/14` §11.4）；存活口径 = **生命表里的活实体**（士兵与靶子同表，`0x473520` `get_alive_teams`，`docs/14` §11.5） | **逐位** |

### 76.3 `z_index = 5`：唯一的"版式以外"的坑

第一次接通时面板**位置对、文案对，但士兵精灵、名字标签、靶子的蓝环都画在面板之上**。
根因不是 z 值猜错，而是**原版 `.tscn` 里就有这一行**：

```
[node name="MarginContainer" type="MarginContainer" parent="."]
z_index = 5                      ← recovered-src/endgame_pop_up.tscn:28
```

播放屏的实体层是自己写的 `Z_ENTITY = 3`（`play_screen.gd`），特效 `Z_FX = 4` ⇒ 结算面板的
内容必须在 **5** 才不会被子层盖住。`GwUI.frame()` 回来的 `MarginContainer` 上写这一行即可
（`endgame_pop_up.gd::build()`）。⇒ 教训：**别把 `.tscn` 里的 `z_index` 当无关属性删掉**。

### 76.4 关连接的两道闸（两侧各验一次，见 `docs/06` §77.5）

```text
服务器发 GameStateInfo{EndingGame} ──→ session._end_session()：phase = "ended"
                                                   │
对端关 socket ──→ session._on_link_closed()：「phase == "ended" ⇒ return」（**闸 1，观测到生效**）
                                                   │
                          （闸 2，防御性）net._on_session_closed()：`_ended` ⇒ 只打日志，不发 disconnected
```

实测（`--match-collect 8`：服务端在收场后 8 s 关连接，截图在 14 s）：我方 `game.log` 里
`[gw2/net] match ended (EndingGame)` 之后**没有任何** `disconnected`，三帧都是填满的结算弹窗；
原版同一条件下也是结算弹窗（面板区同为 `#1A3B2D` 86.88 %）。⇒ **不弹 `DisconnectedPopUp`**。

### 76.5 客户端侧的遗留（与 `docs/06` §77.7 同一张表，这里只列"动哪个函数"）

| # | 项 | 动哪里 | 缺什么 |
|---|---|---|---|
| 1 | `EndGamePopUp` 的**控制器仍在 Rust 里没搬**：原版 `0x3da130` 是 Rust 函数，我方是 `.gd` 摆节点 + `GwEndGame` 选文案 | 要搬进 `src/_scaffold/*_class.rs` 或按原模块名落 `graphwar_play_screen_control` | `0x3da130` 里"哪个分支写哪条串"的指令证据（现在只有字面量池 + 一帧观测） |
| 2 | 展示位数量口径（玩家 vs 士兵）、多胜利者/跨队平局/十格全满都没真值 | `app._victory_winners()` | 换一份"我方输"/"平局"/"多人胜"的真回放收场尾部，管线不用改 |
| 3 | 结算框弹出的**时机**（收场那一刻 vs 弹道落地之后）没量 | `app._on_net_ended()` 立刻开；`play_screen` 那边只是停屏 | 单点采样（14 s 后），两个时刻的画面已经一样 ⇒ 分不出 |
| 4 | `GwNetSession.my_player_id` 在真服务端上是 `-1`（`docs/33` §4 我们自己的服务端没实现 `NewPlayerRequest` 的回包）⇒ "我在哪队"要降级 | `app._online_human_team()` | 真服务端（或补服务端那条回包） |
| 5 | 结算音效（`SFX_WIN`/`SFX_LOSE`）是**我方选择**，不是观测 | `app._on_net_ended()` | 原版这一屏的音效没有证据 |

### 76.6 我写错了 / 规格前提被证伪

1. **`docs/16` §70.1 第 1 行错**（已在 §76.1 就地更正）：`"EndingGame"` 分支**从未执行**。
   连带：`docs/16` §70.5 第 4 条"`_online_ending` 是死变量"成立，但它**不是唯一**的死链条 ——
   上游那条按事件名的匹配也是死的。
2. **规格书 §3 第 1 条建议"胜方由客户端按自己的生命表算"** —— 落地时**没有**另算一张表，
   而是把"每队还有没有活实体"这两个布尔交给内核 `turnstate::winner_byte`（规格书同一条后半句
   也是这个意思）。`turn_limit_set` 那一格真值是"**设过**回合上限"，我方只有"两边都还活着"这个
   等价替代（可达输入上等价，`docs/14` §11.4 的注）⇒ **这一格是推断**。
3. **上一轮"我方编文案"的理由不成立**：`endgame_pop_up.gd` 原来的注释写"胜利一侧的原文未观测，
   所以用占位"——可 `"YOU WON"` 一直躺在 `VICTORY_TEXTS` 里（`.rodata` 观测）。本轮换掉。

## 77. 客户端侧：对局屏**底图**收口 —— 一条"底栏高度"根因修掉键盘/棋盘/四个角，`match_ready` **6.19 % → 0.122 %**（2026-11-26，任务 T29 / `task-26`）

> 判据、三层数字、逐 ROI、复跑命令在 **`docs/06` §79**。本节只写**客户端这边动了哪几行、
> 为什么这么动、还剩什么**。
> 原版 = `.reference/game/{Graphwar.x86_64,Graphwar.pck,libgraphwarrust.so}`（2.0.60，内嵌 Godot 4.7.0）；
> 我方 = `client/` + `libgw2_rebuild.so`（Godot **4.7.2**）。证据档按 `AGENTS.md` §0.3 标。

**一句话**：`docs/16` §76.5 那张"遗留表"里排前四的项（键盘字形 / 棋盘 1 px / 左上两键 / `f(x)` 行）
**都不是各自独立的外观问题**：其中三项是**同一个版式根因**（底栏最小高 96 vs 98）的四个下游，
第四项（左上两键）是**原版脚本里躺着一条 disabled 规则**我方没接。

### 77.0 一页结论（动哪一行 → 改什么 → 归零了哪些像素）

| # | 文件 :: 位置 | 改前 | 改后 | 归零的项 |
|---|---|---|---|---|
| ① | `client/src/play/function_input.gd::_line_edit_style()` | 可编辑态 `StyleBoxFlat` **没有** `content_margin` ⇒ 取边框宽 3 ⇒ 最小高 90+6 = **96** | `set_content_margin_all(4)` ⇒ **98** | 棋盘 77 871 → 2 596、右键盘 21 674 → 0、精灵/靶子跟着 1 px、修正文本竖向 |
| ② | `client/src/screens/play_screen.gd::_set_replay_layout()` | 左列回放块是个**可见但 0 高**的 `LeftReplaysBox`(VBox) ⇒ `LeftControls` 有 5 个可见 child / 4 条 separation（右列只有 3 条）⇒ 左键盘比右键盘**高 2 px** | 对局屏 `_left_replay_box.visible = false`（原版 `.tscn` 里那个 `LeftReplaysButtonsGrid` 就是对局屏 `visible=false`，是**直接** child ⇒ 不贡献 separation） | 左键盘 15 722 → 0 |
| ③ | `play_screen.gd::_update_view_geometry()` | 没有给 `ShowExtraButtons` 设 `disabled` | `_show_extra_button.disabled = show`（`show` = 原版脚本里**同一个谓词** `extra_y >= 左上键行高`） | 左上两键 13 413 → 0 |
| ④ | `play_screen.gd::_fill_grid()` | 纯图标键用默认 `icon_alignment`（LEFT）⇒ 三颗图标分别偏左 7.5 / 4 / 11 px | `icon_alignment = CENTER` | 右键盘图标那三颗 |
| ⑤ | `client/src/ui/theme_factory.gd::build()` | `Button/font_disabled_color = COL_TEXT_DIM (199,199,199)`（**我方自选**） | 引擎默认 `(0.875,0.875,0.875,0.5)` ⇒ 叠在 `#383838` 上 = **(140,140,140)** | `y` 键（disabled 文本）821 px |
| ⑥ | `play_screen.gd::_offset_display()`（新）+ `OffsetLabel` | 格式 `"- 9.890"`（丢了前导空格）+ `Label` CENTER ⇒ 墨迹 `x1773..1893` | 格式 `" - 9.890"`（= 内核 `graphwar_shot_calculator::correction_text` 的格式）+ `Label` **LEFT**（= 原版 `.tscn` 的默认值） ⇒ 墨迹 `x1764..1883` | 修正文本 1 901 → 0（**逐像素相同**） |
| ⑦ | `play_screen.gd::build()` 的 `FxContainer` | 省了原版那层 `AspectRatioContainer`，按钮直接放（96×96） | 按 `recovered-src/play_screen.tscn:751-773` 补齐：`FxContainer → AspectRatioContainer(stretch_mode=1) → FxTextureButton(text="         " 九个空格)` | `f(x)=` 图标 658 → 22（墨迹 705 px **逐像素相同**） |

### 77.1 ① 是**本轮唯一真正的根因**，其余都是它的下游（或独立的一条规则）

`function_input.gd::_line_edit_style()` 里那个 `content_margin` **改前根本没写**，于是走
`StyleBoxFlat` 的默认（= 边框宽 3）。三条**观测**说原版是 4：

1. 对局屏输入框外框在真帧上是 `y1062..1159` = **98** 行；`docs/archive/125` §4 的 GEOM 表
   （从**原版**运行日志里读的）独立给出「底栏 y / 高 = **1062 / 98**」「`f(x)=` 图标 = **96×98**」；
2. 字体在 64 号下 `get_height(64) = 90` ⇒ 98 = 90 + 2×**4**；
3. 原版**回放屏**光标是 `y1066..1155` = **90** 行（`docs/06` §76.1 的 bbox）⇒ 内容矩形上下各让 4
   （`1062+4 = 1066`、`1159−4 = 1155`）—— 与 ② 同一个 4，**两屏同一条规则**。

**为什么 `.tres` 里查不到这条**：`recovered-src/graphwar_theme.tres` 的 `LineEdit/styles/normal`
（`StyleBoxFlat_bw5kj`）只有 `border_width_* = 3`、**没有** `content_margin` 字段 ⇒ 按 Godot 规则
就是 3。原版是 4 ⇒ 这条**不是 Godot 默认算出来的**。旁证：`libgraphwarrust.so` 的字符串池里有
`get_minimum_size`（`strings .reference/game/libgraphwarrust.so | grep minimum_size` 命中），
即某个 Rust 类**绑定了**这个虚函数；`GraphwarFunctionInput` 是 `LineEdit` 的 Rust 子类
（`docs/16` §2） ⇒ "它覆盖了最小尺寸"是**推断**（缺"哪个类绑定"的指令证据），
但"98 / 内容矩形各让 4"是**真帧两条独立读数**，这才是改的依据。

**一条改动的收益要按下游算**（这条值得记住）：底栏 96→98 一处，直接让
`PlayMainHBox` 1060→1058、`PlaneContainer` 960→958、`PlaneCanvas.y` 196.30→195.30、
左右列 VBox 各少 2 px 余量 ⇒ **棋盘整块 1 px、两个键盘各 1 px、底栏三项全部对齐**。

### 77.2 ③ 的规则是**原版脚本写着的**，不是我们挑的

`recovered-src/ShowExtraButtons.gd`（38 行，`ButtonGrid.gd` 那一批原版 `.gd` 之一）：

```gdscript
func _on_size_changed():
    var target_size = left_top_button_container.size.y
    var minimum_y   = plane_container.size.x / 1.66667
    var extra_y     = plane_container.size.y - minimum_y
    if extra_y >= target_size:
        self.disabled = true
```

我方 `_update_view_geometry()` 本来就有 `show = extra_y >= toolbar_h`（决定附加按钮区显不显示），
**同一个谓词** ⇒ 一行接上。**教训与 §76.3 的 `z_index = 5` 同型：先抄 `.tscn` / 原版 `.gd`，再谈推断。**

### 77.3 ⑥ 的"前导空格"也有出处：内核自己的格式函数

`src/graphwar_shot_calculator.rs::correction_text()`（原版那段行为的复原）返回
`format!(" - {:.3}", c)` —— **串首一个空格**；同一个函数喂 `corrected_text()` 才拼得出
`x+2sin(20x) - 3.694`。我方 `GwCore.format_offset()` 是 scaffold 侧的**数值**格式（不带那个空格）⇒ 显示前由
`PlayScreen._offset_display()` 补上；`Label` 也要回到原版 `.tscn` 的默认 LEFT。
`docs/16` §75.5 那条"修正常数标签横向 10 px、机制未知"就在这里收口：**不是容器几何**，
是"格式串少一个空格 + `Label` 对齐方式与原版不同"。四个候选算下来只有
"LEFT + 空格 = 1764.0" 与真帧（1764）相符（表在 `docs/06` §79.4）。

### 77.4 客户端侧的遗留（与 `docs/06` §79.7 同一张表，这里只列"动哪个函数"）

| # | 项 | 动哪里 | 缺什么 |
|---|---|---|---|
| 1 | 名字标签的字号 / 描边 | `src/_scaffold/entity_drawer_class.rs::new_name_label()`（`outline_size` 现在写死 4，注释里已标**推断**） | 墨迹 `73×47` vs `70×47`、纯色 px 585 vs 320：**字号**与**描边宽**两个自由度只有一个方程 ⇒ 缺第二条独立读数 |
| 2 | 准备圈箭头的角度/半径 | `entity_drawer_class.rs` 的 `arrow_primitives` / `ring_primitives` | 条数已对（3）；角度要让 `0x4b9a70` 的立即数解出来 |
| 3 | `match_play` 的弹道相位 | 不在客户端：要发 `TickRequest` | 服务端 tick 轴（`docs/06` §60.8 第 2 条） |
| 4 | 靶心 181 px | `entity_drawer_class.rs` 的靶子贴图缩放 | `max|Δ|=2`，收益 < 0.007 % ⇒ **判断不做** |

### 77.5 我写错了（客户端侧两条）

1. **`docs/16` §76.5 第 3 条"左右键盘字形 = 字体栅格化"错** ⇒ 不搬去 §77 而是就地更正：
   这是**整块 1 px 垂直位移**（18/18 键墨迹质量相同、平移后 ROI=0，`docs/06` §79.1）。
   连带"要动字体管线"这个结论也撤掉 —— 本轮**一个字体文件/字号都没碰**。
2. **`docs/16` §76.5 第 2 条把左上两键记成"圆角/图标抗锯齿"** 也错：第一颗 0 px，
   13 413 px 全在第二颗的 **disabled 态**上（`ShowExtraButtons.gd` 那条规则）。

## 78. 客户端侧：主场景根换成**原版 `GraphwarRootNode` 类**（`/root/GraphwarRootNode` 这条路终于成立）+ 平台桥 5 份原版 `.gd` 挂上去（2026-11-26，任务 T33 / `task-30`）

> 数值/门槛/复跑命令在 `docs/06` §83；本节只讲**客户端结构**：挂载点、时序、以及"我方树 vs 原版 `main.tscn`"的差异清单。

### 78.1 为什么先动根节点：5 份 `.gd` 的 `_ready` 第一行就是绝对路径

原版包里那 5 份平台桥脚本（`IAP_holder.gd` / `android_iap.gd` / `IAP_IOS.gd` /
`IOS_album_holder.gd` / `Android_mediastore_holder.gd`）的 `_ready` 第一行一律是：

```gdscript
root = get_node("/root/GraphwarRootNode")
```

而 `recovered-src/main.tscn` 的根节点是 `[node name="GraphwarRootNode" type="GraphwarRootNode"]`。
我方客户端此前的主场景根是 `Main`(Control, `src/main.gd`) ⇒ 这条路径**不存在** ⇒ 5 份都挂不上。

**改法（本轮）**：`client/scenes/main.tscn` 的根节点改成**原版那个类**（GDExtension 类
`GraphwarRootNode`，`src/_scaffold/graphwar_root_node_class.rs`），我们自己的 `main.gd` 降为它下面的
`Main` 子节点。树的形状因此变成：

```text
/root
└── GraphwarRootNode                      ← **原版类**（`src/_scaffold/graphwar_root_node_class.rs`）
    ├── Main (Control, src/main.gd)       ← ⚠️ **不是原版的东西**：我们自己的控制器壳
    │   └── VBoxContainer/ScreensControl  ← 15 个屏（原版是 GraphwarRootNode/VBoxContainer/ScreensControl）
    ├── IAP_holder (Control, visible=false)        ← 原版字节 IAP_holder.gd
    │   ├── IAP_Android (Node)                     ← 原版字节 android_iap.gd
    │   └── IAP_IOS (Node)                         ← 原版字节 IAP_IOS.gd
    ├── IOS_album_holder (Control, visible=false)  ← 原版字节
    ├── Android_mediastore_holder (Control, …)     ← 原版字节
    └── (运行时) ScreensControl / IAP_holder / Ad_holder / GraphwarModuleContainer ← 那个类自己的 `_ready` 建的骨架
```

* 5 个平台桥节点的**四个 offset / `visible=false` / `layout_mode` / `anchors_preset`** 全部照抄
  `recovered-src/main.tscn`（`IAP_holder` 是 `offset_top=64 / offset_right=40 / offset_bottom=104`，
  另两个是 `0/0/40/40`）；
* `Ad_holder` 节点**没抄**：它的脚本 `Ad_holder.gd` 依赖 7 个 AdMob 原生类型，包内零个原生二进制
  ⇒ 连解析都过不去（登记 `impossible`）；
* 那个类自己的 `_ready` 还会在根下建 `ScreensControl` / `IAP_holder` / `Ad_holder` /
  `GraphwarModuleContainer`（它的骨架，全部 `visible=false` 或空 `Node`）⇒ 与我方 3 个同名 holder
  **重名**，引擎把**后加的那个**改名（`IAP_holder2` 之类）。无害，但下一轮要做"控制器迁回 Rust"时
  必须把这两套合成一套（现在两套同时存在是**已知的过渡态**）。

### 78.2 `GraphwarRootNode.log(String)`：方法名有指令级证据，方法体只有推断

5 份 `.gd` 在桌面上真正执行到的**只有** `root.log("…")` 这一行（`Engine.has_singleton(...)` 全是假）。
所以必须先有这个方法。本轮的实现与证据档：

| 项 | 档 | 证据 |
|---|---|---|
| 方法存在 + **1 个参数** | **观测** | 类注册块 `0x3b7328`：`lea 0x1bdb95("log"), len=3` 与 `lea 0x19e490("GraphwarRootNode"), len=0x10` 同块，随后 `classdb_register_extension_class_method` 收到 ptrcall `0x3b6010` / call_func `0x3b6340`、flags 槽 `0x9524f0`；`mov $1,%r8d` + `push $1` ⇒ 1 个参数。另两处同形块 `0x3b604a` / `0x3b6387` |
| 调用点形状 `log(String)` | **观测** | 原版 `.gd` 字节：5 份文件共 20 处 `root.log("…")`，实参全是字符串字面量或 `JSON.stringify(...)` |
| 落点 = `graphwar_logger::GraphwarLogger::log` | **推断** | `GraphwarLogger` 的 `Rc<RefCell<_>>` 在 `<GraphwarRootNode as INode>::init` 里建；arm64 `0x45bc5c` 的数据面是 `RawVec<OsString>::grow_one`（一行进 `Vec`）。**缺**：x86 侧没把 body 与它对上（我拿到的是注册回调，不是 body 归属） |
| 出口 | **未知** | 原版是 `tiny_http` 端点（arm64 `0x45bce0` `new` 里 2 次 `Server::new`），HTTP 报文格式未读出 |

实现因此**只做数据面**：`log()` 把一行塞进 class 内的 `GraphwarLogger`，`log_count()` / `log_take()`
是两个观测点；**不打印、不开端口**（不猜）。探针实测 `IAP_IOS` 桌面分支那一行真的进来了：
`log_take() == ["InAppStore: No app store plugin."]`。

### 78.3 `GwViews.attach()` 的规矩在"已经进树的父节点"下要四步化

`GwScreen._ready()` 里跑 `build()` ⇒ **build 期间屏已经在树里**，所以任何
`GwUI.hbox(name, sep, parent)` 建出来的节点**立刻进树**；此后 `set_script()` 不会补发 `_ready`
（`client/src/ui/gw_views.gd` 的注释），原版脚本就静默不跑。

本轮 `play_screen` 的两个键盘网格正好踩这条：`_make_grid()` 以前是
`GwUI.margin(..., parent)` + `holder.add_child(grid)` ⇒ grid 建好就在树里，只能挂不上。
改法 = **四步化**：`_make_grid(name)` 只造一个**不挂父**的 holder（内含 grid）→ 调用方 `_fill_grid()`
填 18 个键 → `GwViews.attach(grid, "ButtonGrid.gd")` → 最后 `add_child(holder)`。
**顺序即几何**：`left.add_child(_left_grid_holder)` 必须落在 `left_top_pad` 与 `left_replay_box`
之间，否则键盘在列里换位置（§78.2 那条 96→98 的历史坑就是"位置差 1 px"）。

### 78.4 `replay_lobby`：原版 `GameNameContainer.gd` 接管关卡名，删掉我方 29 行

`replay_entry` 那一行的 `MarginContainer(GameNameContainer)` 在原版挂 `GameNameContainer.gd`
（`子节点 min.x = 屏宽×0.24`、`字号 = 屏宽/40`）。我方原来是 `_scale_game_label()`：同式**外加**
`maxi(10, …)` 下限（原版 105 份脚本里 `maxi`/`max(` 出现 0 次）+ 自己接 `root.size_changed` 重算。
本轮改成 `game_m.add_child(game_label)` → `GwViews.attach(game_m, "GameNameContainer.gd")` →
`row.add_child(game_m)`，并**整份删除** `_scale_game_label()` / `_rescale()` / 两个常量 / `_game_labels` 数组
（`replay_lobby.gd` **304 → 275 行**）。像素判据：`replay_lobby` 跨侧 **0.000 % / max|Δ|=0**。

### 78.5 现在**明确不是**原版的那几处（下一轮的入口）

| 位置 | 现在是谁的代码 | 差什么 |
|---|---|---|
| `/root/GraphwarRootNode/Main` + `VBoxContainer/ScreensControl` | 我们的（`src/main.gd`） | 原版是 `GraphwarRootNode/VBoxContainer/ScreensControl` 直接挂屏 ⇒ main.gd 要迁进 Rust 那个类 |
| `play_screen` 顶栏 4 个开关 + `ShowExtraButtons` 的 min/字号 | 我们的（`apply_font_scale()`） | 原版 `ExtraOptionsHBox.gd` / `ShowExtraButtons.gd`；前者 attach 会崩（`docs/06` §83.4），后者缺资产+类 |
| `play_screen` `ExtraOptionsVBox`/`ExtraOptionPad` 的显隐与 `min.y` | 我们的（`_update_view_geometry()`） | 同上 |
| `play_screen` 回放三键那两块（`*ReplaysButtonsGrid`） | 我们的 BoxContainer | 原版是 `GridContainer`（左 3 列 / 右 1 列）+ `HBoxContainer.gd` ⇒ `ButtonGrid.gd` 只挂了 2/4 |
| `replay_lobby` 时间列 / 模式图标 / 播放键 | 我们的 | 只剩关卡名是真原版 |
| 整个对局屏控制器 + `endgame_pop_up` | 我们的（`client/src/screens/*.gd` 合计 3 727 + 236 行） | 原版在 Rust（`graphwar_play_screen_control`）；`FN_SHOW_VICTORY(0x3da130)` 还没接节点层 |

### 78.6 我写错了 / 前提被证伪

1. **`docs/06` §62.6 第 3 条「play_screen 那 6 份只差一行 attach」是错的**（本轮实测 attach 即崩，
   根因与正确路径见 `docs/06` §83.4）。"节点名都在"是对的，"只差一行 attach"不是。
2. **`docs/06` §62.4 把 `GameSetupPlayerEntry` 之后的下一个"最容易做"判成 play_screen 那 6 份，顺序也该反过来**：
   真正"只差挂"的是 `GameNameContainer`（1 行 attach + 删 29 行）和 `ButtonGrid`（四步化后挂 2/4），
   它们都**不需要**动版式。play_screen 那几份要动的是**容器形状**，代价高一档。
3. **`log()` 的方法体我只有推断**（见 §78.2 那张表）。如果下一轮能定位 x86 侧 body，请把它换掉 ——
   现在的实现只保证"原版脚本调用它不会报错 + 有可观测缓冲"。

## 79. 客户端侧：对局屏的**流程状态机**搬进 Rust —— 8 个 `GameState` 第一次有了宿主，命中表与胜负入参收口（2026-11-26，任务 T31 / `task-28`）

> **编号说明**（照 §67.1 的先例如实记）：规格指定本节用 **78**（本分支上 `## NN.` 从 77 接续，
> `check_doc_refs.py` 的连续性检查过）。但 `master` 上 **§78 已被任务 T33（原版 `GraphwarRootNode`
> 类）占用** —— 本分支的 base 是 `8dddfc4`，`master` 已前进 29 个 commit。⇒ **若 T33 先合，
> 本节顺延为第 79 节**，正文里的自引用一并改。

> 验收数字、证据表与逐条指令地址在 **`docs/06` §81**（那节是验收，本节是**怎么接的**）。
> 台账：`fixtures/controller_migration_ledger.tsv`（38 行）。规格：`.agent-work/specs/T31-controller-rust.md`。

**一句话**：`AGENTS.md` §0.4 的正方向是「控制器迁回 Rust」。§52/§53 已经把**弹道生命周期 /
回合轮转 / 胜负判据**搬走了，但四块流程里最核心的一块**从来没存在过**：原版的
**对局状态机**（8 个 `GameState` = `[self+0x120]` 一个字节）在 `play_screen.gd` 里一行都没有，
本屏只有一列 `_shot_in_flight` 布尔当它的投影。本轮把状态机补进 Rust（`GwTurnState`），
并把另外两处「同一条规则的第二次实现」按原版地址收口（命中表、两队存活/在场）。

### 79.1 边界（搬什么 / 留什么）

| 进 Rust（本轮） | 留 GDScript（本轮没动） |
|---|---|
| **对局状态机本体**：状态变量 + 8 变体迁移表（`turnstate::next_state`） | 状态**怎么用**：换状态时该摆哪个节点、写哪行文案 |
| **`fire()` 的前置**：`Fire` 只从 `WaitingForFunctions` 出发（`can_fire()`） | 其余 4 条输入护栏（回放 / 阵亡 / 轮到 AI / 空函数，台账 L04–L07） |
| **命中表**：谁被打中、第几点打中、停在哪（`settle::resolve_points_owned` + `Hit{index}`） | 命中之后摆哪个特效、播哪个音（`_apply_shot_events` 的 `match kind`） |
| **胜负入参**：从实体表数"两队各有没有活实体"（`get_alive_teams` 形状，`0x473520`） | 胜负文案、结算框怎么弹（`app.report_match_result`） |
| **AI 闸门的 `can_fire` 入参**（改成读状态机） | AI 何时动手（**我方自定**，`aigend` 时序无观测） |

### 79.2 落点（文件 / 函数）

| # | 位置 | 对应原版 | 档位 |
|---|---|---|---|
| 1 | `src/turnstate.rs`（**未改**，被复用）`GameState` / `next_state` / `GameState::index` | 状态字节 `[+0x120]`：变体名表 `.data.rel.ro 0x9586d0`–`0x958740`；`set_state` `0x4780cc`；收场写 6 `0x475bac`；`handle_tick` 判 `cmp BYTE [self+0x120],2` `0x470989` | 变体/判别值 **逐位**；迁移序列 **观测**（真报文 `GameStateInfo`） |
| 2 | `src/_scaffold/play_flow_class.rs` 新增 `GwTurnState`（`state` / `state_byte` / `apply` / `can_fire` / `is_setup` / `is_ending` / `reset` / `snapshot`） | **原版没有这个类**（外壳） | **我方外壳**（逻辑本体在 `turnstate`） |
| 3 | 同文件 `GwShotFlow::judge()`（新增方法） | `graphwar_shot_calculator::settle::resolve_points_owned`；射手按 id 排除 = `0x3c4452` / `0x3c3e81` | **逐位** |
| 4 | 同文件 `GwLevelRules::evaluate_soldiers()`（新增方法） | `0x473520 get_alive_teams`（枚举生命表 → `0x454950` 判活 → `0x3c2120` 查队伍，**只数有没有**） | **逐位** |
| 5 | `client/src/screens/play_screen.gd`（只发事件、问状态、递数据） | —— | —— |
| 6 | `client/tools/play_flow_check.gd` **207 → 233 条**（新增第 18 组 21 条 + 群 1.1 三条 + 群 4 两条回流检查） | —— | **验收工具** |

### 79.3 播放屏怎么接（8 处事件 + 3 处询问）

```text
begin_match() 末尾                 _match_state.apply("game_started")   Setup → WaitingForFunctions
fire() 闸门                        if not _match_state.can_fire(): 早退   （原：if _shot_in_flight）
_commit_shot() 判命中前/后         apply("fire") / apply("results_computed")
_begin_shot() 末尾 / _resolve_shots()  apply("activate")               → ExecutingResults
_check_match_over() 判出胜负       apply("game_ended")                  → EndingGame
_on_shot_arrived() 收尾 / 整批结算  apply("turn_ended")                 → WaitingForFunctions
_reset_shot_state() / end_match()  _match_state.reset()                → Setup（无条件）
apply_external_shot(animate)      apply("fire") + apply("results_computed")
_tick_bot_turn() / bot_take_turn() can_fire := _match_state.can_fire()
level_state()["game_state"]        _match_state.snapshot()             只读诊断
```

**为什么 `turn_ended` 在"到达/整批结算之后"**：原版 `ExecutingResults` 持续到弹道执行完；
压平模式（`automation=true`）在开火那一刻就把回合结算掉了，若在那里发 `TurnEnded`，
状态会提前回 `WaitingForFunctions` 而画面还在飞 —— 而且 `selftest` 第 ④ 组
「发射期间的第二发必须被拒」会立刻红（那组是拿 `_shot_in_flight` 钉的）。
⇒ 本轮 717 条断言**一条没改**、全绿，是这条时序没被改坏的判据（`docs/06` §81.3）。

### 79.4 接口变化（GDScript 侧要改的四处）

1. **新增类 `GwTurnState`**：`apply(event)` 收 7 个事件名（`game_started` / `fire` /
   `results_computed` / `activate` / `turn_ended` / `game_ended` / `reset`），返回**新状态名**；
   空串 = 该事件在当下无意义（原版 `next_state` 的 `None`，`set_state` 不会被调）。
2. **`GwLevelRules.evaluate_soldiers(soldiers, targets_total, targets_alive, turns_used)`**
   取代 `evaluate({alive_by_team, teams_present, …})` 成为播放屏的入口。
   `evaluate()` **保留**（真相表测试与其它调用方在用），两条入口共用同一份整形
   （`evaluate_state()`），有断言钉"同一局面两条入口同结论"。
3. **`GwShotFlow.judge(shots, soldiers, target_rows, obstacles, soldier_radius)`**：
   `shots` 是 `[{points, shooter}]`（`shooter` = **士兵下标**，-1 = 不排除），
   `soldiers` 传 `_soldiers` 原表（含 `alive`，死者由 Rust 排掉）。
   **注意**：扩展方法收的是**无类型** `Array`，而 `_soldiers` 是 `Array[Dictionary]`
   ⇒ 必须走 `_soldier_rows()` 铺一份无类型副本（godot-rust 0.5.5 `array.rs:1225` 的
   `copied array should have same type`，本轮真踩过）。
4. **`_alive_by_team()` / `_teams_present()` 删除**：换成 `_soldier_rows()`（3 行）。

### 79.5 我写错了 / 踩到的坑

1. **`Array[Dictionary]` 塞不进无类型 `VarArray` 形参**：`GwShotFlow::judge()` 第一次跑
   `selftest` 直接 panic（`copied array should have same type as original array`），
   连带把 `_alive_by_team()` 那次调用也带崩（GDScript 回溯看起来像"翻字典崩了"）。
   ⇒ 加了 `_soldier_rows()` 并在文件头记下这条。
2. **`play_flow_check.gd` 的 `FLOW_CALLS` 里有 `_rules.evaluate(`**：第 3 段把它换成
   `evaluate_soldiers(` 之后那一条立刻红。改成新入口 + 把 `func _alive_by_team` /
   `func _teams_present` 加进 `GONE_PATTERNS`（回流检查），而不是把断言删掉。
3. **`cargo test --offline` 与 `--features gdext-bindings` 编的不是同一批代码**：
   `play_flow_class.rs` 在 `#[cfg(feature = "gdext-bindings")]` 下（`_scaffold/mod.rs:105`），
   所以我在里面加的单测**只在 gdext 那档跑**（1887 → 1888），默认档仍是 1772。

### 79.6 复现

```bash
export MAIN=/home/CG/Myprojects/graphwar2-rebuild
export WT=$MAIN/.agent-work/cg/wt-t31
export CARGO_HOME=$MAIN/.reference/cargo-home
export CARGO_TARGET_DIR=$WT/.cargo-target      # ⚠️ 单独一行
export HOME=$WT/.fakehome
export GODOT=$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64
cd $WT

cargo build --offline --features gdext-bindings        # ← 必须**最后**跑这一档
cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/
"$GODOT" --headless --path client --import
"$GODOT" --headless --path client --script res://tools/play_flow_check.gd   # PLAY_FLOW 233 passed
"$GODOT" --headless --path client -- --selftest                             # 717 / 0 / 1skip
```

### 79.7 遗留

同 `docs/06` §81.6：`_apply_target_reset`（**推断**，无真值）、`fire()` 另外 4 条早退（**未知**）、
同时回合公告表（**推断**）、联机全套（服务端权威，本轮不做 —— **代价是 `fire()` 的联机分支
仍读 `_shot_in_flight`，那一支仍是"两套"**）、`_human_team()`（**未知**）。
## 80. 客户端侧：**原版 `.tscn` 回来了两份** —— 节点树从"代码手抄"改成"原版场景"，`res://` 扁平别名层怎么铺，以及为什么剩下 13 屏装不上（2026-11-26，任务 T41 / `task-38`）

> 数值/门槛/复跑命令在 `docs/06` §91；本节只讲**客户端结构**：挂载点、时序、别名层、以及"我方树 vs 原版 `.tscn`"的差异清单。

### 80.1 为什么装原版 `.tscn` 需要先补一层 `res://` 扁平别名

原版工程把场景/脚本/主题/图标**全放在 `res://` 根**：`[ext_resource type="Script" path="res://MarginContainer.gd"]`、
`path="res://return.svg"`、`res://button_font.tres`。我们的东西住在 `res://src/views/`、`res://assets/`。
`.tscn` 又要**逐字节**不改 ⇒ 只能让那些扁平路径**解析得到**。所以 `client/` 根多了一层别名（**全是接线，不是原版内容**）：

```text
client/                          # = res://
├── <Name>.gd                    # 符号链接 → src/views/<Name>.gd（原版字节）
├── <name>.svg.import            # [remap] path="res://assets/<name>.ctex"      ← 图标
├── <font>.ttf.import            # [remap] path="res://assets/<font>.fontdata"  ← 字体
├── button_font.tres.remap       # [remap] path="res://assets/button_font.res"  ← 包里那份 2.8 MB 真 FontFile
├── <theme>.tres.remap           # [remap] path="res://scenes/aliases/<theme>.tres"
└── scenes/aliases/<theme>.tres  # 8 份 status=完整 的主题，原版字节副本
```

这不是我们发明的机制：**导出包自己就这么干** —— `rsc/graphwar_theme.tres.remap` 里是
`path="res://.godot/exported/…-graphwar_theme.res"`，`rsc/return.svg.import` 里是 `path="…-return.ctex"`。
我们只是把 target 换成仓库里真实存在的 `assets/` 产物（`client/assets/MANIFEST.tsv` 逐条登记 sha256）。

### 80.2 原版 `.tscn` 的根节点**没有 script** ⇒ 脚本必须在**进树之前**挂

原版的界面控制器在 Rust 里（`AGENTS.md` §0.4），所以 `recovered-src/*.tscn` 的根节点块里 `script =` 出现 **0 次**
（`play_screen.tscn` 的 16 处 `script =` 全在**子节点**上）。我们那 12 行存根是把 `script` 写死在根上的 ——
换成原版 `.tscn` 后这层就没了。改法（`client/src/main.gd::_instantiate_screens`）：

```gdscript
if node.get_script() == null:                       # 原版场景：根节点无 script
    node.set_script(load("res://src/screens/%s.gd" % file))
node.name = screen_name
screens_control.add_child(node)                     # ⚠️ 必须在 add_child 之前，`_ready` 不会补发
```

还没换上的那 13 屏存根自带 `script` ⇒ 这段是空操作，**同一份代码兼容两种场景**。

### 80.3 两项已验收的替换（`cmp` 逐字节）

| 屏 | 原版 `.tscn` | 之前 | 之后 | 删掉的代码 |
|---|---|---|---|---|
| `ChatPopUp` | `chat_pop_up.tscn` 214 行 / **7 节点** / 9 ext | 12 行存根 + `build()` 手抄 7 个节点 | 原版字节；`build()` 只剩 `get_node` 两句 + `text_submitted` 接线 | `chat_pop_up.gd` **138 → 75**（`build()` 62 行 + `_invisible_theme()` 15 行整段删） |
| `ReplayLobby` | `replay_lobby.tscn` 92 行 / **13 节点** / 8 ext | 12 行存根 + `build()` 手抄 13 个节点 | 原版字节；`build()` 只剩取 `ReplaysContainer` | `replay_lobby.gd` **275 → 262**（`GwUI.frame`/`build_header`/`scroll`/`ad_bar` 24 行骨架删） |

两处**节点名/路径一个字都没改**（改的是我方 `get_node` 的查找路径）。`chat_pop_up.tscn` 里那个
`ChatContainer` 的脚本是**场景内联子资源**（`[sub_resource type="GDScript"]`），装了以后
我方原来手写的"宽/50 字号"那一段也一并不需要了 —— 原版就在那个内联脚本里。

`replay_lobby` 那条 152 个弯角像素的 `ClipButton.clip_children = 2` 现在**写在 `.tscn` 里**，
`replay_lobby.gd::build()` 里那段"就地补一条 + 把根因写进文档"的补丁**已删除**（根因在 `docs/06` §56.5）。

### 80.4 `Ad_holder`：只补原版 `AdContainer.gd` 真正用到的两个成员

`replay_lobby.tscn` / `campaign.tscn` / `play_screen.tscn` / `player_screen.tscn` / `lan_lobby.tscn` 五屏都有
`AdContainer` 节点，挂的是**原版** `AdContainer.gd`，它 `_ready` 里 `get_node("/root/GraphwarRootNode/Ad_holder")`
拿两个成员：`signal ad_loaded`、`var ad_size`。`docs/16` §78.1 记的是"`Ad_holder` 没抄（`impossible`）"——
那条结论**没变**（`Ad_holder.gd` 要 7 个 AdMob 原生类型，一个都没有）。本轮只是把**那两个成员**用我方替身
`client/tools/recovered_ad_holder_stub.gd` 补上，节点加在 `client/scenes/main.tscn` 的**原版那个路径**
（`/root/GraphwarRootNode/Ad_holder`）。效果：`Ad_holder`/`AdContainer` 相关 ERROR **20 行 → 0**。

### 80.5 剩下 13 屏为什么一份都装不上：**我们的断言把方向挡住了**

`selftest.gd` 找按钮是这么写的：

```gdscript
var n := root.find_child(node_name, true, false); return n as GwButton   # _find_button()
...
if child is GwButton and String(child.name).begins_with("level_"): level_buttons += 1
```

而 `GwButton`（`client/src/ui/gw_button.gd`）是 **`extends Button`** 的**我方仿制品**（它自己的注释写着
"复刻原版 `GraphwarButton` 的**契约**，不是它的实现"）。原版 `.tscn` 里的按钮是**原生 `GraphwarButton`**。
⇒ 一装原版场景，`Campaign 生成 21 个关卡按钮（实际 0）` 起 9 条 + `JoinLevelPopUp` 级联共 **14 条红**（实测）。
本任务不许改既有断言 ⇒ `campaign.tscn` **原地回退**（已 `cmp` 过的原版字节也一并撤掉，不留半成品）。

**下一步（要 lead 决策的一条）**：要么允许把这批断言从 `GwButton` 放宽到 `GraphwarButton`
（`is Button` + `input_text` 判断，本来 `input_text` 就在原生类上），要么把 `GwButton` 整个换成原生类
（跨 `ui/`、`screens/`、`tools/` 的大改）。**在这条解决前，13 屏装了也过不了门槛。**

### 80.6 别名层是我方接线：它有漂移风险，下一轮应改成生成物

`scenes/aliases/` 那 8 份 `.tres` 是 `recovered-src/` 的**副本**（原版字节，但复制了一份）。
下游若改 `recovered-src/`，这 8 份不会自动跟 ⇒ 下一轮应把整层别名改成**生成物**
（`tools/` 里一个小脚本从 `recovered-src/` + `client/assets/MANIFEST.tsv` 生成），并加一条 `cmp` 断言。
---

## 81. 客户端侧：两个新脚手架类 —— `GwNetConsts`（真值取值口）与 `GwFunctionEdit`（函数输入/键盘规则出口）（2026-11-26，任务 T42 / `task-39`）

> 这两份**不是原版的东西**（原版没有这两个类），它们是 `src/_scaffold/` 的桥接外壳，
> 存在的唯一目的是：**把"我们的值 / 我们的规则"从 GDScript 里铲走**，让
> ① 时间常量只有 Rust 一处、② 函数输入的编辑规则只有 Rust 一处。
> 逐条台账：`fixtures/function_input_migration.tsv`；验证与门槛读数：`docs/06` §92。

### 81.1 为什么要加（不是加功能，是**去掉两个真相源**）

T35 审计的判决是"`client/` 现在是**原版视图 + 我们的控制器（7 层）**"。本轮只动其中两处
**最典型的"自造值/自造规则"**：

| 病 | 形态 | 后果 |
|---|---|---|
| 自造值 | `link.gd` 写 `3.0`、`discovery.gd` 写 `12000` | 真值（30 s / 10 s）在 Rust 里躺着没人用；改 Rust 不会影响客户端 |
| 自造规则 | `function_input.gd` 用 8 个 `match` 分支重写 `Buffer`、`keyboard_input.gd` 重写 `classify_key` | 同一规则两处实现；原版 28 条死键折叠**根本没实现**（`â` 被丢掉） |

### 81.2 `GwNetConsts`（`src/_scaffold/net_constants_class.rs`，父类 `RefCounted`）

全部是**关联函数**（无 `self`）⇒ GDScript 直接 `GwNetConsts.xxx()`（与 `GwReplayMeta.format_utc()` 同一形态）。

| 方法 | 值 | 来源（**已经在复原模块里**） | 证据 |
|---|---|---|---|
| `connect_timeout_secs() -> float` | `30.0` | `graphwar_client_connection_handler::CONNECT_TIMEOUT_SECS`（`src/…:261`） | arm64 `0x48dccc mov w1,#0x1e` → `0x48dcd4 bl TcpStream::connect_timeout`（**逐位**） |
| `entry_ttl_ms() -> int` | `10000` | `graphwar_lan_broadcaster_v6::ENTRY_TTL_SECS`（`:154`）× 1000 | arm64 `0x3de6e4 cmp x0,#0xa` + `b.lo`（**逐位**） |
| `entry_ttl_secs() -> float` | `10.0` | 同上 | 同上 |
| `broadcast_period_secs() -> float` | `1.0` | `BROADCAST_PERIOD_SECS`（`:158`） | arm64 `0x3de7c8`–`0x3de7d4`（**逐位**） |
| `provenance() -> Dictionary` | 值 + 来源常量名 + 证据地址 + 档位 | — | 自检/文档复核用 |

**这里的数一个都不许在 `.gd` 里再出现**：`link.gd` / `discovery.gd` 只写
`GwNetConsts.connect_timeout_secs()` / `GwNetConsts.entry_ttl_ms()`。毫秒换算放在 Rust 侧做一次，
`.gd` 连 `* 1000` 都不写（那也是"我们的数"）。

⚠️ 客户端**没有**"缺类就退回默认值"的兜底：核心里没有 `GwNetConsts`（`.so` 版本不对）时，
`GwNetLink.new()` 会**当场报错**而不是静默用 3 s——这正是 `AGENTS.md` 那条"改了但没生效"
陷阱要的失败方向（静默降级比崩溃更难查）。

### 81.3 `GwFunctionEdit`（`src/_scaffold/function_input_rules_class.rs`，父类 `RefCounted`）

| 方法 | 做什么 | Rust 侧落点 | 档位 |
|---|---|---|---|
| `apply_command(text, caret, cmd, max_length) -> {text, caret, rejected}` | 一条屏上命令 → 一次编辑（清空/左删/右删/左右移/两端/插入/超长拒绝） | `graphwar_function_input::Buffer`：`move_caret_left` `0x4f3210`、`move_caret_right` `0x4f3910`、`delete_char_at_caret`（字面量 `0x1c44a2`）、`insert_text_at_caret` | ⌫/←/→/插入 **观测**；C/⌦/⇤/⇥ **推断** |
| `key_text(unicode, keycode) -> String` | 一次按键 → 要插入的串（`""` = 不插入） | `classify_key` + `COMPOSED_FOLDS`（`gui_input` 跳转表 `0x1c3d5c`，198 项里 28 项） | 折叠 **观测**；白名单/`√ → sqrt(` **本项目选择** |
| `provenance() -> Dictionary` | 每条规则的地址 + 档位 | — | 自检用 |

`MAX_LENGTH`（128）**留在 `.gd` 当参数传进来**：原版上限**未观测**，把它搬进 Rust 只会让
"我们的值"伪装成复原结论。`PRINTABLE`/`REPLACEMENTS` 搬进 Rust 也只改落点、不改档位（注释里写明是"本项目选择"）。

### 81.4 `.gd` 侧改了什么

| 文件 | 改前 | 改后 | 行数 |
|---|---|---|---|
| `client/src/net/link.gd` | `var connect_timeout := 3.0` | `var connect_timeout := GwNetConsts.connect_timeout_secs()` | 212 → 217（注释变长，代码少一个字面量） |
| `client/src/net/discovery.gd` | `const ROOM_TTL_MS := 12000` | `var room_ttl_ms := GwNetConsts.entry_ttl_ms()`（`_expire()` 跟着改；文件头那条"原版未知"改成**逐位**） | 207 → 215 |
| `client/src/play/function_input.gd` | `key_input()` 里 8 个 `match` 分支（28 行） | 6 行：调 `GwFunctionEdit.apply_command` + 落状态 + `queue_redraw()` | **273 → 264** |
| `client/src/play/keyboard_input.gd` | `PRINTABLE`/`REPLACEMENTS`/`filter_char`/`_char_of` 全在 GDScript | 只剩"编辑键 → 屏上命令"的 `match`（= 输入接线）+ 4 行 `_char_of` thunk | **130 → 80** |

合计 **403 → 344** 行。**规则搬走、视图留下**：`_draw` / 样式盒 / 最小尺寸 / 字体度量 / 光标闪烁
/ 鼠标定位一行没动（台账里 22 段标 `keep`，逐段写了为什么）。

### 81.5 构建 / 部署 / 验证（三步缺一，老坑）

```bash
export MAIN=/home/CG/Myprojects/graphwar2-rebuild; export WT=<你的 worktree>
export CARGO_HOME=$MAIN/.reference/cargo-home CARGO_TARGET_DIR=$WT/.cargo-target
cd $WT
cargo build --release --offline --features gdext-bindings          # ① 重建内核
cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/            # ② 覆盖 .so（漏了就还是旧内核）
$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --import   # ③ 重导入
$MAIN/.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client \
    --script res://tools/truth_fixes_probe.gd          # 期望 T42PROBE 23 passed, 0 failed
```

两个类都不在 `.tscn` 里、也不需要挂节点（纯 `RefCounted` + 关联函数）；注册靠 gdext 宏 +
`src/_scaffold/mod.rs` 的 `pub mod`（`#[cfg(feature = "gdext-bindings")]`），没有别的手工登记。

### 81.6 别再造第三份

仓库里现在有 **三个**与"函数输入"有关的 Rust 类，职责不同，别搞混：

| 类 | 是什么 | 谁用 |
|---|---|---|
| `GraphwarFunctionInput`（`graphwar_function_input_class.rs`，父类 `LineEdit`） | 原版那个类的**节点**形态（信号接线 + 去空格 + `gui_input` 折叠），是"能不能重建 12 个 GDExtension 类"的技术验证 | **客户端一处都没用**（`client/` 用的是自绘 `GwFunctionInput`） |
| `GwFunctionEdit`（本轮，父类 `RefCounted`） | **纯规则出口**：编辑语义 + 按键→字符 | `client/src/play/function_input.gd`、`keyboard_input.gd` |
| `GwFunctionInput`（GDScript 自绘控件） | 视图：画输入框/光标、字体度量、鼠标定位 | `play_screen.gd` |

⇒ 以后改"函数输入的行为"，只改 `src/graphwar_function_input.rs` + `GwFunctionEdit`；
**不要**再往 `client/src/play/*.gd` 里写判断。

### 81.7 遗留（客户端侧）

1. `client/src/net/broker.gd:51` 仍是 `_link.connect_timeout = 3.0`（不在 T42 的可改清单）⇒
   broker 这条连接的超时还是自造值。
2. `keyboard_input.gd` 里"编辑键 → 屏上命令"的 `match` 仍是 GDScript（~14 行）：原版这一层在引擎
   `LineEdit` 里，没有对应的 Rust 函数可搬；要搬得先把 Godot `Key` 枚举在 Rust 侧表达出来。
3. 光标闪烁节奏（`CARET_BLINK_INTERVAL` 0.5 / 整周期 1.0）仍在 `.gd`：原版 `process`（`0x4fd4a0`，
   6.4 KB / 60 块）**未逐块解**，所以没有 Rust 侧依据可搬（台账 F08/F11 标 `不解`）。

## 82. 客户端侧：13 屏的总闸是**我们自己的断言** —— 断言改认原生 `GraphwarButton` 之后，原版 `.tscn` 一次装上 **6 份**（2026-11-26，任务 T43 / `task-40`）

> 判据/口径：`.agent-work/specs/T43-button-truth.md`。工作树 `.agent-work/cg/wt-t43`、分支 `agent/button-truth`，
> 基线 `origin/master` = `84f96fd`。台账 `fixtures/tscn_import_plan.tsv`（本轮**只追加了结果列**，判据行一字未改）。

### 82.1 这道闸的机制（为什么 T41 一装就 697/14）

原版 `.tscn` 里的按钮是 **GDExtension 原生类 `GraphwarButton`**（`src/_scaffold/graphwar_button_class.rs`，
`#[class(base = Button)]`），而 `client/src/ui/gw_button.gd` 的 `GwButton` 只是 `extends Button` 的**我方仿制类**。
`selftest.gd` 当时用三种写法认按钮：`child is GwButton`、`_find_button(...) as GwButton`、
`find_children("*", "GwButton")` —— 换成原版场景后**一条都认不出来** ⇒ 19 条断言连锁红。

改法（**只改"怎么认"，判据一个没放松**）：新增四个 helper，其余调用点逐个换过去 ——

| helper | 判据 |
|---|---|
| `_is_button(n)` | `n is GwButton` **或** `n.get_class() == "GraphwarButton"` |
| `_button_input_text(n)` | 仿制类读字段；原生类 `get("input_text")`（`#[export]` 属性） |
| `_button_long_press_text(n)` | 同上，读 `long_press_input_text`（`FireButton` = `"fire"`） |
| `_buttons_in(root)` | 深度优先前序收集**两种类**，替代 `find_children("*", "GwButton")` |

`_find_button()` 的返回类型从 `GwButton` 改成 `Button`（`GwButton` 与 `GraphwarButton` 都是 `Button` 子类），
所以 `.text` / `.disabled` / `.expand_icon` 这些**原生属性**照旧可用。

**读数**：`groups=33 checks=717 expected=717 missing=0(claimed 0 / degraded 0 / silent 0)`，
`SELFTEST 717 passed, 0 failed, 1 skipped` —— 与改前**逐字相同**（check 数一条没少）。

### 82.2 唯一一处**期望值**修正（不是放松判据，是把"我方人工下限"去掉）

`"关卡数字字号 = 容器宽/15"` 这条原来的期望值是 `maxf(10.0, Control.size.x / 15)` —— 那个 `10` 是在迎合
**我方仿制实现**里的 `maxi(10, 宽/N)` 下限，而原版 105 个 `.gd` 里 `maxi`/`max(` 出现 **0 次**（`docs/16` §39.6）。
换上原版 `CampaingLevelsButtons.gd` 后它算的是裸 `size.x/15`，而自检跑在 headless 的 **64×64** dummy 窗口里
（`get_window().size == (64,64)` 实测）⇒ 容器宽 91 px ⇒ 真实字号 **6**，被夹过下限的期望值是 10。
于是改成按原版公式比（`int(size.x/15)`，期望 6，实际 6）。**判据变严了**：谁再把 `maxi(10, …)` 加回来，这条就红。

### 82.3 装上原版 `.tscn` 之后，**原版脚本自己接管**子树 —— `GwViews.owns()` 必须认别名

原版 `.tscn` 的布局/字号全靠挂在子节点上的**原版脚本**（`LanLobbyFontResize.gd` 宽/40、`LanLobbyTitle.gd` 宽/30、
`LobbyButtonContainer.gd` 宽×0.2、`ButtonGrid.gd` 宽×0.15/3、`IpPopUpMargin.gd` 宽/40、`OptionsContainer.gd`
`min.y=0.25×父高` …）。而 `GwScreen._apply_size_recursive()` 靠 `GwViews.owns(node)` 判断"这棵子树归原版管"，
`gw_views.gd::owns()` 只认 `res://src/views/...` 这一种路径 —— 原版 `.tscn` 里写的却是 `res://<Name>.gd`，
`client/<Name>.gd` 是**指向 `src/views/<Name>.gd` 的符号链接**（T41 铺的别名层）⇒ **认不出来**。

后果是本轮实测到的：`join_level_pop_up` 的 Cancel/Start 被 `IpPopUpMargin.gd` 算成 宽/40=48 px 后，
又被我方那套 `maxi(10, 宽/30)` **覆盖成 64 px** ⇒ 按钮宽 **194→257 / 218→289**（真帧 194/218）。
修法：`client/src/screens/screen.gd` 新增 `_is_view_owned()`，除 `GwViews.owns()` 外再认一条 ——
`script.resource_path` 形如 `res://<Name>.gd`（**根级、无子目录**）且 `src/views/<Name>.gd` 存在。

### 82.4 三个真坑（都会静默或报错，且都不是"资产缺失"）

1. **原生 `GraphwarButton` 自带 `#[func] fn pressed()`**（原版 `0x4ef560`），它在 GDScript 里**遮蔽**
   `BaseButton.pressed` **信号** ⇒ `b.pressed.connect(...)` 报
   `Invalid call. Nonexistent function 'connect' in base 'Callable'`，并且**整段 `build()` 会中断**
   （`_mode_buttons` 留空 ⇒ 后续 `_refresh_modes()` 里 `as Button` 得到 null ⇒ 又一串 `Icon` 赋值错误）。
   全项目凡连原生按钮的 `pressed` 一律用**字符串形式** `b.connect("pressed", ...)`（`GameSetup` 四个模式键、
   `replay_entry` 的 ▶ 都是这么写的）。
2. **主题 shim 的 `ext_resource id` 必须与原文件一致**：`game_menu_icon_theme.tres` 的 shim 第一次写成
   `id="1_btn"`，而 `[resource]` 段（逐条照抄原版）里引的是 `ExtResource("1_t0n1t")` ⇒
   `Parse Error: Can't load cached ext-resource id` ⇒ **整个主题 `load()` 返回 null**，
   三份引用它的屏**静默退化成 app 主题**（`join_level_pop_up` 的两条 stylebox 断言当时只是"碰巧还对"，
   因为 app 主题的按钮底色/边框数值与原版相同）。正对照：`client/*.remap` 17 个逐个 `load()`，**BAD=0**。
3. **`OptionsContainer.gd` 只在"自己" resized 时重算 `min.y`**：父容器变高而自己尺寸未变的那一刻会停在旧值
   （实测差 2.4 px = 0.25×9.6）。把父容器的 `resized` 也接上，仍然只调**它自己的** `set_minimum_size()`。

### 82.5 别名层本轮新增的 54 个文件（**全部是我方接线，不是原版字节**）

| 类型 | 数量 | 做法 |
|---|---|---|
| `client/<Name>.gd` 符号链接 → `src/views/<Name>.gd` | 24（累计 28） | 视图脚本是原版字节，只换住的位置；本轮新补 6 份进 `src/views/`（`ShowExtraButtons` / `ExtraOptionPad` / `ViewFunctionPad` / `ViewFunctionsLabel` / `ExtraOptionsHBox` / `HBoxContainer`）⇒ `src/views/` 35 → **42** |
| `client/<name>.svg.import` → `assets/<path>.ctex` | 22（累计 32） | `.svg` 源文件不在包里（导出器只留导入产物），`.import` 的 `path=` 指到真实像素 |
| `client/<theme>.tres.remap` → `scenes/aliases/<theme>.tres` | 16（累计 17） | 完整主题 = `recovered-src` 逐字节副本；骨架主题 = shim |
| `scenes/aliases/*.tres` | 16（累计 17） | 副本/ shim |

两份 **shim**（字体字节被导出器丢弃，`MEDIA OMITTED`）：

* `campaign_button_theme_2.tres`（原件 2.5 MB，其中 2.44 MB 是内嵌字形图集）：`[resource]` 段 6 个键逐条照抄，
  内嵌 `FontFile`（`font_name="Eraser"`）换成 `assets/EraserRegular.fontdata` ⇒ **结构=观测 / 字形度量=推断**；
* `game_menu_icon_theme.tres`（原件 6.0 MB / 3320 行，26 个内嵌载荷 5.9 MB 全丢）：3 份 `FontFile` 全是
  **Comic Relief / Bold**（`font_weight=700`）⇒ 换成 `assets/ComicRelief-Bold.fontdata`；
  23 张 `Image` 子资源在 `[resource]` 段**一个都没被引用**（只被那 3 份 FontFile 的 `cache/.../image` 引用）
  ⇒ 随字体一起丢弃。**结构=观测 / 字形图集=推断**。

### 82.6 `GwButton` 的终态建议

`GwButton` 现在只服务**我方自己 new 出来的按钮**（键盘补丁、动态行、`GwUI.*` 搭的控件）。原版 `.tscn` 一装上，
那一屏的按钮就全是原生类 ⇒ 每装一屏，`GwButton` 的用处就少一块。它**现在不能删**，因为还有 8 份 12 行存根屏
（`main_menu` / `player_screen` / `play_screen` / `endgame_pop_up` / `confirm_exit_pop_up` / `connecting_pop_up` /
`disconnected_pop_up` / `join_ip_pop_up`）与**运行时动态行**（LAN 房间行、GameSetup 玩家行、player_screen 皮肤格）
还在用它。**删干净的前置条件**有三条：①8 份存根屏全换成原版 `.tscn`；②`game_room_entry` / `team1_entry` /
`team2_entry` / `shop_button_entry` 四份**行/格场景**也装上（这样动态行也来自原版字节）；③`GwButton.bind_native()`
那条过渡桥（`input_selected` → `App.command`）换成 Rust 侧订阅（原版 `GraphwarButton::subscribe` 的闭包表）。
⚠️ 中间态**必须留 `.gd` 里的 `input_text` 派发语义**，否则一屏之内"原版按钮能点、仿制按钮能点"会不一致。

---

## 83. 客户端侧：**播放屏的节点树回到原版** —— 原版 `.tscn` 装上之后，"代码手搭的界面"和"原版场景"差在哪、以及三个必须知道的机（2026-11-26，任务 T44 / `task-41`）

### 83.1 一句话

`client/scenes/screens/play_screen.tscn` 现在是 `recovered-src/play_screen.tscn` 的**逐字节副本**
（780 行 / 106 节点 / **58** 个原生 `GraphwarButton` / 16 份原版视图脚本），
`client/src/screens/play_screen.gd` 只剩"取句柄 + 装 6 个 GDExtension 绘制节点 + 接线"，
手搭节点树的 **566 行**删掉，`match_ready`/`match_play` 两个基线各降 0.04 pp（`docs/06` §94）。

### 83.2 装原版 `.tscn` 之后，"界面"到底剩下什么是我方代码

| 层 | 谁给的 | 证据 |
|---|---|---|
| 节点树 / 布局 / 最小尺寸 / 字号 / 图标 / 文案 / `input_text` | **原版 `.tscn`**（逐字节） | `cmp`；`grep -c '^\[node'` = 106 |
| 布局脚本（`ButtonGrid.gd` / `ExtraOptionsHBox.gd` / `ExtraOptionPad.gd` / `ViewFunctionPad.gd` / `FireContainer.gd` / `FxContainer.gd` / `TimerContainer.gd` / `OffsetContainer.gd` / `ExitButtonContainer.gd` / `MarginContainer.gd` / `ShowExtraButtons.gd` / `ViewFunctionsLabel.gd` / `HBoxContainer.gd`） | **原版字节**（`client/<Name>.gd` 是 T41 铺的符号链接别名层，指向 `client/src/views/`） | `.tscn` 里 16 条 `script = ExtResource(...)` |
| 按钮 → 行为 | **过渡桥**：`GwButton.bind_native()` 把原生 `input_selected(text)` / `long_press_finished` 接到 `App.command` | 我方（原版的订阅者表在 Rust 控制器里，还没复原） |
| 6 个绘制节点（平面是 `.tscn` 的，另外 4 个 `AxisDrawer`/`EntityDrawer`/`EffectDrawer`/`ObstacleDrawer` 由代码建） | **我方接线** | 原版由 `play_screen_control` 建，那条路径未复原 |
| 4 份"余高判据"脚本的触发（`item_rect_changed`） | **我方接管**（见 83.4 第 2 条） | 实测正反馈，`docs/06` §94.5 |
| 函数输入框本体 | **我方 `GwFunctionInput`**（原位替换 `.tscn` 的原生 `GraphwarFunctionInput`） | `selftest.gd:1352` 的既有断言要求 `as GwFunctionInput` |

### 83.3 三个"改了但没生效 / 会静默出错"的坑（本轮全部踩过）

1. **`frame_capture.py` 量的是"它自己所在的 checkout"**。工作树里跑
   `python3 $MAIN/tools/frame_capture.py` ⇒ `REPO = $MAIN` ⇒ `CLIENT = $MAIN/client`
   ⇒ **静默拍"没改过的那份客户端"**（t6 已修过一次，本轮又踩：第一次重拍数字一动不动）。
   正确写法：`python3 $WT/tools/frame_capture.py`（工作树的 `tools/` 与主 checkout 同内容）。
2. **原生按钮的 `pressed` 要用字符串形 `connect`**：`GraphwarButton` 的 `#[func] pressed()` 与
   `BaseButton` 的 `pressed` 信号**同名**，`b.pressed.connect(...)` 会解析到那个方法上（T43 踩过，本轮沿用）。
3. **`.so` 不是在 `client/` 里长出来的**：`cargo build --features gdext-bindings` 之后必须
   `cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/`，否则客户端跑的是旧内核
   （本轮用 `cp -al` 把上一个完工工作树的热 target 硬链接过来，重建只花 35 s）。

### 83.4 装完之后的三个客户端机制（都在 `docs/06` §94.5 有实测）

1. **棋盘黑框的 3 px 是裁剪出来的**：黑框描边是 `draw_rect(width=0.2)`，在 `scale = size.x/50`
   下 = 5.12 px、**以边线为中心** ⇒ 一半在矩形外。T44 之前那半被 `PlaneCanvas.clip_contents = true`
   裁掉（画布与棋盘同尺寸）；装原版场景后平面自己就是承载矩形 ⇒ 外半露出来（+12 312 px）。
   修法：`_plane.clip_contents = true`。
2. **原版四份脚本的 `item_rect_changed` 正反馈**：`ExtraOptionPad.gd` / `ExtraOptionsHBox.gd` /
   `ViewFunctionPad.gd` / `ShowExtraButtons.gd` 会用 `plane_container` 的矩形算
   `extra_y = h − w/1.66667` 再回写自己的 `custom_minimum_size.y` ⇒ 改 min-size 又改容器矩形。
   真窗口（1920×1160）不动点稳定；**headless 64×64** 下在 `pc=(56,72)` / `(13,72)` 两态间跳，
   29 000+ 次 `resized` 之后 `Message queue out of memory` → SIGSEGV。
   处置：`_isolate_extra_options_feedback()` 摘掉这四份脚本的处理器（**引擎自己的
   `Control::_size_changed` 不能摘**），`_update_view_geometry()` 用同一判据驱动。
3. **回放模式的右列宽度**：藏掉 `RightButtonGrid` 后 `Container` 会把它从最小宽里剔掉 ⇒ 右列 337→230、
   棋盘列变宽、整块版式崩。原版"宽度还在、高度不在"无源码证据 ⇒ 我方在藏之前量一次天然最小宽、
   回放时把这个宽度钉在**可见的**回放组上（机制标**未知**）。

### 83.5 复跑

见 `docs/06` §94.8（等价性表 / 结构普查 / 四道门槛 / 两侧像素），关键三条：

```bash
cmp client/scenes/screens/play_screen.tscn recovered-src/play_screen.tscn
bash client/run.sh selftest | grep -E "SELFTEST|COVERAGE"      # 717 / 0 / 1 skip，missing=0 silent=0
python3 $WT/tools/frame_capture.py --side ours --flow match ...  # ⚠️ 必须用**本工作树的** tools/
```

---

## 84. 客户端侧：**最后 7 屏的节点树回到原版** —— `client/scenes/screens/` 16 份逐字节全等、0 份存根；三个新坑（`ShopButtonsSize` 的 deferred 负数、GDScript 类型推断、`PlayerShowcase` 替身）与 `FN_SHOW_VICTORY` 节点层的接法（2026-11-26，任务 T47 / `task-44`）

> 数据与门槛读数在 `docs/06` §97；本节只写**客户端这一侧的机制**：装一份原版 `.tscn` 要补什么、
> 三个新坑怎么绕、以及下一次接别的控制器时该照抄什么。

### 84.1 现在 `client/scenes/screens/` 是什么

16 份 `.tscn` **全部**与 `recovered-src/` 逐字节相同（T41 装 2 份、T43 装 6 份、T44 装 `play_screen`、
本轮 T47 装最后 7 份），合计 **3 933 行 / 601 个 `[node]`**，**12 行存根 0 份**。
每一屏的**静态**节点树（含 `GraphwarButton`、`theme = ExtResource(...)`、`z_index`、
`theme_override_font_sizes/font_size`、`offset_*`）现在都是原版字节，不再是 `.gd::build()` 手抄。

`client/src/screens/*.gd` 因此只剩三类东西：

| 类 | 例子 | 归属 |
|---|---|---|
| ① **找不到消费者就不该搬的控制器逻辑** | `main_menu.gd` 的版本号文本、`connect_popups.gd` 的回车=Join / `current_text()` / 焦点 | 我方（原版在 Rust / 网络层） |
| ② **动态填充**（原版在 Rust 里造） | `player_screen.gd::_build_*_page()`（15+15+27 个格子）、`play_screen.gd` 的回合流程 | 我方**仿制**，必须声明 |
| ③ **接线**（把内核数据/节点表接到已装好的节点上） | `endgame_pop_up.gd::build()` 按 `0x3da130` 的节点表取句柄 | 接线 |

⚠️ 判断标准仍然是 `AGENTS.md` §0.4：**这行代码是原版字节还是我们写的**。②类一个字都没变"复原"。

### 84.2 三个新坑（T43/T44 那四个坑本轮一次没踩，但踩了这三个）

**坑① `ShopButtonsSize.gd` 的 deferred `update_sizes()` 会把格子边长写成负数。**
`player_screen.tscn` 的三个网格 VBox（`SkinsVbox`/`FacesVbox`/`HatsVbox`）挂的是**原版**
`ShopButtonsSize.gd`：

```gdscript
func _ready():
    get_tree().root.size_changed.connect(_on_viewport_size_changed)
    call_deferred("update_sizes")          # ← 延迟到空闲期
func update_sizes():
    var minimum_size = (DisplayServer.get_display_safe_area().size.x / 2 - 50) / 3
    set_visible(false); update_sizes_rec(self, minimum_size); call_deferred("set_visible", true)
```

它把该 VBox 的**所有非 Container 后代**（= 我们刚造的格子）的 `custom_minimum_size` 设成
`(安全区宽/2 − 50)/3`。**原版没有下限**（`docs/16` §39.6：105 个原版脚本里 `maxi`/`max(` 出现 0 次），
所以 headless 64×64 下算出来是 **−6**；而我方 `selftest` 有一条既有断言要求格子边长 = **32**
（我方口径 `maxf(32, …)`）⇒ 一装上就 **selftest 716/1**：

```
FAIL 玩家页 15 个皮肤格子边长 = (安全区宽/2−50)/3 取整 = 32（对 0/15）
```

处置（不动 `.tscn`、不动断言）：在**父节点**的 `_ready`（= `build()` 之后）里
`call_deferred("_reapply_cell_sizes")`。延迟回调按注册顺序执行，子节点 `_ready` 先注册 ⇒
同一帧里**最后写入的是我方数值**。1920 下两者是 303（我方取整）vs 303.33（原版公式），
在 917 px 的可用宽里收缩后像素一致（`player_skins` 改前改后**都是 0 px**）。

**坑② GDScript 的类型推断会让整屏脚本不加载。**
`var bridge := _endgame_math()`（`_endgame_math()` 无返回类型标注）⇒
`Parse Error: Cannot infer the type of "bridge" variable` ⇒ **整个 `endgame_pop_up.gd` 不加载**，
`selftest` 只掉 2 条，日志里那两条还不说"哪个屏"。改成 `var bridge = _endgame_math()`（`=` 而非 `:=`）。
⇒ **改 `.gd` 之后先看 selftest 条数**：条数掉了一定是脚本没加载 / 解析错，不是"功能差一点"。

**坑③ 我方 `PlayerShowcase`（Rust 类）和原版那个节点不等价。**
`player_screen.tscn` 里 `[node name="PlayerShowcase" type="PlayerShowcase"]` —— 这是**原版**
GDExtension 类名，我方也有同名类（`src/_scaffold/player_showcase_class.rs`），但它只画
**三个纯色方块**（`solid_texture`）；真贴图来源（根节点 `+0x16a8` 的档案 + 纹理加载器）没接。
挂上去 = 右列那块预览变成三块色块，**像素直接坏**。处置：`build()` 里把这个节点
`remove_child` + `queue_free`，在同一位置放我方 `GwPlayerShowcase`（`client/src/play/player_showcase.gd`，
用真图标三层合成）。**这是替身，不是复原**，`docs/06` §97.8 遗留第 4 条挂着。

### 84.3 `FN_SHOW_VICTORY 0x3da130` 怎么接的（下次接别的控制器照这个形状）

原版 `graphwar_play_screen_control::OTHER_NODES` 那张"节点名 → 归属函数"表以前**没有消费者**
（T33/T35 记的"死链"）。本轮：

```
src/graphwar_play_screen_control.rs   OTHER_NODES / VICTORY_LABELS / VICTORY_ICONS（观测，串+调用点）
        │
        ▼  #[func] show_victory_nodes() → [{name, fn, numbered, evidence}]      （_scaffold/endgame_class.rs）
client/src/screens/endgame_pop_up.gd::build()
        │   只按这张表去 client/scenes/screens/endgame_pop_up.tscn（原版字节）里取节点
        │   取不到 ⇒ push_error（不静默退化）
        ▼
    _self_label / _team_label / 10 × VictoryPlayerContainerN / 每格 SkinIcon·FaceIcon·HatIcon
        │
        ▼  on_enter() 写两条横幅 + 三层贴图（字面量来自 VICTORY_TEXTS，观测）
```

要点三条，下次照抄：①**表在 Rust 侧**（原版模块文件里那张表就是证据，不要在 `.gd` 里重抄节点名）；
②`.gd` **只按表取节点**，缺一个就吵；③**档位写在表里**（`evidence` 字段）——`numbered` 那一项是
**推断**（`VictoryPlayerContainer` 前缀 vs `.tscn` 里的 `…Container1..10`），不许在文档里写成观测。

### 84.4 别名层：本轮又补了 9 个 `.gd` + 1 份 `.tres`

装原版 `.tscn` 必须先让它的 `res://` 依赖解析得到（原版 `res://` 是**扁平**的，
我方视图脚本住在 `res://src/views/`）。本轮补的（做法与 T41 完全相同，见 §80.1）：

```bash
# 9 个符号链接（视图脚本是原版字节，只是住的位置不同）
for n in MainMenuButtonResize TitleSize VersionLabel PlayerNameLineEdit PlayerTabContainer \
         ShowcaseMarginContainer UnlockButtonSize ShopButtonsSize HBoxVictoryIcon; do
  ln -sfn "src/views/$n.gd" "client/$n.gd"
done
# 一份 status=完整 的主题（内嵌的全是 StyleBoxFlat/Empty，没有丢字形图集）
cp recovered-src/shop_theme.tres client/scenes/aliases/shop_theme.tres
printf '[remap]\n\npath="res://scenes/aliases/shop_theme.tres"\n' > client/shop_theme.tres.remap
```

⚠️ 只有 `ShopButtonsSize.gd` 是**本轮新拷进 `src/views/`** 的（前 8 份 T33 早就挂上了，只是没建别名）；
拷完 `cmp` 必须过。`scenes/aliases/` 那 16 份是 `recovered-src/` 的副本 ⇒ 有漂移风险，
`cmp` 要一起跑（`docs/06` §97.7 第 1 步）。

### 84.5 下一步该装的（都不是"屏"，是**消费者**）

`recovered-src/` 里剩下 15 份 `.tscn` 一份都没装：5 份 AdMob（`addons/admob/sample/*`，物理不可得）、
10 份"有原件没消费者"的行/标签/入口场景（`shop_button_entry` / `team1_entry` / `team2_entry` /
`name_label` / `line_2d` / `function_buttons` / `function_buttons_no_control` / `game_room_entry` /
`shop_button_entry` / `main`）。其中最想装的两份：

| 场景 | 谁需要它 | 缺什么 |
|---|---|---|
| `shop_button_entry.tscn` | `player_screen` 的 Faces/Hats 27+15 个格子（原版就是它 5 个节点一层层叠的） | 需要先把 `player_screen_control::load_items`（`0x4f57d0`，T45 已落码）接到节点层（`docs/06` §97.8 第 1 条） |
| `main.tscn` | 我方根节点现在是 `client/scenes/main.tscn`（自己搭的 25 节点） | 装它 = 换整个根结构（`ScreensControl` + `Ad_holder` + Rust `GraphwarRootNode`），风险最高，单独一轮 |
## 85. 客户端侧：`client/tools/*_check.gd` 这批"验收脚本"自己的取证纪律 —— 什么是**契约断言**、什么是**屏幕像素真值**、以及怎么写才不会自洽地骗自己（2026-11-26，任务 T50 / `task-47`）

### 85.1 问题：验收脚本自己也会自洽地骗人

`client/tools/*_check.gd` 是 14 个 `extends SceneTree` 的 headless 验收脚本（合计 7 457 行、
运行期 **1 961** 条断言）。它们一直是"客户端这一侧的行为证据"，但**从来没人审过它们的期望值是从哪来的**。

最刺眼的一条：`entity_drawer_check.gd` 里有个 `expect_sprite()`，它把
`src/entity_drawer.rs::sprite_transform` 的算式**逐字重写了一遍**（GDScript 版），
然后断言 `kids[0].scale ≈ expect_sprite(...)["scale"]`。
于是当 `update_sprite` 的 `scale.x` **漏了 `k`**（精灵恒 2.13 px 宽、看起来像"没画"）时，
**两边一起错、断言全绿**，这个 bug 活了 **19 天 / 557 commit**（`docs/06` §58）。

⇒ 客户端侧的规矩（与 `AGENTS.md` §0.5 同一条）：

> **断言里出现的期望值，不许由被测实现的同一套算术算出。**
> 想要「这条断言能抓住真错误」的最低门槛是：**把实现改错，它必须红**。

### 85.2 三种断言，写的时候要自己先分清

| 类型 | 长什么样 | 它证明什么 | 该不该写 |
|---|---|---|---|
| **契约断言** | `ClassDB.class_exists(...)`、方法表里有 `spawn_entity`、`signal` 连上了、`@export` 属性 set/get 往返 | 只证明**接线**（引擎↔Rust↔GDScript），**不证明语义** | **可以写，但注释里必须写「契约断言，不含语义」** |
| **回归断言** | `ring_count() == 1`、`drawn_arc_total == 3 * draws`、冻结字面常量 | 证明"改坏了会红" ⇒ 有回归价值 | 可以写，但**别当成复原证据**（`AGENTS.md` §0.2） |
| **真值断言** | 期望值有**外部出处**：反汇编 vaddr / 冻结语料 / 真帧像素 / `fixtures/` 里已入库的实测表 | 既是回归保护、又有证据档 | **越核心的路径越该往这里写** |

### 85.3 具体做法：把"屏幕像素"变成可断言的量

本轮在 `entity_drawer_check.gd` 里加了三个新口子，值得后面照抄：

```gdscript
## 屏幕上精灵四边形的边长（px）—— 只看两个**可观测**的量：贴图尺寸 × |scale|。
func sprite_quad_px(s: Sprite2D) -> Vector2:
	return Vector2(float(s.texture.get_width()) * absf(s.scale.x),
		float(s.texture.get_height()) * absf(s.scale.y))
```

配三条真值（**都不是从实现抄的**）：

1. **闭式 + 真机承载矩形**：`128·k/60`，`k = size.x/50`；用**真帧实测**的承载矩形
   `R_w = 1279.0`（`fixtures/board_geometry_equiv.tsv` 行 `measured_live_1920x1160`）
   ⇒ **54.57 px**；与 `docs/06` §59.8 记的真机读数 **54.6 px** 差 0.03 px（两条独立来源互证）。
2. **各向同性**：屏幕上的**宽 == 高**。这条与算式无关，是"精灵必须是个正方形"的性质
   ⇒ `scale.x` 漏 `k` 时立刻红（实测 0.426 vs 21.33 px）。
3. **贴图宽度无关**：512×512 与 128×128 两层在屏幕上**一样大**（`tex×|scale|` 里 `tex_w` 约掉）。

> 反面对照实测：把 `sprite_transform` 的 `scale.x` 改回历史 bug（`(s*k/60)*unit` → `s/60`），
> 这三条里 **3 条变红**；而**改造前的那条镜像断言仍然是绿的**。

### 85.4 这批脚本的现状（审完的读数，细节见 `docs/06` §100）

* **1 482** 个静态断言调用点（运行期 **1 978** 条）：`M`-镜像 **3**（全部**保留并注明**：1 条降级为契约 +
  2 条"两份独立实现的差分对照"）、`C`-契约 **1 378**、`G`-真值 **101**。
* 修前是 `M` **27**：其中 14 条真镜像换成了真值/冻结真值/不变量，13 条属性往返**降级为契约断言**
  并在源码里加注释。
* 三条反面对照（改坏实现 ⇒ 必须红）全部通过，改的都是**临时**改动，`git diff src/` 为空。

### 85.5 复跑

```bash
python3 tools/headless_audit.py --self-test        # 判据自检（正对照 5 + 反面对照 3 + 历史形状 3）
python3 tools/headless_audit.py                    # 出表：fixtures/headless_assertion_audit.tsv
python3 tools/headless_audit.py --list M           # 只看 M 档（逐条 文件:行 + 子码 + 理由）
```

`fixtures/headless_assertion_audit.tsv` 每行 = 一条断言的 `script / line / tier / sub / kept /
reason / condition / message`，表头写了判据与"读这张表前必须知道的三件事"。

## 86. 客户端侧：播放屏的**回放版式只有 5 个 `visible`** —— 长在 `RightControls` 那根 VBox 上的"留行高"补丁会把整列三键压下 48 px（2026-11-27，任务 T54 / `task-50`）

### 86.1 原版回放屏怎么切版式：5 个节点、5 条 `CanvasItem::set_visible`

`0x3d9b50`（进回放视图）/ `0x3d9e40`（回对局视图）是一对孪生函数：按名字表取 5 个节点、依次
`set_visible`，布尔值互补。回放视图那一份（本轮自己反汇编复核，**不是抄表**）：

| # | 节点（`.tscn` 里的真实类型） | 回放视图 | 指令 |
|---|---|---|---|
| 1 | `LeftButtonGrid`（`GridContainer`，键盘左半） | **false** | `0x3d9be2 xor esi,esi` |
| 2 | `RightButtonGrid`（`GridContainer`，键盘右半） | **false** | `0x3d9c64 xor esi,esi` |
| 3 | **`FireContainer`（`MarginContainer`，`Fire!` 那颗键的容器）** | **false** | `0x3d9ce6 xor esi,esi` |
| 4 | `LeftReplaysButtonsGrid`（`GridContainer`，⏮▶⏭ 那组） | **true** | `0x3d9d65 mov esi,1` |
| 5 | `RightReplaysButtonsGrid`（`GridContainer`，三颗保存键） | **true** | `0x3d9de3` |

名字表在 `.rodata 0x1bf8c7`，每次取名的**长度立即数** `0xe/0xf/0xd/0x16/0x17` 正好是
14/15/13/22/23（`LeftButtonGrid`/`RightButtonGrid`/`FireContainer`/`LeftReplaysButtonsGrid`/`RightReplaysButtonsGrid`）。
调用点是 `call *[0x9ba978]`，该 GOT 槽 → `0x8ab200`，里面捆的是 class 串 `0x29ef2d` **`CanvasItem`**（长 `0xa`）
+ method 串 `0x29ef4c` **`set_visible`**（长 `0xb`）+ 方法 hash `0x9a2976c2`。

**两件必须记住的事**：

1. 藏的是 **`FireContainer` 这一个 `MarginContainer`**，**不是**它所在的 `RightControls/HBoxContainer` 行，
   也**不是**行里的 `ClipButton`/`FireButton` 两颗按钮。三者对布局的效果**不一样**（见 86.2）。
2. 原版**没有**任何"给这一行留高度"的补丁 —— 它靠 `visible` 让那一行塌成 0 高。

### 86.2 为什么"差一层"就差 48 px：`RightControls` 的几何

`client/scenes/screens/play_screen.tscn`（= `recovered-src/play_screen.tscn`，逐字节相同）里右列是
一根 `VBoxContainer`，回放屏的可见子节点 4 个：

```text
RightControls (VBoxContainer, @1920 H = 1058)
├── HBoxContainer        ← Fire 行：f = 它的 combined_minimum_size.y
├── MarginContainer      ← size_flags_vertical = 3（弹性间隔 1）
├── RightButtonGrid      ← 回放屏 visible=false（不参与布局）
├── RightReplaysButtonsGrid  ← G = 396（4 行 × 96 + 3 × 4）
└── MarginContainer2     ← size_flags_vertical = 3（弹性间隔 2）
```

两个 `vflag=3` 的间隔把"Fire 行以下的余量"**均分**，所以

```text
三键组顶 = f + 4 + (H − f − G − 12)/2 + 4 = f/2 + (H − G − 12)/2 + 8
⇒ **df = 96 只会让三键组移动 48**
```

实测（`GW2_REPLAY_LAYOUT_DUMP=1`，1920×1160 真窗口，数据入库 `fixtures/replay_layout_dump.tsv`）：

| | `f`（Fire 行高） | 间隔 | grid 顶 | 三颗保存键 y | 与原版真帧 |
|---|---|---|---|---|---|
| 原版 | **0** | 325 | 333 | **433 / 533 / 633** | — |
| 我方改前 | **96** | 277 | 381 | 481 / 581 / 681 | +48 ❌ |
| 我方改后 | **0** | 325 | 333 | 433 / 533 / 633 | 0 ✅ |

改前那 96 的来源是 `_set_replay_layout()` 为了**手搭的树**补的一句
`_fire_row.custom_minimum_size = Vector2(0, w*0.15/3)`（T4 时代：把那两颗按钮藏起来但"留着行高"）。
装上真 `.tscn` 之后 `FireContainer` 的天然最小高本来就是 0，这句补丁变成**纯多余的 +96**。

### 86.3 现在的写法（`client/src/screens/play_screen.gd::_set_replay_layout()`）

```gdscript
# 藏 FireContainer 这个节点（= 0x3d9b50 的第 3 条 set_visible(false)）；
# 不给那一行任何 custom_minimum_size —— 让容器自己把它算成 0 高。
if _fire_container != null:
    _fire_container.visible = not on
if _fire_row != null:
    _fire_row.visible = true
    _fire_row.custom_minimum_size = Vector2.ZERO
```

* **`_fire_row.visible = true` 不能省**：那一行虽然是 0 高，但它**仍然是一个可见子节点**，
  VBox 为它保留一个 separation（4 px）。把它 `visible=false` 会少一个 separation，三键组会再上移 2 px
  —— **推导**（`f=0` 且只剩 2 个 separation ⇒ 间隔 327 ⇒ 组顶 331 而不是 333）。这条**没有单独实测**
  （本轮没把这一行藏掉跑一遍），但三项判据的算术是同一条；要实测只需把 dump 那行改成 `visible=false` 再跑一次。
* 右列**宽度**那条补丁（`_replay_right.custom_minimum_size.x = 键盘 grid 天然最小宽 337`）**保留**：
  藏掉 `RightButtonGrid` 之后 Godot 会把它的宽度从最小宽里剔掉，右列会缩到回放组自己的天然宽
  （@1920 = 230）⇒ 棋盘列变宽、整块版式崩（`docs/06` §59 已记）。它管的是 x，与本节 y 无关。
* `_fire_parts: Array[Control]`（两颗按钮的句柄）**已删**，换成 `_fire_container: Control`；
  `var w / var key` 一并删掉（只有那一行用过 `key`）。

### 86.4 量版式的正确姿势：`GW2_REPLAY_LAYOUT_DUMP=1` + **真窗口**（headless 量不到）

```bash
# 真窗口（Xvfb 1920×1160）里进回放屏，节点矩形打一行 @@LAYOUT 到 game.log
bwrap --unshare-user --unshare-net ... --setenv GW2_REPLAY_LAYOUT_DUMP 1 --chdir $WT \
  python3 tools/frame_capture.py --side ours --flow replay --seed-replays --out $WT/.agent-work/t54/m2 --display-num 253
grep '@@LAYOUT' $WT/.agent-work/t54/m2/game.log
# 行格式：<节点路径> || vis= || pos=(x,y) size=(w,h) || gpos=(x,y) || min=(w,h) || cmin=(w,h) || vflag= hflag=
```

**为什么不用 `--headless --script`**：headless 的根窗口不是 1920×1160（自检里甚至有 64×64 的场合），
`get_viewport_rect()` 与真机不同 ⇒ 所有 `按屏宽比例` 的原版脚本（`ButtonGrid.gd`/`FireContainer.gd`/
`HBoxContainer.gd` … 都是 `w*0.15/3` 这一档）算出来的尺寸不是真机尺寸，量了也不算数
（`docs/06` §101.4 第 2 条试过、本轮再确认）。这条与"自检窗口尺寸"相关的坑记在 `docs/18`。

**`@@LAYOUT` 是诊断、不参与判定**：默认关；`_dump_replay_layout()` 只 `print`，不改任何节点属性。
本轮"改前 / 改后"两组读数就是这么来的，逐节点入库 `fixtures/replay_layout_dump.tsv`（含"原版一列怎么来的"）。

### 86.5 教训（写给下一位：`_scaffold` 式补丁在装真 `.tscn` 之后要重审）

1. **"照真帧凑出来的补丁"要标清楚它为什么存在**：`custom_minimum_size = (0, 96)` 当年是为"手搭树 + 藏按钮"
   写的；真 `.tscn` 装进来之后它的效果变了（从"补行高"变成"多 96"），而**所有测试都还是绿的**
   （selftest / headless 都不量三颗保存键的 y）。这类补丁要挂一条**像素判据**才能发现
   （本轮的判据在 `fixtures/replay_screen_targets.txt` §三 与 `fixtures/replay_layout_dump.tsv`）。
2. **一行 `visible` 与一层容器不是一回事**：改版式时先看"这个节点在 `.tscn` 里的父链"，
   再看容器的最小尺寸怎么被 `visible` 影响 —— VBox 会跳过不可见子节点、**但不跳过它留下的 separation**。
3. **别在同一棵 VBox 上打高度补丁**：两个 `vflag=3` 的间隔均分余量 ⇒ 任何 `df` 都只让目标移动 `df/2`，
   于是"差 48"看起来像"另一个容器错位 48"，很容易往错的方向查（`docs/06` §101 就卡在这一步，本轮用 dump 定案；详见 `docs/06` §103）。
