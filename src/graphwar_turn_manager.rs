//! 回合推进：**射手轮转**（谁开火）、**队伍决定 `flip`**（朝哪边开火）、
//! 以及"回合超时 = 跳过该玩家"的分支。
//!
//! 证据分级沿用仓库约定：**逐位验证**（`cargo test` 覆盖）/ **观测**（能指到地址或字节）/
//! **推断**（写明未证实）/ **未知**。地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 射手由 `turn_manager` 轮转决定，AI **不选**射手（`docs/98`）
//!
//! 每个玩家一张 `Vec<soldier_id>` + 一个游标 `index`（`0x28` 步长的 HashMap entry）：
//!
//! ```text
//! index   = (index + 1) % len       ① 先自增再取（旧值不用）
//! soldier = vec[index]              ②
//! if life_state(soldier) & 1 { 发 TurnInfo{player, soldier}; 该玩家结束 }   ③④
//! 否则继续转，最多 len 次
//! 一个活的都没有 → 发 TurnInfo{player, 0}                                    ⑤
//! ```
//!
//! 本实现的地址级依据（用 objdump 逐条读的，不是抄文档）：
//!
//! | 行为 | 指令 | vaddr | 等级 |
//! |---|---|---|---|
//! | entry 步长 `0x28`、`len = entry-0x10` | `mov -0x10(%rdx,%rax,8),%r15`（`rax = 5k`） | `0x463f27` | 观测 |
//! | 循环次数 = `len` | `dec %r14` / `jne`（`r14 = r15`） | `0x463fc7`–`0x463fca` | 观测 |
//! | `index = (index+1) % len` 写回 | `inc` → `div %r15` → `mov %rdx,-0x8(%rbp)` | `0x463f40`–`0x463f58` | 观测 |
//! | 取士兵 `vec[index]` | `mov -0x18(%rbp),%rcx` / `mov (%rcx,%rdx,4),%ebx` | `0x463f5c`–`0x463fa6` | 观测 |
//! | 存活判定 = 调 `life_manager` 后 `test $0x1` | `call 454950` / `test $0x1,%al` / `jne` | `0x463fb6`–`0x463fbd` | 观测 |
//! | **`len == 0` 与"全灭"走同一个发 0 的块** | `test %r15,%r15` / `je 463fd0`；循环耗尽也落到 `463fd0` | `0x463f2f`、`0x463fca` → `0x463fd0` | 观测 |
//! | 发 `{player_id, soldier_id}` 事件（活着的士兵） | `mov -0x28(%rbp),%eax`→`+0x60`；`mov %ebx,0x64` | `0x46406b`–`0x464072` | 观测 |
//! | 发 `{player_id, 0}`（空 / 全灭） | `mov %ebx,0x60`；`movl $0x0,0x64` | `0x464016`–`0x464021` | 观测 |
//!
//! 交叉证据：`docs/98` §2 的三局 replay **逐发吻合**（本文三条测试原样复刻）。
//!
//! > ⚠️ **一处文档与二进制的字面冲突**：`docs/98` §7 的伪代码注释写
//! > `if n == 0 { return None; }  // 不发 TurnInfo`，而 §1.4 的观测说 `0x463da0` 的
//! > 分支对 `len == 0` **直接发 `TurnInfo{p, 0}`**。objdump 站 §1.4 这边：
//! > `0x463f2f` 的 `je 0x463fd0` 与"试满 len 次"落下的是**同一个块**，那块把
//! > `soldier_id` 写成 0 后发事件。所以广播层默认 [`EmptyRoster::AnnounceZero`]；
//! > [`EmptyRoster::Skip`] 保留给"按 §7 字面"的调用方。**两层语义分开**：
//! > [`PlayerTurns::next_shooter`] 对空 `Vec` 仍返回 `None`（`0x4628d0` getter 不 push，
//! > 见 `docs/98` §1.4 上表第一行），广播层再按策略决定发不发 0。
//!
//! ## 2. 存活判定：状态字节 `& 1`，查不到是 2
//!
//! `0x454950`（`graphwar_life_manager.rs`）返回**一个字节**，查不到时返回 **2**
//! （`docs/98` §1.3）；调用方只认最低位，所以 `0`（死）与 `2`（未上场/查不到）
//! 都算"不能开火"。这条规则落在 [`crate::graphwar_life_manager::is_alive_byte`]。
//!
//! ## 3. `flip` 由**队伍**决定，不看坐标（`docs/105`）
//!
//! Team1 恒 `x ≤ 0`、朝 `+x`（`flip = false`）；Team2 恒 `x ≥ 0`、朝 `-x`（`flip = true`）。
//! 773 个 `PosInfo` 样本 0 例外。注意本模块的接口里**没有任何坐标参数**——
//! 结构上就不可能"用起点/终点 x 比大小去猜"。
//!
//! ## 4. 回合超时 = **跳过该玩家**（⚠️ **用户口述，未独立验证**）
//!
//! 用户口述："回合超时 = 跳过该玩家"（`docs/HANDOVER.md` §7.10 第 2 条）。
//! 未在二进制或 replay 里独立验证过，所以这里只把它做成一个**显式分支**
//! （[`TurnDecision::Skip`] + [`SkipReason::TurnTimeout`]），不改其它语义。
//!
//! **仍未确定**（实现里**没有**替它做主）：
//!
//! * 超时跳过时，该玩家的士兵游标**是否推进**——本实现**不推进**（等于"这回合没轮到过他"）；
//! * 超时的那一刻，`TurnInfo` 是否**已经广播过**（若已广播，调用方拿到 `Skip` 时应忽略它）；
//! * 超时是"这个玩家跳过一次"还是"这个玩家的士兵也算用掉一次轮转"。
//!
//! ## 5. 仍未确定（不属本模块，但会喂进来）
//!
//! | # | 未知 | 谁负责 |
//! |---|---|---|
//! | A | 游标初值（`docs/98` §6-B）：三个 replay 例都吻合初值 0（首取 `soldiers[1]`），但 `1782763022` 首取 `2509` 不符 | 需回二进制/更多样本；本实现默认 0，另给 [`PlayerTurns::with_index`] |
//! | B | `Vec<soldier_id>` 的**填充顺序**（`docs/98` §6-C）：实测 = `SoldierInfo` 创建顺序，但没跟到 push 点；若来自 HashMap 遍历则每局不同 ⇒ 不可复现 | 调用方（`SoldierInfo` 的容器） |
//! | C | **玩家出场顺序**（`docs/47`）：判为 HashMap 迭代序 ⇒ 不可确定性复现。本模块**不管**玩家顺序，由调用方给 | 调用方 |
//! | D | `SequentialTurns` 与 `SimultaneousTurns` 两个分支的发射时序（`docs/98` §6-D） | 未解 |
//! | E | 空 `Vec` 到底走哪条分支（§1 上方那条冲突） | 需 REA 复核调用点；本实现给两个策略 |
//!
//! ## 6. 只读查询：`is_on_turn` 数的是**两个集合的并集**（任务 46，`观测`）
//!
//! `EntityDrawer::draw` 的门 2 是 `GraphwarTurnManager::is_on_turn`（vaddr **`0x462b50`**，
//! FDE `0x462b50..0x462c07`，调用点 `0x4b31ac`）。逐条读下来它**既不是**"当前回合方"，
//! **也不是**"本回合已开火"，而是**两个集合的成员判定**：
//!
//! ```text
//! 0x462b64  call 0x463460          ; get_current_turn_soldiers() → Vec<u32>（sret）
//! 0x462b85  cmp  [rdi+rcx], ebx    ; id == soldiers[i]？是 ⇒ 0x462bde（bl = 1）
//! 0x462bac  call 0x463340          ; get_current_turn_players()  → Vec<u32>
//! 0x462bd5  cmp  [rdi+rcx], ebx    ; id == players[i]？ 是 ⇒ 0x462bde（bl = 1）
//! 0x462bfe  xor  ebx, ebx          ; 两个集合都不中 ⇒ 返回 0
//! ```
//!
//! ⇒ **`is_on_turn(id)` ⇔ `id ∈ soldiers ∪ players`**（`观测`）。两个 getter 都是
//! `Mutex` 锁住 `TurnData` 后转发给 `GraphwarTurnData::get_current_turn_players`
//! （x86 `0x4627c0`）/ `get_current_turn_soldiers`（x86 `0x4628d0`），而这两个函数按
//! `TurnData[+0x58]`（回合模式位）分两支：
//!
//! | `TurnData[+0x58]` | players | soldiers | 证据 |
//! |---|---|---|---|
//! | `== 0`（顺序回合） | **单元素**：玩家表 `[+0x8]` 那个 `Vec` 的第 `[+0x18]` 个（当前玩家） | **单元素**：该玩家 entry 的 `soldiers[cursor]` | `0x462846`–`0x46286f` / `0x4629de`–`0x462ab0` |
//! | `!= 0`（同时回合） | 玩家表 `[+0x28]` 哈希表的**全部键**（`0x46282c call 0x3c03b0` 是 collect 适配器，取键在 `0x3c0484 mov eax,[r13+rax*8-0x28]`） | 每个 entry 的 `soldiers[cursor]`（`0x4629bc mov ebx,[rax+rdi*4]`；空 `Vec` 跳过 `0x46299f`） | `0x4627e9`–`0x462844` / `0x46290b`–`0x4629d3` |
//!
//! ⚠️ 任务 46 当时**只实现"同时回合"那一支**（[`GraphwarTurnManager`] 是"每玩家一个游标"那张表，
//! 没有 `+0x58` mode 字段、也没有顺序回合那条"当前玩家游标"）⇒ 那时
//! [`GraphwarTurnManager::is_on_turn`] 在 `SequentialTurns` 下是原版的**超集**。
//! **任务 50 补上了那一支**：[`TurnMode`]（`+0x58` 那个字节）+ 玩家**出场序表** +
//! 当前玩家游标 + [`GraphwarTurnManager::set_turn`]（`0x4638f0`），见下面的 §7。
//!
//! ## 7. `TurnData[+0x58]` = `TurnMode` 字节；顺序支用"出场序表 + 当前玩家游标"（任务 50，`观测`）
//!
//! ### 7.1 那个字节是什么（`观测`）
//!
//! **`TurnData[+0x58]` 是一个 1 字节的 `TurnMode`**，两个变体（判别值就在字节里）：
//!
//! | 字节 | 变体 | 谁读 | 谁写 |
//! |---|---|---|---|
//! | `0` | `SequentialTurns` | 两个 getter：`0x4627e3` / `0x4628fc` `cmp byte [rsi+0x58],0` + `je` 进顺序支 | [`GraphwarTurnManager::set_turn`] 不写它；`set_turn_mode` 写 |
//! | `1` | `SimultaneousTurns` | 同上（`!= 0` 进同时支） | 同上 |
//!
//! 证据链（全部 x86 2026-08-28，vaddr）：
//!
//! ```text
//! 0x462c10  get_turn_mode   : movzx eax, byte ptr [r14+0x70]   ; r14 = ArcInner ⇒ data+0x58
//! 0x462d20  set_turn_mode   : mov   byte ptr [r14+0x70], sil   ; 写同一个字节
//!                             0x462d9a movzx eax,[r14+0x70] / 0x462dae call add_event
//!                             ; ⇒ set_turn_mode 还把新值发一条事件（tag 0x2f = 47 = TurnModeInfo）
//! 0x3cbf70  TurnMode::serialize（serde）:
//!                             cmp byte ptr [r14], 1
//!                             0x3cbfd3 lea 'SimultaneousTurns'(17) / 0x3cbfe1 lea 'SequentialTurns'(15)
//!                             ⇒ **判别值 1 = SimultaneousTurns，0 = SequentialTurns**
//! 0x1c18d5  'SequentialTurns' / 0x1c18e4 'SimultaneousTurns'  ; 两串紧挨，且紧跟在
//!           0x1c18ad 'new_connection_event' / 0x1c18c1 'entity_removed_event' 之后
//!           （同模块 .rodata 簇；`GraphwarTurnManager::new` 0x4637fc 就取前两串）
//! ```
//!
//! 判别值的**语义**（哪一支是"顺序"）由两个 getter 自己给出：`== 0` 那一支只返回
//! **一个**玩家的 id 与**一个**士兵（下节），`!= 0` 那一支返回全部 —— 与
//! `graphwar_level_manager::TurnMode` 里 `SequentialTurns = 0` 的既有记录一致。
//!
//! 初值：**Windows 2.0.60**（同版本、同名函数 `GraphwarTurnData::new`，RVA `0x4a6f0`）
//! `mov byte ptr [rsi+0x58], 0` ⇒ 默认 `SequentialTurns`。ELF 侧的构造函数没逐位定位
//! （`TurnData` 由 `Arc<Mutex<…>>` 的分配路径里初始化，未单独确认），这一条标 **观测（跨构建）**。
//!
//! ### 7.2 顺序支返回什么（`观测`）
//!
//! ```text
//! get_current_turn_players  (rsi = &TurnData)
//!   0x462846 mov rax,[rsi+0x10]      ; 出场序表的 len（空 ⇒ 返回空 Vec，0x46284d je 0x462878）
//!   0x46284f mov rdi,[rsi+0x18]      ; **当前玩家游标**（usize）
//!   0x462853 cmp rdi,rax ; 0x462856 jae panic（index out of bounds）
//!   0x462858 mov rax,[rsi+8]         ; 出场序表的 ptr
//!   0x46285c mov ebp,[rax+rdi*4]     ; players[current] ⇒ 单元素
//!
//! get_current_turn_soldiers (rsi = &TurnData)
//!   0x4629de…0x4629fc               ; 同上取当前玩家 id（同一对 [+0x8]/[+0x10]/[+0x18]）
//!   0x462a03 cmp qword [rsi+0x40],0 ; 玩家表（HashMap）空 ⇒ 返回空 Vec
//!   0x462a6d cmp ebp,[rcx+r8*8-0x28]; 用玩家 id 查表
//!   0x462a9e mov rsi,[rax-0x10]     ; entry 的士兵表 len（空 ⇒ 返回空 Vec）
//!   0x462aa7 mov rdi,[rax-8]        ; **该玩家的士兵游标**
//!   0x462ab0 mov rax,[rax-0x18]     ; 士兵表 ptr
//!   0x462ab4 mov ebx,[rax+rdi*4]    ; soldiers[cursor] ⇒ 单元素
//! ```
//!
//! ⇒ **顺序支 = 「`players[current]`」+「`players[current]` 的 `soldiers[cursor]`」**，
//! 与同时支共用同一张玩家表（entry 形状也一样：士兵表 ptr/len/游标）。
//!
//! ### 7.3 那个游标是谁写的（`观测`）
//!
//! `GraphwarTurnManager::set_turn`（x86 **`0x4638f0`**，`rcx=self` / `esi=player_id` /
//! `edx=soldier_id`，都是 `u32`）——**它是顺序支那两个游标的唯一写者**：
//!
//! ```text
//! 0x463957/0x463970  在出场序表（data+0x8 ptr / +0x10 len）里线性找 player_id
//! 0x463a77/0x463a7a  找到第 rcx 个 ⇒ mov [rbx+0x30], rcx      ; data+0x18 = 当前玩家游标
//! 0x463997/0x4639a3  没找到 ⇒ 追加到表尾（len+1），游标 = 新位置（r13 = 旧 len）
//! 0x4639ab test r14d,r14d / je 0x463a8b                        ; soldier_id == 0 走"删记录"
//! 0x463a8b…0x463aaa  soldier_id == 0 ⇒ HashMap::remove(player)（0x486f20）⇒ **整条记录没了，
//!                    但出场序表里那一格不删**（下游因此不对称：players 仍有它、soldiers 没有）
//! 0x463ba0 cmp [rax+rcx*4], r14d ; 0x463c5d mov [r13-8], rcx   ; 士兵已在表里 ⇒ 游标 = 它的位置
//! 0x463bc6 mov [rax+rbp*4], r14d ; 0x463bd2 mov [r13-8], rbp   ; 否则追加，游标 = 新位置
//! 0x463c09 lea rax,[r14+0x2c] / 0x463c17 call add_event(0x3d3530)
//!                    ; ⇒ 发一条 {player_id, soldier_id}（tag 0x2b = 43 = **TurnInfo**）
//! ```
//!
//! 喂它的是远端事件处理器 **`0x3e2830`**（`graphwar_remote_event_handler`）的一支：
//! `0x3e3131 mov ebp,[rbx+8]` / `0x3e3134 mov r14d,[rbx+0xc]` / `0x3e3170 call 0x4638f0`
//! ⇒ 载荷就是 `TurnInfo{player_id, soldier_id}` 那两个 `u32`。
//!
//! `TurnMode` 的写者：`set_turn_mode`（`0x462d20`）被远端事件（`0x3e41ae`，**TurnModeInfo**）、
//! 游戏服（`0x4500c0`）与 `graphwar_game_state_manager` 的两态翻转（`0x476730`：
//! `get_turn_mode` → `xor al,1` → `set_turn_mode`）调用。
//!
//! ### 7.4 本层怎么建模 + **回落开关**（我方接线，写清差异）
//!
//! * [`TurnMode`] 是**本模块新定义的枚举**（`0`/`1` 与二进制一致）。`graphwar_level_manager`
//!   里已有一份同名同判别值的 `TurnMode`（关卡模式字节 `+0x3a`）；本轮**允许改的文件**
//!   不含那个模块，所以没有合并成一个类型 —— 这是**我方结构差异**，不是证据。
//!   Windows 符号里只有 `graphwar_turn_manager..TurnMode` 的 serde impl（`level_manager`
//!   没有），**旁证**该类型原本定义在本模块。
//! * [`GraphwarTurnManager`] 加 `order`（出场序表）/`current`（游标）/`mode`（`+0x58`）。
//!   `order`/`current` **只由 [`GraphwarTurnManager::set_turn`] 喂**（照二进制）；
//!   [`GraphwarTurnManager::add_player`]（我方的轮转模型入口，二进制没有这个函数）**不喂它们**。
//! * **回落开关** `sequential_fallback`（默认 `true`）：顺序支拿不到"当前玩家"
//!   （出场序表空 / 游标越界，即 `set_turn` 还没被调用过）时，回落到同时支的全集
//!   = 任务 46 之前的旧行为。原版在这条状态上是**空集**（`0x46284d je` 直接返回空 Vec），
//!   所以把开关关掉就逐字回到二进制语义（`.with_sequential_fallback(false)`）。
//!   为什么默认开：本层的 `set_turn` 还没有真生产者（远端事件处理器没接），
//!   一把关掉会让画面"一具都不画"（`AGENTS.md` 合并纪律 3b 记过同类事故）。
//!
//! ### 7.5 仍是未知（诚实清单）
//!
//! | # | 项 | 档位 | 缺什么 |
//! |---|---|---|---|
//! | 1 | `set_turn` 那条事件的**转义/载荷编码** | 推断 | tag 由 `0x7fff…ffff + 0x2c` 反推为 43（`TurnInfo`），payload 两个 `u32` 观测；具体包装层（`add_event` 0x3d3530）未逐位解 |
//! | 2 | 出场序表的**遍历/使用**者（除顺序支 getter 外） | 未知 | 只观测到 `set_turn` 写、两个 getter 读 `[current]`；`next_turn`（0x463da0）走的是玩家表（HashMap），不是这张表 |
//! | 3 | `soldier_id == 0` 删记录后 `players` 仍返回已删玩家 | **观测**（0x463a8b vs 0x462846） | 原版就是这样不对称；是否真是"全灭即退场"的意图，未知 |

use std::collections::BTreeMap;

use crate::events::Event;
use crate::graphwar_life_manager::{is_alive_byte, LifeState, Status, MISSING_STATE};

/// "没有射手"的哨兵 id。
///
/// 真游戏的 `soldier_id` 从 1 起（`SoldierInfo` 里从未出现 0），所以 0 被用作
/// "全灭 / 空队"的哨兵（`docs/98` §1.4，replay `1793884702` 实测到 `TurnInfo{soldier_id: 0}`）。
/// [`PlayerTurns::add`] 会拒绝把 0 当真实士兵 id。
pub const SOLDIER_ID_NONE: i64 = 0;

// ---------------------------------------------------------------------------
// 回合模式（`TurnData[+0x58]`）
// ---------------------------------------------------------------------------

/// 是回合制还是同时回合制 —— **`TurnData[+0x58]` 那个字节**（`0x4627e3` / `0x4628fc`）。
///
/// 判别值与名字（`观测`，模块文档 §7.1）：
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
/// ⚠️ `graphwar_level_manager` 里也有一份同名同判别值的 `TurnMode`（关卡模式字节 `+0x3a`）。
/// Windows 符号里只有本模块这个类型带 serde impl，**旁证**原版只定义了一份；
/// 本轮允许改的文件不含那个模块，所以两份暂时并存（**我方结构差异**，模块文档 §7.4）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, PartialOrd, Ord, Hash)]
pub enum TurnMode {
    /// 顺序回合：一回合只有"当前玩家 + 它当前的那个士兵"在回合内。判别值 `0`
    /// （= `GraphwarTurnData::new` 的初值，模块文档 §7.1）。
    #[default]
    SequentialTurns = 0,
    /// 同时回合：全部登记玩家 + 每人当前的那个士兵。判别值 `1`。
    SimultaneousTurns = 1,
}

impl TurnMode {
    /// 写进 `TurnData[+0x58]` 的那个字节。
    pub const fn byte(self) -> u8 {
        self as u8
    }

    /// 按二进制的判据读一个字节：**`0` = 顺序，非 `0` = 同时**（`0x4628fc cmp …,0`）。
    pub const fn from_byte(b: u8) -> Self {
        if b == 0 {
            TurnMode::SequentialTurns
        } else {
            TurnMode::SimultaneousTurns
        }
    }

    /// 只认 `0` / `1` 的严格版本（给"改模式"的验收入口用；二进制本身不校验）。
    pub const fn from_known_byte(b: u8) -> Option<Self> {
        match b {
            0 => Some(TurnMode::SequentialTurns),
            1 => Some(TurnMode::SimultaneousTurns),
            _ => None,
        }
    }

    /// 顺序回合？（顺序支 = 单玩家 + 单士兵）
    pub const fn is_sequential(self) -> bool {
        matches!(self, TurnMode::SequentialTurns)
    }

    /// 协议里用的名字（serde 外部表示的变体名）。
    ///
    /// **逐位**：单态 `0x3cbf70` 没有跳表（2 变体走 `cmp byte,1` + `jne`），两个变体名
    /// 都由 `Serialize` 的 `lea r?,[rip+变体名]` + `mov r32,LEN` 取用（LEN 自校验）。
    /// 见 `fixtures/struct_audit2.tsv` 的 `TurnMode` 行与 `docs/06-verification.md` (6-109.4)。
    pub fn as_str(self) -> &'static str {
        match self {
            TurnMode::SequentialTurns => "SequentialTurns",
            TurnMode::SimultaneousTurns => "SimultaneousTurns",
        }
    }

    /// 从协议名解析（= serde 的 `visit_str` 逐名字比较；未知名字 ⇒ `None`）。
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "SequentialTurns" => TurnMode::SequentialTurns,
            "SimultaneousTurns" => TurnMode::SimultaneousTurns,
            _ => return None,
        })
    }
}

// ---------------------------------------------------------------------------
// 队伍
// ---------------------------------------------------------------------------

/// 一支队伍。只建模观测到的两方（`docs/105` §4：Team3/Team4 未观测到）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Team {
    /// `x ≤ 0`，朝 `+x` 开火。
    One,
    /// `x ≥ 0`，朝 `-x` 开火。
    Two,
}

impl Team {
    /// 协议里的队伍编号（`TeamInfo` / `Match::set_team` 用的是 `1`/`2`）。
    pub const fn id(self) -> u8 {
        match self {
            Team::One => 1,
            Team::Two => 2,
        }
    }

    /// 编号 → 队伍。**3 及以上返回 `None`**：`docs/105` §4 明确"未观测到四人以上队伍"，
    /// 与其猜一个方向，不如让调用方知道它落在已知模型之外。
    pub const fn from_id(id: u8) -> Option<Self> {
        match id {
            1 => Some(Team::One),
            2 => Some(Team::Two),
            _ => None,
        }
    }

    /// 开火方向翻转位。**由队伍决定**，与坐标无关（`docs/105`，773 个位置样本 0 例外）。
    ///
    /// `flip = false` ⇒ 朝 `+x`；`flip = true` ⇒ 朝 `-x`（与 `graphwar_path_calculator::calculate` /
    /// `graphwar_shot_calculator::correction` 的 `flip` 参数同义）。
    pub const fn flip(self) -> bool {
        match self {
            Team::One => false,
            Team::Two => true,
        }
    }
}

// ---------------------------------------------------------------------------
// 一个玩家的轮转状态
// ---------------------------------------------------------------------------

/// 一个玩家的 `{ Vec<soldier_id>, index }`——`0x28` 步长那张表的 Rust 形态
/// （`docs/98` §1.1：key、`Vec` 指针、`len`、游标四个字段，已在 `0x463f27`–`0x463fa6`
/// 逐条核对）。
///
/// 顺序 = 这张 `Vec` 的存储顺序，**不是** id 排序、不是坐标、不是随机
/// （`docs/98` §2.4 逐条推翻）。`Vec` 里装谁、什么顺序由调用方决定（§5-B）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct PlayerTurns {
    /// 该玩家的士兵 id，顺序即轮转顺序。
    soldiers: Vec<i64>,
    /// 游标。语义是"**上一次**取到的位置"——下一次先自增再取。
    index: usize,
}

impl PlayerTurns {
    /// 游标从 0 起（`docs/98` §2 三个 replay 例都吻合；初值本身仍是未知，见 §5-A）。
    pub fn new(soldiers: Vec<i64>) -> Self {
        let mut p = Self { soldiers: Vec::new(), index: 0 };
        for id in soldiers {
            p.add(id);
        }
        p
    }

    /// 指定游标初值——`docs/98` §6-B 说初值未知（`1782763022` 首取不是 `soldiers[1]`），
    /// 所以留一个显式入口，默认值不被当成结论。
    pub fn with_index(soldiers: Vec<i64>, index: usize) -> Self {
        let mut p = Self::new(soldiers);
        p.index = index;
        p
    }

    /// 追加一个士兵。`soldier_id == 0` 是哨兵，不允许入表（会与"全灭"混淆）。
    pub fn add(&mut self, soldier_id: i64) {
        assert_ne!(
            soldier_id, SOLDIER_ID_NONE,
            "soldier_id 0 是\"全灭\"哨兵，不能作为真实士兵入表（docs/98 §1.4）"
        );
        self.soldiers.push(soldier_id);
    }

    /// **公告一个士兵**（`GraphwarTurnData::set_turn` 里那段，x86 `0x463ba0`–`0x463bd2`）：
    /// 已在表里 ⇒ 游标指到**它的位置**（`0x463c5d mov [r13-8], rcx`）；
    /// 不在 ⇒ 追加到表尾，游标 = 新位置（`0x463bc6` / `0x463bd2`）。
    ///
    /// 与 [`PlayerTurns::add`] 的区别：`add` 只追加（建表用），`announce` 会**去重**并
    /// 移动游标 —— 这正是二进制那条"同一玩家的士兵表会被反复公告同一批 id"的路径。
    /// 返回公告后游标的位置。
    pub fn announce(&mut self, soldier_id: i64) -> usize {
        assert_ne!(
            soldier_id, SOLDIER_ID_NONE,
            "soldier_id 0 是\"全灭\"哨兵：set_turn 对它走的是\"删记录\"分支（0x463a8b），不是入表"
        );
        match self.soldiers.iter().position(|&id| id == soldier_id) {
            Some(i) => self.index = i,
            None => {
                self.soldiers.push(soldier_id);
                self.index = self.soldiers.len() - 1;
            }
        }
        self.index
    }

    /// 士兵列表（顺序 = 轮转顺序）。
    pub fn soldiers(&self) -> &[i64] {
        &self.soldiers
    }

    pub fn len(&self) -> usize {
        self.soldiers.len()
    }

    pub fn is_empty(&self) -> bool {
        self.soldiers.is_empty()
    }

    /// 当前游标。
    pub fn index(&self) -> usize {
        self.index
    }

    /// "当前回合的士兵"——即 `0x4628d0` 那个 getter 的语义。
    ///
    /// 它**不推进**游标，空表返回 `None`（`docs/98` §1.4 上表第一行：getter 对
    /// `len == 0` 不 push）。
    pub fn current(&self) -> Option<i64> {
        self.soldiers.get(self.index).copied()
    }

    /// 取**下一个**射手。返回值语义（`docs/98` §7，两者协议后果不同）：
    ///
    /// * `Some(id)`，`id != 0`：发 `TurnInfo{player_id, id}`；
    /// * `Some(`[`SOLDIER_ID_NONE`]`)` = `Some(0)`：**全灭**，仍要发
    ///   `TurnInfo{player_id, 0}`（`0x463fd0`，replay `1793884702` 实测到）；
    /// * `None`：`Vec` 为空 ⇒ 没有"当前士兵"。**广播与否由 [`GraphwarTurnManager`] 决定**
    ///   （见 [`EmptyRoster`]）；这一层只如实回答"取不到"。
    ///
    /// `alive` 是"能开火吗"的谓词；要直接用 `life_manager` 的原始状态字节，
    /// 走 [`PlayerTurns::next_shooter_by_state`]。
    pub fn next_shooter(&mut self, alive: impl Fn(i64) -> bool) -> Option<i64> {
        let n = self.soldiers.len();
        if n == 0 {
            return None;
        }
        // 调用方可能在两次调用之间改过 Vec，先把游标拉回合法区间。
        if self.index >= n {
            self.index %= n;
        }
        // ① 先自增再取；③ 不活就继续转；最多 len 次（④）。
        for _ in 0..n {
            self.index = (self.index + 1) % n;
            let soldier = self.soldiers[self.index];
            if alive(soldier) {
                return Some(soldier);
            }
        }
        // ⑤ 试满 len 次仍无 → 全灭。
        Some(SOLDIER_ID_NONE)
    }

    /// 直接用 `life_manager` 的状态字节判活：**只有 `& 1` 为真才算活**
    /// （`0x463fbb` 的 `test $0x1,%al`；查不到返回 2 ⇒ 不可开火，`docs/98` §1.3）。
    pub fn next_shooter_by_state(&mut self, state: impl Fn(i64) -> u8) -> Option<i64> {
        self.next_shooter(|id| is_alive_byte(state(id)))
    }
}

// ---------------------------------------------------------------------------
// 空士兵表的两种处理
// ---------------------------------------------------------------------------

/// `Vec<soldier_id>` 为空时，广播层怎么做。
///
/// 这两个变体对应 `docs/98` 里**字面上不一致**的两处：
///
/// * [`EmptyRoster::AnnounceZero`]：`0x463da0` 的 `len == 0` 分支与"全灭"共用
///   `0x463fd0` 这个发 0 的块（objdump 核实：`0x463f2f` 的 `je 463fd0`）。
/// * [`EmptyRoster::Skip`]：`docs/98` §7 伪代码的注释
///   `if n == 0 { return None; } // 不发 TurnInfo`。
///
/// 默认按前者（二进制优先，见模块注释 §1 的冲突说明）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum EmptyRoster {
    /// 仍发 `TurnInfo{player_id, 0}`（`0x463fd0`，观测）。
    #[default]
    AnnounceZero,
    /// 不发 `TurnInfo`（`docs/98` §7 伪代码的注释）。
    Skip,
}

// ---------------------------------------------------------------------------
// 一次"轮到该玩家"的判决
// ---------------------------------------------------------------------------

/// 为什么不发 `TurnInfo`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkipReason {
    /// 这个 `player_id` 没登记过（调用侧的错，不该出现在正常流程里）。
    UnknownPlayer,
    /// 士兵表为空（`EmptyRoster::Skip` 时才会出现；`docs/98` §1.4 的"两种空"之一）。
    NoSoldiers,
    /// 回合超时——**用户口述**（`docs/HANDOVER.md` §7.10 第 2 条），**未独立验证**。
    TurnTimeout,
}

/// 轮到该玩家时的判决。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnDecision {
    /// 广播 `TurnInfo{player_id, soldier_id}`。`soldier_id == 0` 表示全灭/空队
    /// （同样要广播，见 [`EmptyRoster`]）。
    Announce {
        player_id: i64,
        soldier_id: i64,
        /// 这一回合的开火方向翻转位，由**队伍**决定（`docs/105`）。
        flip: bool,
    },
    /// 本回合不发 `TurnInfo`。
    Skip { player_id: i64, reason: SkipReason },
}

impl TurnDecision {
    /// 要广播的话是 `Some((player_id, soldier_id))`。
    ///
    /// 这个函数就是 `Some(0)` 与 `None` 的**协议区别**所在：
    /// 全灭时返回 `Some((p, 0))`（发），空队 + `EmptyRoster::Skip` 时返回 `None`（不发）。
    pub fn broadcast(self) -> Option<(i64, i64)> {
        match self {
            TurnDecision::Announce { player_id, soldier_id, .. } => Some((player_id, soldier_id)),
            TurnDecision::Skip { .. } => None,
        }
    }

    /// 这一回合的射手（不需要区分"发不发"时用它）。
    pub fn soldier_id(self) -> Option<i64> {
        self.broadcast().map(|(_, soldier_id)| soldier_id)
    }

    /// 这一回合的 `flip`；被跳过时是 `None`。
    pub fn flip(self) -> Option<bool> {
        match self {
            TurnDecision::Announce { flip, .. } => Some(flip),
            TurnDecision::Skip { .. } => None,
        }
    }

    pub fn skip_reason(self) -> Option<SkipReason> {
        match self {
            TurnDecision::Skip { reason, .. } => Some(reason),
            TurnDecision::Announce { .. } => None,
        }
    }
}

// ---------------------------------------------------------------------------
// 管理器：玩家 → (队伍, 轮转状态)
// ---------------------------------------------------------------------------

/// 一个玩家的登记项。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlayerEntry {
    pub team: Team,
    pub turns: PlayerTurns,
}

/// 玩家 → `{队伍, Vec<soldier_id>, 游标}`。
///
/// **不**建模玩家出场顺序：`docs/47` 已判定那是 HashMap 迭代序（OS 熵播种的 SipHash），
/// 不可确定性复现，必须由调用方给。这里只用 `BTreeMap` 保证**玩家之间的遍历顺序确定**，
/// 免得同一个测试两次跑出两种顺序。
///
/// # 事件流（任务 40 补，`wired` 的第二件）
///
/// `new`（x86 `0x463790`，`src/graphwar_turn_manager.rs:133` 的锚点）**订阅 2 条**（`观测`）：
///
/// ```text
/// 0x4637fc  lea rsi,'new_connection_event' / 0x46380a mov edx,0x14 / 0x463815 call subscribe
///           r8 = slot 0x957be8 (+0x20 = 0x957c08 → 跳板 0x463750 → 0x462fe0 send_all_info_events)
/// 0x46384d  lea rsi,'entity_removed_event' / 0x46385b mov edx,0x14 / 0x463866 call subscribe
///           r8 = slot 0x957c10 (+0x20 = 0x957c30 → 跳板 0x463770 → 0x463580 handle_entity_removed_event)
/// ```
///
/// 发方向：`next_turn`（`0x463da0`）在"有活着的射手"分支发 `TurnInfo{player_id, soldier_id}`
/// （`0x46406b`–`0x464072`，见模块注释 §1 的表），全灭/空队分支发 `TurnInfo{player, 0}`
/// （`0x464016`–`0x464021`）——本文档开头那张表是**逐条指令**的证据，本节只把它接进发件箱。
///
/// `handle_entity_removed_event`（`0x463580`）**不发**任何事件（体内没有 `add_event`
/// 那槽 `0x9bac80` 的调用）：它断言 tag = 14（`0x46367f mov esi,0xe`），
/// 取 `event+8` 当 key（`0x4635a5`），lock 后 `hash(self+0x40)` + `remove_entry`，
/// 删到的值按 **4 字节元素**的 `Vec` 释放（`0x46362e shl rsi,2` / `0x463632 mov edx,4`）
/// ⇒ **整条玩家记录被删掉**（值里的 `Vec<soldier_id>` 一起释放），
/// 不是"从某个 Vec 里摘一个士兵"（`观测`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GraphwarTurnManager {
    players: BTreeMap<i64, PlayerEntry>,
    /// 玩家**出场序表**（`TurnData[+0x8]` 指针 / `[+0x10]` len，x86 `0x462858` / `0x462846`）。
    ///
    /// 只由 [`GraphwarTurnManager::set_turn`] 追加（二进制同：`0x463997` 写入、`0x46399f` 加 len），
    /// **去重**、保持 first-seen 顺序。`add_player` 不碰它（见我方的模型差异，模块文档 §7.4）。
    order: Vec<i64>,
    /// 按 `add_player` 登记顺序保存的全部玩家列表（供顺序回合在全队交替中推进）。
    registered_order: Vec<i64>,
    /// **当前玩家游标**（`TurnData[+0x18]`）：`order` 的下标，`set_turn` 每次都写它
    /// （`0x463a7a` 命中已有玩家 / `0x4639a3` 新追加）。顺序支的两个 getter 只读这一格。
    current: usize,
    /// `TurnData[+0x58]`：回合模式字节（初值 `0` = [`TurnMode::SequentialTurns`]）。
    mode: TurnMode,
    /// **我方开关**：顺序支拿不到"当前玩家"时，是否回落到同时支的全集。
    ///
    /// 原版在"出场序表空 / 游标越界"这条状态上返回**空集**（`0x46284d je 0x462878`）；
    /// 开关关掉就逐字回到那个语义。默认开 —— 本层的 `set_turn` 还没有真生产者
    /// （远端事件处理器 `0x3e2830` 没接），一把关掉会让画面一具都不画。模块文档 §7.4。
    sequential_fallback: bool,
    empty_roster: EmptyRoster,
    /// `TurnData[+0x20]`（= x86 `[ArcInner+0x38]`）：`set_end_of_turn_tick` 的**第 1 个实参**
    /// （"有没有时限"，只用到它的最低位与"是否为 0"）。初值 0（没有写者时读 0）。
    end_of_turn_timer: u32,
    /// `TurnData[+0x24]`（= x86 `[ArcInner+0x3c]`）：`set_end_of_turn_tick` 的**第 2 个实参**
    /// （回合截止 tick）。初值 0。
    end_of_turn_tick: u32,
    /// 订阅名（`new` 的两条，顺序 = 调用序，`观测`）。
    pub subscribed: Vec<&'static str>,
    /// 发件箱（判别值；载荷由 [`TurnDecision`] 返回）。
    pub outbox: Vec<Event>,
}

/// `new`（`0x463790`）订阅的两条事件名。
pub const SUBSCRIBED_EVENTS: [&str; 2] = ["new_connection_event", "entity_removed_event"];

impl Default for GraphwarTurnManager {
    fn default() -> Self {
        Self::new()
    }
}

/// 兼容旧调用方的类型别名；原版类型名为 `GraphwarTurnManager`。
pub type TurnManager = GraphwarTurnManager;

impl GraphwarTurnManager {
    pub fn new() -> Self {
        Self {
            players: BTreeMap::new(),
            order: Vec::new(),
            registered_order: Vec::new(),
            current: 0,
            mode: TurnMode::default(),
            sequential_fallback: true,
            empty_roster: EmptyRoster::default(),
            end_of_turn_timer: 0,
            end_of_turn_tick: 0,
            subscribed: SUBSCRIBED_EVENTS.to_vec(),
            outbox: Vec::new(),
        }
    }

    /// `handle_entity_removed_event`（`0x463580`）：把该 id 的玩家记录整条删掉。
    ///
    /// 返回"真删到了"，对齐二进制里 `HashMap::remove` 的 `Option` 判别（`0x463659 cmp eax,2`）。
    /// **不发事件**（见类型文档）。id 空间按 `player_id` 用——这条与
    /// `graphwar_player_manager` 的同一处推断同源（实体删 = 该玩家退出）。
    pub fn handle_entity_removed_event(&mut self, entity_id: i64) -> bool {
        self.registered_order.retain(|&id| id != entity_id);
        self.players.remove(&entity_id).is_some()
    }

    /// `send_all_info_events`（`0x462fe0`）：把当前玩家表整表重播一遍。
    ///
    /// ⚠️ **载荷是我方形状（`推断`）**：`0x462fe0` 里能确证的是"加锁遍历表 + 一条
    /// `add_event`（`0x46306a`）"，但**载荷构造没解**——它**不**调用
    /// `get_current_turn_players`(`0x463340`) / `get_current_turn_soldiers`(`0x463460`)
    /// （`addr_probe.py callers` 两个地址都没有 `0x462fe0` 的调用点）。
    /// 本实现按"每人一条 `TurnInfo{player_id, 该玩家当前射手}`"发，**别当证据用**。
    pub fn send_all_info_events(&mut self) -> Vec<TurnDecision> {
        // 先拍快照再写发件箱（同一个 `&mut self` 里不能边遍历边 push）
        let snapshot: Vec<(i64, i64, bool)> = self
            .players
            .iter()
            .map(|(&player_id, entry)| {
                (player_id, entry.turns.current().unwrap_or(SOLDIER_ID_NONE), entry.team.flip())
            })
            .collect();
        let mut out = Vec::with_capacity(snapshot.len());
        for (player_id, soldier_id, flip) in snapshot {
            self.outbox.push(Event::TurnInfo);
            out.push(TurnDecision::Announce { player_id, soldier_id, flip });
        }
        out
    }

    /// `new_connection_event` 的处理（跳板 `0x463750` → `0x462fe0`）：整表重播。
    pub fn handle_new_connection_event(&mut self) -> Vec<TurnDecision> {
        self.send_all_info_events()
    }

    /// 取走发件箱。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }

    /// 换掉"空士兵表"的策略（默认 [`EmptyRoster::AnnounceZero`]，理由见模块注释 §1）。
    pub fn with_empty_roster(mut self, policy: EmptyRoster) -> Self {
        self.empty_roster = policy;
        self
    }

    pub fn empty_roster(&self) -> EmptyRoster {
        self.empty_roster
    }

    /// 登记一个玩家。同一 `player_id` 再登记一次会**替换**（返回旧值）。
    pub fn add_player(&mut self, player_id: i64, team: Team, soldiers: Vec<i64>) -> Option<PlayerEntry> {
        if !self.registered_order.contains(&player_id) {
            self.registered_order.push(player_id);
        }
        self.players.insert(player_id, PlayerEntry { team, turns: PlayerTurns::new(soldiers) })
    }

    /// 按登记顺序返回当前全部玩家 id（保留开局交错编排顺序）。
    pub fn registered_order(&self) -> &[i64] {
        &self.registered_order
    }

    pub fn player(&self, player_id: i64) -> Option<&PlayerEntry> {
        self.players.get(&player_id)
    }

    /// 玩家 → `flip`。**只有队伍参与**，没有坐标参数（`docs/105` §3）。
    pub fn flip_for(&self, player_id: i64) -> Option<bool> {
        self.players.get(&player_id).map(|e| e.team.flip())
    }

    // -----------------------------------------------------------------------
    // 只读查询：`is_on_turn` 那条链（任务 46 读语义 / 任务 50 补顺序支）
    // -----------------------------------------------------------------------

    // -- 回合模式（`TurnData[+0x58]`，任务 50） ---------------------------------

    /// `GraphwarTurnManager::get_turn_mode`（x86 **`0x462c10`**）：读 `TurnData[+0x58]`
    /// （`0x462c4e movzx eax, byte ptr [r14+0x70]`，`r14` = `ArcInner` ⇒ data+`0x58`）。
    pub fn get_turn_mode(&self) -> TurnMode {
        self.mode
    }

    /// `GraphwarTurnManager::set_turn_mode`（x86 **`0x462d20`**）：写 `TurnData[+0x58]`
    /// （`0x462d6e mov byte ptr [r14+0x70], sil`），然后**发一条带该字节的事件**
    /// （`0x462d9a movzx eax,[r14+0x70]` → `0x462dae call add_event`）。
    ///
    /// 事件判别值由 payload 的 tag 字反推为 **`0x2f` = 47 = [`Event::TurnModeInfo`]**
    /// （`0x462da3 lea rax,[r13+0x30]`，`r13 = 0x7fff…ffff` ⇒ `0x8000…002f`）。
    /// payload 的形状（`{turn_mode: 字节}`）与 `src/_scaffold/protocol.rs` 的
    /// `TurnModeInfo` 一致（那一侧是字符串，不是这里发的字节——**转义层未逐位解**，§7.5 第 1 条）。
    pub fn set_turn_mode(&mut self, mode: TurnMode) {
        self.mode = mode;
        self.outbox.push(Event::TurnModeInfo);
    }

    /// `GraphwarTurnManager::set_end_of_turn_tick`（x86 **`0x463170`**，
    /// FDE `0x463170..0x463339`，**457 B**；arm64 侧 360 B 的同类符号）。
    ///
    /// 写两个 `u32` 进 `TurnData`，然后发一条 **tag 49 = [`Event::EndOfTurnInfo`]**。
    ///
    /// ```text
    /// 46317e  mov  r14,[rdi+0x18]              ; GraphwarTurnManager 的数据在 ArcInner 里（见下）
    /// 463182  lea  rbx,[r14+0x10]
    /// 46318d  lock cmpxchg dword ptr [r14+0x10], 1   ; 期望 0 ⇒ Mutex::lock（0=未锁 1=已锁 2=争用）
    /// 463193  jne  463255                       ; 争用 ⇒ 慢路径（463260 call 0x8f5cc0 futex）
    /// 463199  mov  r15,[rip+…] -> 0x9c3988      ; 全局（panic 计数那一类）
    /// 4631b1  movzx eax,byte ptr [r14+0x14]     ; ← Mutex 的 **poison** 字节
    /// 4631b6  test al,al ; jne 46329c           ; 中毒 ⇒ 记 poisoning（std Mutex 同形）
    /// 4631be  mov  dword ptr [r14+0x38],esi     ; arg1 → TurnData+0x20
    /// 4631c2  mov  dword ptr [r14+0x3c],edx     ; arg2 → TurnData+0x24
    /// 4631c6  mov  r12,[rdi+8]                  ; 事件队列（RcInner）
    /// 4631ca  cmp  qword ptr [r12+0x10],0 ; jne panic   ; 队列 RefCell borrow_mut
    /// 4631e0  not sil ; 4631e3 and sil,1 ; 4631e7 shl sil,2 ; 4631eb inc sil
    ///                                           ; ⇒ sil = ((!arg1)&1)*4 + 1 = 1 或 5
    /// 4631ee  mov  qword ptr [r12+0x10],-1      ; borrow_mut
    /// 4631fe  cmp  byte ptr [r14+0x38],0        ; arg1 的低字节 == 0 ?
    /// 463203  je   463209
    /// 463205  mov  eax,dword ptr [r14+0x3c]     ; ⇒ payload.u32 = arg1≠0 ? arg2 : 0
    /// 463209  mov  dword ptr [rsp+8],eax        ; 记录 +0x08 = u32
    /// 46320d  mov  byte ptr [rsp+0xc],sil       ; 记录 +0x0c = u8（TimeMode 判别值，见下）
    /// 463212  lea  rax,[r13+0x32]               ; r13 = 0x7fff…ffff ⇒ tag 0x8000…0031 = 49
    /// 46321d  call qword ptr [rip+…] slot 0x9bac80 -> 0x3d3530   ; GraphwarEventQueue::add_event
    /// 463223  inc  qword ptr [r12+0x10]         ; 归还队列 borrow_mut
    /// 46323b  xchg dword ptr [rbx],eax ; 46323d cmp eax,2 ; je 4632d9
    ///                                           ; Mutex::unlock（旧值 2 ⇒ 唤醒等待者）
    /// ```
    ///
    /// **结构发现（本轮新证）**：`[self+0x18]` 是 `Arc` 的 inner，而 `[inner+0x10]` 是
    /// **`std::sync::Mutex` 的 futex 状态**（`lock cmpxchg` 0→1、`xchg …; cmp 2; je` 是解锁侧）、
    /// `[inner+0x14]` 是它的 **poison 字节** ⇒ **`GraphwarTurnManager` 的数据是
    /// `Arc<Mutex<TurnData>>`**，`TurnData` 从 `inner+0x18` 起。这同时解释了
    /// 本文件既有的两个观测：`set_turn_mode` 的 `[r14+0x70]` = `TurnData+0x58`、
    /// 以及本函数的 `[r14+0x38]/[r14+0x3c]` = `TurnData+0x20/+0x24`
    /// （正好紧接 `current`（`TurnData+0x18`，8 字节）之后）。
    ///
    /// payload 的 u8 是 `((!arg1)&1)*4+1` —— 只吃 `arg1` 的**最低位**：奇 ⇒ **1**、偶 ⇒ **5**。
    /// 按 [`TimeMode`] 的判别值读就是 `Timer1m`(1) / `TimerInf`(5)（**推断**：
    /// 没有符号或字符串直接把这一格钉到 `time_mode`；但 `timer_on != 0 ⇒ 有截止 tick、
    /// 否则 tick 记 0` 这条与 `docs/07` 里 `TimerInf` 那档 `end_of_turn_tick = 0` 的
    /// 真报文样本一致）。
    ///
    /// 档位：**观测**（两个字段偏移 / tag 49 / payload 两格 / Mutex 四段全部逐条可指）。
    pub fn set_end_of_turn_tick(&mut self, timer_on: u32, tick: u32) {
        // 0x463170 本函数起点；FDE 0x463170..0x463339
        self.end_of_turn_timer = timer_on; // 0x4631be → TurnData+0x20
        self.end_of_turn_tick = tick; // 0x4631c2 → TurnData+0x24
        self.outbox.push(Event::EndOfTurnInfo); // 0x463212 tag 49 / 0x46321d add_event
    }

    /// 上一次 [`GraphwarTurnManager::set_end_of_turn_tick`] 要发的 `EndOfTurnInfo` 载荷：
    /// `(end_of_turn_tick, time_mode)`。
    ///
    /// 两个格子都按指令算（`0x4631fe`–`0x46320d`），不是我方猜的：
    /// `end_of_turn_tick = if timer_on != 0 { tick } else { 0 }`、
    /// `time_mode = ((!timer_on)&1)*4+1`（1 或 5）。
    pub fn end_of_turn_payload(&self) -> (u32, u8) {
        let tick = if self.end_of_turn_timer != 0 { self.end_of_turn_tick } else { 0 };
        // 0x4631e0 not / 0x4631e3 and,1 / 0x4631e7 shl,2 / 0x4631eb inc
        let mode = ((!self.end_of_turn_timer) & 1) * 4 + 1;
        (tick, mode as u8)
    }

    /// 读取当前回合截止 tick（定时模式开启时返回 `Some(tick)`，无限时模式返回 `None`）。
    pub fn get_end_of_turn_tick(&self) -> Option<u32> {
        let (tick, mode) = self.end_of_turn_payload();
        (mode == 1).then_some(tick)
    }

    /// 玩家**出场序表**（`TurnData[+0x8]/[+0x10]`，只由 [`GraphwarTurnManager::set_turn`] 追加）。
    pub fn turn_order(&self) -> &[i64] {
        &self.order
    }

    /// 当前玩家游标指向谁（`TurnData[+0x18]` 那一格 `order[current]`）；表空 ⇒ `None`。
    pub fn current_player(&self) -> Option<i64> {
        self.order.get(self.current).copied()
    }

    /// 顺序支需要的那份状态**齐不齐**（模式 = 顺序 **且** 游标指得到一个玩家）。
    ///
    /// `false` 有两种可能：① 现在是同时回合；② 顺序回合但没人 `set_turn` 过
    /// （`order` 空 / 游标越界）—— 后者就是回落开关起作用的那条路径。
    pub fn sequential_state_available(&self) -> bool {
        self.mode.is_sequential() && self.current_player().is_some()
    }

    /// 回落开关当前值（默认 `true`，见模块文档 §7.4）。
    pub fn sequential_fallback(&self) -> bool {
        self.sequential_fallback
    }

    /// 换回落开关（`false` = 逐字二进制：顺序支缺状态时返回空集）。
    pub fn with_sequential_fallback(mut self, on: bool) -> Self {
        self.sequential_fallback = on;
        self
    }

    /// 就地改回落开关，返回改完的值。
    pub fn set_sequential_fallback(&mut self, on: bool) -> bool {
        self.sequential_fallback = on;
        on
    }

    /// `GraphwarTurnData::set_turn`（x86 **`0x4638f0`**）：公告"这个玩家现在用这个士兵"。
    ///
    /// 这是**顺序支两个游标的唯一写者**（模块文档 §7.3）：
    ///
    /// 1. 玩家不在出场序表里 ⇒ 追加到表尾（`0x463997`/`0x46399f`）；在 ⇒ 取它那格；
    /// 2. **当前玩家游标 = 那个位置**（`0x463a7a` / `0x4639a3`，`TurnData[+0x18]`）；
    /// 3. `soldier_id == 0` ⇒ 把该玩家的**整条记录删掉**（`0x463a8b` → `HashMap::remove`
    ///    `0x486f20`），**出场序表里那一格不删**（观测：下游因此不对称）；
    ///    否则把士兵公告进该玩家的表（去重 + 游标，见 [`PlayerTurns::announce`]）；
    /// 4. 发一条 `TurnInfo{player_id, soldier_id}`（`0x463c09` tag `0x2b` = 43 + `add_event`）。
    ///
    /// ⚠️ 我方差异：二进制这条记录里**没有队伍**（队伍在 `player_manager` 里），本层把
    /// `team` 挂在同一条 [`PlayerEntry`] 上 ⇒ 未知玩家按 [`Team::One`] 建记录。
    /// 这不是证据，只是模型限制（模块文档 §7.4）。
    pub fn set_turn(&mut self, player_id: i64, soldier_id: i64) {
        // ① 出场序表：命中取位置，否则追加到表尾（0x463970 / 0x463997）
        let pos = match self.order.iter().position(|&id| id == player_id) {
            Some(i) => i,
            None => {
                self.order.push(player_id);
                self.order.len() - 1
            }
        };
        // ② 当前玩家游标 = 该位置（0x463a7a / 0x4639a3）
        self.current = pos;
        // ③ 士兵：0 ⇒ 整条记录删掉；否则公告（0x463a8b / 0x463ba0–0x463bd2）
        if soldier_id == SOLDIER_ID_NONE {
            self.players.remove(&player_id);
        } else {
            let entry = self.players.entry(player_id).or_insert_with(|| PlayerEntry {
                team: Team::One,
                turns: PlayerTurns::new(Vec::new()),
            });
            entry.turns.announce(soldier_id);
        }
        // ④ 发 TurnInfo{player_id, soldier_id}（0x463c09–0x463c17）
        self.outbox.push(Event::TurnInfo);
    }

    /// `GraphwarTurnData::get_current_turn_players`（x86 `0x4627c0`）：本回合**玩家 id** 集合。
    ///
    /// 二进制按 `TurnData[+0x58]` 分两支（`观测`）：
    ///
    /// * **`== 0`（顺序回合，`0x462846`–`0x46286f`）**：**单元素** = 出场序表
    ///   `[+0x8]/[+0x10]` 的第 `[+0x18]`（当前玩家游标）个。表空 ⇒ 空 `Vec`（`0x46284d je`）。
    /// * **`!= 0`（同时回合，`0x4627e9`–`0x462844`）**：玩家表（HashMap）的**全部键**
    ///   （collect 适配器 `0x46282c call 0x3c03b0`，取键在 `0x3c0484`）。
    ///
    /// 顺序支缺状态（没人 `set_turn` 过）时本层按 [`GraphwarTurnManager::sequential_fallback`]
    /// 决定回落（默认回落到同时支全集）——原版那里是**空集**。模块文档 §7.4。
    pub fn get_current_turn_players(&self) -> Vec<i64> {
        if !self.mode.is_sequential() {
            return self.players.keys().copied().collect();
        }
        if let Some(current) = self.current_player() {
            // 照二进制：单个元素，**不**检查它还在不在玩家表里（删记录后仍在出场序表）
            return vec![current];
        }
        if self.sequential_fallback {
            self.players.keys().copied().collect()
        } else {
            Vec::new()
        }
    }

    /// `GraphwarTurnData::get_current_turn_soldiers`（x86 `0x4628d0`）：本回合**士兵 id** 集合。
    ///
    /// * **同时回合那一支（`0x46290b`–`0x4629d3`）**：遍历玩家表，每个 entry 取 `soldiers[cursor]`
    ///   （`0x4629bc mov ebx,[rax+rdi*4]`，`rdi` = `[entry-8]` 的游标），空 `Vec` 跳过
    ///   （`0x46299f test rsi,rsi / je`）⇒ 每个玩家最多一个，与 [`PlayerTurns::current`] 同义。
    /// * **顺序回合那一支（`0x4629de`–`0x462ab4`）**：先取当前玩家，再在玩家表里查它
    ///   （`0x462a6d`），然后取它 `soldiers[cursor]`。查不到该玩家 ⇒ **空 `Vec`**
    ///   （删记录那条路径，§7.3 第 3 条）——**不**回落到别的玩家。
    pub fn get_current_turn_soldiers(&self) -> Vec<i64> {
        if !self.mode.is_sequential() {
            return self.players.values().filter_map(|entry| entry.turns.current()).collect();
        }
        if let Some(current) = self.current_player() {
            return self
                .players
                .get(&current)
                .and_then(|entry| entry.turns.current())
                .into_iter()
                .collect();
        }
        if self.sequential_fallback {
            self.players.values().filter_map(|entry| entry.turns.current()).collect()
        } else {
            Vec::new()
        }
    }

    /// `GraphwarTurnManager::is_on_turn`（x86 **`0x462b50`**，FDE `0x462b50..0x462c07`；
    /// 调用点：`EntityDrawer::draw` 的 `0x4b31ac`）。
    ///
    /// **判据 = `id ∈ get_current_turn_soldiers() ∪ get_current_turn_players()`**（`观测`）：
    /// 先查 soldiers（`0x462b64` 取、`0x462b85` 比），不中再查 players（`0x462bac` 取、
    /// `0x462bd5` 比），命中返回 `1`，都不中返回 `0`（`0x462bfe xor ebx,ebx`）。
    ///
    /// ⚠️ 语义**不是**"当前回合方"，也**不是**"本回合已开火"：同时回合下**所有登记玩家**与
    /// **每个玩家的当前士兵**都为真；顺序回合下只有**当前玩家 + 它当前那个士兵**为真
    /// （任务 50 已按二进制建模，含 `+0x58` 模式；见模块文档 §7）。
    ///
    /// 实例 id 域：二进制参数是 `u32`（`esi`），本层实体 id 是 `i64`；调用方负责域转换
    /// （`EntityDrawer` 侧按 `u32` 转换，越界 = 不通过）。
    pub fn is_on_turn(&self, entity_id: i64) -> bool {
        // 顺序照二进制：先 soldiers（0x462b64），再 players（0x462bac）。
        if self.get_current_turn_soldiers().iter().any(|&id| id == entity_id) {
            return true;
        }
        self.get_current_turn_players().iter().any(|&id| id == entity_id)
    }

    /// 直接推进该玩家的游标（不产生判决）。未知玩家返回 `None`。
    pub fn next_shooter(&mut self, player_id: i64, state: impl Fn(i64) -> u8) -> Option<i64> {
        self.players.get_mut(&player_id)?.turns.next_shooter_by_state(state)
    }

    /// 本回合轮到 `player_id`：决定"发不发 `TurnInfo`、发给谁、朝哪边"。
    ///
    /// * `state`：`life_manager` 的状态字节（`& 1` 为真才算活，`docs/98` §1.3）；
    /// * `timed_out`：回合是否超时。**用户口述**"超时 = 跳过该玩家"，未独立验证，
    ///   且**不推进游标**（见模块注释 §4）。
    ///
    /// 注意：它**不**产生 `FunctionFire`。全灭时 `soldier_id = 0`，真游戏也没有
    /// `FunctionFire`（`docs/98` §1.4）。
    pub fn begin_turn(
        &mut self,
        player_id: i64,
        state: impl Fn(i64) -> u8,
        timed_out: bool,
    ) -> TurnDecision {
        let policy = self.empty_roster;
        let Some(entry) = self.players.get_mut(&player_id) else {
            return TurnDecision::Skip { player_id, reason: SkipReason::UnknownPlayer };
        };
        let flip = entry.team.flip();
        // 超时分支（用户口述）：连射手都不选，游标原地不动。
        if timed_out {
            return TurnDecision::Skip { player_id, reason: SkipReason::TurnTimeout };
        }
        match entry.turns.next_shooter_by_state(state) {
            Some(soldier_id) => {
                self.outbox.push(Event::TurnInfo);
                TurnDecision::Announce { player_id, soldier_id, flip }
            }
            None => match policy {
                // 观测（0x463fd0）：空表也发 {player, 0}。
                EmptyRoster::AnnounceZero => {
                    self.outbox.push(Event::TurnInfo);
                    TurnDecision::Announce { player_id, soldier_id: SOLDIER_ID_NONE, flip }
                }
                EmptyRoster::Skip => TurnDecision::Skip { player_id, reason: SkipReason::NoSoldiers },
            },
        }
    }
}

/// 把 [`LifeState`] 适配成"状态字节查询"。
///
/// 表里没有记录时返回 [`MISSING_STATE`]（= 2，`0x454950` 查不到时的返回值），
/// 于是它和"死"一样不可开火（`docs/98` §1.3）。
pub fn life_state_of(life: &LifeState) -> impl Fn(i64) -> u8 + '_ {
    move |soldier_id: i64| {
        match u32::try_from(soldier_id).ok().and_then(|id| life.status(id)) {
            Some(Status::Alive) => 1,
            Some(Status::Dead) => 0,
            None => MISSING_STATE,
        }
    }
}

// ---------------------------------------------------------------------------
// 同时回合制的**收集阶段**（`docs/141` §1）
// ---------------------------------------------------------------------------

/// 一次提交的受理结果。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SubmitResult {
    /// 收下了。
    Accepted,
    /// 这个人已经交过，后交的被丢弃（一人一发，`docs/86`：一回合一个士兵只出一次手）。
    Duplicate,
    /// 这个人不在这回合的公告里（没上场 / 全灭 / 记错 id）。
    NotExpected,
    /// 这一轮已经结算过了，不再受理。
    Closed,
}

/// 同时回合制的**收集阶段**：攒齐"本回合每个能开火的玩家各一发"，或超时。
///
/// 为什么需要它：`SequentialTurns` 一回合只有一发，轮转给出射手后**立刻**就能结算；
/// `SimultaneousTurns` 一回合是 **N 发一个事务**（130 个真回放批，2~8 发），必须先把
/// 提交攒起来。`docs/141` §1 把这一段拆成"收集 / 结算 / 广播"三阶段，这里只负责第一段：
/// **它不碰几何、不碰报文**，所以可以单独测。
///
/// 顺序语义（`观测`，`docs/141` §4，130/130 批）：
///
/// > 批内射击者的顺序 = 本回合 `TurnInfo` 的**公告顺序**，取"实际提交了函数"的那些。
///
/// 所以 [`RoundCollection::resolve`] 按**公告顺序**交还，而不是按提交到达顺序 ——
/// 后者是网络竞态（B 类），前者是输入决定的。公告顺序本身来自 `turn_manager`
/// 遍历玩家表（HashMap 迭代序，`docs/113` 的 A 类），本类型**照抄调用方给的顺序**。
pub struct RoundCollection<T> {
    /// 本回合的公告顺序（`TurnInfo` 里 `soldier_id != 0` 的那些玩家，按公告先后）。
    announced: Vec<i64>,
    /// 已收到的提交，键 = `player_id`。
    got: std::collections::BTreeMap<i64, T>,
    /// 回合截止 tick（`EndOfTurnInfo.end_of_turn_tick`）。`None` = 不计时。
    ///
    /// ⚠️ 真值里这个字段实测恒为 **0**（`EndOfTurnInfo{end_of_turn_tick:0, time_mode:"TimerInf"}`
    /// 在 `1793884702` 的每一回合都是 0），而 60Hz tick 在回合开始时就已上万 ——
    /// 所以**不能用它当截止**。本结构的 `deadline` 是调用方给的**墙钟/tick 预算**，
    /// 与那个字段无关。超时语义只做过"用户口述"级别的核对（模块注释 §4）。
    deadline: Option<i64>,
    closed: bool,
}

impl<T> RoundCollection<T> {
    /// `announced` = 本回合拿到 `TurnInfo{player_id, soldier_id != 0}` 的玩家，**按公告顺序**。
    pub fn new(announced: impl IntoIterator<Item = i64>, deadline: Option<i64>) -> Self {
        RoundCollection {
            announced: announced.into_iter().collect(),
            got: std::collections::BTreeMap::new(),
            deadline,
            closed: false,
        }
    }

    /// 本回合在等谁（公告顺序）。
    pub fn announced(&self) -> &[i64] {
        &self.announced
    }

    /// 还没交的玩家（公告顺序）。
    pub fn waiting_on(&self) -> Vec<i64> {
        self.announced
            .iter()
            .copied()
            .filter(|p| !self.got.contains_key(p))
            .collect()
    }

    /// 已经交了几发。
    pub fn len(&self) -> usize {
        self.got.len()
    }

    pub fn is_empty(&self) -> bool {
        self.got.is_empty()
    }

    /// 收一发。
    pub fn submit(&mut self, player_id: i64, value: T) -> SubmitResult {
        if self.closed {
            return SubmitResult::Closed;
        }
        if !self.announced.contains(&player_id) {
            return SubmitResult::NotExpected;
        }
        if self.got.contains_key(&player_id) {
            return SubmitResult::Duplicate;
        }
        self.got.insert(player_id, value);
        SubmitResult::Accepted
    }

    /// 都交了？（空公告时算"齐了"，因为没人在等。）
    pub fn is_complete(&self) -> bool {
        self.announced.iter().all(|p| self.got.contains_key(p))
    }

    /// 到点了吗。
    ///
    /// 判据出处（**逐位**，`docs/06-verification.md` (6-148) P1-1/P1-2）：`Match::handle_tick`（x86 **`0x470840`**）
    /// 的 ②段 `0x4709dc cmp ebp,edx` + `0x4709de jb`（**无符号**"<"⇒ 跳过）⇒
    /// 触发条件是 **`now_tick >= end_of_turn_tick`**，不是 `>`。
    /// `timer_inf` 那档（原版 `get_end_of_turn_tick` 返回 `None`，线上 `end_of_turn_tick = 0`）
    /// 在这里就是 `deadline = None` ⇒ 恒 `false`。
    pub fn expired(&self, now_tick: i64) -> bool {
        matches!(self.deadline, Some(d) if now_tick >= d)
    }

    /// 本轮的截止 tick（`None` = 不计时）。给接线层读，判据仍只在 [`Self::expired`] 里。
    pub fn deadline(&self) -> Option<i64> {
        self.deadline
    }

    /// 现在该不该结算：**攒齐**或**超时**，二者之一。
    ///
    /// 两者都没有 ⇒ 继续等。这就是"等所有存活玩家提交（或超时）"的全部逻辑。
    /// 已经 [`RoundCollection::close`] 过的轮次不再要求结算（调用方已经收走了）。
    pub fn should_resolve(&self, now_tick: i64) -> bool {
        !self.closed && (self.is_complete() || self.expired(now_tick))
    }

    /// 提前关掉这一轮（例如对局结束 / 被外部取消）。之后 [`RoundCollection::submit`]
    /// 返回 [`SubmitResult::Closed`]，[`RoundCollection::should_resolve`] 恒 `false`。
    pub fn close(&mut self) {
        self.closed = true;
    }

    /// 这一轮关掉了吗。
    pub fn is_closed(&self) -> bool {
        self.closed
    }

    /// 结束收集，按**公告顺序**交还本回合真正提交了的那些（`(player_id, value)`）。
    ///
    /// 没交的玩家**不出现在返回值里** —— 真回放里正是这样：`TurnInfo` 公告了 3 个人、
    /// 结算批只有 2 发（`docs/141` §4 的 9 个反例，全部由"公告了但没交"造成）。
    pub fn resolve(mut self) -> Vec<(i64, T)> {
        self.closed = true;
        let mut out = Vec::with_capacity(self.got.len());
        for p in &self.announced {
            if let Some(v) = self.got.remove(p) {
                out.push((*p, v));
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

    // ===================================================================
    // `RoundCollection` 的**超时兜底**（`docs/06-verification.md` (6-150)，P1-1…P1-6）
    //
    // 判据出处（逐位）：`Match::handle_tick`（x86 **0x470840**）第二段
    //   0x4709ce  call 0x462ec0              ; GraphwarTurnManager::get_end_of_turn_tick → Option<u32>
    //   0x4709d7  cmp  eax, 1 / jne          ; None（TimerInf）⇒ 不结算
    //   0x4709dc  cmp  ebp, edx              ; now_tick vs end_of_turn_tick
    //   0x4709de  jb   0x4709f1              ; now < end ⇒ 跳过 ⇒ **continue ⇔ now >= end**
    //   0x4709e0  cmp  byte [rbx+0x11c], 0 / je   ; "有人在等"
    //   0x4709ec  call 0x470eb0              ; fire_functions ⇒ 按**已提交的**结算
    // ⇒ `expired` 的边界必须是 `now_tick >= deadline`（**不是** `>`）；
    //   `None`（TimerInf 档）恒不超时 —— 这也是原版"无限时档没有倒计时"的另一面。
    // ===================================================================

    /// `P1-2`：边界是 `>=`，不是 `>`。到点的那一 tick 就为真。
    #[test]
    fn expired_fires_exactly_on_the_deadline_tick() {
        let rc: RoundCollection<i64> = RoundCollection::new(vec![1, 2], Some(100));
        assert!(!rc.expired(99), "未到点（end-1）⇒ false");
        assert!(rc.expired(100), "到点（== end，0x4709de 的 jb 不跳）⇒ true");
        assert!(rc.expired(101), "过点 ⇒ true");
        assert_eq!(rc.deadline(), Some(100));
    }

    /// `P4-2`/`P1-1` 的 `None` 支：`TimerInf` 档（原版 `get_end_of_turn_tick` 给 `None`）
    /// ⇒ 永远不超时（`0x4709d7 cmp eax,1 / jne` 跳过）。
    #[test]
    fn no_deadline_never_expires() {
        let rc: RoundCollection<i64> = RoundCollection::new(vec![1, 2], None);
        assert!(!rc.expired(0));
        assert!(!rc.expired(i64::MAX), "没有截止 ⇒ 任何 now_tick 都不超时");
        assert_eq!(rc.deadline(), None);
    }

    /// `P1-5` 第 3 条（**反面对照**）：`deadline = None` 且有人不交 ⇒ **永远等下去**。
    ///
    /// 这就是 `docs/06-verification.md` (6-144.6) #1 说的"死锁"：我方 `round_open()` 改前传 `deadline = None`，
    /// 所以一旦把 P25 的公告集合（玩家表**全部键**，含全灭者）搬过来，这一轮就再也结算不了。
    /// 这个测试**故意**把死锁钉成可复现的事实，不是测"正确行为"。
    #[test]
    fn without_a_deadline_a_silent_player_deadlocks_the_round() {
        let mut rc: RoundCollection<i64> = RoundCollection::new(vec![1, 2], None);
        assert_eq!(rc.submit(1, 10), SubmitResult::Accepted);
        // 2 号玩家（全灭 / 掉线 / P25 搬过来之后的死者）一直不交：
        for now in [0i64, 59, 60, 3_600, 86_400, i64::MAX / 2] {
            assert!(
                !rc.should_resolve(now),
                "没有 deadline ⇒ now={now} 时仍不能结算（这就是死锁）"
            );
            assert_eq!(rc.waiting_on(), vec![2]);
        }
    }

    /// `P1-5` 第 4 条（**修好**）：同一个场景给了 deadline ⇒ 到点结算，且只交出实际提交的那一发。
    ///
    /// 与真回放同口径：`TurnInfo` 公告了 3 个人、结算批只有 2 发（`docs/141` §4 的 9 个反例
    /// 全由"公告了但没交"造成）⇒ `resolve()` **不补**没交的人。
    #[test]
    fn a_deadline_resolves_the_round_with_only_what_was_submitted() {
        let mut rc: RoundCollection<i64> = RoundCollection::new(vec![1, 2], Some(100));
        assert_eq!(rc.submit(1, 10), SubmitResult::Accepted);
        assert!(!rc.should_resolve(99), "还没到点、也没攒齐 ⇒ 继续等");
        assert!(rc.should_resolve(100), "到点 ⇒ 该结算（0x4709de 的 jb 不跳）");
        assert!(!rc.is_complete(), "不齐（2 号从没交）");
        let resolved = rc.resolve();
        assert_eq!(resolved, vec![(1, 10)], "只交出实际提交的；没交的人不补");
    }

    /// 攒齐仍然**立刻**结算（deadline 与否无关）：这是与改动前行为等价的保证。
    #[test]
    fn a_complete_round_resolves_before_the_deadline() {
        let mut rc: RoundCollection<i64> = RoundCollection::new(vec![1, 2], Some(100));
        rc.submit(1, 10);
        rc.submit(2, 20);
        assert!(rc.should_resolve(0), "攒齐 ⇒ 立刻结算，与 deadline 无关");
        assert_eq!(rc.resolve(), vec![(1, 10), (2, 20)], "顺序 = 公告顺序，不是到达顺序");
    }

    /// `P1-1` ④（`0x4709e0 cmp byte [rbx+0x11c],0 / je`）在收集阶段的对偶：
    /// 关掉（结算过 / 换局）的轮次**不再要求结算**，即使 now 早已过点。
    #[test]
    fn a_closed_round_never_asks_to_resolve() {
        let mut rc: RoundCollection<i64> = RoundCollection::new(vec![1], Some(1));
        rc.close();
        assert!(!rc.should_resolve(1_000_000));
        assert!(rc.expired(1_000_000), "closed 只管 should_resolve；expired 仍是纯时钟判据");
        assert_eq!(rc.submit(1, 1), SubmitResult::Closed);
    }

    // ===================================================================
    // T73 真值表：`fixtures/test_expectation_truth4.tsv` 的 `T/*` 段
    // （生成器 `tools/gen_test_expectations4.py --section turns`，`--check` 可复算）
    //
    // 真值来源 = **冻结语料 401 份回放快照**（403 条目 = 401 回放 + MANIFEST + SHA256SUMS；
    // 逐份 sha256 见 `fixtures/guardrails.json` 的 `corpus.files`）。扫描口径：
    //   * 士兵表 = `SoldierInfo` 的**首见顺序去重**（同一 soldier 的重复注册不算两个兵）；
    //   * 生命表 = `LifeInfo{alive}` + `EntityRemoved` + `RemoveTeam`（**玩家不算生命表实体**，
    //     T64 §115.5 踩过：把玩家算进去会把对战局全判成有人）；
    //   * 逐条 `TurnInfo` 判「该玩家的士兵此刻有几个还活着」。
    // ===================================================================
    const TRUTH4: &str = include_str!("../fixtures/test_expectation_truth4.tsv");

    fn truth4(section: &str, key: &str) -> &'static str {
        for line in TRUTH4.lines() {
            let mut it = line.split('\t');
            if it.next() == Some(section) && it.next() == Some(key) {
                return it.next().unwrap_or("");
            }
        }
        panic!("truth4 里没有 {section}/{key}")
    }

    fn truth4_usize(section: &str, key: &str) -> usize {
        truth4(section, key).parse().unwrap_or_else(|_| panic!("{section}/{key} 不是整数"))
    }

    /// 把 `file:tick:player:count[:ids]` 的分号列表拆成字段元组。
    fn truth4_rows(section: &str, key: &str) -> Vec<Vec<String>> {
        truth4(section, key)
            .split(';')
            .filter(|s| !s.is_empty())
            .map(|row| row.split(':').map(str::to_string).collect())
            .collect()
    }

    /// 用"活着的士兵集合"造状态字节查询：集合里是 1，不在里面是 0（死）。
    fn alive_set(ids: &[i64]) -> impl Fn(i64) -> u8 + '_ {
        let set: BTreeSet<i64> = ids.iter().copied().collect();
        move |id: i64| u8::from(set.contains(&id))
    }

    /// 一直活着。
    fn all_alive(_: i64) -> u8 {
        1
    }

    // -----------------------------------------------------------------------
    // ① 轮转顺序：先自增再取
    // -----------------------------------------------------------------------

    /// **游标先自增**（首取 `soldiers[1]`）—— 真值 = 冻结语料里两个真实的全活轮转。
    ///
    /// ## 真值来源（观测，冻结语料）
    ///
    /// ① `.reference/replays/gw2-replays-snapshot/replays/1782764906`
    ///    （sha256 **`d01bb2fee997fda2fb36734e5fe502d010f38d5f874d6b131f971e7268fedb4d`**）
    ///    玩家 **5272**：`SoldierInfo` 首见顺序 = `[5274, 5273]`；
    ///    之后该玩家的 `TurnInfo.soldier_id` 依次是
    ///    **`5273`(tick 27265) → `5274`(28684) → `5273`(30452) → `5274`(32192) → `5273`(37965) → `5274`(41407)**，
    ///    这 6 次之间没有任何 5273/5274 的 `LifeInfo{alive:false}` ⇒ 全程两人都活。
    ///    首取是**下标 1**（5273），不是下标 0 ⇒ 游标先自增。
    /// ② `…/1782673653`（sha256
    ///    **`d5845e4f9bac8ddc3c2ef745b4696176348b73ef5196793c6bd19cf30428b597`**）玩家 401164：
    ///    首见 `[401165, 401166]`，`TurnInfo` 依次 `401166`(18356) → `401165`(25373) → `401166`(30265)
    ///    → `401165`(34220) → … 同样是"首取下标 1"。
    ///
    /// 复算：`.reference/venv/bin/python tools/replay_state.py <快照>/1782764906 --index 0`
    /// 加 `grep -o '"TurnInfo":{[^}]*}' <快照>/1782764906`。
    /// 改前这里是自造的 `[10,20,30]`，期望值只能由我方实现给出。
    #[test]
    fn cursor_increments_before_reading() {
        // ① 1782764906 / 玩家 5272：两人全活，6 次严格交替
        let mut p = PlayerTurns::new(vec![5274, 5273]);
        assert_eq!(p.index(), 0, "初值 0（从没被写过的游标）");
        let mut got = Vec::new();
        for _ in 0..6 {
            got.push(p.next_shooter_by_state(all_alive).unwrap());
        }
        assert_eq!(got, vec![5273, 5274, 5273, 5274, 5273, 5274], "真回放 1782764906 的 TurnInfo 序列");
        assert_eq!(p.index(), 0, "6 次取完游标回到 0（2 人轮转，偶数次）");

        // ② 1782673653 / 玩家 401164：另一局同一结论
        let mut q = PlayerTurns::new(vec![401165, 401166]);
        let mut got2 = Vec::new();
        for _ in 0..4 {
            got2.push(q.next_shooter_by_state(all_alive).unwrap());
        }
        assert_eq!(got2, vec![401166, 401165, 401166, 401165], "真回放 1782673653 的 TurnInfo 序列");
    }

    /// 游标初值 + **跳过阵亡 + 回绕** —— 真值 = 冻结语料里一个真实的 5 兵轮转。
    ///
    /// ## 真值来源（观测，冻结语料）
    ///
    /// `…/1782673653`（sha256 `d5845e4f…`，同上）玩家 **401060**：
    /// `SoldierInfo` 首见顺序 = `[401153, 401061, 401062, 401152, 401154]`；
    /// `TurnInfo.soldier_id` 依次 **`401061`(22128) → `401062`(29305) → `401152`(31835)
    /// → `401153`(38258) → `401062`(45505) → `401152`(51364)**，
    /// 期间 `LifeInfo{alive:false}` 的时点：`401154`@31273、`401061`@45195。
    ///
    /// ⇒ 第 4 发（38258）时下标 4 的 401154 已死 ⇒ 跳过并**回绕到下标 0** 取 401153；
    /// 第 5 发（45505）时下标 1 的 401061 已死 ⇒ 再跳到下标 2 取 401062。
    /// 这两步同时钉住"先自增"、"跳过阵亡"、"按 len 回绕"三件事。
    ///
    /// `with_index` 本身是我方脚手架（`docs/98` §6-B：初值未定），只保留一条算术自校。
    #[test]
    fn explicit_initial_cursor_is_honoured() {
        // 脚手架语义自校：给定初值 2 时首取 (2+1)%3 = 0
        let mut p = PlayerTurns::with_index(vec![10, 20, 30], 2);
        assert_eq!(p.next_shooter_by_state(all_alive), Some(10), "(2+1)%3 = 0");

        // ★ 真值：1782673653 / 玩家 401060 的 5 兵轮转（含跳过阵亡 + 回绕）
        let mut q = PlayerTurns::new(vec![401153, 401061, 401062, 401152, 401154]);
        let alive_all = [401153, 401061, 401062, 401152, 401154];
        let live_before_4th = [401153, 401061, 401062, 401152]; // 401154 死于 tick 31273
        let live_before_5th = [401153, 401062, 401152]; // 401061 死于 tick 45195
        let got = |t: &mut PlayerTurns, alive: &[i64]| t.next_shooter_by_state(alive_set(alive)).unwrap();
        // 第 1~3 发：全员活
        assert_eq!(got(&mut q, &alive_all), 401061, "真回放第 1 发（tick 22128）");
        assert_eq!(got(&mut q, &alive_all), 401062, "真回放第 2 发（tick 29305）");
        assert_eq!(got(&mut q, &alive_all), 401152, "真回放第 3 发（tick 31835）");
        // 第 4 发：下标 4 的 401154 已死 ⇒ 回绕到下标 0
        assert_eq!(got(&mut q, &live_before_4th), 401153, "真回放第 4 发（tick 38258，跨过死者回绕）");
        // 第 5 发：下标 1 的 401061 已死 ⇒ 跳到下标 2
        assert_eq!(got(&mut q, &live_before_5th), 401062, "真回放第 5 发（tick 45505，跳过刚死的 401061）");
        // 第 6 发：仍取 401152
        assert_eq!(got(&mut q, &live_before_5th), 401152, "真回放第 6 发（tick 51364）");
    }

    // -----------------------------------------------------------------------
    // ② 跳过死人：三局 replay 原样复刻（docs/98 §2）
    // -----------------------------------------------------------------------

    /// `1782763805` 玩家 7443（HAL）：士兵 `[7444..7448]`，实际 `7445 → 7448 → 7444`。
    #[test]
    fn replay_1782763805_player_7443_rotation() {
        let mut p = PlayerTurns::new(vec![7444, 7445, 7446, 7447, 7448]);
        let mut got = Vec::new();
        for _ in 0..3 {
            got.push(p.next_shooter_by_state(alive_set(&[7444, 7445, 7448])).unwrap());
        }
        assert_eq!(got, vec![7445, 7448, 7444], "2 与 3 号已死，应被跳过");
    }

    /// `1793884702` 玩家 1053：士兵 `[1083,1054,1055,1084,1085]`，实际 `1054 → 1055 → 1085 → 1083`。
    #[test]
    fn replay_1793884702_player_1053_rotation() {
        let mut p = PlayerTurns::new(vec![1083, 1054, 1055, 1084, 1085]);
        let mut got = Vec::new();
        for _ in 0..4 {
            got.push(p.next_shooter_by_state(alive_set(&[1083, 1054, 1055, 1085])).unwrap());
        }
        assert_eq!(got, vec![1054, 1055, 1085, 1083], "1084 死后才轮到 1085，然后回绕");
    }

    /// `1793874543` 玩家 621（只剩两个活人）：严格交替 7 次。
    ///
    /// 注意这一局的 `alive` 是**会变的**：第 4 发之前 623 也阵亡了
    /// （`docs/98` §2.3 的预测里 1 号位已经是死人），之后只剩 627 / 628。
    #[test]
    fn replay_1793874543_player_621_alternates() {
        let mut p = PlayerTurns::new(vec![622, 623, 627, 629, 628]);
        let mut alive: Vec<i64> = vec![623, 627, 628];
        let expected = [623, 627, 628, 627, 628, 627, 628, 627];
        for (i, expect) in expected.iter().enumerate() {
            if i == 3 {
                alive.retain(|id| *id != 623); // 623 在这一发之前已死
            }
            assert_eq!(p.next_shooter_by_state(alive_set(&alive)), Some(*expect), "第 {i} 发");
        }
    }

    // -----------------------------------------------------------------------
    // ③ 全灭 → Some(0)（与 None 不同）
    // -----------------------------------------------------------------------

    /// 试满 `len` 次仍无活人 ⇒ `Some(0)`；且再次调用还是 `Some(0)`（游标回到原点）。
    #[test]
    fn all_dead_returns_some_zero() {
        // ── 真值（T73 / 计划 C01，观测·冻结语料）────────────────────────────
        // 1494 条 `TurnInfo` 里 **23 条** `soldier_id == 0`；其中 **20 条**是该玩家有
        // 士兵（2–5 个）而**发帧那一刻全死**（6 份回放）。下面直接用真 replay 里的
        // 士兵表（首见顺序）驱动我方 `PlayerTurns`。
        assert_eq!(truth4_usize("T", "turninfo_frames"), 1494, "语料 TurnInfo 帧数变了");
        assert_eq!(truth4_usize("T", "soldier_zero_frames"), 23, "soldier_id=0 帧数变了");
        assert_eq!(truth4_usize("T", "soldier_zero_all_dead"), 20);
        assert_eq!(truth4_usize("T", "soldier_zero_empty_roster"), 3);

        let rows = truth4_rows("T", "soldier_zero_all_dead_list");
        assert_eq!(rows.len(), 20, "全灭明细行数应与计数一致");
        let dead = alive_set(&[]);
        for row in &rows {
            // file:tick:player:n:ids
            let (file, tick, player, ids) = (&row[0], &row[1], &row[2], &row[4]);
            let soldiers: Vec<i64> = ids.split(',').map(|x| x.parse().expect("士兵 id")).collect();
            assert_eq!(soldiers.len(), row[3].parse::<usize>().expect("士兵数"), "{file}:{tick}");
            let mut p = PlayerTurns::new(soldiers.clone());
            // 真 replay 那一刻广播的就是 soldier_id = 0 ⇒ 我方必须也返回 Some(0)
            assert_eq!(p.next_shooter_by_state(&dead), Some(SOLDIER_ID_NONE),
                       "真回放 {file} tick {tick} 玩家 {player} 全灭时应广播 soldier_id = 0");
            // 再取一次仍然是 0（游标试满 len 次后回到起点）
            assert_eq!(p.next_shooter_by_state(&dead), Some(SOLDIER_ID_NONE));
            assert_eq!(p.index(), 0, "试满 len 次后游标回到起点");
        }

        // 算术自校（1 个兵、3 个兵）：语义与上面一致
        let mut p = PlayerTurns::new(vec![7, 8, 9]);
        assert_eq!(p.next_shooter_by_state(&dead), Some(SOLDIER_ID_NONE));
    }

    /// `Some(0)` 与 `None` 的**协议后果**不同：前者发 `TurnInfo{0}`，后者不发。
    ///
    /// ## 真值来源（T73 / 计划 C02，观测·冻结语料）
    ///
    /// 「空士兵表时到底发不发 0」原先只有两个来源打架：`docs/98` §7 伪代码的**注释**
    /// （`if n == 0 { return None }  // 不发 TurnInfo`）vs 指令 `0x463f2f` 的 `je 0x463fd0`
    /// （与"全灭"共用同一个发 0 的块）。语料给了第三方裁决：
    ///
    /// 401 份回放里有 **3 帧** `soldier_id == 0` 的玩家**从来没有任何 `SoldierInfo`**
    /// （`1793883985/405`、`1793884702/1038`、`1793884817/1038`）⇒ **空队也广播 0**，
    /// 默认策略 [`EmptyRoster::AnnounceZero`] 由「推断」升到**观测**。
    /// [`EmptyRoster::Skip`] 仍保留（给"按 §7 字面"的调用方），但语料里**没有它的对应物**。
    #[test]
    fn some_zero_broadcasts_but_none_does_not() {
        // 全灭：Some(0) → 仍然广播
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(621, Team::One, vec![622, 623]);
        let dead = manager.begin_turn(621, alive_set(&[]), false);
        assert_eq!(dead, TurnDecision::Announce { player_id: 621, soldier_id: 0, flip: false });
        assert_eq!(dead.broadcast(), Some((621, 0)), "全灭仍要广播 soldier_id = 0");

        // 空表 + Skip 策略：None → 不广播
        let mut skip = GraphwarTurnManager::new().with_empty_roster(EmptyRoster::Skip);
        skip.add_player(621, Team::One, vec![]);
        let none = skip.begin_turn(621, alive_set(&[]), false);
        assert_eq!(none, TurnDecision::Skip { player_id: 621, reason: SkipReason::NoSoldiers });
        assert_eq!(none.broadcast(), None, "None 语义：不发 TurnInfo");

        // ★ 真值侧（语料）：空队玩家**照样收到** TurnInfo{soldier_id:0}
        let rows = truth4_rows("T", "soldier_zero_empty_roster_list");
        assert_eq!(rows.len(), truth4_usize("T", "soldier_zero_empty_roster"));
        assert_eq!(rows.len(), 3, "语料里空队玩家只有 3 例");
        for row in &rows {
            // file:tick:player
            let (file, tick, player) = (&row[0], &row[1], &row[2]);
            let pid: i64 = player.parse().expect("player id");
            let mut manager = GraphwarTurnManager::new(); // 默认策略 = AnnounceZero
            manager.add_player(pid, Team::One, vec![]); // 该玩家**没有**士兵（真 replay 就是这样）
            let d = manager.begin_turn(pid, alive_set(&[]), false);
            assert_eq!(
                d,
                TurnDecision::Announce { player_id: pid, soldier_id: 0, flip: false },
                "真回放 {file} tick {tick} 玩家 {player} 空队时仍然广播了 soldier_id = 0"
            );
            assert_eq!(d.broadcast(), Some((pid, 0)),
                       "空队也必须发 TurnInfo（真 replay 有这 3 帧）");
        }
    }

    // -----------------------------------------------------------------------
    // ④ 单士兵
    // -----------------------------------------------------------------------

    /// `len == 1`：`(0+1)%1 = 0`，永远是同一个人；死了就是全灭。
    ///
    /// ## 真值来源（T73 / 计划 C03，观测·冻结语料）
    ///
    /// 401 份回放里 `1793874543` 有 **6 个只带 1 个士兵的玩家**，他们的 `TurnInfo` 连发
    /// 6–9 次**全是同一个 `soldier_id`**（不交替、不回 0）⇒ "单士兵每回合都是同一个人"
    /// 是**观测**，不是我方算术自洽。
    #[test]
    fn single_soldier_is_taken_every_turn() {
        let rows = truth4_rows("T", "single_soldier_list");
        assert_eq!(rows.len(), truth4_usize("T", "single_soldier_players"));
        assert_eq!(rows.len(), 6, "语料里「单士兵且连发 ≥2 次」的玩家有 6 个");
        for row in &rows {
            // file:player:soldier:count
            let (file, player, sid, count) =
                (&row[0], &row[1], row[2].parse::<i64>().expect("soldier id"),
                 row[3].parse::<usize>().expect("连发次数"));
            let mut p = PlayerTurns::new(vec![sid]);
            for i in 0..count {
                assert_eq!(p.next_shooter_by_state(all_alive), Some(sid),
                           "真回放 {file} 玩家 {player} 第 {i} 发应还是 {sid}");
            }
            assert_eq!(p.index(), 0);
            // 死了就是全灭
            assert_eq!(p.next_shooter_by_state(alive_set(&[])), Some(SOLDIER_ID_NONE),
                       "真回放 {file} 的单士兵死了 ⇒ 广播 0");
            assert_eq!(p.len(), 1);
        }

        // 算术自校
        let mut p = PlayerTurns::new(vec![42]);
        assert_eq!(p.next_shooter_by_state(all_alive), Some(42));
        assert_eq!(p.next_shooter_by_state(alive_set(&[])), Some(SOLDIER_ID_NONE));
        assert_eq!(p.len(), 1);
    }

    // -----------------------------------------------------------------------
    // ⑤ 空队
    // -----------------------------------------------------------------------

    /// 空 `Vec`：原语返回 `None`（getter 没有"当前士兵"），不 panic、不推进。
    ///
    /// ## 口径（T73 / 计划 C04）：**getter 层是契约，广播层是观测**
    ///
    /// 两层必须分开看：
    /// * [`PlayerTurns::next_shooter`] / `next_shooter_by_state` 对空表返回 `None` ——
    ///   依据是 `0x4628d0` 的 getter（`docs/98` §1.4：不 push、返回"没有"），**指令级观测**，
    ///   但"空表"这个输入在语料里只以**广播层**形态出现 ⇒ 本条仍是**契约**；
    /// * **广播层**对空表的答案是**观测**：语料 3 帧 `TurnInfo{soldier_id:0}` 的玩家
    ///   从来没有 `SoldierInfo`（见 `some_zero_broadcasts_but_none_does_not`）。
    #[test]
    fn empty_roster_returns_none() {
        let mut p = PlayerTurns::new(vec![]);
        assert!(p.is_empty());
        assert_eq!(p.current(), None);
        assert_eq!(p.next_shooter_by_state(all_alive), None);
        assert_eq!(p.index(), 0, "空表不该改游标");

        // 广播层真值（语料）：空队玩家**确实收到了** TurnInfo{0} ⇒ 上层不要把它丢掉
        assert_eq!(truth4_usize("T", "soldier_zero_empty_roster"), 3,
                   "语料里空队玩家应恰好 3 例");
        assert_eq!(truth4_usize("T", "empty_roster_players"), 3,
                   "语料里「有 TurnInfo 但从来没有 SoldierInfo」的玩家应恰好 3 个");
    }

    /// 广播层：默认（`0x463fd0` 观测）空表也发 `soldier_id = 0`。
    #[test]
    fn empty_roster_announces_zero_by_default() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::Two, vec![]);
        assert_eq!(manager.empty_roster(), EmptyRoster::AnnounceZero);
        let d = manager.begin_turn(1, alive_set(&[]), false);
        assert_eq!(d, TurnDecision::Announce { player_id: 1, soldier_id: 0, flip: true });
        assert_eq!(d.broadcast(), Some((1, 0)));
    }

    /// 反过来显式选 `Skip` 也能拿到"不发"的语义。
    #[test]
    fn empty_roster_skip_does_not_broadcast() {
        let mut manager = GraphwarTurnManager::new().with_empty_roster(EmptyRoster::Skip);
        manager.add_player(1, Team::Two, vec![]);
        assert_eq!(manager.begin_turn(1, alive_set(&[]), false).broadcast(), None);
    }

    // -----------------------------------------------------------------------
    // ⑥ `is_on_turn`（任务 46；`0x462b50` = soldiers ∪ players）
    // -----------------------------------------------------------------------

    /// `0x462b50` 的判据是**两个集合的并集**：士兵 id 命中 `get_current_turn_soldiers`，
    /// 玩家 id 命中 `get_current_turn_players`（`0x462bac` 那一段）。
    #[test]
    fn is_on_turn_is_soldiers_union_players() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10, 11]);
        manager.add_player(2, Team::Two, vec![20]);
        assert_eq!(manager.get_current_turn_soldiers(), vec![10, 20], "每玩家取游标处那一个");
        assert_eq!(manager.get_current_turn_players(), vec![1, 2], "同时回合分支：玩家表全部键");
        assert!(manager.is_on_turn(10), "当前士兵 ⇒ 真");
        assert!(manager.is_on_turn(20));
        assert!(manager.is_on_turn(1), "玩家 id 也算（players 那一支）");
        assert!(manager.is_on_turn(2));
        assert!(!manager.is_on_turn(11), "同一玩家的**别的**士兵不在此列");
        assert!(!manager.is_on_turn(99), "两个集合都不中 ⇒ 假（0x462bfe）");
    }

    /// 读的是**当前游标**：游标一动，集合跟着动（不是初始表快照）。
    #[test]
    fn is_on_turn_follows_the_cursor() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10, 11, 12]);
        assert!(manager.is_on_turn(10) && !manager.is_on_turn(11));
        assert_eq!(manager.next_shooter(1, all_alive), Some(11));
        assert!(!manager.is_on_turn(10), "游标走了 ⇒ 上一个不再是当前士兵");
        assert!(manager.is_on_turn(11));
        assert_eq!(manager.get_current_turn_soldiers(), vec![11]);
    }

    /// 空玩家表 ⇒ 两个集合都空；空士兵表的玩家**玩家 id 仍为真**（players 分支取键）。
    #[test]
    fn empty_tables_make_is_on_turn_false_except_player_ids() {
        let empty = GraphwarTurnManager::new();
        assert!(empty.get_current_turn_players().is_empty());
        assert!(empty.get_current_turn_soldiers().is_empty());
        assert!(!empty.is_on_turn(1));

        let mut manager = GraphwarTurnManager::new();
        manager.add_player(7, Team::Two, vec![]);
        assert_eq!(manager.get_current_turn_players(), vec![7]);
        assert!(manager.get_current_turn_soldiers().is_empty(), "空 Vec 不 push（0x46299f）");
        assert!(manager.is_on_turn(7), "玩家 id 在 players 里就为真");
        assert!(!manager.is_on_turn(0), "0 是哨兵，从不在表里");
    }

    // -----------------------------------------------------------------------
    // ⑦ 回合模式 + 顺序支（任务 50；`+0x58`、`0x4628d0` 顺序支、`set_turn` 0x4638f0）
    // -----------------------------------------------------------------------

    /// `TurnData[+0x58]` 的初值是 `0` = `SequentialTurns`（`GraphwarTurnData::new`，模块文档 §7.1），
    /// 读它的是 `get_turn_mode`（`0x462c10`）。
    #[test]
    fn turn_mode_defaults_to_sequential_turns() {
        let manager = GraphwarTurnManager::new();
        assert_eq!(manager.get_turn_mode(), TurnMode::SequentialTurns);
        assert_eq!(manager.get_turn_mode().byte(), 0, "写进 +0x58 的那个字节");
        assert_eq!(TurnMode::SimultaneousTurns.byte(), 1);
        assert_eq!(TurnMode::from_byte(0), TurnMode::SequentialTurns);
        assert_eq!(TurnMode::from_byte(1), TurnMode::SimultaneousTurns);
        assert_eq!(TurnMode::from_byte(7), TurnMode::SimultaneousTurns, "二进制只判 == 0");
        assert_eq!(TurnMode::from_known_byte(2), None, "严格版只认 0/1");
    }

    /// `set_turn_mode`（`0x462d20`）：写字节 + 发一条 `TurnModeInfo`（tag 47）。
    #[test]
    fn set_turn_mode_writes_the_byte_and_emits_turn_mode_info() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10]);
        manager.take_outbox();
        manager.set_turn_mode(TurnMode::SimultaneousTurns);
        assert_eq!(manager.get_turn_mode(), TurnMode::SimultaneousTurns);
        assert_eq!(manager.get_current_turn_players(), vec![1], "同时支：玩家表全部键");
        assert_eq!(manager.get_current_turn_soldiers(), vec![10]);
        assert_eq!(manager.take_outbox(), vec![Event::TurnModeInfo], "0x462dae add_event");
    }

    /// 顺序支：**只有当前玩家 + 它当前那个士兵**（`0x462846` / `0x4629de`）。
    #[test]
    fn sequential_branch_narrows_to_the_current_player() {
        let mut manager = GraphwarTurnManager::new().with_sequential_fallback(false);
        manager.add_player(1, Team::One, vec![10, 11]);
        manager.add_player(2, Team::Two, vec![20, 21]);
        // 还没人 set_turn ⇒ 出场序表空 ⇒ 原版返回空集（0x46284d je）
        assert!(manager.get_current_turn_players().is_empty(), "序表空 ⇒ 空集（原版语义）");
        assert!(manager.get_current_turn_soldiers().is_empty());
        assert!(!manager.is_on_turn(1) && !manager.is_on_turn(10));

        manager.set_turn(2, 21);
        assert_eq!(manager.get_current_turn_players(), vec![2], "单元素：当前玩家");
        assert_eq!(manager.get_current_turn_soldiers(), vec![21], "单元素：它当前的士兵");
        assert!(manager.is_on_turn(2) && manager.is_on_turn(21));
        assert!(!manager.is_on_turn(1), "别的玩家不在回合内（同人不同支的差别就在这）");
        assert!(!manager.is_on_turn(20), "同一玩家的**别的**士兵也不在");
        assert!(manager.sequential_state_available());
    }

    /// 回落开关（我方）：顺序支缺状态时默认回落到同时支的全集 —— 任务 46 的旧行为。
    #[test]
    fn sequential_falls_back_to_the_union_when_no_turn_was_announced() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10]);
        manager.add_player(2, Team::Two, vec![20]);
        assert!(manager.sequential_fallback(), "默认开");
        assert!(!manager.sequential_state_available(), "序表空 ⇒ 顺序支状态不齐");
        assert_eq!(manager.get_current_turn_players(), vec![1, 2], "回落 = 同时支全集");
        assert_eq!(manager.get_current_turn_soldiers(), vec![10, 20]);
        assert!(manager.is_on_turn(10) && manager.is_on_turn(2));

        assert_eq!(manager.set_sequential_fallback(false), false);
        assert!(manager.get_current_turn_players().is_empty(), "关掉 = 逐字二进制（空集）");
        assert!(manager.get_current_turn_soldiers().is_empty());
        assert!(!manager.is_on_turn(10) && !manager.is_on_turn(1));

        // 一旦有人 set_turn，状态就齐了 ⇒ 开关不再起作用
        assert!(manager.set_sequential_fallback(true));
        manager.set_turn(1, 10);
        assert_eq!(manager.get_current_turn_players(), vec![1]);
        assert_eq!(manager.get_current_turn_soldiers(), vec![10]);
        manager.set_sequential_fallback(false);
        assert_eq!(manager.get_current_turn_players(), vec![1], "状态齐了 ⇒ 关不关都一样");
        assert_eq!(manager.get_current_turn_soldiers(), vec![10]);
    }

    /// `set_turn`（`0x4638f0`）把**当前玩家游标**移到被公告的那个人身上（出场序 = first-seen）。
    #[test]
    fn set_turn_moves_the_current_player_cursor() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10, 11]);
        manager.add_player(2, Team::Two, vec![20, 21]);
        manager.take_outbox();

        manager.set_turn(1, 10);
        assert_eq!(manager.turn_order(), &[1], "首次出现 ⇒ 追加到序表尾（0x463997）");
        assert_eq!(manager.current_player(), Some(1));
        assert_eq!(manager.get_current_turn_players(), vec![1]);

        manager.set_turn(2, 20);
        assert_eq!(manager.turn_order(), &[1, 2]);
        assert_eq!(manager.current_player(), Some(2), "游标跟着换人（0x463a7a）");
        assert_eq!(manager.get_current_turn_players(), vec![2]);
        assert_eq!(manager.get_current_turn_soldiers(), vec![20]);

        manager.set_turn(1, 11);
        assert_eq!(manager.turn_order(), &[1, 2], "序表不重复加（0x463970 找到就走 0x463a77）");
        assert_eq!(manager.current_player(), Some(1), "回指第 0 格");
        assert_eq!(manager.get_current_turn_soldiers(), vec![11], "该玩家自己的游标也动了");
        assert_eq!(manager.take_outbox(), vec![Event::TurnInfo; 3], "每条 set_turn 发 TurnInfo");
    }

    /// 士兵公告**去重**并把游标指到那个位置（`0x463ba0` / `0x463c5d` vs `0x463bc6` / `0x463bd2`）。
    #[test]
    fn announce_dedups_soldiers_and_sets_the_cursor() {
        let mut turns = PlayerTurns::new(vec![10, 11, 12]);
        assert_eq!(turns.announce(12), 2, "已在表里 ⇒ 游标移到它的位置");
        assert_eq!(turns.soldiers(), &[10, 11, 12], "不追加重复项");
        assert_eq!(turns.announce(11), 1);
        assert_eq!(turns.announce(99), 3, "新 id ⇒ 追加到表尾，游标 = 新位置");
        assert_eq!(turns.soldiers(), &[10, 11, 12, 99]);
        assert_eq!(turns.current(), Some(99));
    }

    /// `soldier_id == 0` ⇒ 删掉该玩家的**整条记录**（`0x463a8b` → `HashMap::remove`），
    /// 但出场序表里那一格**不删** ⇒ 两个 getter 在这一点上不对称（`观测`）。
    #[test]
    fn set_turn_with_zero_removes_the_record_but_keeps_the_order_slot() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10]);
        manager.add_player(2, Team::Two, vec![20]);
        manager.set_turn(1, 10);
        manager.set_turn(2, 20);
        manager.set_turn(1, SOLDIER_ID_NONE);
        assert_eq!(manager.turn_order(), &[1, 2], "序表不删");
        assert_eq!(manager.current_player(), Some(1), "游标仍指向它");
        assert_eq!(manager.get_current_turn_players(), vec![1], "players 仍含已删玩家");
        assert!(manager.get_current_turn_soldiers().is_empty(), "soldiers 查不到 ⇒ 空（0x462a81）");
        assert!(manager.player(1).is_none(), "玩家表里整条没了");
        assert!(!manager.is_on_turn(10));
        assert!(manager.is_on_turn(1));
    }

    /// 同时回合那一支不受顺序游标影响：全员 + 每人当前士兵（`0x46290b`–`0x4629d3`）。
    #[test]
    fn simultaneous_branch_ignores_the_sequential_cursor() {
        let mut manager = GraphwarTurnManager::new().with_sequential_fallback(false);
        manager.add_player(1, Team::One, vec![10, 11]);
        manager.add_player(2, Team::Two, vec![20]);
        manager.set_turn(2, 20);
        assert_eq!(manager.get_current_turn_players(), vec![2], "顺序支：只有 2");
        manager.set_turn_mode(TurnMode::SimultaneousTurns);
        assert_eq!(manager.get_current_turn_players(), vec![1, 2], "同时支：全部键");
        assert_eq!(manager.get_current_turn_soldiers(), vec![10, 20], "每人取自己的游标");
        assert!(manager.is_on_turn(10) && manager.is_on_turn(2));
        assert!(!manager.is_on_turn(11));
    }

    // -----------------------------------------------------------------------
    // 队伍 → flip（docs/105）
    // -----------------------------------------------------------------------

    /// `flip` 只由队伍决定：Team1 → 向右（`false`），Team2 → 向左（`true`）。
    #[test]
    fn flip_comes_from_the_team() {
        assert!(!Team::One.flip(), "Team1 在 x<0 侧，朝 +x");
        assert!(Team::Two.flip(), "Team2 在 x>0 侧，朝 -x");
        assert_eq!(Team::from_id(1), Some(Team::One));
        assert_eq!(Team::from_id(2), Some(Team::Two));
        assert_eq!(Team::from_id(3), None, "3 队及以上未观测，不猜方向");
        assert_eq!(Team::One.id(), 1);
        assert_eq!(Team::Two.id(), 2);
    }

    /// 判决里带的 `flip` 与队伍一致——注意接口里**根本没有**坐标参数，
    /// 所以"用起点/终点 x 比大小去猜方向"在结构上就不可能（`docs/105` §3）。
    #[test]
    fn begin_turn_carries_team_flip() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(229, Team::One, vec![230, 231]);
        manager.add_player(232, Team::Two, vec![233, 234]);
        assert_eq!(manager.flip_for(229), Some(false));
        assert_eq!(manager.flip_for(232), Some(true));
        let a = manager.begin_turn(229, all_alive, false);
        let b = manager.begin_turn(232, all_alive, false);
        assert_eq!(a.flip(), Some(false));
        assert_eq!(b.flip(), Some(true));
        assert_eq!(a.soldier_id(), Some(231), "初值 0 ⇒ 首取 soldiers[1]");
        assert_eq!(b.soldier_id(), Some(234));
    }

    /// 抓包里十局的"相邻两次出手来自不同队伍"——那是**玩家顺序**的性质（`docs/47`），
    /// 本模块不管顺序，但轮转模型必须能复现它（给定每个玩家的初始游标）。
    ///
    /// ⚠️ 初始游标是两个自由参数（`docs/98` §6-B 未定），这里显式给出**只为复现抓包**，
    /// 不当结论。
    #[test]
    fn captured_sequence_is_reachable_with_per_player_cursors() {
        let captured = [230, 234, 231, 233, 230, 234, 231, 233, 230];
        let player_of = |s: i64| if s == 230 || s == 231 { 229 } else { 232 };
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(229, Team::One, vec![230, 231]);
        manager.add_player(232, Team::Two, vec![233, 234]);
        // 抓包里 229 的首发是 230 ⇒ 该玩家初值 1；232 的首发是 234 ⇒ 初值 0。
        manager.players.get_mut(&229).unwrap().turns = PlayerTurns::with_index(vec![230, 231], 1);

        let mut got = Vec::new();
        for &expect in captured.iter() {
            // 玩家顺序沿用抓包（上一发属于谁，下一发就换另一个玩家）
            let player_id = player_of(expect);
            got.push(manager.begin_turn(player_id, all_alive, false).soldier_id().unwrap());
        }
        assert_eq!(got, captured);
    }

    // -----------------------------------------------------------------------
    // 回合超时 = 跳过该玩家（用户口述，未独立验证）
    // -----------------------------------------------------------------------

    /// 超时 ⇒ `Skip(TurnTimeout)`，且**不推进游标**（这一条是实现选择，游戏里未知）。
    #[test]
    fn timeout_skips_the_player_without_advancing_the_cursor() {
        let mut manager = GraphwarTurnManager::new();
        manager.add_player(1, Team::One, vec![10, 20, 30]);

        let timed_out = manager.begin_turn(1, all_alive, true);
        assert_eq!(timed_out, TurnDecision::Skip { player_id: 1, reason: SkipReason::TurnTimeout });
        assert_eq!(timed_out.broadcast(), None, "超时不发 TurnInfo");
        assert_eq!(timed_out.flip(), None);
        assert_eq!(manager.player(1).unwrap().turns.index(), 0, "超时不动游标");

        // 下一回合正常轮到该玩家时，仍按原游标取 —— 等于"这回合没轮到过他"。
        let normal = manager.begin_turn(1, all_alive, false);
        assert_eq!(normal.soldier_id(), Some(20));
        assert_eq!(manager.player(1).unwrap().turns.index(), 1);
    }

    #[test]
    fn unknown_player_is_reported() {
        let mut manager = GraphwarTurnManager::new();
        let d = manager.begin_turn(999, all_alive, false);
        assert_eq!(d, TurnDecision::Skip { player_id: 999, reason: SkipReason::UnknownPlayer });
        assert_eq!(manager.flip_for(999), None);
        assert_eq!(manager.next_shooter(999, all_alive), None);
    }

    // -----------------------------------------------------------------------
    // 存活判定（life_manager 状态字节）
    // -----------------------------------------------------------------------

    /// 只有 `& 1` 为真才算活：0（死）与 2（查不到）都不可开火。
    #[test]
    fn state_byte_low_bit_decides_life() {
        assert!(!is_alive_byte(0));
        assert!(is_alive_byte(1));
        assert!(!is_alive_byte(MISSING_STATE), "查不到 = 2 ⇒ 不可开火");
        assert!(is_alive_byte(3), "任何奇数都算活（只看最低位）");
        assert!(is_alive_byte(0xFF));

        let mut p = PlayerTurns::new(vec![1, 2, 3]);
        // 1 号是 3（奇=活）⇒ 直接选中；2 号是 2（查不到）、3 号是 0（死）都不选。
        let states = |id: i64| match id {
            1 => 3,
            2 => MISSING_STATE,
            _ => 0,
        };
        assert_eq!(p.next_shooter_by_state(states), Some(1));
    }

    /// `LifeState` 适配器：Alive → 1、Dead → 0、没记录 → 2。
    #[test]
    fn life_state_adapter_maps_missing_to_two() {
        let mut life = LifeState::default();
        life.set(5, Status::Alive, None);
        life.set(6, Status::Dead, None);
        let f = life_state_of(&life);
        assert_eq!(f(5), 1);
        assert_eq!(f(6), 0);
        assert_eq!(f(7), MISSING_STATE);

        let mut p = PlayerTurns::new(vec![6, 7, 5]);
        assert_eq!(p.next_shooter_by_state(f), Some(5), "死人与查不到的都要跳过");
    }

    /// `soldier_id == 0` 不能当真实士兵（会与"全灭"混淆）。
    #[test]
    #[should_panic(expected = "全灭")]
    fn zero_is_rejected_as_a_soldier_id() {
        let _ = PlayerTurns::new(vec![1, 0]);
    }
}

#[cfg(test)]
mod event_flow_tests {
    use super::*;

    /// 订阅方向：`new`（`0x463790`）订阅的就是那两条。
    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let tm = GraphwarTurnManager::new();
        assert_eq!(tm.subscribed, vec!["new_connection_event", "entity_removed_event"]);
        assert_eq!(SUBSCRIBED_EVENTS.len(), 2);
        assert_eq!(GraphwarTurnManager::default().subscribed, tm.subscribed);
        assert_eq!(tm.outbox_len(), 0);
    }

    /// 发方向：`begin_turn` 落到 `Announce` 就发一条 `TurnInfo`(43)；`Skip` 一条都不发。
    #[test]
    fn begin_turn_emits_turn_info_only_when_announcing() {
        let mut tm = GraphwarTurnManager::new();
        tm.add_player(1, Team::One, vec![1, 2]);
        let alive = |_id: i64| 1u8;
        // 观测（0x463f40–0x463f58）：先自增再取 ⇒ 第一次拿到 soldiers[1] = 2
        let decided = tm.begin_turn(1, alive, false);
        assert_eq!(decided, TurnDecision::Announce { player_id: 1, soldier_id: 2, flip: false });
        assert_eq!(tm.outbox, vec![Event::TurnInfo]);
        assert_eq!(Event::TurnInfo.wire_tag(), 43);
        // 超时 ⇒ Skip，不发
        let _ = tm.take_outbox();
        let skipped = tm.begin_turn(1, alive, true);
        assert_eq!(skipped.skip_reason(), Some(SkipReason::TurnTimeout));
        assert_eq!(tm.outbox_len(), 0, "超时跳过不发 TurnInfo");
        // 未知玩家 ⇒ Skip，不发
        let _ = tm.begin_turn(99, alive, false);
        assert_eq!(tm.outbox_len(), 0);
    }

    /// 全灭：`AnnounceZero` 策略下发的是 `{player, 0}`（观测 0x464016–0x464021）。
    #[test]
    fn empty_roster_still_announces_zero() {
        let mut tm = GraphwarTurnManager::new();
        tm.add_player(1, Team::Two, vec![7]);
        let dead = |_id: i64| 0u8;
        let decided = tm.begin_turn(1, dead, false);
        assert_eq!(decided, TurnDecision::Announce { player_id: 1, soldier_id: 0, flip: true });
        assert_eq!(tm.outbox, vec![Event::TurnInfo]);
    }

    /// `entity_removed_event`（`0x463580`）：整条玩家记录被删，**不发**事件。
    #[test]
    fn entity_removed_drops_the_player_entry_without_emitting() {
        let mut tm = GraphwarTurnManager::new();
        tm.add_player(1, Team::One, vec![1, 2]);
        tm.add_player(2, Team::Two, vec![3]);
        assert!(tm.handle_entity_removed_event(1));
        assert!(tm.player(1).is_none());
        assert!(tm.player(2).is_some(), "只删命中的那一条");
        assert!(!tm.handle_entity_removed_event(1), "再删一次返回 false（Option 的 None 支）");
        assert!(!tm.handle_entity_removed_event(99));
        assert_eq!(tm.outbox_len(), 0, "0x463580 体内没有 add_event");
    }

    /// `new_connection_event`（跳板 `0x463750` → `0x462fe0`）：每人一条重播。
    ///
    /// ⚠️ 载荷是**我方形状**（`发送` 的载荷未解），所以这条只钉"每人一条 + 进发件箱"。
    #[test]
    fn new_connection_replays_one_turn_info_per_player() {
        let mut tm = GraphwarTurnManager::new();
        tm.add_player(1, Team::One, vec![1, 2]);
        tm.add_player(2, Team::Two, vec![3]);
        let replayed = tm.handle_new_connection_event();
        assert_eq!(replayed.len(), 2);
        assert_eq!(tm.outbox_len(), 2);
        assert!(tm.outbox.iter().all(|e| *e == Event::TurnInfo));
        assert_eq!(replayed[0].soldier_id(), Some(1), "还没转过 ⇒ 游标在 0，current() 是 soldiers[0]");
    }

    // -- T119：`set_end_of_turn_tick`（`0x463170`）--------------------------------

    /// 有截止 tick 时：`end_of_turn_tick` = 第 2 个实参，`time_mode` 判别值 = **1**。
    ///
    /// 真值来源三条指令：`0x4631be mov [r14+0x38],esi` / `0x4631c2 mov [r14+0x3c],edx`
    /// （两个 Store 的先后与落位）+ `0x4631e0 not sil` → `0x4631e3 and sil,1` →
    /// `0x4631e7 shl sil,2` → `0x4631eb inc sil`（`sil = 1` 当且仅当 arg1 是奇数）。
    #[test]
    fn set_end_of_turn_tick_keeps_the_tick_when_timed() {
        let mut tm = GraphwarTurnManager::new();
        tm.set_end_of_turn_tick(1, 3685); // Timer1m 档 + 真实报文里的那个 tick
        assert_eq!(tm.end_of_turn_payload(), (3685, 1));
        assert_eq!(tm.outbox_len(), 1);
        assert_eq!(tm.outbox[0], Event::EndOfTurnInfo, "tag 49（0x463212 lea rax,[r13+0x32]）");
    }

    /// 无时限（第 1 个实参 = 0）时：`end_of_turn_tick` 记 **0**、`time_mode` 判别值 = **5**。
    ///
    /// 真值来源：`0x4631fe cmp byte ptr [r14+0x38],0` + `0x463203 je 0x463209` ——
    /// 第一格为 0 时**跳过** `0x463205 mov eax,dword ptr [r14+0x3c]`，于是 payload 的 u32
    /// 保持 0。这与线上真报文 `EndOfTurnInfo{end_of_turn_tick:0, time_mode:"TimerInf"}`
    /// 的样本一致（`src/_scaffold/protocol.rs` 的 `emit_end_of_turn` 用例）。
    #[test]
    fn set_end_of_turn_tick_zeroes_the_tick_when_untimed() {
        let mut tm = GraphwarTurnManager::new();
        tm.set_end_of_turn_tick(0, 3685);
        assert_eq!(tm.end_of_turn_payload(), (0, 5), "无限时 ⇒ tick 记 0、判别值 5");
        assert_eq!(tm.outbox[0], Event::EndOfTurnInfo);
    }

    /// 只吃**最低位**：`arg1 = 2`（偶）走的是"无限时"那条 ⇒ tick 记 0、判别值 5。
    ///
    /// **反面对照**：如果实现按 `arg1 != 0` 判"有没有时限"（图省事的写法），这条会红。
    /// `0x4631fe cmp byte ptr [r14+0x38],0` 用的是**整字节**判 0，而 `0x4631e0 not/and`
    /// 用的是**最低位**，两条判据在 `arg1 = 2` 上**不同**。
    #[test]
    fn set_end_of_turn_tick_uses_the_low_bit_for_the_mode_but_byte_zero_for_the_tick() {
        let mut tm = GraphwarTurnManager::new();
        tm.set_end_of_turn_tick(2, 100);
        assert_eq!(tm.end_of_turn_payload(), (100, 5), "偶 ⇒ 判别值 5，但第 1 格非 0 ⇒ tick 保留");
        tm.set_end_of_turn_tick(3, 200);
        assert_eq!(tm.end_of_turn_payload(), (200, 1), "奇 ⇒ 判别值 1");
        assert_eq!(tm.outbox_len(), 2);
    }
}
