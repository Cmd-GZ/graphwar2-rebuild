# Reverse-Engineering Annotations: `src/backtracer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/backtracer.rs`)
- **Current location**: `src/backtracer.rs`
- **Migrated comment lines**: 14 full-line comments (12 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L4`

```rust
//! 原版 `src/backtracer.rs`。入口负责保存日志路径和系统名，再安装进程级 panic 钩子。
//! Linux `0x3a2e4f` 和 Android `ready + 0x30` 在补发旧报告之前安装。
//! 复原端把 Godot 查询留在主线程。钩子可以在工作线程运行，只写本地文件。
//! 原版文件行为与回调次序见 `tools/panic_hook_oracle.py`。
```

## Item & Inline Reverse-Engineering Comments

### `L11` — static CRASH_LOG_PATH: OnceLock<String> = OnceLock::new()

```rust
/// Linux 0x9c0dd0 / 0x9c0df0，Android 0x8b4380 / 0x8b43a0。
```

### `L22–L23` — fn install_panic_log_hook(path: String, os_name: String)
- Scope: `impl Backtracer`

```rust
/// Linux 0x4b8bd0，Android 0x4becec。传入主线程已解析的路径和系统名。
/// 两个 OnceLock 只保留第一次的值。每次仍取出上一个钩子，作为闭包的唯一捕获。
```

### `L29` — `impl Backtracer > fn install_panic_log_hook(path: String, os_name: String)`

```rust
// Linux 0x95e660 的末两槽均为 0x4b8fe0。Android 0x85ad38 指向 0x4bf058。
```

### `L45` — `impl Backtracer > fn install_panic_log_hook(path: String, os_name: String)`

```rust
// 0x4b9155 / 0x4bf2e0。超限、读失败或写失败也必须转交同一个 info。
```

### `L51` — fn panic_log_line(timestamp: &str, thread_name: Option<&str>, info: &str) -> String

```rust
/// Linux 0x1a01b6，Android 0x17a21e。info 已由 PanicHookInfo::fmt 渲染。
```

### `L57` — fn version_line(full_version: &str, os_name: Option<&str>) -> String

```rust
/// Linux 0x1a89d9，Android 0x182d1e。
```

### `L64` — `fn append(mut text: String, line: &str, header: impl FnOnce() -> String) -> Option<String>`

```rust
// 0x4b911e / 0x4bf160 按字节长度跳过版本构造。空白与空文件不同。
```

### `L72` — `fn append(mut text: String, line: &str, header: impl FnOnce() -> String) -> Option<String>`

```rust
// 0x4b92ea / 0x4bf268。只保留能完整落在上限之内的 UTF-8 字符。
```

### `L79` — fn merged_panic_log(existing: &str, version: &str, panic: &str) -> Option<String>

```rust
/// 用显式版本行对照二进制样本。已有内容时不重复插入版本行。
```
