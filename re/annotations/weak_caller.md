# Reverse-Engineering Annotations: `src/weak_caller.rs`

- **Baseline source**: `master @ 670cee9f` (`src/weak_caller.rs`)
- **Current location**: `src/weak_caller.rs`
- **Migrated comment lines**: 6 full-line comments (5 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Item & Inline Reverse-Engineering Comments

### `L7–L8` — fn call_0<T>(weak: Weak<RefCell<T>>, f: fn(&mut T))
- Scope: `impl WeakCaller`

```rust
// 0x3d2610 0x3d26f0 0x3d27d0 0x3d28b0 0x3d2990 0x3d2a70 0x3d2b50 0x3d2c30
// 0x3d2d10 0x3d2df0 0x3d2ed0 0x3d2fb0 0x3d3090 0x3d3170 0x3d3250 0x3d3330
```

### `L19–L22` — `impl WeakCaller > fn call<T, A>(weak: Weak<RefCell<T>>, f: fn(&mut T, A), arg: A)`

```rust
// Linux 实例及其注册者见 fixtures/weak_specializations.tsv。
// 0x3d10e0 0x3d11d0 0x3d12c0 0x3d13b0 0x3d1490 0x3d1580 0x3d1670 0x3d1760
// 0x3d1850 0x3d1940 0x3d1a30 0x3d1b20 0x3d1c10 0x3d1d00 0x3d1df0 0x3d1ee0
// 0x3d1fd0 0x3d20c0 0x3d21b0 0x3d22a0 0x3d2340 0x3d2430 0x3d2520
```
