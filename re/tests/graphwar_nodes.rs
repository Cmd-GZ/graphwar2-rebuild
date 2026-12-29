//! `graphwar_nodes.rs` 的复原验收。
//!
//! ⚠️ 按 `AGENTS.md` §0.2：**这些断言是回归保护，不是复原证据。**
//! 每一条右侧的真值都能指到反汇编地址 / arm64 符号名，出处见
//! `src/graphwar_nodes.rs` 的文档注释与 `docs/16-client.md` §28。
//!
//! `tools/graphwar_nodes_oracle.py --check --library client/libgw2_rebuild.so`
//! 还会比较调试构建中实际产生的 29 个方法与类型组合。

#[path = "support/nodes_model.rs"]
mod graphwar_nodes;
use graphwar_nodes::*;
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::re_meta::graphwar_nodes::{
    accessor, accessor_by_tail, accessors_with_callers, name_len, names_of, unknowns, GdOp,
    ACCESSORS, ANCHOR_REFERRING_FUNCS, ARM64_GET_NODE_BY_NAME, ARM64_GET_NODE_BY_NAME_REC,
    ARM64_GET_NODE_BY_TYPE_REC, ARM64_SYMBOLS, ATTRIBUTED_FUNCS, CALLERS, CONTESTED_FN,
    DIRECT_CALL_SITES, GD_OP_WRAPPER_A, GD_OP_WRAPPER_B, GET_NODE_BY_NAME,
    GET_NODE_BY_NAME_REC, GET_NODE_BY_TYPE_REC, NAMES_BY_ACCESSOR, NAME_SOURCE,
    NODE_ACCESSOR_GD_OP, NODE_NAMES, PANIC_ANCHOR, PANIC_LOCATION_SLOT, REC_CLASSES, TYPE_TAILS,
};
use serde_json::{json, Value};
use std::cell::RefCell;

/// 判据 1：11 个单态化 —— 数与 `coverage_matrix` 的 `orig_funcs` 相同，地址严格升序、
/// 首尾相接（相邻入口差 ≤ 0x100，中间没有别的函数）。
///
/// 二进制依据：`0x3aaea0, 0x3aafa0, 0x3ab0a0, 0x3ab190 … 0x3ab890` 这 11 个入口
/// 在 `.eh_frame`（`tools/loc_xrefs.py` 的 FDE 表）里 FDE 长 226 或 249 字节，计入对齐后入口间隔为 240 或 256 字节。
#[test]
fn judgement_1_eleven_thunks_are_contiguous() {
    assert_eq!(GET_NODE_BY_NAME.len(), 11);
    assert_eq!(GET_NODE_BY_NAME.len(), ATTRIBUTED_FUNCS);
    assert_eq!(GET_NODE_BY_NAME[0], 0x3aaea0);
    assert_eq!(GET_NODE_BY_NAME[10], 0x3ab890);
    for w in GET_NODE_BY_NAME.windows(2) {
        assert!(w[0] < w[1]);
        assert!(w[1] - w[0] <= 0x100, "0x{:x} 与 0x{:x} 之间还有别的函数", w[0], w[1]);
    }
}

/// 判据 2：唯一锚 `src/graphwar_nodes.rs:8:62`，`len = 21`。
///
/// 二进制依据：`.data.rel.ro` 的 `0x951678` 处 24 字节 = `{ptr, len=0x15, line=8, col=0x3e}`；
/// `ptr` 由 `R_X86_64_RELATIVE` 写入，addend 指向字面量 `src/graphwar_nodes.rs`。
#[test]
fn judgement_2_panic_anchor_is_the_only_one() {
    assert_eq!(PANIC_ANCHOR.0, "src/graphwar_nodes.rs");
    assert_eq!(PANIC_ANCHOR.0.len(), 21);
    assert_eq!(PANIC_ANCHOR.1, 8);
    assert_eq!(PANIC_ANCHOR.2, 62);
    assert_eq!(PANIC_LOCATION_SLOT, 0x951678);
}

/// 判据 3：12 个函数引用该锚，扣掉被判 contested 的 `0x3a2e10`（`GraphwarRootNode::_ready`）
/// 之后正好 11 个 —— 这是"11 个可归属函数"的完整推导。
#[test]
fn judgement_3_contested_one_is_excluded() {
    assert_eq!(ANCHOR_REFERRING_FUNCS, 12);
    assert_eq!(ANCHOR_REFERRING_FUNCS - 1, ATTRIBUTED_FUNCS);
    assert_eq!(CONTESTED_FN, 0x3a2e10);
    assert_eq!(accessor(CONTESTED_FN), None, "root_node 的 _ready 不属于本模块的 11 个");
    // 0x3a2e10 紧邻第一个单态化之前：0x3a2e10 + 0x26d0 = 0x3a54e0，其后才是 0x3aaea0。
    assert!(CONTESTED_FN < GET_NODE_BY_NAME[0]);
}

/// 判据 4：11 个类型专属尾巴互不相同 ⇒ 11 个不同的 `T`（但 `T` 是什么仍是未知）。
#[test]
fn judgement_4_eleven_distinct_type_tails() {
    let mut v = TYPE_TAILS.to_vec();
    v.sort_unstable();
    v.dedup();
    assert_eq!(v.len(), 11);
    assert_eq!(ACCESSORS.len(), 11);
    // 尾巴都不落在 11 个入口上（它们是另一批 monomorph，不是薄壳本身）。
    for a in ACCESSORS {
        assert!(accessor(a.tail).is_none());
        assert_eq!(accessor_by_tail(a.tail), Some(a));
    }
}

/// 判据 5：`upcast_ref` + "Upcast failed" 是这 11 个函数体的唯一 `Gd` 操作。
///
/// 二进制依据：11 个函数体里 `lea ...%r12` 的立即数全是 `0x1bd8f2`（`upcast_ref`，10 字节），
/// panic 字面量是 `0x1bd8fc`（47 字节 = "Upcast failed. This is a bug; please report it."）。
#[test]
fn judgement_5_accessor_op_is_upcast_ref() {
    assert_eq!(NODE_ACCESSOR_GD_OP, GdOp::UpcastRef);
    assert_eq!(GD_OP_WRAPPER_A, 0x4068f0);
    assert_eq!(GD_OP_WRAPPER_B, 0x4066c0);
    // 全表只有这四个操作名（181 + 295 个调用点逐条扫过）。
    assert_eq!(GdOp::ALL.len(), 4);
    for op in GdOp::ALL {
        assert_eq!(GdOp::from_str(op.as_str()), Some(op));
    }
}

/// 判据 6：节点名表的长度列自洽，且 11 条与 `docs/16` §16.2.1 早已量过的名字重合。
#[test]
fn judgement_6_node_name_lengths() {
    for (n, l) in NODE_NAMES {
        assert_eq!(n.len(), l, "{n} 的长度应是 {l}");
    }
    // 与 §16.2.1 重合的 11 条（那边量的是 `.rodata` 地址，这边量的是长度）。
    let cross = [
        ("RoomNameLineEdit", 16),
        ("AxisModeButton", 14),
        ("FunctionModeButton", 18),
        ("TurnModeButton", 14),
        ("TurnTimeButton", 14),
        ("LockButton", 10),
        ("ChatButtonSetup", 15),
        ("ChatButtonPlay", 14),
        ("ChatPopUp", 9),
        ("ChatBox", 7),
        ("ChatLineEdit", 12),
    ];
    for (n, l) in cross {
        assert_eq!(name_len(n), Some(l), "{n} 与 §16.2.1 对不上");
    }
}

/// 判据 7：`GraphwarRootNode` 是本模块最热的实参（24 个调用点均点名它）。
#[test]
fn judgement_7_root_node_is_the_hottest_name() {
    assert_eq!(name_len("GraphwarRootNode"), Some(16));
    assert_eq!(names_of(0x3ab590), vec!["GraphwarRootNode"]);
    // 调用方里包含本仓库已实现的三个界面控制器。
    let callers = CALLERS.iter().find(|(f, _)| *f == 0x3ab590).unwrap().1;
    assert!(callers.contains(&0x4f7940), "player_screen_control::skin_button_pressed 必须在内");
    assert!(callers.contains(&0x4e6480), "player_showcase::ready 必须在内");
    assert!(callers.contains(&0x4b4130), "entity_drawer::ready 必须在内");
}

/// 判据 8：arm64 的 29 个符号 = 11 + 17 + 1，且薄壳/递归的大小差一个数量级。
#[test]
fn judgement_8_arm64_symbol_split() {
    assert_eq!(ARM64_SYMBOLS, 29);
    assert_eq!(ARM64_GET_NODE_BY_NAME.len(), 11);
    assert_eq!(ARM64_GET_NODE_BY_NAME_REC.len(), 17);
    assert_eq!(ARM64_GET_NODE_BY_NAME.len() + ARM64_GET_NODE_BY_NAME_REC.len() + 1, ARM64_SYMBOLS);
    assert_eq!(ARM64_GET_NODE_BY_TYPE_REC.1, 636);
    // 薄壳 204/228；递归体 772–816 ⇒ 后者至少大 3 倍。
    for (_, sz) in ARM64_GET_NODE_BY_NAME {
        assert!(sz == 204 || sz == 228);
    }
    assert_eq!(NAME_SOURCE, "android-2.0.60-arm64 .symtab");
}

/// 判据 9：`NAMES_BY_ACCESSOR` 闭合（每个名字都登记了长度、每个单态化都存在）。
#[test]
fn judgement_9_names_by_accessor_is_closed() {
    for (f, names) in NAMES_BY_ACCESSOR {
        assert!(accessor(f).is_some());
        assert_eq!(names_of(f).as_slice(), names);
        for n in names {
            assert!(name_len(n).is_some(), "{n} 没登记长度");
        }
    }
    // 已配对的固定名字去重后共 42 条。
    let uniq: std::collections::BTreeSet<&str> =
        NAMES_BY_ACCESSOR.iter().flat_map(|(_, ns)| ns.iter().copied()).collect();
    assert_eq!(uniq.len(), NODE_NAMES.len());
}

/// 判据 10：调用点合计 80，且没有任何调用方本身就是 11 个单态化之一（不成环）。
#[test]
fn judgement_10_callers_do_not_form_a_cycle() {
    assert_eq!(DIRECT_CALL_SITES, 80);
    assert_eq!(accessors_with_callers(), 11);
    for (f, callers) in CALLERS {
        assert!(accessor(f).is_some());
        assert!(!callers.is_empty(), "0x{f:x} 没有直接调用点");
        for c in callers {
            assert!(accessor(*c).is_none(), "调用方 0x{c:x} 也是单态化，成环了");
        }
    }
}

/// 判据 11：诚实清单在（`AGENTS.md` §0.3：做不到的必须写出来）。
#[test]
fn judgement_11_unknowns_are_declared() {
    let u = unknowns();
    assert!(u.iter().any(|s| s.contains("arm64")));
    assert!(!u.iter().any(|s| s.contains("T 是什么类型")));
}

fn address(v: &Value) -> u64 {
    u64::from_str_radix(v.as_str().unwrap().trim_start_matches("0x"), 16).unwrap()
}

struct ProbeNode<'a> {
    id: u64,
    target: &'a str,
    visited: &'a RefCell<Vec<u64>>,
}

impl ProbeNode<'_> {
    fn children(&self) -> &'static [u64] {
        match self.id {
            1 => &[2, 3, 6],
            2 => &[4],
            3 => &[5],
            4 => &[7],
            _ => &[],
        }
    }
}

impl SceneTree for ProbeNode<'_> {
    fn child_count(&self) -> usize {
        self.children().len()
    }

    fn child(&self, index: usize) -> Self {
        let id = self.children()[index];
        self.visited.borrow_mut().push(id);
        Self { id, ..*self }
    }

    fn node_name(&self) -> String {
        match self.id {
            4 => {
                let mut other = self.target.to_owned();
                other.pop();
                other.push(if self.target.is_ascii() { 'a' } else { 'α' });
                other
            }
            5 => format!("{}!", self.target),
            _ => self.target.to_owned(),
        }
    }
}

#[test]
fn class_registry_and_dfs_match_the_linux_entries() {
    let mut callers = 0;
    let mut entries = Vec::new();
    let rows: Vec<Value> = include_str!("../fixtures/graphwar_nodes_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(rows.len(), GET_NODE_BY_NAME_REC.len() + 1);
    for (i, row) in rows.iter().enumerate() {
        let rec = address(&row["rec"]);
        if rec == GET_NODE_BY_TYPE_REC {
            assert_eq!(row["target"], "Button");
        } else {
            assert_eq!(GET_NODE_BY_NAME_REC[i], rec);
            assert_eq!(REC_CLASSES[i], row["target"]);
        }
        if let Some(entry) = row.get("entry") {
            let addr = address(entry);
            entries.push(addr);
            assert_eq!(accessor(addr).unwrap().tail, rec);
            assert_eq!(row["root_panic"], json!([PANIC_ANCHOR.1, PANIC_ANCHOR.2]));
            let mut found = Vec::new();
            let mut owners = Vec::new();
            for site in row["callsites"].as_array().unwrap() {
                callers += 1;
                owners.push(address(&site[1]));
                if let Some(name) = site[2].as_str() {
                    if !found.contains(&name) {
                        found.push(name);
                    }
                } else {
                    assert_eq!(site[0], "0x4189df");
                }
            }
            owners.sort_unstable();
            owners.dedup();
            assert_eq!(owners, CALLERS.iter().find(|x| x.0 == addr).unwrap().1, "{addr:#x}");
            assert_eq!(names_of(addr), found, "{addr:#x}");
        }
        for (key, accepts) in [("first", &[1, 3, 6, 7][..]), ("last", &[6][..]), ("miss", &[][..])] {
            let seen = RefCell::new(Vec::new());
            let casts = RefCell::new(Vec::new());
            let target = row["fixed"].as_str().unwrap_or("目标β");
            let tree = ProbeNode { id: 1, target, visited: &seen };
            let check = |n: &ProbeNode<'_>| {
                casts.borrow_mut().push(n.id);
                accepts.contains(&n.id).then_some(n.id)
            };
            let result = if rec == GET_NODE_BY_TYPE_REC {
                json!(get_node_by_type_rec(&tree, check))
            } else {
                json!(get_node_by_name_rec(&tree, target, check))
            };
            assert_eq!(row[key]["found"], result, "{rec:#x} {key}");
            assert_eq!(row[key]["visited"], json!(seen.borrow().as_slice()));
            assert_eq!(row[key]["cast"], json!(casts.borrow().as_slice()));
        }
    }
    entries.sort_unstable();
    assert_eq!(entries, GET_NODE_BY_NAME);
    assert_eq!(callers, DIRECT_CALL_SITES);
}
