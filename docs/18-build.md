# 18 · 构建、GDExtension 集成与跨平台编译

本篇说明如何离线构建 `gw2_rebuild` 动态库（默认零依赖与 `--features gdext-bindings` 官方绑定两种模式）、如何与 Godot 4.7 集成和运行客户端自检，以及 Windows / Android 跨平台编译方法。

---

## 1. GDExtension 入口与两种绑定模式

原版 `libgraphwarrust.so` 仅导出一个业务符号 `gdext_rust_init`（godot-rust ABI 入口）。本仓库在 `Cargo.toml` 中同时产出 `cdylib` 与 `rlib`，提供两种互斥的绑定模式：

| 构建模式 | 命令 | 特点与用途 |
|---|---|---|
| 默认（手写 FFI，零依赖） | `cargo build --release --offline` | `src/_scaffold/gdext.rs` 实现 `gdext_rust_init`（`classdb_register_extension_class4` + `GDExtensionClassCreationInfo4`）与 13 个 `gw2_*` C ABI 符号；产物约 400–800 KB；`cargo tree` 零外部依赖 |
| 官方 gdext 绑定 | `cargo build --release --offline --features gdext-bindings` | `src/_scaffold/gdext_mod.rs` 使用 `godot` crate 0.5.x（与原版同源），支持 `impl IControl::draw` 等虚方法重写；产物约 5.2 MB |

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

### `selftest` 四个前置条件

运行 `client/run.sh selftest` 时，必须满足以下 4 项（验收判据为 `missing=0` 且 `silent=0`）：
1. **已构建 `serve_match` 示例**：`cargo build --offline --example serve_match`；
2. **不要预设外部 `XDG_*` 环境变量**（`run.sh` 会自动将 `XDG_*` 指向仓库内 `.agent-work/client/`）；
3. **提供可写 `HOME` 并放入 2 份冻结回放**（供 `replay_player` / `replay_ode` 用例只读）；
4. **保持客户端自身 `user://replays/` 目录为空**（避免“空回放列表”断言失败）。

```bash
cargo build --offline --example serve_match
H=$PWD/.agent-work/fakehome
mkdir -p "$H/.local/share/godot/app_userdata/Graphwar/replays"
cp .reference/replays/gw2-replays-snapshot/replays/{1793897298,1783255495} \
   "$H/.local/share/godot/app_userdata/Graphwar/replays/"
env -u XDG_DATA_HOME -u XDG_CACHE_HOME -u XDG_CONFIG_HOME HOME="$H" bash client/run.sh selftest
```

---

## 4. 跨平台编译（Windows x86_64 / Android arm64）

`src/` 中不含 `std::os::unix` 平台专用调用，可直接在 Linux 主机上交叉编译 Windows DLL 与 Android `.so`〔观测〕：

| 目标三元组 | 所需工具链 | 产物路径 | `.gdextension` 映射 |
|---|---|---|---|
| `x86_64-pc-windows-gnu` | 便携 `llvm-mingw`（UCRT；需在库目录软链 `libunwind.a → libgcc_eh.a`、`libclang_rt.builtins → libgcc.a`） | `target/x86_64-pc-windows-gnu/release/gw2_rebuild.dll` | `res://gw2_rebuild.dll` |
| `aarch64-linux-android` | 便携 Android NDK r27c（`aarch64-linux-android21-clang`） | `target/aarch64-linux-android/release/libgw2_rebuild.so` | `res://android/arm64-v8a/libgw2_rebuild.so` |

编译示例：

```bash
LMW=$PWD/.reference/toolkits/llvm-mingw-20240917-ucrt-ubuntu-20.04-x86_64/bin
NDK=$PWD/.reference/toolkits/android-ndk-r27c/toolchains/llvm/prebuilt/linux-x86_64/bin

PATH="$LMW:$PATH" cargo build --release --offline --target x86_64-pc-windows-gnu
CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$NDK/aarch64-linux-android21-clang" \
  cargo build --release --offline --target aarch64-linux-android
```

**已验证项**：
- 产物导出表一致：Windows `gw2_rebuild.dll`（2.79 MB，仅依赖系统 UCRT/Win32 DLL，无额外 mingw 运行库）与 Android `libgw2_rebuild.so`（827 KB，仅依赖 bionic `libc/libm/libdl`）均导出同名 14 符号（`gdext_rust_init` + 13 个 `gw2_*`）〔观测〕。
- Windows DLL 在 Wine 11.21 下经 PE 版 `gdext_probe` 验证 `LoadLibrary` / `GetProcAddress` / 回调计数 `1/1/1` 通过〔观测（Wine）〕。
- 平台适配（位于 `src/_scaffold/`）：`rng.rs` 在 Windows 下改用 `std::collections::hash_map::RandomState` 获取系统熵（替代 `/dev/urandom`）；`replaydiff.rs` 在 Windows 下将默认回放路径切至 `%APPDATA%\Godot\app_userdata\Graphwar\replays`。

**尚未在真机验证**：Windows 真机加载 DLL、Android 真机/APK 导出（缺 `export_presets.cfg`、Android SDK 与 JDK）、macOS `.dylib` 及 `arm64` 桌面目标。
