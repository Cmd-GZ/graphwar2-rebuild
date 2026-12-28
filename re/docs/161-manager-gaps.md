# 161 · 22 个 Manager 槽位接线台账与剩余缺口

`GraphwarGameClient::new`（x86 `0x517690`）在模块容器中按固定顺序注册 **22 个 manager**。本篇记录这 22 个槽位的当前接线档位、原版指令级订阅/发布依据，以及各槽位剩余的零星行为缺口。

- 槽位注册顺序与全模块清单见 [`02-module-map.md`](02-module-map.md)
- 槽位装配台账位于 `re/scaffold/root_wiring.rs`，对应验证脚本为 `client/tools/assemble_check.gd`；Wave 2–4 的活体运行时还涉及 `src/graphwar_game_client.rs`、`src/graphwar_game_server.rs` 与 `src/graphwar_remote_event_handler.rs`，不能仅凭旧装配档位判断当前业务链是否存在。
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

### 服务端的独立装配

〔观测〕第 3 槽的 43 条订阅落在 7 张表、6 对不同入口。原版 `0x45acd0 → 0x3d2a70 → 0x45b020` 和复原端均经 `WeakCaller::call_0` 调用无参 `tick`。每个闭包只捕获自身弱引用，见[回调核验](06-verification.md#85-服务端和界面的弱引用回调)和[逐流取时](06-verification.md#93-服务端连接表与逐流取时)。

〔观测〕服务端从 `0x4500c0` 注册 20 个具体类型、79 个管理器订阅和 9 个房间信息订阅。第 1 槽是时钟，第 2 槽是 `GraphwarBanList`，第 3 槽是 `GraphwarServerConnectionHandler`，与客户端相同编号的类型须按角色区分。连接管理器的 43 项订阅包括 37 项广播。房间信息闭包从该槽读本地监听端口，锁位从第 7 槽读。端口上报时初始状态仍在队列，服务端线程的时钟、控制命令和停机次序见 [验证 §38](06-verification.md#38-服务端线程与时钟)。逐项登记、真机指令对照和复跑命令见 [验证方法 §24](06-verification.md#24-服务端装配与连接生命周期)。

〔观测〕第 2 槽保存连接到 IP 的映射与封禁集合。上行握手从 `0x3e126d` 调用 `0x44e820`。移除一个连接时，同址的其他连接仍受封禁影响。见 [验证 §172](06-verification.md#172-握手时查询封禁地址)。

〔观测〕战役使用同一套连接和建人流程。arm64 `0x406b80` 先等玩家，`0x406b9c` 再发命令。Linux `0x4523f8` 取第一条流，`0x499afe` 按连接找玩家。空连接或尚无玩家时跳过，复原端已撤掉早到命令缓存。等待条件按全局玩家表中的连接号判定，见[两张表的查询现场](06-verification.md#73-等待玩家与归属表查询)。逐关开场与布局验收见 [验证方法 §25](06-verification.md#25-战役开场与布局验收)。〔推断〕线程外快照、统计及连接失败时提前终止等待属于适配层。

### 实际客户端的注册和剩余接线

〔观测〕[第 19 槽的调用者与历史订阅](06-verification.md#576-客户端在哪里安装函数历史记录器)核对了五份原件的连续定位记录、22 次插入和 tag 35 指向的对象。复原客户端已移除装配时的角色与记录开关。下行分派探针单独装配 19 个模块，不经这个构造入口。

〔观测〕后端 `+0x1d8` 长期保存按编号索引的事件名与回调。当前客户端 `+8` 的处理器在管理器订阅之后接收转发器。客户端销毁时释放转发器，下一客户端重新绑定。安装录制器的网络客户端有 101 个内部回调，回放有 69 个。界面转发器在此之外另计，见[验证 §33](06-verification.md#33-后端订阅与客户端替换)。

〔观测〕`GraphwarGameClient::new` 已按 `0x517897..0x517ee6` 插入全部 22 个具体类型。原版 72 B 返回值的队列、处理器和容器分别在 +0、+8、+64。原版队列强计数为 24，涵盖客户端、处理器及每个管理器。`fixtures/game_client_truth.jsonl` 前 22 行按槽列出 `add`、尺寸、指针偏移、事件名、判别值与回调入口。复跑见 [验证方法 §20](06-verification.md#20-客户端构造事件队列与连接路由)。

〔观测〕两端构造复核见[验证 §53](06-verification.md#53-客户端构造与名字事件的所有权)。19 个具体类型用 `subscribe_to_events_event_handler` 逐项从自身弱句柄创建回调。时钟和障碍物管理器在 `new` 中直接订阅。第 14 槽的 `0x517cfa → 0x519ba0` 有独立 Linux 入口。第 20 槽 `set_name` 将副本入表，原字符串进入队列。重播时只为每条事件克隆表内值，删除只读 14，不发布。

〔观测〕复原客户端在 22 个具体类型上按原版顺序安装 69/69 条订阅。第 8 槽原版没有订阅。`client_subscriptions_follow_the_linux_construction_order` 按管理器核对注册顺序。下面 11 条已由三个管理器自身接管，见 [房间状态验证](06-verification.md#23-房间状态出手与结算)。

| 槽 | 订阅 tag | 表项或状态 |
|---|---|---|
| 4 | 5、14 | 玩家 → 连接，最后一名玩家移除后发 6 |
| 5 | 5、14 | 士兵 → 玩家，移除玩家会级联排入士兵的 14 |
| 7 | 0、5、14、6、37、51、71 | 计时、出入房间、结算、特效和换图 |

下方演示总线的档位、实际订阅数量和 527 个 Linux `Location` 归属起点分开计算。相同的订阅数量也可能掩盖回调体差异，见 §4 第 1 项。

## 1. 当前档位分布与判定标准

演示容器有 **22 个 `wired` 槽**。`layout`、`assembled`、`stub` 三档均为 0。`client/tools/assemble_check.gd` 逐一核对容器键、类型取回、交互档位和实现路径。

`wired` 要求按类型取回、订阅与发布方向均有原版指令依据，且能通过最小交互检查。仅有字段布局的槽记为 `layout`，已装入但事件与交互检查不全的类型记为 `assembled`，字段布局未知的占位记为 `stub`。这些档位描述演示检查的范围。

〔观测〕演示容器第 1、2、6、8、12 槽已直接使用时钟、连接、位置、函数和障碍管理器。第 2 槽离线注入线程成功结果，收到 tag 7 后记录连接编号并触发时钟同步。第 8 槽接收原式与修正式，发布 35、36、37。第 12 槽收到重复销毁时先查待处理表。见[函数点列与收包](06-verification.md#28-收包舍入与客户端点列)。

〔观测〕完整客户端收包时，41 种显式事件直接查询其中 19 种管理器。查表后是否借用、同时持有哪些借用、哪些事件只入队，见[验证 §167](06-verification.md#167-客户端下行取用顺序与入队前后)。这些结果限于下行分派本身，订阅者另行验证。

`SlotKind` 另记容器实际类型。全部 22 个槽均直接使用复原类型（`22` `RealType`、`0` `Stub`，第 13 槽使用 `GraphwarTurnManager`、第 19 槽使用 `FunctionHistoryRecorder`）。演示容器的读取结果不计入实时客户端的 69 条订阅或源码分母。重新开始演示局会重建内部订阅与队列，外层位置通知保留同一队列。

### 第 2 槽的连接与帧分发

〔观测〕真实客户端从 `0x518320` 和 `0x516370` 取槽 2。112 B 本体 +40 为自身弱引用，+80 为线程句柄，+104 为一次性闩锁。+0 的握手标志为 1 时 +4 才是有效连接号。〔推断〕二者合为 `Option<u32>`，见 [验证 §89](06-verification.md#89-循环引用构造和客户端握手)。〔观测〕26 条订阅由握手、时钟和 24 个转发回调组成。原版接收及错误分发都在流锁内执行，复原端已移除本地字节暂存和失败状态镜像。见 [验证方法 §27](06-verification.md#27-客户端建连与同步收包)。

### 第 3 槽的本地玩家与绘制视角

〔观测〕Linux `0x4be6e0` 从客户端模块容器取本地玩家管理器（`0x46c430`）。入站消息与绘制读取同一个 Rc，回放倒带时和容器一起重建。视角还取决于电脑玩家、队伍和行动者，见 [16-client.md](16-client.md) §23.3。

〔未知〕本地管理器全部字段的源码名称。〔观测〕本地管理器在 `0x5179d4` 注册连接回调，和时钟回调的先后因散列表次序而异。首次握手与同一对象二次建连均有原版队列和网络帧可查。〔推断〕本地连接号用 `Option<u32>` 表达。十份构造器的预填实验、名单清空后重新查询和机器人先到的合成样本见 [06-verification.md](06-verification.md) §88。

### 状态重发、实体移除和特效回收

〔观测〕客户端构造时的 69 条订阅落在 46 对槽。第 9、17 槽的重发走无参方法，实体移除接收完整事件。Linux 原有两条闭包名和一条 panic 名已经按实际方法指针纠正。逐槽来源和重发的 26 步样本见[验证 §84](06-verification.md#84-管理器回调与实际方法参数)。

〔观测〕第 6、9、16、17、20、21、22 槽分别负责位置、目标、外观、实体特效、名字、颜色、段位。新连接回调以 `WeakCaller::call_0` 重发当前各表，移除回调以 `WeakCaller::call` 删除对应 id。第 6 槽的共享位置表位于 +16。其余六槽及瞬时特效管理器的前三个指针分别为弱自引用、队列和弱容器，散列表从 +24 开始。单表共 72 B，颜色有使用表和配色池两张表共 120 B，外观有三张表共 168 B。构造点及处理器见 [验证方法 §21](06-verification.md#21-管理器的共享队列和回调次序)。

〔观测〕[姓名和段位的双向分派](06-verification.md#587-姓名和段位从远端事件到本地队列)另查了玩家换连接、空姓名的分配、删除不存在的段位和独占失败的清理。macOS 两种架构只查姓名。下行姓名的字段读取顺序仍有差异，见 [C-39](CONFLICTS.md)。

〔逐位〕外观依次重发 51、53、55。每张表内的顺序和各个回调之间的次序由散列桶决定。名字与段位也按桶序扫描，不能依赖 id 升序。空段位删除记录，数字 0 保留。三类回调、外观分配、配色枚举及选色顺序见[验证 §86](06-verification.md#86-外观段位和队伍配色)。目标登记的内联路径 `0x46f3ad..0x46f3d1` 与整表重发都会写入 23。

〔观测〕第 14 槽的 `0x519b80` 经 `call_0` 进入 `0x519d80`，`0x519dd4` 从时钟管理器 Rc 盒 +0x58 读取当前 tick。起始 tick 加 3,600 后以 u32 回绕，到期时只从表里删除，未发出特效结束消息。这个阈值描述表项的留存期限，不能当作屏幕动画的播放时长。

〔观测〕第 14 槽的下游由 `EffectDrawer` 在后端登记。ID 到期前一直留在待处理表，处理时查管理器最新的记录。可见组另按 25、670、45、670 刻（种类 0 到 3）计算回收期限，暂停帧跳过该项。详见 [原版调度和粒子字段](06-verification.md#34-特效调度和粒子字段)。

### 第 7 槽的函数请求

〔观测〕上行 25 种请求已直接调用管理器。[完整房主](06-verification.md#171-房主处理上行请求的顺序与借用)将房主判定与玩家归属的借用分开复核，并记录了创建机器人时先查权限再写入同一张玩家表的路径。

〔观测〕远端入口 `0x3dee00` 核对连接后，把更新和提交分别交给 `request_update_function`（`0x475f50`）和 `request_fire_function`（`0x4754c0`）。两者先读第 7 槽的状态，只有处于 `WaitingForFunctions` 才获取依赖。更新查本回合士兵，提交查待提交表。服务端在表空时立即调用 `fire_functions`，无需等宿主再次调用。筛选、借用次序和到期分支见[验证 §37](06-verification.md#37-更新函数与提前提交)。

### 第 10、11 槽的队伍与生命

〔观测〕Linux `0x3c1fc0` 与 `0x454790` 分别登记 2、3 个弱引用回调。客户端和服务端通过事件泵处理移除、重发及精确 Tick。生命管理器独占待死亡表，工作线程收到两份共享句柄。原版锁字与逐步状态见 [06-verification.md](06-verification.md) §18。重发时先取键再逐个加锁，远端直接更新时保留时钟强引用至写入返回。详见[生命管理器的句柄和锁](06-verification.md#202-生命确认和重发时的访问顺序)。队伍表由 `GraphwarTeamData` 持有，玩家、士兵、队伍和位置的回调参数、移除传播及重发时的锁范围见同文 §87。独立对局和装配探针使用私有队列。握手时 `NewConnection` 定向发给新连接，`TeamInfo` 和 `LifeInfo` 走广播。原版 `joining` 样本中，第 10 号流获准加入时，第 8、9、10 号流各收到三条 `TeamInfo`，仅第 10 号流收到 `NewConnection`。见[逐流帧记录](06-verification.md#242-帧计时与连接归属)和[空房同步顺序](06-verification.md#291-新连接的六条同步消息)。

### 第 12 槽的障碍事件

〔观测〕`GraphwarObstacleManager::new`（Linux `0x3f2360`，arm64 `0x426300`）建立 80 B 管理器。`+0x00/+0x08/+0x10` 分别为自身 Weak、队列 Rc 与容器 Weak。`+0x18` 持有共用的障碍数据，`+0x20` 是按 tick 分桶的排队表。`0x3f23f0` 订阅 tick，回调经 `0x3f2460 → 0x3d20c0 → 0x3f1d30`。加圆、挖洞、排队分别发 40、41、42。客户端和服务端以同一管理器处理到期事件。原有独立探针移到 `re/scaffold/obstacle_probe.rs`。

〔逐位〕42 次操作的掩膜、查询及事件字段见 [08-plane.md](08-plane.md) §3–4。弱引用取回模块时增加的是模块强引用数，见 [02-module-map.md](02-module-map.md) 的容器说明。

### 第 5、13、15 槽的回合数据

〔观测〕第 13 槽 `GraphwarTurnManager`（Linux `0x463790` / Android `0x49adf8`）和第 15 槽 `GraphwarModeManager`（`0x5186c0` / `0x498090`）各为 32 B。在实机路径中均以自身弱引用订阅新连接。前者用 `0x957be8 + 0x20 → 0x463750 → 0x462fe0` 重播 47，后者由 `0x5185a0` 连续发 45、46、48。固定所有其他输入，只改哈希键即可让 47 出现在这三条之前或之后。`0x957c10 + 0x20 → 0x463770 → 0x463580` 删除回合玩家项，出场表和其他人的名单不变。

〔观测〕第 5 槽 `0x4556d0 → 0x444fd0` 扫描所有权表，删除键或值命中的行，并为值命中的士兵级联发出 14。两端完整查询、删行及快照记录见 [06-verification.md](06-verification.md) §13。第 5 槽现为 72 B，已通过自身两个订阅处理加入与删除。独立 `Match` 的指定玩家策略和 GDExtension 验收入口在 `re/scaffold/turn_probe.rs`，不用于判定首回合。

### 机械指令判据（全仓唯一 GOT 槽）

| 方向 | 判据 | 全仓分布 |
|---|---|---|
| 订阅 | `lea rsi, '<event_name>'` + `mov edx, <len>` + `call [0x9bac88]`（addend `0x3d38f0` = `subscribe_to_event`） | 66 处调用，分布于 24 个函数，覆盖 20 种事件名 |
| 处理器 | `lea r8, <闭包槽>` → 槽 `+0x20` addend = 跳板 → 目标处理器 | — |
| 发布 | `call [0x9bac80]`（addend `0x3d3530` = `add_event`）+ tag word `0x8000_0000_0000_00NN` | 222 处调用，分布于 113 个函数 |

注：`graphwar_game_recorder` 走独立注册口 `0x3d4fa0`，不经过 `0x9bac88`。

〔观测〕[补发和移除](06-verification.md#449-新连接补发时何时读取表项)将消息内容、队列借用、键的来源与锁的范围分开比较。`Player / Soldier / Target / Name / Rank / EntityEffect / Graphics` 在借出队列后取桶内字段。位置和生命的移除键在取锁前读取、锁内落栈，队伍则在取锁前落栈。外观三个设置入口各自复制通知用的串，原有串移入对应的表。电脑玩家移除先看长度。空表不读事件编号。细节与平台范围见 §449–452。

---

## 2. 重点 9 槽指令级订阅/发布台账

以下 9 槽曾集体处于 `assembled` 态，现已全部升为 **`wired`**：

| 槽号 | Manager（大小） | 状态 | 原版 `new`（x86 / arm64） | 订阅（x86 调用点 → 处理器） | 发布（x86 `add_event` 点） | 关键指令与布局结论 |
|---:|---|---|---|---|---|---|
| 3 | `GraphwarLocalPlayerManager` (64 B) | `wired` | 内联进 `0x517690` / `0x409eac` | `connected_to_server`(7) `0x5179d4→0x51a570`；`player_info`(13) `0x517a27→0x519f40`；`entity_removed`(14) `0x517a77→0x51a610` | `0x519f40` 发 59/50/52/54/66（基址 `isize::MAX` `0x519f4e`）；`0x51a570` 发 **8**（`0x51a5bb`） | `+0x20` = 自句柄、`+0x30` = 模块容器弱句柄；5 连发受 5 道门保护，第 5 道门查 `ComputerPlayerManager` Bot 表命中则跳过 |
| 5 | `GraphwarSoldierManager` (72 B) | `wired` | `0x455760` / `0x49d590` | `new_connection`(5) `0x4557e5→0x455570`；`entity_removed`(14) `0x455836→0x4556d0` | `SoldierInfo`(15) `@0x455616` & `@0x474ba5`（内联进 `add_soldier_to_player` `0x474a10`）；级联 `EntityRemoved`(14) `@0x444fd0` | `+0x10` 为 `RefCell` 借用字（非 Mutex）；键值极性确认为 `soldier_id → owner_id` |
| 7 | **`GraphwarGameStateManager`** (296 B) | **`wired`** | `0x477bc0`（虚调槽 `0x9bbce8`）/ `0x4ade6c` | **7 条**：`tick`(0) `0x470840`、`new_connection`(5) `0x477140`、`entity_removed`(14) `0x476a20`、`connection_removed`(6) `0x477540`、`function_points`(37) `0x4758b0`、`skin_graphics_info`(51) `0x4741a0`、`chat_message`(71) `0x473d00` | 7 处理器体内共 10 处 `add_event`（tick 1 / new_conn 4 / entity_rem 1 / conn_rem 2 / fn_pts 1 / skin 1 / chat 0） | 见 §3：保留早期 `Match` 投影，并已增加容器/GSM 处理器、载荷化发布与活体生命周期；旧投影的局限不等于当前运行时未接入 |
| 16 | `GraphwarGraphicsManager` (168 B) | `wired` | `0x469390` / `0x49e394` | `new_connection`(5) `0x469415→0x468d80`；`entity_removed`(14) `0x469466→0x469220` | setter 发 51/53/55；重播 `0x468d80` 发 51(`0x468e93`) / 53(`0x468ef8 +2`) / 55(`0x469035 \|4`) | 168 B = `0x18` 头（自句柄 / 通道 / 容器 Weak）+ 3×`0x30` 哈希表，无尾部空洞 |
| 18 | `GraphwarComputerPlayerManager` (72 B) | `wired` | `0x47a720` / `0x4b02a4` | `tick`(0) `0x4785f0`、`turn_info`(43) `0x479520`、`entity_removed`(14) `0x47a520` | 建档 `0x478fc0` 发 59/50/52/54/66，收到种群后发 34/32 | 玩家桶 120 B，士兵桶 88 B。首轮只存优胜个体，后续按格式化文本与净命中切换穿障碍评分。见 [13-ai.md](13-ai.md) §5 |
| 19 | `FunctionHistoryRecorder` (48 B) | `wired` | `0x3f10a0` / `0x49d9a0` | `function_info_event`(35) `0x3f115a→0x3f0e40`（判别值闸 35） | **0 条**（只收不发） | 48 B = `Vec` 三字 + `0x18` 头；三平台闭环：22 个 manager 经 `0x9bac88` 中 0 订阅 `function_fire_event`(33)、仅本模块订阅 `function_info_event`(35)；22 manager 之外，UI 侧 `GraphwarPlayScreenControl`（经 `0x9bb030`）与 `GraphwarGameRecorder`（`0x3d5260`）有订阅 tag 33（见 [`CONFLICTS.md`](CONFLICTS.md) C-07） |
| 20 | `GraphwarNameManager` (72 B) | `wired` | `0x519100` / `0x40af68` | `new_connection`(5) `0x519209→0x518f10`；`entity_removed`(14) `0x519255→0x519030` | `NameInfo`(60) `@0x518fe5` / `@0x5193e8` | 盒大小 `0x60`（RcInner 16 + RefCell 80），`+0x38` 起 16 B 为 `RandomState`，72 B 无空洞 |
| 21 | `GraphwarColorManager` (120 B) | `wired` | `0x465620` / `0x49cbe8` | `new_connection`(5) `0x4656a5→0x465460`；`entity_removed`(14) `0x4656f6→0x465570` | `ColorInfo`(61) `@0x464fb6` / `@0x465517` | 120 B = `0x18` 头（`+0x10` 容器 Weak，本模块零读点）+ `0x30` 占用表 + `0x30` 队池表 |
| 22 | `GraphwarRankManager` (72 B) | `wired` | `0x454f30` / `0x498d2c` | `new_connection`(5) `0x454fb5→0x454d80`；`entity_removed`(14) `0x455006→0x454e80` | `RankInfo`(67) `@0x454e35` / `@0x45511f` | 单张表 `+0x18` + hasher `+0x38`；载荷 3 dword 为 `Option<u32>` + `player_id` |

---

## 3. `GraphwarGameStateManager`（#7）当前链路与旧缺口勘误

〔观测〕第 7 槽先发布初始状态，再登记七项订阅。查询回合、断线时两次读取玩家、返回准备室前取时钟的句柄寿命及双方实测见[验证 §282](06-verification.md#282-状态机的初始事件与查询时点)。注册时容器的独占范围和房间快照另见[验证 §281](06-verification.md#281-注册期间的引用和房间快照)。

〔观测〕实时类型 `GraphwarGameStateManager` 在同名文件里，296 B。客户端和服务端都用 `new` 按角色设置初始状态。服务端把每个 Tick 送进共享队列，移除和皮肤更新也经原来的七个订阅处理。离线 `OfflineMatch` 的收发计数器位于 `re/scaffold/offline_events.rs`，没有放入第 7 槽。

- **实体移除**。〔观测〕原版 15 个订阅者按散列桶依次处理 14。若第 5 槽先清空所属关系，第 7 槽无法再查到死亡特效的对象。反序时，存活、有坐标的士兵可以产生 44。两种次序都会继续处理子级 14。第 4 槽也可能先排入 6。复跑和比对范围见 [§21](06-verification.md#21-管理器的共享队列和回调次序)。
- **回合计时**。〔观测〕`0x470840` 先按精确键取出回调，再检查到期自动开火，最后检查返回准备室。`0x4759f0` 读真正的管理器时钟，登记结束后的 300 tick。事件 tick 等于返回时刻时还不会切换。
- **开局与断线**。〔逐位〕`0x473d00` 按连接号判定全票。`0x474490` 检查两队和待清理实体，调用地形及可达性闭包后进入 `0x46f690`。`0x477540` 总会移除离线连接，仅服务端在同步阶段清理等待表并在表空时结算。
- **计算结果**。〔逐位〕`0x470eb0` 将 `0x3c2bc0` 的结果原样保留到 `0x472470`。轨迹、撞点、命中和未命中均有原版输入，未命中项不派生额外事件。同步确认和计时见 [§23](06-verification.md#23-房间状态出手与结算)。

〔未知〕受运行中散列种子、线程调度和传输分批影响的唯一事件顺序无法从注册顺序推出。客户端 69 项注册完成也不代表原版全部函数均恢复。

---

## 4. 不阻塞升档的零星遗留项

1. **`GraphwarComputerPlayerManager`**。〔观测〕`0x438780 → 0x47a300`、两种搜索、Tick 收件和空种群失败分支已核。五份共享表已由工作线程依次复制。[验证 §433–436](06-verification.md#433-机器人线程的实参与移除时机)核对四份原件的工作入口、Linux 微分搜索的逐代读取、移除与接收失败分支。通道分配、任务回收和 25 秒边界见[验证 §283–284](06-verification.md#283-机器人启动通道与收件顺序)。原版移除玩家时分离线程，复原端运行中保留未完成的句柄并在卸载时等待。〔未知〕原版卸载时工作线程恰好仍在计算的情形，见[验证 §358](06-verification.md#358-玩家已经移除机器人还要不要算)。

   〔观测〕[第 18 槽的构造和回放](06-verification.md#427-电脑玩家管理器的三个订阅和线程闭包)核对了登记和实际派发。旧版 `f1629654` 回放时的 `TurnInfo` 是空回调。现在与联机共用入口，首个检查点均记录 1 次移除、1 次回合通知和 120 次 Tick。冻结语料未见 `BotAdded`，仅合成流在轮到已登记且未移除的电脑玩家时到达搜索启动入口。

2. **`GraphwarFunctionManager` 的发布与派发**。〔观测〕已执行 Linux 七个方法及淡出、暂存刷新、历史订阅与处理器，确认 35/36/37 载荷及写表先后。原版地址、替身范围与复算命令见 [06-verification.md](06-verification.md) §10。另已对照[函数写入时的时钟和数据锁](06-verification.md#206-位置地形与函数入队时的锁)。并发收件次序仍需按具体运行核验。
3. 〔观测〕`fixtures/name_to_addr.tsv` 的名字管理器构造已由早期人工复核定位到 `0x519100`。历史记录器构造没有可用的位置锚，在该生成表中保留原判。两端实际构造已将其定位到 `0x3f10a0 / 0x49d9a0`，登记在 `fixtures/global_triage_entries.tsv`，不计入 527。

（注：原第 1 项 `FunctionHistoryRecorder` 消费点已随 [`CONFLICTS.md`](CONFLICTS.md) C-07 闭环——唯一消费端为 `GraphwarPlayScreenControl::process` `0x3dcbb0` 内的 `ViewFunctionsLabel` 逆序遍历，`GraphwarFunctionInput` 零上下键与零 `FunctionHistoryRecorder` 引用〔逐位〕。）

验证命令：

```bash
CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target \
  cargo test --offline --features gdext-bindings slot_tiers_are_the_four_word_vocabulary
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/assemble_check.gd
```
