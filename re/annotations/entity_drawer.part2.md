# [entity_drawer](entity_drawer.md) · Part 2

### `L2988` — inline: `BoardVec2::new(100.0, 18.0),`

```rust
// 最小尺寸
```

### `L2998–L3001` — fn ring_projection_reuses_the_sprite_projection()
- Scope: `mod node_class > mod tests`

```rust
/// 准备圈的投影就是 sprite 那条投影（本文件**没有第二份**棋盘→像素算式）。
///
/// 控件 `500×300`、不翻面、棋盘 `(5, 5)` ⇒ `k = 10` ⇒ `(250 + 50, 150 − 50) = (300, 100)`，
/// 与 [`sprite_transform_matches_the_hand_computed_expectation`] 那两个数**必须一样**。
```

### `L3011–L3015` — fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values()
- Scope: `mod node_class > mod tests`

```rust
/// 一具准备态士兵发 **6** 条图元：先 3 段弧（`Arc`）、再 3 个箭头（`Polygon`），
/// 且弧的实参就是 `docs/140` §2 的那几条立即数（10 折点 / 0.3 宽 / 关 AA / `∓H`）。
///
/// 这条测试钉的是"脚手架**没有**偷偷改算术"：它把
/// [`entity_drawer::entity_primitives`] 原样跑一遍，逐条对形参。
```

### `L3028` — inline: `let h = entity_drawer::HALF_ANGLE_MIN_RAD;`

```rust
// base 查不到 ⇒ 恒 π/6
```

### `L3038` — `mod node_class > mod tests > fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values()`

```rust
// 尖端在 `r` 上、底边两点在 `r + 0.5` 上
```

### `L3057` — inline: `assert_eq!(*point_count, entity_drawer::ARC_POINT_COUNT);`

```rust
// 10
```

### `L3058` — inline: `assert_eq!(*width, entity_drawer::ARC_WIDTH as f64);`

```rust
// 0.3f32 加宽
```

### `L3059` — inline: `assert!(!*antialiased);`

```rust
// 关 AA
```

### `L3060` — inline: `assert_eq!(*r, radius);`

```rust
// f32(pos_radius) × 1.5f32
```

### `L3062` — inline: `assert_eq!(*start_angle, a - h);`

```rust
// subsd @0x4b3620
```

### `L3063` — inline: `assert_eq!(*end_angle, a + h);`

```rust
// addsd @0x4b362c
```

### `L3069` — fn closed_ring_caps_at_the_documented_half_angle()
- Scope: `mod node_class > mod tests`

```rust
/// 闭合态封顶：`V` 再大，`H` 也只到 `1.0733774899765125`（≈61.5°，单段 123°）。
```

### `L3076` — `mod node_class > mod tests > fn closed_ring_caps_at_the_documented_half_angle()`

```rust
// 张开：`V == base` ⇒ H 就是 π/6（单段 60°）
```

### `L3083–L3086` — fn kernel_events_are_the_six_ready_names()
- Scope: `mod node_class > mod tests`

```rust
/// 通道订阅的那 6 条事件 = `ready` 里那 6 个名字（`0x1c2a95..`），判别值逐条对上。
///
/// 这条把**名字**（`.rodata` 原文，`entity_drawer::READY_EVENTS`）与**判别值**
/// （`0x3d38f0` 解出来的 `src/events.rs`）钉在一起——两边任何一边改了这里就红。
```

### `L3101` — `mod node_class > mod tests > fn kernel_events_are_the_six_ready_names()`

```rust
// 反例：`TurnInfo`(43) 不在那 6 条里（原版 `ready` 里也没有它）
```

### `L3105–L3110` — `mod node_class > mod tests`

```rust
// -----------------------------------------------------------------------
// T102：四个 `get_entity_*` 落码时钉住的**反汇编事实**
// -----------------------------------------------------------------------
//
// 期望值**全部来自 `addr_probe.py dis` 的指令**（`docs/06-verification.md` (6-148.4) 附了逐条指令），
// 不是来自我方实现的输出（`AGENTS.md` §0.5）。
```

### `L3112–L3115` — fn getter_name_map_offsets_step_by_hashmap_size()
- Scope: `mod node_class > mod tests`

```rust
/// 三个 sprite getter 的表偏移：**步长恰 0x30**、`cmp` 立即数恰 = 块起点 + 0x18。
///
/// 这两条一起才说明"三个函数是同一段源码的三份实例、只差读哪张表"：
/// 若某个函数读的是**另一类**字段（例如 8 B 的 `Gd` 槽），步长就不会是 0x30。
```

### `L3119` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 层序与原版调用序一致（skin → face → hat，`docs/16` §21.5）
```

### `L3128` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// `HashMap<u32, String>` = 48 B ⇒ 三张表相邻
```

### `L3131` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 指令里的 `cmp qword ptr [rsi+imm],0`：imm 恒 = 块起点 + 0x18
```

### `L3135` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 实测值（逐位，`addr_probe.py dis 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70`）
```

### `L3141–L3143` — fn name_label_map_is_the_fourth_hashmap()
- Scope: `mod node_class > mod tests`

```rust
/// 第 4 张表（名字标签）的块起点 = 帽子那张 + 0x30；`cmp` 立即数 = 起点 + 0x18。
///
/// 逐位：`addr_probe.py dis 0x4ba4a0` 里出现 `[rsi+0xd8]` 与 `[rsi+0xf0]` 两个立即数。
```

### `L3157–L3160` — fn getter_creation_path_is_three_engine_calls()
- Scope: `mod node_class > mod tests`

```rust
/// 建节点的三个引擎调用 + 实参常量：`set_texture_filter(4)` → `set_flip_v(true)` → `add_child`。
///
/// 槽→thunk→(类名,方法名) 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验）；
/// 实参 `4` / `true` 是 arm64 `0x4bfe10` / `0x4bfe30` 的立即数（**观测**）。
```

### `L3166` — `mod node_class > mod tests > fn getter_creation_path_is_three_engine_calls()`

```rust
// 槽号是 `.got` 里的偏移（逐位）
```

### `L3168` — `mod node_class > mod tests > fn getter_creation_path_is_three_engine_calls()`

```rust
// 实参常量的真值（同一份 `.rodata`/立即数）
```

### `L3173–L3175` — fn sprite_index_mirrors_child_node_order()
- Scope: `mod node_class > mod tests`

```rust
/// 层 → 下标映射与 `ENTITY_CHILD_NODES` 的声明序一致；名字标签不是 sprite。
///
/// 每个 getter 的下标和原版四张表的顺序一致。
```

### `L3188` — `mod node_class > mod tests > fn sprite_index_mirrors_child_node_order()`

```rust
// `texture_method` 与 `sprite_index` 必须同进同退（三层都有贴图方法、标签都没有）
```
