# 19 · Linux、Android、Windows 与 macOS 跨平台对照

§1–5 记录官方三平台包（Linux x86-64 / Android arm64 / Windows x86-64）的二进制结构与资产比对、广告与内购（AdMob / IAP）的真实调用链、跨架构数学核心的逐位验证结果，以及 Windows 2.0.60 PE 的独立指令核对成果。§6 增补 itch.io 发行包和 macOS 双架构证据。§7–8 记录历史版本和闭包边界，§9 记录移动平台相册桥。平台结论限于各节所列样本。

- 跨平台交叉编译方法见 [`18-build.md`](18-build.md) §4
- 跨版本/跨平台尚未闭合的行为冲突见 [`CONFLICTS.md`](CONFLICTS.md)，尤其是 C-12、C-13。已关闭条目的证据等级与适用平台按各行记载。

---

## 1. 三份官方构建坐标

| 代号 | 工件 | 大小 (B) | SHA-256（前 16 位） | 架构 / 符号状态 |
|---|---|---:|---|---|
| **L** | Linux `libgraphwarrust.so`（Steam 2026-08-28 同文件） | 10,227,896 | `9a53811518e74b75` | x86-64 ELF，已 strip |
| **A** | Android 2.0.60 `libgraphwarrust.so` | 14,979,192 | `8a612e954a030f86` | aarch64 ELF，NDK r27-beta2，**未 strip**（18,670 个 `FUNC` 符号） |
| **W** | Windows 2.0.60 `graphwarrust.dll` | 41,259,197 | `ab490af668612248` | x86-64 PE32+，带完整 COFF 符号表（147,444 符号，14.19 MB） |

另：Windows `Graphwar.exe`（129,610,560 B，SHA-256 `49a45569f0153205a1b8eafa1d8763ebb15fa61f0ffc6a528cb469b7f93e8f8d`）在尾部偏移 `109,041,152` 处内嵌 PCK v4（长度 `20,569,396` B）。

### 地址换算（按段查表，勿混用）

| 工件 | `.rodata`/`.rdata`（vaddr − file_off） | `.text`（vaddr − file_off） | `.data.rel.ro`（vaddr − file_off） |
|---|---:|---:|---:|
| Linux ELF | `0x0` | `0x1000` | `0x2000` |
| Android ELF | `0x0` | `0x4000` | `0x8000` |
| Windows PE | 按 PE 节表（`.rdata` 文件偏移 `0x14c4400`） | `.text` 文件偏移 `0x400` | — |

注：`Ghidra = vaddr + 0x100000` 仅适用于 Linux ELF。

---

## 2. 三平台一致性与差异

### 2.1 游戏资产完全一致〔逐位〕

- Linux `Graphwar.pck` 与 Windows `Graphwar.exe` 内嵌 PCK 整包逐字节一致，SHA-256 均为 `24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a`。692 条路径、大小和内容还与 `rsc/MANIFEST.tsv` 一致。复跑命令见[构建文档](18-build.md)。
- Linux `Graphwar.pck` 与 Android `split_assetPackInstallTime.apk` 的 452 个非 `.godot/` 资产 MD5 **全部相同**。
- `project.binary`（1,346 B）与 `Graphwar.gdextension`（1,491 B）在三平台上逐字节一致。

### 2.2 代码与编译配置差异〔观测〕

- 〔逐位〕`GraphwarAdSwitch::get_ad_unit_id` 对应的 38 字节字面量，Android `0x19dd6c` 和桌面端不同。Linux `0x1c43ff`、Windows 和两种 Mac 架构相同。取值和条件分支见[五份原版对照](06-verification.md#96-公开方法与平台回调)。
- 〔逐位〕Windows DLL 的 COFF 符号记录与字符串表共 14,186,685 字节。`.text` 的虚拟大小为 21,713,080 字节，`.pdata` 有 48,853 条有效的展开记录。展开记录数不直接表示源码函数数。
- 〔观测〕按 Windows COFF 的具名方法与 [Android 模块清单](coverage-matrix.tsv) 比较，目录服务相关路径另见五个模块。它们是 `room_server_room_provider`、`server_broker_http_handler`、`server_broker_provider_connection`、`server_broker_room_request_handler` 和 `server_broker_room_provider_handler`。`server_broker_request_connection` 已在 Android 分母中，Windows 还保留了它的服务端方法。普通客户端是否调用某个入口需要另查。

### 2.3 源码位置与日志字面量

〔逐位〕`python3 re/tools/platform_source_sites.py --check` 固定 §1 三份库的 SHA-256。对 ELF 读取 `.data.rel.ro` 的相对重定位，对 PE 要求 `DIR64` 槽。只取形如 `src/文件名.rs`、行号 1–99,999、列号 1–1,999 的 `Location` 候选。另一组直接匹配文件内带行号的 ASCII 字面量 `src/\w+\.rs:\d+`。两组各自去重。

| 计数对象 | Linux | Android | Windows | 三端共有 |
|---|---:|---:|---:|---:|
| 文件、行、列 | 2,035 | 2,035 | 2,051 | 2,034 |
| 带行号的文本 | 57 | 57 | 67 | 57 |

〔观测〕前两端在两组内各自集合相同。第一组中两份 ELF 都有而 PE 未检出的是 `src/graphwar_target_manager.rs:35:24`，PE 另有 17 处。第二组中 PE 多出的 10 处包含[房间提供端](06-verification.md#133-提供端的房间数量和心跳)的 48、52、53、151 行。后四处可直接观察到日志输出。反过来，`server_broker_provider_connection` 有三处结构化位置而无上述带行号文本。

〔未知〕历史文档的“95 条加 12 条”没有可复跑的筛选规则，不能据此推定三端源码相同。位置集合相交能指引跨平台查找，不能单独证明代码内容或运行结果相等。

---

## 3. 广告与内购（AdMob / IAP）链路

**核心结论**：广告与内购仅作用于外观解锁与横幅展示，与采样器、掩膜、命中、生命、目标、回合等玩法核心**零交叉引用**〔观测〕。

### 3.1 完整调用链〔观测〕

- **节点树**：`main.tscn` 下常驻 `IAP_holder`（含 `IAP_Android`、`IAP_IOS`）与 `Ad_holder`（含 Rust 节点 `GraphwarAdSwitch`，基类 `Control`）。
- **唯一内购商品**：非消耗型一次性内购 `graphwar_support`（`android_iap.gd`）。
- **按钮触发**：玩家页 `UnlockButton`（`input_text = "unlock_skins"`）→ `GraphwarRootNode::process_button_pressed` → `IAP_holder.call_deferred("purchase_graphwar_support")`。
- **购买回调**：
  - `GraphwarRootNode::purchase_confirmed`（arm64 `0x3a64e4`）：解锁 `GraphwarPlayerScreenControl`（隐藏 `SkinBlock`）与 `GraphwarPlayerConfig`（生效槽改读玩家自选皮肤/脸/帽）→ 置 `GraphwarAdSwitch.owned = true`（`[obj+0x18] = 1`）→ `Ad_holder.call_deferred("destroy_ad_view")`；
  - `GraphwarRootNode::purchase_denied`（arm64 `0x3a610c`）：锁定外观（强制 `"yellow"` / `"regular_eyes"` / `"soldier_helmet"`）→ 置 `owned = false`（`[obj+0x18] = 0`）。
- 〔观测〕Android `GraphwarAdSwitch` 只注册 `are_ads_enabled` 和 `get_ad_unit_id`。前者在 `0x377d64..0x377d88` 读字段并取反。构造回调 `0x38c058` 将字段置 1，默认返回 false。收到拒绝回调后字段为 0，返回 true。广告视图脚本还需被调用，能否实际显示取决于插件与请求结果。桌面端的 getter 始终返回 false。
- **展示范围**：仅 12 个菜单/大厅/弹窗场景含 `AdContainer`，`play_screen` 不含广告（对局中不弹广告）；游戏不调用 UMP 同意流程。
- 〔观测〕桌面端也会执行 [`Ad_holder._ready`](../recovered-src/Ad_holder.gd#L9-L32) 中的初始化和 `create_ad_view()`。[`MobileAds.initialize`](../recovered-src/addons/admob/src/api/MobileAds.gd#L26-L32) 先检查 `PoingGodotAdMob` 插件。随后 `create_ad_view` 还要查询 Rust 开关。桌面端 `are_ads_enabled()` 返回 false，因而跳过 `AdView.new`。五份原版的开关返回值见[验证 §96](06-verification.md#96-公开方法与平台回调)。

### 3.2 广告尺寸的读取和刷新

〔观测〕2024-06-19（UTC），catabriga 在 [AdMob #230](https://github.com/poingstudios/godot-admob-android/issues/230) 报告 Godot 4.2.2 下 `Banner.getWidth` 读取未初始化的 `mAdSize`。崩溃日志中的进程名为 `org.godotengine.graphwar`。他在 [6 月 20 日的回复](https://github.com/poingstudios/godot-admob-android/issues/230#issuecomment-2181314535) 贴出了两份脚本。下表对照该样本与 2.0.60 的回收文本。

| 位置 | 作者公开样本 | 发行版 |
|---|---|---|
| 节点查找 | `GameAdSwitch`、`/root/GameRootNode/Ad_holder` | [主场景](../recovered-src/main.tscn#L25) 中是 `GraphwarRootNode` 和 [`Ad_holder/GraphwarAdSwitch`](../recovered-src/main.tscn#L118-L126) |
| 读取横幅尺寸 | 容器刷新时检查 `ad_view`，有实例才向它查询像素宽高 | [加载回调](../recovered-src/Ad_holder.gd#L57-L62) 将像素宽高写进 `ad_size` 后发 `ad_loaded`，[销毁已有视图时](../recovered-src/Ad_holder.gd#L34-L41) 清零。容器仅取缓存 |
| 刷新入口 | `visibility_changed` 和 `ad_loaded` 都直连 `_update_size`，另定义延迟刷新的 `_on_visibility_changed` | [容器脚本](../recovered-src/AdContainer.gd#L4-L19) 保留这两处连接和单独的方法。定义方法本身不能证明信号接到了它 |

〔观测〕[双端信号检查](../tools/scene_signals.py) 在 Linux 原版和复原端各找到 12 个容器。每个都接了上述两条直接连接，均未把 `visibility_changed` 接给 `_on_visibility_changed`。探针写入 (123, 45) 后触发加载信号，再写入 (67, 89) 后触发可见性信号，12 个控件的最小尺寸都当场更新。只清缓存，下一帧仍是 (67, 89)，再发加载信号才归零。复原端用[桌面占位脚本](../../client/tools/recovered_ad_holder_stub.gd)。这里只核对连接和尺寸，未加载移动广告。复跑见[验证 §19](06-verification.md#19-函数键盘输入框与后端回调)。

〔观测〕作者 [7 月 6 日将问题关联到修复](https://github.com/poingstudios/godot-admob-android/issues/230#issuecomment-2211741796)。上游于 9 月 2 日合并 [PR #233](https://github.com/poingstudios/godot-admob-android/pull/233)，其中[提交 `36fcbc7`](https://github.com/catabriga/godot-admob-android/commit/36fcbc71f865ce405b7765d105c59fac5d72fbb1) 让四个尺寸查询在 `mAdSize` 未初始化时返回 0。PCK 内的 [Godot 插件配置](../recovered-src/addons/admob/plugin.cfg#L6) 标作 `v3.1.1`。〔未知〕该配置不能确定发行 APK 所含 Android 原生插件的提交，也不能把脚本改动归因于这次崩溃。旧节点路径未给出 Rust 类型名，日志进程名也不能单独确认发行包 ID。

---

## 4. 跨架构逐位验证（Linux x86-64 vs Android arm64）

Android 纯玩家库、占位 APK 的[构建方式](18-build.md#41-android-arm64-纯玩家库与本地调试包)、[Waydroid 启动](06-verification.md#371-android-纯玩家构建和启动)与[日志和配置的原库对照](06-verification.md#372-android-日志启动与玩家配置)分开记录。以下同输入的数值实验独立于容器结果。

通过 `re/tools/crossarch_tables.py` 与 `re/tools/crossarch_funcs.py`（Unicorn 双架构执行真实机器码，控制组共用宿主 glibc 的一元函数，`pow` 共用 gwemu 的幂运算约定）对预注册清单（`fixtures/crossarch_plan.txt`）完成对拍〔逐位〕：

### 4.1 数据表对比（`fixtures/crossarch_tables.tsv`）

- 全部真实连续数组/字符串表在 L / A / W 三份构建上内容逐字节一致：Ziggurat `ZIG_NORM_X` 和 `ZIG_NORM_F`（各 2,056 B）、21 段战役描述串（Windows 仅将关 9 顺次排入连写区，内容 21/21 逐字节一致）、`Team1`/`Team2` 变体名。
- 〔逐位〕初次登记 T2 从 `0x25ac20` 开始的 2,048 B 为 `F[0..=255]`。补测 T2b 延伸到 `F[256] = 1.0`，与 T2 共用 256 项。全部 257 项和四版 macOS 的结果见[随机障碍与正态分布](06-verification.md#116-随机障碍与正态分布)。
- 全 `.rodata` ≥ 32 B 块级覆盖：L 有 **90.45%** 逐字节存在于 A，**86.36%** 存在于 W。

### 4.2 数值核心对拍（`fixtures/crossarch_funcs.tsv`，175 组输入）

| 分组 | 函数（x86 → arm64） | 用例 | 逐位相同 | 仅差 NaN 符号位 |
|---|---|---:|---:|---:|
| F1–F5 | `MathFunction::evaluate_recursive`（算术 / `sqrt`/`abs` / 超越 / `pow` / NaN 传播） | 103 | 96 | 7 |
| F6 | 采样器 `calculate_function`（Normal：`0x3c2530 → 0x3b5374`） | 18 | **18** | 0 |
| F7 | 采样器 `calculate_function`（DiffEq / RK4） | 18 | **18** | 0 |
| F8 | 解析器 `MathFunction::new`（`0x4ed670 → 0x446c4c`） | 20 | **20** | 0 |
| F9 | 修正常数与文本外壳 | 16 | **16** | 0 |
| **合计** | | **175** | **168** | **7** |

- **唯一差异**：invalid 运算新生成的 quiet NaN 符号位（x86 为 `0xFFF8_0000_0000_0000`，arm64 为 `0x7FF8_0000_0000_0000`）；NaN 传播路径两端逐位一致。

### 4.3 有向扰动与有符号零

〔观测〕`re/tools/crossarch_funcs.py --libm-probe` 在 Android 机器码执行时，把 `crossarch_emu.TRANSCENDENTAL` 中各一元函数的有限结果全部向正无穷、全部向负无穷各移动一格。`pow` 和 `sqrt` 保持原样。两轮都与 **同一 arm64 执行体未扰动的输出** 比，跨架构原有的 7 组 NaN 符号差单列。145/175 组在两个方向下均不变。变化的 30 组来自 F3 的 21 组、F6 和 F7 各 4 组，以及 F9 的 `c_tan`。后者正向扰动时修正文本从 `tan(x) + 0.000` 变为 `tan(x) - 0.000`。36 组采样器输入点数均不变。F6、F7 样本中坐标最大距离分别为 1、30 个相邻浮点数间隔。实验不涵盖各次调用采用不同方向的扰动，不能推出误差上界。

〔逐位〕旧探针将 `sin(+0)` 的有符号位型减一，结果为 `ffffffffffffffff`（NaN）。`sin(-0)` 负向溢出，正向走错方向。现在两个零向负、正方向分别得到 `8000000000000001`、`0000000000000001`。在旧探针只修正 `sin(+0)` 的负向结果，F7 的 `sinx_times_y`、`y_plus_sinx` 就从各 1 点恢复到 239、64 点，18 组完整点数组和 `math.nextafter` 负向探针对拍一致。撤回旧版“2 组点数显著改变”的结论。除这两发，零附近的显示符号也需核对，见上面的 `c_tan`。

### 4.4 Waydroid 的 ARM64 数学库样本

〔观测〕独立取自 `/var/lib/waydroid/overlay/system/lib64/arm64/libm.so`，本地保留 `.reference/waydroid/arm64/libm.so`。225,176 字节，SHA-256 `d5348e97648de62112f1625a70e87a93771ba641d1ee0c3f61f47e0858dec1e8`，Android 标记 33。`exp` 入口 `0x327cc` 的第三条指令跳到 `0x327d8`。在同一个 Unicorn CPU 中加载 §1 的 A 与这份库，处理 27 个 RELR、一个 `signgam` 重定位。数学调用保留游戏的参数寄存器与返回地址，库内的五个外部 PLT 目标设为未映射，若触发则该次运行失败。`sincos` 的输入在 d0、输出指针在 x0/x1，另用负零核对接口。

〔逐位〕保持 Android 游戏代码和输入不变，与 §4.2 的 arm64 宿主控制组比较。[175 组逐项台账](../fixtures/waydroid_libm.tsv)记录 127,462 次数学调用，实际涉及 `sin cos tan exp log log10 pow`。170 组输出一致。`ln_neg1` 只有 NaN 符号差（宿主 `fff8000000000000`，样本 `7ff8000000000000`）。其余四组如下。点数组比较全部坐标，F9 只比较去掉指针后的返回结构与字符串。

| 输入 | 两边点数 | 不同坐标分量 / 全部分量 | 最大距离（ulp） |
|---|---:|---:|---:|
| F6 `sinx_s001` | 3,083 | 93 / 6,166 | 1 |
| F6 `tanx_s025` | 62 | 1 / 124 | 1 |
| F6 `sinx_s0001` | 50,000 | 1,588 / 100,000 | 1 |
| F7 `sinx_times_y` | 239 | 15 / 478 | 2 |

〔未知〕本实验没有启动游戏进程或运行 Android 链接器。不能据此识别 Waydroid 会话的运行时选库、具体手机结果或录像生成平台。冻结录像的五发独立对照见[验证 §65](06-verification.md#65-房间终点与录像终点)。重算时可用 `--libm` 指向相同指纹的样本。

```bash
P=$PWD/.reference/venv/bin/python
"$P" re/tools/test_crossarch_libm.py
"$P" re/tools/crossarch_funcs.py --check
"$P" re/tools/waydroid_libm.py --check
"$P" re/tools/waydroid_libm.py --replays --check
```

---

### 4.5 Android 构建环境与证据范围

〔观测〕[两种 NDK 和两种数学提供者](06-verification.md#598-android-工具链与数学提供者)单独比较 F1–7 的 139 例。[录像库的头文件对照](06-verification.md#599-录像库的原生代码与-android-头文件)把 C++ 编译单元使用的 API 与主链接 API 分开。[七次冷启动](06-verification.md#600-waydroid-冷启动与错误消息去向)使用无录像合成测试包，另用同一环境完成[录像包冷启动](06-verification.md#611-录像版在-waydroid-上冷启动)，常规两次就绪，无网络权限对照一次失败。随后两次[合成片段导出](06-verification.md#612-waydroid-从回放列表到片段文件)各在应用内检查到 4 个视频样本。手机硬件、系统相册和原版 APK 对照仍未验收。

## 5. Windows 2.0.60 PE 专项核对成果

仓库中纳入了一套针对 Windows 2.0.60 `graphwarrust.dll` 的静态与 unicorn 核对夹具（16 份文本夹具 + `re/tools/windows_pe_check.py`），在 Linux 上验证结果如下〔逐位 / 观测〕：

- **指令锚点**：298 条 `(rva, bytes)` 指令锚点 100% 校验通过（0 失败），98 条时序锚点与 146 项静态检查全部通过。
- **数学真值**。〔逐位〕Linux 上用 Unicorn 复核了 18,422 个返回值。另有 3,834 行依赖 x87 超越指令、7,850 行经 `msvcrt.dll` 的 `tan` 或 `log10` 跳板。在 Wine 和 Windows 11 客体中直接执行 DLL 的 30,106 个输入时，正式求值路径与同进程原版结果全部一致。历史真机记录与两次实测的差异见[验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)，回放点列与非数字词元的原始字节差异见[验证 §120](06-verification.md#120-windows-函数与回放点列)。
- **已吸收进 `src/` 的关键指令级结论**：
  - `GraphwarReplayPlayer`（`new` `0x18eae0`、`process` `0x18f0f0`、`inject_events` `0x18de90`）
  - `GraphwarTickHandler`：严格大于边界判断，状态 4/5 下忽略 `TickReply`
  - `GraphwarFunctionInput::update_sizes`（`0x35b00`）
  - `FunctionHistoryRecorder`：`player_id` / `soldier_id` 位于 `+0x18`/`+0x1c`，UI 为 recent(0) / all(1) 两态
  - `GraphwarLifeManager`：三表分离与 `LifeInfo` pending 防护
  - `GraphwarVideoWriter`（`0x343f0`/`0x34640`/`0x33e20`）：底层使用 `openh264 0.6.1` 与 `minimp4`（rev `f528d5db…`）
  - `EffectGroup`：56 B 结构布局与 603 条步进真值行
  - 连接准入与未来 tick 调度：`NewConnectionRequest` 仅验 `major = 2.0` + 10 人上限；未来 tick 公式 `A = T + 60`、`D = T + 60 + floor(I/30)`、`H = T + 60 + floor(I_stop/30)`、`E = T + 60 + floor(L/30)`
  - 战役单发靶子复位：5 关明确写入 `[self+0x11d] = 1`（`fixtures/windows_campaign_target_reset.json`）
  - 建房路径：普通 Create 路径不激活 broker room provider（`fixtures/windows_provider_activation.json`）
  - 字体恢复：可经 Godot `FontFile.data` 提取 `EraserRegular`（128,312 B）与 `ComicRelief-Bold`（80,704 B）两套 TTF。

两台 CPU 上的原版 Windows 实测见[验证 §359](06-verification.md#359-两台处理器的-x87-舍入)。跨平台未闭合项（如 C-12 历史主机的浮点环境等；C-01/C-02/C-03/C-04/C-05/C-07/C-11 已三平台逐位关闭）统一登记在 [`CONFLICTS.md`](CONFLICTS.md)。

## 6. itch.io 发行包与 macOS 符号

〔观测〕2026-12-15 核对玩家提供的三份 itch.io ZIP。归档和解压后各文件的长度、SHA-256 见 [itch_reference.tsv](../fixtures/itch_reference.tsv)。下表只比较这些具体样本。原包、解包目录、薄库均保留在本机，不入库。

| 发行包 | 比较对象 | 结果 |
|---|---|---|
| `Graphwar_II_linux.zip` | `.reference/game` | 〔逐位〕4 份文件全部相同，可沿用现有 ELF 地址 |
| `Graphwar_II_windows.zip` | 较早的 `GraphwarII-Win.zip` 及 `.reference/windows/graphwarrust-2.0.60.dll` | 〔逐位〕两个 ZIP 的 SHA-256 不同，5 个非目录成员按路径解压后均相同，Rust DLL 与本地参考件相同 |
| `Graphwar_II_macos.zip` | 包内 `Info.plist`、动态库、资源包 | 〔观测〕`com.graphwar`，两个版本字段均为 `2.0.60`。通用库含 x86_64 与 arm64 切片 |

〔逐位〕Windows 内嵌包与 Linux 独立 PCK 的 692 份文件按路径全部相同。macOS 的路径集合相同，629 份内容相同，含 `project.binary`。其余 63 份均为 `RSRC`，含 31 个场景、22 个 `.res`、6 个 `.mp3str`、3 个 `.sample` 和 1 个 `.oggvorbisstr`。偏移 12 处三个小端整数为 `(4,2,5)` 和 `(4,7,6)`，依次是引擎主版本、次版本和资源格式版本。

〔逐位〕按客户端提取流程比较，10 份音频的解包结果相同。148 份图形及字体输入中 147 份相同。`button_font.res` 的容器不同，内嵌的 80,704 字节 TrueType 数据相同。〔未知〕未验证全部字形缓存或 31 份场景的运行效果。玩家入口已按[两套完整清单](17-resources.md)分别校验，保留所选版本的字体容器。

### 6.1. 地址和计数

〔观测〕`.reference/macos/Graphwar.app/Contents/Frameworks/libgraphwarrust.dylib` 长 23,772,128 字节。下表地址为各切片自身的未滑移虚拟地址，两个 `__TEXT` 的基址和切片内文件偏移均为 0。查通用库原始文件时再加切片偏移。

| 架构 | 通用库内偏移 | `LC_FUNCTION_STARTS` 起点 | 含 `graphwarrust` 的 Rust 文本符号 | 归一化项目路径 | 项目路径的不同起点 |
|---|---:|---:|---:|---:|---:|
| x86_64 | `0x8000` | 12,717 | 3,486 | 795 | 881 |
| arm64 | `0xba8000` | 12,583 | 3,473 | 795 | 881 |

〔观测〕[macos_symbols.tsv](../fixtures/macos_symbols.tsv) 只列解码后以 `graphwarrust::` 或 `<graphwarrust::` 开头的路径。去掉 crate 消歧哈希，保留泛型、闭包编号和同名多地址，两个架构合并有 800 条路径，其中 790 条共有。包含绑定、特化及可能共用代码的别名，不能按行数计算源码函数。相邻起点的距离仅用作读取上界。`--find` 也查外层为标准库的泛型符号，可用来识别传给线程或集合的闭包。Linux 归属另查 Linux 调用者和被调者。

### 6.2. 复核

将三个原包放在 `~/Downloads`，或用 `--dir` 指定目录。较早的 Windows 包可选。保留 macOS 解压时的 `Graphwar.app` 目录结构，放在 `.reference/macos/`。解析器依赖支持 Rust v0 的 GNU `c++filt`，独立核对另需 `llvm-objdump` 和 `llvm-nm`。无需运行游戏或启动脚本。

```bash
python3 re/tools/itch_reference.py --previous-windows "$HOME/Downloads/GraphwarII-Win.zip"
python3 re/tools/macos_symbols.py --check
python3 re/tools/macos_symbols.py --find 'AxisDrawer.*::draw|GraphwarSoldierManager>::handle_entity_removed_event'
python3 re/tools/test_macos_symbols.py
```

## 7. macOS 历史样本

### 7.1. 版本差异

〔逐位〕三份 Steam ZIP 分别保存在 `.reference/macos/history/<版本>/`，原包、通用库和 PCK 的 SHA-256 见 [macos_history.tsv](../fixtures/macos_history.tsv)。目标仍为 §6 的 `.reference/macos/Graphwar_II_macos.zip`。每一行都按本版指纹、Info.plist 和架构核验，不用历史库替换目标库。地址均相对各自版本的对应切片。

〔观测〕下表按 §6 的口径合并两个架构的项目路径。修订号取自库内 `/rustc/<提交>/`，日期取自文件名。旧版 GNU `c++filt` 输出中有省略前导零的 crate 消歧哈希，例如 `core[318a34b566a36fe]::`。归一化只剥去标识符之后、`::` 之前的 1–16 位十六进制方括号，保留数组参数、闭包和泛型。

| 版本 | 包日期 | rustc 路径前缀 | x86_64 起点 | arm64 起点 | 项目路径 | 其中目标版未见 |
|---|---|---|---:|---:|---:|---:|
| 2.0.53 | 2026-08-16 | `8bab26f4f` | 13,061 | 12,384 | 833 | 53 |
| 2.0.54 | 2026-08-19 | `8bab26f4f` | 13,059 | 12,377 | 830 | 53 |
| 2.0.57 | 2026-08-27 | `88d9e12ae` | 12,640 | 12,500 | 796 | 1 |
| 2.0.60 | itch.io | `88d9e12ae` | 12,717 | 12,583 | 800 | 0 |

四版并集有 853 条路径，775 条四版共有。[差异表](../fixtures/macos_history_delta.tsv) 列出其余 78 条的八组地址。53 和 54 相对 60 多出的 53 条相同，包括 `GraphwarRootNode::process_replay_button_pressed` 与 `GraphwarReplayPlayer::get_next_clip_checkpoint`。57 多出 `GraphwarRootNode::log`。〔未知〕未见独立符号的原因，要分别核查内联、裁剪、归属和版本变更。

〔观测〕将 [Android 台账](../fixtures/denom_outside.tsv) 的 `denom:in` 364 行与 `implemented/denom:no-loc` 195 行分别按模块、类型、方法名去重，自由函数的类型写 `_`。仅计完整方法或函数，排除嵌套在闭包和其他库泛型参数中的名字。目标版单独命中 276/301 和 128/133 个键，四版合并命中 301/301 和 131/133。[修正生成代码的行号归属](06-verification.md#247-项目行号与输入框字号入口)只改变 `update_sizes` 的分组，命中总数不变。余下 `GraphwarCrashReporter::{clear_report,resolve_default_address}`。历史同名只供追查，不据此认定目标版行为、推定 Linux 地址或增加覆盖率。

〔逐位〕四版 macOS PCK 的 692 条路径相同，105 份 `.gdc` 逐一相同。53→54 与 57→60 各只有 `project.binary` 的 `application/config/version` 版本字节变化。54→57 另有 31 份 `.scn` 不同。逐文件核对 `PackedScene` 的 `node_ids` 数组类型、长度与 `node_count`，共 868 个值全部变化，数组之外的字节相同。未据此推定运行中节点引用的行为。

### 7.2. 两条 Linux 严格类型记录

[函数台账](../fixtures/function_coverage.tsv) 的 `0x444fd0` 和 `0x438880` 均靠地址指认，原名栏为 `—`。严格检查把空类型段和实现中的具名 `impl` 比较，结果为 `tight-mismatch`。两项均维持原判，严格同类型数仍为 424。以下补充各自的调用关系。

- 〔观测〕Linux `0x4556d0` 在 `0x4556f4` 调 `0x444fd0`，Android `0x49d4d4` 对应调用 `0x468224`。macOS 53 的 `GraphwarSoldierManager::handle_entity_removed_event` 在 x86_64 `0xc8bf9 → 0xae2c0`、arm64 `0xcca28 → 0x13931c` 调 `HashMap::retain`，泛型参数具名为该方法的 `{closure#0}`。54 同样有 `0x3b6a9 → 0x23e00` 和 `0x39efc → 0x24024`。60 仍有该特化，分别在 `0x1071e0`、`0xa8f80`。〔推断〕Linux 子入口对应携带删除回调的集合遍历，保留在 [士兵管理器](../../src/graphwar_soldier_manager.rs) 的 `owners.retain` 内。
- 〔观测〕Linux `0x518377 → 0x45a340`，后者在 `0x45a41e` 调 `0x439e80`，`0x43b101` 引用指向 `0x438880` 的 `0x9bb940` 槽。macOS 60 的 `GraphwarClientConnectionHandler::connect` 在 x86_64 `0x378de → 0x2bd20`、arm64 `0x14db20 → 0x145894` 调 `spawn_unchecked`，类型参数是 `connect::{closure#0}`。Linux 对拍分开拦截线程创建、用捕获的环境执行工作入口，未运行宿主线程调度。[连接处理器](../../src/graphwar_client_connection_handler.rs) 已将线程体移入 `connect`，不再为旧助手 `connect_thread` 单列源码落点。捕获与回归见[验证 §267](06-verification.md#267-连接入口的借用范围与线程捕获)。

### 7.3. 复核

在各历史版本目录保留与 ZIP 相同的 `Graphwar.app` 层级，供 LLVM 独立比对起点和符号地址。`--find` 也搜索标准库泛型特化。

```bash
python3 re/tools/macos_symbols.py --check
python3 re/tools/macos_history.py --check
python3 re/tools/macos_history.py --find 'handle_entity_removed_event|GraphwarClientConnectionHandler>::connect'
python3 re/tools/test_macos_history.py
.reference/venv/bin/python re/tools/ptr_slots.py 0x3c2530 0x438880 0x444fd0
.reference/venv/bin/python re/tools/soldier_manager_oracle.py --check
.reference/venv/bin/python re/tools/client_connection_oracle.py --check
```

## 8. 从闭包实参找父方法

〔观测〕在四版、八个 Mach-O 切片的全部 Rust v0 路径中检索完整的 `<graphwarrust::模块::类型>::方法::{closure#序号}`。例如准备页清理旧玩家的两个闭包都作为 `HashMap<u32, Gd<Control>>::retain` 的类型实参出现。只看以本项目开头的路径会漏掉它们。

[闭包父方法表](../fixtures/macos_closure_parents.tsv)按模块、类型、方法去重。2.0.53、54、57、60 双架构各有 112、112、117、117 个键。四版并集为 123 个键、185 个带序号的组合，涉及 391 条不同的规范化外层路径。

| 最直接的证据 | 父方法键数 | 可以读到什么 |
|---|---:|---|
| `method` | 69 | 至少一个切片另有对应的方法路径 |
| `closure` | 36 | 闭包本身具名，未检出完整方法入口 |
| `nested` | 18 | 只在其他符号里看到闭包所属方法 |

表格各列用 `序号:地址` 记录**含该引用的外层符号**。一个地址可以有多个别名，一个闭包也能进多个实例。它不能直接用作父方法的断点。索引没有穷尽 trait 实现、自由函数或带额外泛型路径段的闭包。此表与 §6–7 的项目路径表、Android 源码组和 Linux 起点表分别计数。`--source` 仅检查对应文件有无同类型、同名、带函数体的定义，结果随工作树变化。

[调用点表](../fixtures/macos_retain.tsv)另从 32 个 `process` 入口逐段解码，核对 84 个直接 `call` / `bl` 的目标、容器类型、父方法和序号。按地址顺序列出可能分属不同分支的调用。ARM64 未检出 `EffectDrawer::remove_expired_effects` 对应的独立 `retain` 直接调用，不能据此判断运行时缺少清理。准备页和回放点击的 Linux 行为见[验证 §75](06-verification.md#75-清理旧玩家行与回放列表点击)。

```bash
python3 re/tools/macos_closures.py --check --source
python3 re/tools/test_macos_closures.py
.reference/venv/bin/python re/tools/macos_retain.py --check
```

## 9. 移动平台相册桥与版本线索

〔观测〕2024-05-22，catabriga 在 [Godot #92265](https://github.com/godotengine/godot/issues/92265) 和[当日补充](https://github.com/godotengine/godot/issues/92265#issuecomment-2125737047) 中报告，Godot 4.2.2 在 Android 11 和 14 返回的应用专属图片目录能写入 PNG，但相册里看不到，换到他测试的 `media` 路径后可见。核对导出时要分开记录文件生成、相册接口调用、相册实际可见三个结果。〔未知〕该帖未点名游戏，不能据此确定发行版所用目录或 iOS 2.0.51 的修复原因。

〔观测〕回收场景 [main.tscn](../recovered-src/main.tscn) 第 132、140 行各挂一个隐藏的 Control。根节点先按 OS 在自己的[后代节点](06-verification.md#367-相册节点的查找范围)中查找，再给 `publish_image_to_album` 或 `publish_video_to_album` 传完整路径。两份脚本在 `_ready` 查询单例，发布时先记日志，只有单例存在才转发。原版六条调用路径与实测边界见[验证 §94](06-verification.md#94-相册调用和根节点析构)。

- 〔观测〕[Android 脚本](../recovered-src/Android_mediastore_holder.gd) 查询 `GodotAndroidMediaStorePlugin`。[作者 2024-11-03 的 Gradle 定义](https://github.com/catabriga/Godot-Android-MediaStore-Plugin/blob/40da25b0e4150be2c15ce97b303f4da4501d7fbb/plugin/build.gradle.kts#L8-L25) 设置同名单例。[Kotlin 第 20–94 行](https://github.com/catabriga/Godot-Android-MediaStore-Plugin/blob/40da25b0e4150be2c15ce97b303f4da4501d7fbb/plugin/src/main/java/org/godotengine/plugin/android/mediastore/GodotAndroidPlugin.kt#L20-L94) 公开 `publishImageToGallery` 和 `publishVideoToGallery`，源文件不存在时返回。Android 10 起用 MediaStore 写入图片和视频，旧分支分别复制到 Pictures 和 Movies，再发送媒体扫描广播。
- 〔观测〕[iOS 脚本](../recovered-src/IOS_album_holder.gd) 查询 `AlbumIOS`。[作者 album_plugin 分支固定提交的模块](https://github.com/catabriga/godot-ios-plugins/blob/f386a0b4b735d1d2b2201b3dfcf4f8f8903fffc8/plugins/album/album_ios_module.cpp#L45-L48) 注册同名单例。[Objective-C++ 绑定](https://github.com/catabriga/godot-ios-plugins/blob/f386a0b4b735d1d2b2201b3dfcf4f8f8903fffc8/plugins/album/album_ios.mm#L39-L61) 暴露与上层同名的两个下划线方法，分别调用 `UIImageWriteToSavedPhotosAlbum` 和 `UISaveVideoAtPathToSavedPhotosAlbum`。
- 〔未知〕接口与公开源码一致。未确认发行包所用的具体提交、插件二进制、真机权限或相册结果。将上述四个原始文件按原文件名放在 `.reference/plugins/<完整提交哈希>/`，以 `python3 re/tools/album_plugins.py --check` 离线核对内容指纹、场景绑定、单例名和四个方法。

〔观测〕[App Store 版本记录](https://apps.apple.com/us/app/graphwar-ii/id6517357575) 中，2.0.42 修正移除玩家或士兵后迅速开局的问题，2.0.51 修正回放导出，2.0.54 列有屏幕旋转、特定输入及从右向左显示的改动。Linux 2.0.60 的 `setup_and_start_game` 在 `0x474797` 检查移除队列，非空时 `0x47479f` 跳到 `0x4748bd` 返回，参见[验证 §23](06-verification.md#231-角色字段和订阅)。〔推断〕这道检查可能与 2.0.42 有关。需比对 2.0.41 和 2.0.42 才能定引入版本。Android 插件改动与 iOS 2.0.51 日期相近也不能证明修复原因。

〔逐位〕[自备的 iOS 历史包](06-verification.md#8654-哪些差异能定位到相邻的版本)中，2.0.50 到 2.0.51 原有的 104 份脚本相同。〔观测〕2.0.51 增加 Android 相册脚本并在主场景引用。两版 iOS 相册节点指向同一脚本路径。〔未知〕真机导出路径与修复原因。

〔观测〕Mac 的 x86_64 和 arm64 切片在 2.0.53 到 2.0.54 之间新增窗口布局设置。Android arm64 2.0.60 在 `0x39a888` 同样传入 `2`，见[窗口布局分支对照](06-verification.md#198-根节点启动时的窗口方向与控件绑定)。〔未知〕各移动平台的首个生效版本及与上述更新记录的确切关系。

〔观测〕2024-06-18，catabriga 在 [minimp4.rs #6](https://github.com/darkskygit/minimp4.rs/issues/6) 报告 Rust 1.79.0 配合旧版 `bindgen` 编译失败，改用 Git 主分支后能编译。6 月 19 日 03:07 UTC，[维护者另提到 `fdk-aac-sys` 有平台编译问题](https://github.com/darkskygit/minimp4.rs/issues/6#issuecomment-2177459256)。03:17 的[上游提交 `f528d5d`](https://github.com/darkskygit/minimp4.rs/commit/f528d5dba523f926b575c1f1f60274233890d0c7) 将 `aac` 改成默认关闭，仍可显式启用。两件事涉及不同依赖。

〔观测〕Android 2.0.60 的 Rust 库中，`packages/minimp4/src/lib.rs` 和 `writer.rs` 两条检出路径均含 `f528d5d`。[Cargo.lock](../../Cargo.lock) 将 `minimp4` 和 `minimp4-sys` 锁在上述完整提交。〔未知〕这段时间线不能确定作者选版的理由或发行包实际启用的全部 feature。作者的同名分支仍只作线索。
