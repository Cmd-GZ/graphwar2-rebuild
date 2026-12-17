# Reverse-Engineering Annotations: `src/graphwar_turn_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_turn_manager.rs`)
- **Current location**: `src/graphwar_turn_manager.rs`
- **Migrated comment lines**: 87 full-line comments (54 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L8`

```rust
//! 回合管理器，Linux 0x463790 / Android 0x49adf8。
//!
//! 0x46f690 清空并重排出场序，但保留原玩家游标。0x463da0 从下一位开始找人，
//! 同时模式按玩家表桶序广播。源数据的布局见 [`GraphwarTurnData`]，
//! 首局与连续开局的机器码夹具见 `tools/turn_manager_oracle.py`。
//!
//! 离线 Match 与旧绘制探针仍支持 i64 ID、指定玩家和超时策略。这些接口与
//! 生产控制器分开，见 `src/_scaffold/turn_probe.rs`。
```

## Item & Inline Reverse-Engineering Comments

### `L27`

```rust
// 保留离线 Match 和历史探针使用的接口。独立策略不参与原版模块的分派。
```

### `L33–L35`

```rust
// ---------------------------------------------------------------------------
// 回合模式（`TurnData[+0x58]`）
// ---------------------------------------------------------------------------
```

### `L37–L51` — enum TurnMode

```rust
/// 是回合制还是同时回合制 —— **`TurnData[+0x58]` 那个字节**（`0x4627e3` / `0x4628fc`）。
///
/// 判别值与名字（`观测`）：
///
/// ```text
/// 0x3cbf70  TurnMode::serialize  : cmp byte [r14],1
///                                  == 1 ⇒ 'SimultaneousTurns'(17 B) @0x1c18e4
///                                  != 1 ⇒ 'SequentialTurns'  (15 B) @0x1c18d5
/// ```
///
/// 两个 getter 用的是 `cmp byte [rsi+0x58], 0` + `je` ⇒ **只区分「0」与「非 0」**，
/// 所以 [`TurnMode::from_byte`] 对任何非 0 都归到 [`TurnMode::SimultaneousTurns`]
/// （照二进制，不替它拒绝未知值）。
///
/// 关卡信息 +0x39 也使用此枚举，见 `graphwar_level_manager` 的重导出。
```

### `L54–L55` — `enum TurnMode`

```rust
/// 顺序回合：一回合只有"当前玩家 + 它当前的那个士兵"在回合内。判别值 `0`
/// （0x5242f0 初值）。
```

### `L58` — `enum TurnMode`

```rust
/// 同时回合：全部登记玩家 + 每人当前的那个士兵。判别值 `1`。
```

### `L63` — fn byte(self) -> u8
- Scope: `impl TurnMode`

```rust
/// 写进 `TurnData[+0x58]` 的那个字节。
```

### `L68` — fn from_byte(b: u8) -> Self
- Scope: `impl TurnMode`

```rust
/// 按二进制的判据读一个字节：**`0` = 顺序，非 `0` = 同时**（`0x4628fc cmp …,0`）。
```

### `L77` — fn from_known_byte(b: u8) -> Option<Self>
- Scope: `impl TurnMode`

```rust
/// 只认 `0` / `1` 的严格版本（给"改模式"的验收入口用；二进制本身不校验）。
```

### `L86` — fn is_sequential(self) -> bool
- Scope: `impl TurnMode`

```rust
/// 顺序回合？（顺序支 = 单玩家 + 单士兵）
```

### `L91–L95` — fn as_str(self) -> &'static str
- Scope: `impl TurnMode`

```rust
/// 协议里用的名字（serde 外部表示的变体名）。
///
/// **逐位**：单态 `0x3cbf70` 没有跳表（2 变体走 `cmp byte,1` + `jne`），两个变体名
/// 都由 `Serialize` 的 `lea r?,[rip+变体名]` + `mov r32,LEN` 取用（LEN 自校验）。
/// 见 `fixtures/struct_audit2.tsv` 的 `TurnMode` 行与 `docs/06-verification.md` (6-109.4)。
```

### `L103` — fn from_str(s: &str) -> Option<Self>
- Scope: `impl TurnMode`

```rust
/// 从协议名解析（= serde 的 `visit_str` 逐名字比较；未知名字 ⇒ `None`）。
```

### `L113–L114` — struct TurnHolder

```rust
/// Linux 0x463f12 的玩家表值。Android 0x3c171c 的 TurnHolder 清理循环
/// 从 ctrl-32 起步，每桶前移 40 字节，按容量 ×4 释放单位向量。
```

### `L124` — `impl TurnHolder > fn select(&mut self, alive: &mut impl FnMut(u32) -> bool) -> Option<u32>`

```rust
// 0x463f40 / 0x464169 在检查前先移一格。全灭走完一周，游标回到原处。
```

### `L136–L137` — struct GraphwarTurnData

```rust
/// 0x5242f0 构造的 Arc<Mutex<GraphwarTurnData>>，ArcInner + 0x18 为数据起点。
/// +0x20/+0x24 分开保留 Option<u32> 两个字，包含无限时的旧值与探针传入的非规范位。
```

### `L150` — fn get_current_turn_players(&self) -> Vec<u32>
- Scope: `impl GraphwarTurnData`

```rust
/// 0x4627c0。顺序模式从出场序表取当前玩家，删除玩家记录不删序表槽。
```

### `L159` — fn get_current_turn_soldiers(&self) -> Vec<u32>
- Scope: `impl GraphwarTurnData`

```rust
/// 0x4628d0。顺序模式查不到玩家时不返回士兵，同时模式按桶序取每人游标处的值。
```

### `L186` — fn rotate(
- Scope: `impl GraphwarTurnData`

```rust
/// 0x463da0 锁内部分。由调用方提供生命查询和发布器，可单独核对扫描序列。
```

### `L194` — `impl GraphwarTurnData > fn rotate(`

```rust
// 0x464203..0x4642ab。跳过已删除玩家与无可用士兵的玩家，最多遍历一圈。
```

### `L206` — `impl GraphwarTurnData > fn rotate(`

```rust
// 0x463fd0..0x46403c 先发 0，0x464309..0x464330 在遍历后集中删除。
```

### `L262` — fn new(
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x463790。两个 vtable 的 +0x20 指向 0x463750 与 0x463770，均捕获 Weak。
```

### `L291` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarTurnManager`

```rust
/// Linux 0x463580。移除玩家表中的一项，出场序表和其他玩家的士兵表不变。
```

### `L299` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x462fe0 唯一的发布点 0x46306a，判别值 47。
```

### `L309` — fn get_turn_mode(&self) -> TurnMode
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x462c10。
```

### `L314` — fn set_turn_mode(&mut self, mode: TurnMode)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x462d20。即使值未改变也发 47。
```

### `L325` — fn set_turn(&mut self, player_id: u32, soldier_id: u32)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x4638f0。收到 TurnInfo 后把玩家和士兵游标指到公告位置。
```

### `L337` — fn get_current_turn_players(&self) -> Vec<u32>
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x463340。
```

### `L342` — fn get_current_turn_soldiers(&self) -> Vec<u32>
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x463460。
```

### `L347` — fn is_on_turn(&self, entity_id: u32) -> bool
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x462b50。先查士兵，未命中再查玩家。
```

### `L353` — fn set_end_of_turn_tick(&mut self, timer_on: u32, tick: u32)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x463170。此入口发送的模式只可能为 Timer1m 或 TimerInf。
```

### `L371–L372` — fn get_end_of_turn_tick(&self) -> Option<u32>
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x462ec0 原样返回两个字。普通 Option 输入仅有 0 和 1。
/// 0x3dcd35 仅测最低位，0x4709d7 在服务端检查整个 eax 等于 1。
```

### `L393–L394` — fn initialize_players_turns(&mut self)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x46f9c9..0x46ff0d。先收集玩家表的键并洗牌，再锁定回合数据。
/// 两次取键共用 0x3bea40，Mac 的 Map<Keys<u32, u32>, _> 给出两个闭包的父方法。
```

### `L400` — fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32)
- Scope: `impl GraphwarTurnManager`

```rust
/// 允许对拍器逐字重放原版洗牌和旋转，检查取随机数时的锁与借用。
```

### `L406` — `impl GraphwarTurnManager > fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32)`

```rust
// 0x46fa7e → 0x483290。高半乘积取下标，低半超过 zone 时消耗新词。
```

### `L419` — `impl GraphwarTurnManager > fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32)`

```rust
// 0x46faf0 清空向量长度，保留原玩家游标。两次位置查找均取首个命中的玩家。
```

### `L434` — `impl GraphwarTurnManager > fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32)`

```rust
// 仅保护异常输入。真机样本中每名玩家都有队伍。
```

### `L440` — `impl GraphwarTurnManager > fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32)`

```rust
// 0x46fda3 → 0x47f700。即使只剩一人也取两个词，拼成一个标准 f64。
```

### `L447–L448` — fn initialize_soldiers_turns(&mut self)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x46ff12..0x47025d。再读一次玩家表，逐人查询士兵。只替换本次读到的键，
/// 未读到的旧 TurnHolder 由实体移除事件处理。查询时不占用回合数据锁。
```

### `L462` — fn next_turn(&self)
- Scope: `impl GraphwarTurnManager`

```rust
/// 0x463da0。0x463dbb 查生命表，在锁内选人并广播，释放后才从模块容器取时钟和模式。
```

### `L495` — fn start_timer(&mut self, now: u32, mode: TimeMode) -> Option<u32>
- Scope: `impl GraphwarTurnData`

```rust
/// 0x1c17a8 的六项跳表。0x4645f1 在无限时只清第一字，发出的 tick 取零。
```

### `L526` — `mod event_flow_tests`

```rust
// -- T119：`set_end_of_turn_tick`（`0x463170`）--------------------------------
```

### `L528–L532` — fn set_end_of_turn_tick_keeps_the_tick_when_timed()
- Scope: `mod event_flow_tests`

```rust
/// 有截止 tick 时：`end_of_turn_tick` = 第 2 个实参，`time_mode` 判别值 = **1**。
///
/// 真值来源三条指令：`0x4631be mov [r14+0x38],esi` / `0x4631c2 mov [r14+0x3c],edx`
/// （两个 Store 的先后与落位）+ `0x4631e0 not sil` → `0x4631e3 and sil,1` →
/// `0x4631e7 shl sil,2` → `0x4631eb inc sil`（`sil = 1` 当且仅当 arg1 是奇数）。
```

### `L536` — inline: `tm.set_end_of_turn_tick(1, 3685);`

```rust
// Timer1m 档 + 真实报文里的那个 tick
```

### `L546–L551` — fn set_end_of_turn_tick_zeroes_the_tick_when_untimed()
- Scope: `mod event_flow_tests`

```rust
/// 无时限（第 1 个实参 = 0）时：`end_of_turn_tick` 记 **0**、`time_mode` 判别值 = **5**。
///
/// 真值来源：`0x4631fe cmp byte ptr [r14+0x38],0` + `0x463203 je 0x463209` ——
/// 第一格为 0 时**跳过** `0x463205 mov eax,dword ptr [r14+0x3c]`，于是 payload 的 u32
/// 保持 0。这与线上真报文 `EndOfTurnInfo{end_of_turn_tick:0, time_mode:"TimerInf"}`
/// 的样本一致（`src/_scaffold/protocol.rs` 的 `emit_end_of_turn` 用例）。
```

### `L567–L568` — fn set_end_of_turn_tick_uses_the_low_bit_for_the_mode_but_byte_zero_for_the_tick()
- Scope: `mod event_flow_tests`

```rust
/// 非标准输入 2 在 0x4631fe 的低字节检查中保留 tick，
/// 在 0x4631e0 的最低位检查中产生 TimerInf。3 也保留 tick，产生 Timer1m。
```
