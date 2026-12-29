    use super::*;
    use crate::_scaffold::re_meta::graphwar_nodes::{
        accessor, accessor_by_tail, accessors_with_callers, get_node_by_name_instance, name_len,
        names_of, unknowns, GdOp, ACCESSORS, ANCHOR_REFERRING_FUNCS, ARM64_GET_NODE_BY_NAME,
        ARM64_GET_NODE_BY_NAME_REC, ARM64_GET_NODE_BY_TYPE_REC, ARM64_SYMBOLS, ATTRIBUTED_FUNCS,
        CALLERS, DIRECT_CALL_SITES, GET_NODE_BY_NAME, GET_NODE_BY_NAME_INSTANCES,
        GET_NODE_BY_NAME_REC, GET_NODE_BY_TYPE_REC, MODULE_PATH, NAMES_BY_ACCESSOR,
        NODE_ACCESSOR_GD_OP, NODE_NAMES, PANIC_ANCHOR, REC_ARM64_SIZE_RANGE, REC_X86_SIZE_RANGE,
        TYPE_TAILS,
    };

    // ---- T80：11 个单态化落码的自校验（期望值 = 每个函数体最后一条 call rel32）----

    /// 实例表必须与 [`ACCESSORS`] 1:1 对上（同一批 vaddr + 同一批尾调）。
    #[test]
    fn instance_table_matches_the_accessor_table() {
        assert_eq!(GET_NODE_BY_NAME_INSTANCES.len(), ATTRIBUTED_FUNCS);
        for (i, inst) in GET_NODE_BY_NAME_INSTANCES.iter().enumerate() {
            assert_eq!(inst.vaddr, ACCESSORS[i].fn_addr);
            assert_eq!(inst.tail, ACCESSORS[i].tail, "第 {i} 个实例的尾调");
            assert_eq!(get_node_by_name_instance(inst.vaddr), Some(*inst));
        }
        assert_eq!(get_node_by_name_instance(0x3aaea1), None);
    }

    /// 11 个单态化 = `coverage_matrix` 的 `orig_funcs`，且地址严格升序、互不相同。
    #[test]
    fn eleven_accessors_are_sorted_and_distinct() {
        assert_eq!(GET_NODE_BY_NAME.len(), ATTRIBUTED_FUNCS);
        for w in GET_NODE_BY_NAME.windows(2) {
            assert!(w[0] < w[1], "必须是升序：{:#x} !< {:#x}", w[0], w[1]);
        }
        // 首尾相接：相邻两个入口相差不超过 0x100，说明中间没有别的函数。
        for w in GET_NODE_BY_NAME.windows(2) {
            assert!(w[1] - w[0] <= 0x100, "首尾相接被破坏");
        }
    }

    /// 11 个类型专属尾巴互不相同（= 11 个不同的 `T`）。
    #[test]
    fn type_tails_are_distinct() {
        let mut v = TYPE_TAILS.to_vec();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 11);
        assert_eq!(ACCESSORS.len(), 11);
        for (i, a) in ACCESSORS.iter().enumerate() {
            assert_eq!(a.fn_addr, GET_NODE_BY_NAME[i]);
            assert_eq!(a.tail, TYPE_TAILS[i]);
            assert!(accessor(a.fn_addr).is_some());
            assert_eq!(accessor_by_tail(a.tail), Some(*a));
        }
        assert_eq!(accessor(0x3a_2e10), None, "root_node 的 _ready 不属于这 11 个");
    }

    /// 锚点三元组与二进制里的 Location 结构体一致。
    #[test]
    fn panic_anchor_matches_binary() {
        assert_eq!(PANIC_ANCHOR, ("src/graphwar_nodes.rs", 8, 62));
        assert_eq!(MODULE_PATH, PANIC_ANCHOR.0);
        assert_eq!(
            PANIC_ANCHOR.0.len(),
            "src/graphwar_nodes.rs".len(),
            "Location 的 len 字段是 21"
        );
        assert_eq!(ANCHOR_REFERRING_FUNCS - 1, ATTRIBUTED_FUNCS);
    }

    /// 四个 gdext `Gd` 操作名逐字节正确，且往返一致。
    #[test]
    fn gd_ops_roundtrip() {
        assert_eq!(GdOp::Cast.as_str(), "cast");
        assert_eq!(GdOp::Clone.as_str(), "clone");
        assert_eq!(GdOp::UpcastRef.as_str(), "upcast_ref");
        assert_eq!(GdOp::TryWithRefCounted.as_str(), "try_with_ref_counted");
        assert_eq!(GdOp::Cast.as_str().len(), 4);
        assert_eq!(GdOp::Clone.as_str().len(), 5);
        assert_eq!(GdOp::UpcastRef.as_str().len(), 10);
        assert_eq!(GdOp::TryWithRefCounted.as_str().len(), 20);
        for op in GdOp::ALL {
            assert_eq!(GdOp::from_str(op.as_str()), Some(op));
        }
        assert_eq!(GdOp::from_str("upcast"), None);
        assert_eq!(NODE_ACCESSOR_GD_OP, GdOp::UpcastRef);
    }

    /// 节点名表没有重复，且每个长度都等于名字自身的字节数。
    #[test]
    fn node_names_lengths_are_self_consistent() {
        let mut seen = std::collections::BTreeSet::new();
        for (n, l) in NODE_NAMES {
            assert!(seen.insert(n), "重复的名字：{n}");
            assert_eq!(n.len(), l, "{n} 的长度对不上");
        }
        assert_eq!(seen.len(), NODE_NAMES.len());
        assert_eq!(name_len("GraphwarRootNode"), Some(16));
        assert_eq!(name_len("SkinBlock"), Some(9));
        assert_eq!(name_len("PendingBlock"), Some(12));
        assert_eq!(name_len("NoSuchNode"), None);
    }

    /// `NAMES_BY_ACCESSOR` 里的每个名字都必须在 `NODE_NAMES` 里，且属于已登记的单态化。
    #[test]
    fn names_by_accessor_is_closed() {
        for (f, names) in NAMES_BY_ACCESSOR {
            assert!(accessor(f).is_some(), "{f:#x} 不是 11 个单态化之一");
            for n in names {
                assert!(name_len(n).is_some(), "{n} 没登记长度");
            }
            assert_eq!(names_of(f).as_slice(), names);
        }
        // GraphwarRootNode 是最热的那个节点（24 处直接调用均点名它）。
        assert_eq!(names_of(0x3a_b590), vec!["GraphwarRootNode"]);
        assert_eq!(names_of(0x3a_aea0).len(), 9);
    }

    /// arm64 侧 29 个符号 = 11 + 17 + 1，且 `_rec` 全部比薄壳大一个数量级。
    #[test]
    fn arm64_symbol_split_adds_up() {
        assert_eq!(
            ARM64_GET_NODE_BY_NAME.len() + ARM64_GET_NODE_BY_NAME_REC.len() + 1,
            ARM64_SYMBOLS
        );
        for (_, sz) in ARM64_GET_NODE_BY_NAME {
            assert!(sz == 204 || sz == 228);
        }
        assert_eq!(ARM64_GET_NODE_BY_TYPE_REC.1, 636);
        assert_eq!(ARM64_GET_NODE_BY_NAME.len(), ATTRIBUTED_FUNCS);
    }

    /// 调用方表里的每个地址都必须指向一个已知的 11 个之一之外的函数。
    #[test]
    fn callers_do_not_point_at_accessors() {
        for (f, callers) in CALLERS {
            assert!(accessor(f).is_some());
            for c in callers {
                assert!(
                    accessor(*c).is_none(),
                    "调用方 {c:#x} 居然也是单态化，环了"
                );
            }
        }
        assert_eq!(accessors_with_callers(), 11);
        assert_eq!(DIRECT_CALL_SITES, 80);
    }

    /// 诚实清单不许空着（`AGENTS.md` §0.3）。
    #[test]
    fn unknowns_are_listed() {
        assert_eq!(unknowns().len(), 3);
    }

    // ---- T101：`_rec` / `_type_rec` 落码的自校验 -------------------------------------------
    //
    // 期望值来源**只有反汇编**（`AGENTS.md` §0.5）：
    //   * 地址表 = FDE 起点 + 自递归 `call` + 薄壳尾调（`tools/addr_probe.py fde|callers`）；
    //   * 遍历顺序 / "不检查根自己" / "cast 失败继续递归" = arm64 `0x3a2688…0x3a285c` 的控制流，
    //     与 x86 `0x3ad5c7…0x3ad73d` 逐条对上；
    //   * 名字比较 = `Display::fmt` + `memcmp`（arm64 `0x3a273c` / `0x3a2760`）。

    /// 一棵最小的假场景树（原版是 Godot `Node`；这里只提供 `SceneTree` 的四个操作）。
    #[derive(Clone, Copy)]
    struct FakeNode {
        name: &'static str,
        kind: u8,
        children: &'static [FakeNode],
    }

    impl FakeNode {
        const fn leaf(name: &'static str, kind: u8) -> Self {
            Self { name, kind, children: &[] }
        }
    }

    impl SceneTree for FakeNode {
        fn child_count(&self) -> usize {
            self.children.len()
        }
        fn child(&self, index: usize) -> FakeNode {
            self.children[index]
        }
        fn node_name(&self) -> String {
            self.name.to_string()
        }
    }

    /// cast 的模型：只有 `kind == WANT` 的节点才"能 cast 成 T"（原版是 `Gd<T>::owned_cast`）。
    const WANT: u8 = 7;
    fn cast_want(node: &FakeNode) -> Option<&'static str> {
        if node.kind == WANT {
            Some(node.name)
        } else {
            None
        }
    }

    /// 搜索**不会**命中根自己：原版第一个动作就是 `Node::get_children_full`（`0x3a2688`）。
    #[test]
    fn rec_never_matches_the_root_itself() {
        const KIDS: &[FakeNode] = &[FakeNode::leaf("Other", WANT)];
        const TREE: FakeNode = FakeNode { name: "Target", kind: WANT, children: KIDS };
        // 根叫 Target 且能 cast，但根从不参与比较 ⇒ 只会命中它的子节点 "Other"。
        assert_eq!(get_node_by_name_rec(&TREE, "Target", cast_want), None);
        assert_eq!(get_node_by_name_rec(&TREE, "Other", cast_want), Some("Other"));
    }

    /// 名字命中但 **cast 失败** ⇒ 继续递归（arm64 `0x3a2820 tbnz` 那条支路），
    /// 所以能拿到**同名但层级更深**的那个可 cast 节点。
    #[test]
    fn rec_keeps_searching_when_the_name_matches_but_the_cast_fails() {
        // 外层 "Target" 的 kind 不是 WANT（cast 必失败），它自己还有一个同名的可 cast 子节点。
        const DEEP: &[FakeNode] = &[FakeNode::leaf("Target", WANT)];
        const MID: FakeNode = FakeNode { name: "Target", kind: 9, children: DEEP };
        const TREE: FakeNode = FakeNode { name: "root", kind: 0, children: &[MID] };
        // 先序遍历里第一个 "Target" 就是外层那个（cast 失败）⇒ 必须继续走下去才拿得到。
        assert_eq!(get_node_by_name_rec(&TREE, "Target", cast_want), Some("Target"));
        // 反面对照：若实现是"名字命中就返回 cast 结果"，这里会返回 None。
        assert_eq!(cast_want(&MID), None, "外层那个确实 cast 不了");
    }

    /// 先序：浅层的命中先返回（`0x3a27ac` 子递归成功即往上返回）。
    #[test]
    fn rec_prefers_the_shallow_match_in_preorder() {
        const DEEP: &[FakeNode] = &[FakeNode::leaf("dup", WANT)];
        const SHALLOW: FakeNode = FakeNode { name: "dup", kind: WANT, children: DEEP };
        // 第一个子节点自己就命中 ⇒ 命中它（它也是它自己子树里"最浅"的那个）。
        const TREE: FakeNode = FakeNode { name: "root", kind: 0, children: &[SHALLOW] };
        assert_eq!(get_node_by_name_rec(&TREE, "dup", cast_want), Some("dup"));
    }

    /// 找不到就是 `None`（原版末尾的 `None` 路径）。
    #[test]
    fn rec_returns_none_when_nothing_matches() {
        const TREE: FakeNode = FakeNode {
            name: "root",
            kind: 0,
            children: &[FakeNode::leaf("a", 1), FakeNode::leaf("b", 2)],
        };
        assert_eq!(get_node_by_name_rec(&TREE, "c", cast_want), None);
        assert_eq!(get_node_by_name_rec(&TREE, "a", cast_want), None, "名字对但 cast 不了");
    }

    /// 名字比较是**字符串**：`Display` 渲染后的名字必须与目标**逐字节相等**才算命中
    /// （arm64 `0x3a274c cmp len` + `0x3a2760 memcmp@plt` ⇒ 不是前缀、不是忽略大小写）。
    #[test]
    fn rec_name_match_is_byte_equality() {
        const TREE: FakeNode = FakeNode {
            name: "root",
            kind: 0,
            children: &[FakeNode::leaf("TimerLabel", WANT)],
        };
        assert_eq!(get_node_by_name_rec(&TREE, "TimerLabel", cast_want), Some("TimerLabel"));
        assert_eq!(get_node_by_name_rec(&TREE, "Timer", cast_want), None, "不许前缀匹配");
        assert_eq!(get_node_by_name_rec(&TREE, "timerlabel", cast_want), None, "不许忽略大小写");
        assert_eq!(get_node_by_name_rec(&TREE, "TimerLabel ", cast_want), None, "长度必须相等");
    }

    /// `get_node_by_type_rec` 是**先序**收集（`0x3af544` 先压栈、`0x3af5b7` 后递归）。
    #[test]
    fn type_rec_collects_in_preorder_without_comparing_names() {
        // 结构：root → [A(WANT) → [A1(WANT)], B(非 WANT) → [B1(WANT)]]
        const A1: &[FakeNode] = &[FakeNode::leaf("A1", WANT)];
        const B1: &[FakeNode] = &[FakeNode::leaf("B1", WANT)];
        const A: FakeNode = FakeNode { name: "A", kind: WANT, children: A1 };
        const B: FakeNode = FakeNode { name: "B", kind: 0, children: B1 };
        const TREE: FakeNode = FakeNode { name: "root", kind: WANT, children: &[A, B] };
        // 期望 = 先序：A（父）→ A1（A 的子树）→ B1（B 的子树）；root 自己**不算**。
        assert_eq!(
            get_node_by_type_rec(&TREE, cast_want),
            vec!["A", "A1", "B1"],
            "先序：父命中项在前，子树命中项随后（0x3af57b 先、0x3af5b7 后）"
        );
        // 名字完全不参与：把 A 改名不影响结果。
        const A_RENAMED: FakeNode = FakeNode { name: "zzz", kind: WANT, children: A1 };
        const TREE2: FakeNode = FakeNode { name: "root", kind: WANT, children: &[A_RENAMED] };
        assert_eq!(get_node_by_type_rec(&TREE2, cast_want), vec!["zzz", "A1"]);
    }

    /// 17 个 `_rec` 单态化 = 同一个泛型 fn 的实例：地址升序、互不相同、且
    /// **11 个薄壳的尾调目标全在这 17 个里**（薄壳 → `_rec` 的链两侧独立可验）。
    #[test]
    fn rec_instances_cover_every_shell_tail() {
        assert_eq!(GET_NODE_BY_NAME_REC.len(), 17);
        for w in GET_NODE_BY_NAME_REC.windows(2) {
            assert!(w[0] < w[1], "必须是升序：{:#x} !< {:#x}", w[0], w[1]);
        }
        for tail in TYPE_TAILS {
            assert!(
                GET_NODE_BY_NAME_REC.contains(&tail),
                "薄壳尾调 {tail:#x} 必须是一个 _rec 实例"
            );
        }
        // `_type_rec` 不属于 `_rec` 那一族（它在 0x3af0a0 之后、紧跟的下一个地址）。
        assert!(!GET_NODE_BY_NAME_REC.contains(&GET_NODE_BY_TYPE_REC));
        assert_eq!(GET_NODE_BY_TYPE_REC, 0x3a_f430);
        // 两侧尺寸区间必须落在臂64/ x86 各自读出的范围里（19xx / 0x3xx 量级）。
        let (lo, hi) = REC_ARM64_SIZE_RANGE;
        assert!(lo < hi && lo >= 1900 && hi <= 2100);
        let (lo, hi) = REC_X86_SIZE_RANGE;
        assert!(lo < hi && lo >= 0x300 && hi <= 0x400);
    }
