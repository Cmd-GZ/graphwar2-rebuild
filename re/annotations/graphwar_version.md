# Reverse-Engineering Annotations: `src/graphwar_version.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_version.rs`)
- **Current location**: `src/graphwar_version.rs`
- **Migrated comment lines**: 5 full-line comments (4 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L4`

```rust
//! 原版 `src/graphwar_version.rs` 的自由函数。
//! Android 0x3913e4 与 Linux 0x44e6f0 均返回容量 8、长度 6 的 String。
//! Linux 0x4b91d2 经 0x9bb910 调用。主界面 0x3a4723..0x3a47f9 内联了
//! 相同的构造过程。两处结果与四版 Mac 具名入口见 tools/panic_hook_oracle.py。
```

## Item & Inline Reverse-Engineering Comments

### `L8` — fn graphwar_version_get_full_version() -> String

```rust
/// 三次写入分别为 "2.0"、'.' 和 "60"。原版具体的拼接语法未知。
```
