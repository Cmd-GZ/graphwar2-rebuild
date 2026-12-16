//! Reproduce the input projection in tools/replay_function_oracle.py.
//! Natural and controlled endpoints are tested separately. No full-room claim.
use gw2_rebuild::_scaffold::{replay_inflate::gunzip, replaydiff::gz::crc32};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_remote_event_handler::ModuleContainerRemoteHost;
use std::io::Read;
use std::process::{Command, Stdio};
use std::rc::Rc;

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[path = "support/windows_replay.rs"]
mod windows_replay;

const WINDOWS_DLL: bool = cfg!(all(target_os = "windows", target_arch = "x86_64"));

#[derive(serde::Deserialize)]
struct Record {
    replay: String,
    // Last team, mode, function and points frame indices, count, CRC, optional control.
    paths: Vec<(usize, usize, usize, usize, usize, u32, Option<usize>)>,
}

fn point_bytes(points: &[(f64, f64)]) -> Vec<u8> {
    points
        .iter()
        .flat_map(|(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes()))
        .collect()
}

fn compare(errors: &mut Vec<String>, label: &str, data: &[u8], want: &[u8]) {
    if data != want {
        let offset = data
            .iter()
            .zip(want)
            .position(|(a, b)| a != b)
            .unwrap_or(data.len().min(want.len()));
        errors.push(format!(
            "{label}: point {}, byte {}, length {} vs {}",
            offset / 16,
            offset % 16,
            data.len() / 16,
            want.len() / 16
        ));
    }
}

#[test]
#[cfg_attr(
    all(target_os = "windows", target_arch = "x86_64"),
    ignore = "loads the supplied 2.0.60 DLL and replays"
)]
fn replay_endpoints_and_original_point_vectors() {
    // Cross-built Windows executables can run in a different checkout. The
    // original DLL loader already resolves its pinned image from this root.
    let root = if WINDOWS_DLL {
        "."
    } else {
        env!("CARGO_MANIFEST_DIR")
    };
    let dir = std::path::Path::new(root).join(".reference/replays/gw2-replays-snapshot/replays");
    if !dir.exists() && !WINDOWS_DLL {
        eprintln!("no local replay snapshot");
        return;
    }
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    let mut windows = windows_replay::Client::new();
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    let mut trace = windows_replay::Trace::new();
    let mut oracle = std::env::var_os("GW2_ORACLE_PYTHON")
        .filter(|_| !WINDOWS_DLL)
        .map(|python| {
            Command::new(python)
                .args(["tools/replay_function_oracle.py", "--point-bytes"])
                .stdout(Stdio::piped())
                .spawn()
                .expect("start pinned Linux point oracle")
        });
    let mut client = GraphwarGameClient::new(None, None);
    let mut host =
        ModuleContainerRemoteHost::new(client.event_queue.clone(), Rc::downgrade(&client.modules));
    let functions = client
        .modules
        .borrow()
        .get_module::<GraphwarFunctionManager>()
        .unwrap();
    let mut count = 0;
    let mut linux_differences = 0;
    let mut length_differences = 0;
    let mut shifted = 0;
    let mut shorter = 0;
    let mut bytes = 0;
    let mut errors = Vec::new();
    for line in include_str!("../fixtures/replay_function_truth.jsonl").lines() {
        let Record { replay, paths } = serde_json::from_str(line).unwrap();
        if paths.is_empty() {
            continue;
        }
        let raw = gunzip(&std::fs::read(dir.join(&replay)).unwrap()).unwrap();
        let events: Vec<_> = std::str::from_utf8(&raw)
            .unwrap()
            .lines()
            .filter(|s| !s.trim().is_empty())
            .map(|s| {
                s.strip_prefix(r#"{"event":"#)
                    .unwrap()
                    .rsplit_once(r#","tick":"#)
                    .unwrap()
                    .0
            })
            .collect();
        for (team, mode, info, index, n, crc, control) in paths {
            // Quick debug runs cover every changed end_x. Release and live
            // comparisons exercise all paths, including long ODE trajectories.
            if cfg!(debug_assertions) && control.is_none() && oracle.is_none() && !WINDOWS_DLL {
                continue;
            }
            for source in [team, mode, info] {
                assert!(source < index);
                let event = GraphwarEvent::deserialize(events[source].as_bytes()).unwrap();
                host.dispatch_graphwar_event(event);
                client.event_handler.process_events();
            }
            let event = GraphwarEvent::deserialize(events[index].as_bytes()).unwrap();
            let GraphwarEvent::FunctionPoints(ref p) = event else {
                panic!("expected FunctionPoints")
            };
            let sid = u32::try_from(p.owner_id).unwrap();
            let end = p.end_x;
            let body = format!(r#"{{"event":{},"tick":0}}"#, events[index]);
            let replay_event = gw2_rebuild::graphwar_replay_player::parse_line(&body).unwrap();
            assert_eq!(
                replay_event.get_f64("end_x").unwrap().to_bits(),
                end.to_bits()
            );
            assert!(functions.borrow().get_function_points(sid).is_none());
            host.dispatch_graphwar_event(event);
            client.event_handler.process_events();
            let points = functions.borrow().get_function_points(sid).unwrap();
            let data = point_bytes(&points);
            let label = format!("{replay}:{index} owner {sid}");
            #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
            {
                windows.setup([events[team], events[mode], events[info]], sid);
                let want = windows.project(events[index], sid, end, None);
                compare(&mut errors, &label, &data, &want);
                trace.observe(&replay, index, sid, &want);
            }
            if let Some(ref mut oracle) = oracle {
                let mut want = vec![0; n * 16];
                oracle
                    .stdout
                    .as_mut()
                    .unwrap()
                    .read_exact(&mut want)
                    .unwrap();
                compare(&mut errors, &label, &data, &want);
            }
            // The archived CRCs describe Linux libm. Windows uses its own DLL
            // above as the byte oracle, retaining these deltas as diagnostics.
            if points.len() != n || crc32(&data) != crc {
                linux_differences += 1;
                if points.len() != n {
                    eprintln!("{label}: {} points vs Linux {n}", points.len());
                    length_differences += 1;
                }
                if !WINDOWS_DLL {
                    errors.push(format!(
                        "{label}: count/CRC mismatch ({} vs {n})",
                        points.len()
                    ));
                }
            }
            count += 1;
            bytes += data.len();

            if let Some(expected) = control {
                shifted += 1;
                // Use only the decimal literal to build the alternative end_x.
                let literal: serde_json::Value = serde_json::from_str(events[index]).unwrap();
                let mut event = GraphwarEvent::deserialize(events[index].as_bytes()).unwrap();
                let GraphwarEvent::FunctionPoints(ref mut p) = event else {
                    unreachable!()
                };
                p.end_x = literal["FunctionPoints"]["end_x"].as_f64().unwrap();
                assert_ne!(end.to_bits(), p.end_x.to_bits(), "{label}");
                #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
                let want = windows.project(events[index], sid, end, Some(p.end_x));
                host.dispatch_graphwar_event(event);
                client.event_handler.process_events();
                let ctrl = functions.borrow().get_function_points(sid).unwrap();
                let control_bytes = point_bytes(&ctrl);
                #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
                compare(
                    &mut errors,
                    &format!("{label} control"),
                    &control_bytes,
                    &want,
                );
                if ctrl.len() != expected || !control_bytes.starts_with(&data) {
                    errors.push(format!(
                        "{label}: control length {} vs {expected}",
                        ctrl.len()
                    ));
                }
                shorter += usize::from(points.len() < ctrl.len());
            }
        }
    }
    if let Some(mut oracle) = oracle {
        assert_eq!(oracle.stdout.as_mut().unwrap().read(&mut [0u8]).unwrap(), 0);
        assert!(oracle.wait().unwrap().success());
    }
    eprintln!("{count} paths, {bytes} bytes, {shifted} shifted endpoints, {shorter} shorter");
    eprintln!("{linux_differences} count/CRC differences vs Linux ({length_differences} lengths)");
    assert!(shifted > 0 && shorter > 0);
    assert!(
        errors.is_empty(),
        "{} errors: {:#?}",
        errors.len(),
        &errors[..errors.len().min(25)]
    );
}
