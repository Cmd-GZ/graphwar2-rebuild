# 18 · 构建、GDExtension 集成与跨平台编译

本篇说明如何离线构建 `gw2_rebuild` 动态库、与 Godot 4.7 集成和运行客户端自检，以及 Windows 与 Android 的跨平台编译方法。

---

## 1. GDExtension 入口与两种绑定模式

原版 `libgraphwarrust.so` 仅导出一个业务符号 `gdext_rust_init`（godot-rust ABI 入口）。本仓库在 `Cargo.toml` 中同时产出 `cdylib` 与 `rlib`，提供两种互斥的绑定模式：

| 构建模式 | 命令 | 特点与用途 |
|---|---|---|
| 默认（手写 FFI） | `cargo build --release --offline` | `src/_scaffold/gdext.rs` 实现 `gdext_rust_init`。协议、数学解析、时间与回放使用 `serde`、`serde_json`、`regex`、`chrono` 和 `flate2` |
| 官方 gdext 绑定 | `cargo build --release --offline --features gdext-bindings` | `src/_scaffold/gdext_mod.rs` 使用 `godot` crate 0.5.x，启用客户端与 Godot 文件接口 |

离线构建需先备齐 `Cargo.lock` 中的依赖。若本地缓存缺包，在下方导出变量后联网执行 `cargo fetch --locked`。回放压缩使用 `flate2 1.0.30` 与锁文件中的 `miniz_oxide 0.7.4`。调整版本时复跑[录制和读取对拍](06-verification.md#30-回放录制与读取)。

### 1.1 本机环境设置（必填）

本机离线依赖与工具链位于仓库内 `.reference/`（已 gitignore）。`CARGO_HOME` 与 `CARGO_TARGET_DIR` **必须分行导出**（同一行展开会读到空 `$CARGO_HOME`）：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

cargo test --offline
cargo test --offline --features gdext-bindings
cargo build --release --offline
```

> 勿将临时产物写入 `/tmp`：沙箱内 `/tmp` 为逐命令独立的 tmpfs，跨命令会消失；临时产物统一放 `.agent-work/`。

### 1.2 入口契约与 C ABI 探针

仓库提供两个无需 Godot 编辑器的独立验证探针：

```bash
# 1) 验证 dlopen / dlsym(gdext_rust_init) / initialize / deinitialize 回调计数
gcc -O1 -o .agent-work/gdext_probe tools/gdext_probe.c -ldl
.agent-work/gdext_probe "$CARGO_TARGET_DIR/release/libgw2_rebuild.so"

# 2) 验证 C ABI (gw2_parse_len / gw2_shot_points / gw2_correction) 与上游逐点对齐（5 组 10,493 点）
$PWD/.reference/venv/bin/python tools/capi_check.py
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
| `GraphwarButton` | `pressed`, `button_up`, `button_down`, `get_input_text`, `set_input_text` 等 |
| `GraphwarAdSwitch` | `are_ads_enabled`, `get_ad_unit_id` |
| `AxisDrawer`, `EffectDrawer`, `GraphwarLanVBox`, `GraphwarLongPressAnimation`, `PlayerShowcase` | 无公开方法 |

所有玩法逻辑（解析、采样、命中、AI、回合、网络）均封装在 Rust 内部，不直接向 GDScript 暴露接口。

---

## 3. 更新客户端并运行 `selftest`

修改 `src/` 或新增 `.gd` / `.gdextension` 后，必须按顺序同步二进制并刷新 Godot 导入缓存，否则引擎会静默加载旧库或跳过新脚本：

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

# 1) 重新构建并更新 client/libgw2_rebuild.so
cargo build --offline --features gdext-bindings
cp "$CARGO_TARGET_DIR/debug/libgw2_rebuild.so" client/libgw2_rebuild.so
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --import
```

### `selftest` 的运行环境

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

〔观测〕在 Linux 主机上用默认功能交叉编译 Windows DLL 和 Android `.so`。本节只涉及手写入口。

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
x86_64-w64-mingw32-gcc -O1 -o "$WIN/gdext_probe.exe" tools/gdext_probe.c
(cd "$WIN" && wine gdext_probe.exe gw2_rebuild.dll)
cargo test --release --offline --target x86_64-pc-windows-gnu --test function_token_truth --no-run
wine "$WIN"/deps/function_token_truth-*.exe
```

〔观测〕用 `objdump -p` 查看 Windows 导出和依赖，Android 则用 `nm -D --defined-only` 和 `readelf -d`。本机两个构建都导出 `gdext_rust_init` 和 13 个 `gw2_*` 函数。Windows 依赖系统 UCRT 和 Win32 DLL，Android 依赖 `libc`、`libm` 和 `libdl`。在 Wine 下，PE 版 `gdext_probe` 通过 `LoadLibraryA` 与 `GetProcAddress` 加载入口，入口、初始化与反初始化调用次数均为 1。词元测试也通过，非 Linux 目标仅比较 NaN 分类，未要求符号位一致。如果目录有多个同名测试产物，应使用 Cargo 本次打印的路径。

交叉链接 `tools/windows_path_probe.rs` 还需要宿主端过程宏所在的依赖目录。

```bash
rustc --edition=2021 --crate-type=cdylib --target x86_64-pc-windows-gnu \
  -C opt-level=3 -C target-feature=+crt-static tools/windows_path_probe.rs \
  --extern gw2_rebuild="$WIN/libgw2_rebuild.rlib" \
  -L dependency="$WIN/deps" -L dependency="$CARGO_TARGET_DIR/release/deps" \
  -o "$WIN/windows_path_probe.dll"
```

[验证 §41](06-verification.md) 的可选同进程测试还需要原版 `.reference/windows/graphwarrust-2.0.60.dll`、冻结回放和该 DLL 导入的 MinGW 运行库。本机将 `libstdc++-6.dll`、`libgcc_s_seh-1.dll`、`libwinpthread-1.dll` 放在测试可执行文件所在目录，加载时使用程序目录与系统目录。原版和复原版使用各自的分配器。这里的额外运行库是原版的依赖。

- 平台适配（位于 `src/_scaffold/`）：`rng.rs` 在 Windows 下改用 `std::collections::hash_map::RandomState` 获取系统熵（替代 `/dev/urandom`）；`replaydiff.rs` 在 Windows 下将默认回放路径切至 `%APPDATA%\Godot\app_userdata\Graphwar\replays`。

**尚未在真机验证**：Windows 真机加载 DLL、Android 真机/APK 导出（缺 `export_presets.cfg`、Android SDK 与 JDK）、macOS `.dylib` 及 `arm64` 桌面目标。
