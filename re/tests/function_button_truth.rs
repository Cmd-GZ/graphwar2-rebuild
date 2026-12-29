//! Expected call sequences come from the original installed closures and channel.
//! The Godot API boundary is checked separately by tools/function_button_live.py.
use gw2_rebuild::_scaffold::button_scene::{
    button_manager::{ButtonManager, Subscriber},
    function_button_manager::FunctionButtonManager,
    ButtonEdit, Gd, GraphwarFunctionInput, Node,
};
use gw2_rebuild::_scaffold::function_probe::{button_requests, ButtonRequest};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::_scaffold::graphwar_button_model::{ButtonState, Stamp};
use gw2_rebuild::graphwar_function_input as input;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::rc::Rc;

const TRUTH: &str = include_str!("../fixtures/function_button_truth.jsonl");
type Log = Rc<RefCell<Vec<Value>>>;

#[derive(Default)]
struct Scene {
    compatible: Vec<usize>,
    callbacks: [RefCell<Vec<Subscriber>>; 8],
    path: RefCell<Vec<usize>>,
    attached: RefCell<Vec<usize>>,
}

// Synthetic topology from graphwar_nodes_oracle.py. The callbacks keep only
// a weak reference to the log, including after both managers are dropped.
fn node(id: usize, scene: &Rc<Scene>) -> Gd<Node> {
    let descendants: &[usize] = match id {
        1 => &[2, 3, 6],
        2 => &[4],
        3 => &[5],
        4 => &[7],
        _ => &[],
    };
    let children = descendants.iter().map(|&child| node(child, scene)).collect();
    let log = Rc::downgrade(scene);
    let visit = scene.clone();
    let attach = scene.compatible.contains(&id).then_some(move |callback| {
        let log = log.upgrade().unwrap();
        log.attached.borrow_mut().push(id);
        log.callbacks[id].borrow_mut().push(callback);
    });
    Node::tree(children, move || visit.path.borrow_mut().push(id), attach)
}

struct Recorder {
    calls: Log,
    text: String,
    caret: usize,
}

struct Input(Rc<RefCell<Recorder>>);

impl Input {
    fn edit(&mut self, operation: ButtonEdit<'_>) {
        let recording = self.0.borrow();
        let pos = recording.caret;
        let text = &recording.text;
        let mut calls = recording.calls.borrow_mut();
        let mut delete = 0;
        match operation {
            ButtonEdit::Insert(s) => {
                calls.push(json!(["insert_text_at_caret"]));
                calls.push(json!(["insert", s]));
                calls.push(json!(["defer", input::REFRESH_METHOD]));
            }
            ButtonEdit::Clear => {
                calls.push(json!(["clear"]));
                calls.push(json!(["defer", input::CLEAR_METHOD]));
            }
            ButtonEdit::Home => {
                calls.push(json!(["move_caret_home"]));
                calls.push(json!(["column", 0]));
            }
            ButtonEdit::End => {
                calls.push(json!(["move_caret_end"]));
                calls.push(json!(["column", text.chars().count()]));
            }
            ButtonEdit::Left => {
                calls.push(json!(["move_caret_left"]));
                if pos != 0 {
                    calls.push(json!([
                        "column",
                        pos - input::token_len_at_caret(text, pos)
                    ]));
                }
            }
            ButtonEdit::Right => {
                calls.push(json!(["move_caret_right"]));
                calls.push(json!([
                    "column",
                    pos + input::token_len_after_caret(text, pos).max(1)
                ]));
            }
            ButtonEdit::DeleteAt => {
                calls.push(json!(["delete_token_at_caret"]));
                delete = input::token_len_at_caret(text, pos);
            }
            ButtonEdit::DeleteAfter => {
                calls.push(json!(["delete_token_after_caret"]));
                delete = input::token_len_after_caret(text, pos);
                if delete != 0 {
                    calls.push(json!(["column", pos + delete]));
                }
            }
        }
        for name in input::delete_chars_at_caret_plan(delete) {
            calls.push(json!(["defer", name]));
        }
    }
}

fn update(backend: &mut GraphwarBackend, calls: &Log, text: &str) {
    if backend.function_text_update(text) {
        calls.borrow_mut().push(json!(["update", backend.function_text]));
    }
}

fn fire(backend: &mut GraphwarBackend, calls: &Log, command: &str) {
    calls.borrow_mut().push(json!(["backend", command]));
    for request in button_requests(backend, command) {
        let ButtonRequest::Fire(text) = request else {
            panic!("unexpected start-game call from keypad");
        };
        calls.borrow_mut().push(json!(["fire", text]));
    }
}

#[test]
fn original_ready_and_installed_button_subscribers() {
    let mut scene = Rc::new(Scene::default());
    let calls = Log::default();
    let recorder = Rc::new(RefCell::new(Recorder {
        calls: calls.clone(),
        text: String::new(),
        caret: 0,
    }));
    let backend = Rc::new(RefCell::new(GraphwarBackend::default()));
    backend.borrow_mut().client = Some(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
    let mut sequences = 0;
    let mut long_press = false;
    for line in TRUTH.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        if let Some(ids) = row.get("compatible") {
            scene = Rc::new(Scene {
                compatible: serde_json::from_value(ids.clone()).unwrap(),
                ..Scene::default()
            });
            let log = calls.clone();
            let general = ButtonManager::new(
                node(1, &scene),
                Box::new(move |s| {
                    log.borrow_mut().push(json!(["channel", s]));
                }),
            );
            assert_eq!(row["paths"][0], json!(scene.path.take()));
            assert_eq!(row["buttons"][0], json!(scene.attached.take()));
            let log = calls.clone();
            let target = backend.clone();
            let function = FunctionButtonManager::new(
                node(2, &scene),
                GraphwarFunctionInput::record({
                    let mut input = Input(recorder.clone());
                    move |op| input.edit(op)
                }),
                Box::new(move |s| fire(&mut target.borrow_mut(), &log, s)),
            );
            assert_eq!(row["paths"][1], json!(scene.path.take()));
            assert_eq!(row["buttons"][1], json!(scene.attached.take()));
            assert_eq!(
                row["strong"],
                json!([Rc::strong_count(&general), Rc::strong_count(&function)])
            );
            // Two Rc counters followed by RefCell and the stored values. Use
            // the live types here, since the test handles have different sizes.
            #[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
            {
                use godot::prelude::Gd;
                use gw2_rebuild::graphwar_button::GraphwarButton;
                use gw2_rebuild::graphwar_function_input::GraphwarFunctionInput;
                use gw2_rebuild::button_manager::ButtonManager as General;
                use gw2_rebuild::function_button_manager::FunctionButtonManager as Function;
                use std::mem::size_of;
                let general_bytes = 16 + size_of::<RefCell<General>>();
                let function_bytes = 16 + size_of::<RefCell<Function>>();
                // Debug builds include a ClassId in ObjectRtti under
                // safeguards_strict. The supplied ELF uses balanced safeguards.
                let strict_rtti = if cfg!(debug_assertions) { 8 } else { 0 };
                assert_eq!(size_of::<Gd<GraphwarButton>>(), 24 + strict_rtti);
                assert_eq!(size_of::<Gd<GraphwarFunctionInput>>(), 24 + strict_rtti);
                assert_eq!(row["allocations"][0], general_bytes);
                assert_eq!(
                    row["allocations"][1].as_u64().unwrap() as usize + strict_rtti,
                    function_bytes
                );
            }
            // Both root handles are now dropped. Each installed subscriber
            // must continue to work on its own strong reference.
        } else if let Some(trace) = row.get("long_press") {
            let mut button = ButtonState::new();
            button.long_press_input_text = "fire".to_owned();
            button.subscribers = scene.callbacks[7].borrow().len();
            button.button_down(Stamp::now(1, 0), Stamp::now(1, 0));
            update(&mut backend.borrow_mut(), &calls, " x + 1 ");
            let command = button.process().unwrap();
            for callback in scene.callbacks[7].borrow_mut().iter_mut() {
                callback(command);
            }
            assert_eq!(button.process(), None);
            calls.borrow_mut().push(json!(["drain"]));
            update(&mut backend.borrow_mut(), &calls, "sin(x)");
            let queued = calls.borrow()[1][1].as_str().unwrap().to_owned();
            fire(&mut backend.borrow_mut(), &calls, &queued);
            assert_eq!(trace, &json!(calls.take()));
            update(&mut backend.borrow_mut(), &calls, " x + π ");
            fire(&mut backend.borrow_mut(), &calls, input::submit_intent("other").0);
            // The live probe checks the final Control.grab_focus call in Godot.
            let submit = row["submit"].as_array().unwrap();
            assert_eq!(&submit[..submit.len() - 1], calls.take());
            assert_eq!(submit.last().unwrap(), &json!(["grab_focus", 0]));
            long_press = true;
        } else {
            let node = row["node"].as_u64().unwrap() as usize;
            let text = row["text"].as_str().unwrap();
            let caret = row["caret"].as_u64().unwrap() as usize;
            recorder.borrow_mut().text = text.to_owned();
            recorder.borrow_mut().caret = caret;
            backend.borrow_mut().function_text = text.to_owned();
            for (command, expected) in row["cases"].as_object().unwrap() {
                for callback in scene.callbacks[node].borrow_mut().iter_mut() {
                    callback(command);
                }
                assert_eq!(
                    expected,
                    &json!(calls.take()),
                    "{node} {command:?} {text:?} at {caret}"
                );
                sequences += 1;
            }
        }
    }
    assert!(long_press && sequences > 1200);
}
