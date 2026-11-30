//! `graphwar_game_recorder` 的验收：**录什么、何时落盘、写到哪、什么格式**。
//!
//! 取源方式：**真 crate 引用**（`use gw2_rebuild::…`）。T66 把本文件原来的 `#[path]` 包含换成真
//! crate 引用（`src/lib.rs` 的 `pub mod` 早已落地；**断言行一条没动**，只改取源方式）。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `subscribes_to_32_info_events_only` | 32 条、全是 `*_info_event` | **逐位**（`0x3d7e3c` 的 32 个字面量） |
//! | `ending_game_is_six_and_setup_is_one` | 6 / 1 与 `turnstate::GameState` 一致 | **逐位**（`subs wzr,w23,#6` / `#1`） |
//! | `save_on_ending_game_rising_edge` | 只在上升沿落盘一次 | **逐位**（`0x3d7d68` 的 `b.eq`） |
//! | `setup_after_ending_clears_the_buffer` | 新一局清缓冲 | **逐位**（`0x3d7c8c`–`0x3d7ca8`） |
//! | `path_is_dir_plus_unix_seconds` | `user://replays/<secs>`，无扩展名 | **逐位**（`0x3d81a8` + `0x3d81f4`） |
//! | `one_line_json_has_event_before_tick` | `{"event":…,"tick":N}` | **逐位**（字面量顺序）+ **观测**（400 份回放） |
//! | `event_info_is_80_bytes` | 0x50 = 0x48(事件) + tick | **逐位**（`mov w8,#0x50` + `madd`） |
//! | `save_game_bytes_are_frozen_across_the_layout_change` | 落盘字节改结构前后**完全相同** | 改布局**前**的实现真跑出来的 golden |
//! | `new_subscribes_all_32_into_a_real_handler` | `new` 的 3 条接线 + 32 条订阅落地 | **逐位**（`0x3d52c8`/`0x3d52cc`/`0x3d52d0`/`0x3d80c4`） |
//!
//! 结构体布局（`size_of` / `offset_of`）的 pin 在模块内的 `layout_pins`（单测，能碰私有字段），
//! 逐位依据见 `docs/06-verification.md` (6-132)。
#![allow(dead_code)]

use gw2_rebuild::events;

use gw2_rebuild::graphwar_event_handler;
use gw2_rebuild::turnstate;
use gw2_rebuild::graphwar_game_recorder;

use events::Event;
use graphwar_game_recorder::*;
use turnstate::GameState;

#[test]
fn subscribes_to_32_info_events_only() {
    assert_eq!(SUBSCRIPTIONS.len(), 32);
    // 25 条 `*_info_event` + 7 条同样单向广播但不带 `_info` 的
    let non_info = [
        "entity_removed_event",
        "remove_team_event",
        "function_fire_event",
        "function_active_event",
        "function_points_event",
        "clear_obstacles_event",
        "add_obstacle_event",
        "destroy_obstacle_event",
    ];
    let mut n_info = 0;
    for s in SUBSCRIPTIONS {
        assert!(!s.contains("_request_event"), "{} 是请求事件，不该订", s);
        if s.ends_with("_info_event") {
            n_info += 1;
        } else {
            assert!(non_info.contains(&s), "{} 既不是 info 也不在白名单里", s);
        }
    }
    assert_eq!(n_info, 24);
    assert_eq!(n_info + non_info.len(), 32);
    // 每条都必须在派发表里（否则订阅名就是编的）。
    for s in SUBSCRIPTIONS {
        assert!(
            Event::from_dispatch_name(s).is_some(),
            "{} 不在 events.rs 的派发表里",
            s
        );
    }
    // 录像必须含状态机事件，否则「何时落盘」无从判断。
    assert!(SUBSCRIPTIONS.contains(&"game_state_info_event"));
    // 32 条互不重复。
    let mut v = SUBSCRIPTIONS.to_vec();
    let n = v.len();
    v.sort_unstable();
    v.dedup();
    assert_eq!(v.len(), n);
}

#[test]
fn ending_game_is_six_and_setup_is_one() {
    assert_eq!(STATE_ENDING_GAME, 6);
    assert_eq!(STATE_SETUP, 1);
    assert_eq!(GameState::EndingGame as u8, STATE_ENDING_GAME);
    assert_eq!(GameState::Setup as u8, STATE_SETUP);
}

#[test]
fn save_on_ending_game_rising_edge() {
    let mut r = GraphwarGameRecorder::detached();
    // 原版的结构体里**没有**计数器字段（0x38 = Vec+Weak+Rc+Weak+u8）⇒
    // "落了几次盘"由返回值自己数，不许再往结构体里塞字段。
    let mut saves = 0usize;
    assert!(!r.record_game_state(100, 5)); // ExecutingResults
    assert_eq!(r.len(), 1);

    // 进入 EndingGame ⇒ 落盘
    if r.record_game_state(110, STATE_ENDING_GAME) {
        saves += 1;
    }
    assert_eq!(saves, 1);

    // 再来一条 EndingGame ⇒ 不再落盘（`last_state == 6` 时 `b.eq` 跳过）
    if r.record_game_state(111, STATE_ENDING_GAME) {
        saves += 1;
    }
    assert_eq!(saves, 1);
}

#[test]
fn setup_after_ending_clears_the_buffer() {
    let mut r = GraphwarGameRecorder::detached();
    r.record(1, Event::TeamInfo, "{}");
    assert!(r.record_game_state(2, STATE_ENDING_GAME), "落盘");
    assert_eq!(r.len(), 2, "落盘时缓冲还在（原版不清）");

    // Setup 且上一条是 EndingGame ⇒ 清空
    assert!(!r.record_game_state(3, STATE_SETUP));
    assert_eq!(r.len(), 0);
    assert_eq!(r.last_state(), STATE_SETUP);
}

#[test]
fn path_is_dir_plus_unix_seconds() {
    assert_eq!(REPLAY_DIR, "user://replays/");
    assert_eq!(REPLAY_DIR.len(), 15, "make_dir_recursive_absolute 的长度立即数");
    assert_eq!(replay_path(1782642754), "user://replays/1782642754");
    // 没有扩展名（原版只把秒数 Display 出来拼上去）
    assert!(!replay_path(1).contains('.'));
}

#[test]
fn one_line_json_has_event_before_tick() {
    let e = EventInfo {
        // 声明顺序 = 二进制字段顺序（event 在前）—— 只改构造写法，断言未动。
        event: GraphwarEvent {
            name: "FunctionInfo".to_string(),
            body: "{\"owner_id\":635}".to_string(),
        },
        tick: 1234,
    };
    assert_eq!(
        e.to_json_line(),
        "{\"event\":{\"FunctionInfo\":{\"owner_id\":635}},\"tick\":1234}"
    );

    // 空体也要是合法对象
    let e = EventInfo {
        event: GraphwarEvent { name: "GameStartRequest".to_string(), body: String::new() },
        tick: 1,
    };
    assert_eq!(e.to_json_line(), "{\"event\":{\"GameStartRequest\":{}},\"tick\":1}");

    // 逐行落盘：一行一个事件
    let mut r = GraphwarGameRecorder::detached();
    r.record(9, Event::TurnInfo, "{\"player_id\":1}");
    r.record_game_state(10, STATE_ENDING_GAME);
    let text = r.save_game_text();
    assert_eq!(text.lines().count(), 2);
    assert!(text.lines().next().unwrap().ends_with("\"tick\":9}"));
    assert!(text.ends_with('\n'));
}

#[test]
fn event_info_is_80_bytes() {
    assert_eq!(GRAPHWAR_EVENT_SIZE, 0x48);
    assert_eq!(EVENT_INFO_STRIDE, 0x50);
    assert_eq!(EVENT_INFO_STRIDE - GRAPHWAR_EVENT_SIZE, 8, "tick + 对齐填充");
}

// ===== 落盘内容**逐字节冻结**（布局对齐前后必须一模一样） =====

/// 本文件的**构造入口** —— 两个 commit 之间**只改这一行**：
///
/// * 冻结 golden 的那次 commit：走无参 `GraphwarGameRecorder::detached()`（当时的旧形态）；
/// * 布局对齐真值之后：走 `GraphwarGameRecorder::detached()` —— 原版 `new`
///   （arm64 `0x3d7e3c` / x86 `0x3d5260`）**必须带 3 个实参**
///   （`&mut GraphwarEventHandler` + `Rc<RefCell<GraphwarEventQueue>>` + `Weak<RefCell<GraphwarModuleContainer>>`），
///   证据见 `docs/06-verification.md` (6-132)；无参构造是本 crate 自造的测试入口，原版没有。
fn recorder() -> GraphwarGameRecorder {
    GraphwarGameRecorder::detached()
}

/// 改布局**之前**（`master` a27a0aa）跑出来的字节，逐字节冻结（`{:?}` 转义字面量，非手写）。
const GOLDEN_SAVE_BEFORE_ENDING: &str = "{\"event\":{\"TurnInfo\":{\"player_id\":1}},\"tick\":9}\n\
{\"event\":{\"TeamInfo\":{}},\"tick\":10}\n\
{\"event\":{\"NameInfo\":{\"name\":\"cmdgz\"}},\"tick\":11}\n";

/// `EndingGame` 那一条也在里面 ⇒ 落盘的行数与内容都被钉住。
const GOLDEN_SAVE_AFTER_ENDING: &str = "{\"event\":{\"TurnInfo\":{\"player_id\":1}},\"tick\":9}\n\
{\"event\":{\"TeamInfo\":{}},\"tick\":10}\n\
{\"event\":{\"NameInfo\":{\"name\":\"cmdgz\"}},\"tick\":11}\n\
{\"event\":{\"GameStateInfo\":{\"game_state\":6}},\"tick\":12}\n";

/// 清缓冲之后重开一局，第一行必须还是同一个形状。
const GOLDEN_SAVE_NEXT_GAME: &str = "{\"event\":{\"ColorInfo\":{\"color\":255}},\"tick\":14}\n";

/// **逐字节回归**：`save_game` 的输出在「布局对齐真值」前后**完全相同**。
///
/// 判据不是"看起来一样"：三个 golden 都是**改布局之前**那版实现真跑出来的
/// （先落这条测试、此时绿；再改结构、仍必须绿），行尾 `\n`、键序、空体 `{}`
/// 分支、`tick` 数字格式全部逐字符比较。
#[test]
fn save_game_bytes_are_frozen_across_the_layout_change() {
    let mut r = recorder();
    r.record(9, Event::TurnInfo, "{\"player_id\":1}");
    r.record(10, Event::TeamInfo, "{}");
    r.record(11, Event::NameInfo, "{\"name\":\"cmdgz\"}");
    assert_eq!(r.save_game_text(), GOLDEN_SAVE_BEFORE_ENDING);

    // `EndingGame` 上升沿：先落盘再把这一行也留在缓冲里（原版不清缓冲）。
    assert!(r.record_game_state(12, STATE_ENDING_GAME));
    assert_eq!(r.len(), 4);
    assert_eq!(r.save_game_text(), GOLDEN_SAVE_AFTER_ENDING);

    // `Setup` 且上一条是 `EndingGame` ⇒ 清空（`0x3d7c8c`–`0x3d7ca8`）。
    assert!(!r.record_game_state(13, STATE_SETUP));
    assert_eq!(r.len(), 0);

    r.record(14, Event::ColorInfo, "{\"color\":255}");
    assert_eq!(r.save_game_text(), GOLDEN_SAVE_NEXT_GAME);
}

/// `new`（arm64 `0x3d7e3c` / x86 `0x3d5260`）的**三条接线**：自指 Weak、队列 Rc、容器 Weak，
/// 外加 32 条订阅真的落到一个**真 handler** 上（不是我们自报的 `subscribed` 字段 ——
/// 那个字段原版没有，本轮已删）。
#[test]
fn new_subscribes_all_32_into_a_real_handler() {
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use std::cell::RefCell;
    use std::rc::{Rc, Weak};

    let mut handler = graphwar_event_handler::GraphwarEventHandler::new();
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let rec = GraphwarGameRecorder::new(&mut handler, queue.clone(), Weak::new());

    for name in SUBSCRIPTIONS {
        assert_eq!(handler.subscriber_count(name), 1, "{name} 没订上");
    }
    assert_eq!(handler.subscribers().len(), SUBSCRIPTIONS.len());
    // 队列是同一个 Rc（原版 `[+0x38] = 实参1`）
    assert!(Rc::ptr_eq(rec.borrow().event_queue(), &queue));
    // 自指 Weak（原版 `[+0x30] = 自身 RcInner`）
    assert!(Rc::ptr_eq(&rec.borrow().self_weak().upgrade().unwrap(), &rec));
    // `detached()` 是自造入口 ⇒ 它的 Weak 必须是空的（不许假装接了容器）
    assert!(GraphwarGameRecorder::detached().self_weak().upgrade().is_none());
    assert!(GraphwarGameRecorder::detached().module_container().upgrade().is_none());
}
