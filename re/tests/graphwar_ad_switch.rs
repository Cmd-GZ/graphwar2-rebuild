//! `graphwar_ad_switch.rs` 的复验收据（逐条对拍 `src/graphwar_ad_switch.rs`）。
//!
//! ⚠️ 按 `AGENTS.md` §0.2 / §0.5：**这些断言是回归保护，不是复原证据。**
//!
//! 地址口径：本文件的地址是 **ELF 虚地址**（`objdump` 口径，Ghidra = +`0x100000`）；
//! 引自 `docs/19-android.md` 的地址是 **Android arm64**，下文标明。

use gw2_rebuild::graphwar_ad_switch as ads;
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::graphwar_ad_switch_model::AdSwitch;

/// 2.0.60 的桌面构建直接返回 false。Android 才将字段取反。
#[test]
fn unowned_on_the_three_desktop_targets_still_returns_false() {
    assert!(ads::DEFAULT_OWNED);
    #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
    assert!(!ads::ads_enabled_from_owned(false));
    #[cfg(target_os = "android")]
    assert!(ads::ads_enabled_from_owned(false));
    assert!(!ads::ads_enabled_from_owned(true));

    #[cfg(not(feature = "player-build"))]
    {
        let s = AdSwitch::new();
        assert_eq!(s.owned(), true);
        assert_eq!(s.are_ads_enabled(), false, "首次启动：广告关闭");
        assert_eq!(AdSwitch::default(), s);
        assert_eq!(
            AdSwitch::with_owned(false).are_ads_enabled(),
            ads::ads_enabled_from_owned(false)
        );
    }
}

/// 判据 2：`owned` 在实例结构里的偏移是 `+0x18`。
///
/// 真值：`docs/19` §2.10① —— gdext 的实例结构偏移定标 + 跨类判别器
/// （另一个 Control 派生类在同槽写 `3`）。
#[test]
fn original_release_owned_field_offset_is_0x18() {
    assert_eq!(ads::OWNED_FIELD_OFFSET, 0x18);
}

#[cfg(all(
    feature = "gdext-bindings",
    not(feature = "player-build"),
    target_pointer_width = "64"
))]
#[test]
fn compiled_owned_field_offset_includes_debug_rtti() {
    let extra = if cfg!(debug_assertions) { 8 } else { 0 };
    assert_eq!(ads::live_owned_field_offset(), 0x18 + extra);
}

/// 判据 3：`get_ad_unit_id()` 返回 38 字节字面量，且**唯一**引用它的是
/// `get_ad_unit_id` 的两个 trampoline。
///
/// 真值：`.rodata` `0x1c43ff`，长度 38（`docs/19` §3.0.3 的 arm64 地址是
/// `0x19dd6c`，长度同为 38）；`0x42e500` / `0x42e920` 两处 `lea` 指向它，
/// 而这两个函数正是 `0x4f0430` / `0x4f0370` 两个注册闭包调用的 trampoline。
#[cfg(not(feature = "player-build"))]
#[test]
fn ad_unit_id_is_38_bytes_and_points_at_the_test_unit() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    assert_eq!(ads::AD_UNIT_ID.len(), 38);
    assert_eq!(ads::AD_UNIT_ID.len() as u32, ads_meta::AD_UNIT_ID_LEN);
    assert_eq!(
        ads::AD_UNIT_ID,
        "ca-app-pub-3940256099942544/6300978111",
        "桌面原版使用测试单元，Android 使用另一字面量"
    );
    let unit_id = if cfg!(target_os = "android") {
        ads::ANDROID_AD_UNIT_ID
    } else {
        ads::AD_UNIT_ID
    };
    assert_eq!(AdSwitch::new().get_ad_unit_id(), unit_id);
    // 引用这条字面量的两条指令就是 get_ad_unit_id 的两个 trampoline
    assert_eq!(ads_meta::AD_UNIT_ID_REFS, [0x42e500, 0x42e920]);
    assert_eq!(
        ads_meta::AD_UNIT_ID_REFS,
        [ads_meta::EXPORTS[1].trampoline_b, ads_meta::EXPORTS[1].trampoline_a]
    );
}

/// Linux 六个带本文件行号的注册入口含四个初始化入口和两个注册驱动。
/// 两个 getter 各自另有 ptrcall 与 varcall 包装入口。
#[cfg(not(feature = "player-build"))]
#[test]
fn six_source_anchored_registration_entries() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    assert_eq!(ads_meta::FUNCTIONS.len(), 6);
    let mut addrs: Vec<u64> = ads_meta::FUNCTIONS.iter().map(|f| f.vaddr).collect();
    addrs.sort_unstable();
    assert_eq!(
        addrs,
        vec![0x4e5100, 0x4e5280, 0x4e9730, 0x4e98e0, 0x4e9af0, 0x4e9c90]
    );
    for f in ads_meta::FUNCTIONS.iter() {
        assert_eq!(ads_meta::ghidra(f.vaddr), f.vaddr + 0x100000);
        // 每个都引用了本文件的 Location（归属证据）
        assert!(f.anchor.is_some());
    }
    // 只有三行 Location ⇒ 原版这个文件很短（docs/02 §18 A 表：7–45 行）
    assert_eq!(ads_meta::ANCHOR_LINES, [(7, 10), (14, 1), (45, 1)]);
}

/// 判据 5：这个类对外只有两个 getter，没有 setter。
///
/// 真值：注册闭包只注册了 `are_ads_enabled` / `get_ad_unit_id`
/// （`.rodata` `0x1c4425` 长度 15 / `0x1c4434` 长度 14）；
/// 4 个闭包的 trampoline 各两个，成对出现（ptrcall + varcall）。
#[cfg(not(feature = "player-build"))]
#[test]
fn two_exports_only_getters() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    let names: Vec<&str> = ads_meta::EXPORTS.iter().map(|e| e.name).collect();
    assert_eq!(names, ["are_ads_enabled", "get_ad_unit_id"]);
    for e in ads_meta::EXPORTS.iter() {
        assert_eq!(e.name.len() as u32, e.name_len, "{}", e.name);
        assert!(ads_meta::export(e.name).is_some());
    }
    // 没有 set_owned / set_ads_enabled 之类
    for absent in ["set_owned", "set_ads_enabled", "unlock", "lock"] {
        assert!(ads_meta::export(absent).is_none(), "{absent} 不应存在");
    }
}

/// 判据 6：`owned` 只能被 `GraphwarRootNode` 的两个购买回调改。
///
/// 真值：`docs/19` §2.10③ —— 穷举全 `.text` 落在 `[reg,#0x18]` 的 167 处字节写，
/// 只有 `purchase_confirmed`（arm64 `0x3a658c`，写 1）与 `purchase_denied`
/// （arm64 `0x3a61b0`，写 0）属于本类；本模块**没有**任何写点。
#[cfg(not(feature = "player-build"))]
#[test]
fn owned_is_written_only_by_the_root_node() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    assert!(ads_meta::MODULE_HAS_NO_OWNED_WRITER);
    assert_eq!(ads_meta::OWNED_WRITERS.len(), 2);
    assert_eq!(
        ads_meta::OWNED_WRITERS[0].0,
        "GraphwarRootNode::purchase_confirmed"
    );
    assert_eq!(ads_meta::OWNED_WRITERS[0].1, true);
    assert_eq!(ads_meta::OWNED_WRITERS[1].0, "GraphwarRootNode::purchase_denied");
    assert_eq!(ads_meta::OWNED_WRITERS[1].1, false);

    // 两个回调的效果与 AdSwitch 的方法一致
    let mut s = AdSwitch::new();
    s.purchase_denied();
    assert!(!s.owned());
    assert_eq!(s.are_ads_enabled(), ads::ads_enabled_from_owned(false));
    s.purchase_confirmed();
    assert_eq!(s.are_ads_enabled(), false);
}

/// 判据 7：本模块**不是**联机层，广告视图的开关在别的模块里。
///
/// 真值：`docs/16-client.md` §15 —— 命令 → `0x3af850` →
/// `call_deferred("create_ad_view")` / `("destroy_ad_view")`；
/// `graphwar_backend.rs` 与广告无关（`docs/19` 更正了 `docs/02` §14.4 的旧归类）。
#[cfg(not(feature = "player-build"))]
#[test]
fn ad_view_chain_is_outside_this_module() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    assert_eq!(ads_meta::AD_VIEW_CHAIN.0, "create_ad_view");
    assert_eq!(ads_meta::AD_VIEW_CHAIN.1, "destroy_ad_view");
    assert_eq!(ads_meta::AD_VIEW_CHAIN.2, 0x3af850);
    // 本模块既没有 create_ad_view 也没有 destroy_ad_view 的字面量
    assert!(ads_meta::export("create_ad_view").is_none());
    assert!(ads_meta::export("destroy_ad_view").is_none());
}

/// 判据 8：类名/源文件名/未知项都写清楚了。
#[cfg(not(feature = "player-build"))]
#[test]
fn class_identity_and_unknowns() {
    use gw2_rebuild::_scaffold::re_meta::graphwar_ad_switch as ads_meta;
    assert_eq!(ads::CLASS, "GraphwarAdSwitch");
    assert_eq!(ads::CLASS.len() as u32, ads_meta::CLASS_LEN);
    assert_eq!(ads_meta::CLASS_LITERAL, 0x19e6a0);
    assert_eq!(ads_meta::SOURCE_FILE, "src/graphwar_ad_switch.rs");
    assert_eq!(ads_meta::UNKNOWNS.len(), 2);
    for u in ads_meta::UNKNOWNS.iter() {
        assert!(!u.is_empty());
    }
}

/// Linux, PE, and both Mach-O builds return the same value even with
/// the ownership bit clear. Android's live ptrcall uses the field.
#[test]
fn getter_matches_original_dispatches() {
    let mut platforms = std::collections::BTreeSet::new();
    for line in include_str!("../fixtures/ad_switch_truth.jsonl").lines() {
        let row: serde_json::Value = serde_json::from_str(line).unwrap();
        let platform = row["platform"].as_str().unwrap();
        let owned = row["owned"].as_bool().unwrap();
        let enabled = row["enabled"].as_bool().unwrap();
        let android = platform == "android";
        assert!(platforms.insert((platform.to_owned(), owned)));
        assert_eq!(enabled, android && !owned, "{platform}");
        let literal = if android {
            ads::ANDROID_AD_UNIT_ID
        } else {
            ads::AD_UNIT_ID
        };
        assert_eq!(row["unit_literal"], literal);
        if platform == std::env::consts::OS
            || (cfg!(target_os = "macos") && platform.starts_with("mac-"))
        {
            assert_eq!(ads::ads_enabled_from_owned(owned), enabled);
            #[cfg(not(feature = "player-build"))]
            {
                let switch = AdSwitch::with_owned(owned);
                assert_eq!(switch.are_ads_enabled(), enabled);
                assert_eq!(switch.get_ad_unit_id(), literal);
            }
        }
    }
    assert_eq!(platforms.len(), 10);
}
