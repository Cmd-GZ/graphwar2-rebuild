//! `graphwar_ban_list` / `graphwar_version` 的验收（T109 落码的两个**分母外模块**）。
//!
//! 两个模块此前连 `docs/coverage-matrix.tsv` 都没有行（`panic::Location` = 0 条 ⇒
//! Location 口径的模块清单看不见它们）。本文件钉住的是**指令级事实**：
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `ban_list_size_matches_module_registry` | `size_of` 与注册表 `size: 96` 一致 | **观测**（`0x408460` 的字段偏移 + vtable `size`） |
//! | `empty_ban_list_bans_nobody` | 表 B `items==0` ⇒ false | **观测**（`0x408470 ldur/cbz`） |
//! | `unknown_connection_is_not_banned` | 表 B 查不到 ⇒ false | **观测**（探测循环未命中） |
//! | `connection_known_but_table_a_empty` | 表 A `items==0` ⇒ false | **观测**（`0x408524 ldr/cbz`） |
//! | `banned_only_when_both_tables_hit` | 两表都命中 ⇒ true | **观测**（`0x40868c mov w0,#1`） |
//! | `ban_target_variants_are_distinct` | 两个变体不相等、可作键 | **观测**（判定位 LSB） |
//! | `full_version_is_the_compile_time_literal` | `"2.0.60"` | **观测**（`0x391410/0x39140c/0x391448/0x391474`） |

#![allow(dead_code)]

use gw2_rebuild::_scaffold::re_meta::{
    graphwar_ban_list::{RC_INNER_SIZE, SIZE},
    graphwar_module_container,
};
use gw2_rebuild::graphwar_ban_list::{BanTarget, GraphwarBanList};
use gw2_rebuild::graphwar_version::{graphwar_version_get_full_version, FULL_VERSION};

#[test]
fn ban_list_size_matches_module_registry() {
    // 一条来自本模块指令（字段偏移算出 0x60），一条来自注册表 vtable 的 size 字 —— 两条独立证据。
    assert_eq!(SIZE, 96);

    assert_eq!(std::mem::size_of::<GraphwarBanList>(), SIZE);
    assert_eq!(std::mem::size_of::<BanTarget>(), 17);
    assert_eq!(std::mem::size_of::<(u32, BanTarget)>(), 24);
    let entry = graphwar_module_container::find("GraphwarBanList").expect("注册表里应有 GraphwarBanList");
    assert_eq!(entry.size as usize, SIZE, "注册表 size 必须与本模块算出的 0x60 相同");
    assert_eq!(entry.module_path, "graphwar_ban_list");
    // 原版 `new` 分配的 120 = RcInner<RefCell<..>> = 8(strong)+8(weak)+8(borrow)+96(value)
    assert_eq!(RC_INNER_SIZE, 0x78);
    assert_eq!(RC_INNER_SIZE, 16 + 8 + SIZE);
}

#[test]
fn empty_ban_list_bans_nobody() {
    let shared = GraphwarBanList::new();
    let list = shared.borrow();
    // 0x408470 ldr x8,[x0,#0x48]; cbz x8 → 0x408678(mov w0,wzr)
    assert!(!list.is_connection_banned(0));
    assert!(!list.is_connection_banned(7));
    assert!(!list.is_connection_banned(u32::MAX));
}

fn v4(addr:u32) -> BanTarget {
    addr.to_be_bytes().into()
}

fn v6(hi:u64,lo:u64) -> BanTarget {
    ((u128::from(hi) << 64) | u128::from(lo)).to_be_bytes().into()
}

#[test]
fn unknown_connection_is_not_banned() {
    let mut list = GraphwarBanList::default();
    list.banned.insert(v4(1));
    list.by_connection.insert(42, v4(1));
    // 表 B 非空，但查不到 43 ⇒ false（探测循环走到底 → 0x408678）
    assert!(list.is_connection_banned(42));
    assert!(!list.is_connection_banned(43));
}

#[test]
fn connection_known_but_table_a_empty() {
    let mut list = GraphwarBanList::default();
    // 只有表 B（`+0x30`）有内容，表 A（`+0x00`）为空 ⇒ 0x408524 的空判直接 false
    list.by_connection.insert(42, v6(0x11, 0x22));
    assert!(!list.is_connection_banned(42));
}

#[test]
fn banned_only_when_both_tables_hit() {
    let mut list = GraphwarBanList::default();
    list.by_connection.insert(42, v6(0x11, 0x22));
    list.banned.insert(v6(0x11, 0x22));
    assert!(list.is_connection_banned(42));

    // 表 A 里只有**别的**值 ⇒ 不命中 ⇒ false
    let mut other = GraphwarBanList::default();
    other.by_connection.insert(42, v6(0x11, 0x22));
    other.banned.insert(v6(0x11, 0x23));
    assert!(!other.is_connection_banned(42));

    // IPv4 地址同样能命中（两个变体共用同一条"两表都命中"路径）
    let mut word = GraphwarBanList::default();
    word.by_connection.insert(7, v4(9));
    word.banned.insert(v4(9));
    assert!(word.is_connection_banned(7));
}

#[test]
fn ban_target_variants_are_distinct() {
    // 判定位（value+0 的最低位）决定读 4 字节还是 16 字节 ⇒ 两类值不可能相等
    assert_ne!(v4(0), v6(0, 0));
    assert_eq!(v4(5), v4(5));
    assert_eq!(v6(1, 2), v6(1, 2));
}

#[test]
fn full_version_is_the_compile_time_literal() {
    // "2.0.60" 的 6 个字节逐个来自立即数：'2' 0x32 / '.' 0x2e / '0' 0x30 / '.' 0x2e / '6' 0x36 / '0' 0x30
    assert_eq!(FULL_VERSION, "2.0.60");
    assert_eq!(FULL_VERSION.len(), 6);
    assert_eq!(graphwar_version_get_full_version(), FULL_VERSION);
    let s = graphwar_version_get_full_version();
    assert_eq!(s.as_bytes(), &[0x32, 0x2e, 0x30, 0x2e, 0x36, 0x30]);
}
