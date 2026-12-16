//! `weak_caller` 的验收：**数据结构 / 升级失败路径 / 借用冲突 / 39 个单态化的矩阵**。
//!
//! `tools/weak_caller_oracle.py --check` 在原版 Linux ELF 跑 39 个外联入口。
//! 测试从 crate 导入实际泛型实现，与夹具对照借用、弱引用消耗、载荷和回调结果。
//! 表中具体类型名的证据另见调用点，回调所用的合成内存本身不证明类型。
//!
//! `tools/weak_specializations.py --history --check` 还运行 Android 的 35 个入口，
//! 从 Mac v0 符号取得方法类型参数，重新执行 Linux 各注册闭包确定类型归属。
//! 下面的 Rust 行为测试不独立证明源码声明。

#[path = "support/weak_caller_layout.rs"]
mod layout;
use layout::*;
use std::cell::RefCell;
use std::panic::AssertUnwindSafe;
use std::rc::{Rc, Weak};

#[path = "support/lobby.rs"]
mod lobby;
use gw2_rebuild::graphwar_lobby_control::GraphwarLobbyControl;
use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;
use gw2_rebuild::weak_caller::WeakCaller;
use serde_json::{json, Value};

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------

fn live<T>(v: T) -> (Rc<RefCell<T>>, Weak<RefCell<T>>) {
    let rc = Rc::new(RefCell::new(v));
    let wk = Rc::downgrade(&rc);
    (rc, wk)
}

fn panic_message<F: FnOnce()>(f: F) -> Option<String> {
    let out = std::panic::catch_unwind(AssertUnwindSafe(f)).err();
    out.map(|e| {
        e.downcast_ref::<String>()
            .cloned()
            .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
            .unwrap_or_default()
    })
}

// ---------------------------------------------------------------------------
// 行为半（回归保护，不是复原证据）
// ---------------------------------------------------------------------------

#[test]
fn live_handle_runs_the_callback() {
    let (rc, wk) = live(7u32);
    WeakCaller::call_0(wk.clone(), |t| *t += 1);
    assert_eq!(*rc.borrow(), 8);
    // `call` 把载荷原样交出去，返回值是 `()`。
    WeakCaller::call(wk.clone(), |t, a: u32| *t += a, 35);
    assert_eq!(*rc.borrow(), 43);
}

#[test]
fn dropped_target_is_silently_skipped() {
    let (rc, wk) = live(1u32);
    drop(rc);
    WeakCaller::call_0(wk.clone(), |_| panic!("expired handle"));
    WeakCaller::call(wk.clone(), |_, _: u32| panic!("expired handle"), 9);
    assert_eq!(wk.strong_count(), 0);
}

#[test]
fn dangling_weak_is_skipped() {
    let wk = Weak::<RefCell<u32>>::new();
    assert_eq!(wk.as_ptr().cast::<()>() as usize, DANGLING_WEAK);
    WeakCaller::call_0(wk.clone(), |_| panic!("dangling handle"));
    WeakCaller::call(wk, |_, _: u32| panic!("dangling handle"), 1);
}

#[test]
fn payload_reaches_the_callback() {
    let (rc, wk) = live(String::new());
    WeakCaller::call(wk.clone(), |s, who: &str| s.push_str(who), "abc");
    assert_eq!(&*rc.borrow(), "abc");
    // 16 字节载荷（两个整数寄存器）—— 对应 `GraphwarPlayerScreenControl` 那一行。
    WeakCaller::call(wk, |s, pair: (u64, u64)| s.push_str(&format!("{}+{}", pair.0, pair.1)), (2u64, 3u64));
    assert_eq!(&*rc.borrow(), "abc2+3");
}

#[test]
fn borrow_mut_is_what_panics() {
    let (rc, wk) = live(0u8);
    // 先取一个**共享**借用：`borrow_mut` 会失败，`borrow` 不会。
    let shared = rc.borrow();
    let msg = panic_message(|| WeakCaller::call_0(wk.clone(), |_| {})).expect("必须 panic");
    assert!(
        msg.contains("already borrowed"),
        "期望 already borrowed，实得 {msg:?}"
    );
    // 关键区分：`RefCell::borrow()` 的失败消息是 `already mutably borrowed`。
    assert!(
        !msg.contains("mutably"),
        "如果是 borrow() 的话消息会是 already mutably borrowed，实得 {msg:?}"
    );
    drop(shared);

    // 已经被可变借出时也一样 panic。
    let mut exclusive = rc.borrow_mut();
    let msg2 = panic_message(|| WeakCaller::call_0(wk.clone(), |_| {})).expect("必须 panic");
    assert!(msg2.contains("already borrowed"), "实得 {msg2:?}");
    *exclusive += 1;
    drop(exclusive);
    assert_eq!(*rc.borrow(), 1);
}

#[test]
fn reentrant_call_panics() {
    let (rc, wk) = live(0u32);
    WeakCaller::call(wk.clone(), |_, inner| {
        let msg = panic_message(|| WeakCaller::call_0(inner, |_| {})).expect("nested borrow");
        assert!(msg.contains("already borrowed"), "{msg}");
    }, wk);
    assert!(rc.try_borrow_mut().is_ok());
}

#[test]
fn strong_and_weak_counts_track_the_live_value() {
    let (rc, wk) = live(0u32);
    assert_eq!(Rc::strong_count(&rc), 1);
    assert_eq!(Rc::weak_count(&rc), 1);
    // 升级得到的强引用只活到调用结束，作为实参传入的弱引用被消耗。
    WeakCaller::call_0(wk, |_| {});
    assert_eq!(Rc::strong_count(&rc), 1);
    assert_eq!(Rc::weak_count(&rc), 0);
    // 句柄还活着（升级成功过），只是我们把自己的那一份交出去了。
    assert_eq!(*rc.borrow(), 0);
}

#[test]
fn weak_argument_is_one_word() {
    // 单寄存器 ABI：`cmn x0,#1` / `cmp $-1,%rdi` 直接拿实参当 `NonNull` 比。
    assert_eq!(std::mem::size_of::<Weak<RefCell<u64>>>(), 8);
    // `Weak` 有 niche（NonNull），所以 `Option` 不额外占字。
    assert_eq!(
        std::mem::size_of::<Option<Weak<RefCell<u64>>>>(),
        std::mem::size_of::<Weak<RefCell<u64>>>()
    );
    // RcBox 头：strong@0, weak@8, 借用标志@0x10, 值@0x18。
    assert_eq!(RCB_STRONG_OFFSET, 0);
    assert_eq!(RCB_WEAK_OFFSET, 8);
    assert_eq!(RCB_BORROW_OFFSET, 16);
    assert_eq!(RCB_VALUE_OFFSET, 24);
    assert_eq!(RCB_VALUE_OFFSET, RCB_BORROW_OFFSET + 8);
    assert_eq!(RCB_PREFIX, 24);
    assert_eq!(BORROW_WRITING, -1);
    assert_eq!(DANGLING_WEAK, usize::MAX);
    assert_eq!(DEALLOC_ALIGN, 8);
}

// ---------------------------------------------------------------------------
// 台账半（断言的是真二进制里读出来的数）
// ---------------------------------------------------------------------------

#[test]
fn counts_are_39_and_35_and_26() {
    assert_eq!(MONOS.len(), 39);
    assert_eq!(ARM64_MONOS.len(), 35);
    assert_eq!(TYPES.len(), 26);
    let call = MONOS.iter().filter(|m| m.method == Method::Call).count();
    let call0 = MONOS.iter().filter(|m| m.method == Method::Call0).count();
    assert_eq!((call, call0), (23, 16));
    let acall = ARM64_MONOS.iter().filter(|m| m.method == Method::Call).count();
    let acall0 = ARM64_MONOS.iter().filter(|m| m.method == Method::Call0).count();
    assert_eq!((acall, acall0), (21, 14));
    // 26 = 13 两个都有 + 10 只有 call + 3 只有 call_0
    let both = TYPES.iter().filter(|t| t.x86 == (true, true)).count();
    let only_call = TYPES.iter().filter(|t| t.x86 == (true, false)).count();
    let only_call0 = TYPES.iter().filter(|t| t.x86 == (false, true)).count();
    assert_eq!((both, only_call, only_call0), (13, 10, 3));
    assert_eq!(both + only_call + only_call0, TYPES.len());
}

#[test]
fn linux_entries_match_original_fdes() {
    let rows: Vec<Value> = include_str!("../fixtures/weak_caller_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    assert_eq!(rows.len(), MONOS.len());
    let mut next = 0x3d10e0;
    for (m, row) in MONOS.iter().zip(&rows) {
        assert_eq!(next, m.addr);
        assert_eq!(row["rva"], format!("{:#x}", m.addr));
        assert_eq!(row["fde"], m.len);
        assert_eq!(row["span"], m.len.next_multiple_of(16));
        next = m.addr + m.len.next_multiple_of(16);
        let (_, _, line, column) = ANCHORS.iter().find(|a| a.0 == m.method).unwrap();
        assert_eq!(row["location"], json!([line, column]));
        assert_eq!(row["dealloc"], json!([24 + m.size_of_t, 8]));

        // Rc::weak_count excludes the implicit weak held while strong > 0.
        #[derive(Default)]
        struct Probe {
            owner: Weak<RefCell<Probe>>,
            values: Vec<u64>,
        }
        impl Probe {
            fn capture(&mut self, payload: &[u64]) {
                self.values.push(self.owner.strong_count() as u64);
                self.values.push((self.owner.weak_count() + 1) as u64);
                let owner = self.owner.upgrade().unwrap();
                assert!(owner.try_borrow().is_err() && owner.try_borrow_mut().is_err());
                self.values.extend_from_slice(payload);
            }
        }
        let (rc, caller) = live(Probe::default());
        rc.borrow_mut().owner = caller.clone();
        let words = [0x0102030405060708u64, 0x1122334455667788u64];
        match (m.method, m.payload_words) {
            (Method::Call0, None) => WeakCaller::call_0(caller, |t| t.capture(&[])),
            (Method::Call, Some(1)) => WeakCaller::call(caller, |t, a| t.capture(&[a]), words[0]),
            (Method::Call, Some(2)) => WeakCaller::call(caller, |t, a: [u64; 2]| t.capture(&a), words),
            (Method::Call, None) => {
                assert_eq!(m.addr, 0x3d22a0);
                assert!(row["callback"].is_null());
                let (screen, handler) = live(GraphwarPlayScreenControl::default());
                WeakCaller::call(handler, |s, _| s.on_function_event(), words[0]);
                assert_eq!(row["writes"], json!([[0x8b, screen.borrow().function_event_dirty as u8]]));
                continue;
            }
            _ => panic!("unexpected payload at {:#x}", m.addr),
        }
        assert_eq!(row["callback"], json!(rc.borrow().values), "entry {:#x}", m.addr);
        assert_eq!(row["writes"], json!([]));
        assert!(rc.try_borrow_mut().is_ok());
        assert_eq!(row["after"], json!([Rc::strong_count(&rc), Rc::weak_count(&rc) + 1, 0]));
    }
    assert_eq!(next, 0x3d3410);
}

#[test]
fn lobby_callbacks_match_both_linux_destinations() {
    let row = include_str!("../fixtures/weak_caller_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str::<Value>(s).unwrap())
        .find(|row| row["rva"] == "0x3d2b50")
        .unwrap();
    let scene = lobby::Scene::default();
    let rc = GraphwarLobbyControl::new(scene.clone()).unwrap();
    let steps = row["lobby"].as_array().unwrap();
    assert_eq!(steps.len(), 4);
    for event in steps {
        scene.populate(&[7]);
        let global = match event["closure"].as_str().unwrap() {
            "0x3f0090" => false,
            "0x3f0070" => true,
            _ => unreachable!(),
        };
        assert_eq!(event["dest"], if global { "0x3ef7c0" } else { "0x3ef5f0" });
        scene.click(global);
        let state = scene.objects.borrow();
        assert_eq!(event["buttons"], json!([
            [0x18, state.pressed[0] as u8],
            [0x30, state.pressed[1] as u8],
        ]));
        assert_eq!(event["global_flag"], rc.borrow().show_global() as u8);
        let cleared = state.host.freed_rows.iter().map(|_| state.list.show_global() as u8)
            .collect::<Vec<_>>();
        assert_eq!(event["clears"], json!(cleared));
    }
}

#[test]
fn mac_type_arguments_and_android_weak_lifecycle() {
    let table = include_str!("../fixtures/weak_specializations.tsv");
    let rows: Vec<_> = table.lines().skip(1).map(|s| s.split('\t').collect::<Vec<_>>()).collect();
    assert_eq!(rows.len(), 40);
    for mono in MONOS {
        let address = format!("{:#x}", mono.addr);
        let row = rows.iter().find(|row| row[4] == address).unwrap();
        assert_eq!(row[1], mono.ty);
        assert_eq!(row[3], (mono.size_of_t + 24).to_string());
        match mono.method {
            Method::Call0 => assert_eq!((row[0], row[2]), ("call_0", "-")),
            Method::Call => {
                assert_eq!(row[0], "call");
                assert_eq!(row[2], if mono.ty == "GraphwarPlayerScreenControl" { "&str" } else { "&GraphwarEvent" });
            }
        }
    }
    let android = include_str!("../fixtures/android_weak_truth.jsonl");
    assert_eq!(android.lines().count(), ARM64_MONOS.len());
    for (line, mono) in android.lines().zip(ARM64_MONOS) {
        let row: Value = serde_json::from_str(line).unwrap();
        assert_eq!(row["rva"], format!("{:#x}", mono.addr));
        assert_eq!(row["symbol_hash"], mono.sym_hash);
        assert_eq!(row["size"], mono.len);
        assert_eq!(row["dealloc"], json!([mono.rcb_size, 8]));
        let linux = MONOS.iter().find(|m| m.method == mono.method && m.ty == mono.ty).unwrap();
        let original = include_str!("../fixtures/weak_caller_truth.jsonl").lines()
            .map(|s| serde_json::from_str::<Value>(s).unwrap())
            .find(|r| r["rva"] == format!("{:#x}", linux.addr)).unwrap();
        for field in ["location", "dealloc", "callback", "writes", "after"] {
            assert_eq!(row[field], original[field], "{} {}", mono.ty, field);
        }
    }
}

#[test]
fn arm64_rcb_size_matches_the_other_arch() {
    // 同一个 `T` 在两个架构上 `size_of::<T>()` 必须一样 —— 35 行逐一相等。
    for m in ARM64_MONOS.iter() {
        let t = TYPES
            .iter()
            .find(|t| t.name == m.ty)
            .unwrap_or_else(|| panic!("{} 不在 TYPES 里", m.ty));
        assert_eq!(
            m.rcb_size,
            RCB_PREFIX + t.size_of_t,
            "{} 的 RcBox 尺寸 {:#x} != 24 + {}",
            m.ty,
            m.rcb_size,
            t.size_of_t
        );
        // 分配对齐 39 处全是 8。
        assert_eq!(DEALLOC_ALIGN, 8);
    }
    // 反过来：x86 侧每一行的 size_of_t 也要等于 TYPES 里的值。
    for m in MONOS.iter() {
        let t = TYPES.iter().find(|t| t.name == m.ty).expect("TYPES 缺类型");
        assert_eq!(m.size_of_t, t.size_of_t, "{} 两处 size 不一致", m.ty);
    }
}

#[test]
fn every_mono_names_a_known_type() {
    for m in MONOS.iter() {
        assert!(
            TYPES.iter().any(|t| t.name == m.ty),
            "MONOS 里的 {} 不在 TYPES",
            m.ty
        );
        // `call` 一定有载荷位（除内联那一个）、`call_0` 一定没有。
        match m.method {
            Method::Call0 => assert_eq!(m.payload_words, None, "{:x}", m.addr),
            Method::Call => assert!(
                m.payload_words.is_some() || m.addr == 0x3d22a0,
                "{:x} 缺载荷位数",
                m.addr
            ),
        }
        // 每个 `call` 至少能指出一个 `f`（除内联置脏回调）。
        if m.f.is_empty() {
            assert!(
                m.addr == 0x3d22a0,
                "{:x} 没有 f 也没登记为例外",
                m.addr
            );
        }
    }
    for m in ARM64_MONOS.iter() {
        assert!(TYPES.iter().any(|t| t.name == m.ty), "{} 不在 TYPES", m.ty);
        assert_eq!(m.sym_hash.len(), 16, "{:x}", m.addr);
        assert_eq!(m.drop_slow.len(), 16, "{:x}", m.addr);
    }
}

#[test]
fn types_matrix_is_derivable_from_monos() {
    for t in TYPES.iter() {
        let has_call = MONOS
            .iter()
            .any(|m| m.ty == t.name && m.method == Method::Call);
        let has_call0 = MONOS
            .iter()
            .any(|m| m.ty == t.name && m.method == Method::Call0);
        assert_eq!(
            (has_call, has_call0),
            t.x86,
            "{} 的 x86 矩阵与 MONOS 对不上",
            t.name
        );
        let a_has_call = ARM64_MONOS
            .iter()
            .any(|m| m.ty == t.name && m.method == Method::Call);
        let a_has_call0 = ARM64_MONOS
            .iter()
            .any(|m| m.ty == t.name && m.method == Method::Call0);
        assert_eq!(
            (a_has_call, a_has_call0),
            t.arm64,
            "{} 的 arm64 矩阵与 ARM64_MONOS 对不上",
            t.name
        );
    }
    // 两个类型只有 x86 有外联单态化 —— arm64 那两位是「被内联了」，见 INLINED_CALL_SITES。
    let arm_missing: Vec<&str> = TYPES
        .iter()
        .filter(|t| t.arm64 == (false, false) && t.x86 != (false, false))
        .map(|t| t.name)
        .collect();
    assert_eq!(arm_missing, ["GraphwarEntityEffectManager", "GraphwarTargetManager"]);
    // 反向：没有「arm64 有、x86 没有」的类型。
    assert!(TYPES
        .iter()
        .all(|t| !(t.arm64 != (false, false) && t.x86 == (false, false))));
}

#[test]
fn ticks_are_the_payload_free_end() {
    // 「有没有载荷」是**唯一**的分界，而且分界看的是**被调函数的元数**，不是名字：
    // `T::tick` 的两个单态化都在 `call_0`，`handle_*` 的全部都在 `call`；
    // 但 `send_all_info_events` **两种都有** —— 它在 10 个类型上没有载荷、
    // 在 `GraphwarTeamManager` 上带载荷（`0x3d1d00` 同时列了
    // `handle_entity_removed_event` 与 `send_all_info_events`）。
    // ⇒ 这反证了 `call`/`call_0` 不是「按语义选哪个口」，而是「按元数拆的两个口」。
    for m in MONOS.iter() {
        for f in m.f.iter() {
            if f.ends_with("::tick") {
                assert_eq!(m.method, Method::Call0, "{f} 应当走 call_0");
            }
            if f.contains("handle_") {
                assert_eq!(m.method, Method::Call, "{f} 应当走 call");
            }
        }
    }
    let bare_send: Vec<&str> = MONOS
        .iter()
        .filter(|m| {
            m.method == Method::Call0
                && m.f.iter().any(|f| f.ends_with("send_all_info_events"))
        })
        .map(|m| m.ty)
        .collect();
    assert_eq!(bare_send.len(), 10, "实得 {bare_send:?}");
    let payload_send: Vec<&str> = MONOS
        .iter()
        .filter(|m| {
            m.method == Method::Call
                && m.f.iter().any(|f| f.ends_with("send_all_info_events"))
        })
        .map(|m| m.ty)
        .collect();
    assert_eq!(payload_send, ["GraphwarTeamManager"]);
    // 11 个类型有 `send_all_info_events`：10 个无载荷 + 1 个带载荷。
    assert_eq!(bare_send.len() + payload_send.len(), 11);
    // 交叉证据：`handle_entity_removed_event` 只出现在 `call` 里。
    assert!(MONOS
        .iter()
        .filter(|m| m.f.iter().any(|f| f.ends_with("handle_entity_removed_event")))
        .all(|m| m.method == Method::Call));
}

#[test]
fn anchors_are_the_two_borrow_mut_sites() {
    let locs: Vec<(Method, &str, u32, u32)> = ANCHORS.to_vec();
    assert_eq!(locs[0], (Method::Call0, "src/weak_caller.rs", 11, 28));
    assert_eq!(locs[1], (Method::Call, "src/weak_caller.rs", 17, 28));
    // 两个锚的**列号相同** ⇒ 两处 `borrow_mut` 的缩进与接收者表达式长度相同。
    assert_eq!(locs[0].2 + 6, locs[1].2, "17 - 11 必须恰好是 6");
    assert_eq!(locs[0].3, locs[1].3);
}

#[test]
fn production_borrow_sites_match_original_locations() {
    let source = include_str!("../../src/weak_caller.rs");
    let mut hits: Vec<(u32, u32)> = Vec::new();
    for (i, line) in source.lines().enumerate() {
        if let Some(col) = line.find("borrow_mut") {
            hits.push(((i + 1) as u32, (col + 1) as u32));
        }
    }
    assert_eq!(hits, vec![(11, 28), (17, 28)], "实现在 {hits:?}");
    assert_eq!(hits[0], (ANCHORS[0].2, ANCHORS[0].3));
    assert_eq!(hits[1], (ANCHORS[1].2, ANCHORS[1].3));
}

#[test]
fn the_40th_function_is_not_a_monomorphisation() {
    // 进度尺的 39 与 fixtures/module_map.tsv 的 40 差的就是它。
    assert!(MONOS.iter().all(|m| m.addr != 0x3d4fa0));
    assert!(MONOS.iter().all(|m| m.addr != 0x3d588c));
    assert_eq!(INLINED_CALL_SITES[0].0, 0x3d4fa0);
    assert!(INLINED_CALL_SITES[0].3.contains("graphwar_game_recorder"));
    // 两块的**上界**说明这 40 个函数的范围：0x3d10e0 .. 0x3d5260。
    let lo = MONOS.iter().map(|m| m.addr).min().unwrap();
    let hi = MONOS
        .iter()
        .map(|m| m.addr + m.len)
        .max()
        .unwrap()
        .min(0x3d5260);
    let inlined_hi = INLINED_CALL_SITES[0].0 + INLINED_CALL_SITES[0].1;
    assert_eq!((lo, hi.max(inlined_hi)), (0x3d10e0, 0x3d5260));
}
