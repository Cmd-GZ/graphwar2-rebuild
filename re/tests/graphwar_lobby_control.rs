//! Stored button callbacks and room lifetimes from both 2.0.60 constructors.
#[path = "support/lobby.rs"]
mod lobby;

use std::cell::Cell;
use std::rc::Rc;

use gw2_rebuild::graphwar_lobby_control::*;
use lobby::Scene;
use serde_json::Value;

#[test]
fn constructor_and_clicks_match_both_originals() {
    let mut scene = Scene::default();
    let mut controller = None;
    for line in include_str!("../fixtures/lobby_control_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let op = row["op"].as_str().unwrap();
        let before = row["before"] == 1;
        if op == "new" {
            scene = Scene::default();
            Scene::set_room_source(&mut scene, before);
        }
        assert_eq!(Scene::show_global(&scene), before);
        let slots: Vec<u8> = serde_json::from_value(row["slots"].clone()).unwrap();
        scene.populate(&slots);
        match op {
            "new" => controller = GraphwarLobbyControl::new(scene.clone()),
            NODE_SHOW_LOCAL => scene.click(false),
            NODE_SHOW_GLOBAL => scene.click(true),
            _ => panic!("unknown {op}"),
        }
        let rc = controller.as_ref().unwrap();
        assert_eq!(Rc::strong_count(rc), 1);
        assert_eq!(Rc::weak_count(rc), 3);
        let list = rc.borrow().lan_vbox();
        assert!(Rc::ptr_eq(&scene.objects, &list.objects));
        let state = list.objects.borrow();
        let global = row["source"] == 1;
        assert_eq!(rc.borrow().show_global(), global);
        assert_eq!(state.pressed, [!global, global]);
        assert_eq!(state.calls, *row["calls"].as_array().unwrap(), "{line}");
        let remaining: Vec<u8> = serde_json::from_value(row["remaining"].clone()).unwrap();
        assert_eq!(state.list.row_count(), remaining.len());
        for n in remaining {
            assert!(state.list.contains_row(&([127, 0, 0, n], 35245).into()));
        }
    }
}

#[test]
fn new_starts_on_local() {
    let mut scene = Scene::default();
    Scene::set_room_source(&mut scene, true);
    scene.populate(&[1, 2]);
    let rc = GraphwarLobbyControl::new(scene.clone()).unwrap();
    assert!(!rc.borrow().show_global());
    let state = scene.objects.borrow();
    assert_eq!(state.pressed, [true, false]);
    assert_eq!(state.host.freed_rows.len(), 2);
}

#[test]
fn external_source_changes_are_visible_to_the_controller() {
    let mut scene = Scene::default();
    let rc = GraphwarLobbyControl::new(scene.clone()).unwrap();
    Scene::set_room_source(&mut scene, true);
    assert!(rc.borrow().show_global());
    scene.populate(&[1]);
    scene.click(true);
    assert_eq!(scene.objects.borrow().list.row_count(), 1);
    scene.click(false);
    assert!(!rc.borrow().show_global());
    assert_eq!(scene.objects.borrow().list.row_count(), 0);
}

#[test]
fn node_names_and_offsets() {
    let scene = Scene::default();
    let _rc = GraphwarLobbyControl::new(scene.clone()).unwrap();
    assert_eq!(
        scene.objects.borrow().lookups,
        ["ShowLocalButton", "ShowGlobalButton", "GraphwarLanVBox"]
    );
    assert_eq!(
        (SHOW_LOCAL_OFFSET, SHOW_GLOBAL_OFFSET, LAN_VBOX_OFFSET),
        (0x18, 0x30, 0x48)
    );
    assert_eq!(BUTTON_CALLBACKS_OFFSET, 0x48);
    assert_eq!(LAN_ROW_STRIDE, 0x30);
}

#[test]
fn callbacks_append_and_outlive_the_controller_without_retaining_it() {
    let scene = Scene::default();
    let calls = Rc::new(Cell::new(0));
    for button in scene.buttons.iter() {
        let count = calls.clone();
        button
            .borrow_mut()
            .push(Box::new(move |_| count.set(count.get() + 1)));
    }
    let rc = GraphwarLobbyControl::new(scene.clone()).unwrap();
    assert_eq!(scene.objects.borrow().registered, [0, 1]);
    for button in scene.buttons.iter() {
        assert_eq!(button.borrow().len(), 2);
    }
    assert_eq!(calls.get(), 0);
    scene.click(true);
    assert!(rc.borrow().show_global());
    let weak = Rc::downgrade(&rc);
    drop(rc);
    assert!(weak.upgrade().is_none());
    scene.objects.borrow_mut().calls.clear();
    scene.click(false);
    scene.click(true);
    assert_eq!(calls.get(), 3);
    assert!(scene.objects.borrow().calls.is_empty());
    assert!(Scene::show_global(&scene));
}
