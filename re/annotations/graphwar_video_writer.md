# Reverse-Engineering Annotations: `src/graphwar_video_writer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_video_writer.rs`)
- **Current location**: `src/graphwar_video_writer.rs`
- **Migrated comment lines**: 20 full-line comments (13 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L10`

```rust
//! 回放导出。Linux 2.0.60 的三个入口在 Android 上也有同名函数。
//!
//! | 方法 | Linux x86_64 | Android arm64 | 原始行号 |
//! |---|---|---|---|
//! | `new` | `0x4f0bb0` | `0x449964` | 61 |
//! | `add_frame` | `0x4f0e20` | `0x449b74` | 125 |
//! | `write_video` | `0x4f0610` | `0x4494e4` | 154 |
//!
//! 〔观测〕编码器、色彩转换、时间戳和 MP4 的调用链见 `tools/video_writer_oracle.py`。
//! 〔逐位〕原版 Linux 与本机输出的比较限于合成像素样本。Godot 文件系统交给调用方。
```

## Item & Inline Reverse-Engineering Comments

### `L54–L55` — `struct GraphwarVideoWriter`

```rust
// 〔观测〕Linux 0x3b7860 先关闭编码器，再释放 Annex-B 与 YUV。
// Rust 按字段声明顺序析构。原版三个字段的物理偏移依次为 +0x40、+0、+0x18。
```

### `L69` — fn new(width: i32, height: i32, summary: bool) -> Result<Self, FrameError>
- Scope: `impl GraphwarVideoWriter`

```rust
/// `0x4f0bb0`。第三个参数来自普通片段和摘要两个按键分支。
```

### `L74` — `impl GraphwarVideoWriter > fn new(width: i32, height: i32, summary: bool) -> Result<Self, FrameError>`

```rust
// 对视口以外的错误尺寸提前返回，避免取偶溢出或将负数转换为 usize。
```

### `L110` — fn padded<'a>(
- Scope: `impl GraphwarVideoWriter`

```rust
/// `0x4f10a3..0x4f12e7`。奇数宽度每行右侧补一个全零像素，奇数高度底部补一行。
```

### `L134` — fn add_frame(
- Scope: `impl GraphwarVideoWriter`

```rust
/// `0x4f0e20`。遇到编码失败该次不写入，也不推进时间戳。摘要仍尝试后面的次数。
```

### `L154` — `impl GraphwarVideoWriter > fn add_frame(`

```rust
// `0x4f0f76` 分派。30 次 encode_at 与封装器的 60 fps 是两套独立参数。
```

### `L164–L165` — fn write_video(
- Scope: `impl GraphwarVideoWriter`

```rust
/// `0x4f0610`。全部封装完成后才打开文件，交给 Godot 一次写入。
/// 空码流也会走到 `MP4E_close` 和 `FileAccess::open`。
```

### `L173` — `impl GraphwarVideoWriter > fn write_video(`

```rust
// init_video 把 muxer 的地址交给回调。到 close 前保持原位。
```
