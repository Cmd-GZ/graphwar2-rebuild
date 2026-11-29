//! Not an original module: runtime bridge to the recovered game recorder.
//! Reuses its 32 subscriptions, EventInfo writer and EndingGame/Setup state
//! machine. The counter is read from the installed kernel bus TickHandler
//! (original recorder closure x86 0x3d5038), never estimated from wall time.
//! GDScript owns Godot gzip/file IO; this bridge has no source-DLL dependency.

use godot::classes::RefCounted;
use godot::prelude::*;

use super::root_wiring::kernel_bus;
use crate::events::Event;
use crate::graphwar_game_recorder::{replay_path, GraphwarGameRecorder, SUBSCRIPTIONS};

/// Returns (recorded, save_triggered). A filtered frame changes no recorder state.
/// The JSON body is retained verbatim, preserving f64 spellings and field order.
fn capture_frame(recorder: &mut GraphwarGameRecorder, frame: &str) -> Result<(bool, bool), String> {
    let value: serde_json::Value = serde_json::from_str(frame).map_err(|e| e.to_string())?;
    let object = value
        .as_object()
        .filter(|m| m.len() == 1)
        .ok_or("expected one externally tagged event")?;
    let (name, payload) = object.iter().next().unwrap();
    let event = SUBSCRIPTIONS
        .iter()
        .filter_map(|s| Event::from_dispatch_name(s))
        .find(|e| format!("{e:?}") == *name);
    let Some(event) = event else {
        return Ok((false, false));
    };
    if !payload.is_object() {
        return Err(format!("{name}: expected an object payload"));
    }
    let bus = kernel_bus().ok_or("recording requires the installed kernel bus")?;
    let slot = bus
        .borrow()
        .wiring()
        .tick_handler()
        .ok_or("recording requires the kernel TickHandler")?;
    let tick = slot.borrow().0.current_tick;
    // Validated single-key object; recognized variant names contain no colon.
    // Strip only the outer envelope, without serializing the payload again.
    let frame = frame.trim();
    let body = frame[frame.find(':').unwrap() + 1..frame.len() - 1].trim();
    Ok((true, recorder.record(tick, event, body)))
}

#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwGameRecording {
    base: Base<RefCounted>,
    recorder: GraphwarGameRecorder,
}

#[godot_api]
impl IRefCounted for GwGameRecording {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            recorder: GraphwarGameRecorder::detached(),
        }
    }
}

#[godot_api]
impl GwGameRecording {
    /// Call after the real frame has been applied to managers, before any
    /// EndingGame listener can destroy/reset the session. Text exists only on save.
    #[func]
    fn capture(&mut self, frame: GString) -> VarDictionary {
        let mut report = VarDictionary::new();
        report.set("recorded", false);
        report.set("save_triggered", false);
        report.set("error", "");
        match capture_frame(&mut self.recorder, &frame.to_string()) {
            Ok((recorded, save_triggered)) => {
                report.set("recorded", recorded);
                report.set("save_triggered", save_triggered);
                if save_triggered {
                    report.set("text", self.recorder.save_game_text().as_str());
                }
            }
            Err(error) => {
                report.set("error", error.as_str());
            }
        }
        report
    }

    #[func]
    fn reset(&mut self) {
        self.recorder = GraphwarGameRecorder::detached();
    }

    #[func]
    fn count(&self) -> i64 {
        self.recorder.len() as i64
    }

    #[func]
    fn state(&self) -> i64 {
        i64::from(self.recorder.last_state())
    }

    /// Original save_game filename rule: user://replays/<unix seconds>, no suffix.
    #[func]
    fn replay_path(&self, unix_secs: i64) -> GString {
        GString::from(replay_path(unix_secs as u64).as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::_scaffold::replay_driver::ReplayDriver;
    use crate::_scaffold::root_wiring::{install_kernel_bus, uninstall_kernel_bus};

    #[test]
    fn official_completed_frames_use_the_installed_counter_and_recovered_filter() {
        for fixture in [
            include_str!("../../fixtures/windows_official_flow.jsonl"),
            include_str!("../../fixtures/windows_official_ode_flow.jsonl"),
        ] {
            uninstall_kernel_bus();
            let bus = install_kernel_bus();
            let slot = bus.borrow().wiring().tick_handler().unwrap();
            let mut recorder = GraphwarGameRecorder::detached();
            let mut saves = 0;
            let mut observed_tick = 0;
            for frame in fixture.lines().filter(|s| !s.trim().is_empty()) {
                let value: serde_json::Value = serde_json::from_str(frame).unwrap();
                if let Some(tick) = value["TickReply"]["current_tick"].as_u64() {
                    // Replay captured counter observations into the real handler,
                    // not an elapsed-time reconstruction of missing observations.
                    observed_tick = tick as u32;
                    slot.borrow_mut().0.current_tick = observed_tick;
                }
                let (recorded, save) = capture_frame(&mut recorder, frame).unwrap();
                if recorded && !recorder.is_empty() {
                    assert_eq!(recorder.events().last().unwrap().tick, observed_tick);
                }
                if save {
                    saves += 1;
                    let text = recorder.save_game_text();
                    let driver = ReplayDriver::from_bytes(text.as_bytes()).unwrap();
                    assert_eq!(driver.event_count(), recorder.len());
                    assert!(text.ends_with("\n"));
                    assert_eq!(recorder.last_state(), 6);
                    assert!(text.contains("\"game_state\":\"EndingGame\""));
                }
            }
            assert_eq!(saves, 1, "captured official session must actually finish");
            assert!(
                !capture_frame(
                    &mut recorder,
                    r#"{"GameStateInfo":{"game_state":"EndingGame"}}"#
                )
                .unwrap()
                .1
            );
            assert!(
                !capture_frame(&mut recorder, r#"{"GameStateInfo":{"game_state":"Setup"}}"#)
                    .unwrap()
                    .1
            );
            assert_eq!(recorder.len(), 0, "original clears the appended Setup too");
        }
        uninstall_kernel_bus();
    }

    #[test]
    fn raw_payload_and_unsubscribed_frames_are_not_rewritten() {
        uninstall_kernel_bus();
        let mut recorder = GraphwarGameRecorder::detached();
        assert!(capture_frame(&mut recorder, r#"{"PosInfo":{}}"#).is_err());
        assert_eq!(recorder.len(), 0);
        let bus = install_kernel_bus();
        bus.borrow()
            .wiring()
            .tick_handler()
            .unwrap()
            .borrow_mut()
            .0
            .current_tick = 19;
        let body = r#"{"entity_id":9,"pos_x":1.2345678901234567,"pos_y":-0.0,"radius":0.5}"#;
        assert_eq!(
            capture_frame(&mut recorder, &format!("{{\"PosInfo\":{body}}}")),
            Ok((true, false))
        );
        assert_eq!(recorder.events()[0].body(), body);
        assert_eq!(recorder.events()[0].tick, 19);
        for frame in [
            r#"{"TickReply":{"current_tick":200}}"#,
            r#"{"FunctionFireRequest":{"soldier_id":9}}"#,
            r#"{"ChatMessage":{"message":"test"}}"#,
        ] {
            assert_eq!(capture_frame(&mut recorder, frame), Ok((false, false)));
        }
        assert_eq!(recorder.len(), 1);
        uninstall_kernel_bus();
    }
}
