# 18 · 构建、GDExtension 集成与跨平台编译

本篇说明如何离线构建 `gw2_rebuild` 动态库、与 Godot 4.7 集成和运行客户端自检，以及 Windows 与 Android 的跨平台编译方法。

---

> **试玩前请留意日志隐私。** 原版与复原端默认在所有 IPv4 网卡监听 TCP 46868。能连到该端口的人无需登录就能读取 `/log`，其中可能有截图路径和本机用户名。端口被占或传入 `--logger-port 0` 时会换用系统分配的端口，服务仍在运行。请限制游戏进程的入站访问，避免把调试端口映射到公网。

## 试玩构建与验收

[玩家指南](../../client/README.md)介绍 `build.cmd`、`play.cmd` 和 `build.sh` 的日常用法。玩家脚本支持完整检出和不含 `re/` 的源码副本，均无需预置 `.reference/`。下文 §1–4 的根目录 Cargo 命令、探针和自检用于完整检出。根清单把 `re` 列为工作区成员，直接运行 Cargo 时，即使指定 `-p gw2-rebuild` 也需要 `re/Cargo.toml`。

**独立构建验收**　另取一份不含 `re/`、旧构建产物和导入缓存的干净源码副本，保留根目录启动脚本、`Cargo.toml`、`Cargo.lock`、`src/`、`compat/`、`build_support/`、`client/` 和 `rsc/MANIFEST.tsv`。原仓库的研究资料保留原位。资源仍由玩家自备，清单仅用于校验。在副本根目录运行 `./build.sh "/path/to/Graphwar.pck" --build-only` 或 `build.cmd "D:\Games\Graphwar II\Graphwar.exe" --build-only`。检查本次生成的扩展库、`.gw2-build/import.log` 和 `.gw2-build/smoke.log`，再用 `./build.sh --play` 或 `play.cmd` 启动。独立构建是最终验收条件之一，只验证构建与加载链路。源码边界、数据结构和行为仍需按原版物证分别复核。

完整仓库的验收工具默认取 `HEAD`，也可用 `--commit` 指定完整提交号。`--export` 的目标目录必须尚不存在。`--check` 自建临时目录，向构建脚本传 `--offline --build-only`，可复用本地工具链和 Cargo 依赖缓存，必须重新生成本项目的目标文件。运行归档工具需要支持 `tarfile` 数据过滤器的 Python（例如 3.12）。实际玩家构建仍支持 Python 3.9 及以上版本。

```bash
rev=$(git rev-parse --verify 'HEAD^{commit}')
python3 re/tools/clean_player.py --export ../gw2-player --commit "$rev"
python3 re/tools/check_player_export.py "$rev" ../gw2-player
python3 re/tools/clean_player.py --check "$PACKAGE" --godot "$GODOT"
python3 re/tools/clean_player.py --check "$PACKAGE" --godot "$GODOT" --video-codecs
```

先检查导出，再在副本里构建。导出器从指定提交归档玩家路径，另一个检查器从同一提交的完整 Git 树排除 `re/` 和 `AGENTS.md`，直接读对象核对字节。两边不共用选取清单。检查器拒绝未审核路径、漏件、多件、硬链接替换和错误的链接目标。POSIX 逐个比对普通文件权限与符号链接。Windows 逐个比对链接的文本表示，不报告 POSIX 权限通过。构建产生的 `.gw2-build/` 或 `target/` 会让干净树复查失败。

导出检查还要核对来源提交本身，防止选错文件后，副本和清单一起出错。82 个模块取自该提交的台账。桌面场景、视图和 15 份资源按同版回收文本核对。另两份主题使用玩家自备的导入字体，广告入口用桌面替身。暂存和启动检查还会跟踪场景的外部引用、38 条重定向以及贴图和字体的导入路径。两份资源即使字节相同，场景仍按名称查找，反例与 Windows 盘符根目录测试见[验证记录 §857](06-verification.md#857-独立副本会不会启动错误的场景)。

允许的内容变化限于下列范围。

- `Cargo.toml` 和 `Cargo.lock` 只做下述单包转换。
- 根说明去掉 `Repository Layout` 和 `Development & Verification`，客户端说明去掉 `Developer Workflow`。保留玩家命令、版权与许可声明，核对三个相对链接和资源包章节标题。
- 只有包含 `build_support/player_ci.py` 的版本才导出 `.github/workflows/native.yml`。删去五个研究步骤，调整两处步骤标题，将玩家构建、启动、iPhoneOS 编译三条命令指向独立入口。平台矩阵、条件、工具安装和最小权限与来源提交相同。研究检出仍执行原有测试。
- `build.cmd` 和 `play.cmd` 按 `.gitattributes` 输出 CRLF。其余共享文件逐字节保留，含源码、场景、资源清单、`compat/`、`build_support/` 和 `build.sh`。

[脚本目标检查](06-verification.md#560-归档名字与导出脚本的反例)还要求 44 个根目录视图别名各自直指 `src/views/` 下的同名文件，`Ad_holder.gd` 直指 `tools/recovered_ad_holder_stub.gd`。导出与 Git 内容一致后仍检查这 45 个目标，防止打开源码工程和启动器实际装配的脚本不同。

〔观测〕用本批工具在 Linux 核对 `ba5204af` 的独立副本，475 个普通文件、45 个符号链接。`python3 -m unittest discover -s re/tools -p 'test_player_export.py'` 覆盖漏改文件、执行位变化、越界链接和锁文件偏差。另以空索引核对忽略规则，旧规则会漏三个 UID，其中 `client/gw2rebuild.gdextension.uid` 是 `stage_views` 的必需输入。已在完整仓库为这三项保留例外。此处 Windows 文本链接的负例使用合成副本。

`PACKAGE` 为自备的 2.0.60 PCK、EXE 或原始 ZIP，`GODOT` 为本机 Godot 4.7.2 可执行文件。工具检查导入后的主场景回执、发布库和本次构建库的字节、Cargo 清单和锁文件、实际编译的全部源文件。`re/tools/check_player_build_isolation.py` 还在完整工程比较开发库和玩家库的导出。两项分别保留。

导出时将根清单改为单包工作区，默认启用 `player-build`，录像另加 `--features video-codecs`。锁文件只去掉本地研究包 `gw2-re`，保留第三方条目。完整仓库的默认成员和默认录像功能不变。资源包、Godot、编译器及离线 Cargo 缓存仍由本机提供。下面的命令在导出根目录运行。验证时让 `CARGO_TARGET_DIR` 指向此前不存在的目录。

```bash
cargo metadata --offline --locked --no-deps --format-version 1
cargo build --offline --locked --release --lib
cargo build --offline --locked --release --lib --features video-codecs
cargo test --offline --locked --lib --no-run
cargo check --offline --locked --all-targets --all-features
```

`metadata --no-deps` 只检查清单。库编译要另核 `.d`、动态导出和加载。直接构建与正式启动都检查 Cargo 生成的 `.d`。只接受一条规则，目标须为本次动态库或一同生成的同目录 `libgw2_rebuild.rlib`，文件须存在。要求唯一的 `src/lib.rs` 来自本次导出根目录，拒绝混入其他工作树的路径或拼接其他库的输入。库测试的编译检查不代表执行过研究测试。主场景须经正式构建入口取得 `GW2_CLIENT_READY`。

〔观测〕仅导出清单给 `player-build` 附加 `standalone`。它让测试编译也走玩家版的等待、发送与回放保存路径，无需加载生命周期、请求、录像捕获与 Windows 内核探针。完整仓库的 `--no-default-features --features player-build --lib` 仍能在测试模式加载它们。Linux 以 `cargo test --offline --release -p gw2-rebuild --lib --no-default-features --features player-build -- live_client_lifecycle_truth request_probe::tests` 实跑生命周期 7 项和请求 1 项。另在 Wine 通过 `GW2_WINDOWS_MATH_ORACLE=dll` 运行同特性的 Windows x64 库测试，30,106 个输入逐位对上同进程原版 DLL。历史输出与这次 DLL 的漂移分别是 ln 1、log10 66、tan 72。未由此推断原生 Windows 的运行结果。

〔观测〕直接调用 Rust API 时，离线构造和模式切换辅助接口只在研究配置保留。玩家配置请通过 `GraphwarModeManager::new` 创建带订阅的房间实例，模式文字仍用枚举的序列化名称。与 `1aed9d25` 的接口差异和测试范围见[验证 §580.1](06-verification.md#5801-玩家入口与研究接口)。

〔观测〕从 `52c853dc` 及以前的玩家配置迁移 Rust 调用者时，将 `gw2_rebuild::events::{Event, GraphwarEvent}` 换成 `gw2_rebuild::graphwar_event::{Event, GraphwarEvent}`，将 `gw2_rebuild::game::GraphwarGameStateManager` 换成 `gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager`。研究配置的旧别名已迁到 `_scaffold::events` 和 `_scaffold::offline_match`。`_scaffold::function_probe` 中的 `CommandAction` 和 `on_command` 仍供研究配置使用。玩家用[实际按钮入口](06-verification.md#583-后端实际接收的按钮命令)，两种按钮管理器的 `wired_button_count` 只保留给研究和测试。已按三目标编译核对全部 74 个事件编号，`39a5d2f6` 的 Linux 玩家配置另实跑 30 套 212 项，未对其他平台作相同运行声明。

〔观测〕从 `39a5d2f6` 迁移姓名和段位管理器时，请用 `GraphwarNameManager::new`、`GraphwarRankManager::new` 接入处理器、共享队列和模块表的弱引用，在实际队列读取 `GraphwarEvent::{NameInfo, RankInfo}`。研究库仍可用旧布局投影和独立测试队列。用 rustc 1.99.1 分别检查了 41 处旧用法，含 29 个模块项、8 个方法和 4 个 trait 实现。Linux 开发库两种配置仍可编译，Linux x86_64、Windows x64 GNU 和 Android arm64 玩家库均拒绝这些用法。对 163 套测试生成玩家版元数据，经[历史勘误](06-verification.md#653-玩家测试元数据的历史勘误)复核，能编译的由 31、32、32 套各增一套（姓名）。`44012490` 在 Linux 实跑其中 31 套共 218 项。跨目标元数据不代表运行结果。

〔观测〕原先仅在研究配置下可从 `graphwar_replay_control` 引入的 `ReplayFiles`、`ReplayProcessStep`、`ReplayRowId`、`ReplayScreenHarness`、`ReplayScreenHost` 和 `ReplaySelection` 已随[离线宿主](../scaffold/replay_control_harness.rs)改由两套集成测试直接加载。请参考[列表测试](../tests/graphwar_replay_control.rs)的引入方式。玩家库调用入口未变。

〔观测〕若在研究工具中使用内存回放、明文 JSONL、错误分类、事件名或最大 tick，请从 `gw2_rebuild::_scaffold::replay_reader_model` 引入[离线辅助函数](../scaffold/replay_reader_model.rs)。`graphwar_replay_reader` 保留 Godot 读取器、拼接回放路径和解析单行事件的入口。玩家版不提供离线模型。

〔观测〕源码分区仍需继续整理。以 `rg -n '_scaffold|\.\./re/' src` 统计，83 份源码中 69 份共 171 行命中，其中 `_scaffold` 31 行、`../re/` 140 行。研究配置多引入一个回合截止字的双字视图。玩家配置直接使用 `Option<u32>`。原版模块和根文件已无直接指向 `_scaffold` 的 `pub use`。研究配置仍声明这个模块。条件模块声明和测试路径另计，不能从文本命中推断玩家库的编译输入。

〔观测〕平面和五种绘制器的离线模型已分别通过 `gw2_rebuild::_scaffold::<原模块名>_model` 提供。无 Godot 绑定的研究库仍用离线特效类型承接粒子计算，开发客户端保留访问私有绘制数据的诊断方法。导入检查见 [§704](06-verification.md#704-平面和绘制器的研究接口)。

〔观测〕从 `c586efb5` 迁移本机工具时，会话驱动、帧时钟与纳秒换算改从 `gw2_rebuild::_scaffold::live_runtime` 引入。模拟战役存档和查询关卡用 `_scaffold::campaign_model`，脚本化文件与节点访问用 `_scaffold::campaign_control_harness`。玩家调用 `GraphwarPlanePosManager::get_all_positions` 取得当前表的枚举顺序。若调用者需要有序快照，请自行排序。原有两个排序方法已移出玩家 API，见[验证 §738](06-verification.md#738-战役会话和位置快照的研究边界)。

〔观测〕[根模块的研究入口](06-verification.md#691-根模块的研究入口)也统一从 `gw2_rebuild::_scaffold` 直接引入。旧 `game` 叫 `offline_match`，旧 `Function` 在 `token` 下。`events`、`plane`、`server` 和 `turnstate` 保留各自的模块名。

〔观测〕[26 个研究接口](06-verification.md#686-离线对局和关卡工具从哪层引入)涉及回合表、关卡生成参数、函数表、面板时钟和离线对局事件。使用方直接引入 `turn_probe`、`level_catalog`、`function_probe`、`turnstate` 和 `offline_events`。[数学工具](06-verification.md#687-解析和轨迹工具从哪层引入)从 `token`、`evolution_trials`、`sampler`、`plane` 和 `shot_settle` 取研究用的解析、演化、轨迹和判定接口。

〔观测〕[界面、网络与回放模型](06-verification.md#688-界面网络与回放模型从哪层引入)也从 `gw2_rebuild::_scaffold` 下直接引入。按钮、长按、广告开关分别用 `graphwar_button_model`、`graphwar_long_press_animation_model`、`graphwar_ad_switch_model`。网络汇总用 `lan_runtime` 和 `broker_runtime`。[两种目录轮询](06-verification.md#694-房间列表轮询如何交出统计) 在玩家库直接调用 `process()`。研究代码用 `process_observed()` 取得当次统计，或向 `process` 传入可变统计引用。[后端帧入口](06-verification.md#696-后端怎样调用回放和客户端) 在玩家版也是 `process()`，研究版接收回放和客户端两项驱动。内存回放与解压辅助用 `replay`。

〔观测〕时钟的离线换算、回合时限和位型常量由研究测试直接引入。设置冻结时刻、清除冻结和读取累计时长的实验接口只随研究用的 `tick_probe` 编译。远端消息测试直接引用模拟宿主和标签表，分发器只在研究配置下引用日志与查找探针。回放列表的离线宿主改由两套测试直接引入，控制器仍在研究配置下加载目录诊断。回放读取器不再加载离线模型。录制器移除了对布局常量和压缩工具的导出。事件、连接、容器和玩家资料等模块的测试直接从各自的研究模块导入布局、消息标签和注册表。根节点用于诊断的注册总数与导入也由研究侧提供。离线测试通过正式客户端安装录制器，仍需文件操作与保存时钟替身。全部 82 个原版模块及 `lib.rs` 都已撤下对 `re_meta` 的直接引用，原有模块登记与元数据文件仍在研究目录。研究测试需要布局、编号或注册表时，从 `_scaffold::re_meta` 取值。士兵、靶子和对局状态三个管理器的队列检查方法只在研究配置下定义。

`check_status.py` 按行复核，包含注释和未启用的条件分支。同一行即使两项都出现，合计也只算一次。实际库的编译输入按每次构建的依赖文件另数，两者都不衡量函数复原率。

〔观测〕提交 `02149296` 的同一份玩家源码清单在禁用外网的环境下得到以下结果。每次使用新的构建目录，复用工具链和第三方依赖缓存。列数取自本次编译的依赖文件，`src/` 包括 `lib.rs`。

| 环境 | 自备包 | 视频编码 | `src/` | `compat/` | `re/` | 主场景 |
|---|---|---|---:|---:|---:|---|
| Linux x86_64 | Linux PCK | 关 | 82 | 4 | 0 | `GW2_CLIENT_READY` |
| Linux x86_64 | Windows 原始 ZIP | 开 | 83 | 4 | 0 | `GW2_CLIENT_READY` |
| Windows 11 x64 虚拟机 | Windows 原始 ZIP | 关 | 82 | 3 | 0 | `GW2_CLIENT_READY` |

〔观测〕Windows 这次把 `--export` 的内容打成 520 个普通文件的 ZIP，45 个链接用 Git 中的目标路径文本表示，源码 ZIP 的 SHA-256 为 `f0435518b550d29edb51f94bd64f066cb228500a7ace2dfde54d702d537467fd`。解压后运行 `build.cmd original.zip --portable --offline --build-only`。Python 3.14.11、GNU Rust 1.99.0 和 Godot 4.7.2 从本地缓存准备，构建至验收耗时 179 秒。资源另过 `--check --strict-original`。`Cargo.toml`、`Cargo.lock` 前后未变。安装 DLL 与刚编出的文件相同，SHA-256 为 `47c94e7d308d95631358ec07796d05b877c01dad8071ddaba706af6e37e1a908`。这些指纹只标识受测文件，其他机器重新打包或编译时不要求同一哈希。

〔未知〕这次未覆盖公网首次下载、Windows 视频编码、实体显卡或完整对局。另见[玩家库与数值探针的区别](06-verification.md#311-玩家源码与研究接口的分离)。


1. `build_support/build_client.py` 在 `.gw2-build/` 中创建临时工程。即使 Git 把 45 个符号链接检出为普通文本，也从 `client/src/views/` 和 `client/tools/recovered_ad_holder_stub.gd` 复制真实脚本。无需修改 Git 全局设置。
2. 按[原始清单与客户端清单](17-resources.md)准备资源。原版 ZIP 只读取唯一的 `Graphwar.exe` 或 `Graphwar.pck` 成员，目录其他内容不会写到磁盘。若使用自定义替换素材、局部叠加或零原版占位构建，见[`GW2 Asset Pack v1` 资源包规范](22-asset-packs.md)（`--pack`、`--overlay`、`--fill-missing`）。只有提供原版包时才能用 `--also-dump-rsc` 将原始文件另存到 `rsc/` 或 `rsc/macos/`。
3. Windows 首次启动用 PowerShell 获取 [Python 3.14.11 嵌入包](https://www.python.org/downloads/release/python-31411/)。本机无合适 Rust 或传入 `--portable` 时，在项目内准备 [Rust 1.99.0 GNU](https://static.rust-lang.org/dist/channel-rust-1.99.0.toml) 的 cargo、rustc、rust-std、rust-mingw 和 llvm-tools。安装后和复用缓存时，按相对路径排序，校验整个工具链的文件清单和内容摘要。若失败，请先把提示的工具链目录移到别处再重试，下载缓存可复用。扩展用包内的 `rust-lld.exe` 链接，导入库使用 LLVM 的 dlltool 入口。Linux 和 macOS 使用本机 Rust、Cargo 和 `cc`。macOS 根据宿主选择原生 Rust 目标，用 `ditto` 展开完整的通用 `Godot.app`。工具包下载后校验 SHA-256，[Godot 4.7.2](https://godotengine.org/download/archive/4.7.2-stable/) 另按[官方 SHA-512 清单](https://github.com/godotengine/godot-builds/releases/download/4.7.2-stable/SHA512-SUMS.txt)核对。
4. `build_support/client_toolchain.py` 通常以 `cargo build --locked --release -p gw2-rebuild --lib --no-default-features --features player-build` 编译玩家库，另指定目标三元组和独立的 `.gw2-build/target`。Windows 便携普通版满足下节条件时把子命令换成 `rustc`，所有 Cargo 选项之后加 `-- --cfg gw2_portable_mingw -Clink-self-contained=yes`。只有最终库接收这两个参数。完整检出和现行干净导出均直接使用各自的根工作区。若手工移除研究目录却仍沿用双成员清单，兼容路径会在 `.gw2-build/` 内创建只含根包的临时工作区，保留包定义，复制锁文件和 `src/`、`compat/` 下的 Rust 源码。依赖探测与编译通过 `--manifest-path` 共用这份临时清单，原件不变。普通构建无需 C++ 和 libclang。加 `--video-codecs` 时同时启用 `player-build,video-codecs`。完整仓库的 Cargo 默认功能含视频编码，干净导出默认不含。即使关闭编码，Cargo 解析锁文件时仍可能需要读取可选依赖 `minimp4.rs` 的 Git 仓库。
5. 放入当前平台的扩展库后运行 `--headless --import`，再由 `build_support/client_smoke.gd` 实例化主场景，检查 Rust 类、主菜单、实体绘制节点、贴图和字体。五个 MP3 在检查前应已被资源缓存，另从 WAV 文件验证能解码出非空嗡鸣音轨。后者不检查 Rust 内部 PCM 缓冲或实际发声。仅当退出码为零、没有错误或崩溃标记且出现 `GW2_CLIENT_READY` 时，替换 `.gw2-build/client/`。若换入失败则恢复旧工程。`--play` 校验资源后直接启动，不编译。

玩家工程保留 `assets/sounds/` 供下次构建校验。`build_support/client_assets.py` 在新工程中给缓存目录添加 `.gdignore`，只把六项运行资源复制到 `sounds/`。五个 MP3 交给 Godot 导入，`humm.wav` 使用 `keep` 保留原文件。构建完成和 `--play` 启动前都核对六个副本。`.gw2-ready` 第二行 `sounds-v1` 标识这种布局。旧的一行标记仅在没有新目录和缓存忽略标记时有效。更新源码后请重新构建，避免只换库留下旧布局。

独立副本用 `python3 build_support/extract_assets.py` 初始化、导出和校验资源包。完整检出的 `python3 re/tools/extract_assets.py`、`python3 re/tools/build_client.py` 和 `re/tools/bootstrap_python.ps1` 仍转发到对应的 `build_support/` 实现。研究工具和测试可以继续使用旧入口。

〔观测〕启用 `gdext-bindings`（含 `player-build`）时需要 `hound 3.5.1`。旧离线缓存可在联网时先执行 `cargo fetch --locked`。目录探测与合成输入检查仅在开发构建中使用。两端内存中嗡鸣样本的核对见[音频构造器](06-verification.md#199-音频构造器与静音按钮查找范围)。

〔观测〕`src/lib.rs` 在 `player-build` 下关闭 `_scaffold` 和开发自测入口。按[验证 §575](06-verification.md#575-哪些平台需要数学转发)的目标划分，Linux GNU x86-64（64 位指针）与常规 Windows x86-64 构建编入 `compat/math/`。其他目标直接调用 `f64` 关联函数。Windows 便携普通版有一项例外，见下文。`compat/runtime/` 负责工作线程生命周期与 [Linux 信号](06-verification.md#235-linux-诊断信号与回溯)。核查玩家库时，从本次构建的 `.d` 文件逐项检查 Rust 输入是否仍指向 `re/`。离线采样兼容层 `sampler.rs`、LAN 固定时钟、测试房间注入、网络帧统计及加入按钮的 `room_address` 元数据只供开发构建使用。玩家版保留实际收发和错误输出，见[局域网公告](06-verification.md#210-局域网公告与玩家构建)。

〔观测〕Windows 便携普通版使用项目私有的五包工具链。只有 `build.cmd` 实际选中这套工具链（自动选择或 `--portable`）、未检测到自定义编译设置时，才沿用原版可见的普通数学调用。检测范围包括 `CARGO_HOME` 和从源码根目录向上各级 `.cargo` 的 `config` 或 `config.toml`，以及 [default_mingw_link](../../build_support/client_toolchain.py) 列出的环境变量。未设置 `CARGO_HOME` 时，便携入口为子进程指定私有目录。非空相对路径按 Cargo 实际工作目录（源码根）检查。显式空值或 `D:cache` 这种盘符相对路径保留原值并走适配，详见[验证 §832](06-verification.md#832-windows-便携构建的配置目录)。仅设置 `CARGO_BUILD_JOBS` 不影响选择。该判据刻意保守，单独设置下载重试次数的配置文件也会让便携构建保留适配。本机 MSVC、其他 GNU 工具链、直接 Cargo 命令和录像版仍走适配。便携工具链不支持录像构建。探针的 `portable` 指未经改写且实际选中直接调用的导出，`adapter` 和 `f64` 是两个源码对照。核对源码、编译依赖和部署后还要对照调用路径与实测值，不能仅凭 GNU 目标名推断运行库。

〔观测〕历史快照记录的是独立构建改动前的依赖。Linux 的 `check_player_build_isolation.py --check --build --json` 按两份 `.d` 文件分别去重 `re/scaffold/**/*.rs` 路径，开发库为 174 份（含 `re_meta/` 83 份），玩家库为 14 份。更早的 Wave F 基线为 63 份。

〔观测〕回放行上的 `replay_path` 和 `replay_file` 也只在开发版可见。无窗口验收进入播放前应设置正常视口尺寸。Godot 4.7.2 在此环境下默认使用 64×64，播放页的控件会反复调整大小。见[回放按钮与窗口尺寸](06-verification.md#211-回放按钮的捕获内容与列表刷新)。

**下载与校验**　Windows 的 `build.cmd` 只为引导脚本的 PowerShell 子进程指定 `-ExecutionPolicy Bypass`，不会改写机器或用户的执行策略，并显式传入根目录的 `-WorkDir "%CD%\.gw2-build"`。单独运行 `build_support/bootstrap_python.ps1` 且未传目录参数时，脚本在 `build_support/` 的父目录定位 `.gw2-build/`。已有可用的 `python.exe` 时会复用它。若目标目录损坏或被冲突文件占用，则报明具体路径并退出，不自动删除用户缓存。下载阶段先检查缓存，再依次尝试 python.org、[阿里云](https://mirrors.aliyun.com/python-release/windows/)和[华为云](https://mirrors.huaweicloud.com/python/3.14.11/)。响应和每次读数据各等待至多 15 秒，单站限时 120 秒。只有 SHA-256 正确才替换 ZIP，并在临时目录解压。`--offline` 与 `--play` 禁止引导脚本联网。`build.cmd` 优先使用 `GW2_PYTHON` 指定的解释器，其次检查项目内已缓存的 Python。

**GitHub 回退范围**　`build_support/client_toolchain.py` 支持 `GW2_GITHUB=auto`（默认）、`direct` 和 `proxy`，用法见[玩家指南](../../client/README.md#mirror--proxy-fallbacks)。仅 Godot Release ZIP 和锁定的公开 Git 仓库使用 [gh-proxy.org](https://gh-proxy.org/)。

- ZIP 两个来源共享文件名和固定 SHA-512。联网时套接字超时设为 15 秒，读取过程中检查单站 10 分钟的总时长。网络错误或摘要不符会触发自动回退。
- 自动模式只切换 Cargo 明确报告无法更新的仓库。`gdext`、`godot4-prebuilt`、`minimp4.rs` 三者独立，可复用混合缓存。`--offline` 只找已有缓存。三个仓库都走代理时，单次 Cargo 命令通过 `--config` 加载 [代理配置](../../build_support/cargo-github-proxy.toml)。部分走代理时只传对应的替换项。`godot4-prebuilt` 的原始选择器保留 `release-v0.5` 分支，代理端固定到锁文件的完整提交。更新依赖时同步修改配置、检测逻辑和测试。

**Rust 下载与缓存**　`GW2_RUST=auto` 允许在默认源失败后依次使用 [RsProxy](https://rsproxy.cn/)、[中科大](https://mirrors.ustc.edu.cn/help/rust-static.html)和[上海交大](https://mirrors.sjtug.sjtu.edu.cn/)。`mirror` 跳过默认源，`direct` 不启用脚本的替换源，`rsproxy`、`ustc`、`sjtu` 分别限定单站。它与 `GW2_GITHUB` 独立。两项均不写用户配置。

- Windows 的便携安装器直接取 `dist/2026-10-01/` 下的五个 GNU 组件。连接和单次读取超时为 15 秒，每次读取后检查单站累计时间是否达到 10 分钟。来源共享文件名和仓库预先记录的 SHA-256。临时文件校验成功后才替换缓存，下一组件优先尝试同一站点。Linux 仍需自备 Rust。脚本不安装或重新配置 rustup。
- Cargo 通过[单次命令配置](https://doc.rust-lang.org/cargo/reference/config.html)替换 `crates-io` 的稀疏索引，包地址由各索引的 `config.json` 提供。保留 `--locked` 和调用者的 `--offline`。自动模式用 `cargo tree --offline` 检查允许的索引和 Git 缓存组合，缺依赖时再按需切换失败的一方。网络回退时默认使用 `CARGO_HTTP_TIMEOUT=15`、`CARGO_NET_RETRY=1`，已有环境变量优先。编译失败和 Cargo 校验和错误不触发重试。
- 用户已配置同一稀疏镜像时，另取源名会导致 Cargo 报重复定义。仅在离线探测指出本次镜像名与另一名称冲突时，用已有名称重试 `replace-with`，省去重复的 `registry`。保留用户的配置和 Git 选择。诊断格式不符时不推测别名。

〔逐位〕2026-12-16 分别用三个空的 registry 缓存运行 `cargo tree --locked --target x86_64-pc-windows-gnu --no-default-features --features player-build --depth 0`，每次只替换对应的 crates.io 索引。三组均取得相同的 188 份包，每份 SHA-256 都与 `Cargo.lock` 一致。Git 依赖另计。Windows GNU 1.99.0 的五个组件也全部在 RsProxy 通过仓库预设的 SHA-256 校验。

〔观测〕测试时曾将中科大排在最前。`rustc` 传输达到 10 分钟后自动切到 RsProxy，后两个组件沿用该站点。Linux 在临时 Cargo 配置中把默认索引指向无法连接的回环端口，成功换至中科大并编译。Wine 下用 `build.cmd original.zip --portable --offline --build-only` 解压已校验的工具包，从空目标目录完成 Windows 构建。

〔观测〕调整为 RsProxy 优先后，断网重跑 Linux 和 Windows 入口，默认模式均可复用中科大缓存。复用旧 Wine 环境时曾在 Godot 版本查询阶段超时，尚未进入 Rust 编译。保留项目和缓存，换干净的 Wine 环境后通过。两端均取得 `GW2_CLIENT_READY`，锁文件不变。〔未知〕Windows 原生系统的首次联网下载及不同运营商的实际速度。

〔观测〕2026-12-20 在两个隔离的 Wine 环境中，`build.cmd original.zip --portable --offline --build-only` 都曾在第 2 步查询 Godot 版本时等满 60 秒。此时本地工具已就绪。Windows 入口现给相邻的 `_console.exe` 15 秒查询版本，仅在超时时给同目录主程序 45 秒重新查询。仍须取得 `4.7.2.stable.` 前缀，控制台返回错误或版本不符时直接报错。若没有控制台程序，仍只查询主程序一次，限时 60 秒。

〔观测〕在出现超时的路径（含中文、空格和 `&`）复测，构建和 `play.cmd -- --version` 都触发回退。构建用通过版本检查的主程序完成导入，主场景检查输出 `GW2_CLIENT_READY`。〔未知〕超时根因及原生 Windows 能否触发同样的超时。

〔观测〕Linux x86_64 和 Wine 下的 Windows x64 工具链均用无 `.reference/` 的独立检出目录试跑，含中文、空格和 `&`。Linux 以独立 PCK 构建。Windows 以 EXE 构建，另用原版 ZIP 在工具和 Cargo 缓存均空的目录运行 `build.cmd --build-only`。测试通过 Wine 调用 Windows 版 PowerShell 7.4.6，实际下载并校验 Python、Godot 与五个 Rust 组件，完成编译、导入和主场景检查。还单独核验了文件选择框、文本形式的符号链接、离线复用与 `play.cmd` 进入可见主菜单。上述检查只说明构建与加载路径，不计入源码复原分子。

〔观测〕Windows 11 Pro 26H2 x64（KVM，26300.10251）的两次独立构建分别取 `c2e7de5` 和 `d41e12c` 的 Git 归档，符号链接在检出时按普通文本处理。先放入核对过的工具下载缓存、Cargo 依赖和玩家的 2.0.60 Windows 原始 ZIP，以系统 `powershell.exe` 引导本地 Python 3.14.11。两次 `build.cmd original.zip --portable --offline --build-only` 均从空目标目录用 GNU Rust 1.99.0 编译 `player-build`，耗时 277、255 秒，Godot 4.7.2 导入并返回 `GW2_CLIENT_READY`。未启用视频编码器。这里的离线缓存路径不覆盖 Windows 下的首次外网下载、代理、文件对话框或实体显卡。

〔观测〕另在断网的 Windows 客体内直接启动同一 ZIP 中的原版 `Graphwar.exe`（Godot 4.7）和 `d41e12c` 的试玩工程（Godot 4.7.2）。两侧均缺 `VK_KHR_surface`，自动转用 D3D12 Forward+ 的 Microsoft Basic Render Driver。复原端用独立检查脚本读到主菜单可见、`msaa_2d=2`、视口 1280×729。原版发行 EXE 未给出脚本回执，以下画面对照不依赖外部脚本。

〔逐位〕两端均直接打开主场景，未传 `--script` 或指定渲染器。参数同为 `--windowed --resolution 960x600 --audio-driver Dummy --max-fps 25 --quit-after 500`，另用 `--log-file` 分开记录引擎输出。以 `virsh screenshot` 实际得到的 1280×800 桌面为准，标题栏与任务栏之外的游戏区为 `x[0,1280) y[23,752)`。窗口标题分别确认了程序身份，指针停在按钮外。复原端与原版各取三帧稳定主菜单，比较逐行 RGB8，933,120 个像素全部相同，SHA-256 为 `e16a8b942a7d63d0232fe18e18a5925094773c4e36a2e0dfccab21f42ebfa46b`。范围仅限这个静态菜单，不覆盖对局帧、完整交互或实体显卡。

〔观测〕2026-12-13 在三个站点下载的 Python ZIP 均为 12,663,205 字节，SHA-256 均与脚本固定值相同。在隔离副本中将首站替换成拒绝连接的回环地址，用 Wine 和 Windows 版 PowerShell 7.4.6 分别观察到阿里云下载成功、阿里云返回 HTTP 403 后由华为云下载成功。回环测试另覆盖等待首个响应、正文中断、低速超时、摘要不符和离线禁网。

〔观测〕同次验证从 gh-proxy.org 下载的 Windows 和 Linux Godot ZIP 均通过固定的 SHA-512 校验。Wine 测试目录已有 Python ZIP、Rust 组件和部分 crates.io 缓存，尚无 Git 缓存和 Godot。设置 `GW2_GITHUB=proxy` 后用原版 ZIP 构建，Cargo 取回锁定的 `f528d5d`，Godot 返回 `GW2_CLIENT_READY`。取消该变量，再执行 `build.cmd --offline --build-only` 也通过主场景检查。这些结果限于测试网络与 Wine 环境。

〔观测〕`play.cmd` 和 `./build.sh --play` 把首个 `--` 之后的内容作为游戏参数传给 Godot。在隔离副本内用临时启动脚本点击 Create，Windows 经 Wine 运行 `play.cmd -- --server-port=58857 --broadcast-port=0`，Linux 运行 `./build.sh --play -- --server-port 49943 --broadcast-port 0`，游戏中读回的端口分别为 58857 和 49943。正式入口不含该测试脚本。端口的原版行为见[本机服务端](06-verification.md#51-本机服务端与房间广播)。

在完整检出中运行下列研究测试。资源测试会临时解包到测试目录，三种输入均提供时会对比完整 PCK。未指定本地样本时跳过相应原包测试。最后两条玩家构建命令也适用于独立副本。

```bash
GW2_PCK="/path/to/Graphwar.pck" \
GW2_TEST_EXE="/path/to/Graphwar.exe" \
GW2_TEST_ZIP="/path/to/GraphwarII-Win.zip" \
python3 re/tools/test_client_build.py -v
# 仅监听本机回环，需要 Windows PowerShell 或 pwsh
python3 re/tools/test_bootstrap_python.py -v
python3 re/tools/test_feature_isolation.py -v
./build.sh --build-only "/path/to/Graphwar.pck"
./build.sh --offline --build-only
```

### 可选的回放视频导出

`build.cmd --video-codecs` 与 `./build.sh --video-codecs` 都要求本机已有 Rust、C/C++ 工具链与 libclang。缺少组件时可去掉此选项。`--play` 只启动现有构建，`--portable` 下载的 Windows 工具链不包括 C++，两者均不能与 `--video-codecs` 同用。

〔观测〕Linux x86_64 下用 itch.io 的 Windows 原始 ZIP 运行 `./build.sh Graphwar_II_windows.zip --video-codecs --offline --build-only --godot <本地引擎>`，已验证导入、启动和[真实窗口的 MP4 输出](16-client.md#97-回放视频导出)。离线运行需要已缓存锁定的依赖。

〔观测〕另按下文 §4 的 llvm-mingw 交叉工具链，给 `cargo build --release --offline --target x86_64-pc-windows-gnu` 加 `--lib --features gdext-bindings`。该次构建的 DLL 依赖工具链中的 `libc++.dll`，后者依赖 `libunwind.dll`，须让 Windows 加载器找到这两项。在 Wine 的私有测试目录中验证过此组合。§4 的手写入口依赖清单仅对应该节的构建。〔未知〕原生 Windows 用本机工具链执行带编码器的一键构建尚未实测。

## 1. GDExtension 入口与两种绑定模式

`gdext-bindings` 启用[准备页的本机 IP 探测](06-verification.md#196-准备页的连接地址与本机探测)。更新前的离线缓存若缺 `local-ip-address 0.6.1` 及其依赖，可在联网时按目标平台运行一次 `cargo fetch --locked --target <triple>`，再按下表离线构建。

原版 `libgraphwarrust.so` 仅导出一个业务符号 `gdext_rust_init`（godot-rust ABI 入口）。本仓库在 `Cargo.toml` 中同时产出 `cdylib` 与 `rlib`，提供两种互斥的绑定模式：

| 构建模式 | 命令 | 特点与用途 |
|---|---|---|
| 默认（手写 FFI） | `cargo build --release --offline -p gw2-rebuild` | `re/scaffold/gdext.rs` 实现 `gdext_rust_init`。协议、数学解析、时间与回放使用 `serde`、`serde_json`、`regex`、`chrono` 和 `flate2`。游戏参数使用 `clap`，退出路径使用 `libc` |
| 官方 gdext 绑定 | `cargo build --release --offline -p gw2-rebuild --features gdext-bindings` | `src/lib.rs` 通过 `godot` 0.5.4 的 Git 提交 `477501f` 和延迟方法表注册扩展，启用客户端和 Godot 文件接口。`re/scaffold/gdext_mod.rs` 提供开发诊断接口 |
| 官方绑定的玩家构建 | `cargo build --release --offline -p gw2-rebuild --lib --no-default-features --features player-build` | 一键构建采用此配置。开发自测仍使用上一行。两者的可见成员差异见[玩家构建与屏表](06-verification.md#101-玩家构建与屏表) |

〔观测〕手写 FFI 在 `re/scaffold/gdext.rs` 填写 `LEVEL_CORE`。它只用于研究。官方绑定的开发和玩家构建由 `GraphwarExtension::min_level` 单独声明 `Core`。旧构建即使声明 `Scene` 也可能正常显示帮助。最低等级要读实际初始化结构，见[启动与卸载](06-verification.md#793-扩展向引擎声明的最低层级)。

完整仓库的工作区默认成员同时包含库包 `-p gw2-rebuild` 与逆向验证包 `-p gw2-re`（`Cargo.toml` 与 `re/Cargo.toml`）。构建玩家库或核对生产依赖时应显式指定 `-p gw2-rebuild`。运行集成真值测试或 CLI 工具时指定 `-p gw2-re`。`re/Cargo.toml` 通过 `gw2-rebuild = { path = "..", default-features = false }` 保持编解码器特性隔离。关闭默认特性且只启用 `player-build` 时，研究包也不会带入 `minimp4`、`openh264` 或 `openh264-sys2`。研究包仍为 `serde_json` 启用 `arbitrary_precision`，因此工作区构建与独立 `-p gw2-rebuild` 的依赖特性图不同。不能由此推出游戏行为差异。依赖图正负核验见 `re/tools/test_feature_isolation.py`。

两份清单共用同一个 `gdext` 提交和 `lazy-function-tables`。首次从 0.5.5 预载版升级时，原有注册表缓存并不包含新的 Git 仓库。选择依据见[绑定路径](06-verification.md#376-原版绑定的方法表与选项)、[接口失败位置](06-verification.md#377-用接口失败位置区分两份-api-包)和[主线程建表](06-verification.md#403-主线程建表按实际加载的库核对)。原版完整锁文件仍〔未知〕。

离线构建需先备齐 `Cargo.lock` 中的依赖。若本地缓存缺包，在下方导出变量后联网执行 `cargo fetch --locked`。报文与回放固定 `serde 1.0.204`、`serde_json 1.0.121`，压缩使用 `flate2 1.0.30` 与锁文件中的 `miniz_oxide 0.7.4`、`crc32fast 1.4.2`。从旧版更新后也需要补齐这些包。调整版本时复跑[录制和读取对拍](06-verification.md#30-回放录制与读取)、[跨平台报文和回放检查](06-verification.md#409-事件中的正指数与带符号零)和[压缩校验对照](06-verification.md#417-linux-压缩校验的版本对照)。

〔观测〕Windows 2.0.60 原版 DLL 的路径串包含 `clap_builder 4.5.11`、`clap_lex 0.7.2`、`anstream 0.6.15`、`anstyle 1.0.8` 和 `anstyle-parse 0.2.5`。复原端按同版选择 `clap` 与派生宏。Windows 目标上，`anstream 0.6.15` 与 `anstyle-wincon 3.0.12` 会重复实现 `WinconStream`，报 E0119。锁文件采用 `clap 4.5.11` 随包锁定的 `anstyle-wincon 3.0.3`，已在 x86_64 GNU 交叉构建通过。〔未知〕原版外层宏和控制台适配库的确切补丁版本。更新锁文件时需同时验证 Windows 目标和[命令行样本](06-verification.md#60-启动参数与崩溃报告)。

### 1.1 本机离线开发环境设置

本机离线依赖与工具链位于仓库内 `.reference/`（已 gitignore）。`CARGO_HOME` 与 `CARGO_TARGET_DIR` **必须分行导出**（同一行展开会读到空 `$CARGO_HOME`）：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

cargo test --offline
cargo test --offline --features gdext-bindings
cargo build --release --offline
```

本地 `cargo test` 默认使用 `line-tables-only`，每个集成测试仍保留回溯需要的文件名和行号。要在调试器里检查局部变量和类型，可为那一条测试命令加 `CARGO_PROFILE_TEST_DEBUG=2`。开发库的完整 DWARF 仍用 `cargo build --offline -p gw2-rebuild --features gdext-bindings` 生成。公开 CI 单独设置 `CARGO_PROFILE_TEST_DEBUG=0`。

清理前先停下使用同一目标目录的构建与测试。用生成缓存的 Cargo 版本执行 `cargo clean --offline --profile dev -p gw2-re -p gw2-rebuild --dry-run` 预览，确认后去掉 `--dry-run`。这会清掉两个包共用的 `debug/` 下的开发、测试及示例产物，保留第三方依赖和 `release/`。切换过 Cargo 版本时，另一个版本的目录布局可能仍有残留。重新运行客户端自测前要按 §3 重建开发库和 `serve_match`。

> 勿将临时产物写入 `/tmp`：沙箱内 `/tmp` 为逐命令独立的 tmpfs，跨命令会消失；临时产物统一放 `.agent-work/`。

### 1.2 入口契约与 C ABI 探针

仓库提供两个无需 Godot 编辑器的独立验证探针：

```bash
# 1) 验证 dlopen / dlsym(gdext_rust_init) / initialize / deinitialize 回调计数
gcc -O1 -o .agent-work/gdext_probe re/tools/gdext_probe.c -ldl
.agent-work/gdext_probe "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"

# 2) 验证 C ABI (gw2_parse_len / gw2_shot_points / gw2_correction) 与上游逐点对齐（5 组 10,493 点）
$PWD/.reference/venv/bin/python re/tools/capi_check.py
```

---

## 2. 原版 GDExtension 的公开 API 面

在 Godot 4.7.2 运行模式下加载原版 `libgraphwarrust.so` 对比 `ClassDB` 基线，确认原版共注册 **12 个自定义类、25 个方法**〔观测〕：

| 类 | 公开方法 |
|---|---|
| `GraphwarFunctionInput` | `on_text_change`, `on_text_submitted`, `on_size_changed`, `force_update_cb` |
| `GraphwarRootNode` | `request_permissions_result`, `purchase_confirmed`, `purchase_pending`, `purchase_denied`, `log` |
| `GraphwarSetupControl` | `on_text_change`, `on_visibility_change`, `force_title_update`, `on_chat_submitted` |
| `GraphwarPlane` / `EntityDrawer` | `on_resized` |
| `GraphwarButton` | `pressed`, `button_up`, `button_down`, `get_input_text`, `set_input_text`, `get_long_press_input_text`, `set_long_press_input_text` |
| `GraphwarAdSwitch` | `are_ads_enabled`, `get_ad_unit_id` |
| `PlayerShowcase` | `on_text_change` |
| `AxisDrawer`, `EffectDrawer`, `GraphwarLanVBox`, `GraphwarLongPressAnimation` | 无公开方法 |

〔观测〕原版只导出 `GraphwarButton.input_text` 和 `long_press_input_text` 两个属性。玩法逻辑留在 Rust 内部。复原端的额外类和检查接口只在开发配置中注册。[玩家构建](06-verification.md#101-玩家构建与屏表)按同样口径严格比较，不允许有额外项。[类表与回调对照](06-verification.md#96-公开方法与平台回调)会分开统计额外项，方法比较排除加载时动态分配的 ID。

---

## 3. 更新客户端并运行 `selftest`

修改 `src/` 或新增 `.gd` / `.gdextension` 后，必须按顺序同步二进制并刷新 Godot 导入缓存，否则引擎会静默加载旧库或跳过新脚本：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

# 1) 重新构建并更新 client/libgw2_rebuild.so
cargo build --offline --features gdext-bindings
tmp_lib="$(mktemp client/.libgw2_rebuild.XXXXXXXX)" &&
  cp --preserve=mode "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" "$tmp_lib" &&
  cmp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" "$tmp_lib" &&
  mv -f "$tmp_lib" client/libgw2_rebuild.so
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --import
```

若另一个 Godot 进程仍在运行，原地覆盖共享库可能使正在映射该文件的进程收到 `SIGBUS`。上面先在同一目录写好临时文件，校验后再改名。已经运行的实例沿用旧库，重启后才使用新库。

在 Linux 上运行 `bash client/run.sh dump` 或 `selftest` 时，显式设置的 `GODOT` 应指向可执行文件。未设置时先找 `.reference/godot/`，再找 `./build.sh` 安装的 `.gw2-build/tools/Godot_v4.7.2-stable_linux.x86_64/`，然后尝试旧的 `tools/` 目录。启动器使用仓库内的 `client/`，仍需按上面步骤部署动态库。自定义资源编译的版本检查另见[资源包说明](22-asset-packs.md)。

### `selftest` 的运行环境

`@@SELFTEST_COVERAGE` 中的 `checks` 统计实际执行的断言，失败断言也占一条。核对 `SELFTEST … passed, … failed`、缺项和最终退出码。最近一次遇到 24 项脚本通过、自测执行 783 条而进程返回 1，旧报告只留下解析非法 JSON 的栈尾。同库复测 783 条通过时也出现该诊断。〔未知〕首次失败的是哪条断言。验收仍保留失败记录。现在[报告器](../tools/self_audit_live.py)优先保留自测汇总、失败提示与引擎错误首行，超时也保留退出诊断。

先构建 `serve_match`，为 `replay_player` 和 `replay_ode` 准备两份只读样本。自检从 `HOME` 下的原版路径读取样本。启动器每次为复原端 `user://` 分配独立的 `XDG_DATA_HOME`，退出时清理本次目录。即使 GUI 已有回放，也可以直接复跑空列表检查。保留 GUI 的所有文件。自检报告应为 `missing=0`、`silent=0` 且失败数为 0。

```bash
cargo build --offline --example serve_match
H=$PWD/.agent-work/fakehome
mkdir -p "$H/.local/share/godot/app_userdata/Graphwar/replays"
cp .reference/replays/gw2-replays-snapshot/replays/{1793897298,1783255495} \
   "$H/.local/share/godot/app_userdata/Graphwar/replays/"
HOME="$H" GW2_NET_SERVER="$CARGO_TARGET_DIR/debug/examples/serve_match" bash client/run.sh selftest
```

---

## 4. 跨平台编译（Windows x86_64 / Android arm64）

〔观测〕在 Linux 主机上用默认功能交叉编译 Windows DLL 和 Android `.so`。下表记录的是手写入口。后文的词元测试另启用开发版绑定。

| 目标三元组 | 所需工具链 | 产物路径 | `.gdextension` 映射 |
|---|---|---|---|
| `x86_64-pc-windows-gnu` | 便携 `llvm-mingw`（UCRT；需在库目录软链 `libunwind.a → libgcc_eh.a`、`libclang_rt.builtins → libgcc.a`） | `$CARGO_TARGET_DIR/x86_64-pc-windows-gnu/release/gw2_rebuild.dll` | `res://gw2_rebuild.dll` |
| `aarch64-linux-android` | 便携 Android NDK r27c（`aarch64-linux-android21-clang`） | `$CARGO_TARGET_DIR/aarch64-linux-android/release/libgw2_rebuild.so` | `res://android/arm64-v8a/libgw2_rebuild.so` |

本机的便携 Rust 工具链已安装这两个目标。`minimp4-sys` 同时使用 `cc` 和 `bindgen`，后者也要指定 NDK 的目标和头文件目录，否则可能读到宿主的 `bits/floatn.h`。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home"
export CARGO_TARGET_DIR="$CARGO_HOME/target-cross"
LMW=$PWD/.reference/toolkits/llvm-mingw-20240917-ucrt-ubuntu-20.04-x86_64/bin
NDK=$PWD/.reference/toolkits/android-ndk-r27c/toolchains/llvm/prebuilt/linux-x86_64/bin
export PATH="$PWD/.reference/rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin:$LMW:$PATH"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$NDK/aarch64-linux-android21-clang"
export CC_aarch64_linux_android="$NDK/aarch64-linux-android21-clang"
export CXX_aarch64_linux_android="$NDK/aarch64-linux-android21-clang++"
export AR_aarch64_linux_android="$NDK/llvm-ar"
export BINDGEN_EXTRA_CLANG_ARGS_aarch64_linux_android="--sysroot=$NDK/../sysroot --target=aarch64-linux-android21"
cargo build --release --offline --target x86_64-pc-windows-gnu
cargo build --release --offline --target aarch64-linux-android

WIN="$CARGO_TARGET_DIR/x86_64-pc-windows-gnu/release"
x86_64-w64-mingw32-gcc -O1 -o "$WIN/gdext_probe.exe" re/tools/gdext_probe.c
(cd "$WIN" && wine gdext_probe.exe gw2_rebuild.dll)
cargo test --release --offline --target x86_64-pc-windows-gnu -p gw2-re --no-default-features --features gdext-bindings --test function_token_truth --no-run
wine "$WIN"/deps/function_token_truth-*.exe
```

〔观测〕用 `objdump -p` 查看 Windows 导出和依赖，Android 则用 `nm -D --defined-only` 和 `readelf -d`。本机两个构建都导出 `gdext_rust_init` 和 13 个 `gw2_*` 函数。Windows 依赖系统 UCRT 和 Win32 DLL，Android 依赖 `libc`、`libm` 和 `libdl`。在 Wine 下，PE 版 `gdext_probe` 通过 `LoadLibraryA` 与 `GetProcAddress` 加载入口，入口、初始化与反初始化调用次数均为 1。词元测试也通过，非 Linux 目标仅比较 NaN 分类，未要求符号位一致。如果目录有多个同名测试产物，应使用 Cargo 本次打印的路径。

交叉链接 `re/tools/windows_path_probe.rs` 需要宿主端过程宏所在的依赖目录和 `windows-targets` 的导入库。下面使用当前 `Cargo.lock` 对应的版本。

```bash
wlibs48=("$CARGO_HOME"/registry/src/*/windows_x86_64_gnu-0.48.5/lib)
test -f "${wlibs48[0]}/libwindows.0.48.5.a"
wlibs=("$CARGO_HOME"/registry/src/*/windows_x86_64_gnu-0.52.6/lib)
test -f "${wlibs[0]}/libwindows.0.52.0.a"
rustc -L "native=${wlibs48[0]}" -L "native=${wlibs[0]}" --edition=2021 --crate-type=cdylib --target x86_64-pc-windows-gnu \
  -C linker=x86_64-w64-mingw32-gcc -C opt-level=3 -C target-feature=+crt-static re/tools/windows_path_probe.rs \
  --extern gw2_rebuild="$WIN/libgw2_rebuild.rlib" \
  -L dependency="$WIN/deps" -L dependency="$CARGO_TARGET_DIR/release/deps" \
  -o "$WIN/windows_path_probe.dll"
```

探针也可链接 `player-build` 编译的 rlib。此时仅在探针内将输入转成 `FunctionToken`，调用生产采样器。对应的原版 DLL 及同包的 `libstdc++-6.dll`、`libgcc_s_seh-1.dll` 和 `libwinpthread-1.dll` 放在同一私有目录。对比当前 DLL、候选和历史夹具的命令见[验证 §311](06-verification.md#311-玩家源码与研究接口的分离)。检查 `objdump -p "$WIN/windows_path_probe.dll"` 列出的导入。若导入 `libc++.dll`，加载探针时应保证同一工具链的该库与其依赖 `libunwind.dll` 可见，可把 `$LMW/../x86_64-w64-mingw32/bin` 的 Windows 路径加入 `WINEPATH`。采样、化简和回放分别按[验证 §120](06-verification.md#120-windows-函数与回放点列)执行。

[验证 §41](06-verification.md#41-windows-公式入口与浮点环境) 与 §120 的可选同进程测试还需要原版 `.reference/windows/graphwarrust-2.0.60.dll`、冻结回放和该 DLL 导入的 MinGW 运行库。本机将 `libstdc++-6.dll`、`libgcc_s_seh-1.dll`、`libwinpthread-1.dll` 放在测试可执行文件所在目录，加载时使用程序目录与系统目录。原版和复原版使用各自的分配器。这里的额外运行库是原版的依赖。Windows 电脑玩家的独立原版执行用 64 位 Python 和 `unicorn`，另编译 `re/tests/support/windows_x87.rs` 作为进程内的测试辅助 DLL，见[验证 §121](06-verification.md#121-windows-电脑玩家的搜索与常数)。这些工具只用于复核。

复核数学运行库时，先分开检查 CPU、链接输入和运行时，见[验证 §359](06-verification.md#359-两台处理器的-x87-舍入)、[验证 §360](06-verification.md#360-windows-玩家库的数学调用)、[验证 §361](06-verification.md#361-linux-数学库的链接与装载)。角度循环已直接使用 Rust `sin_cos`。标量实验只在临时副本中切换实现，普通玩家构建保留平台适配。

〔观测〕Windows x64 的数值内核单元测试默认逐位比较历史 Windows 真机记录。用 `GW2_WINDOWS_MATH_ORACLE=dll` 仅在本次测试中选择同进程原版 DLL，仍比较全部输入，并另报历史差异。该模式需要上述 DLL 及依赖，校验指纹后才调用。不影响客户端运行。历史、Wine 和 Windows 11 的结果分列在 [C-12](CONFLICTS.md) 与[验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。

在完整检出的根目录打开独立 PowerShell 会话。先用 `build.cmd --portable --build-only` 完成 Windows 便携版构建，备齐测试所需的 Cargo 缓存、原版 DLL、同目录下的三个运行库与冻结回放。若复用另一测试目录的 Cargo 缓存，`CARGO_HOME` 需指向实际缓存。下面只改变本次会话，工具路径按 `d41e12c` 所用版本列出。

`gw2-rebuild` 的数学内核单测沿用 `player-build`。`gw2-re` 的词元、回放和 Broker 测试依赖开发接口，使用 `--no-default-features --features gdext-bindings`。UI、管理器和绘制器布局测试单独启用 `player-build`。分开运行可避免 Cargo 合并两组特性。测试本身仍需 `re/`，其中的同进程原版 DLL 对照仅供研究。

```powershell
$triple = "x86_64-pc-windows-gnu"
$base = (Resolve-Path .gw2-build).Path
$bin = "$base\tools\rust-1.99.0-$triple\bin"
$python = "$base\python-3.14.11\python.exe"
$lib = "$base\target\$triple\release"
$original = (Resolve-Path .reference\windows\graphwarrust-2.0.60.dll).Path
$env:PATH = "$bin;$env:PATH"
$env:RUSTC = "$bin\rustc.exe"
$env:CARGO_HOME = "$base\cargo-home"
$env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = "rust-lld.exe"
$common = @("--target-dir","$base\target","--release","--locked","--offline","--target",$triple)
$env:GW2_WINDOWS_MATH_ORACLE = "dll"
try {
    cargo test @common -p gw2-rebuild --no-default-features --features player-build --lib matches_the_direct_original_windows_math_oracle -- --nocapture
    if ($LASTEXITCODE) { throw "Windows math comparison failed" }
} finally {
    Remove-Item Env:GW2_WINDOWS_MATH_ORACLE
}
cargo test @common -p gw2-re --no-default-features --features gdext-bindings --test function_token_truth --test replay_function_truth --test windows_broker_truth -- --include-ignored --test-threads=1 --nocapture
if ($LASTEXITCODE) { throw "Windows research tests failed" }
cargo test @common -p gw2-re --no-default-features --features player-build --test gdext_ui_layout_truth --test manager_layout_truth --test gdext_drawers_layout_truth
if ($LASTEXITCODE) { throw "Player layout tests failed" }
```

〔观测〕`windows_broker_truth` 中的端口占用测试需抢先绑定相同的 `0.0.0.0`。在本次 Windows 11 上先占 `127.0.0.1` 时通配监听仍能成功，使预期的绑定失败没有发生。改为同地址占用后，Windows 本机编译和交叉编译的九项测试均通过。服务端监听代码未变。

〔观测〕研究工具的 `re/scaffold/rng.rs` 用 `rand` 的线程随机源或固定种子驱动离线测试，`seed_from_os` 用 `OsRng` 取种子。`re/scaffold/replaydiff.rs` 在 Windows 下默认从 `%APPDATA%\Godot\app_userdata\Graphwar\replays` 读取玩家回放。同进程对照则使用仓库中的冻结样本。

〔未知〕Windows 物理机上的全场交互、Android 手机真机运行和 macOS 实体显示仍需另验。四个桌面目标的编译、加载和主场景启动分开记录。

### 4.1 Android ARM64 纯玩家库与本地调试包

这一项使用 `player-build`，从当前提交的独立源码归档开始。先在 Linux x86-64 上准备 Rust 的 `aarch64-linux-android` 目标、NDK r27c、已缓存的 Cargo 依赖与宿主 C/C++ 工具。若需要 APK，再准备带 fontTools 的 Python 3.11+、Godot 4.7.2 官方 Linux 编辑器和同版完整导出模板、JDK 21 与 Android SDK Build Tools 36.1.0。示例中 `P` 是含 Unicorn 的研究环境 Python，`python3` 是含 fontTools 的宿主 Python。

```bash
export CARGO_HOME="$PWD/.reference/cargo-home"
P="$PWD/.reference/venv/bin/python"
T="$PWD/.reference/toolkits"
G="$PWD/.reference/godot"
D=$(mktemp -d)
python3 -B re/tools/android_player.py --build "$D/build" --ndk "$T/android-ndk-r27c"
A="$D/build/target/aarch64-linux-android/release/libgw2_rebuild.so"
"$P" -B re/tools/android_profile_pair.py --check --player "$A"
"$P" -B re/tools/android_logger_init.py --check
```

[库检查](../tools/android_player.py)在新目录分别构建 Android 扩展和编辑器所用的 Linux 宿主库。以 `--source "$D/build/src" --target-dir "$D/build/target"` 可重查 Android ELF 与依赖清单。重查不能单独证明事后放入的文件来自同一次编译。保留第一次导出的提交号与产物摘要。当前无录像 ARM64 库要求 82 份 `src/` 输入（含 `lib.rs`，不含视频编码器）和 `compat/runtime/bot_workers.rs`。四个历史版本使用旧的 85 项清单，校验器同时核对对应的数学源码指纹。

[Android 数学入口的同目录复算和跨目录差异](06-verification.md#579-android-数学入口随构建目录变化的地址)使用独立构建目录。逐字节比较源码变更时，先另存旧产物，在相同路径重新构建。改动输出目录名就可能影响只读数据的地址。

[合成素材检查](../tools/android_smoke.py)只接受仅有回环接口的环境。以下示例需要用户命名空间。SDK 与模板来自本机，导出不访问设备。`--with-control` 同时生成无网络权限的失败对照，两个 APK 和新生成的调试密钥仅用于本地验证。目录中有临时私钥，不要发布或整目录上传。默认房间发现和崩溃上报已关闭，日志监听仍会启动。使用隔离的测试环境，不要导入真实账号或个人存档。

```bash
unshare --user --map-root-user --net bash -ec 'ip link set lo up; exec "$@"' -- \
  python3 -B re/tools/android_smoke.py --build-dir "$D/build" --out "$D/apk" \
  --templates "$G/4.7.2.stable-templates/Godot_v4.7.2-stable_export_templates.tpz" \
  --godot "$G/Godot_v4.7.2-stable_linux.x86_64" --sdk "$T/android-sdk-validation" \
  --java-home /usr/lib/jvm/java-21-openjdk --with-control
```

查看 `$D/apk/report.json`。两个包都检查清单、签名、资源、ARM64 库身份和对齐。`host` 是 Linux 宿主上的主场景，`launch` 和 `original_comparison` 保留未执行。Android 的启动与原版逻辑另验，见[验证记录](06-verification.md#371-android-纯玩家构建和启动)。导出模板的最低 SDK 为 24，扩展以 API 29 链接，本轮只在 API 33 的 Waydroid 验证，不能据清单承诺 API 24 至 28 可用。

### 4.2 Android 录像库与头文件对照

在 §4.1 的环境中，`--video-codecs` 让 Android 扩展与 Linux 导入宿主都编入 OpenH264 和 minimp4。需要可用的 libclang 和 NDK 的 C++ 工具。两边都在导出树以 `--locked --offline` 构建。以下命令在仓库根运行，`NDK_BETA` 指向已解压的 r27-beta2。若要复核[原生函数对照](06-verification.md#599-录像库的原生代码与-android-头文件)，使用带相同 Android target 的 Rust 1.96.0，保留未剥离的库和各自的 Cargo 对象目录。

```bash
NDK_BETA="$PWD/.reference/rust-1.96-android/android-ndk-r27-beta2"
python3 -B re/tools/android_player.py --build "$D/video" --ndk "$NDK_BETA" --video-codecs
python3 -B re/tools/android_player.py --build "$D/header21" --ndk "$NDK_BETA" --video-codecs --video-cxx-api 21
T21="$D/header21/target/aarch64-linux-android/release"
T29="$D/video/target/aarch64-linux-android/release"
L=libgw2_rebuild.so
"$P" -B re/tools/android_codec_imports.py --check --negative --video "$T21/$L" --modern "$T29/$L"
"$P" -B re/tools/android_codec_objects.py --check --negative --objects "$T21/build" \
  --video "$T21/$L" "$T21/build" --modern "$T29/$L" "$T29/build"
```

默认 C、C++、bindgen 与链接均用 API 29。`--video-cxx-api` 仅在新建录像库时可用，改变 C++ 目标头文件，候选值为 21、22、23、29。两种检查器的 `--video` 指 21、22，`--modern` 指 23、29。检查器需要原版 Android 库及未裁剪的物证，不能用缺少符号的包替代。换源码后先核对入口与导入项，历史记录的二进制摘要仅对应当时的树。

要导出合成测试包，沿用 §4.1 的隔离命令，将 `--build-dir "$D/build" --out "$D/apk"` 换成 `--video-codecs --build-dir "$D/video" --out "$D/video-apk"`。两端编译清单、函数、APK 中的扩展依赖及 Godot 注册都会检查。导出成功仍需另验设备和 MP4 内容。已保存的启动物证可按[冷启动记录](06-verification.md#600-waydroid-冷启动与错误消息去向)离线核对，录像包同时指定 `--video-codecs`。

要验证保存片段，导出时另加 `--clip` 并使用新的 `--out` 目录。该模式在启动测试包后自动构造一份回放，触发控件并在应用内检查和删除生成的文件。仅用于全新安装的 `org.gw2rebuild.smoke`，不覆盖现有应用、回放或录制目录。测试要求没有 Android 相册插件。导出脚本只生成和检查包，不会自动安装或访问设备。

设备侧的保存和卸载回执用 [android_cold_start.py](../tools/android_cold_start.py) 加 `--video-codecs --clip` 复核，命令与目录格式见[验证 §612](06-verification.md#612-waydroid-从回放列表到片段文件)。在 Linux 上可用同一导出目录内的 `scene/` 分别加载两份 Linux 库，对照[片段与摘要](06-verification.md#613-样本数与画面内容)。两种检查分别记录。

## 5. 公开构建与本地物证

[Native player checks](../../.github/workflows/native.yml) 在推送到 `master`、提交拉取请求和手动触发时运行。每一行均在对应的 [GitHub 托管运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) 上检查系统、CPU 和 `rustc -vV` 的宿主三元组。

| 运行器 | Rust 目标 | 检查的玩家库 |
|---|---|---|
| `ubuntu-24.04` | `x86_64-unknown-linux-gnu` | ELF64 x86-64 |
| `windows-2025` | `x86_64-pc-windows-msvc` | PE32+ AMD64 DLL |
| `macos-15-intel` | `x86_64-apple-darwin` | Mach-O x86_64 dylib |
| `macos-26` | `aarch64-apple-darwin` | Mach-O arm64 dylib |

〔观测〕[首轮运行](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52020500361)中，Linux 与 Windows 的公开回归和干净库加载均成功。Intel Mac 通过库加载，但回归失败。原 `macos-15` 的 arm64 任务未获分配，计为未执行。改用上表标准运行器后，两种 Mac 的系统版本也不同，不能把数值差异单独归因于 CPU。

〔观测〕[`7ee15f36` 的四个桌面任务](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52029116501)均实际完成公开回归、无研究区的库构建及加载、合成素材重建和无窗口主场景启动。两种 Mac 也完成了系统数学调用测量。依赖本地回放的忽略项不计为通过。该次运行尚无 iPhoneOS 步骤。

在没有 `.reference/`、未设置回放覆盖变量的全新检出中，使用 Python 3.12 和 stable Rust。以下以 Linux 为例，其他平台替换为表中目标。

```bash
python3 re/tools/test_native_ci.py
python3 re/tools/test_player_ci.py
python3 re/tools/test_player_export.py
python3 re/tools/test_player_readmes.py
python3 re/tools/native_ci.py tests x86_64-unknown-linux-gnu
python3 re/tools/native_ci.py player x86_64-unknown-linux-gnu
# 在隔离 Python 环境中安装生成测试字体所需的工具
python3 -m pip install fonttools==4.69.1
python3 re/tools/native_ci.py smoke x86_64-unknown-linux-gnu
```

- `tests` 对 `gw2-re` 关闭默认功能，运行[脚本](../tools/native_ci.py)所列的公开测试与仓库夹具。事件布局检查按字段位置和线上字节比较，各平台内存里的空值首字另见[验证 §111](06-verification.md#111-各端事件解码与空值)。摘要区分执行通过、失败、忽略和整组未执行。按 Cargo 输出的测试源路径与可执行文件名配对，逐组核对测试声明、开始和结束数量、每条结果及忽略名单。私有测试意外通过、重复、漏报、被过滤、进程失败都会使检查失败。Windows x64 多编入 `windows_function::original_windows_function_entries`，需要自备 DLL 和快照。
- `player` 按当前提交导出玩家文件，由副本自己的脚本用独立 Cargo 目录和默认特性编译无视频库。检查依赖清单、目标格式和架构，在新进程加载动态库并查找 `gdext_rust_init`。这一步只到符号查找，仍需另验 Godot 初始化、资源导入、显示、视频和原版对照。Windows 这一步走 MSVC，原版数值环境见[验证 §360](06-verification.md#360-windows-玩家库的数学调用)。
- `smoke` 重新导出另一份干净源码，用公开的 `build.cmd` 或 `build.sh` 离线构建，资源全部生成，字体只画方框。检查占位来源、Godot 导入、主场景、装入的库与本次构建输出、同目标 `.d` 依赖。先前的 `player` 步骤提供 Cargo 下载缓存，两个构建目录互不共用。CI 下载的 [fontTools](https://pypi.org/project/fonttools/4.69.1/) 纯 Python wheel 固定 SHA-256。已备齐依赖时也可运行 `python3 re/tools/clean_player.py --check-placeholder --godot "$GODOT"`。

指定 `GODOT=./工具/godot` 时，研究入口在切换目录前按调用者的工作目录定位引擎。只有命令名需要搜索 `PATH`。Windows 无后缀的程序名也可按 `PATHEXT` 补齐，macOS 可传 `.app` 目录或它的链接。干净副本中的子进程仍须校验版本，并在实际完成加载或启动后回写本次目标。仅有子进程退出码 0 不足以证明执行过指定步骤。

`smoke` 从空导入目录开始，检查 Godot 的导入和启动日志、主场景和启动脚本、导入的六种音频以及唯一的 `GW2_CLIENT_READY`。合成包还逐项核对纹理、两个字体、按钮字体和音频的来源。导出检查只允许已列明的 45 个视图链接使用对应的文本形式。反例见[独立入口](../tools/test_player_ci.py)、[资源包](../tools/test_asset_pack.py)和[导出校验](../tools/test_player_export.py)测试。

〔观测〕用 `0612228d` 的无 `re/` 副本叠加本次构建脚本，在断网的 Wine 环境执行 `build.cmd C:\Graphwar_II_windows.zip --build-only --offline --portable`。45 个链接均为文本，使用本地缓存和自备 2.0.60 包。空目标目录编到主场景后外层会话中断。同目录复跑正常退出，核对启动标记、DLL 内容和 `x86_64-pc-windows-gnu` 的依赖清单，含 82 个 `src`、3 个 `compat`、0 个 `re` 输入。只覆盖这次离线构建，联网下载和原生 Windows 启动须另验。

检查现存的 Cargo 构建时，`player` 和 `smoke` 会在归并路径之前逐项核对 `.d` 中的输出和输入。〔观测〕Linux 含空格目录的直接构建中，`4370d2cf` 普通版实际列出 82 个 `src` 和 4 个 `compat` 文件。另在清单副本中经目录链接再取 `..`，能指向另一棵树的同名输入或输出。先做字符串归一会误收，现有检查也会拒绝夹在合法项中的同名路径。反例为人工构造，未在原始清单中看到混入。对于已经删除临时工作区的历史记录，只能检查路径文本。

独立源码副本直接使用以下入口。`player` 在副本根目录调用 Cargo，将产物放到新临时目录。`smoke` 另建临时副本，Godot 下载、资源导入及用户目录互相隔离。引擎可由 `GODOT` 指定，离线构建前需备齐 Cargo 依赖与字体工具。两条命令均拒绝含研究目录、旧产物或素材缓存的检出。完整工程的研究入口会在新的 Python 进程中调用相同脚本，在执行前后都对照导出提交。模块集合从副本 `src/` 读取，完整工程再与 Android 原件模块表独立比较。

```bash
python3 -E -s -B -X utf8 build_support/player_ci.py player x86_64-unknown-linux-gnu
python3 -E -s -B -X utf8 build_support/player_ci.py smoke x86_64-unknown-linux-gnu
```

〔观测〕本机 Linux x86-64 的隔离预演中，公开回归 19 个套件有 16 个实际执行，123 项通过，0 项失败，10 项忽略。`replay_player_truth`、`replay_function_truth`、`diffconv_parity` 三组全为忽略项。复制同一套件补数量、跨组调换通过项或私有项、套件与执行文件错配、篡改开始数量或公开测试名都会被拒绝。玩家库与合成资源启动另行实跑。该次没有在公开环境执行原版二进制、私人回放、签名或设备测试。
- 公开任务不接收原版包、私有回放或玩家目录，不发布构建产物。仓库内有真值的部分可检验所选字段。合成用例仅用于回归。没有运行的项目不计作通过或原版复原证据。

〔观测〕[`387630b3`](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52032333539) 和 [`d45789c7`](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52036255939) 两次均未分配到 Apple Silicon 运行器，iOS 步骤也未执行。现在将 iPhoneOS 交叉编译放在 Intel Mac 上，Apple Silicon 的桌面任务仍需独立通过。Linux 同时跑四个 Android 校验器的合成测试，不安装 SDK 或导出 APK。

〔观测〕[`6422cce3` 的 Intel Mac 任务](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52120751802/job/161164810803)通过桌面构建和合成资源启动，随后 iPhoneOS 步骤返回 1。〔未知〕原日志摘要不足以区分出错命令。现在把 SDK 查询、Rust 目标安装、编译与产物检查分成三步。仅目标安装最多尝试三次，连续失败时任务报错，后续编译跳过。未执行的编译不计为通过。

按 [Rust iOS 目标文档](https://doc.rust-lang.org/rustc/platform-support/apple-ios.html)准备 Xcode 和 iPhoneOS SDK。在安装原生 Rust 的 Intel 或 Apple Silicon Mac 上，从仓库根执行以下命令。

```bash
export RUSTUP_TOOLCHAIN=stable
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-version
rustup target add --toolchain stable aarch64-apple-ios
python3 re/tools/native_ci.py player aarch64-apple-ios
```

脚本重新导出不含 `re/` 的源码，交给 Cargo 的临时环境不继承桌面 `SDKROOT`。本项选择 iOS 15.0 作为编译下限。核对依赖清单、单架构 arm64 动态库、唯一的设备平台与最低版本记录，再核对 `_gdext_rust_init` 的全局代码符号和导出表地址。不会在 Mac 进程加载该库，`tests` 和 `smoke` 也拒绝这个目标。

〔观测〕本机用最小 C 函数和 LLVM 合成目标文件，另用 [验收脚本测试](../tools/test_native_ci.py) 覆盖缺失和重复记录。对照包括同架构模拟器、Catalyst、桌面库、不同最低版本、仅符号表正确的库和同名数据。本项没有导出应用、签名、运行 XCTest 或访问真机。

〔观测〕[自备的 2.0.60 原包](06-verification.md#8651-应用要求与动态库下限)在两个 `Info.plist` 中都声明最低 14.0，主程序和 Rust 框架的 Mach-O 构建下限分别为 14.0、12.0，均用 iPhoneOS SDK 26.5。CI 仍按 15.0 核验自己的动态库，未验证复原端在 14.0 上运行。原包检查仅在本地执行，不属于公开 CI。

### 5.1 本地语料的选择和失败条件

[研究包的构建脚本](../build.rs) 只影响 `gw2-re`。缺少冻结目录时，仅依赖该目录的用例显示为 `ignored`。三个语料测试文件 `diff_conv`、`diffconv_parity`、`replay_diff` 优先用显式 `GW2_REPLAY_DIR`，默认用冻结快照。命令行工具仍保留各自的目录选择。指定错误目录、缺必需样本或显式强跑却没有数据都会失败。

研究包的 `corpus_head_cap_equals_full_parse` 比较预览与全扫描。它先认旧变量 `GW2_REPLAYS_DIR`，再按 `GW2_REPLAY_DIR` 和冻结目录选择。选定自备目录时只说明该目录的结果。验证冻结样本前请取消两项覆盖。时钟测试在主库里，无快照仍检查内嵌会话，同时打印 `SKIP 6`。要求快照时缺料会失败。以下 `--lib` 命令从仓库根同时选中这两项，传 `--nocapture` 可查实际会话和文件数。

```bash
unset GW2_REPLAY_DIR GW2_REPLAYS_DIR
GW2_REQUIRE_REPLAY_SNAPSHOT=1 cargo test --offline --locked --lib -- --nocapture corpus_head_cap_equals_full_parse backend_clock_queue_and_manager_state_follow_original
GW2_REQUIRE_REPLAY_SNAPSHOT=1 cargo test --offline --locked --test replay_function_truth -- --include-ignored
GW2_REQUIRE_REPLAY_SNAPSHOT=1 cargo test --offline --locked --test replay_endings_truth -- --ignored --exact recorded_inputs_up_to_each_ending
# Linux 原件的可选子检查需要显式指定解释器。
GW2_REQUIRE_REPLAY_SNAPSHOT=1 GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --offline --locked --test replay_function_truth --test replay_reader_truth --test game_recorder_truth -- --include-ignored
GW2_REQUIRE_REPLAY_SNAPSHOT=1 GW2_PARITY_FULL=1 cargo test --release --offline --test diffconv_parity
```

首个开关要求 `MANIFEST.tsv`、`SHA256SUMS` 和其中列出的 401 份不同回放都在。内容摘要由三轴命令的 `bit_exact_attrib.py --snapshot` 另验。第二个开关增加全量收敛层和内核的对照。Windows 的点列对照还需自备原版 DLL，命令见 §4。Linux 默认核对存档，指定 `GW2_ORACLE_PYTHON` 才额外执行原版机器码。两类结果应分开记录。

`check_player_build_isolation.py` 未指定原版库时会单列 `original_exports_check`。默认文件不存在则显示 `skipped`，此时只核对固定符号集。显式传入 `--orig-so` 会要求文件存在。`v3_source_gap_audit.py --check` 要求所有声明扫描的台账存在且有数据，即使某张表无需登记缺口。

〔观测〕`62c25bc0` 的 Linux 无私有文件副本编入 19 组，16 组执行了 122 项，3 组全部忽略，合计 10 项忽略。分别给 9 个含忽略项的测试目标追加 `-- --ignored`，10 项均失败，0 项通过。另以 `--features gdext-bindings --test wave4_slice3a_truth -- --ignored live_replay_` 强跑 3 项，均因缺物证失败。只保留清单却缺实际回放的目录也未通过必备检查。这些是本机对检查流程的负控，其他架构须查各自的任务记录。

〔观测〕加入回放列表测试后，在无私有文件的 Linux 源码副本中运行 `python3 -B -X utf8 re/tools/native_ci.py tests x86_64-unknown-linux-gnu`。20 组中有 17 组实际执行，139 项通过，0 项失败，10 项忽略（含 3 组整组忽略）。忽略项不计入实跑或原件证据。普通玩家库的可编译范围与发布回归子集另见[验证 §652](06-verification.md#652-回放列表的玩家库验收)。

### 5.2 Mac 数学库与回归用例

〔观测〕[原版分派检查](../tools/macos_token_dispatch.py)读入两个有指纹的 2.0.60 切片。`evaluate_token` 在 x86_64 为 `0x8d3f0`，arm64 为 `0xb647c`。每端 82 个输入中，52 个直接求值，2 个括号走到 `panic_fmt`，另外 28 个经尾跳调用 `pow`、`log10`、`log`、`exp`、`sin`、`cos`、`tan`，各 4 次。〔逐位〕核对外部调用的实参与模拟返回值，直接结果中的 NaN 仅核类别。这一步未执行原生 Apple 数学库或异常展开。

```bash
.reference/venv/bin/python re/tools/macos_token_dispatch.py --check
# 下列测量只能在 macOS 运行
python3 re/tools/macos_token_dispatch.py --host-libm
```

第二条只在宿主实测这 28 个数学调用，单列相对 Linux 夹具的不同位型。此测量本身不执行游戏代码。公开 CI 的真实用例、未执行的私有对照和本机原版指令检查分别记录。

〔逐位〕`6f5e1a39` 的两台运行器都在公开回归的第 55 行 `tan(-1)` 遇到差异。[Intel](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52023108181/job/160851809847) 与 [Apple Silicon](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/runs/52023108181/job/160851809662) 的 `libSystem` 直接调用返回 `bff8eb245cbee3a5`，Linux 夹具为 `bff8eb245cbee3a6`。Intel 另见第 49、50 行 `log10 / log` 返回负 NaN，Linux 为正 NaN。该次两台 Mac 的独立库加载与合成素材启动均通过，公开回归均失败。

[词元测试](../tests/function_token_truth.rs)在 macOS 用经核对的数值标签选择 C ABI 函数指针，传入夹具的原始操作数，对这 28 项逐位比较，包括 NaN 的位型。同一项 Rust 测试另用带符号零、次正规数和 NaN 载荷构造 21 组输入。对全部 49 组核对单词元，再各运行常量与变量两种表达式的递归和化简。新增的 21 组仅作同机对照。保留独立的 Python 宿主测量、Linux 原始夹具及其余词元断言。两种测量都不等于在 Mac 上原生运行原版游戏。
