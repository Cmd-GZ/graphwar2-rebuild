# `re/scaffold/` 的文件归属

依据 [AGENTS.md §1.4](../../AGENTS.md)，自建桥接、工具、离线驱动与未落原版模块边界的 Broker 服务端统一放在本目录（原位于 `src/_scaffold/`，开发版由 `src/lib.rs` 通过 `#[path = "../re/scaffold/mod.rs"]` 挂载）。
[Android 的 82 个模块](../docs/coverage-matrix.tsv)决定 `src/` 根目录的文件名。
Windows DLL 还保留若干原版服务端入口。它们以原模块名在此登记，证据与自建模拟器分列，
也不改变 [Android 模块表](../docs/02-module-map.md) 的分母。

[数学 ABI 兼容层](../../compat/math/mod.rs)仅供 Windows x86-64 和 Linux GNU x86-64（64 位指针）的求值器使用。其余平台直接调用 `f64` 关联函数。详见[求值器对照](../docs/03-function-language.md) §7。兼容层不计入 82 个原版模块。

## 逐文件

| 文件 | 是什么 | 为什么不在复原层 | 证据 / 说明 |
|---|---|---|---|
| `unit_tests/linux_signals.rs`、`unit_tests/bot_workers.rs` | 异步信号与线程卸载保护的回归测试 | 复原端宿主保护位于 `compat/runtime/` | [验证 §235](../docs/06-verification.md#235-linux-诊断信号与回溯) 和 §19.1 |
| `server_scope.rs` | 服务端随机流与接入计数 | 按线程和队列限定对拍参数，退出事件泵即恢复外层作用域 | [验证 §93](../docs/06-verification.md#93-服务端连接表与逐流取时) |
| `receive_probe.rs` | 在指定队列派发时观察接收帧 | 实机统计与测试诊断，不占连接处理器的订阅环境 | [验证 §90](../docs/06-verification.md#90-订阅捕获与机器人删除) |
| `lan_vbox_probe.rs` | 向未入树的控件提供离线房间样本 | Godot 自检接口，实际房间行仍由 `GraphwarLanVBox::update_game_list` 建立 | [验证 §71](../docs/06-verification.md#71-房间列表的构造与点击入口) |
| `gdext.rs` | GDExtension 入口（`gdext_rust_init`，唯一的动态导出符号） | 原版的入口在 Godot 模块侧，不在原版模块归属范围内 | 导出符号名是从 `.so` 里读出来的（`nm -D`），但**入口代码**本身无法归属到某个 `src/*.rs` |
| `gdext_class.rs` | `classdb_register_extension_class4` 等 ABI 封装 | 同上：注册动作不是游戏逻辑 | `docs/116-kernel-api.md` §3 |
| `capi.rs` | 对外 C ABI，供 Python `ctypes` 对拍 | 纯为验证而加，原版没有 | — |
| `api.rs` | 内核 → GDScript / JSON 的对外 API（`GW2Rebuild.path_calculate` …） | 原版把"给脚本用"这件事直接交给 Godot 模块反射，没有这一层 | `docs/108` §2.3、`docs/116`、`docs/138`（ODE 口径） |
| `player_config_file.rs` | 玩家档案读写接口的兼容重导出 | 测试继续沿用原路径，玩家版直接使用 `graphwar_player_config` | `docs/16-client.md` §26.4 |
| `protocol.rs` | 离线报文编解码、测试和抓包对读 | 玩家版从 `graphwar_event.rs` 读取事件和编号，不编译此模块 | [协议](../docs/07-protocol.md) |
| `plane_events.rs` | 无场景的回放、网络探针记录三类障碍事件 | 实际场景在 `GraphwarPlane::ready` 注册三个回调 | `docs/06-verification.md` §72 |
| `broker_runtime.rs` | 目录线程的错误信息和帧统计 | 复原端诊断，连接与房间表由原版模块持有 | `docs/09-network.md` |
| `broker.rs` | 自建的房间目录模拟器 | 房主和浏览者共用监听器，供原有命令行实验使用 | [网络 §4](../docs/09-network.md) |
| `server_broker_request_connection.rs` | 指向 `src/server_broker_request_connection.rs` 的兼容重导出垫片 | `ServerBrokerRequestConnectionServer` 已迁入 `src/server_broker_request_connection.rs` 与客户端同模块；本文件仅保留旧 `_scaffold` 路径重导出 | [验证 §131](../docs/06-verification.md#131-目录浏览连接与系统统计) |
| `room_server_room_provider.rs` | Windows 房间提供端 | 补足空房、从末尾收房、重置、通告与心跳 | [验证 §133](../docs/06-verification.md#133-提供端的房间数量和心跳) |
| `server_broker_http_handler.rs` | Windows 目录状态页 | 连接数与系统分组统计，仅在显式构造时监听 | [验证 §134](../docs/06-verification.md#134-目录服务的状态页) |
| `server_broker_provider_connection.rs` | Windows 房间提供端和目录侧的连接 | 提供端发送，目录侧处理地址、更新、移除和心跳 | [验证 §132](../docs/06-verification.md#132-目录中的房间提供端) |
| `server_broker_room_provider_handler.rs` | Windows 目录的提供端监听器 | 独立房间表、增量和完整列表 | [验证 §132](../docs/06-verification.md#132-目录中的房间提供端) |
| `server_broker_room_request_handler.rs` | Windows 目录浏览连接的接收、轮询、发送和系统统计 | 具名方法由本地 PE 对拍，普通客户端不启动该服务 | [验证 §131](../docs/06-verification.md#131-目录浏览连接与系统统计) |
| `rng.rs` | 为离线驱动提供可注入的随机源 | 生产路径由原版模块调用 `rand` | [取数和换种子](../docs/12-rng.md) |
| `replay_inflate.rs` | 手写 DEFLATE / gzip（RFC 1951/1952） | 原版用 `flate2`；保留可独立复核的解包实现 | `docs/133` §6 |
| `replaydiff.rs` | 回放**消息级**对拍器（工具） | 原版没有这种工具模块 | `docs/136` |
| `diffconv.rs` | 上一条的收敛层（模式感知预测 + 分歧归因） | 同上 | `docs/142` |
| `ai_explain.rs` | AI 决策链解释器（把 evolutionator 的零件按原版顺序跑一遍并留痕） | 同上：它**不引入新行为**，只是把已对过地址的零件串起来读 | `docs/147` |
| `turnstate.rs` | 离线阶段转换、自动提交和胜负判据的兼容入口 | 重导出 `GraphwarGameState`，实时逻辑由原版同名管理器负责 | [阶段与胜负](../docs/06-verification.md#118-对局状态与胜负类型) |

## 界面模型和测试

开发库在各原模块内用 `include!` 引入以下文件。带 `player-build` 的库不编译它们。部分集成测试用 [support](../tests/support/) 单独引入同一份模型，实际调用的库仍按玩家配置编译。检查方法见[构建输入与测试](../docs/06-verification.md#330-界面测试和玩家库的边界)。

| 离线文件 | 用途 |
|---|---|
| `axis_drawer_model.rs`、`obstacle_drawer_model.rs` | 记录线段、纹理和绘制操作 |
| `campaign_level_diagnostics.rs`、`campaign_save_model.rs` | `campaign_model` 的离线关卡属性和存档辅助 |
| `campaign_control_harness.rs` | 脚本化文件和节点访问，保留真实控制器的解析与保存判据 |
| `live_runtime.rs` | 离线会话、受控时钟和按 ID 排序的位置快照 |
| `graphwar_function_input_model.rs`、`graphwar_function_input_buffer.rs` | 模拟编辑器及其字符缓冲 |
| `graphwar_nodes_model.rs` | 在无引擎节点上演练递归查找 |
| `graphwar_setup_control_model.rs`、`play_screen_model.rs` | 记录准备页和对局页的绑定、回调及逐帧状态 |
| `player_screen_offline.rs` | 无节点的档案和商品操作 |

## 与早期混装文件的区别

早期位于 `src/` 根目录的混装文件（原 `src/events.rs`、`src/game.rs`、`src/plane.rs`、`src/server.rs` 与 `src/graphwar_shot_calculator/settle.rs`）已随双区物理隔离迁入本目录，现对应 `re/scaffold/{events,offline_match,plane,server,shot_settle}.rs`；`src/` 根目录现严格仅保留 `lib.rs` 与 82 个原版扁平 `.rs` 模块文件（对照见 [`re/docs/02-module-map.md`](../docs/02-module-map.md)）。

## 依赖方向

`player-build` 不挂载本目录。开发库保留测试和离线驱动所需的接口。

* `events.rs` 复用 `graphwar_event.rs` 的事件编号。`protocol.rs`、`token.rs` 和 `plane.rs` 保留离线分析所需的转换和查询。

* `replay_store.rs` 在 `with_storage` 的调用范围内为当前线程上指定的录制器提供离线文件和保存时钟，注册、事件到达、自动保存判断与清空仍经过客户端和录制器。`replay_recorder_model.rs` 保留独立构造、缓冲检查和无引擎时的文件调用。`replay_reader_model.rs` 保留明文输入、错误分类、最大时刻等研究接口。

* `player_config_file.rs` 仅在开发构建重导出档案读写接口。档案状态、文本格式和实际 Godot I/O 位于原版同名模块。宿主接口不计入原版复原成果。

* `re/scaffold/re_meta/` 与各类 `*_diagnostics.rs` / `*_probe.rs` 仅供测试、自检与对拍使用，不计入原版复原分母。
