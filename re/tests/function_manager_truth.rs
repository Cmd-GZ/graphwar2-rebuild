//! Differential replay of tools/function_manager_oracle.py. Each row observes
//! the pinned Linux ELF after one operation, in the same manager instance.

use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::function_history_recorder::{FunctionHistoryRecorder, SUBSCRIPTION_NAME};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::remote::assemble_remote_modules;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::Token;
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

fn token_words(token: &Token) -> [u64; 2] {
    // SAFETY: Token is repr(u64). Read only the initialized discriminant.
    let tag = unsafe { std::ptr::from_ref(token).cast::<u64>().read() };
    let bits = match token {
        Token::CONST(value) => value.to_bits(),
        _ => 0,
    };
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(tag, token.tag() as u64);
        if token.tag() == gw2_rebuild::_scaffold::token::Function::Const {
            assert_eq!(bits, token.value().to_bits());
        }
    }
    [tag, bits]
}

fn fade(fm: &GraphwarFunctionManager, id: u32, tick: u32) -> f64 {
    let result = fm.data.lock().unwrap().get_function_fade_on_tick(id, tick);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        result.to_bits(),
        fm.get_function_fade_on_tick(id, tick).to_bits()
    );
    result
}

fn slot(fm: &GraphwarFunctionManager, sid: u32) -> Value {
    let Some(function) = fm.get_function(sid) else {
        assert_eq!(fm.get_function_text(sid), None);
        let data = fm.data.lock().unwrap();
        assert_eq!(data.get_corrected_function_text(sid), None);
        assert_eq!(data.get_function_update_tick(sid), None);
        return Value::Null;
    };
    let text = fm.get_function_text(sid);
    let tokens: Vec<_> = function.tokens().iter().map(token_words).collect();
    let result = {
        let data = fm.data.lock().unwrap();
        let state = &data.functions[&sid];
        assert_eq!(data.get_corrected_function_text(sid), state.corrected_function_text);
        assert_eq!(data.get_function_update_tick(sid), state.update_tick);
        let points = data
            .get_function_points(sid)
            .map(|points| points.iter().map(|p| (p.x, p.y)).collect::<Vec<_>>());
        json!({
            "text": text,
            "corrected": state.corrected_function_text,
            "tokens": tokens,
            "points": points,
            "updated": state.update_tick,
            "active": data.get_function_active_tick(sid),
        })
    };
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(
            result["corrected"],
            json!(fm.get_corrected_function_text(sid))
        );
        assert_eq!(
            result["points"].to_string(),
            json!(fm.get_function_points(sid)).to_string()
        );
        assert_eq!(result["updated"], json!(fm.get_function_update_tick(sid)));
        assert_eq!(result["active"], json!(fm.get_function_active_tick(sid)));
    }
    result
}

fn trace() -> Vec<Value> {
    let rows: Vec<_> = TRACE
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(rows.len(), 81);
    rows
}

fn run_trace(rows: &[Value]) -> Rc<RefCell<GraphwarEventQueue>> {
    #[cfg(not(feature = "player-build"))]
    let (queue, modules) = {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = assemble_remote_modules(Rc::clone(&queue));
        (queue, modules)
    };
    #[cfg(feature = "player-build")]
    let (queue, modules) = {
        // Consume the initial GameStateInfo with the normal client pump.
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        assert_eq!(client.event_queue.borrow().len(), 1);
        client.event_handler.process_events();
        assert!(client.event_queue.borrow().is_empty());
        (client.event_queue, client.modules)
    };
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
    // The recorder holds one weak self-reference and the callback holds another.
    assert_eq!(Rc::weak_count(&history), 2);
    #[cfg(not(feature = "player-build"))]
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

    for (index, row) in rows.iter().enumerate() {
        let args = &row["do"];
        let op = args[0].as_str().unwrap();
        let u32_arg = |i: usize| u32::try_from(args[i].as_u64().unwrap()).unwrap();
        let context = format!("oracle row {}: {args}", index + 1);
        if op == "pump" {
            let before = history.borrow().entries().len();
            let queued = queue.borrow().len();
            #[cfg(not(feature = "player-build"))]
            assert_eq!(handler.process_observed().len(), queued, "{context}");
            #[cfg(feature = "player-build")]
            handler.process_events();
            let records = received.take();
            assert_eq!(queued, records.len(), "{context}");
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
            #[cfg(not(feature = "player-build"))]
            {
                assert_eq!(
                    queue.staged_len(),
                    row["staged"].as_array().unwrap().len(),
                    "{context}"
                );
                assert_eq!(queue.is_buffering(), row["buffering"], "{context}");
            }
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
                    fade(&fm, sid, tick).to_bits(),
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
        assert_eq!(
            queue.borrow().len(),
            pending.as_array().unwrap().len(),
            "{context}"
        );
        #[cfg(not(feature = "player-build"))]
        assert_eq!(
            queue.borrow().staged_len(),
            row["staged"].as_array().unwrap().len(),
            "{context}"
        );
    }
    drop(handler);
    assert_eq!(Rc::weak_count(&history), 1);
    queue
}

#[test]
fn linux_function_manager_and_history_trace() {
    let queue = run_trace(&trace());
    assert!(queue.borrow().is_empty());
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(queue.borrow().staged_len(), 0);
        assert!(!queue.borrow().is_buffering());
    }
    let mut q = queue.borrow_mut();
    q.send_buffer();
    assert!(q.is_empty());
    q.add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
        soldier_id: 0,
    }));
    assert_eq!(q.len(), 1);
}

#[test]
fn primary_and_staged_payloads_match_each_recorded_queue() {
    fn drain(q: &mut GraphwarEventQueue) -> String {
        let values = std::iter::from_fn(|| q.get_event())
            .map(|event| event_fields(&event))
            .collect::<Vec<_>>();
        json!(values).to_string()
    }
    // Destructive reads happen only on disposable prefixes of the same trace.
    let rows = trace();
    let mut checked = 0;
    for (i, row) in rows.iter().enumerate() {
        if !row["staged"].is_array() {
            continue;
        }
        let queue = run_trace(&rows[..=i]);
        let mut q = queue.borrow_mut();
        assert_eq!(drain(&mut q), row["queue"].to_string(), "primary {}", i + 1);
        q.send_buffer();
        assert_eq!(drain(&mut q), row["staged"].to_string(), "staged {}", i + 1);
        if let Some(buffering) = row["buffering"].as_bool() {
            q.add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                soldier_id: 0,
            }));
            assert_eq!(q.is_empty(), buffering, "buffering {}", i + 1);
        }
        checked += 1;
    }
    assert_eq!(checked, 38);
}

/// Both clients execute these mutations on a single real manager. The final
/// replacement is the independent Android GraphwarFunctionData setter.
#[test]
fn manager_reparses_the_literal_correction_for_each_direction() {
    use gw2_rebuild::graphwar_mode_manager::FunctionMode::NormalFunction;
    use gw2_rebuild::graphwar_plane_pos_manager::PosDef;
    use gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator as Shot;

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let manager = client
        .modules
        .borrow()
        .get_module::<GraphwarFunctionManager>()
        .unwrap();
    let mut fm = manager.borrow_mut();
    let id = 71;
    for input in [None, Some("")] {
        fm.set_function(id, "x", input);
        let stored = fm.data.lock().unwrap().get_corrected_function_text(id);
        assert_eq!(stored.as_deref(), input);
        assert!(fm.get_function(id).unwrap().tokens().is_empty());
    }

    // The negative offset becomes a unary minus in the second parse of "x-".
    for (text, y, expected, value, count) in [
        ("x-", -3.0, "x- - 5.000", 7.0, 1),
        ("x-0", -3.0, "x-0 - 5.000", -3.0, 2400),
        ("(x-", -3.0, "(x-) - 5.000", -3.0, 2400),
        ("(x-)", -3.0, "(x-) - 5.000", -3.0, 2400),
        ("x+", -3.0, "x+ - 5.000", -3.0, 2400),
        ("x-", 7.0, "x- + 5.000", 7.0, 1067),
    ] {
        for (x, flip) in [(2.0, false), (-2.0, true)] {
            let start = PosDef::from([x, y, 0.0]);
            let corrected = Shot::calculate_corrected_function(text, &start, flip);
            assert_eq!(corrected, expected);
            fm.set_function(id, text, Some(&corrected));
            assert_eq!(fm.get_function_text(id).as_deref(), Some(text));
            let stored = fm.data.lock().unwrap().get_corrected_function_text(id);
            assert_eq!(stored.as_deref(), Some(expected));
            let parsed = fm.get_function(id).unwrap();
            assert_eq!(parsed.evaluate(2.0, 0.0, 0.0), value);
            let points = Shot::calculate_function(&parsed, flip, NormalFunction, x, y, 0.01);
            assert_eq!(points.len(), count, "{corrected} flip={flip}");
            assert_eq!((points[0].x, points[0].y), (x, y));
        }
    }
}

#[test]
fn table_copies_and_fade_match_the_two_client_libraries() {
    use gw2_rebuild::math_function::MathFunction;
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let manager = client
        .modules
        .borrow()
        .get_module::<GraphwarFunctionManager>()
        .unwrap();
    let mut fm = manager.borrow_mut();
    let data = include_str!("../fixtures/function_data_truth.jsonl");
    assert_eq!(data.lines().count(), 29);
    let mut checked = 0;
    for line in data.lines() {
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
                tokens.push(Token::CONST(arg.as_f64().unwrap()));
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
                    .map(token_words)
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
            let fade = fade(&fm, id, tick);
            assert_eq!(
                json!([tick, fade.to_bits(), visible, revealing]),
                *sample,
                "{line}"
            );
            checked += 1;
        }
    }
    assert_eq!(checked, 149);
}

#[test]
fn active_ids_follow_live_bucket_order_for_both_native_windows() {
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
