# gw2-rebuild —— Graphwar II 源码复原

> **Windows 阶段交付入口（2026-11-30）**：源码客户端已实跑官方 Normal/ODE × 顺序/同时对局、真实多客户端房主与 LAN、私有战役与录制、函数历史、回放导航及 PNG/MP4 导出，并在仓库外空 Cargo home/独立 target 中完成离线构建。启动与独立包命令见 [client/README.md](client/README.md)，逐项物证、各版独立包验收和仍未达到 1:1 的范围见 [Windows 交付状态](docs/WINDOWS-OPEN-STATUS.md)，本轮机器验收摘要见 [交付验证记录](fixtures/windows_delivery_verification.json)。运行 `python -I -X utf8 tools/run_client.py run --build-tools BUILD_TOOLS_DIR`；已有校验资源时不再需要原样本，首次缺资源时才从 `gw2/Graphwar.exe` 提取。下面的 Linux 历史数字不代表当前 Windows 全能力验收。许可分别见 [LICENSE](LICENSE)，包含 MIT 与 ZPL-2.1；原版恢复材料与媒体保留其原有权利。

本仓库目标：基于 `libgraphwarrust.so` 的静态逆向结果，**复原 Graphwar II 的实现并重写成可编译的源码**，
同时把"游戏到底怎么运作"讲清楚。

与上游 `graphwar2-analysis` 的关系：那是**逆向报告与对拍工具链**（`REPORT.md` +
`analysis/` + `graphwar_curve.py`）；本仓库是**实现本体**，独立托管在
`Cmd-GZ/graphwar2-rebuild`，与上游仓库分离、互不包含。

**现在是什么**：内核、协议与客户端已有可运行实现；Windows 的四种函数/回合组合完成真实官方对局，房主、LAN、回放和媒体输出已有实际运行证据。仍有未实现或未对照的分支，具体见 Windows 交付状态；界面能加载不代表全部原版流程已完成。

两条证据边界仍须保留：

1. **`client/` 的主要屏幕控制器是重写的 GDScript，不是从包里恢复出的原版控制器。** 原版控制器在 Rust 模块中；包里的 105 个 `.gdc` 主要是小控件及 AdMob 插件，没有完整的 play_screen、lan_lobby、campaign 或 GameSetup 控制器。本次已经把回放事件注入与时钟迁回有原指令依据的 Rust 路径，并补齐实际网络/导出桥接；其余流程仍须逐项按证据迁移，不能把整层 GDScript 都称为原版源码。
2. **测试条数是回归保护，不是复原进度。** 当前 Windows 完整自测为 697 passed / 0 failed / 3 skipped，历史回放另有 63 条明确未运行；下方旧 Linux 数字属于历史记录。复原证据仍须指向原二进制指令、真实报文或真机真帧。

2026-11-30 粒子源码跟进已补入完整 group 构造、绘制与 step，接入真实 live/replay tick 并移除自选 phase/寿命映射；新增原 DLL 603 组 step 真值。最新完整 Rust 回归为默认 1,991/0、gdext 2,179/0（各 2 ignored），客户端自测 697/0/3，实际粒子渲染驱动 27/0。范围与未验证项见 [粒子集成记录](fixtures/windows_particle_integration_verification.json)。已封存独立包仍对应前一个 a81e0b4 阶段，未把旧包验收改称这次源码跟进的 release 证明。

**验收标准**仍是 `docs/06` §17.1 的"逐位相同"（状态 / 消息字节及其批内顺序 / 几何三条全中）；"能开一局"只是必要条件。下述 Linux 冻结语料的三条驱动轴没有一条达到全量命中；本次缺少那份历史快照，没有重算，具体历史读数见下文「对拍现在多准」，不与当前 Windows 新记录混算。

## 目标二进制

以下目标表、进度表及三轴数字保留为 **Linux 复原历史记录**，其“未接客户端/未实现多连接/没有独立产物”等当时状态不再描述当前 Windows 实现。Windows EXE/DLL 的独立 SHA、地址口径、当前功能及具体限制以 [Windows 交付状态](docs/WINDOWS-OPEN-STATUS.md) 为准。PCK 没有独立 TTF 条目也不代表字体字节丢失：本次已经从两份 FontFile 容器恢复原始 TTF 数据。

| 文件 | 角色 | 规模 / 身份 |
|---|---|---|
| `libgraphwarrust.so` | GDExtension（Rust + godot-rust），**全部玩法逻辑** | 10 227 896 字节；sha256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`；stripped。函数边界以 Ghidra 的 **13503** 条为准（13263 条落在 `.text`）。`.eh_frame` 解出的 13430 条**不可用**（`docs/02` §12） |
| `Graphwar.x86_64` | Godot **4.7** 导出模板 | 73 433 400 字节（73 MB） |
| `Graphwar.pck` | Godot 资源包（pack v4，头里写 `godot=4.7.0`） | 20 569 396 字节、**692** 个文件：105 个 `.gdc`（仅 UI）+ **31** 个 `.scn` + 167 `.ctex` + 7 `.fontdata` ……**没有 `.svg` / `.ttf`**（`docs/17`、`docs/121` §4.1） |

⚠️ **版本别搞错**：本仓库所有地址、所有结论都针对上面**这一份 Godot 4.7 构建**（sha256 见表格）。
另有一个 **Godot 4.2.2 的旧构建**（`.so` 约 11 MB，地址布局与原版**完全不同**），
**不是目标**，只能作版本对比；拿它的地址来本仓库查会全部落空。该旧构建不在本次复核的工作区里，
它的 sha256 与函数表这里都没有记录（**未知**）。

关键约定：**Ghidra 镜像基址 `0x100000`**，文件地址 `0x3c2530` 在 Ghidra/REA 里是 `0x4c2530`（只加一次）。

## 进度（按**重建工作包**组织）

判定标准：**✅ 逐位 / 🔶 部分 / ⬜ 未做**。
「重建还缺什么」一列只写**具体缺的东西**，不写"待完善"。

> 按**重建这个游戏需要哪些工作包**列，不按"模块"列：按模块列会让人以为"全绿 = 能玩"。

| 工作包 | 状态 | 证据（一句话 + 现行文档） | 重建还缺什么 |
|---|---|---|---|
| 函数语言与求值器 | ✅ 逐位 | 文法 90 例 + 37 夹具、求值 70 夹具与真二进制对拍；`^` 左结合、`log`=log10、隐式乘、缺操作数补 `CONST 0` 等怪癖全部落码（[03](docs/03-function-language.md)、[06](docs/06-verification.md)） | 算法无缺口。注：第三变量 `y'` 在全部 7 个求值调用点都传 `0`，是**游戏原样**，不是缺陷 |
| 弹道采样 | ✅ 逐位 | 补上 `hi = mid2`（[91](docs/archive/91-bisection-loop.md)）后 **24/24 用例整条点序列与真二进制逐位相等**（修复前 17/24），两条验收点同时命中（[89 §32](docs/archive/89-real-step.md)）；`tests/live_hits.rs` 12 条全程实况 `step=0.01` | ① `chord2 = NaN` 那条分支与汇编的等价性**未实测**（[91 §9.1](docs/archive/91-bisection-loop.md)）；② `step≈50` 的越界参数域外仍多收 1 点（游戏不可达，[04 §7](docs/04-path-sampling.md)） |
| 障碍掩膜 / 碰撞 | ✅ 逐位 | 光栅化与 `is_occupied` 与真二进制**逐字节 / 300 随机点一致**；摧毁 = 命中点挖 `r=0.5` 的洞（frida 实证，[39](docs/archive/39-punch-hole.md)）；同批更早爆炸的洞会进掩膜（**到达序逐发挖洞**已落地，65 号） | ① 82 发里 **1 例**圆边像素个案未查清（[86 §9.2](docs/archive/86-simultaneous-turns.md)）；② `0x567530` = `calculate_paths`：**关卡构造/校验专用，不对局内弹道负责**（[08 §5.7](docs/08-plane.md)）；③ 掩膜的持有者与重建时机仍未观测 |
| 命中判定与射手排除 | ✅ 逐位（规则）/ 🔶 落点 | 判定本体与内核**只有一份实现**：`_scaffold::api::hit_test` 走 `graphwar_shot_calculator::settle::resolve_points`，与 `resolve` 共用函数体（[120](docs/archive/120-hit-test.md)）；"射手不自伤"实测为**按实体 id 排除**（`0x3c4452` 指令级）（[122](docs/archive/122-self-hit.md)） | 调用方无 `1e-12` 位置排除；"按 id 排除"在内核里（`docs/122` §6）。剩下的是**落点**类差异（见下方三轴失败桶） |
| 回合 / 生命 / 结算 | ✅ 逐位 | 穿过即死、不挡弹道、无血量、友军误伤；回合状态机 6 状态 7 事件 **13 次迁移逐个相同**；同时回合制几何并行 + 事件按飞行时间（**152/152**、时刻判决 38:0，[86 §14](docs/archive/86-simultaneous-turns.md)） | ① **出场顺序**属"缺一份熵"那类（见下方「两类非确定性」，[113](docs/archive/113-hashmap-determinism.md)）；② **目标「打不全就全部复原」**：判定点**已定位**（2026-11-07）——`GameStateManager::queue_end_turn_trigger::{{closure}}`（arm64 `0x4abc00`）：回合末 ∧ 两队都还有人活着 ∧ `[+0x11d]==1` ⇒ 遍历靶子集合逐个 `set_alive(id,true,0)`；`target_manager` 本身只是 `HashSet<u32>`（无 alive 字段）。形状见 [123](docs/archive/123-target-reset.md)，指令级见 `docs/16` §32。运行时真值（[`06` §34b](docs/06-verification.md)）：部分命中 ⇒ 回合末**整组靶子广播 `alive:true`**（死的那一个与活着的都重播）；全清 ⇒ 不复原、直接 `EndingGame`。判定点=回合末，早于 `WaitingForFunctions` |
| 网络协议（事件） | ✅ **74/74 全字段** | 二进制里**共 74 个事件名**（`VersionInfo` 在列）：**全部 74 个**都有**字段名 + 线序 + 类型**，可从二进制复现（`tools/wire_fields.py --verify`）；原来"10 个透传、不猜键名"的那批**已全部升级成强类型**——字段名不是猜的，是从 serde 的 `serialize_field("键名", 值)` **调用序**读出来的（LLVM 内联后是 `lea rsi,[rip+名字]` + `mov edx,长度` + `call`）。三道交叉验证：字段数 == `struct … with N elements` 的 N（**67/67**）、`Deserialize` 侧同名比较（**67/67**）、抓包键序 == 二进制键序（**13/13 强类型 + 48 种事件 + 1 条 LAN 广播，共 133 行全同**）⇒ 旧的"serde 按声明顺序序列化"由**推断升为逐位+观测**（`docs/07` §3 是 74 条权威规格表） | **已无未知**（2026-11-07 收口）：`GameHeartbeat = 63` / `VersionInfo = 65` 由**两条机制不同**的独立证据互校 **72/72** 定死（x86 侧 serde `VARIANTS` 表 `.data.rel.ro 0x961608`、arm64 侧 `GraphwarEvent::serialize` 的 74 格跳转表 `0x19e770`）；**7 个线上枚举全部穷举**（判据是结构性的：serde `unknown_variant` 把表地址与长度都写成指令立即数，全 `.text` 扫该形状**恰好命中 8 张表，没有第 9 张**）——`AxisMode` 4 / `FunctionMode` 2 / `TurnMode` 2 / `TimeMode` 6 / `GameState` 8 / `GraphwarTeam` 2 / `EffectType` 4（`docs/07` §5） |
| broker / 房间列表 | ✅ 逐位 / 🔶 覆盖面 | 协议**已还原并实现**（`src/_scaffold/broker.rs`，12 条测试）：与对局同一套帧（`u16` 大端 + JSON），会话 = 客户端发 `VersionInfo{version:"2.0.60",system:"linux"}` → broker 逐条推 `GameInfo{game_info}`；房间表项 9 字段另有 LAN 通道的运行时验证（[115](docs/archive/115-broker.md)） | ① **`--broker_address` 在这个构建里完全不生效**（6 组受控实验），客户端取地址唯一路径是 HTTPS + **内编根证书** ⇒ **原版客户端无法被改指到自建 broker**；② 房主视角抓包、`GameHeartbeat`、`GameRemoved` 真实报文**都缺**（[115 §9](docs/archive/115-broker.md)） |
| 服务端循环 | ✅ 逐位 | `graphwar_game_server::run` 在**真实 TCP** 上跑完整一局到 `EndingGame`；延迟删障碍 **165 tick**；射手轮转（`Vec<soldier_id>` + 游标）与"按士兵的 AI 进化层"**已接进** `game.rs::Match::begin_next_turn` / `graphwar_game_server::advance`，端到端断言"首发射手 = `soldiers[1]`""跳过死者""每回合都进化过"，**25 s 墙钟预算在这条路径上真的生效了**（[117](docs/archive/117-server-wiring.md)） | ① 多客户端同房未实现（现在只支持单连接）；② 断线重连 / 超时踢人 / 房主迁移未做；③ Global 大厅与建房流程未做（客户端也不连服务器） |
| 关卡生成 | ✅ 逐位 / 🔶 覆盖面 | 随机散布模式 **13/13 逐位复现**（障碍 `x/y/r` 的 `to_bits()` 全等，[61](docs/archive/61-levelgen-rust.md)）；中心单障碍 **4 个真值样本**（半径 3.34/4.81/6.75/5.69，全在 `u*5+3` 区间）；障碍**无固定坐标**（每份回放都不同）⇒ 关卡 = 参数 + 生成器；"圆盘式"已结案——它不是关卡生成器（[103](docs/archive/103-disk-levelgen.md)） | 中心单障碍只有 **4 个**真值样本（缺更多回放/抓包真值来钉死半径区间 `u*5+3`） |
| 战役 21 关数据 | ✅ 数据解出 / ✅ 已接进客户端 | **21 关数据硬编码在 Rust 里**（`level_info()` = `0x4ad380` 的 21 分支 `match`）；**21/21 标题、21/21 描述逐字节解出**，每关参数（障碍模式 / `min_count` / 士兵数 / 目标数 / Bot 难度 / 回合上限）**全部解出**，并与 **385 份真实回放交叉验证 21/21 全对**（[118 §7](docs/archive/118-campaign-data.md) 是权威表）；`campaign.save` = 单行 `level_<n>`、**无尾换行**、0 基、语义 = 最后通关关卡、只增不减、启动时不创建（[118 §3](docs/archive/118-campaign-data.md)） | ① 客户端数据源：`client/src/app/campaign.gd` 读 `src/graphwar_campaign_control.rs::LEVEL_INFO`（= 原版 `level_info()` `0x4ad380`）；② 21 关参数表见 `docs/118` §7 |
| AI 进化 | 🔶 部分 | 权重表（合计 85）/ 长度 `trunc(N(0,1)*5+10)` / 六档参数 / 装配 / 交叉 / 变异 / 每代构成 = 反汇编 + 40 万次运行时抽样；适应度逐条反汇编；终止 = **代数到顶 ∨ 25 s 墙钟**；精英 = 每代前 **20%**，字面量 5 = 每槽 1 克隆 + 4 工厂子代（[AI.md](docs/archive/AI.md)、[93](docs/archive/93-ai-time-budget.md)、[95](docs/archive/95-elite5.md)）；第 0 代**没有独立初始化函数**（种群来自哈希表 move-out），**变体 B = 微分方程局**（[110](docs/archive/110-gen0-and-variantb.md)） | ① **AI 产物上线**：`token → 文本`（`0x4ec160`）**已实现**（`src/math_function/to_text.rs`，与求值器同一源文件的两个方向），[117 §4](docs/archive/117-server-wiring.md) 那条缺口已关闭；② 变体 B 的进化链未接；③ 搜索过程受 25 s 墙钟约束 ⇒ 属下面的 **B 类**，只能统计验收；④ DiffEq × AI 只验了变量槽权重 |
| **Godot 客户端** | 🔶 能走完整流程，**但不是原版源码** | 15 个界面能开一局、内核已接（`path_calculate` / `hit_test` / `level_obstacles` / `path_calculate_mode`，拔掉 `.so` 才退到 `preview`）；回放播放器、联机客户端、音频、战役数据**都已接**（`docs/133`/`134`/`128`/`125`）。⚠️ **但 `client/` 是照 `.tscn` 与截图重写的 GDScript**：原版界面控制器在 Rust 里，所以"回合推进/准备态/弹道生命周期/胜负时机"这些**流程**是推断出来的，且已实测出多处与原版不符。**下一步：把这些控制器迁回 Rust，视图层改用反编译出的原版 `.gd`**（`docs/146`）。胜负判定 / 射手轮转 / 弹道生命周期 / 回合超时 / AI 闸门**已搬进 Rust**（`play_flow_check` **206 条**断言钉住）；视图层 **24 个原版脚本**已换入（`client/src/views/`）。**仍剩 `client/src/screens/*.gd`（行数现算 `wc -l client/src/screens/*.gd`，2026-11-26 = **6,587 行**）** | ① 控制器迁回 Rust（**59 个**模块名已知）；② 视图层用 `recovered-src/` 的原版 `.gd`；③ 流程类 bug 逐条按 Rust 出处修（不要再"看起来合理");④ 新增脚本或 `.gdextension` 后**必须先** `godot --headless --path client --import`，否则静默不加载 |
| **脚本逻辑（`.gdc`）** | 🔶 已定性 | `.gdc` 是 `GDSC`+**zstd** 容器（字符串池 `c^0xb6` 混淆），`tools/gdc_strings.py` **105/105 全解**；51 个非插件脚本里 40 个是字号/间距布局助手、6 个空壳、**只有 5 个有行为**；启动快照 2724 条信号连接中**游戏 UI 只剩 6 条** ⇒ **界面逻辑在 Rust 里，不在脚本里**（[88 §12.0](docs/archive/88-coverage-matrix.md)、[101](docs/archive/101-gdc-contents.md)） | 布局助手的字符串已解出，可直接照抄；真正要做的是**把 Rust 侧的界面逻辑接出来**（我们已经在逆那份二进制），而不是等反编译器 |
| **资源 / 音频** | 🔶 还原完成，未接 | 资源 **692 文件 md5 全符**（`rsc/MANIFEST.tsv`，[17](docs/17-resources.md)）；音频 **10 个导入产物**（3 `.sample` + 6 `.mp3str` + 1 `.oggvorbisstr`）**四道独立检查全过**（PCK 自带 MD5 692/692、容器账本、mp3 帧链、PCM/Vorbis）；`humm.wav` 确证由 **Rust 侧 hound 解析**（`0x50a080`），走 `AudioStreamGenerator` + `push_buffer`（[111](docs/archive/111-audio.md)）。"有一份 `music.ogg` 损坏"的来源已查明：那是使用者自己 `rebuild_ogg.py` 生成的（granule 全 0、缺 EOS 页），**不是游戏资源** | ① **音频播放链路没接进客户端**（`SoundHandler`、音量 `-15f`/`-5f`、`32767` 归一化都已还原，[111 §4](docs/archive/111-audio.md)）；② **音效 ↔ 游戏事件已解**（`docs/16` §30）：订阅 `effect_info`(44，按 `+0x20` 的 u8 四臂) / `soldier_info`(15) / `entity_removed`(14) / `game_state_info`(30)；槽 `+0x80/90/a0/b0/c0` = explosion/squash/spark/pop/unpop，音量 −15/−15/−15/0/−5 dB；`state==1` 清待播队列；③ 仓库**不含任何媒体文件**（`.svg/.ttf/.png/.tres/.tscn/.pck` 一律不入库），要用自己的 `Graphwar.pck` 跑 `tools/extract_assets.py` 生成 `client/assets/`（gitignored） |
| **构建产物** | 🔶 部分 | `cargo build --release` 出 cdylib，`gdext_rust_init` 在真 Godot 4.7.2 注册成功；导出 `.pck` 能从包里启动并加载还原的纹理（[18](docs/18-build.md)，原 `19` 已并入其 §6） | 没有可玩的一体化产物：客户端要使用者自己的原版 `Graphwar.pck` 才能取到图标/字体；原扩展对外只有 **12 类 25 个方法**、几乎全是 UI 回调，玩法逻辑完全不开放（[18 §6.5](docs/18-build.md)） |

### 总结：现在到底差多少（按证据而非感觉）

**先给硬数字**：

| 指标 | 数值 | 口径 |
|---|---|---|
| **内容命中**（报文逐字段全中） | **fire 647 / batch 647 / batch_conv 637**（分母都是 1080） | **三条驱动轴必须分开报**，见下文「对拍现在多准」；`--check-baseline` 逐项 `全部一致` |
| **种类序列命中**（只看消息种类顺序） | **fire 1075 / batch 1075 / batch_conv 1075**（分母都是 1080） | 分母与上一行相同，但**不是同一个指标**；1075/1080 ≠ "复原到 99.5%"（每条轴的口径见 `AGENTS.md` 合并纪律 C） |
| 延迟段（**只有 `batch` 轴**） | 死亡集合 **366/385**（漏报 0）、挖洞点 **207/294** | 分母是"有可比对象的批"，与 1080 **不是**一根轴 |
| 整局**完全一致**（消息级对拍） | **1/401 份回放**（`docs/06` §24.2 **当轮**读数，本轮未重算）；旧口径 **71/400 帧** | 两者分母不同（回放 vs 帧），别混着比 |
| 多发批**批结构** | **130/130**（`docs/141` **当轮**读数） | 剔掉死亡块 |
| 客户端自检 | **714 passed / 0 failed / 1 skipped**（四个前置全到位时：`client/assets/` 已解出、**解完资产后再 `--import`**、`cargo build --example serve_match`、两个回放样本 1783255495/1793897298 放进 `$HOME/.local/share/godot/app_userdata/Graphwar/replays`）。缺一档就掉：缺回放样本 **686 / 0 / 10** → 缺 assets **606 / 2 / 23** → 再缺 `serve_match` **530 / 2 / 25** （2026-11-08 实测，四处都对得上） | ⚠️ 回归保护，不是复原证据。那 2 条 FAIL **只在缺 assets 时出现**（`点 Skins 页的第 -1 号皮肤`、`Cancel = 194 宽 / Start = 218 宽`），有资产时归零 ⇒ 属缺资产而非回归 |
| `cargo test` | **1769 条**（默认 feature；`--features gdext-bindings` **1875 条**；2026-11-26 本机实测，条数每轮都变，现算 `cargo test` 即可） | 单测/集成；同样不是"与原版相同"的证据。**条数每轮都在变**，别拿它当进度（`AGENTS.md` §0.2） |

**要补的活**（按"是不是复原"排序，不按工作量）：

| # | 缺口 | 性质 |
|---|---|---|
| 1 | **客户端控制器迁回 Rust** —— **82 个模块名已权威确定**（`docs/02` §18），**GDExtension 类 15 个已还原且节点化**（原版 12 + 我方 3）；视图层已换 24 个原版脚本。余下的是 `client/src/screens/*.gd` **（现算 6,587 行）仿制流程**（回合推进 / 准备态 / 联机 / 回放驱动 / 关卡坐标）。54 + 67 号已搬走胜负判定 / 射手轮转 / 弹道生命周期 / 回合超时 / AI 闸门（`play_flow_check` 206 条），**继续保持"进 Rust 的是状态机、留 GDScript 的是节点属性"这条边界** |
| 2 | **死亡集合 / `AshEffect` 发射器** | 对拍剩余失败的**主要来源**：37 个失败里 19 个是"死亡块整块是 `AshEffect`"、18 个是"死亡集合漏报"（`docs/141`） |
| 3 | **同时回合制的 A 类**：`TurnInfo` 那组玩家排列（HashMap 迭代序） | 缺一份未捕获的熵；批内其它顺序**已定死**（130/130） |
| 4 | **界面像素**：主菜单 sha256 相同、弹窗 0.00–1.7%、玩家页 0.007%；但仍有屏缺真值 | 见 `docs/130`/`docs/137` |
| 5 | **1 个 manager 仍是 `assembled`**（**19 wired / 2 layout / 1 assembled / 0 stub = 22**） | 只构造注册、没接事件流。已升档：**Rank / Name / LocalPlayer**（74）+ **Color / Soldier / Graphics / FHR**（77）+ LocalPlayer 五道门（79）；余 1 格见 `docs/161`；**GSM 卡 `src/game.rs` 禁区，别派** |
| 6 | ~~收敛层 `diffconv` 未跟上 S3~~ | ✅ 已结案：`batch_conv` 内容 **637 / 1080**、种类 **1075 / 1080**、逐批对照「变好 128 / 变差 0」（`docs/06` §34c） |
| 7 | **跨平台**：Win x86_64 / Android arm64 的 **check + build 都已成立**（`docs/18` §11）；仍未验的是**真机加载**（只有 wine）、APK 打包、macOS、arm64 Win/Linux，以及**跨架构逐位一致** | `docs/18` §11 |
| 8 | **B 类**（25 s 墙钟、多客户端竞态） | 只能做统计验收，永远做不到"逐位" |

### 还原进度：**模块级 527/527 全归属**；**函数级 313/438 = 71.5 %**（剔 na 口径，2026-11-27）

口径见 `docs/00-status.md` §0.2（`python3 tools/coverage_matrix.py` 复算）：

```
可归属函数 527 个 / 82 个模块   **模块级**已归属 527（逐位 89 / 观测 438 / 推断 0 是模块档位加权）
                              **函数级 313/438 = 71.5%**（剔 na 口径；含 na 是 313/527 = 59.4%）
未做 0 ｜ 完全未知模块 0
GDExtension 类              **原版 12 个**（`docs/02` §16.2 三份 12 元清单）+ **我方 3 个**（`GW2Rebuild` / `FunctionDrawer` / `ObstacleDrawer`）= 15，全部节点化
协议                          74/74 字段 + 74/74 判别值 + 7 个枚举全集
348 个函数有原版真名 + x86 地址（fixtures/name_to_addr.tsv）
```

**"100%" 的准确含义**：所有能被 `panic::Location` 锚定的游戏函数，
都有一个能指到证据（地址或文档小节）的 Rust 实现。**它不等于"源码还原完成"**，因为：

⚠️ **527 只是"游戏函数"的一部分**：x86 目标 `.text` 里 Ghidra 认出 **13,263** 个函数，
只有 **527** 个引用 `src/*.rs` 的 `panic::Location`（可归属）。**但那 12,736 个不是"我们还没做的源码"**——
T86 用 Android 未剥离的 `.symtab` 做了全量分类：`na`（std 单态化 / gdext 宏产物 / 编译产物）**9,104 = 68.6 %**、
`real-missing` 542、`unknown` 3,208（信息天花板）、`implemented` 409
⇒ **真正还差 ≈555 个函数**（游戏本 crate 需手写 ≈964，已实现 409），集中在 `module_container` / `game_state_manager` / `setup_control` / `root_node` / `event`。详见 `docs/06` §134。
（纯计算函数、闭包、泛型单态化）—— 进度尺量不到它们。
（另一层分母：Android 2.0.60 的 `FUNC` 18,793 个、名字含 `graphwar` 的 1,300 个，是 arm64 口径，别与 13,263 混用。）

**名字的现状**：可归属的 527 里，**348** 个有原版真名（三份符号表并集，`fixtures/name_to_addr.tsv`），
**179** 个无名（138 个只能给到源函数名/族，41 个只能标未知）。
采样器本体 `0x3c2530` 与求值器 `0x4eb9d0` **名字是拿得到的**：`tools/sym_match.py` 按
「函数顺序 + 体量比」把 arm64 符号对到 x86（`0x3b5374`/1020 B ↔ `0x3c2530`/1680 B，比 0.61）
⇒ `graphwar_shot_calculator::GraphwarShotCalculator::calculate_function`；
`0x3c5f70` = `calculate_function_offset_str`。
⇒ 限制不在"名字完全不可得"，而在**没有候选符号的那批**（ICF 合并 / 内联 / 纯数据）与
**12,736 个连 `Location` 都没有的**（结构指纹只能给同源候选：预注册 76.4% / 并列桶最高 78.2%，`docs/02` §35）。

### 对拍现在多准（**三条驱动轴必分开报**）

同一份 **401 份定格快照**（语料口径见 `docs/06` §24.2：目录里 403 个文件 = 回放 401 + 元数据 2；
本机复算时 `replay_attrib` 报"文件 286（读失败 115）"—— 115 份是**没有结算窗口**的回放，不是读崩），
三条驱动轴的分母都是 **1080 个结算批**，但**数完全不同**：

| 指标 | `fire`（每发一次 `Match::fire`） | `batch`（`Match::fire_batch`） | `batch_conv`（收敛层 `ConvPredictor::fire_batch`） |
|---|---|---|---|
| 内容命中（报文逐字段） | **647 / 1080** | **647 / 1080** | **637 / 1080** |
| 种类序列命中（只看种类顺序） | **1075 / 1080** | **1075 / 1080** | **1075 / 1080** |

另有两条**延迟段**指标（只有 `batch` 轴有）：死亡集合 **366 / 385**（漏报 0）、挖洞点 **207 / 294**
（分母是"有可比对象的批"，**与 1080 不是一根轴**）。

**为什么必须写轴名**：上一轮真出过事故——下游报「种类序列 1074」，把它记成 `batch` 轴的实际是
`batch_conv`，而 `batch` 轴当轮是 915（`AGENTS.md` §C）。**同一个指标在三条轴上完全不同。**

**别把"种类序列"当进度**：`1075 / 1080` 只说明消息**种类**的顺序对了，同批报文里的**值**可能还错；
最严的"内容命中"在同一根轴上只有 `647 / 1080`。整局**完全一致**（消息级、全批全中）的更少。

复跑（**不给可复跑命令的数字一律当未验证**，`AGENTS.md` §C）：

```bash
export CARGO_HOME=<WS>/.cargo-home CARGO_TARGET_DIR=<WS>/.agent-work/<topic>/target
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive fire  --policy default --json f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir <快照> --drive batch --policy default --json b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir <快照> --drive batch --policy strict --json c.jsonl
python3 tools/bit_exact_attrib.py --json b.jsonl      # 延迟段两条 + 失败分桶
```

### 能不能真的跑起来

两个必须先分清的东西：

| | 现状 |
|---|---|
| **12 个 GDExtension 类的逻辑** | ✅ 全部还原（在 `src/`，纯 Rust、可测） |
| **把它们变成真 Godot 节点** | ✅ **全部节点化**。headless 断言按脚本计（**14** 个脚本、共 **1,933** 条）：`entity_drawer_check` 366 / `assemble_check` 244 / `draw_classes_check` 235 / `signal_classes_check` 155 / `play_flow_check` 206 / `function_drawer_check` 132 / `base_classes_check` 117 / `obstacle_drawer_check` 116 / `plane_on_screen_check` 96 / `curve_on_screen_check` 96 / `recovered_view_check` 57 / `process_loop_check` 66 / `gdext_check` 24 / `spike_class_check` 23 —— 全 **0 failed** |

绑定层有两条路，**已量化**（`docs/18-build.md` §10）：

| | 手写绑定（现状） | 官方 `gdext`（原版用的就是它） |
|---|---|---|
| 依赖树 / 冷编译 / `.so` | **1 行 / 7.96 s / 781 KB** | 32 行 / 161.6 s / 5.45 MB |
| 一个带 `_draw` 的类 | **800 行**，且**没有虚方法表** | **92 行**，虚方法表由宏生成 |
| 源码保真 | ✗ 是我们的发明 | ✅ 原版 `.rodata` 里留着 `gdext-…/godot-core/src/registry/class.rs` |

⇒ 骨架已按 **cargo feature `gdext-bindings`** 并入（**默认关闭，零风险**）：
关闭时零依赖、**1769** 条测试全绿；`--features gdext-bindings` 时 **1875** 条全绿（2026-11-26 实测）。所有节点的 `_draw` / `_process` 真被引擎调到。

### 三个"白捡的"证据源（别再从零挖）

这一晚最大的进展**不是多写了多少代码**，而是找到了三份"现成的答案"，写在这里避免以后重复劳动：

| 来源 | 拿到了什么 | 为什么会有 |
|---|---|---|
| **Steam 2024-07-30 的 Linux 版** | **未 strip** 的 `.symtab`：13,086 个 FUNC、1,315 个含 `graphwar` ⇒ **78 模块 / 165 类型 / 290 个源码级方法名**（`docs/02` §18，`tools/symtab_dump.py` 一条命令复现） | 那一版作者忘了 strip |
| **Android APK 里的 `libgraphwarrust.so`** | **同样是 2.0.60、同样未 strip**（18,793 个 FUNC）；`project.binary` 里 `version = "2.0.60"` 与本项目目标同版 | 同上 |
| **`panic::Location` 跨架构不变** | 用它做桥：两侧 `src/*.rs` 的 `(文件,行,列)` 三元组 **2,035 / 交集 2,035 / 差 0** ⇒ 同源硬证据；由此把 **327 个原版函数名钉到 x86 地址**（`fixtures/name_to_addr.tsv`，`docs/02` §20/§21） | `Location` 是编译期常量，`strip` 删不掉 |

**方法论**：`strip` 只是删除元数据，**同一程序的别的构建/别的平台里，那份元数据往往还在**。
这次"多找一个平台"比"硬啃汇编"划算得多。

⚠️ 两个反例，别重犯：
① 2026 那三版 `.so` 尾部那 793 KB **不是符号表**，是 2024 版 `.strtab` 的下半截死数据（`docs/02` §19）；
② 2024 版 `.pck` 里那 313 个 `.svg` / 249 个 `.gd` 路径串**不是文件**，是 `.import`/`.remap` 记录的源路径（素材源文件确认拿不回来）。

### 两类"非确定性"的现状

按"**结果是否由输入决定**"分两类（[06 §17.2](docs/06-verification.md)）：

| 类 | 判据 | 我们的两处 | 现状 |
|---|---|---|---|
| **A. 可复现，缺一份未捕获的熵** | 补一份熵就够 | **回合出场顺序**与**开局广播批内顺序** | **已实测**（[113](docs/archive/113-hashmap-determinism.md)）：开局 13 类广播顺序逐局不同，约占一局 **45%** 报文；钉住 `getrandom` 的 16 字节后跨进程一致，连 ChaCha 种子一起钉则 **345/370 帧逐字节相同** ⇒ 属"**可复现但缺一份未捕获的熵**"，不是"做不到" |
| **B. 本质不由输入决定** | 再补多少输入也不够 | **25 s 墙钟截断**（依赖机器速度）、**多客户端竞态**（依赖调度） | 只能定**退化口径**并写死；口径见 [06 §17.2](docs/06-verification.md) |

⇒ 只有 A 类那一条是"补熵就能逐位"；B 类那两条永远只能是"退化口径"。别把这两类混成一类。

**Rust 实现状态**：`math_function`（解析/求值/反打印）/ `graphwar_path_calculator` / `graphwar_shot_calculator`
（含 `settle`）/ `plane` / `events` / `graphwar_life_manager` / `turnstate` / `graphwar_turn_manager` /
`graphwar_level_generator` / `graphwar_function_evolutionator` / `graphwar_tick_handler` /
`graphwar_replay_player` / `graphwar_game_server` / `game` / `server` / `graphwar_play_screen_control`
均已可运行；桥接层在 `src/_scaffold/`（`api` / `protocol` / `broker` / `capi` / `gdext*`）。
**`cargo test --offline` 全绿**（条数每轮在变，**别把它当进度**——见 `AGENTS.md` §0.2）；
`src/` 根目录现有 **80 个 `*.rs`（其中 59 个 `graphwar_*.rs`）＋ 3 个同名子目录**（`graphwar_level_generator/` `graphwar_shot_calculator/` `math_function/`），另有 `src/_scaffold/` 里 **33 个**我方自造 `.rs`（现算：`ls src/_scaffold/*.rs | wc -l`）。⚠️ 原版模块总数是 **78 = 62 个 `scope=graphwar` + 16 个 `scope=other`**（`docs/coverage-matrix.tsv`），**旧读数「58 个 `graphwar_*.rs` + 12 个非前缀模块」已作废**；口径与复算命令见 [`docs/02`](docs/02-module-map.md) §17 开头。
### 客户端自检的口径（`bash client/run.sh selftest`）

**717 不是版本号，是"四个前置条件全齐"的读数**（2026-11-26 在 master `778a312` 上实跑；
详见 [`docs/18`](docs/18-build.md) §10.3.4）：

```text
@@SELFTEST_COVERAGE groups=33 checks=717 expected=717 missing=0(claimed 0 / degraded 0 / silent 0)
SELFTEST 717 passed, 0 failed, 1 skipped
```

四个前置（**全部是环境，不是代码**）：
①`client/assets/` 齐备（用**你自己的** `Graphwar.pck` 解，**音频要先解再 `--import`**）；
②`cargo build --offline --example serve_match`；
③可写 `HOME`；
④真回放在 `$HOME/.local/share/godot/app_userdata/Graphwar/replays/`（`selftest.gd` 只读这个原版路径）。

**缺一个就降级，而且现在会自己报出来**（96 号：`missing` / `silent`）：
缺 ④ 实测 `654 / 0 / 3 skip`、`missing=63(degraded 63 / silent 0)`；缺 ① 的历史三档是
`591 / 667 / 618`（2026-11-07 当轮读数，**本轮未复测**）。缺 assets 时 `failed == 2` 的两条是
**逐字固定**的（皮肤图标取不到 / 缺字体宽度）——它们不是回归。

⚠️ **判据只有 `missing==0` 且 `silent==0`**，别拿 `passed` 数当判据，也别拿别的机器上的数当基线。
模块全集与行号下界见 [`docs/02-module-map.md`](docs/02-module-map.md)。

## 文档

全部文档的索引（现行 / 已归档 / 已并档）见 **[`docs/INDEX.md`](docs/INDEX.md)**。
**一份文档一个主题**：同一主题只有一篇现行文档，已归并的进 `docs/archive/`。
`docs/` 下现行 **31 篇**（`ls docs/*.md | wc -l`；审计发现原记 29，实测 31），`docs/archive/` 另有 **125 篇**过程档案。
本表只列**现行**的与少数必须知道的指针，不是全量清单。

| 文档 | 内容 |
|---|---|
| [HANDOVER.md](docs/HANDOVER.md) | **给上下文压缩后的人/自己：一篇替代全部** |
| [00-status.md](docs/00-status.md) | 状态总览：什么已完成、什么只观测、什么还空白 |
| **[15-end-to-end.md](docs/archive/15-end-to-end.md)** | **端到端：从敲下函数到有人死亡（建议先读这篇）** |
| **[06-verification.md](docs/06-verification.md)** | **如何证明复原正确**：证据分级、静态 oracle；**§17 = 整机"逐位相同"的口径与三处做不到的地方** |
| [01-architecture.md](docs/01-architecture.md) | 整体分层：Godot 外壳 / GDExtension 内核 / 资源包 |
| [02-module-map.md](docs/02-module-map.md) | ~90 个模块的清单、职责、函数↔模块映射；**§13 = 逐模块观测、§14 = 覆盖面口径** |
| [03-function-language.md](docs/03-function-language.md) | 玩家输入的函数语言：文法、优先级、全部怪癖 |
| [04-path-sampling.md](docs/04-path-sampling.md) | 等弦长二分采样：算法本体与全部常量 |
| [05-shot-pipeline.md](docs/05-shot-pipeline.md) | 一次开火的完整链路：位置 → 修正 → 采点 → 广播 |
| [07-protocol.md](docs/07-protocol.md) | 事件枚举、字段、变体顺序与传输线索 |
| [08-plane.md](docs/08-plane.md) | 坐标变换、碰撞掩膜、y 轴方向与光栅化舍入 |
| [16-reproduce.md](docs/archive/16-reproduce.md) | **如何验证这份复原**：跑测试、真值来源、复现环境、环境坑 |
| [17-resources.md](docs/17-resources.md) | 游戏资源还原：PCK v4 格式、`rsc/` 生成与为何不入库 |
| [18-build.md](docs/18-build.md) | **构建与真引擎验证**：cdylib、`gdext_rust_init`、类/方法注册、`.pck` 启动（原 19 并入 §6） |
| [24-network-protocol.md](docs/archive/24-network-protocol.md) | **网络协议抓包还原**：帧格式、LAN 广播、真实夹具（全量事件清单见 [96](docs/archive/96-protocol-coverage.md)） |
| [25-live-collision.md](docs/archive/25-live-collision.md) | 碰撞链路端到端验证（整关 4 发 / 6 发回放；含 `step=0.5` 勘误） |
| [30-kill-semantics.md](docs/archive/30-kill-semantics.md) | **穿过即死，但不挡弹道** |
| [39-punch-hole.md](docs/archive/39-punch-hole.md) | **障碍摧毁 = 命中点挖洞**（frida 实证） |
| [41-turn-state-machine.md](docs/archive/41-turn-state-machine.md) | 回合状态机（13 次迁移逐个相同） |
| [43-turn-message-sequence.md](docs/archive/43-turn-message-sequence.md) | 一回合的报文顺序 |
| **[47-turn-order-random.md](docs/archive/47-turn-order-random.md)** | **回合出场顺序**（吸收 59/60：已证伪来自 ChaCha 流；后续实测见 [113](docs/archive/113-hashmap-determinism.md)） |
| [61-levelgen-rust.md](docs/archive/61-levelgen-rust.md) | 关卡生成的 Rust 实现（逐位复现 13/13） |
| [62-server-loop.md](docs/archive/62-server-loop.md) | 能跑完整一局的服务端；**§5 = 自建客户端连真服务器（原 64，未打通）** |
| **[65-life-rules-confirmed.md](docs/archive/65-life-rules-confirmed.md)** | **生命/致死规则：现行唯一文档**（吸收 27/63：无血量 / 友军致死 / 按弹道先后） |
| [78-replay-files.md](docs/archive/78-replay-files.md) | Replay 文件：位置、格式、能拿到什么 |
| [86-simultaneous-turns.md](docs/archive/86-simultaneous-turns.md) | **同时回合制的击杀结算顺序**：几何并行、事件按飞行时间 |
| [88-coverage-matrix.md](docs/archive/88-coverage-matrix.md) | **覆盖面矩阵**：我的"绿"到底盖住了多大一块 |
| [89-real-step.md](docs/archive/89-real-step.md) | 实况步长 **0.01**，以及早停缺陷的定位全过程 |
| [90-anti-waste.md](docs/archive/90-anti-waste.md) | 防无用功守则（开工必读；含地址空间换算与 REA 陷阱） |
| [91-bisection-loop.md](docs/archive/91-bisection-loop.md) | 二分循环的逐条汇编：`lo = x` **且** `hi = mid2`（改码依据） |
| [92-ui-inventory.md](docs/archive/92-ui-inventory.md) | 客户端界面台账（15/15 界面，运行时枚举） |
| [96-protocol-coverage.md](docs/archive/96-protocol-coverage.md) | **协议事件全量清单：73/73 已实现**（13 强类型 + 10 透传） |
| [101-gdc-contents.md](docs/archive/101-gdc-contents.md) | `.gdc` 常量/标识符/函数/伪源码（105/105） |
| [103-disk-levelgen.md](docs/archive/103-disk-levelgen.md) | `0x4ea6dc` **不是**关卡生成器；关卡只有两种 |
| [104-recovered-project.md](docs/archive/104-recovered-project.md) | GDRE 整项目恢复：静态场景属性，与 `92` 运行时台账对拍 |
| [108-client-rebuild.md](docs/archive/108-client-rebuild.md) | **Godot 客户端重建**：15 界面、命令键协议、字体/图标策略、自定规则台账 |
| [109-kernel-turn-aigen.md](docs/archive/109-kernel-turn-aigen.md) | 射手轮转与按士兵的 AI 进化层 |
| [110-gen0-and-variantb.md](docs/archive/110-gen0-and-variantb.md) | 第 0 代种群来源、变体 A/B 的分派条件 |
| [111-audio.md](docs/archive/111-audio.md) | **音频**：10 个导入产物四道校验、`humm.wav` 由 Rust/hound 解析、播放链路与音量立即数 |
| [113-hashmap-determinism.md](docs/archive/113-hashmap-determinism.md) | **HashMap 迭代序的运行时实证**：45% 报文、钉熵后 345/370 帧相同 |
| [114-event-tags.md](docs/archive/114-event-tags.md) | **事件判别值实测表**：72 条、四道自校验 |
| [115-broker.md](docs/archive/115-broker.md) | **broker 协议 + 实现**；`--broker_address` 在这个构建里是死的 |
| [116-kernel-api.md](docs/archive/116-kernel-api.md) | **内核暴露给 Godot**：`GW2Rebuild.path_calculate` 与 `.gdextension`/`--import` 陷阱 |
| [117-server-wiring.md](docs/archive/117-server-wiring.md) | 回合轮转与 AI 进化接入服务端循环（25 s 预算生效） |
| [118-campaign-data.md](docs/archive/118-campaign-data.md) | **战役 21 关**：数据位置、`campaign.save` 格式、21 关全参数表（385 份回放交叉验证） |
| [120-hit-test.md](docs/archive/120-hit-test.md) | **命中判定接内核**：`GW2Rebuild.hit_test`，与 `settle` 只有一份实现 |
| [121-visual-fidelity.md](docs/archive/121-visual-fidelity.md) | **客户端视觉保真**：启动灰闪、深绿取值、图标改真资产；§7 = 仍存在的差异 |
| [122-self-hit.md](docs/archive/122-self-hit.md) | **射手不自伤 = 按实体 id 排除**（指令级） |
| [123-target-reset.md](docs/archive/123-target-reset.md) | **目标「打不全就全部复原」**：形状已钉住（翻 alive + 广播 `LifeInfo`）、判定点未知；逐关特殊规则复核 |
| **[107-docs-consolidation.md](docs/MIGRATION.md)** | **文档技术债清理**：家底清单、归并映射、改掉的陈旧断言 |
| [AI.md](docs/archive/AI.md) | **AI 函数进化（唯一权威）** |

已归档的 **125 篇**（其中 `archive/ai/` 12 份 AI 逐轮记录）与 5 份"已并档"占位指针不再在此列出，
见 [`docs/MIGRATION.md`](docs/MIGRATION.md)（旧文件 → 归档/吸收 的完整映射）与 [`docs/INDEX.md`](docs/INDEX.md)。

## 对外接口

**GDExtension 方法**（`GW2Rebuild` 类；`docs/116`、`docs/120`）：

```
GW2Rebuild.path_calculate(expr, x0, y0, direction)
    -> { ok, points: PackedVector2Array, offset, error }   弹道点序列（棋盘坐标）
GW2Rebuild.hit_test(points, obstacles, soldiers)
    -> { ok, hits, hit_points, first_hit, stop, blocked, error }   掩膜命中判定
```

**C ABI 符号**（为对拍自加，`docs/16`）：

```
gdext_rust_init                                            Godot GDExtension 入口
gw2_parse_len(text)                                        -> token 个数
gw2_shot_points(text,x0,y0,step,flip,ode,out,cap)          -> 点数（xy 交替写 out）
gw2_correction(text,x0,y0,flip)                            -> 修正常数
gw2_rasterize(x,y,size,out,len,fill)                       -> 0（写掩膜）
gw2_is_occupied(mask,len,x,y)                              -> 1 命中 / 0 空
gw2_simulate(text,x0,y0,step,flip,ode,obstacles,n,count)   -> 首个命中序号 / -1
```

注意：这 6 个 `gw2_*` 是**我们为对拍自加的验证接口**，不是游戏原扩展的接口面——
原扩展只暴露 12 类 25 个方法，且几乎全是 UI 回调（`18` §6.5）。

## 目录

```
docs/        逆向得到的实现说明（31 篇现行 + archive/ 125 篇过程档案）
src/         Rust 复原实现：**文件名 = 原版模块名**（`graphwar_*.rs` × 58 + 12 个非 graphwar 模块），
             我方自造的桥接/工具在 src/_scaffold/；对照表见 docs/02-module-map.md §17
client/      Godot 4.7.2 重建客户端（15 个界面；媒体资产不入库，用 tools/extract_assets.py 从自己的 pck 解）
tests/       与真二进制对齐用的用例（64 个 `*.rs`；**条数会变，别写死在这里** —— `AGENTS.md` §0.2）
fixtures/    真值夹具（已入库）
tools/       分析脚本（含 extract_assets.py / parse_replay.py / campaign_data.py 等离线工具）
rsc/         ← gitignore，用 tools/pck_extract.py 生成
```

本仓库**不存放任何媒体文件**：`.svg / .ttf / .png / .tres / .tscn / .pck` 一律不入库（版权 + 体积）。
`client/assets/` 由使用者自己的 `Graphwar.pck` 生成，已 gitignore。

## 与上游工具链的关系

真值判定不在本仓库：`../analysis/emu.py` 用 unicorn 把 `.so` 当库调用，
`graphwar_curve.py` 是已证明逐位一致的 Python 参照实现。本仓库的代码若改动，
必须回到上游那套对拍里验证，而不是自证。
