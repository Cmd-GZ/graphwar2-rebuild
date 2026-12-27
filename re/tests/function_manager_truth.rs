//! Differential replay of tools/function_manager_oracle.py. Each row observes
//! the pinned Linux ELF after one operation, in the same manager instance.

use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::function_history_recorder::{FunctionHistoryRecorder, SUBSCRIPTION_NAME};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_remote_event_handler::assemble_remote_modules;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::Function;
use serde_json::{json, Value};

const TRACE: &str = include_str!("../fixtures/function_manager_truth.jsonl");

fn event_fields(event: &GraphwarEvent) -> Value {
    match event {
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id,
            function,
            corrected_function,
        }) => json!([35, owner_id, function, corrected_function]),
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id,
            start_x,
            start_y,
            end_x,
        }) => json!([37, owner_id, start_x, start_y, end_x]),
        GraphwarEvent::FunctionActive(ge::FunctionActiveEvent {
            owner_id,
            active_tick,
        }) => json!([36, owner_id, active_tick]),
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id }) => json!([33, soldier_id]),
        _ => panic!("unexpected event {event:?}"),
    }
}

fn slot(fm: &GraphwarFunctionManager, sid: u32) -> Value {
    let Some(function) = fm.get_function(sid) else {
        assert_eq!(fm.get_function_text(sid), None);
        return Value::Null;
    };
    // Only Const carries a defined floating-point value.
    let tokens: Vec<_> = function
        .tokens()
        .iter()
        .map(|t| {
            [
                t.tag() as u64,
                if t.tag() == Function::Const {
                    t.value().to_bits()
                } else {
                    0
                },
            ]
        })
        .collect();
    json!({
        "text": fm.get_function_text(sid),
        "corrected": fm.get_corrected_function_text(sid),
        "tokens": tokens,
        "points": fm.get_function_points(sid),
        "updated": fm.get_function_update_tick(sid),
        "active": fm.get_function_active_tick(sid),
    })
}

#[test]
fn linux_function_manager_and_history_trace() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = assemble_remote_modules(Rc::clone(&queue));
    let ticks = modules
        .borrow()
        .get_module::<GraphwarTickHandler>()
        .unwrap();
    let functions = modules
        .borrow()
        .get_module::<GraphwarFunctionManager>()
        .unwrap();
    let soldiers = modules.borrow().get_module::<SoldierTable>().unwrap();
    soldiers.borrow_mut().set_silent(367951, 367950);
    let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
    let history =
        FunctionHistoryRecorder::new(&mut handler, Rc::clone(&queue), Rc::downgrade(&modules));
    assert_eq!(handler.subscribers(), [(SUBSCRIPTION_NAME, 1)]);

    let received = Rc::new(RefCell::new(Vec::new()));
    for name in [
        SUBSCRIPTION_NAME,
        "function_fire_event",
        "function_active_event",
        "function_points_event",
    ] {
        let received = Rc::clone(&received);
        handler.subscribe_to_event(name, Box::new(move |entry| {
            received.borrow_mut().push(event_fields(entry));
        }));
    }
    let mut pending = json!([]);

    for (index, line) in TRACE.lines().enumerate() {
        let row: Value = serde_json::from_str(line).unwrap();
        let args = &row["do"];
        let op = args[0].as_str().unwrap();
        let u32_arg = |i: usize| u32::try_from(args[i].as_u64().unwrap()).unwrap();
        let context = format!("oracle row {}: {args}", index + 1);
        if op == "pump" {
            let before = history.borrow().entries().len();
            let delivered = handler.process_observed();
            let records = received.take();
            assert_eq!(delivered.len(), records.len(), "{context}");
            // String rendering also distinguishes the sign bit of -0.0 from +0.0.
            assert_eq!(json!(records).to_string(), pending.to_string(), "{context}");
            pending = json!([]);
            let appended: Vec<_> = history.borrow().entries()[before..]
                .iter()
                .map(|r| (&r.text, r.player_id, r.soldier_id))
                .map(|r| json!(r))
                .collect();
            assert_eq!(appended, *row["appended"].as_array().unwrap(), "{context}");
            assert!(queue.borrow().is_empty(), "the recorder emits nothing");
            continue;
        }
        if op == "buffer" {
            queue.borrow_mut().set_buffering(args[1].as_bool().unwrap());
            continue;
        }

        if op == "send_buffer" {
            queue.borrow_mut().send_buffer();
            pending = row["queue"].clone();
            let queue = queue.borrow();
            assert_eq!(queue.len(), pending.as_array().unwrap().len(), "{context}");
            assert_eq!(
                queue.staged_len(),
                row["staged"].as_array().unwrap().len(),
                "{context}"
            );
            assert_eq!(queue.is_buffering(), row["buffering"], "{context}");
            continue;
        }
        let sid = u32_arg(1);
        let mut fm = functions.borrow_mut();
        let before = slot(&fm, sid);
        match op {
            "set" => {
                ticks.borrow_mut().set_tick(u32_arg(2));
                fm.set_function(sid, args[3].as_str().unwrap(), args[4].as_str());
            }
            "points" => {
                let points: Option<Vec<(f64, f64)>> =
                    serde_json::from_value(args[2].clone()).unwrap();
                fm.set_function_points(sid, points.map(|v| v.into_iter().map(Into::into).collect()));
            }
            "active" => {
                fm.set_function_active_tick(sid, serde_json::from_value(args[2].clone()).unwrap())
            }
            "fire" => queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: sid })),
            "sample" => {
                let tick = u32_arg(2);
                let mut visible = fm.get_active_functions_on_tick(tick);
                let mut revealing = fm.get_active_functions_on_tick_no_fade(tick);
                // HashMap seeds are independent. Compare membership, including multiplicity.
                visible.sort_unstable();
                revealing.sort_unstable();
                assert_eq!(json!(visible), row["visible"], "{context}");
                assert_eq!(json!(revealing), row["revealing"], "{context}");
                assert_eq!(
                    fm.get_function_fade_on_tick(sid, tick).to_bits(),
                    row["fade_bits"].as_u64().unwrap(),
                    "{context}"
                );
                continue;
            }
            _ => panic!("unsupported {context}"),
        }
        let after = slot(&fm, sid);
        assert_eq!(after.to_string(), row["state"].to_string(), "{context}");
        if let Some(observed) = row["at_publish"].as_object() {
            let expected = if op == "points" { &before } else { &after };
            for (k, v) in observed {
                assert_eq!(v, &expected[k], "Linux {k} at publication, {context}");
            }
        }
        pending = row["queue"].clone();
        let staged = &row["staged"];
        assert_eq!(
            queue.borrow().len(),
            pending.as_array().unwrap().len(),
            "{context}"
        );
        assert_eq!(
            queue.borrow().staged_len(),
            staged.as_array().unwrap().len(),
            "{context}"
        );
    }
    assert!(queue.borrow().is_empty());
    assert_eq!(queue.borrow().staged_len(), 0);
    assert!(!queue.borrow().is_buffering());
}

/// Both clients execute these mutations on a single real manager. The final
/// replacement is the independent Android GraphwarFunctionData setter.
#[test]
fn table_copies_and_fade_match_the_two_client_libraries() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::math_function::MathFunction;
    use gw2_rebuild::Token;
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let manager = client
        .modules
        .borrow()
        .get_module::<GraphwarFunctionManager>()
        .unwrap();
    let mut fm = manager.borrow_mut();
    for line in include_str!("../fixtures/function_data_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let id = u32::try_from(row["key"].as_u64().unwrap()).unwrap();
        let arg = &row["arg"];
        match row["op"].as_str().unwrap() {
            "set" => fm.set_function(id, "raw", arg.as_str()),
            "points" => {
                let points = arg.as_u64().map(|n| vec![(0.0, 0.0).into(); n as usize]);
                fm.set_function_points(id, points);
            }
            "active" => fm.set_function_active_tick(id, arg.as_u64().map(|v| v as u32)),
            "read" => {}
            "replace" => {
                let mut tokens = Vec::with_capacity(8);
                tokens.push(Token::constant(arg.as_f64().unwrap()));
                let buffer = tokens.as_ptr();
                let mut table = fm.data.lock().unwrap();
                let old = &table.functions[&id];
                assert!(
                    old.points.is_some() && old.update_tick.is_some() && old.active_tick.is_some()
                );
                table.set_function(id, MathFunction::from_tokens(tokens));
                let new = &table.functions[&id];
                assert_eq!(new.function.tokens().as_ptr(), buffer);
                assert!(new.function_text.is_none() && new.corrected_function_text.is_none());
                assert!(
                    new.points.is_none() && new.update_tick.is_none() && new.active_tick.is_none()
                );
            }
            op => panic!("unrecognized operation {op}"),
        }

        let returned = fm.get_function(id);
        {
            let table = fm.data.lock().unwrap();
            let copied = table.get_function(id);
            assert_eq!(returned, copied);
            let actual = returned.as_ref().map(|function| {
                if !function.tokens().is_empty() {
                    let source = table.functions[&id].function.tokens().as_ptr();
                    let other = copied.as_ref().unwrap().tokens().as_ptr();
                    assert_ne!(source, function.tokens().as_ptr());
                    assert_ne!(source, other);
                    assert_ne!(function.tokens().as_ptr(), other);
                }
                function
                    .tokens()
                    .iter()
                    .map(|token| {
                        let bits = if token.tag() == Function::Const {
                            token.value().to_bits()
                        } else {
                            0
                        };
                        [token.tag() as u64, bits]
                    })
                    .collect::<Vec<_>>()
            });
            assert_eq!(json!(actual), row["tokens"], "{line}");
        }
        for sample in row["samples"].as_array().unwrap() {
            let tick = u32::try_from(sample[0].as_u64().unwrap()).unwrap();
            let mut visible = fm.get_active_functions_on_tick(tick);
            let mut revealing = fm.get_active_functions_on_tick_no_fade(tick);
            visible.sort_unstable();
            revealing.sort_unstable();
            let fade = fm.get_function_fade_on_tick(id, tick);
            assert_eq!(
                json!([tick, fade.to_bits(), visible, revealing]),
                *sample,
                "{line}"
            );
        }
    }
}

#[test]
fn active_ids_follow_live_bucket_order_for_both_native_windows() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;

    type Output = (usize, Vec<u32>);
    #[derive(serde::Deserialize)]
    struct Run {
        cases: Vec<Case>,
    }
    #[derive(serde::Deserialize)]
    struct Case {
        mode: String,
        entries: Vec<(u32, Option<u32>, Option<usize>)>,
        samples: Vec<(u32, Output, Output)>,
    }

    let mut checks = 0;
    for line in include_str!("../fixtures/function_collectors.jsonl").lines() {
        let run: Run = serde_json::from_str(line).unwrap();
        for case in run.cases {
            let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            let manager = client
                .modules
                .borrow()
                .get_module::<GraphwarFunctionManager>()
                .unwrap();
            let mut fm = manager.borrow_mut();
            for &(id, active, length) in &case.entries {
                fm.set_function(id, "raw", Some("x"));
                fm.set_function_points(id, length.map(|n| vec![(0.0, 0.0).into(); n]));
                fm.set_function_active_tick(id, active);
            }
            // RandomState differs across processes. Use the live map's own bucket order.
            let order: Vec<_> = fm.data.lock().unwrap().functions.keys().copied().collect();
            for (tick, visible, revealing) in case.samples {
                for (actual, (capacity, ids)) in [
                    (fm.get_active_functions_on_tick(tick), visible),
                    (fm.get_active_functions_on_tick_no_fade(tick), revealing),
                ] {
                    let expected: Vec<_> = order
                        .iter()
                        .copied()
                        .filter(|key| ids.contains(key))
                        .collect();
                    assert_eq!(expected.len(), ids.len());
                    assert_eq!(actual, expected, "{} {tick}", case.mode);
                    assert_eq!(actual.capacity(), capacity, "{} {tick}", case.mode);
                    checks += 1;
                }
            }
        }
    }
    assert_eq!(checks, 204);
}
