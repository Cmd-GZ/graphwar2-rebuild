# Windows 源码客户端交付状态 — 2026-11-30

> **来源与适用范围（2026-11-30 证据层吸收，t151 加）**
>
> 本文件是 **PR #1（`origin/pr/1`）原文**，描述 PR 作者那棵 **Windows 重建树**的交付状态。该 PR **未被整包合并**；本仓库只吸收它的**证据层** —— `tools/windows_*_probe.py`（+2 个 `.rs` 候选适配器）与 16 份可指回「原版 DLL sha256 `ab490af6…b69fb8` + RVA + 输入」的真值/静态锚夹具，逐份账见 `fixtures/pr1_evidence_absorb_plan.txt`。
>
> ⇒ 读本文必须知道的四条局限：
> 1. PR 树里的 **`client/**`、`src/_scaffold/windows_math.rs`、`tools/run_client.py`、`tools/package_open.py`、`tools/recover_font_data.gd`、`licenses/*`，以及那批运行时收据**（`windows_official_*` / `windows_timing_*` / `windows_reentry_*` / `windows_campaign_*` …）**都没有随证据层进入本仓库**；文中指向它们的链接已就地标成「未随证据层入库」。
> 2. 因此凡是「自测通过多少条」「独立包构建多少秒」「PNG/MP4 导出」这类段落，在本仓库里**没有可复跑的对象**；按 §0.2 它们属于**回归保护**，不是复原进度。
> 3. 文中**仍然有效、且已入库并可本机复跑**的是「Windows 数学与完整弹道对拍」「粒子/效果原指令」「执行时序原指令」这几块的**原版侧**证据；复跑命令与读数见文末「本轮复跑状态（Linux x86-64）」。
> 4. 文末「仍未达到 1:1 的具体范围」**原样保留** —— 如实登记未 1:1 的范围正是收这份文档的理由。


当前阶段实现已实跑官方房间发现与 Normal/ODE × 顺序/同时对局、真实双栈多客户端房主、LAN 与 scoped IPv6、私有战役 authority、函数历史、真实 gzip 录制/回放、PNG 与 H.264/MP4 导出。本轮补入 Windows 原指令对应的生命、挖洞、效果排期、TickReply 门控和重入时钟修正，完整原生回归与客户端自测重新验证。独立包每版使用各自空 Cargo home/target 离线构建，旧封存版本与 2026-11-30 新包分别记录，不能互相替代验收。当前机器摘要见 windows_delivery_verification.json（PR #1 树路径 `../fixtures/windows_delivery_verification.json`，**未随证据层入库**）。

**整体源码结构、所有交互与原版 1:1 一致仍未完成。** 尤其不能把新房主桥接层、重写的 GDScript 控制器或测试通过条数当作原版源码恢复。本页按证据区分已观测行为、逐位对拍和明确缺口，取代本页旧版“房主、LAN、媒体导出尚未实现”等已经过时的描述。

## 证据口径

- **逐位**：直接与 SHA 固定的原版函数输出比较，或校验原始资源字节。
- **观测**：能指到 Windows 原指令、真实网络报文、真实窗口或实际文件输出；只覆盖所记录的运行。
- **推断/自有实现**：桥接、调度或策略由本项目选择，未证明是原版实现。
- **未知/缺失**：缺少材料或还未验证；不计为完成。Rust/Godot 测试只保护回归，不代表复原百分比。

## 样本、资源与源码边界

| 对象 | 本机实测 |
|---|---|
| Graphwar.exe | PE32+ AMD64；129,610,560 字节；SHA256 `49a45569f0153205a1b8eafa1d8763ebb15fa61f0ffc6a528cb469b7f93e8f8d` |
| 原版 graphwarrust.dll | PE32+ AMD64；41,259,197 字节；SHA256 `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8` |
| 游戏/引擎 | 游戏 2.0.60；PCK 记录 Godot 4.7.0；原版运行时为 4.7.stable.official.5b4e0cb0f；重建验收使用公开 Godot 4.7.2 |
| 内嵌 PCK | v4；起点 109,041,152；长度 20,569,396；相对 file_base=112；目录相对偏移 20,509,760 |
| 原始资源 | 692 条，全部 MD5 有效；逐文件 SHA256 与现有清单 692 行一致，无增删变化 |
| 客户端资源 | 148 个纹理、字体等资源，10 个音频文件，21 条原版工程设置；启动前按清单长度和 SHA256 校验 |

提取器支持独立和 EXE 内嵌 PCK v2–v4，检查包内 MD5、偏移边界及路径；运行客户端加载本项目源码编译的扩展，**不加载原版 graphwarrust.dll**。原版 DLL 只用于单独的逆向对拍工具。首次提取命令：

```powershell
python -I -X utf8 tools/extract_assets.py --pck gw2/Graphwar.exe
python -I -X utf8 tools/pck_extract.py --pck gw2/Graphwar.exe --out .reference/windows-pack --verify
```

旧结论“没有独立 TTF 条目，因此原始字体已丢失”已更正。公开 Godot 的 `FontFile.data` 实际恢复出两份 TrueType 数据：EraserRegular 128,312 字节，SHA256 `15376fd01cf29e8cb7f5dedf7f44ef68a2feffde90095bbbb3070bb523707856`；ComicRelief-Bold 80,704 字节，SHA256 `73d5f4ecd425845b24654055eddfd758ccd1ea99e04b9de72efdda139fc26dfd`。工具为 recover_font_data.gd（PR #1 树路径 `../tools/recover_font_data.gd`，**未随证据层入库**），清单随本地资源包保存；源容器未改动。其余字体/SVG 的原始编辑源仍未验证。

原版 Rust 源文本和构建工程没有从二进制取得。原创重建实现与工具、ZPL-2.1 数学适配代码、MPL-2.0 绑定/封装和其他依赖分别保留许可证；恢复文本、场景和媒体的原有权利不因重建而改变。独立本地包附 `RESOURCE_NOTICE.txt`，没有声称整个素材包符合 OSI 开源许可。

## 独立构建与运行

完整前置及操作见 [客户端说明](../client/README.md)。Windows 源码重建需要 Python、Rust MSVC 工具链、Visual Studio C++ Build Tools、Windows SDK，以及固定版本的 libclang/NASM。公开构建工具包的来源、SHA256 和完整许可由 package_open.py（PR #1 树路径 `../tools/package_open.py`，**未随证据层入库**） 保存，启动器可通过相对路径配置它。

```powershell
# 原工作树：使用已准备的公开 SDK 包；已有资源通过校验后不需要原版样本。
python -I -X utf8 tools/run_client.py prepare --offline --build-tools .reference/build-tools-public-20261129
python -I -X utf8 tools/run_client.py run --offline --build-tools .reference/build-tools-public-20261129

# 在新的仓库外目录准备独立源码/资源/vendor/公开引擎包并实际离线构建。
python -I -X utf8 tools/package_open.py --out C:/Graphwar-II-standalone --build-tools .reference/build-tools-public-20261129 --offline --verify
python -I -X utf8 tools/package_open.py --check C:/Graphwar-II-standalone
```

前轮已封存独立包位于 **PR 作者本机的一个独立包目录**（本仓库没有这条路径，也不复现；路径已按「不含本机绝对路径」的规矩删掉）；本段至旧包导入表的数字只对应该版，后续新包单列。包不含原版 EXE/DLL、Git、原工作树 target 或私有参考工具；携带源码、锁文件、vendor 依赖、已校验资源、恢复文本、公开引擎与构建工具及许可证。`run.cmd` 使用包内引擎导入并启动已独立构建的 DLL；修改源码后用 `build-offline.cmd`，需要上述源码工具链。

独立验收先使用空 `.build/cargo-home`、独立 `.build/target` 和 104 个外部依赖包（含项目共 105 包），离线 release 干净构建基线耗时 **2 分 29 秒**。最后发现并修正回放结算报告后，在同一独立目录和保留的自有依赖缓存中完成 **40.69 秒离线增量 release 构建**；这一步没有冒充第三次空缓存构建，也没有使用主工作树产物。最后源码及 Cargo 输入逐文件核对一致，delta 和各阶段证明分别保留。

最后 DLL 的实际运行验收包括：158 项资源无需原样本即可校验，import 无错误，回放导航 133/0、玩法/回放 230/0、设置 18/0，真实 PNG/MP4 输出与全部 350 个 H.264 样本解码。使用**包内最后编译的** release serve_match 的完整自测为 **697 passed / 0 failed / 3 skipped**，仍明确缺历史回放 63 条；实际 `run.cmd --quit-after 3` 退出 0，无引擎错误。最终 DLL SHA256 为 `9166575246d0c34de1006eb9de47cbd489d3a233173482df8e03e9a8c83f457d`。主会话另核对包内修正源码与工作树字节相同，实际查看最终主菜单和回放棋盘 PNG，并查询确认本项目的 Godot/测试服务端进程已退出。

`PACKAGE_INFO.json`、`PACKAGE_MANIFEST.tsv` 与 `build-info/final-runtime-verification.json` 记录最后版本，原干净构建和修复前证明另行归档；没有把旧 DLL 的验收结果标成最后版本。

发布版静态链接 CRT。最终实际导入为 Windows 系统库 KERNEL32、WS2_32、同步 API、bcryptprimitives 和 ntdll（导入表大小写可重复），没有 VC/MinGW 私有运行库依赖。libclang 自身需要的 Microsoft VC x64 runtime 是**构建时**前置，包未从 System32/Python 复制 Microsoft DLL。

**2026-11-30 新包**位于 PR 作者本机的另一个独立包目录（同上：本仓库没有这条路径），旧包未覆盖。新目录、空 Cargo home/target、锁定 vendor 依赖下实际离线 release 构建 **126.922 秒**，DLL 12,657,152 字节，SHA256 `c7b85cd6caaf64e05b2bccf7d66d46b663a42e97f21dd4cb73d3f1d6efc898d4`；主会话独立核对该哈希。105 个 Cargo 包含本项目，158 项运行资源校验通过，PE 导入仍只有 Windows 系统库。没有复制主工作树或旧包的 DLL/target。

新包首次公开引擎 import 在报告开始处理原始 ComicRelief-Bold.ttf 副本时以 `0xc0000005` 退出，失败日志保留，**未建立崩溃根因**。这些副本属于 FontFile.data 取证导出，生产主题使用原 `.fontdata`，没有引用副本。现由导出器与打包器将可选 `recovered-fonts` 目录标为 `.gdignore`，原字体容器、两份 TTF 和清单字节均保留。排除该取证目录后严格 import 退出 0、无引擎错误；新版导出器另在空工程实际运行，两份字节数、SHA、魔数与已保留清单完全相同，也实际生成 `.gdignore`。

该**新 release DLL**实跑回放 **133/0**、玩法 **230/0**、设置 **18/0**、完整自测 **697/0/3 skipped**（34 组、697/760、缺历史语料 degraded63/silent0），`run.cmd --quit-after 3` 退出 **0**。实际主菜单渲染三帧 1600×900；媒体 PNG 为 1280×649，两个 MP4 为 1280×650，片段 **231** 帧与总结 **119** 帧全部独立解码通过。主会话已查看新包的主菜单和回放棋盘 PNG，确有实体、原障碍和 ODE 输入栏；不称为原版全屏逐像素一致。当前源码同步、最终字节清单、首轮失败和各步真实命令分别保存在新包的 `build-info/`、`PACKAGE_INFO.json`、`PACKAGE_MANIFEST.tsv`；源码 Git 提交不携带这个含原始素材的本地包。

## 真实界面与输入

Windows 原版和重建主菜单分别以公开引擎/OpenGL、60 FPS、30 帧采集，均为 1600×900；29/30 对应 PNG 逐字节相同。编号 28 的 Campaign 边框有一帧差异，编号 29 两侧均为 183,804 字节且完全相同。此证据只覆盖主菜单序列；战役及棋盘已真实渲染查看，其余屏幕不冒充已完成本次逐屏像素对拍。

37 个 Windows 文本形式的符号链接入口已改为普通 GDScript 继承包装；LF 属性保留场景多行字符串。原生输入框的根 Window `size_changed` 接线按 Windows COFF 修正；字号函数 RVA `0x35b00` 已实现：视口宽整数除 30，文本按 UTF-8 字节数与 f32 0.55 估算宽度，超宽时按输入框宽度缩小，不附加自造最小字号。ready、文本及根窗口回调和当前输入视图使用同一数值体。细节和剩余编辑行为见 [客户端证据](16-client.md) §36（`size_changed` 发射者的更正条）与 §36.6。

## 官方协议与对局

发现入口 `https://graphwar.com/graphwar_II_ip.txt` 实际 HTTP 200 返回 `69.164.213.144:42970`；真实 broker 返回四间房。Global 展示真实 GameInfo、连接中、空列表或错误，不生成占位房间。TCP 为 u16 大端长度加 UTF-8 JSON。完整 74 种事件的字段、线序、类型和线上枚举见已有 [协议规格](07-protocol.md)，连接与管理器说明见 [网络实现](09-network.md)；这些规格与本次 Windows 真实报文交叉使用，不将旧 ELF 地址当成 Windows RVA。

两个版本通道分别为 broker 的 `VersionInfo {version:"2.0.60",system:"windows"}`，及对局的 `NewConnectionRequest {major_version:"2.0",minor_version:"60"}`。本次普通房间由服务端分配 connection_id/player_id，没有观测到额外账号、密码或 token；不据此推断其他平台、商店或未运行的认证分支。

| 实际官方运行 | 检查/失败 | 原始入站帧 | 文本证据 |
|---|---:|---:|---|
| 首轮 Normal/顺序 | 14/0 | 219 | windows_official_flow.jsonl（PR #1 树路径 `../fixtures/windows_official_flow.jsonl`，**未随证据层入库**） |
| 前轮 release Normal/顺序 | 14/0 | 284 | windows_official_release_flow.jsonl（PR #1 树路径 `../fixtures/windows_official_release_flow.jsonl`，**未随证据层入库**） |
| ODE/顺序 | 16/0 | 294 | windows_official_ode_flow.jsonl（PR #1 树路径 `../fixtures/windows_official_ode_flow.jsonl`，**未随证据层入库**） |
| Normal/同时 | 16/0 | 278 | windows_official_simultaneous_flow.jsonl（PR #1 树路径 `../fixtures/windows_official_simultaneous_flow.jsonl`，**未随证据层入库**） |
| 本轮集成 DLL，ODE/同时，含自动录制 | 17/0 | 288 | windows_official_ode_simultaneous_flow.jsonl（PR #1 树路径 `../fixtures/windows_official_ode_simultaneous_flow.jsonl`，**未随证据层入库**） |

这些运行都经过实际身份、资料同步、添加 Bot、用户 Start、真实弹道/结算 ACK 到 EndingGame：

```text
Setup → WaitingForFunctions → CalculatingResults → SynchronizingResults → ExecutingResults → EndingGame
```

```powershell
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/official_flow_check.gd -- --live
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/official_flow_check.gd -- --live --ode
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/official_flow_check.gd -- --live --simultaneous
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/official_flow_check.gd -- --live --ode --simultaneous
```

驱动只选择没有玩家且处于 Setup 的房间，测试结束断开，不发送聊天。最新一轮正常退出，没有旧的信号错误或资源泄漏提示。房间编号、地址和几何是当次服务器数据，不是稳定规格。真实多人竞态、全部设置/聊天按钮、断线重入、踢人与封禁及全部版本拒绝仍未逐项验收。

## 真实房主、LAN 与 IPv6 scope

Create Game 现在实际绑定非阻塞双栈 TCP listener，再由本机客户端按普通协议加入。原生房主处理多连接身份/资料、设置、队伍、士兵、Bot、聊天、真实 Match 对局、后台 AI、双方 ACK、结束后再开局和断开清理。Rust 实际 TCP 回归 8/0；实际 Create 界面、IPv6 自加入及 IPv4 第二客户端、模式切换、真实击杀、双方 Ending/Setup、人数下降与退出清理驱动最终 **17/0，148 条实际入站帧**，见 windows_host_final_flow.jsonl（PR #1 树路径 `../fixtures/windows_host_final_flow.jsonl`，**未随证据层入库**）。前次原始记录 windows_host_flow.jsonl（PR #1 树路径 `../fixtures/windows_host_flow.jsonl`，**未随证据层入库**） 也保留。最终驱动只提交经完整生产 sampler/hit_test 验证的函数；此前随机地图下旧测试求解器的抽点和阻塞判断会漏掉真实可行命中，已用那张真实 22 障碍地图分别验证双方合法函数，不改服务端地形、生命或 EndingGame 断言。

这部分位于 `src/_scaffold/host_server*`，**是功能性房主桥接，不是已证明的原版 GameServer 源码**。创建顺序轮转、10 秒 ACK 超时、结束后 120 tick 复位、初始两兵/上限五兵为显式自有策略。Match 的死亡、挖洞和效果排期已按本轮 Windows 指令修正，实际新 DLL 的视图消费另行验收；AI 的 ODE 采样模式和 Normal 修正后复杂度已修复，随机流及完整进化调度仍未证明与原版整体一致。

LAN 使用真实原生 UDP 向各接口 `ff02::1` 发送独立 JSON 数据报，严格间隔大于 1 秒；发送方地址含 scope，广播中的游戏 TCP 端口替换到实际发送方地址，10 秒到期删行。实跑 29/0，含真实 IPv4 UDP 来源到 TCP 加入，以及本机六接口 multicast。不能把同一主机多接口实验当成两台机器互通证明。

对含 `%scope` 的 IPv6 地址，TCP 改走原生非阻塞连接，使用 Winsock select/SO_ERROR 判定完成，并处理部分写入、背压、EOF、拒连和重连；普通地址保留原有 Godot TCP 路径。原生真实套接字回归 5/0；Godot 驱动 87/0，实际同机 WLAN link-local scope 已断言两端地址。跨两台物理机器仍未验收。

房主 broker provider 仅在显式 `GW2_PROVIDER_ADDR` 配置时启用，未把本机测试房间发布到官方 broker。SHA 固定的原版 provider handler 和原版 Event 序列化器实际接收了本地 GameInfo 更新、heartbeat、GameRemoved；精确 `::1` 哨兵替换为实际 TCP peer，端口保留，见 windows_provider_observations.json（PR #1 树路径 `../fixtures/windows_provider_observations.json`，**未随证据层入库**） 与 [复跑工具](../tools/windows_provider_probe.py)。原版发送 heartbeat 严格大于 10 秒，接收端按 heartbeat 超过 60 秒清理。关闭前 100 ms drain 是本项目为避免原版 EOF 丢弃删除帧而采用的策略；不称为恢复出的原版延迟。**本 Windows 样本已识别的普通 Create 路径不激活 provider**：`create_game` 分支只调用本机游戏服务器与本机客户端，实际游戏线程也未发现 provider 调用；大厅启动的 broker 是 `VersionInfo` 浏览通道。准确指令、线程 vtable 链和引用扫描正对照见 [windows_provider_activation.json](../fixtures/windows_provider_activation.json)。独立 provider 子系统的上层入口和默认数字端点仍未知；未识别动态路径不在此静态结论覆盖内，不能把“普通 Create 自动发布”当成该样本要求补出的功能，也没有猜成浏览端口加一。

## 本轮实际战役、历史与重入更新

本节的首批运行使用 debug DLL `120e1ecb5648666f0b0599a766a86924fe06fcd0feeee4c6064d9f74419706be`，与上面的已封存独立 release 包分开记录。战役通过私有 `::1` 原生 authority、真实身份/资料握手和普通 GameStartRequest 开始；不广播 LAN、不开 provider，也不显示为本机可加入房间。21 个关卡的模式、人数、Bot 原始难度、目标数和可选回合上限来自已恢复的关卡表。靶子独立进入真实碰撞与生命表，不伪装成能开火的士兵。

原版复原条件已补出具体写者：`level_6/8/10/13/17` 五个 setup 写开关 1，其余正常新建关卡保留构造值 0，见 [windows_campaign_target_reset.json](../fixtures/windows_campaign_target_reset.json)。原生真实 TCP 回归覆盖部分命中后原 ID 全组复原、障碍洞不恢复，以及全清和回合耗尽不复原。洞保留的区分输入实际经过同一公式两次开火，内部撞点从 `5.305711927134916` 推进到 `5.508211927134924`；曾误选棋盘边界的测试只修正候选前置，保留第二发必须推进大于 0.1 的断言。

真实 Godot 战役驱动六种场景 **170/0**：普通 0 关与 ODE 16 关胜利、7 关真实用尽一回合失败、5 关普通 AI、18 关 ODE AI、11 关同时 AI 的实际 FunctionPoints 后取消。完成的三局实际写 gzip，逐条属于当次 TCP 入站帧、时间戳等于共享原生计数器观察值，现有 parser 与原生 replay driver 都能加载到真实 EndingGame；失败不增加进度，未完成 Bot 局不保存为完成回放。真实窗口最终另跑目标场景 **124/0**，普通与 ODE 的开火前/结束后四幅 PNG 均已实际查看，确为有士兵和靶子的棋盘以及 YOU WON 结果。两次最终运行均无引擎错误或泄漏警告；不把这些节点/截图检查称为原版逐像素一致。首次测试曾因隔离进度文件前置和引用持有问题失败，原失败记录未覆盖为成功。

函数历史的原字段也已由 Windows TypeId/vtable 和 writer/consumer 指令闭环：记录是 `text + player_id + soldier_id`，没有缓存颜色；只有 corrected_function 为 Some 且 SoldierManager 查得 owner 才追加，Some 空串仍追加。界面只有默认 recent=0 与 all=1 两态；recent 清文本，all 在 WaitingForFunctions 先列当前回合，再反向遍历完整历史，不截最近 N 条、不去重，名字与颜色实时按玩家 ID 取。历史界面最终驱动 **19/0**（含 Normal/ODE 的 Y 键状态与实际输入）；原指令、空值边界、U+200B 运算符格式见 [windows_function_history_evidence.json](../fixtures/windows_function_history_evidence.json)。

微分 AI 使用真实 ODE 采样模式和未修正候选，VarY 是积分中的 y，VarDy 为 0；Normal AI 在修正后按实际 token 数加复杂度/长度惩罚，空候选也按原版形成两 token 水平路径。原 DLL 算术尾段八项、空 Normal 两条完整路径已由主会话独立复跑，0 差异；工具 [windows_fitness_probe.py](../tools/windows_fitness_probe.py) 明确区分算术尾段、求值/采样与未运行的整台评分入口，不把旧 hook 结果项夹具误称为完整适应度证明。见 [Normal 真值](../fixtures/windows_normal_fitness_truth.json) 和 [ODE 指令证据](../fixtures/windows_ode_fitness_evidence.json)。

新连接契约按 Windows 改正：主版本必须为 2.0，次版本不比较；主版本不兼容返回 ConnectionRemoved 和原文 `Incompatible version.`，非 Setup/锁定返回无附加原因的 ConnectionRemoved。玩家表上限为 10；满员的新 TCP 不加入 GSM 同步/ACK 表，但不能据此假称整个连接无其他 manager 重播。连接移除只发给目标，剩余连接接收实体清理并继续 TickReply，具体字节与订阅分发见 [windows_connection_acceptance.json](../fixtures/windows_connection_acceptance.json)。

换房残留已用真实 TCP 前后对照：旧 DLL 的 55 项检查有 4 项失败，GDScript 房间已空但原生位置、名字、函数和历史仍来自 A；新 DLL 为 **55/0**，接受空 B 或拒绝 B 都没有原生 A 残留。保留绘制节点和录制器所持容器/生命/轮转句柄，在真正新会话重建数据；时钟按原版新客户端构造为新 Instant、累计量 0、计数 0，不改变回放 seek 的时钟规则。原始 A/B 报文与原生快照已保存为 windows_reentry_observations.json（PR #1 树路径 `../fixtures/windows_reentry_observations.json`，**未随证据层入库**） 中的 12 件校验产物。另一次旧 DLL 连续战役记录没有 tick 下降，不能编造旧战役录制时间损坏来支持此修复。

战役房主另保留已完成结果到显式停止；断线后不把终局改回 Setup，替换连接会重建 Bot/靶子名单；Match 交给计算 worker 时使用缓存的权威回合数，不临时变零。当前完整原生回归覆盖终局后真实 TCP 断开、Setup 阶段重连重建，以及实际 CalculatingResults 中的回合数保持；活动对局/计算期间断开后再连的全部交错仍未直接覆盖。

旧单连接 AI 夹具的 seed 53 在新评分下 20 回合内不再结束。对六个实际 TCP 候选进行同一上限搜索后，seed 58 在第七回合产生两次真实死亡并进入 Ending；仅更换自有正对照种子，保留全部原断言、20 回合上限和数学精度，两配置 focused 均为 3/0/1 ignored，没有回退已证明的评分。

第二阶段已按原指令实现 future-tick 调度。以实际执行 tick T、命中点零基索引 I、截断后保留点数 L 计，发射 A=T+60、死亡 D=T+60+floor(I/30)、挖洞 H=T+60+floor(Istop/30)、爆炸 E=T+60+floor(L/30)，回合结束取 unsigned max(T+1, 各 T+120+floor(L/30))；全部采用 u32 wrapping，L 先转 u32 再除。障碍撞点 I=29、保留点数 L=30 等边界中挖洞比爆炸早一 tick，固定 165 tick 不是调度规则。生命 pending 队列和实际死亡记录分开；只有精确 tick 才改变存活值或地形。完整 unsigned 采样索引稳定排序后按实体保留第一次命中。进一步追踪 calculate_shot_results，确认同批障碍结算以采样索引为外层、当前回合函数顺序为内层；每次撞击立即在独立工作掩膜以原采样点挖洞，再处理同索引的下一发。全部路径先截断，随后才在各自保留路径上扫描活实体，排除射手 ID，使用严格 distance < radius。旧的整发弧长排序 S3 是已被原指令证伪的推断，生产默认已改为此循环；s1–s6 仍作为显式历史诊断保留，原冻结输入与真值表未改。指令字节、函数 SHA、原 DLL sorter、原 sampler 与真实官方输入见 [windows_execution_timing_truth.json](../fixtures/windows_execution_timing_truth.json) 和 [复跑工具](../tools/windows_execution_timing_probe.py)。

客户端 LifeInfo 的原接收分支另有 pending guard：先扫描全部待死亡 bucket，只要其中含实体 ID，真假存活通知都忽略；离开 pending 后，alive=false 用 mode=1 和当前客户端 tick 写入或覆盖实际死亡记录，alive=true 用 mode=0 清除旧记录。不能用服务端 D 替代这个客户端 tick，也不能擅自保留首次死亡时间。准确分支表、扫描和 39 字节调用参数块在同一真值文件的 wire_life_info_appendix；原生接收器已按此实现。

该阶段原生验收已实跑完整两配置，各 87 个结果组：默认 **1,979 passed / 0 failed / 2 ignored**，gdext **2,165 / 0 / 2**。这组结果对应下述 c25d18… DLL，尚不覆盖随后新识别的 TickReply 状态门控修正。生产 Host 为每个遗漏的整数 tick 提交生命/挖洞后才检查结束时刻；回放、共享视图和 Plane 分别直接读取同一时钟的整数与小数值，不把小数截断成整数。先前整套 gdext 的两项失败是自有测试的“半径闭区间”和“默认 S3”旧判据，已按原指令改正，保留原边界输入和全部冻结真值，没有降精度或删断言。主会话独立复核新增证据为 93 个原指令锚、三个函数体 SHA 和 139 项静态检查；此前原 sampler 的 294 项直接调用/捕获交叉检查与 sorter 65 项调用另行记录，不将静态检查冒称整台 GSM 原生执行。

首次统一源码 build 15.59 秒，构建目录与已安装客户端 DLL SHA256 同为 `c25d18bb5b33b78017cf406ef8d8f45d50528e67a83131de3f4046a6e3c5ae5e`。首次真实 Godot 时序验收 **48 checks / 3 failures**，实际帧与记录保存在 首轮观测（PR #1 树路径 `../fixtures/windows_timing_first_observations.json`，**未随证据层入库**）：两项漏采边界帧，另一项把网络接收时的 Host tick 当成发出时刻；已采到的 native/view 生命与效果未出现提前变化。进一步原指令复核确认 TickReply 在状态 4/5 完全忽略同步，其他状态只写 current_tick、允许回退，不调用 sync_to_now、不改 Instant/累计量。生产桥接已改为该门控，共享 Plane 分别读取同一 TickHandler 的整数与小数，真正新会话重建时钟内容。

修正后的自然运行 **54 checks / 2 failures**，两项分别漏采 A+1 和 E 精确帧；没有观测到提前死亡、提前特效或时钟不一致，无引擎错误和泄漏。完整逐帧入站计数与原失败留在 自然运行观测（PR #1 树路径 `../fixtures/windows_timing_natural_gate_observations.json`，**未随证据层入库**），没有将漏采判为通过。随后使用真实 TCP、真实 Host/View 与原生 tick producer，只控制原生经过时间输入，不写 counter、不制造事件、不在执行期强制同步，精确边界验收 **60/0**，覆盖 A−1/A/A+1、D−1/D、Host 实际提交 D 与效果 D/E。其 DLL 为 `87ef46d72478784500999767e206b9a77bf66e65e4055a4fe0676b95fe51130e`，证据见 受控时钟观测（PR #1 树路径 `../fixtures/windows_timing_controlled_observations.json`，**未随证据层入库**）；这是重建客户端的边界集成验证，不冒充自然帧逐帧一致或原版服务器全局对拍。同轮自然轮询战役六场景 **177/0**、函数历史 **19/0**、真实 TCP 重入 **55/0**，均无引擎错误。

效果的 future-source tick 与共享时钟已接通。[原版效果证据](../fixtures/windows_effect_construction.json) 恢复出原始 56B 粒子组与 48B 粒子结构；四种构造输出为 80/64/96/64 粒子，固定 U=0.25/0.75 八组与 [混合 U 四组](../fixtures/windows_effect_mixed_uniform_truth.json) 的全部已定义字段逐位一致。（**证据层吸收时补记**：这句同样是「原版 vs PR 候选」在 **Windows 上**跑出来的，候选侧未进 master；本机（Linux）**未复跑**这两份 —— 需要 win32 x64 进程内 `ctypes.CDLL(PE)`。）drawing_appendix 和 step_appendix 还记录绘制几何、颜色、过期、每粒子积分、碰撞和 phase 转换的原指令；原版嵌入依赖为 rand 0.8.5、rand_chacha 0.3.1、rand_core 0.6.4。构造工具 [windows_effect_probe.py](../tools/windows_effect_probe.py) 与 [混合工具](../tools/windows_effect_mixed_probe.py) 可复跑，实际 process seed、随机交错与 HashMap bucket 顺序仍未知。**以上为已封存 a81e0b4 阶段的证据：当时生产仍使用旧 48B helper 和自选 phase/lifetime，尚未迁入原始 group 核心。** 下述源码跟进已替换该生产路径；早期战役与封存独立包均不作为新粒子实现证明。

## 粒子核心源码跟进（封存包之后）

生产 EffectInfo 现按原版种类构造完整粒子组，不再由 GDScript 选择 phase 或寿命。四种构造、七种绘制相位、逐粒子独立子步、碰撞清零、相位切换和 wrapped 整组回收均已落地。粒子组按 HashMap 存储，组内保留 Vec 追加序；线程随机源采用原版识别到的 rand 0.8.5 / rand_chacha 0.3.1 / rand_core 0.6.4，不用 effect ID 自造种子。

外层接线保留 pending ID 的重复与顺序：缺 manager 记录或 now<S 时保留，达到源 tick 后构造并追赶一次；每次实际 live/replay tick 推进整组，process/draw 不再额外推进。暂停时保留整组，音效使用独立的 now>=S 门。进入回放时在 activate 注入检查点之前启用共享粒子时钟，避免暂停回放仍由帧 delta 移动。准确原指令与来源见 [runtime contract](../fixtures/windows_effect_runtime_contract.json)；主会话独立核对其中 **16 个原字节锚**，均与 SHA 固定样本相同。

新的 [原版 step 真值](../fixtures/windows_effect_step_truth.json) 实际调用原 DLL 得到 **603 组**输出，其中 257 组未替换障碍函数、173 组固定 false、173 组固定 true；346 组正常分支保留完整有序碰撞查询。临时 hook 和页保护恢复，原磁盘 SHA 不变。核心与生命周期的 **12 条 Rust 回归全部通过**，覆盖原版固定/混合构造字段和全部 603 组 step 输出；负 delta/NaN delta 只有静态边界测试，未伪称原生调用证明。

本次源码完整回归：默认 **1,991 passed / 0 failed / 2 ignored**，gdext **2,179 / 0 / 2**，各 89 个结果组；（**证据层吸收时补记**：这是 PR 那棵树的**回归保护条数**，按 §0.2 **不是复原进度**；且它在 master 上不复现 —— 审核实测 PR 树 `cargo test` 是 1985/2/2、不是自称的 1991/0/2；master 基线 1875/0/1，两套数字不可比。）既有严格 Godot 驱动无失败，完整自测 **697/0/3 skipped**。新增粒子驱动 headless **22/0**、实际 OpenGL 窗口 **27/0**，实测四种组的数量与 T/D/phase、f64 中心不经视图截断、未来门、真实 tick 移动、暂停帧不动以及三角形/线段/圆形实际绘制；实际 PNG 已查看。原输入夹具及旧单粒子诊断接口保留，自测的两条自选 phase/寿命判据改为原版 80 粒子与第一粒子 phase1/D15 的外部证据断言。汇总与运行 DLL 哈希见 粒子集成验收（PR #1 树路径 `../fixtures/windows_particle_integration_verification.json`，**未随证据层入库**）。

原始 process RNG 状态、跨组 HashMap 顺序、障碍销毁与粒子订阅者之间的精确投递顺序，以及原版全帧像素仍未验证。本次交付为**新源码与 debug 运行验证**；前述 a81e0b4 独立包没有重打，不能将其旧 release 验收推广为本次粒子核心的离线 release 证明。整体 1:1 目标仍未完成。

## 自动回放与原版回放时钟

网络会话已连接原版 GameRecorder 的 32 种订阅、状态过滤和 EventInfo 序列化，使用安装的共享 TickHandler 计数，在 EndingGame 边沿实际写原始 gzip 到 `user://replays/<Unix秒>`。保存发生在结束界面通知前，重复 Ending 不重复保存，Setup 清空下一局缓冲。抓包重喂到真实文件系统的驱动 38/0，仅作为离线回归。

本轮另实际完成官方 ODE/同时对局并自动得到 2,634 字节 gzip，SHA256 `ea73b5f23ecf91823c2e0e2b539f58ed5621a5c73ffc75697477e6cb5cb63d9f`，含 215 个事件，计数 21 至 46,721，末事件 EndingGame。解压文本为 windows_official_live_replay.jsonl（PR #1 树路径 `../fixtures/windows_official_live_replay.jsonl`，**未随证据层入库**）。这是**新产生的真实客户端时钟记录**，不是缺失的历史原版冻结语料。Windows TickReply 接收分支现已由原字节恢复：状态 4/5 不更新，其他状态只赋服务端计数，不重新锚定 Instant，也没有该分支的额外延迟补偿；这份早期记录仍保留当时客户端实际产生的时间戳。本地战役的真实私有权威事件流和自动录制已按上节实跑，不再登记为未接线。

回放运行已迁回 `GraphwarReplayPlayer`、共享 TickHandler 和 manager 事件注入，当前视图不再用 delta 自造播放时钟或纯 seek 代替生产播放：

- 原版 `new` RVA `0x18eae0`：导航点为 ExecutingResults tick、Explosion.start_tick+9、末事件；片段点为 WaitingForFunctions tick、末事件。排序去重，不改变文件事件序。
- `process` RVA `0x18f0f0`：每帧先取一次 handler counter 快照，派发文件序中 `<=snapshot` 的连续事件，先移动游标后回调；播放器 tick 与帧末 handler 可不同，不自动 EOF 暂停。
- `inject_events` RVA `0x18de90`：严格 `<until_tick` 派发；保留分状态强制 tick/pump 及无事件尾段追到目标；导航会暂停，首点/前点/后点使用原版边界规则。
- TickHandler 的 Instant/Duration、暂停后移基准、整周期相等时尚未 due 等均按 Windows 指令迁回；不在计数跳转时清累计时钟。

针对性 Rust 回归：回放 85/0、时钟 26/0、客户端 process loop 10/0；真 Godot 时序驱动 67/0、回放导航 133/0。最终整套驱动另发现并修正桥接报告漏报结算批的问题：现在按实际派发事件的原文件序号报告 ExecutingResults 批编号，并以实际消费游标统计已结算批数；不会仅按 `exec_tick < tick` 误判普通播放的相等边界。新增 5 条 Rust 回归覆盖同 tick 多批、普通播放与严格注入、EOF 重复和跳转同步，桥接单元组 20/0；原有 19 事件合成格式夹具和全部数值断言保留，玩法/回放驱动最终 230/0。这些回归保护实现，未证明所有管理器布局和全部视图投影与原版一致。缺失的历史回放 63 项仍保持未运行。

## 实际截图、片段与总结导出

App 三个按钮已接实际渲染控制器。PNG 使用真实 viewport 图像；片段/总结按原版回放导航推进，再通过源码编译的 OpenH264 和 minimp4 写真实 MP4。等待帧后捕获、取消清理、不落半份 MP4、临时静音恢复及持久化偏好均有实际运行检查。视频要求已有 ReplayPlayer，不将在线录制缓冲伪装成临时回放。

原版 `GraphwarVideoWriter` 的 new/add_frame/write_video RVA 为 `0x343f0/0x34640/0x33e20`。观察到 Rust openh264 0.6.1、原生 Cisco 2.4.1/2401，以及零参数 Encoder 默认配置（包括跳帧开启）。本项目选择 sys2 0.6.0 匹配原生版本，**原版 sys crate 精确发行号未知**。minimp4 固定到 `f528d5dba523f926b575c1f1f60274233890d0c7`，保留各自许可证。

| 真正渲染的新官方回放输出 | 编码尝试 | 实际输出 | 尺寸 | 文件/容器 |
|---|---:|---:|---|---|
| PNG | 一张 | 像素重读逐字节等于捕获图像 | 2160×1261 | 152,459 字节 |
| 片段，tick 46490 至 46721 含两端 | 232 | 230 帧全部解码 | 2160×1262 | 296,505 字节；345000/90000 秒 |
| 总结，4 个导航图像各 30 次 | 120 | 118 帧全部解码 | 2160×1262 | 129,511 字节；177000/90000 秒 |

奇数边缘补黑到偶数；片段每次 encoder timestamp 加 16 ms，总结每次加 500 ms；MP4 样本时钟独立为 60 fps。默认编码器确实丢弃部分尝试，receipt 分别报告尝试和实际帧，没有关闭 skip 来凑测试。实际 handler 为 VideoHandler、只有视频轨无音轨。

上述首次真实渲染控制器 18/0，主会话另独立解析 MP4 并解码全部 348 个 H.264 样本，单项验收 1/0。完整测量、地址、依赖和复跑 argv 见 windows_media_observations.json（PR #1 树路径 `../fixtures/windows_media_observations.json`，**未随证据层入库**）。

最后独立包的 DLL 又在 **1280×649** 实际窗口完成 18/0 媒体检查：PNG 71,297 字节；补黑后的 1280×650 片段为 232 次尝试、231 帧、111,471 字节，总结为 120 次尝试、119 帧、52,340 字节；全部 **350** 个 H.264 样本独立解码成功，时长分别为 346500/90000 与 178500/90000 秒。实测结果和完整 receipt 在包内 `build-info/reportfix-media/` 及 `build-info/final-runtime-verification.json`。这是另一种窗口条件，保留首次 2160×1261/348 测量，不改旧表去凑相同帧数。主会话已查看该最终截图，确为原障碍、两名士兵及 ODE 输入栏的真实棋盘。PNG 像素重读精确不等于原版画面逐像素一致；H.264 有损，未声称原版与重建码流逐字节相同。

## Windows 数学与完整弹道对拍

原版 Windows 求值器包含 MinGW x87 实现；UCRT 不能直接代替。生产求值和常量折叠使用相同兼容层：sin/cos 复现 x87 与大参数归约，exp/ln/pow 按观察到的分支和常数运算，tan/log10 对应原版 MSVCRT 路径。运行时不需要原版 DLL。

SHA 固定的直接原版调用：**sin/cos/tan/exp/ln/log10/pow 合计 30,106 个值，0 差异；UCRT 负对照 7,632 个差异**；每次调用保留 x87 CW `0x027f`。

> **2026-11-30 证据层吸收时就地更正（t151）：这句话里的「0 差异」是 Windows 上「原版 DLL 输出 vs PR 自带候选 `tools/windows_math_probe.rs` 输出」的对比，不是跨平台结论，也不要读成「30 106 个值已被独立复现」。** 三条边界：
> ① 候选实现（PR 的 `src/_scaffold/windows_math.rs`）**没有**随证据层进 master，所以本仓库里只有**原版**真值，没有这里的候选侧；
> ② 其中 `tan`(RVA `0x1374bd0`) 与 `log10`(RVA `0x1374b78`) **不是这个 DLL 的实现**，两条都是 `jmp qword ptr [IAT]` 的 msvcrt 导入跳板 ⇒ 它们的 7 850 行值来自 msvcrt，不是「本 DLL 的数学」；
> ③ 本机（Linux x86-64）用 unicorn 直接执行原版机器码复跑了全部 30 106 行：**18 422 行逐行 MATCH**，另 3 834 行因路径经过 x87 超越单元（unicorn 该单元与真硅片不逐位一致）不可比、7 850 行（tan/log10）不可复跑。复跑命令与读数见文末「本轮复跑状态」。语料包含随机位型、次正规数、正负零、无穷、NaN、巨大参数及幂边界，见 [windows_math_truth.tsv](../fixtures/windows_math_truth.tsv)。仅验证数值返回位型，不实现 errno/_matherr/浮点异常副作用。

完整生产 release 求值/折叠/采样对拍：70 个求值、104 个折叠（147 个 token 与消费下标）、224 条 Normal/ODE 路径（13,511 点、27,022 坐标位型），合计 398 组全部相同。Windows 原版与旧 Linux 真值有 2/2/3 行不同；新增 Windows 夹具并按平台选择，旧 Linux 真值、精度和输入条数未改。生成器只有候选全部一致才写 Windows 表。

```powershell
rustc --edition 2021 --crate-type cdylib tools/windows_math_probe.rs -o CANDIDATE_DLL
python -I tools/windows_math_probe.py --candidate CANDIDATE_DLL
python -I tools/windows_path_probe.py --build-from --candidate PATH_PROBE_DLL --report REPORT_JSON
```

## 回归、台账与未完成验收

2026-11-30 主会话从当前源码完整重跑两种 Rust 配置，各 **87 个结果组**：默认 **1,979 passed / 0 failed / 2 ignored**，启用 gdext-bindings **2,167 / 0 / 2**。命令如下，未用此前 1,919/2,088 或门控修正前 1,979/2,165 的旧日志替代。这是回归保护，非复原进度。Godot 严格驱动使用统一入口的逐驱动诊断策略，恢复脚本及信号驱动分别精确匹配 33/2 条预先声明的负对照诊断，其他错误仍判失败，没有全局忽略引擎 ERROR。旧单连接测试服务端保留 player230/soldier230 ID 别名，实际向两名玩家发 PlayerInfo，不额外发送冲突的玩家级 TeamInfo；新多客户端房主不使用这个旧夹具作为实现。

```powershell
cargo test --offline --locked --no-fail-fast
cargo test --offline --locked --no-fail-fast --features gdext-bindings
python -I -X utf8 tools/run_client.py check --debug --offline --build-tools .reference/build-tools-public-20261129
python -I -X utf8 tools/run_client.py selftest --debug --offline --build-tools .reference/build-tools-public-20261129
```

本轮严格 Godot 清单共 29 个驱动：**27 个实际执行、2,401 checks / 0 failed**，战役 authority 与精确时序两项按入口要求显式跳过，官方 live 对局另行运行；后三者的先前实际证据在上节分别列出，未将默认跳过计为本轮复跑。27 个驱动使用 `87ef46…51130e` DLL；三项首次失败保留：play_flow/process_loop 仍要求旧 Plane 自己推进时钟，以及 net_process 未创建服务端日志目录。现按原生共享时钟链修正两条源码检查，独立 net_process 入口先准备日志目录；只复跑受影响三项，保留原 230/67/7 条断言。恢复视图与信号负对照精确匹配 33/2 条诊断，未预期错误为 0。

随后从当前源码重新构建 debug DLL `9ce763cc19b75785be21fa652031099b8e97fdaab9e4e11396b1ecaf92251397` 与当前 `serve_match`，严格 import 和完整客户端复跑 **697 passed / 0 failed / 3 skipped**，34 组共 697/760 覆盖，包含真实服务端 36/0、在线 PlayScreen 40/0、房主/LAN 生命周期 24/0，引擎错误为 0。此前误用旧 release 服务端的 695/2 原失败单独保留，没有改玩家人数断言。LAN 夹具识别 Godot 实际返回的展开 loopback，并使用真实接口索引；历史回放仍为 `missing=63 (degraded63/silent0)`，新官方记录未混入冻结历史语料。

`function_coverage.py` 已于 2026-11-30 对当前源码重新生成并检查：F1=351、F2=69、F3=107；严格同类型 F1=265。变化来自真实 `GraphwarReplayPlayer::process` 方法和类型边界修正，不是新增地址注释凑数。这是旧 Linux 分母上的函数证据台账，不是 Windows 全能力完成率。`coverage_matrix.py --check` 因缺原 Linux `.so`/Ghidra 函数表退出 1；`global_triage.py --denom-outside --check-ledger` 因缺固定 Android 2.0.60 `.so` 退出 1，旧两份台账保留，未伪造重算，也不宣称全部历史合并门槛通过。两份 `docsec` 均通过（docs/06 为 182 节、历史断号 43/89；docs/16 为 86 节）。16 处既有死引用已按现有归档/节号就地修复，`check_doc_refs.py` 为 844 条引用、833 有效、11 已迁移、0 死引用。

发布审查同时将 37 个原为符号链接模式的 Windows 脚本入口明确提交为普通文件；文本源码与带哈希收据的夹具统一 LF，保留结构性 TSV 空末列。暂存内容中的 54 份战役、重入和时序收据逐字节复核一致，原始 EXE/DLL、媒体、私有参考目录和构建缓存均未进入提交。独立包 `--check` 现在同时拒绝清单外文件；正常、额外文件、改动字节、缺失文件四种验收均通过。

## 仍未达到 1:1 的具体范围

- 控制器、manager、函数边界和数据布局仍未全部按原版迁回 Rust；当前 GDScript 控制流程与自有桥接不是恢复出的原版源文本。
- 本地战役权威流程、真实录制、进度与 AI 模式已接通并实跑；完整关卡布局接受闭包、随机流和进化调度仍未全部恢复。future-tick 及客户端消费已接入并通过受控精确边界验收；自然帧运行仍有两项漏采，不能推广为全部原版时序 1:1。原粒子组、绘制与 step 核心现已迁入生产并有原生对拍/渲染验证；原始随机流、跨组顺序和整体像素一致性仍未证明。
- recent/all 两态及完整历史消费者已由新 Windows 指令恢复并实跑，不再以“最近 N 条”或三态猜测作实现。输入框上下键是否消费同一历史、全部动画、长按效果、声音触发与全屏时序仍未逐项对照。
- 两台物理机器 LAN/多人竞态、断线重入、房主迁移及全部拒绝/踢人/封禁分支未全部实测。
- 独立 provider 子系统的上层激活入口和默认数字端点未知。已识别的本 Windows 样本普通 Create 路径不激活 provider，不能再把其自动发布列为该样本已要求但尚未实现的行为；显式 provider 连接已由原版 handler 验证，不宣称普通 Create 自动进入官方公开房间列表。
- 商店/购买、广告、权限及移动平台组件未全部恢复或真机验证；普通 Windows 对局无额外 token 的观测不覆盖这些认证。
- 历史冻结回放、原 Linux/Ghidra/Android 固定材料缺失；其余媒体编辑源及原版 Rust 工程未取得。原始素材的开源再许可未取得。

上述范围继续登记为欠账；当前交付提供实际可构建、可运行、可联机与可导出的源码及本地独立资源包，不把局部逐位对拍推广为整体 1:1 完成。

---

## 本轮复跑状态（Linux x86-64，2026-11-30，证据层吸收）

本机只有**原版 DLL 的字节**（`.reference/windows/graphwarrust-2.0.60.dll`，sha256 `ab490af6…b69fb8`，与所有夹具登记值相同），没有 Windows x64 进程，所以 PR 的 8 个 probe（全部靠 `ctypes.CDLL(PE)`）**一个都跑不了**。为此随证据层一起落了一个**本机核对器** `tools/windows_pe_check.py`（PE 解析 + unicorn 直跑原版机器码），命令与实测如下。

| 判据 | 命令 | 实测 |
|---|---|---|
| R1 标本指纹 | `sha256sum .reference/windows/graphwarrust-2.0.60.dll` | `ab490af6…b69fb8` = 全部夹具登记值 |
| R2 静态指令锚 | `python3 tools/windows_pe_check.py anchors` | **298 条 (rva/va, bytes) 锚逐字节全中，0 例外**；另 540 条只有 RVA 的锚全部落在文件字节上 |
| R3 数学真值逐行 | `$PWD/.reference/venv/bin/python tools/windows_pe_check.py math` | 30 106 行中 **18 422 行逐行 MATCH**（其中 15 318 行走过 x87 路径仍逐位相同）+ 3 834 行 x87 不可比 + 7 850 行 tan/log10 不可复跑；**diff 0 / exception 0** |
| R4 时序真值静态 | `python3 -I -X utf8 tools/windows_execution_timing_probe.py --static-only --original .reference/windows/graphwarrust-2.0.60.dll` | **rc=0**，98 条指令锚 + 146 项检查全 PASS，8 条 Istop/L 边界控制 PASS |
| R5 三件表结构 | `python3 tools/windows_pe_check.py tables` | `windows_path.tsv` 前 8 列与既有 `fixtures/path.tsv` **224/224 行相同**；`windows_eval.tsv` 70 行、`windows_simplify_truth.tsv` 104 行（9 列） |
| R6 依赖版本串 | `python3 tools/windows_pe_check.py versions` | 6 个 `(file_offset, ascii)` **逐字节全中**；`openh264-0.6.1`、`minimp4` git rev `f528d5d` 在 DLL 内存在 |
| R7 绝对路径 | `grep -rn 'C:/Users' $(grep -o 'fixtures/windows_[a-z_0-9]*\.\(json\|tsv\)' fixtures/pr1_evidence_absorb_plan.txt \| sort -u) docs/WINDOWS-OPEN-STATUS.md` | **0 命中**（收的第 16 份真值已把 `argv[0]` 的本机解释器路径换成 `portable_command`；唯一提到该路径形状的是预注册清单在解释「为什么不收那 74 份」，属说明文字不是数据） |

**未复跑（如实登记，不写成「已验证」）**：`windows_effect_construction.json` 的构造输出、`windows_effect_mixed_uniform_truth.json`、`windows_effect_step_truth.json`、`windows_path.tsv` / `windows_eval.tsv` / `windows_simplify_truth.tsv` 的**原版侧列**、`windows_normal_fitness_truth.json` 的尾段输出 —— 都需要 **win32 x64 进程内加载 PE**（`ctypes.CDLL`），本机只做到 R2/R5 的静态与结构核对。`tools/windows_provider_probe.py`（`os.name != 'nt'` 直接拒跑）同样未复跑。

**本次对原文措辞的改动，逐条**（其余文字未动）：①「30 106 个值 0 差异」补三条边界 + 本机 18 422 行 MATCH；②效果的「逐位一致」补「Windows 上的原版 vs 候选、本机未复跑」；③「1 991 passed / 0 failed」补「回归保护、非复原进度；PR 树实测 1985/2/2，master 基线 1875/0/1，不可比」；④顶部加「来源与适用范围」，文内 18 处指向未入库文件的链接就地标注。
