# Graphwar II reconstruction client

这是 Godot 4.7 + Rust 的源码构建客户端。Windows 版本已实跑官方 Normal/ODE × 顺序/同时四种对局组合，从真实房间发现、身份与资料同步、添加 Bot、Start、提交函数和开火，到 EndingGame 与结果界面。

当前还实现并验证了真实多客户端 Host、LAN 广播和带 scope 的 IPv6 连接、网络对局自动 gzip 录制、回放播放与导航，以及实际 PNG、片段 MP4、总结 MP4 输出。输出的 H.264 样本已全部独立解码；不同窗口尺寸及编码器默认跳帧产生的帧数差异，按每次实测分别记录。

源码模块边界、控制器、全部交互与原版整体 1:1 仍未完成，具体物证、自有桥接策略与未验收范围见下方交付状态。

本次 Windows 验证、证据与缺口见 [Windows 交付状态](../docs/WINDOWS-OPEN-STATUS.md)。源码仓库不提交原版媒体；独立本地交付包可以携带已提取且校验通过的资源，并附单独权利说明。运行重建客户端不加载原版 graphwarrust.dll。

## 构建前置

- Windows 10/11 x64，Python 3.10+，Rust stable 的 x86_64-pc-windows-msvc 工具链、Visual Studio C++ Build Tools 和 Windows SDK。原生视频依赖还需要 libclang 与 NASM；独立包可携带这两个工具，原仓库构建可通过 `--build-tools DIR` 指定同一公开工具包，具体见下文。libclang 的构建时加载另需 Microsoft Visual C++ 2015–2022 或后续相容版本的 x64 runtime。
- Godot 4.7.x；本次实测 4.7.2。可以把它放在仓库的 `.reference/godot/`，通过 `GODOT` 环境变量或 `--godot` 指定。
- 首次提取媒体时需要本地原版 EXE 或独立 PCK；资源缺失时默认读取 `gw2/Graphwar.exe`。已携带完整资源的独立包不需要原样本。提取器接受 Godot PCK v2–v4，以及带 PCK 尾部记录的 Windows EXE。

所有命令在仓库根目录运行。首次允许 Cargo 读取锁定版本的依赖；依赖已经缓存后可加 `--offline`。

```powershell
$BUILD_TOOLS_DIR = "C:/Graphwar-native-build-tools"
# 首次准备到新目录；已有完整 BUILD_TOOLS.json 时跳过此条。
python -I -X utf8 tools/package_open.py --bootstrap-build-tools $BUILD_TOOLS_DIR

# 校验资源，构建 release DLL 和本地测试服务端，安装 DLL 并导入资源。
python -I -X utf8 tools/run_client.py prepare --build-tools $BUILD_TOOLS_DIR --godot "C:/path/Godot_v4.7.2-stable_win64_console.exe"

# 启动可交互窗口；同一入口负责增量构建、资源校验与 import。
python -I -X utf8 tools/run_client.py run --build-tools $BUILD_TOOLS_DIR --godot "C:/path/Godot_v4.7.2-stable_win64_console.exe"
```

本机已准备 `.reference/godot/` 和公开 SDK 时，可以显式使用这些本地路径：

```powershell
$BUILD_TOOLS_DIR = ".reference/build-tools-public-20261129"
python -I -X utf8 tools/run_client.py run --offline --build-tools $BUILD_TOOLS_DIR
```

独立包中的 `build-tools/` 则会被自动发现，无需传 `--build-tools`；这不代表没有 libclang/NASM 也能构建。

启动器会在 PATH 和用户 Cargo 安装目录寻找 cargo。发布构建在 Windows 上静态链接 CRT，产出 `target/release/gw2_rebuild.dll` 并复制到客户端目录；`--debug` 可切换开发构建。源 DLL 必须启用 `gdext-bindings`，默认 feature 的最小 ABI 外壳不足以加载原版场景里的节点类。

```powershell
# 仅构建，不需要原版媒体或 Godot 编辑器。
python -I -X utf8 tools/run_client.py build --offline --build-tools $BUILD_TOOLS_DIR

# 单独准备媒体；支持换用独立 PCK。
python -I -X utf8 tools/run_client.py assets --sample "C:/path/Graphwar.pck"

# 已准备好后也可直接启动，不重建。
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --path client
```

## 验证

```powershell
# PCK 容器、MD5 损坏检测、嵌入偏移与越界路径回归。
python -I tools/test_pck_extract.py

# 扩展、真实 TCP 流、broker 回环与玩家/结算 manager 的定向验证。
python -I -X utf8 tools/run_client.py check --offline --build-tools $BUILD_TOOLS_DIR

# 全部客户端自检；缺原版回放时会显式报告降级。
python -I -X utf8 tools/run_client.py selftest --offline --build-tools $BUILD_TOOLS_DIR

# 真实渲染截图，不使用 headless 假画面。
python -I -X utf8 tools/run_client.py shots --offline --build-tools $BUILD_TOOLS_DIR
```

全量 `selftest` 需要真实的普通模式与微分模式回放。当前机器没有历史冻结快照，回放组会报告 63 条未运行；这不是通过。自检保留现有精确断言，不把测试条数作为复原率。

官方联机是显式单独运行的验证，回环测试不会代替它：

```powershell
# 只读取官方 broker 与真实房间列表。
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/broker_check.gd -- --live

# 选择一间没有玩家、处于 Setup 的官方房间，跑完整正常对局后退出。
.reference/godot/Godot_v4.7.2-stable_win64_console.exe --headless --path client --script res://tools/official_flow_check.gd -- --live
```

Global 页默认通过 `https://graphwar.com/graphwar_II_ip.txt` 查询 broker。`GW2_BROKER_ADDR=HOST:PORT` 仍可覆盖它。对局版本握手使用原版 `major_version="2.0"`、`minor_version="60"`，broker 则发送 `VersionInfo` 和实际平台名。

## 源码与资源边界

Rust 内核、桥接和客户端实现分别位于 `src/`、`src/_scaffold/`、`client/src/`。原版文本恢复材料在 `recovered-src/`；`client/` 根部的视图入口为普通 GDScript 继承包装，不再依赖 Windows 特殊符号链接权限。

`client/assets/` 中生成的是样本原有的导入纹理、字体和音频，并带清单；原版 EXE、DLL、媒体与构建产物均不应提交。重新编译、资源提取与联网验证相互独立。截图、片段和总结按钮已接真实 PNG/H.264/MP4 输出，网络对局与本地私有战役在 EndingGame 边沿自动保存实际 gzip 回放。函数历史 recent/all 两态已按 Windows 指令恢复并运行验证；future-tick 生命、挖洞、效果排期和 TickReply 状态门控已接入。后续源码已将原版四种粒子组、绘制和 step 核心接入真实 tick/回放，原生 603 组 step 真值与实际渲染通过；其具体运行范围见交付状态。尚未恢复的完整控制器结构、原始 RNG/组间顺序、全部动画/声音时序、两台物理机器 LAN、独立 provider 的未知上层入口、移动平台及素材权利边界继续登记；功能已运行不代表源码结构和全部行为已达原版 1:1。

### 字体容器中的原始字节

“PCK 没有独立 `.ttf` 条目”不等于“原始字体数据已经丢失”。使用公开 Godot 4.7.2 在空工程中读取 `FontFile.data`，已实际从 `EraserRegular.fontdata` 取得 128,312 字节，从 `ComicRelief-Bold.fontdata` 取得 80,704 字节；两者都具有 TrueType sfnt 魔数 `00010000`。原样导出在忽略目录 `client/assets/recovered-fonts/`，`FONT_DATA_MANIFEST.tsv` 记录导出长度、SHA-256、来源容器 SHA-256 与魔数；源 `.fontdata` 未改动。该观测只覆盖这两份容器，未证明其他字体或 SVG 源文件的恢复情况，也不改变字体许可。

```powershell
# EMPTY_DIR 为独立空目录，GODOT 环境变量指向公开引擎；不加载项目 native DLL。
& $env:GODOT --headless --path EMPTY_DIR --script (Resolve-Path tools/recover_font_data.gd).Path -- (Join-Path $PWD "client/assets/recovered-fonts") (Resolve-Path client/assets/EraserRegular.fontdata).Path (Resolve-Path client/assets/ComicRelief-Bold.fontdata).Path
```

## 独立本地交付与离线重建

`tools/run_client.py` 会先检查已有媒体和音频的完整性、清单字节数及 SHA-256，再决定是否需要原样本。校验通过时，`prepare/run/check/selftest/shots` 都可以在没有 `gw2/Graphwar.exe` 的目录里执行。显式传入 `--sample PATH` 会真正重新提取该样本；文件不存在时直接报出请求路径，不会悄悄改用旧资源。`assets` 模式只校验或准备资源，不运行 Cargo/Godot。

待所有源码改动就绪后，用独立打包工具创建仓库外的新目录；它复制当前工作树中的源码（包括未跟踪的新源码）、客户端、已提取资源、恢复文本/场景、夹具、锁文件和许可证，不复制原版 EXE/DLL、Git、主树 target 或私有参考工具。

```powershell
# 一次准备公开、固定版本的原生构建工具；下载后先校验 SHA-256，再读取指定成员。
# 目标必须是新目录；不需要原游戏或 pip 安装。
python -I -X utf8 tools/package_open.py --bootstrap-build-tools "C:/Graphwar-native-build-tools"

# --out 必须是尚不存在、位于源码仓库外的目录。
# --offline 限制 vendor 阶段只使用已缓存依赖；验收构建始终离线。
python -I -X utf8 tools/package_open.py --out "C:/Graphwar-II-standalone" --build-tools "C:/Graphwar-native-build-tools" --offline --verify

# 重新核对交付文件的字节数及 SHA-256。
python -I -X utf8 tools/package_open.py --check "C:/Graphwar-II-standalone"
```

打包时执行 `cargo vendor --locked --versioned-dirs`，将依赖源码和各 crate 原有许可证完整保留在 `vendor/`，生成使用相对路径的 `.cargo/config.toml` 和 `licenses/DEPENDENCIES.tsv`。默认同时携带本地公开 Godot 4.7.2 的执行文件，并从该引擎本身导出完整许可文本及组件版权记录到 `licenses/GODOT-*`；`--without-engine` 可创建仍需外装 Godot 的源码/资源包。

公开构建工具包使用 PyPI 的 Windows amd64 libclang 18.1.1 wheel 和 NASM 官方 3.01 win64 发行包。固定来源、归档 SHA-256、实际 DLL/执行文件哈希和完整许可证路径都写入 `build-tools/BUILD_TOOLS.json`，可复现说明在 `build-tools/BOOTSTRAP.txt`。libclang 保留完整 Apache-2.0/LLVM exception/NCSA 文本，NASM 保留 BSD-2-Clause 文本；下载归档不混入最终包。源启动器从包内相对路径设置 `LIBCLANG_PATH`，并将包内 NASM 加入构建 PATH，不依赖主工作树的 `.reference`。libclang 要求的 Microsoft VC x64 runtime 需通过微软正式安装程序或 Build Tools 安装；包不会从 System32 或 Python 目录复制这些 Microsoft DLL。已有固定下载文件时，bootstrap 也接受 `--libclang-wheel PATH --nasm-archive PATH`，仍执行同样的 SHA-256 校验。

`--verify` 使用包内全新 `.build/cargo-home` 与 `.build/target`，离线构建本项目 DLL，再执行 import、无原样本资源校验、`setup_check.gd` 和真实窗口三帧 PNG 渲染。它不会复制主树已有 DLL。启动器实时转发合并的编译/引擎输出；未预期的行首 `ERROR:` 或 `SCRIPT ERROR:` 即使进程退出码为 0 也判失败。只有 `check` 中既有 `recovered_view_check.gd` 和 `signal_classes_check.gd` 的明确负对照按完整错误、来源脚本/行号及次数精确核对；多出、缺少或来源不符的诊断仍失败，import 和正常运行不使用这些例外。每一步的实际命令和输出保存在 `build-info/`；只有成功走完这一流程，`PACKAGE_INFO.json` 才记录离线验收信息。默认在完成验收后移除独立构建缓存，`--keep-build-cache` 可保留以诊断问题。单独创建包或看到工具帮助不等于完成验收。

Windows 包在 `--verify` 成功后可双击 `run.cmd` 导入并启动，不需要安装 Python、Rust、MSVC 或 Godot；要修改源码并重建，则需要前述 Python/Rust/MSVC 工具链，运行 `build-offline.cmd`。包内已有 Godot 会被启动器优先发现，用户的显式 `--godot` 或 `GODOT` 配置仍优先。

前轮已封存独立包位于 `C:/Users/SGN/Desktop/xmy/graphwar2-standalone`，以下数字仅属于该旧版。从空 Cargo home/target 离线构建用时 2 分 29 秒，最后的回放 report 桥接修复随后以保留缓存的 40.69 秒增量构建纳入，两轮证据分开保存。最终 DLL 实跑回放导航 133/0、玩法流程 230/0、setup 18/0，以及包内 release 服务端支持的完整 selftest 697/0/3 skipped（历史语料缺口 degraded63/silent0）。实际 `run.cmd --quit-after 3` 启动通过，最终 DLL 不导入 VC/MinGW 私有运行库。本次包内 PNG 为 1280×649，片段/总结视频为 1280×650，独立解码实际 231+119 帧全部通过；这不替换此前 2160×1262 下 348 帧的独立观测。最终产物、各步命令及日志由包内 `PACKAGE_INFO.json`、`PACKAGE_MANIFEST.tsv` 和 `build-info/` 保存。

2026-11-30 的新包为 `C:/Users/SGN/Desktop/xmy/graphwar2-standalone-20261130`，旧包保留。当前源码在新的空 Cargo home/target 中以锁定 vendor 依赖离线 release 构建 126.922 秒；DLL SHA256 为 `c7b85cd6caaf64e05b2bccf7d66d46b663a42e97f21dd4cb73d3f1d6efc898d4`。新包实跑回放 133/0、玩法 230/0、设置 18/0、完整 selftest 697/0/3 skipped，历史缺失仍为 degraded63/silent0，实际 run.cmd 退出 0。三帧真实主菜单、PNG 和 231+119 帧视频独立解码均通过；完整命令、各版结果与限制见交付状态和包内验证记录。

可选 `client/assets/recovered-fonts/` 是原始字体数据取证目录，导出器/打包器用 `.gdignore` 排除它的重复资源导入；生产主题仍使用原 `.fontdata` 容器。首次新包导入在该副本字体阶段触发访问异常，失败证据保留且根因未定；排除该目录后严格导入与全部上述运行通过，没有删除或修改原字体字节。新版原始字体导出器也已在空工程实际验证。

上述独立包为 a81e0b4 封存版本；之后的粒子核心跟进仅更新源码和 debug 运行验证，未覆盖该目录或把旧包验收改称新粒子 release 验收。最新源码的验证摘要另见 [粒子集成记录](../fixtures/windows_particle_integration_verification.json)。

资源的技术独立不代表权利已全部开源。`RESOURCE_NOTICE.txt` 单独标明媒体、恢复脚本/场景及相关原始材料的来源与权利边界，不把它们标成 MIT，也不声称整个素材包符合 OSI 许可。重建代码、ZPL-2.1 数学兼容代码、MPL-2.0 的 Godot Rust 绑定、Godot 引擎及其他依赖各自保留原有许可。
