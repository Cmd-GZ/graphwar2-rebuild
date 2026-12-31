# 09 · 联机架构、传输层、Broker 与大厅列表

本篇记录 Graphwar II 的网络传输层、连接握手与状态机、服务端循环、LAN 局域网广播、Global Broker 房间发现、大厅列表控件 `GraphwarLanVBox`，以及 `GraphwarBackend` 联机总控。

- 74 个事件与线格式字段表见 [`07-protocol.md`](07-protocol.md)
- 回合与结算逻辑见 [`14-turn.md`](14-turn.md)
- 地址如无特指均为 **ELF vaddr**（x86-64 Ghidra = vaddr + `0x100000`；arm64 来自未 strip 的 Android 2.0.60 `.symtab`）。

---

## 1. 传输层与帧格式

| 通道 | 协议 | 编码与分帧 | 默认端口 / 地址 | 证据等级 |
|---|---|---|---|---|
| 对局（Client ↔ Server） | TCP | `u16` 大端长度 + UTF-8 JSON（长度不含帧头） | 监听任意端口（`--server_port` 可指定；本机默认 `[::1]:<port>`） | 逐位 + 观测 |
| Global Broker | TCP | 与对局共用 `GraphwarStreamBuffer`（`u16` BE + JSON） | `--broker-address` 或 `GET https://graphwar.com/graphwar_II_ip.txt`（`42970` 是帮助中的示例端口） | 逐位 + 观测 |
| LAN 局域网发现 | UDP | 裸 9 字段 `GameInfo` JSON，无长度前缀（数据报边界） | IPv6 多播 `[ff02::1]:42968`（`0xA7D8`；旧记录 `55463` 系字节序写反） | 逐位 + 观测 |

### 1.1 `GraphwarStreamBuffer` 帧层语义

〔观测〕对局两端和 Broker 共用 `GraphwarStreamBuffer`。Linux 读写入口为 `0x3d86a0` 和 `0x3d89e0`，Android ARM64 为 `0x45c51c` 和 `0x45c818`。帧函数借用调用方保存的流。每次从 socket 前瞻，不维护跨帧字节队列。共享流的原版类型和退出路径见[验证 §244](06-verification.md#244-共享连接的存储与房间提供端退出)。跨端执行和抓包依据见[验证 §113](06-verification.md#113-事件帧收发与错误传递)。

| 时点 | 处理 | 已消费的输入 |
|---|---|---|
| 第一次 `peek(2)` | 0 字节报 `Connection Lost`，1 字节返回空，2 字节取大端长度 | 0 |
| 负载长度超过 4096 | 报 `Message too large` | 0 |
| 第二次 `peek(len + 2)` | 不足则返回空，包括本次看见 0 字节 | 0 |
| `read_exact(len + 2)` 成功 | 解码时跳过前缀。无效 UTF-8 或 JSON 会写诊断并返回空 | 整帧 |
| 前瞻或读满报错 | 保留读错误。`WouldBlock` 等待下一轮，其余硬错误由上层处理 | 前瞻不消费，读满过程中已读部分不回退 |

〔逐位〕负载长度只计算 JSON 的字节。2.0.60 入房握手前缀为 `00 45`。〔观测〕发送时先序列化，长度超过 65535 则不写，否则分别写满两字节前缀和正文，任何一段失败都返回 `Failed to write to tcp_stream.`。前瞻遇 `Interrupted` 直接返回，读满和写满则重试。读写上限不对称，能写出的长帧仍可能被接收方拒绝。

---

### 1.2 解码与派发边界

〔逐位〕传输层交给 `GraphwarEvent::deserialize` 的是去掉帧头的负载。两份原版均在这里检查 ID、排名、颜色分量、模式枚举和房间地址，详见[协议 §1.2](07-protocol.md#12-解码器接受的范围)。例如 `RankRequest.rank` 可缺省，负数会导致整条事件解码失败。房间地址在 JSON 内写成字符串，进入 LAN 或 broker 管理器时已经解析。内部主队列和暂存区均保存完整的 `GraphwarEvent`。发送回调直接借用出队事件，录制回调按需克隆，见[验证 §108](06-verification.md#108-共享事件队列与原样转发)。对局阶段、请求归属和权限判断另由各处理器负责。

## 2. 握手、版本校验与房间容量

### 2.1 连接准入（`NewConnectionRequest`）

客户端连接成功后发送首帧：

```json
{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}
```

- 版本号由 `make_new_connection_request_event`（arm64 `0x4693c0`）硬编码为 `"2.0"` 与 `"60"`〔逐位〕。
- Windows 2.0.60 DLL 指令核对证实：服务端准入仅比对 `major_version == "2.0"`（不拒绝不同 `minor_version`），同时房间总人数上限为 **10 人**〔逐位 / 观测〕。

### 2.2 握手状态同步的七类消息

〔观测〕下面列出空房样本的到达顺序。房间已有玩家时还会同步已有实体，不能从一段抓包推出所有散列种子下固定的回调顺序。

```text
1. NewConnection{connection_id}
2. TurnModeInfo{turn_mode}
3. GameStateInfo{game_state}
4. GameNameInfo{game_name}
5. AxisModeInfo{axis_mode}
6. FunctionModeInfo{function_mode}
7. TimeModeInfo{time_mode}
```

〔观测〕在空房控制输入中先后出现三种顺序。状态与房名来自同一回调，坐标轴、函数和计时模式来自另一回调，回合模式单独发布。完整顺序与原版订阅表的迭代顺序对照见[新连接的六条同步消息](06-verification.md#291-新连接的六条同步消息)。钟值读取、校时与所属连接检查见[上行派发](06-verification.md#292-上行派发与校时的临时句柄)。

### 2.3 连接归属与单播

〔观测〕服务端 `0x4509d1`、`0x450a2c` 注册 `NewConnection`(5) 和 `BotAdded`(10)。两者都经 `0x45ac70`、`0x3d21b0` 到 `0x45aab0`，按载荷 +8 的连接号查找流。命中时只向该连接写入，缺失时不发，写失败会入队 `ConnectionRemoved`(6)。其他玩家可以收到同一 Bot 的公开玩家资料，只有拥有者收到 10 并启动对应的计算。把 5 转发给旧连接会导致其重新认领别人的连接号。双客户端测试检查房主身份不变及只有一端驱动 Bot。原版路由与请求帧复跑见 [验证方法 §20](06-verification.md#20-客户端构造事件队列与连接路由)。

### 2.4 服务端读写与移除

〔观测〕服务端连接处理器在释放时先关监听器，再关闭连接表中的流。相对处理器本体，Windows x64 的监听器偏移为 8，另四份原件为 120。见[监听器的构造与清理](06-verification.md#799-服务端先关监听器再关已接入的流)。这项检查不改变普通读写失败的处理规则。

〔观测〕第三槽 `0x45b020` 每轮先接收新流，再逐流读完整帧，最后检查超时。接入时记录连接号、完整套接字地址与 IP 映射。能解码的入站事件才记最后收包 tick。流暂时无数据（`WouldBlock`）或只有半帧时，这个时间不变。`TickRequest` 的回复直接写请求流。一次写回复失败未产生移除。37 项广播发给连接表里的所有流，含未完成握手的流。`0x45a560` 转发失败则排入移除。`0x45a7b0` 尝试向目标发送 6 后移除流、时间与地址记录。写 6 也失败时可以再次排入 6，流只关闭一次。

〔观测〕[三处移除通知](06-verification.md#951-连接处理器的三处移除通知)分别来自超时、单发写失败和广播写失败。上次收包为 tick 20，单连接检查开启且没有新帧时，620 尚未排入，621 排入一次。移除回调内写 6 失败走单发路径。

〔观测〕`0x45b579` 的条件是连接数大于一，或第 3 槽数据 +126 的开关为真。它扫描收包时间表，判据为 `now > last.wrapping_add(600)`。连接数和计时记录数可以不同。例如两个连接中只有一个发过包，仍检查这个连接。普通内嵌服单连接不查。时间以服务器的 32 位 tick 计，回绕附近不能改写成先减后比较。开关传递链可从 Android `0x406c88`、`0x482ce4`、`0x482dcc` 和 Linux `0x4504de..0x4504f6`、`0x522aa3` 追踪。

〔观测〕封禁请求的回调 `0x45ad30` 在目标地址已知且与房主地址不同的情况下插入 IP 集合。两连接只差端口会被当成同址。直接投递给回调且房主记录缺失的实验仍会插入目标地址，这不能说明常规上行会通过权限检查。移除连接保留封禁，`0x45a6b0` 清空封禁且保留现有连接映射。新握手被拒时收到 `You have been kicked.`。复跑见 [验证方法 §24](06-verification.md#24-服务端装配与连接生命周期)。

---

### 2.5 服务端时钟与控制命令

〔观测〕Linux `0x4500c0` 在首拍处理 `Setup` 和网络事件。上报端口和写出房间快照分属两步。服务器追赶时间时每拍处理一次队列，追完后才从本机通道读控制命令。改名和重置排入的通知通常等到下一拍，也可能在停止时派发。`reset_modes` 清零 tick 编号，保留累计时间及已登记的回合上限。完整的两次读钟与停机顺序见 [验证 §38](06-verification.md#38-服务端线程与时钟)。

〔观测〕停服时的移除分两步。状态管理器收集当前玩家编号并逐个排入移除事件。线程释放状态管理器的独占借用后，才将这些事件、尚未处理的命令通知和后续递归事件一起派发。见 [多玩家停服与借用](06-verification.md#173-房主停止时收集玩家与排空事件)。

## 3. 客户端连接状态机与 `GraphwarBackend`

### 3.1 `GraphwarClientConnectionHandler`

- 〔观测〕连接在 `+0x30` 保存 `Arc<Mutex<Option<TcpStream>>>`。主动断开时先在锁内关流，重复断开不再关闭。仍连接时释放最后一个句柄也会关流。两种路径的实测范围见[验证 §244](06-verification.md#244-共享连接的存储与房间提供端退出)。
- **4 状态枚举**（`ConnectionState`，1 字节，位于 `Arc<Mutex<_>>` 的 `+0x15`，与 8 态 `GraphwarGameState` 独立）〔观测〕：
  - `0 Disconnected`（`disconnect()` 写）
  - `1 Connecting`（`connect()` 起线程前写）
  - `2 Connected`（TCP 连接并 `set_nonblocking` 后写，arm64 `0x48de18`）
  - `3 Failed`（`connect_timeout` 失败后写，arm64 `0x48dd24`）
- **单次触发闩锁**（`self+0x68`）。〔观测〕`connect()` 清零。`tick()` 首次见到传输状态 2 或 3 时先置闩锁，若有线程句柄则取走并等待。等待正常返回后，状态 2 先独占借用队列，再构造并入队 `NewConnectionRequest`。状态 3 将游戏状态置为 `7 (Disconnected)`。见[验证 §954](06-verification.md#954-客户端登记订阅和接收连接结果)和[重试对照](06-verification.md#955-同一客户端建连失败后重试)。
- 〔观测〕`connect_timeout = 30 s`（arm64 `0x48dccc`）限定 TCP 建连。客户端在连接后和每 60 tick 发送 `TickRequest` 作校时（Linux `0x519630`、`0x519840`）。这条消息与 broker 的 `GameHeartbeat` 用途不同。读流暂时无数据时本轮结束，读失败、写失败以及主动断开的处理见 §2.4 与 `graphwar_client_connection_handler.rs`。
- **事件订阅（26 条）**。〔观测〕依次为 `connected_to_server_event`、`tick_event` 和 24 条上行事件，其中包括 `functions_calculated_event`。〔逐位〕`fixtures/client_request_truth.jsonl` 对照 96 个转发帧和 1 个主动断开帧，覆盖部分写、空串、中文及 JSON 转义。
- **地址解析限制**：直连调用 `SocketAddr::from_str`，**仅接受 `IP:port` 字面量（不含 DNS 解析）**；本机建房固定连接 IPv6 环回 `[::1]:<port>`〔观测〕。

〔观测〕原版的 112 B 连接对象分别保存握手标志与 ID、连接线程结果和一次性闩锁。`0x459f20` 看见线程成功或失败时先置闩锁，再取走线程句柄。成功入队握手请求，失败只把游戏置为断开一次。`0x459950` 要等 `ConnectedToServer` 出队才写 ID。`TickRequest` 和 `NewPlayerRequest` 分别由两个订阅者发出，原版两种次序都出现过。

〔观测〕`0x45a054` 尝试获取流锁。每个完整事件先在锁内经 `0x45a13f → 0x3e2830` 分发，再读下一帧。返回本地队列的事件等当前回调结束后才出队。半包保留字节，坏 JSON、非法 UTF-8 和空正文会消费该帧并结束当轮读取，下一帧留待后续 tick。`TickReply` 只在许可的阶段改当前 tick，原版记录的累计时间和基准时刻未随之重置。

| 情况 | 当次可见结果〔观测〕 |
|---|---|
| 线程建连失败 | 连接状态为 3，首次处理后游戏状态为 7，后续 tick 不重复通知 |
| 尚未握手时 EOF 或转发写失败 | 不合成本地断线事件 |
| 已握手后 EOF、超长前缀或转发写失败 | `0x45a19c` 或 `0x459735` 当场分发带本机连接 ID、空原因的 `ConnectionRemoved`。游戏状态变为 7，传输状态仍为 2，流仍在。持续 EOF 可重复通知 |
| 服务端发来带原因的断线事件 | 当场写入原因，仍继续读取同一批中的下一帧。后续 EOF 合成的空原因可覆盖旧原因 |
| 主动 `disconnect` | 已握手时先试写断线帧，忽略写失败，再清流、将传输状态置 0。握手标志与 ID 保留到下一次确认覆盖 |

〔观测〕按实际登记顺序，已连接、tick、转发的 Linux 回调体分别为 `0x4599d0`、`0x459990`、`0x4599b0`，与 ARM64 `0x48afec`、`0x48b01c`、`0x48afbc` 的函数指针目标吻合。`0x438880` 是连接线程。复跑见 [验证方法 §27](06-verification.md#27-客户端建连与同步收包)。

〔观测〕[建连与断开](06-verification.md#267-连接入口的借用范围与线程捕获)先归还模块表的共享借用，再独占连接处理器。服务端[移除连接与封禁](06-verification.md#268-断线回调与封禁借用)先尝试转发移除原因，再关流并清除记录。封禁时读取玩家和房主两项地址，仅在目标地址存在且与房主不同的分支独占写入。

### 3.2 `GraphwarBackend`（18 个方法）与按钮动作

〔观测〕`GraphwarBackend` 控制会话。在 Linux 和 Android 上，原版 LAN 广播器位于 `+0x110`，玩家配置和持久订阅表在 `+0x1d0/+0x1d8`。`+0x1e0` 内联客户端的最后一个字段 `+0x220` 是模块容器的 Rc。Broker 槽从 `+0x228` 开始。复原端已在同一槽内装入战役、房间或回放客户端，Broker 也已按原版内联，处理器内部的字段位置见 §4.2。前缀依次为播放器 `+0`、服务端 `+0x60`、函数文本 `+0xe0` 和房名 `+0xf8`。原版 `+0 == 2` 和 `+0x60 == 4` 分别表示播放器、服务端为空。复原端从 `+0x260` 起另有宿主字段。Windows x64 从同一位置 `+0x110` 内联 200 字节的广播器，后续各槽相对 ELF 顺延 8 字节，见[Windows 布局](06-verification.md#130-房间命令与快照读取)。
- 〔观测〕每帧 `process()`（arm64 `0x407ef0`）先在有客户端时推进已安装的播放器，再更新客户端。只有 LAN、服务端和客户端同时存在且更新后处于 Setup，才会尝试读取端口并同步房间。LAN 和 Broker 各自存在就会轮询，未刷新时仍可能广播旧房间。见[验证 §180](06-verification.md#180-后端单帧与房间字段的借用范围)。
- `GraphwarRootNode::process_button_pressed` 中的关键联机按钮流〔观测〕：
  - `create_game`（arm64 `0x3a9770`）：`start_server` + `start_client_to_local_server`（普通 Create 路径不激活 broker room provider，见 Windows 核对 `fixtures/windows_provider_activation.json`）；
  - `exit_lan_lobby`（arm64 `0x3a9520`）：`stop_lan_broadcaster` + `stop_server_broker_handler`；
  - `ok_disconnected`（arm64 `0x3a9484`）：`stop_client` + `stop_server`。

〔观测〕`0x515590` 与 `0x5159a0` 均先装录制器再连接。安装客户端后重订阅，本机路径还将房名重置为 `Graphwar Game` 并在队尾追加 22。两条路径都保留后端原有的回放槽。`0x5147f0` 停客户端时也清除播放器。手动和列表入房的两个调用点均直接启动远端客户端，退出和断线确认另行清理。见[入房的两条路径](06-verification.md#114-手动与列表入房)。用旧播放器仍在的受控输入区分两种操作，见[验证 §33](06-verification.md#33-后端订阅与客户端替换)。

〔观测〕开房和战役共用一次端口回报。`0x5148a0` 先构造 `GraphwarGameServer`、启动线程再安装。端口由工作线程实际绑定后经 `Result<u16, String>` 发回，主线程用 `0x44f2b0` 消费并缓存。成功后本机客户端连接 `[::1]:<已绑定端口>`，房间广播也从同一缓存读取。`0x5147b0` 在等待玩家时允许客户端推进，再把关卡键原样传给服务端。战役回放首条房名仍为 `Graphwar Game`，此后才出现两次关卡名，见[21 关实录](06-verification.md#174-战役房名与服务线程的启动闭包)。对象偏移见[本机服务端](06-verification.md#51-本机服务端与房间广播)。

〔观测〕同一服务端对象直接停服后仍能读到原来的缓存端口，再次启动时才清空。命令通道断开只结束本次收取，工作线程仍会轮询。关房需显式停服。该通道是本进程内的控制通道，与远端玩家断线无关。收到 `stop` 仍会取完队列内后续命令，并做本轮等待判断。见[重启与关房](06-verification.md#233-本机服务端重启与关房)及[时钟和命令次序](06-verification.md#945-服务线程的时钟借用与房名前缀)。

〔观测〕客户端发布 LAN 广播时从本机客户端读房间信息（Linux `0x515e22`）。服务端另有一套共享快照。Windows 房间提供端用 `get_game_info(true)` 保留更新标志，在 `0xe8e71` 发现更新后才用 `get_game_info(false)` 消费。改名命令先写调用方的请求名，再排队给工作线程。请求名、服务端快照和本机客户端看到的房名在传递过程中可以不同。见[房间命令与快照读取](06-verification.md#130-房间命令与快照读取)。

### 3.3 两个远端处理器的方向与分派边界

两个方法名描述的是**事件来自哪一端**，不是方法运行在哪一端〔观测〕。`handle_client_remote_event`（Linux `0x3dee00`）由服务端连接循环在 `0x45b480` / `0x45b4fd` 调用；`handle_server_remote_event`（`0x3e2830`）则由客户端连接循环（如 `0x45a13f` / `0x45a19c`）及回放路径调用。

| 方法 / 运行侧 | 跳表与索引 | 74 种事件的入口分布 | 证据等级 |
|---|---|---|---|
| `handle_client_remote_event` / 服务端 | `0x1bea60[tag-1]`；索引上界由 `0x3dee46 cmp r8,0x45` 确定，恰好 70 格 | 25 个事件进入专用分支；49 个进入 `0x3e00e1` 诊断默认分支 | 观测 |
| `handle_server_remote_event` / 客户端、回放 | `0x1beda8[tag-2]`；`0x3e286b cmp r12,0x45`，恰好 70 格 | 41 个事件进入专用分支；33 个进入 `0x3e4267` 诊断默认分支 | 观测 |

逐事件入口和首基本块中的第一个调用点见 [`fixtures/remote_dispatch_entries.tsv`](../fixtures/remote_dispatch_entries.tsv)。名字直接取原版 serde `VARIANTS` 重定位表 `0x961608`，不以我方枚举或分派代码作真值。复跑 `.reference/venv/bin/python re/tools/remote_dispatch_audit.py --check`，在原版机器码上分别执行两侧 74 种 tag 前缀，并检查 6 组非负 `GameInfo` niche 编码，共 154 组入口探测；另有 2 个索引偏移反面对照。

这里**只验收到达哪个分支**，在执行 manager 或日志之前停止；不证明载荷校验、权限、发布顺序或完整处理器已复原。默认分支包含 “can't handle event” 诊断，不能称为静默忽略。非负首字在两个入口都被归一化为 tag 62（`GameInfo`）；探测使用首字构造，不把它当作完整合法 `Event`。

已独立核对的一个后续分支是 `LockRequest`（68）：入口 `0x3df1bf` 从事件 `+8` 读布尔，`0x3df1d8` 调 `is_leader(connection_id)`；失败跳公共收尾，成功经 `0x46c7c0` 取 GSM，再由 `0x3df21b` 的 GOT 槽 `0x9bb058 → 0x477fa0` 调 `set_lock`〔观测〕。这条权限路径不应从现有客户端广播 `dispatch` 推导。

〔观测〕上行与下行入口都直接匹配 `GraphwarEvent`。Linux 两个分派入口和 `is_leader` 均已有同类型同名 F1 落点。网络与回放共用下行分派，解码和空值的跨端对照见[验证 §111](06-verification.md#111-各端事件解码与空值)。完整事件的 82 个默认分支、房主判定与错误路径见[验证 §110](06-verification.md#110-远端事件与房主判定)。静态入口指认不能证明所有专用分支的行为。

〔观测〕服务端通过模块弱引用获取玩家管理器。空表无房主，有玩家时取玩家表中最小的无符号连接号。同一连接上的玩家共用这个判断。上行 `LockRequest` 传入的是发送连接号。准备页的本地按钮状态另外检查本地玩家列表，见[验证 §74](06-verification.md#74-准备页的房主聊天与房名)。

---

## 4. LAN 发现、Global Broker 与命令行参数

### 4.1 LAN 局域网广播（`graphwar_lan_broadcaster_v6`）

〔观测〕点击 Battle 后，Linux 原版和复原端才绑定 `[::]:42968`。指定 `-- --broadcast-port 43000` 或 `-- --broadcast-port=43000` 可改用同一个自选端口。端口放在引擎分隔符前时，两侧仍用 42968。多台设备需要使用相同的广播端口。

〔逐位〕Linux `0x4572c0` 与 Android `0x3ddeb4` 写入的 `GameInfo` 带游戏地址 `[::1]:<TCP 端口>`。目标组播地址为 `[ff02::1]:<UDP 端口>`。从创建广播器或上次尝试发送算起，严格超过 1 秒且已有本机房间信息才发送。发送失败也更新时间。一个数据报中仅含九字段 JSON，发送端没有换行，接收端允许 JSON 尾随空白。

〔观测〕Linux `0x457865` 与 Android `0x3de3b8` 每轮尝试一次 `recv_from`，缓冲为 1000 字节。成功解码后以原始 UDP 发送地址为键。用于连接的地址从这个键复制，**仅将端口换成广播里的游戏端口**。例如来自 `[fe80::1%7]:42968` 的广播写着 `[::1]:35245`，则 Join 连接 `[fe80::1%7]:35245`。IPv6 的 `flowinfo` 和 `scope_id` 都保留，IPv4 映射地址与原生 IPv4 地址可同时作为不同键存在。收到有效更新时先插入再清理。无数据或解析失败也会检查过期时间。每个桶独立读取时钟，满 10 秒移除。检查广播间隔时另取当前时刻。两处以 `Instant` 相减，见[安装与过期检查](06-verification.md#794-局域网广播器的安装与套接字替换)和[闭包与时钟](06-verification.md#890-局域网房间过期检查属于哪个方法)。Windows `0x18019137b..0x180191454` 另有地址改写的指令观测。

〔观测〕后端只向空槽安装。玩家版完成绑定后不再查询本地地址。停止时先关套接字，再释放缓存和本地房间信息，见[广播器退出](06-verification.md#795-关闭广播器和释放错误的时点)。绑定失败也会安装无套接字的广播器，原版不自动切换到 IPv4。加组失败仍尝试设非阻塞。接收时 `WouldBlock` 继续清表与发送，其他错误关闭套接字且本轮直接返回。无套接字时不更新，退出大厅后再进入才能重试。见[局域网实测](06-verification.md#50-局域网广播器与大厅端口)。

〔观测〕Linux `0x515e22..0x5160d5` 和 Android `0x407f4c..0x4081a4` 在客户端本帧更新之后刷新广播内容。服务端和客户端同时存在、状态为 Setup 且能取得端口时，读取最新人数、模式、锁定状态和房名。空房名保留。任一条件不满足只跳过这次写入，已缓存的上次内容仍可在本轮发送。房主退出准备页或对局回到大厅后仍有发送最后一份 `Setup` 记录的尝试，直到离开大厅释放广播器。参见[房主回到大厅后的广播记录](06-verification.md#163-房主回到大厅后的广播记录)。

### 4.2 Global Broker （`graphwar_server_broker_handler` & `server_broker_request_connection`）

〔观测〕进入 Battle 时，`GraphwarBackend` 仅在槽为空时安装处理器（Android `0x4077d0`）。原版工作线程从 Linux `0x437ce0`、Android `0x48e130` 开始。显式地址直接进入 TCP 建连。未指定地址时，Linux `0x437cff` 调用 `0x4581d0`。

| 步骤 | Linux | 其他构建 |
|---|---|---|
| `reqwest::blocking::get` 读取 `https://graphwar.com/graphwar_II_ip.txt` | `0x4581e1..0x4581f5` | Android `0x48e178`，Windows `0x180185135` |
| `Response::text` | `0x4582ea`，经 `0x9bbd50` 到 `0x52f450` | Android `0x48e258`，Windows `0x180185254` |
| 去首尾空白，再按整个字符串解析 `SocketAddr` | `0x4583e5 → 0x502700`，`0x4583f0 → 0x92eaf0` | Windows `0x180185361`、`0x180185371` |
| `TcpStream::connect_timeout`，60 秒 | `0x437d40..0x437d4a` | Android `0x48e350`，Windows `0x1801854bc` |

〔观测〕取址失败时 `0x437d04..0x437d0a` 跳到 `0x43802a` 结束线程。`127.0.0.1:8080` 的两个 Android 解析点 `0x487fe8`、`0x4880e0` 属于 `GraphwarEventHandler::subscribe_to_event`（`0x486bc8`）的示例事件。`user://local_ip.config` 记录[本机 IP 探测是否异常退出](10-campaign.md#23-userlocal_ipconfig)。两者都没有参与这里的重试。

〔观测〕失败消息写到标准输出。源码行 83 表示请求失败，78 表示响应正文读取失败，两者都打印 `Failed to get global server address.`。行 73 表示解析失败，输出保留未裁切的响应原文，可能包含换行。行 62 的建连失败只打印目标地址。两端实测中这些消息未写入 `/log`。详见[验证 §100](06-verification.md#100-目录取址和启动参数)。

〔逐位〕Linux 首帧为 `00 35` 和 53 字节 `{"VersionInfo":{"version":"2.0.60","system":"linux"}}`。〔观测〕Linux `0x437ef8` 写帧后把连接交给共享槽，Windows `0x180185667..0x18018566e` 写入的是 `windows`。连接线程到此结束，后续由大厅驱动非阻塞读取。

〔观测〕`GameInfo` 只有处于 `Setup` 时才按 `GameInfo.address` 插入或覆盖。其余七种状态和 `GameRemoved` 都按地址移除。断线清表。Android `0x48a3f4`、Windows `0x18017ff24` 检查状态，`0x48a1f8`、`0x18017fbf5` 处理连接失败。Linux 原版执行了全部八种状态。未观测到客户端按房间年龄淘汰 Global 记录。
〔观测〕原版后端在 Linux / Android `+0x228`、Windows x64 `+0x230` 内联 56 字节的处理器，只有首字为零时才装入。首字是连接的共享指针，其后 48 字节为房间表。线程建连期间重复启动不会另发请求。离开大厅在锁内关闭已有连接，再释放处理器。仍在运行的线程可完成版本握手，最终释放旧连接。它无法访问新处理器的表或连接。

〔观测〕Linux `0x4589e1 → 0x3e5a80` 和 Android `0x48a150 → 0x3ea0cc` 读取一批事件。半帧保留在 TCP 缓冲区。无法解码的完整帧会被消费，后续帧留到下一轮。遇到 EOF 等硬错误时，连同这轮读取的完整事件一起丢弃，清空房间表。Linux 原版单轮实收 132 条完整事件，无复原端原先的 128 条截断。硬错误分支 `0x3e5c6c` 向标准输出写入 `server_broker_request_connection.rs:100` 的错误信息。目录端关闭时可见 `Connection Lost`，未进入 `/log`。

〔观测〕原版目录客户端只接收房间信息和移除事件。模拟下行 `GameHeartbeat` 命中未预期变体的断言分支。玩家版现在也在此中断本批，只有开发构建保留诊断统计并继续处理。原版 Linux 在替代报告钩子的离线实验中由扩展回调捕获，实际运行时的最终结果未定。见[目录帧边界](06-verification.md#317-后端与两个房间目录的返回区)和[异常处理](06-verification.md#796-目录客户端遇到意外事件)。房主上行属于另一套提供端连接，此处没有验证其线上心跳。详见[双端执行记录](06-verification.md#49-房间目录的连接与查表)。

〔观测〕Windows DLL 内另有目录服务端。`ServerBrokerRoomRequestHandler` 接收浏览连接时分配 ID，先后上报的 `VersionInfo` 在同一 ID 上覆盖。统计按 `system` 聚合，已连接但未上报版本的浏览者也能收到事件。每次 `process` 对每人只取一帧，写失败或读到断线时一并移除版本和连接。实例和多连接短写见[目录浏览连接与系统统计](06-verification.md#131-目录浏览连接与系统统计)。这些方法仅供显式调用。普通玩家启动游戏不会运行此处理器。仓库早期的 `_scaffold/broker.rs` 模拟器把浏览者和房主放在同一监听器上，和这条原版路径分开使用。

〔观测〕Windows 的[目录状态页](06-verification.md#134-目录服务的状态页)只在 URL 恰为 `/graphwar_status` 时返回文本。前两行分别统计提供端和浏览者的连接数，后面按浏览者上报的系统分组。尚未上报者只计入总数，因此分组之和可以小于浏览连接数。它与读取本机日志的 `/log` 分属不同处理器，线上部署情况未知。

〔观测〕Windows 2.0.60 提供端处理器为每条连接维护独立的房间表。收到 `GameInfo` 时以房间地址覆盖，收到 `GameRemoved` 时按地址移除。两者的 `::1` 均替换成提供端连接的来源 IP，保留上报的房间端口。提供端即使上报非 `Setup` 的房间，目录层也会保存和转交，浏览客户端才按状态过滤。

〔观测〕移除没有士兵的玩家时，若房间发布回调先于玩家删除回调，Global 列表可能多显示一人。每 300 tick 的检查和目录心跳均不补写人数。切换坐标模式或接入新连接可触发刷新。保留士兵的对照中，后续士兵移除通知已校正人数。见[房间线程、目录与列表控件对照](06-verification.md#946-移除零兵玩家后global-房间人数什么时候刷新)。

〔观测〕提供端连接只由 `GameHeartbeat` 刷新计时。读到半帧或暂时无数据时，如果距初始化或最近一次已处理的心跳超过 60 秒，目录会移除该连接。此时每个仍登记的房间产生一条 `GameRemoved`。详见[提供端连接的 16 步对照](06-verification.md#132-目录中的房间提供端)。该窗口不适用于目录浏览连接、对局连接或 LAN 广播。

〔观测〕Windows 的 [RoomServerRoomProvider](06-verification.md#133-提供端的房间数量和心跳) 按人数为零的房间数补房，受房间总数上限约束。空房过多时从末尾收房，尾房有人则保留前面的空房。无人房间的名称、四种模式或锁定状态与默认值不符时，提供端先发重置命令，再遍历有更新的房间。可选通告 IP 会替换两种事件中的 IP，保留房间端口。提供端析构时会按数组顺序逐一停止房间，原版无工作线程时的执行见[验证 §244](06-verification.md#244-共享连接的存储与房间提供端退出)。

〔逐位〕房间移除写失败会保留该房间，房间更新写失败会消耗当前房间的更新标志，两者都会中断当次轮询。正常走到末尾时，相距上次计时严格超过 10 秒才发送 `GameHeartbeat`，写入失败也已重置计时。该阈值与目录侧的 60 秒过期条件分别计算。

- **房间名来源**：`US Room 1/2/3` 等全球房间名不在二进制或 `.pck` 中，均由官方 broker 运行时下发〔观测〕。

〔观测〕`GraphwarRootNode::user_args`（Android `0x3ab2bc`）保留首个 `--` 后的参数。`broker_address` 是字段名，帮助页列出 `--broker-address`。五个选项都能用下划线别名，重复会导致整组回退。两端实测见[启动参数](06-verification.md#60-启动参数与崩溃报告)。原版 Linux 2.0.60 的 `-- --help` 给出 `--broadcast-port` 默认 42968、`--logger-port` 默认 46868、`--server-port` 省略时由系统分配。前两个字段在填入默认值后必须有值，玩家可以省略这两个参数。五项字段的槽地址见 `fixtures/user_args_table.tsv`。目录、广播和本机服务端的按钮接线分别见[§47](06-verification.md#47-global-房间列表与启动参数)、[§50](06-verification.md#50-局域网广播器与大厅端口) 和 [§51](06-verification.md#51-本机服务端与房间广播)。

〔观测〕收到 `ConnectionRemoved` 会把断线原因的 `Option<String>` 调试表示写到标准输出。未提供原因时，弹窗显示默认文案。提供空字符串时，弹窗保留空串。两条方向错误的事件在房间和回放中也各有一行诊断。这些行没有进入下述 HTTP 日志。见[网络诊断对照](06-verification.md#99-网络诊断与格式化入口)。

〔观测〕即使未开房或关闭目录发现，根节点仍会启动独立的 [HTTP 日志服务](06-verification.md#95-调试日志和线程本地槽)。原版与复原端都在全部 IPv4 接口上监听，首选端口不可用时重试端口 0。每次读取 `/log` 都可能返回含路径的完整进程内日志，未见鉴权。防火墙需考虑动态端口。

---

## 5. 大厅房间列表控件（`GraphwarLanVBox`）

`GraphwarLanVBox`（基类 `VBoxContainer`，`process` x86 `0x4f90b0` / arm64 `0x450c20`，结构大小 `0x70`）不订阅事件总线，而是**每帧将房间表投影为行节点**〔观测〕：

1. 排空内部 `mpmc` 通道（`Receiver<SocketAddr>`），每个地址经 `GraphwarRootNode::process_join_button_pressed` 交给 `start_client_to_remote_server`。Windows 独立方法与五个映像内的调用点见[验证 §114](06-verification.md#114-手动与列表入房)。同一地址连续投递两次会进入两次连接入口。
2. 若 `!is_visible_in_tree()` 则提前返回。
3. 依 `show_global`（`+0x68`，默认 `false` = Local）读取 `GraphwarLanBroadcasterV6` 或 `GraphwarServerBrokerHandler` 的房间表。
4. 按 `SocketAddr` 缓存复用 `res://game_room_entry.tscn` 行节点（不整页重建、**不排序**），更新 7 个按名查找的子节点：`JoinButton`、`RoomName`、`PlayerCount`（格式 `"  {n}  "` 前后各补 2 空格）、`AxisModeButton`、`FunctionModeButton`、`TurnModeButton`、`TimeModeButton`；`locked == true` 时置 `JoinButton.disabled = true`。
5. 缺少当前处理器时保留旧行并返回。处理器存在时遍历已有行，源表 `get_game_info` 已查不到的地址会 `queue_free` 并移除。
6. 点击 `JoinButton` 时，Linux `0x4f01c0` 与 Android `0x449124` 都先查 LAN，只有未命中才查 Global。优先级与当前显示的页签无关。LAN 桶为 120 字节，Global 桶为 104 字节，两者都返回桶内 `+32` 的记录。投递的是记录中的地址。人为写入内存地址标签 2 时不投递。两端原版均拒绝缺少地址、地址为空串或 `null` 的 `GameInfo` 报文。构造、目录、点击和历史版本见[验证 §71](06-verification.md#71-房间列表的构造与点击入口)。

〔观测〕`GraphwarLobbyControl` 在构造时选 Local。此后两枚按钮都先写 Local 再写 Global 的选中状态，然后比较列表的 `+0x68`。只有来源变化才写入并释放已有房间行。Linux 写入点为 `0x3ef67b / 0x3ef84b`，Android 为 `0x423880 / 0x423bc0`。重按同一来源会保留房间行。构造、回调和行表的双端实测见 [验证 §55](06-verification.md#55-大厅控制器与房间来源)。

---

## 6. 我方服务端、Broker 与协议实现

- **`re/scaffold/protocol.rs`**：完整 74 事件线格式编解码与 `Frame`（`u16` BE + JSON）。
- [本机房间](../../src/graphwar_game_server.rs)从 `GraphwarGameServer::start` 进入 `game_server_thread`，负责端口回报、20 个管理器与 60 Hz 的事件循环。普通启动与发给测试的统计分开，见[命令与退出](06-verification.md#175-普通房间的命令释放与房间信息访问)。
- [独立单连接模拟器](../scaffold/serve_match.rs)配合 `re/scaffold/offline_match.rs` 支持顺回合、同时回合、`Match::fire_batch` 和 AI 进化。入口为 `re/examples/serve_match.rs`，验收见 `re/tests/server_match.rs`。复原客户端开房直接运行本机房间。
- `re/scaffold/server_broker_*.rs`（注：`ServerBrokerRequestConnectionServer` 已迁入 `src/server_broker_request_connection.rs`）与 `re/scaffold/room_server_room_provider.rs` 分别复原 Windows 目录的收发及房间提供端的管理逻辑，见 `re/tests/windows_broker_truth.rs`。`re/examples/serve_broker.rs` 启动的是独立的本地模拟器 `re/scaffold/broker.rs`，见 `re/tests/broker.rs`。
- 〔观测〕Windows 两份 DLL 均能从界面追到浏览客户端的连接和轮询。没有在所查来边中辨认出游戏启动目录服务端的路径。调用范围见[两版 Windows 上层](06-verification.md#782-谁在驱动房间目录)和[其他四份客户端](06-verification.md#783-四份非-windows-库中的目录请求路径)。〔未知〕独立宿主如何安排全量同步与广播。[房间名的三份存储](06-verification.md#784-发布房间时的三份名字和超时边界)只在处理器层核验。
- **`src/graphwar_lan_vbox.rs`、`src/graphwar_client_connection_handler.rs`、`src/graphwar_backend.rs`、`src/graphwar_stream_buffer.rs`、`src/graphwar_lan_broadcaster_v6.rs`、`src/graphwar_server_broker_handler.rs`**：对应原版模块的状态机、活体非阻塞 UDP LAN / TCP Broker 收发及 `GraphwarBackend` 接线实现（环回 UDP/TCP 与 `LanVBoxCore` 验收见 `re/tests/lan_broker_live_truth.rs`）。

### 6.1 联机房的结算权与挖洞

〔观测〕[三端同步执行](06-verification.md#279-联机房的结算和第二次挖洞)中，每个客户端算完后发 `FunctionsCalculated`。服务端等到最后一个确认，在该回调内执行结算并排入 `QueueDestroyObstacle` 和 `EffectInfo`。客户端自行处理已排队的挖洞。若服务器的 `DestroyObstacle` 在本地已挖完后才到，客户端还能再挖一次。不能用本地挖洞次数反推服务端重复结算。

---

## 7. 仍未确定项

1. 〔未知〕官方目录线上部署版本、房间配置和实际心跳间隔仍待取证。Windows DLL 的 [发送](06-verification.md#133-提供端的房间数量和心跳) 和 [过期判断](06-verification.md#132-目录中的房间提供端) 均在本地执行。
2. 〔未知〕真实联机中，挖洞到期与服务端通知的先后分布，以及其他弹道二次挖洞是否会导致空实翻转。
3. 〔观测〕早期用游戏协议直连 `0.0.0.0:46868` 未获应答。已在原版和复原端确认该端口默认提供 HTTP 调试日志。对局首帧应从当局公布的游戏监听端口取样。
