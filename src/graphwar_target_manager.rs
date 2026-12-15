//! 靶子（目标）：`GraphwarTargetManager` —— **只是一张 `HashSet<u32>`**，
//! 外加「新连接重播」与「实体移除时删号」两件事。
//!
//! 本模块回答两个问题：**`target_manager` 里有没有「部分命中 ⇒ 全部复原」的分支**
//! （**没有**，§3），以及**那条规则到底在哪儿**（在 `GameStateManager::queue_end_turn_trigger`
//! 的闭包里，§6 —— 本轮新定位的判定点，`docs/123` §3.2 三条候选全部出局）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。arm64 侧地址来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`；x86 侧来自 `.eh_frame` FDE +
//! `panic::Location` 锚（两侧靠**同一枚 `file:line:col`** 对名）。
//!
//! 〔观测〕Windows 0x136120 接受现有编号，0x136190 先取新号。重复写入同一
//! 编号仍发 23。原版调用与字段比对见 tools/manager_identity.py。
//!
//! ## 1. ELF 函数清单
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x3dae34` / 396 | `0x465910` / 352 | `:35:24` | 建集合 + 订阅 2 个事件 | 逐位 |
//! | `send_all_info_events` | `0x3da9bc` / 740 | `0x465780` / 240 | `:74:30` | 遍历集合逐条广播 `TargetInfo` | 逐位 |
//! | `handle_entity_removed_event` | `0x3daca0` / 404 | `0x465870` / 96 | `:84:18` | 断言判别值 14，删号 | 逐位 |
//! | `add_target` | **内联**（无符号） | 内联进 `0x46f310`（`:65:26`） | `:65:26` | 登记一个靶子 id | 观测 |
//!
//! Linux 的重播和移除地址是 `WeakCaller::call_0` / `call` 的目标方法。Android 列给出
//! 内联这些方法的订阅闭包，见 `tools/manager_callbacks.py` 与 `docs/06-verification.md` §84。
//! x86 的 4 枚锚与 arm64 的 4 枚锚**逐枚对上**（`:35:24` `:65:26` `:74:30` `:84:18`）。
//! ⚠️ **`docs/123` §2.2 把 `0x46f310` 记成「造一个目标」的函数，它其实是关卡开场里
//! 「生一个靶子实体」的整段代码**：`graphwar_target_manager.rs:65`、
//! `graphwar_entity_effect_manager.rs:57`、`graphwar_game_state_manager.rs` 三枚
//! `panic::Location` 同时出现在它体内 ⇒ `add_target` / `set_entity_effect` 在那里是
//! **内联副本**。所以「13 个调用点全部落在关卡开场」的结论不变，但它的身份不是
//! 「target_manager 的成员函数」，而是**调用方**。
//!
//! ## 2. 靶子集合（桶宽逐位，源码容器类型据用途推断）
//!
//! ```text
//! Rc<RefCell<GraphwarTargetManager>>     ; 分配 0x60 = 0x18 头 + 0x48 值
//!   值 +0x00 : Weak<RefCell<GraphwarTargetManager>>
//!   值 +0x08 : Rc<RefCell<GraphwarEventQueue>>      ; 广播出口
//!   值 +0x10 : Weak<RefCell<GraphwarModuleContainer>>
//!   值 +0x18 : HashSet<u32>                          ; RawTable 0x20 + RandomState 0x10
//! ```
//!
//! 〔观测〕原表按 4 字节 ID 存储。
//!
//! 1. 广播循环取键用 `ldur w8,[base-0x4]`、桶距 **4**（`and x8,x8,#0x3c`）；
//! 2. `remove_entry` 的 monomorphization 是 `hd6fa74e75b817afe`，与
//!    `entity_effect_manager` 那条（`he15425207191a51e`，值 `u8`、桶距 8）**不是同一个**；
//! 3. 三个指针占 0x18 字节，集合头占 0x30 字节，合计 0x48。桶内容另行分配。
//!
//! ## 3. 为什么「部分命中 ⇒ 全部复原」**不可能**在这个模块里
//!
//! 一个模块要能复原靶子，至少要**知道靶子此刻是死是活**。本模块的表只有 id：
//!
//! * 没有 `alive` 字段（桶距 4 = 只有 `u32` 键）；
//! * 三个可归属函数里没有任何一处写 `LifeInfo`（判别值 27）——
//!   全库构造 `LifeInfo` 的位置**只有两处**，都在 `graphwar_life_manager`
//!   （`send_all_info_events` `0x497240`、`set_alive` `0x497cb0`）；
//! * 唯一的写操作是 `entity_removed_event` 里的 `remove(&entity_id)`。
//!
//! ⇒ **`docs/123` §2.5 的判断（「不在目标管理器里」）在指令级成立**，而且现在知道
//! 它连数据都没有。复原只能表现为 `life_manager.set_alive(id, true, None)`，见 §6。
//!
//! ## 4. 订阅：两条（逐位）
//!
//! | # | 事件名 | 长度立即数 | 判别值 | 处理方法 |
//! |---|---|---|---|---|
//! | 1 | `new_connection_event` | `0x14` = 20 | 不看 | 遍历集合重播 `TargetInfo` |
//! | 2 | `entity_removed_event` | `0x14` = 20 | **14**（不符 `panic!()`） | 删号 |
//!
//! 两个闭包都在 `Weak::upgrade` → `RefCell::borrow_mut` 之后干活（`docs/02` §13.1
//! 记的 `mode == 1` 那套计数是 `RcInner` 的 strong/weak 计数，不是游戏状态）。
//!
//! ## 5. 广播：`TargetInfo`（判别值 **23**，逐位）
//!
//! ```text
//! for id in 集合(迭代序) :
//!     event[+0x00] = 0x8000000000000017   ; 23 = TargetInfo
//!     event[+0x08] = id                    ; u32
//!     event_queue.add_event(event)         ; 元素 0x48 字节
//! ```
//!
//! 与 `docs/123` §2.3 对 `0x465780` 的逐指令分析一致（hashbrown 迭代器，
//! `pmovmskb`/`tzcnt` 那套），本轮只是把它的 x86 地址与 arm64 名字对上了。
//!
//! ## 6. **「打不全就全部复原」的判定点（本轮新增，观测）**
//!
//! 反查「谁会写 `LifeInfo{alive:true}`」：`set_alive`（arm64 `0x497bb0`）的**全部**
//! 调用点是 5 个，其中唯一带条件的是
//! `GraphwarGameStateManager::queue_end_turn_trigger::{{closure}}`（arm64 `0x4abc00`，
//! 0x58c 字节，x86 侧对应 `0x472470` 一带的内联体）。闭包的关键路径：
//!
//! ```text
//! turn_count += 1 ; add_event(TurnCountInfo{58, turn_count})            ; 0x4abc20-0x4abc5c
//! w23 = if turn_count < self[+0xcc] { 0 } else { self[+0xc8] }          ; 0x4abc60-0x4abc78
//! (t1, t2) = gsm.get_alive_teams()                                      ; 0x4abc7c
//! if  (w23 & 1) == 0  &&  t1  &&  t2  &&  self[+0x11d] == 1:            ; 0x4abc80-0x4abc94
//!     targets = get_module_wk(...)          ; ← 桶距 4 ⇒ 就是本模块那张 HashSet
//!     life    = get_module_wk(...)
//!     for id in targets { life.set_alive(id, /**alive=*/true, 0) }      ; 0x4abea8-0x4abef8
//! ```
//!
//! ⇒ **规则的形状**：回合结束、上限尚未耗尽、**两队都还有人活着**，且
//! `self[+0x11d] == 1` 时，把**靶子集合里的每一个 id 重新置为 alive**
//! （各自发 `LifeInfo{alive:true}`）。不重建实体、不恢复障碍洞。
//!
//! **Windows 指令补证**（指定 DLL SHA 与原字节见
//! `fixtures/windows_campaign_target_reset.json`）：该开关不再依赖关卡描述推断。
//! 构造器清零；`level_6/8/10/13/17` 五个 setup 分支分别在 RVA
//! `0x71f48/0x73f3f/0x6afee/0x6ce62/0x79988` 写入 1。
//! 原 `start_level` 每次新建 GSM，故其余十六关保留构造值 0；直接复用旧 GSM
//! 调用 setup helper 不属于这条生命周期，helper 自己不会清旧的 1。
//!
//! `+0xc8/+0xcc` 是上限启用标志与上限值（`set_turn_limit` 的两个入参）；
//! 正常战役启用标志为 1，故到达上限时 `(w23 & 1) != 0`，禁止复原并结束。
//! `set_alive` 第三个参数 0 走普通存活位更新，不写排队死亡表，见 `LifeState::set_alive`。
//! 任意其他原始上限标志的调用来源仍未验证；此处纯函数保留原低位判断。

use std::collections::HashSet;

use crate::events::Event;

/// 两条订阅名（长度都是 20）。
pub const SUBSCRIPTIONS: [&str; 2] = ["new_connection_event", "entity_removed_event"];

/// `entity_removed_event` 的判别值 = **14**（不符就 `panic!()`）。
pub const ENTITY_REMOVED_TAG: u16 = Event::EntityRemoved.wire_tag();

/// `new_connection_event` 的判别值 = **5**（`docs/07` §7.2 的表；闭包里没断言它）。
pub const NEW_CONNECTION_EVENT_TAG: u16 = Event::NewConnection.wire_tag();

/// `TargetInfo` 的判别值 = **23**。
pub const TARGET_INFO_TAG: u16 = Event::TargetInfo.wire_tag();

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// 〔观测〕Linux `0x465910`。头部三个指针和数据表共 72 B。
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarTargetManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    targets: HashSet<u32>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTargetManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarTargetManager, targets) == 0x18);
};

impl GraphwarTargetManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                targets: Default::default(),
            })
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1], Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Windows 0x136190。从共享计数器取号并登记靶子。
    pub fn add_new_target(&mut self) -> u32 {
        let target_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_target(target_id);
        target_id
    }

    /// 登记一个靶子（原版 `add_target`，arm64 内联；x86 内联副本在 `0x46f310`，
    /// Location `:65:26`）。语义：把 id 塞进集合。
    pub fn add_target(&mut self, target_id: u32) {
        self.targets.insert(target_id);
        // 0x46f3ad..0x46f3d1，重复收到同 id 时也发 23。
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }));
    }

    /// Windows 0x136210。按当前集合的桶顺序遍历。
    pub fn get_all_targets(&self) -> std::collections::hash_set::Iter<'_, u32> {
        self.targets.iter()
    }

    pub fn len(&self) -> usize {
        self.targets.len()
    }

    pub fn is_empty(&self) -> bool {
        self.targets.is_empty()
    }

    pub fn contains(&self, target_id: u32) -> bool {
        self.targets.contains(&target_id)
    }

    /// Linux 0x465780，Android 0x3da9bc 内联。新连接走 call_0，只读 ID 和事件队列。
    pub fn send_all_info_events(&mut self) {
        for &target_id in &self.targets {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }));
        }
    }

    /// Linux 0x465870，Android 0x3daca0 内联。标签不符在 0x4658c8 进入 panic。
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.targets.remove(entity_id);
    }

    /// 仅供独立测试取走私有队列。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    /// 队列长度。
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

/// 「打不全就全部复原」的**判定条件**（模块文档 §6，**观测**）。
///
/// 原版不是函数而是一段内联在 `queue_end_turn_trigger` 闭包里的判断；
/// 这里把它抽成纯函数，好让测试把三个条件钉住。
///
/// **运行时背书（2026-11-09，`docs/06-verification.md` (6-34b)）**：用户现场打了两把多靶子关，逐 tick 原文显示
/// 「部分命中 ⇒ 回合末整组靶子广播 `alive:true`（**死的那一个和活着的那一个都重播**）」，
/// 而「全清 ⇒ 没有任何 `true`，直接 `EndingGame`」。
/// ⇒ 本条不再只是"读指令推出来的"，`reset_mode_flag` 的方向也与"一发全清模式"一致。
///
/// * `turn_clamped` = 闭包里那个 `w23`（`turn_count < +0xcc ? 0 : +0xc8`）；
/// * `team1_alive` / `team2_alive` = `get_alive_teams()` 的两个 bool；
/// * `reset_mode_flag` = `self[+0x11d]`；Windows 的五个 setup 写点和构造初值已核实，见模块文档。
pub fn should_reset_targets(
    turn_clamped: i32,
    team1_alive: bool,
    team2_alive: bool,
    reset_mode_flag: u8,
) -> bool {
    (turn_clamped & 1) == 0 && team1_alive && team2_alive && reset_mode_flag == 1
}
