# Reverse-Engineering Annotations: `src/graphwar_life_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_life_manager.rs`)
- **Current location**: `src/graphwar_life_manager.rs`
- **Migrated comment lines**: 112 full-line comments (52 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L15`

```rust
//! 生命状态、实际死亡记录与独立的待执行死亡队列。
//!
//! Windows 原版静态证据见 fixtures/windows_execution_timing_truth.json 的
//! life_manager_appendix（RVA，image base 0x180000000）：
//! * 72B manager +0x10 持 Arc<Mutex<96B LifeData>>；Data +0/+0x30 是
//!   alive: id→bool 与 actual_death_tick: id→u32 两张 48B HashMap。
//! * manager +0x18 另有 pending_deaths: tick→Vec<id>，不在共享 Data 两表内。
//! * set_queued_death 0x11b2e0/0x11b447 只追加 pending bucket 并广播 28；
//!   handle_tick_event 0x11b554/0x11b575 按 TickEvent 的精确键移除 bucket，
//!   0x11b5ad 逐 ID 调 set_alive(false, mode=1, actual_tick)，广播 LifeInfo。
//! * set_alive 0x11c098 的 mode1 写 alive 和实际死亡记录；mode!=1 在
//!   0x11c0de 删除旧实际死亡记录。排队通知本身不改变生死。
//!
//! Linux `0x454790` 构造 72 B 管理器，`0x454420` 还会从每个待执行列表
//! 稳定移除同一 ID，保留空桶。原版事件泵与锁的复算见 `tools/life_team_oracle.py`。
```

## Item & Inline Reverse-Engineering Comments

### `L28` — const SUBSCRIPTIONS: [&str; 3] = ["new_connection_event", "entity_removed_event", "tick_ev...

```rust
/// Linux `0x4547f9 / 0x45484e / 0x45489f` 依次登记三个不同的回调。
```

### `L31` — const NEW_CONNECTION_EVENT_TAG: u16 = Event::NewConnection.wire_tag()

```rust
/// `new_connection_event` 的判别值（5）。
```

### `L33` — const ENTITY_REMOVED_EVENT_TAG: u16 = Event::EntityRemoved.wire_tag()

```rust
/// `entity_removed_event` 的判别值（14，闭包里不符就 `panic!()`）。
```

### `L35` — const TICK_EVENT_TAG: u16 = Event::TickEvent.wire_tag()

```rust
/// `tick_event` 的判别值（0）。
```

### `L37` — const LIFE_INFO_TAG: u16 = Event::LifeInfo.wire_tag()

```rust
/// 发出去的 `LifeInfo` 判别值（27）。
```

### `L39` — const LIFE_QUEUED_DEATH_TAG: u16 = Event::LifeQueuedDeath.wire_tag()

```rust
/// 发出去的 `LifeQueuedDeath` 判别值（28）。
```

### `L42–L43` — struct GraphwarLifeData

```rust
/// Linux `0x51eb90` 内依次克隆这两张表（`0x4838a0` / `0x484090`）。
/// 只有第一张表参与本次弹道的目标筛选（`0x3c4024`）。
```

### `L47` — `struct GraphwarLifeData`

```rust
/// Data +0：存活状态，不因收到排队通知而改变。
```

### `L49` — `struct GraphwarLifeData`

```rust
/// Data +0x30：已发生的死亡 tick，mode1 写入、mode!=1 清除。
```

### `L53` — struct GraphwarLifeManager

```rust
/// Linux `0x454790`。工作线程只克隆 `data` 句柄，精确 tick 桶留在事件线程。
```

### `L74` — fn new() -> Self
- Scope: `impl GraphwarLifeData`

```rust
/// Windows 0x18011ab60。两张表分别取得 RandomState，见 tools/value_tables_oracle.py。
```

### `L79–L80` — fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>)
- Scope: `impl GraphwarLifeData`

```rust
/// 无报文写入的共用步骤。Some(actual_tick) 对应 mode1，None
/// 对应 mode!=1。它不排队；None 必须删旧死亡记录（Windows RVA 0x11c0de）。
```

### `L90` — fn get_alive(&self, soldier_id: u32) -> Option<bool>
- Scope: `impl GraphwarLifeData`

```rust
/// Windows 0x18011ac30。第一张表，缺键时返回 None。
```

### `L95` — fn get_death_tick(&self, soldier_id: u32) -> Option<u32>
- Scope: `impl GraphwarLifeData`

```rust
/// Windows 0x18011aa40。独立查询第二张表。
```

### `L100` — fn get_all_entities(&self) -> std::collections::hash_map::Keys<'_, u32, bool>
- Scope: `impl GraphwarLifeData`

```rust
/// Windows 0x18011ab20 返回 40 B 迭代器。Mac 符号指明 Keys<u32, bool>。
```

### `L107–L108` — fn new(
- Scope: `impl GraphwarLifeManager`

```rust
/// 0x454790。虚表 0x9566d0 / 0x9566f8 / 0x956720 的 +32 槽
/// 分别落到 0x454750 / 0x454770 / 0x454730，后两条共享 call_1。
```

### `L147` — fn take_death_record(&mut self, soldier_id: u32) -> Option<u32>
- Scope: `impl GraphwarLifeManager`

```rust
/// 接线层取证口：取走实际死亡记录，不读取或修改 pending 队列。
```

### `L156` — fn take_queued_death(&mut self, soldier_id: u32) -> Option<u32>
- Scope: `impl GraphwarLifeManager`

```rust
/// 旧测试取证口的兼容别名，历史名字错误；只取实际记录，绝不查询 pending。
```

### `L161` — fn lens(&self) -> (usize, usize)
- Scope: `impl GraphwarLifeManager`

```rust
/// 原版共享 Data 两表的规模；独立的 manager pending 表不计入。
```

### `L167` — fn pending_count(&self) -> usize
- Scope: `impl GraphwarLifeManager`

```rust
/// 待执行实体总数，保留同 tick 重复追加项的计数，不是 bucket 数。
```

### `L172–L173` — fn has_pending_entity(&self, entity_id: u32) -> bool
- Scope: `impl GraphwarLifeManager`

```rust
/// Client LifeInfo guard (Windows RVA 0x19c182..0x19c221): scan every
/// pending tick's ID vector, including duplicate or already-past buckets.
```

### `L180` — fn is_death_queued(&self, entity_id: u32) -> bool
- Scope: `impl GraphwarLifeManager`

```rust
/// 对应原版 `GraphwarLifeManager::is_death_queued` 符号名别名。
```

### `L185–L186` — fn set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>)
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x454b40`。mode=1 对应 Some(actual_tick)，其余清除旧记录。
/// 写两张表用同一个锁，`0x454c52` 构造 LifeInfo 时已经释放。
```

### `L194–L195` — fn set_queued_death(&mut self, soldier_id: u32, death_tick: u32)
- Scope: `impl GraphwarLifeManager`

```rust
/// 只追加 pending[death_tick] 并发 LifeQueuedDeath；不提前写 alive 或实际记录。
/// Windows RVA 0x11b2ed 按 tick 取桶，0x11b447 向 Vec 追加实体 ID。
```

### `L209–L211` — fn handle_tick(&mut self, tick: u32) -> Vec<u32>
- Scope: `impl GraphwarLifeManager`

```rust
/// Windows RVA 0x11b575：只移除本 TickEvent 的精确 bucket。
/// 0x11b5ad 逐 ID 执行 set_alive(false, mode1, tick) 并广播 LifeInfo；
/// 保留追加顺序和重复项。调用方漏过某 tick 时必须补发该 TickEvent，不能扫 <=。
```

### `L220` — fn get_alive(&self, soldier_id: u32) -> Option<bool>
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x454950`。实测 1、0、2 分别表示 Some(true)、Some(false)、None。
```

### `L225` — fn get_death_tick(&self, soldier_id: u32) -> Option<u32>
- Scope: `impl GraphwarLifeManager`

```rust
/// 查询已发生的死亡记录（Data +0x30），不查询未来 pending 队列。
```

### `L230` — fn get_all_entities(&self) -> Vec<u32>
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x453c60` 的收集器与 Mac 的 Map<Keys<…>, closure#0> 对应。
```

### `L235` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x454420`。0x4544fe 解锁后遍历所有桶，空桶等对应 Tick 再回收。
```

### `L250` — fn handle_tick_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x454020` 只取本次 tick 的桶，按原追加顺序逐条提交。
```

### `L258` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarLifeManager`

```rust
/// Linux `0x454120` 在持锁期间只重发当前状态，不重发等待中的死亡。
```

### `L271` — fn take_outbox(&mut self) -> Vec<Event>
- Scope: `impl GraphwarLifeManager`

```rust
/// 仅供未挂接事件泵的独立对局与探针，不能抽空其他模块共用的队列。
```

### `L282–L289`

```rust
// ---------------------------------------------------------------------------
// 状态字节（`docs/98` §1.3 的观测落成代码）
// ---------------------------------------------------------------------------
//
// `0x454950`（`graphwar_life_manager.rs`）查询 HashMap<u32, bool>，桶距 8 B，
// 返回**值里的那个 byte**；**查不到时返回 2**（反编译里 `uVar15 = CONCAT71(...,2)`）。
// 调用方 `0x463da0` 只看最低位：`test $0x1,%al`（`0x463fbb`）。
// ⇒ `1`（活）能开火；`0`（死）与 `2`（查不到 / 未上场）都不能。
```

### `L291` — const MISSING_STATE: u8 = 2

```rust
/// `life_manager` 查不到该士兵时返回的状态字节（`docs/98` §1.3）。
```

### `L294–L296` — fn is_alive_byte(state: u8) -> bool

```rust
/// "能开火吗"：只有最低位为 1 才算活（`0x454950` 的返回值 → `0x463fbb` 的 `& 1`）。
///
/// 任意奇数都算活——这是二进制里 `test $0x1` 的实际语义，不是"只有 1"。
```

### `L301–L307` — fn is_drawable_alive_byte(state: u8) -> bool

```rust
/// `EntityDrawer::draw` 的门 1 判据（x86 `0x4b32e2` 的 `test %r14b,%r14b` / `je` 跳过）：
/// **只有 0（死）不画**。查不到（[`MISSING_STATE`] = 2）在这一处**算可画**。
///
/// ⚠️ 与 [`is_alive_byte`] **不是同一条判据**，别混用：
/// `0x463fbb`（`turn_manager` 的轮转）是 `test $0x1`（2 不算活）；
/// `0x4b32e2`（`EntityDrawer::draw` 的存活门）判的是**整个字节非零**（2 算可画）。
/// 证据：`0x4b3199 call 0x454950` → `0x4b319e mov r14d,eax` → `0x4b32e2 test r14b,r14b`。
```

### `L316–L330` — fn life_table_round_trip()
- Scope: `mod tests`

```rust
/// 两张表的往返 —— 期望值换成**真实抓包**里的实体与 tick。
///
/// ## 真值来源（观测，真实抓包）
///
/// `fixtures/protocol_death.jsonl`（sha256
/// **`dad9fabb35f34d8fb41e8639c2fd7f77c8a1fcb9b044a7afba337bcd8981152a`**）原文：
/// ```text
/// {"LifeQueuedDeath":{"entity_id":231,"tick":238}}
/// {"LifeQueuedDeath":{"entity_id":230,"tick":953}}
/// {"EffectInfo":{"effect_id":236,…,"effect_type":"DeathEffect","start_tick":238}}
/// {"LifeInfo":{"entity_id":231,"alive":false}}
/// ```
/// 这些 wire 原文钉住实体 ID、tick 和死亡特效的对应；它们没有提交前时钟，
/// 不证明排队即死亡或 pending 的表结构。以下 raw set 测的是实际提交后的 Data 两表；
/// 三表布局与精确提交来自 Windows appendix 的独立静态证据。
```

### `L335` — `mod tests > fn life_table_round_trip()`

```rust
// raw mode0 活体写入，不涉及未来队列。
```

### `L339` — `mod tests > fn life_table_round_trip()`

```rust
// 按真实 wire 的 ID/tick 写入实际死亡记录，raw set 不负责发送事件。
```

### `L356` — fn only_the_low_bit_means_alive()
- Scope: `mod tests`

```rust
/// `docs/98` §1.3：`& 1` 为真才算活，查不到（2）与死（0）同属"不可开火"。
```

### `L368–L370` — fn draw_gate_only_excludes_zero()
- Scope: `mod tests`

```rust
/// `EntityDrawer::draw` 的门**不是** `& 1`：`0x4b32e2 test r14b,r14b` 只排除 0。
///
/// 两条判据在"查不到（2）"这一格上分道扬镳：轮转不认它，draw 的门认它。
```

### `L391–L392` — fn subscriptions_and_tags_are_the_binary_ones()
- Scope: `mod wiring_tests`

```rust
/// 订阅名与判别值的自校：名字表就是 `new` 里那三条 `subscribe` 的原文，
/// 判别值必须与 `events.rs` 的 `wire_tag()` 同一个数（27 / 28 / 14 / 0 / 5）。
```

### `L413` — fn set_alive_then_get_alive_round_trips()
- Scope: `mod wiring_tests`

```rust
/// 一次最小交互：`set_alive` → `get_alive` 读回来；事件同时进发件箱。
```

### `L430` — `mod wiring_tests > fn set_alive_then_get_alive_round_trips()`

```rust
// 死：0 而不是"查不到"
```

### `L440–L447` — fn queued_death_is_committed_only_at_its_exact_tick()
- Scope: `mod wiring_tests`

```rust
/// ID/tick 保留旧真实 wire 样本；排队前后生死和实际记录以 Windows
/// RVA 0x11b447/0x11b575/0x11b5ad 的 queue-only / exact commit 语义重排。
/// ## 真值来源（观测，真实抓包与独立静态指令）
///
/// 实体与 tick 都换成 `fixtures/protocol_death.jsonl`（sha256 `dad9fabb…`）的原文：
/// 231 排在 **tick 238**、230 排在 **tick 953**；同一 tick 上真机还发了
/// `DeathEffect{start_tick:238}` / `DeathEffect{start_tick:953}`。
/// 改前这里是自造的实体 3 / tick 165。
```

### `L461` — `mod wiring_tests > fn queued_death_is_committed_only_at_its_exact_tick()`

```rust
// exact tick 提交之后才有原数值 Dead=0 和实际记录 238。
```

### `L473` — `mod wiring_tests > fn queued_death_is_committed_only_at_its_exact_tick()`

```rust
// mode0 恢复清除历史；不是 tick 提交后擅自删实际死亡记录。
```

### `L477` — `mod wiring_tests > fn queued_death_is_committed_only_at_its_exact_tick()`

```rust
// 第二条原样本 230@953，实体与 tick 完全不变。
```

### `L490` — fn wrong_tags_are_rejected()
- Scope: `mod wiring_tests`

```rust
/// 带参回调断言事件类型。新连接走 call_0，不读取载荷。
```

### `L507` — fn send_all_info_events_broadcasts_one_per_entity()
- Scope: `mod wiring_tests`

```rust
/// 重连时每个实体一条 `LifeInfo`。
```
