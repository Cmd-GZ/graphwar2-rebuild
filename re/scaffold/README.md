# `src/_scaffold/` 的文件归属

依据 [AGENTS.md §1.4](../../AGENTS.md)，自建桥接、工具与 Broker 服务端统一放在这里。
[Android 的 82 个模块](../../docs/coverage-matrix.tsv)决定 `src/` 根目录的文件名。
Windows DLL 还保留若干原版服务端入口。它们以原模块名在此登记，证据与自建模拟器分列，
也不改变 [Android 模块表](../../docs/02-module-map.md) 的分母。

## 逐文件

| 文件 | 是什么 | 为什么不在复原层 | 证据 / 说明 |
|---|---|---|---|
| `server_scope.rs` | 服务端随机流与接入计数 | 按线程和队列限定对拍参数，退出事件泵即恢复外层作用域 | [验证 §93](../../docs/06-verification.md#93-服务端连接表与逐流取时) |
| `receive_probe.rs` | 在指定队列派发时观察接收帧 | 实机统计与测试诊断，不占连接处理器的订阅环境 | [验证 §90](../../docs/06-verification.md#90-订阅捕获与机器人删除) |
| `lan_vbox_probe.rs` | 向未入树的控件提供离线房间样本 | Godot 自检接口，实际房间行仍由 `GraphwarLanVBox::update_game_list` 建立 | [验证 §71](../../docs/06-verification.md#71-房间列表的构造与点击入口) |
| `elf_math.rs` | Linux x86-64 glibc 的版本化数学符号 | 构建环境的 ABI 兼容层 | [原版求值器对照](../../docs/03-function-language.md) §7 |
| `gdext.rs` | GDExtension 入口（`gdext_rust_init`，唯一的动态导出符号） | 原版的入口在 Godot 模块侧，不在原版模块归属范围内 | 导出符号名是从 `.so` 里读出来的（`nm -D`），但**入口代码**本身无法归属到某个 `src/*.rs` |
| `gdext_class.rs` | `classdb_register_extension_class4` 等 ABI 封装 | 同上：注册动作不是游戏逻辑 | `docs/116-kernel-api.md` §3 |
| `capi.rs` | 对外 C ABI，供 Python `ctypes` 对拍 | 纯为验证而加，原版没有 | — |
| `api.rs` | 内核 → GDScript / JSON 的对外 API（`GW2Rebuild.path_calculate` …） | 原版把"给脚本用"这件事直接交给 Godot 模块反射，没有这一层 | `docs/108` §2.3、`docs/116`、`docs/138`（ODE 口径） |
| `player_config_file.rs` | 玩家档案的 FileAccess 接缝 trait | 自建测试/宿主接口，不是原版类型；真实 Godot I/O 尚待接入 | `docs/16-client.md` §26.4 |
| `protocol.rs` | 报文编解码装配层（`Frame` / `parse_message` / `emit_*`） | 原版没有同名模块：它的事件编解码分散在 `graphwar_event.rs` 与各 handler 里（我方还没按那些边界拆） | 线格式来自真实抓包：`docs/07`、`docs/33`、`fixtures/protocol*.jsonl` |
| `plane_events.rs` | 无场景的回放、网络探针记录三类障碍事件 | 实际场景在 `GraphwarPlane::ready` 注册三个回调 | `docs/06-verification.md` §72 |
| `broker_runtime.rs` | 目录线程的错误信息和帧统计 | 复原端诊断，连接与房间表由原版模块持有 | `docs/09-network.md` |
| `broker.rs` | 自建的房间目录模拟器 | 房主和浏览者共用监听器，供原有命令行实验使用 | [网络 §4](../../docs/09-network.md) |
| `server_broker_request_connection.rs` | Windows 目录浏览连接的服务端 | 该模块的客户端在 `src/` 根目录。PE 发送入口同址，读取节奏不同 | [验证 §131](../../docs/06-verification.md#131-目录浏览连接与系统统计) |
| `room_server_room_provider.rs` | Windows 房间提供端 | 补足空房、从末尾收房、重置、通告与心跳 | [验证 §133](../../docs/06-verification.md#133-提供端的房间数量和心跳) |
| `server_broker_http_handler.rs` | Windows 目录状态页 | 连接数与系统分组统计，仅在显式构造时监听 | [验证 §134](../../docs/06-verification.md#134-目录服务的状态页) |
| `server_broker_provider_connection.rs` | Windows 房间提供端和目录侧的连接 | 提供端发送，目录侧处理地址、更新、移除和心跳 | [验证 §132](../../docs/06-verification.md#132-目录中的房间提供端) |
| `server_broker_room_provider_handler.rs` | Windows 目录的提供端监听器 | 独立房间表、增量和完整列表 | [验证 §132](../../docs/06-verification.md#132-目录中的房间提供端) |
| `server_broker_room_request_handler.rs` | Windows 目录浏览连接的接收、轮询、发送和系统统计 | 具名方法由本地 PE 对拍，普通客户端不启动该服务 | [验证 §131](../../docs/06-verification.md#131-目录浏览连接与系统统计) |
| `rng.rs` | 运行时线程随机源与对拍固定流 | `rand` 0.8.5 与 `rand_chacha` 0.3.1 的适配 | [取数和换种子](../../docs/12-rng.md) |
| `replay_inflate.rs` | 手写 DEFLATE / gzip（RFC 1951/1952） | 原版用 `flate2`；保留可独立复核的解包实现 | `docs/133` §6 |
| `replaydiff.rs` | 回放**消息级**对拍器（工具） | 原版没有这种工具模块 | `docs/136` |
| `diffconv.rs` | 上一条的收敛层（模式感知预测 + 分歧归因） | 同上 | `docs/142` |
| `ai_explain.rs` | AI 决策链解释器（把 evolutionator 的零件按原版顺序跑一遍并留痕） | 同上：它**不引入新行为**，只是把已对过地址的零件串起来读 | `docs/147` |
| `turnstate.rs` | 离线阶段转换、自动提交和胜负判据的兼容入口 | 重导出 `GraphwarGameState`，实时逻辑由原版同名管理器负责 | [阶段与胜负](../../docs/06-verification.md#118-对局状态与胜负类型) |

## 与混装文件的区别

本目录的文件**每一个**整体都是我方自造；而 `src/events.rs` / `game.rs` / `plane.rs` /
`server.rs` 是**复原文件里混了多个原版模块**，它们留在 `src/` 根目录，
登记在 [`docs/02-module-map.md` §5](../../docs/02-module-map.md) 的"待拆分"表里。
两者不要混为一谈：前者是"原版没有"，后者是"原版有、我们还没拆干净"。

## 依赖方向

复原层**不**依赖本目录，本目录**可以**依赖复原层。唯一的例外需要单独说明：

* `graphwar_game_server.rs` / `game.rs` 等复原文件用 `crate::_scaffold::protocol` 产出报文字节
  —— 因为"把结构体写成线上 JSON"这一层的原版模块边界还没解，先用装配层顶着。
  这是一处**已知的桥接**，等 `graphwar_event.rs` 的 serde 边界拆出来就该去掉。

* `graphwar_player_config.rs` 暂用 `player_config_file::PlayerConfigFile` 隔离引擎接缝；档案状态与文本格式留在原版同名模块，trait 不计复原成果。
