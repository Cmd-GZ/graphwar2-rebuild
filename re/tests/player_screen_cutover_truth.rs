//! Wave 2 PlayerScreen 切换的外部真值回归测试。
//!
//! 覆盖三平台 2.0.60 二进制验证通过的静态商品表（15/15/27）、`load_items` 末尾读 `saved_skin`
//! 而非预览 `skin`、`skin_button_pressed` 在锁定态依然刷新按钮底图、`insert_button_in_vbox`
//! 3 格一行排布（5 / 5 / 9 行），以及桌面端解锁态 vs 锁定/挂起态的遮罩块可见性。

use gw2_rebuild::_scaffold::player_config_file::PlayerConfigFile;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_player_screen_control::{
    insert_and_observe_row, BlockState, GraphwarPlayerScreenControl, LoadItemsReport,
    PlayerScreenHost, SkinSelection, BUTTON_CHILD, FACE_ITEMS, HAT_ITEMS, ROOT_NODE, SHOP_BUTTON_ENTRY_SCENE,
    SKINS_VBOX, SKIN_ITEMS, VBOXES,
};
use gw2_rebuild::graphwar_texture_loader::{FACES, HATS, SKINS};

use gw2_rebuild::graphwar_nodes::{get_node_by_name_rec, SceneTree};
use gw2_rebuild::graphwar_player_screen_control::{
    ButtonIconSink, ConfigField, BLOCKS, SKIN_BACKGROUND_BUTTON,
};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::rc::Rc;

type Handler = Box<dyn for<'a> FnMut((&'a mut TruthHost, &'a str))>;

#[derive(Default)]
struct TruthHost {
    writes: Vec<String>,
    visible: Vec<(String, bool)>,
    missing: String,
    empty: bool,
    children: BTreeMap<usize, Vec<usize>>,
    names: BTreeMap<usize, (&'static str, bool)>,
    root_queries: Vec<String>,
    painted: Vec<(usize, String)>,
    last_skin_lookup: RefCell<Option<(String, bool)>>,
    raw: usize,
    scenes: usize,
    rows: [Vec<Vec<usize>>; 3],
    items: BTreeMap<usize, String>,
    handlers: BTreeMap<String, Handler>,
}

struct Branch<'a>(&'a TruthHost, usize);

impl SceneTree for Branch<'_> {
    fn child_count(&self) -> usize {
        self.0.children.get(&self.1).map_or(0, Vec::len)
    }
    fn child(&self, i: usize) -> Self {
        Self(self.0, self.0.children[&self.1][i])
    }
    fn node_name(&self) -> String {
        self.0.names[&self.1].0.to_string()
    }
}

impl PlayerConfigFile for TruthHost {
    fn open_write(&mut self, path: &str) -> bool {
        assert_eq!(path, "user://player.config");
        true
    }
    fn store_string(&mut self, text: &str) {
        self.writes.push(text.to_string());
    }
    fn close(&mut self) {}
}

impl ButtonIconSink for TruthHost {
    type VBox = usize;
    type Node = usize;
    type Children = Vec<usize>;
    type Button = usize;
    type Texture = String;

    fn rows(&self, parent: &usize) -> Vec<usize> {
        self.children(parent)
    }
    fn children(&self, node: &usize) -> Vec<usize> {
        self.children.get(node).cloned().unwrap_or_default()
    }
    fn node_by_name_rec(&self, node: usize, name: &str) -> Option<usize> {
        get_node_by_name_rec(&Branch(self, node), name, |n| {
            self.names[&n.1].1.then_some(n.1)
        })
    }
    fn set_button_icon(&mut self, button: usize, tex: &String) {
        self.painted.push((button, tex.clone()));
    }
}

impl SkinSelection for TruthHost {
    fn refresh(&mut self, target: &mut GraphwarPlayerScreenControl, value: &str) {
        self.root_queries.push(ROOT_NODE.into());
        assert_ne!(self.missing, ROOT_NODE);
        target.update_buttons_background(self, value);
    }
}

impl PlayerScreenHost for TruthHost {
    type Input<'a> = (&'a mut TruthHost, &'a str);
    type Scene = ();
    type Entry = usize;
    const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.skin_button_pressed(host, name);
    const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.face_button_pressed(host, name);
    const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
        |target, (host, name)| target.hat_button_pressed(host, name);

    fn set_block_visible(&mut self, _: &GraphwarPlayerScreenControl, block: &str, visible: bool) -> Option<()> {
        if self.missing == block {
            return None;
        }
        self.visible.push((block.into(), visible));
        Some(())
    }
    fn vbox(&self, _: &GraphwarPlayerScreenControl, name: &str) -> Option<usize> {
        if self.missing == name {
            return None;
        }
        VBOXES.iter().position(|v| v.node == name).map(|j| 21 + j)
    }
    fn texture(&self, kind: ConfigField, name: &str) -> Option<String> {
        let items = match kind {
            ConfigField::Skin => SKIN_ITEMS,
            ConfigField::Face => FACE_ITEMS,
            ConfigField::Hat => HAT_ITEMS,
        };
        let found = !self.empty && self.missing != name && items.contains(&name);
        if kind == ConfigField::Skin {
            self.last_skin_lookup.replace(Some((name.to_owned(), found)));
        }
        found.then(|| name.to_owned())
    }
    fn new_button(&mut self) -> usize {
        self.raw += 1;
        100 + self.raw
    }
    fn button_entry(button: usize) -> usize {
        button
    }
    fn entry_node(entry: &usize) -> usize {
        *entry
    }
    fn instantiate(&mut self, scene: &str) -> (usize, Self::Scene) {
        assert_eq!(scene, SHOP_BUTTON_ENTRY_SCENE);
        self.scenes += 1;
        let id = 1000 + self.scenes * 3;
        self.children.insert(id, vec![id + 1, id + 2]);
        self.names.insert(id + 1, (SKIN_BACKGROUND_BUTTON, true));
        let skip = matches!(
            (self.missing.as_str(), self.scenes),
            ("face_button", 1) | ("hat_button", 16)
        );
        self.names.insert(id + 2, (BUTTON_CHILD, !skip));
        (id, ())
    }
    fn configure(&mut self, button: &mut usize, icon: &String, item: &str) {
        assert_eq!(item, icon);
        assert!(self.items.insert(*button, icon.clone()).is_none());
    }
    fn connect(
        &mut self,
        button: &mut usize,
        item: &str,
        handler: impl for<'a> FnMut(Self::Input<'a>) + 'static,
    ) {
        assert_eq!(self.items[&*button], item);
        assert_eq!(std::mem::size_of_val(&handler), std::mem::size_of::<usize>());
        assert!(self.handlers.insert(item.into(), Box::new(handler)).is_none());
    }
    fn insert(&mut self, vbox: usize, entry: usize) {
        let rows = &mut self.rows[vbox - 21];
        let i = insert_and_observe_row(rows, entry);
        let row = 2000 + vbox * 32 + i;
        if rows[i].len() == 1 {
            self.children.entry(vbox).or_default().push(row);
        }
        self.children.entry(row).or_default().push(entry);
    }
}

fn cases(name: &str) -> Vec<Value> {
    include_str!("../fixtures/player_grid_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(|row| row["case"] == name)
        .collect()
}

fn sample_host(row: &Value) -> TruthHost {
    TruthHost {
        missing: row["missing"].as_str().unwrap_or("").to_owned(),
        empty: row["empty"].as_bool().unwrap_or(false),
        ..Default::default()
    }
}

/// 1. 静态条目表（15/15/27）全部落在 `GraphwarTextureLoader` 真资源表内，且跳过了 bot/gray/target/no_face/antenna_0。
#[test]
fn static_shop_tables_are_verified_subsets_of_texture_loader() {
    assert_eq!(SKIN_ITEMS.len(), 15);
    assert_eq!(FACE_ITEMS.len(), 15);
    assert_eq!(HAT_ITEMS.len(), 27);
    for s in SKIN_ITEMS {
        assert!(SKINS.contains(s), "skin {s} missing from texture loader");
    }
    for f in FACE_ITEMS {
        assert!(FACES.contains(f), "face {f} missing from texture loader");
    }
    for h in HAT_ITEMS {
        assert!(HATS.contains(h), "hat {h} missing from texture loader");
    }
    for excluded_skin in [
        "gray", "target", "bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5",
    ] {
        assert!(!SKIN_ITEMS.contains(&excluded_skin));
    }
    for excluded_face in ["no_face", "bot_0"] {
        assert!(!FACE_ITEMS.contains(&excluded_face));
    }
    assert!(!HAT_ITEMS.contains(&"antenna_0"));
}

/// 4. 解锁态点击皮肤/脸/帽均落盘且保持 5 行精确格式；仅皮肤触发底图刷新。
#[test]
fn unlocked_clicks_persist_five_line_player_config() {
    let mut cfg = GraphwarPlayerConfig::default();
    cfg.name = "tester".into();
    let ctrl = GraphwarPlayerScreenControl::without_node(Rc::new(RefCell::new(cfg)));
    let mut host = TruthHost::default();

    ctrl.borrow_mut().skin_button_pressed(&mut host, "red");
    ctrl.borrow_mut().face_button_pressed(&mut host, "cat_eyes");
    ctrl.borrow_mut().hat_button_pressed(&mut host, "crown");

    assert_eq!(host.writes.len(), 3);
    assert_eq!(
        host.writes.last().unwrap(),
        "name: tester\nskin: red\nface: cat_eyes\nhat: crown\nmuted: false\n"
    );
}

/// 5. 三组商品按 3 格/行排布恰好 5 / 5 / 9 行，总计 57 项（15 + 42×3 = 141 个动态 GraphwarButton）。
#[test]
fn row_packing_matches_5_5_9_rows_and_141_dynamic_buttons() {
    let expected_rows = [5usize, 5, 9];
    let mut dynamic_buttons = 0usize;
    for (spec, &want_rows) in VBOXES.iter().zip(expected_rows.iter()) {
        let mut rows: Vec<Vec<&str>> = Vec::new();
        for &item in spec.items {
            GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, item);
        }
        assert_eq!(rows.len(), want_rows, "vbox {}", spec.node);
        assert!(rows.iter().all(|r| r.len() == 3));
        if spec.node == SKINS_VBOX {
            dynamic_buttons += spec.items.len();
        } else {
            dynamic_buttons += spec.items.len() * 3;
        }
    }
    assert_eq!(dynamic_buttons, 141);
    assert_eq!(BUTTON_CHILD, "Button");
    assert_eq!(
        BlockState::Unlocked.blocks(),
        [("SkinBlock", false), ("PendingBlock", false)]
    );
}

#[test]
fn grid_loading_checks_order_subscribers_and_stops_at_first_failed_lookup() {
    let samples = cases("load");
    assert_eq!(samples.len(), 10);
    for sample in samples {
        let mut host = sample_host(&sample);
        let mut cfg = GraphwarPlayerConfig::default();
        cfg.saved_skin = sample["saved"].as_str().unwrap().to_string();
        cfg.skin = "red".into();
        let ctrl = GraphwarPlayerScreenControl::without_node(Rc::new(RefCell::new(cfg)));
        let result = catch_unwind(AssertUnwindSafe(|| ctrl.borrow_mut().load_items(&mut host)));
        assert_eq!(result.is_err(), !sample["panic"].is_null(), "{sample}");
        if let Err(payload) = &result {
            let message = payload
                .downcast_ref::<&str>()
                .copied()
                .or_else(|| payload.downcast_ref::<String>().map(String::as_str));
            assert_eq!(
                message,
                Some("called `Option::unwrap()` on a `None` value"),
                "{sample}"
            );
        }
        assert_eq!(host.raw, sample["raw"]);
        assert_eq!(host.scenes, sample["scenes"]);
        let lengths = host
            .rows
            .each_ref()
            .map(|r| r.iter().map(Vec::len).collect::<Vec<_>>());
        assert_eq!(json!(lengths), sample["rows"]);
        assert_eq!(host.painted.len(), sample["backgrounds"]);
        assert!(host
            .painted
            .iter()
            .all(|(_, tex)| tex == &sample["texture"]));
        if let Ok(()) = result {
            let (name, background_updated) = host.last_skin_lookup.take().unwrap();
            assert_eq!(name, sample["saved"]);
            let report = LoadItemsReport {
                buttons: lengths.each_ref().map(|rows| rows.iter().sum()),
                background_updated,
            };
            assert_eq!(report.buttons, [15, 15, 27]);
            assert_eq!(report.background_updated, !sample["texture"].is_null());
        }
        if sample["items"].is_array() {
            let mut order = Vec::new();
            for (i, rows) in host.rows.iter().enumerate() {
                let mut entries = Vec::new();
                for entry in rows.iter().flatten() {
                    let button = if i == 0 { *entry } else { entry + 2 };
                    let value = &host.items[&button];
                    entries.push(value);
                    assert!(host.handlers.contains_key(value));
                    if i != 0 {
                        order.push(entry + 1);
                    }
                }
                assert_eq!(json!(entries), sample["items"][i]);
            }
            assert_eq!(
                host.painted.iter().map(|(id, _)| *id).collect::<Vec<_>>(),
                order
            );
        }
    }
}

#[test]
fn actual_subscribers_keep_locked_previews_separate_from_per_field_saves() {
    click_registered("click", 7);
    click_registered("click_all", 57 * 3);
}

fn click_registered(case: &str, total: usize) {
    let mut cfg = GraphwarPlayerConfig::default();
    cfg.name = "name".into();
    cfg.skin = "red".into();
    cfg.selection_unlocked = false;
    let mut ctrl = Some(GraphwarPlayerScreenControl::without_node(Rc::new(RefCell::new(cfg))));
    let caller = Rc::downgrade(ctrl.as_ref().unwrap());
    let config = ctrl.as_ref().unwrap().borrow().config.clone();
    let mut host = TruthHost::default();
    ctrl.as_ref().unwrap().borrow_mut().load_items(&mut host);
    assert_eq!(host.handlers.len(), 57);
    assert_eq!(Rc::weak_count(ctrl.as_ref().unwrap()), 59);
    let mut handlers = std::mem::take(&mut host.handlers);
    let samples = cases(case);
    assert_eq!(samples.len(), total);
    for sample in samples {
        let name = sample["name"].as_str().unwrap();
        let handler = handlers.get_mut(name).unwrap();
        config.borrow_mut().selection_unlocked = sample["unlocked"].as_bool().unwrap();
        if sample["dead"] == true {
            ctrl.take();
        }
        host.writes.clear();
        host.painted.clear();
        host.root_queries.clear();
        handler((&mut host, name));
        assert_eq!(caller.upgrade().is_none(), ctrl.is_none());
        let state = config.borrow();
        assert_eq!(json!([state.skin, state.face, state.hat]), sample["active"]);
        assert_eq!(
            json!([state.saved_skin, state.saved_face, state.saved_hat]),
            sample["saved"]
        );
        assert_eq!(state.change_counter, sample["counter"]);
        let saves = host
            .writes
            .iter()
            .map(|w| {
                w.lines()
                    .skip(1)
                    .take(3)
                    .map(|l| l.split_once(": ").unwrap().1)
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>();
        assert_eq!(json!(saves), sample["saves"]);
        assert_eq!(host.painted.len(), sample["backgrounds"]);
        assert!(host.painted.iter().all(|(_, tex)| tex == name));
        if ctrl.is_some() && SKIN_ITEMS.contains(&name) {
            assert_eq!(host.root_queries, [ROOT_NODE]);
        } else {
            assert!(host.root_queries.is_empty());
        }
    }
}

// Compare with grid_callback_order.py. A missing root interrupts only a skin
// callback. A missing texture and an empty grid both leave zero painted icons.
#[test]
fn registered_callback_and_supplied_text_have_separate_roles() {
    for (item, value, root_missing, empty_rows, paints) in [
        ("pink", "unknown_skin", false, false, 0),
        ("pink", "unknown_skin", true, false, 0),
        ("pink", "pink", true, false, 0),
        ("pink", "pink", false, true, 0),
        ("pink", "pink", false, false, 42),
        ("cat_eyes", "cat_eyes", true, false, 0),
        ("crown", "crown", true, false, 0),
    ] {
        let mut cfg = GraphwarPlayerConfig::default();
        cfg.selection_unlocked = true;
        cfg.skin = "red".into();
        let ctrl = GraphwarPlayerScreenControl::without_node(Rc::new(RefCell::new(cfg)));
        let mut host = TruthHost::default();
        ctrl.borrow_mut().load_items(&mut host);
        if root_missing {
            host.missing = ROOT_NODE.to_string();
        }
        if empty_rows {
            host.children.remove(&22);
            host.children.remove(&23);
        }
        host.painted.clear();
        host.last_skin_lookup.take();
        let mut handler = host.handlers.remove(item).unwrap();
        let result = catch_unwind(AssertUnwindSafe(|| handler((&mut host, value))));
        let skin = item == "pink";
        assert_eq!(result.is_err(), skin && root_missing);
        assert_eq!(host.writes.len(), 1);
        assert_eq!(host.root_queries.len(), usize::from(skin));
        let lookup = (skin && !root_missing).then(|| (value.to_owned(), value == "pink"));
        assert_eq!(host.last_skin_lookup.take(), lookup);
        assert_eq!(host.painted.len(), paints);
        let ctrl = ctrl.borrow();
        let cfg = ctrl.config();
        assert_eq!(cfg.change_counter, 1);
        if skin {
            assert_eq!(cfg.saved_skin, value);
        }
    }
}

#[test]
fn each_entry_uses_first_typed_descendant_and_never_itself() {
    let samples = cases("nested");
    assert_eq!(samples.len(), 5);
    for sample in samples {
        let mut host = sample_host(&sample);
        host.children = BTreeMap::from([
            (22, vec![2, 3]),
            (23, vec![33]),
            (33, vec![24]),
            (24, vec![25]),
            (2, vec![4, 5]),
            (3, vec![6]),
            (4, vec![7, 8]),
            (5, vec![9, 10]),
            (6, vec![11]),
            (7, vec![12]),
        ]);
        for id in 1..=25 {
            let name = if id == 8 || id == 11 {
                "wrong"
            } else {
                SKIN_BACKGROUND_BUTTON
            };
            host.names
                .insert(id, (name, [4, 8, 9, 10, 11, 12, 25].contains(&id)));
        }
        let mut ctrl = GraphwarPlayerScreenControl::default();
        let result = catch_unwind(AssertUnwindSafe(|| {
            ctrl.update_buttons_background(&mut host, sample["skin"].as_str().unwrap())
        }));
        assert_eq!(result.is_err(), !sample["panic"].is_null());
        let (name, found) = host.last_skin_lookup.take().unwrap();
        assert_eq!(name, sample["skin"]);
        assert_eq!(found, sample["empty"] == false && name == "yellow" && name != host.missing);
        assert_eq!(json!(host.painted), sample["painted"]);
    }
}

#[test]
fn block_writes_and_partial_updates_match_original() {
    let samples = cases("blocks");
    assert_eq!(samples.len(), 3);
    for sample in samples {
        let mut host = sample_host(&sample);
        for (i, action) in [
            GraphwarPlayerScreenControl::lock::<TruthHost>,
            GraphwarPlayerScreenControl::unlock,
            GraphwarPlayerScreenControl::pending,
        ]
        .into_iter()
        .enumerate()
        {
            let result = catch_unwind(AssertUnwindSafe(|| {
                action(&mut GraphwarPlayerScreenControl::default(), &mut host)
            }));
            assert_eq!(result.is_err(), !sample["panic"][i].is_null());
        }
        assert_eq!(json!(host.visible), sample["visible"]);
    }
    assert_eq!(BLOCKS, ["SkinBlock", "PendingBlock"]);
}

#[test]
fn first_underfilled_row_and_new_row_match_linux() {
    let sample = &cases("packing")[0];
    let mut rows = vec![vec![88, 89], vec![]];
    for i in 91..98 {
        GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, i);
    }
    assert_eq!(json!(rows), sample["rows"]);
}

mod grid_lifetime {
    use super::*;
    use gw2_rebuild::graphwar_player_screen_control::{ButtonRows, GridItems};

    type Trace = Rc<RefCell<Vec<(&'static str, usize)>>>;

    // Record array reads and releases, including early returns from the loop.
    struct Children(usize, &'static [usize], Trace);

    impl GridItems<usize> for Children {
        fn iter_shared(&self) -> impl Iterator<Item = usize> {
            self.1.iter().copied().inspect(|&n| self.2.borrow_mut().push(("get", n)))
        }
    }

    impl Drop for Children {
        fn drop(&mut self) {
            self.2.borrow_mut().push(("drop", self.0));
        }
    }

    struct Grid(&'static [usize], Trace);

    impl ButtonRows<usize> for Grid {
        type Row = usize;
        type Rows = Children;

        fn rows(&self) -> Children {
            Children(21, self.0, self.1.clone())
        }

        fn row_size(&self, row: &usize) -> usize {
            self.1.borrow_mut().push(("size", *row));
            if *row == 2 { 3 } else { 1 }
        }

        fn push_to_row(&mut self, row: usize, button: usize) {
            assert_eq!(button, 55);
            self.1.borrow_mut().push(("push", row));
        }

        fn append_row(&mut self, button: usize) {
            self.1.borrow_mut().push(("new", button));
        }
    }

    #[test]
    fn reuse_the_measured_row_or_release_the_array_before_appending() {
        let trace = Trace::default();
        let insert = |rows| {
            let grid = Grid(rows, trace.clone());
            GraphwarPlayerScreenControl::insert_button_in_vbox(grid, 55);
            trace.take()
        };
        assert_eq!(insert(&[2, 3, 4]), [
            ("get", 2), ("size", 2), ("get", 3), ("size", 3), ("push", 3), ("drop", 21),
        ]);
        assert_eq!(insert(&[2]), [("get", 2), ("size", 2), ("drop", 21), ("new", 55)]);
        assert_eq!(insert(&[]), [("drop", 21), ("new", 55)]);
    }

    impl ButtonIconSink for Grid {
        type VBox = usize;
        type Node = usize;
        type Children = Children;
        type Button = usize;
        type Texture = usize;

        fn rows(&self, parent: &usize) -> Children {
            Children(*parent, self.0, self.1.clone())
        }

        fn children(&self, row: &usize) -> Children {
            let nodes: &'static [usize] = match row {
                2 => &[11, 12],
                3 => &[13],
                _ => &[],
            };
            Children(*row, nodes, self.1.clone())
        }

        fn node_by_name_rec(&self, node: usize, name: &str) -> Option<usize> {
            assert_eq!(name, SKIN_BACKGROUND_BUTTON);
            self.1.borrow_mut().push(("search", node));
            (node != 12).then_some(node)
        }

        fn set_button_icon(&mut self, button: usize, icon: &usize) {
            assert_eq!(*icon, 205);
            self.1.borrow_mut().push(("paint", button));
        }
    }

    #[test]
    fn paint_each_entry_before_reading_its_neighbor() {
        let mut grid = Grid(&[2, 3, 4], Trace::default());
        GraphwarPlayerScreenControl::update_buttons_background_in_vbox(&mut grid, 21, 205);
        assert_eq!(grid.1.take(), [
            ("get", 2),
            ("get", 11), ("search", 11), ("paint", 11),
            ("get", 12), ("search", 12), ("drop", 2),
            ("get", 3),
            ("get", 13), ("search", 13), ("paint", 13), ("drop", 3),
            ("get", 4), ("drop", 4), ("drop", 21),
        ]);
    }
}
