# 19 · Linux、Android、Windows 与 macOS 跨平台对照

§1–5 记录官方三平台包（Linux x86-64 / Android arm64 / Windows x86-64）的二进制结构与资产比对、广告与内购（AdMob / IAP）的真实调用链、跨架构数学核心的逐位验证结果，以及 Windows 2.0.60 PE 的独立指令核对成果。§6 增补 itch.io 发行包和 macOS 双架构证据。前文的三平台结论均限于原来的样本。

- 跨平台交叉编译方法见 [`18-build.md`](18-build.md) §4
- 跨版本/跨平台尚未闭合的行为冲突见 [`CONFLICTS.md`](CONFLICTS.md)（C-12；C-01、C-02、C-03、C-04、C-05、C-07、C-11 已三平台逐位关闭）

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

- **唯一确认的平台条件常量**：`GraphwarAdSwitch::get_ad_unit_id()` 返回的 38 字节 AdMob 广告位 ID——Android 为发布者真实广告位 `ca-app-pub-2005941169362714/5433871375`（`0x19dd6c`），Linux 为 Google 测试横幅位 `ca-app-pub-3940256099942544/6300978111`（`0x1c43ff`）。
- **Windows DLL 为何 41 MB**：① 含 14.19 MB 未 strip 的 COFF 符号表；② `.text` 达 21.7 MB（48,853 个函数），编入了 `overflow-checks` 与 `gimli`/`addr2line` 回溯路径，且链接期未剔除 4 个 broker/room 服务端模块（`room_server_room_provider`、`server_broker_http_handler`、`server_broker_room_request_handler`、`server_broker_room_provider_handler`）。
- **Windows 与 Linux 共享 95/95 相同的 `src/<file>.rs:<line>` panic 锚点**（Android 亦为同一 95 条，Windows 额外多出上述 4 个模块的 12 条）〔逐位〕。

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
- **开关与默认态**：`GraphwarAdSwitch` 仅注册 `are_ads_enabled()`（返回 `!owned`）与 `get_ad_unit_id()` 两个 getter。构造回调（arm64 `0x38c058`）在初始化时显式写入 **`owned = true`（`mov w8, #1`）**〔逐位〕——即**广告默认关闭**，只有当移动端 IAP 桥启动并回调 `purchase_denied()` 将 `owned` 翻回 `false` 后，才会发起广告请求。
- **展示范围**：仅 12 个菜单/大厅/弹窗场景含 `AdContainer`，`play_screen` 不含广告（对局中不弹广告）；游戏不调用 UMP 同意流程。
- **为何桌面端从无广告**：`Ad_holder.gd::_ready()` 首行直接调用 `MobileAds.initialize()`，桌面端缺少 Android/iOS 的 `MobileAds` 与 `AndroidIAPP` 单例，无法进入广告创建路径〔观测〕。

---

## 4. 跨架构逐位验证（Linux x86-64 vs Android arm64）

通过 `tools/crossarch_tables.py` 与 `tools/crossarch_funcs.py`（unicorn 双架构执行真实机器码，共用同一份 glibc `libm.so.6`）对预注册清单（`fixtures/crossarch_plan.txt`）完成对拍〔逐位〕：

### 4.1 数据表对比（`fixtures/crossarch_tables.tsv`）

- 全部真实连续数组/字符串表在 L / A / W 三份构建上内容逐字节一致：Ziggurat `ZIG_NORM_X`（2,056 B）与 `ZIG_NORM_F`（2,048 B）、21 段战役描述串（Windows 仅将关 9 顺次排入连写区，内容 21/21 逐字节一致）、`Team1`/`Team2` 变体名。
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
- **libm ULP 敏感度测试**：若在 arm64 超越函数结果上人为注入 ±1 ulp 偏移（模拟 bionic vs glibc 差异），139/175 用例不变；Normal 采样器最坏仅 y 坐标差 1 ulp、点数不变；但 ODE/RK4 4/18 用例变化（其中 2 组点数显著改变）。真机 bionic libm 尚未实测〔未知〕。

---

## 5. Windows 2.0.60 PE 专项核对成果

仓库中纳入了一套针对 Windows 2.0.60 `graphwarrust.dll` 的静态与 unicorn 核对夹具（16 份文本夹具 + `tools/windows_pe_check.py`），在 Linux 上验证结果如下〔逐位 / 观测〕：

- **指令锚点**：298 条 `(rva, bytes)` 指令锚点 100% 校验通过（0 失败），98 条时序锚点与 146 项静态检查全部通过。
- **数学真值**。〔逐位〕Linux 上用 Unicorn 复核了 18,422 个返回值。另有 3,834 行依赖 x87 超越指令、7,850 行经 `msvcrt.dll` 的 `tan` 或 `log10` 跳板。在 Wine 中直接执行 DLL 的 30,106 个输入时，正式求值路径与同进程原版结果全部一致。历史真机记录与 Wine 的差异见 [验证 §41](06-verification.md)。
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

跨平台未闭合项（如 C-12 Windows `msvcrt.dll` 超越函数与真机加载等；C-01/C-02/C-03/C-04/C-05/C-07/C-11 已三平台逐位关闭）统一登记在 [`CONFLICTS.md`](CONFLICTS.md)。

## 6. itch.io 发行包与 macOS 符号

〔观测〕2026-12-15 核对玩家提供的三份 itch.io ZIP。归档和解压后各文件的长度、SHA-256 见 [itch_reference.tsv](../fixtures/itch_reference.tsv)。下表只比较这些具体样本。原包、解包目录、薄库均保留在本机，不入库。

| 发行包 | 比较对象 | 结果 |
|---|---|---|
| `Graphwar_II_linux.zip` | `.reference/game` | 〔逐位〕4 份文件全部相同，可沿用现有 ELF 地址 |
| `Graphwar_II_windows.zip` | 较早的 `GraphwarII-Win.zip` 及 `.reference/windows/graphwarrust-2.0.60.dll` | 〔逐位〕两个 ZIP 的 SHA-256 不同，5 个非目录成员按路径解压后均相同，Rust DLL 与本地参考件相同 |
| `Graphwar_II_macos.zip` | 包内 `Info.plist`、动态库、资源包 | 〔观测〕`com.graphwar`，两个版本字段均为 `2.0.60`。通用库含 x86_64 与 arm64 切片 |

〔逐位〕Windows 内嵌包与 Linux 独立 PCK 的 692 份文件按路径全部相同。macOS 的路径集合相同，629 份内容相同，含 `project.binary`。其余 63 份均为 `RSRC`，含 31 个场景、22 个 `.res`、6 个 `.mp3str`、3 个 `.sample` 和 1 个 `.oggvorbisstr`。偏移 12 处三个小端整数为 `(4,2,5)` 和 `(4,7,6)`，依次是引擎主版本、次版本和资源格式版本。

〔逐位〕按客户端提取流程比较，10 份音频的解包结果相同。148 份图形及字体输入中 147 份相同。`button_font.res` 的容器不同，内嵌的 80,704 字节 TrueType 数据相同。〔未知〕未验证全部字形缓存或 31 份场景的运行效果。macOS 用于独立取证，客户端构建沿用 Linux 和 Windows 的清单校验。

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
python3 tools/itch_reference.py --previous-windows "$HOME/Downloads/GraphwarII-Win.zip"
python3 tools/macos_symbols.py --check
python3 tools/macos_symbols.py --find 'AxisDrawer.*::draw|GraphwarSoldierManager>::handle_entity_removed_event'
python3 tools/test_macos_symbols.py
```
