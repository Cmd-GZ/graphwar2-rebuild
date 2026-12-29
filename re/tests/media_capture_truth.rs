//! Linux 0x3a5760, 0x3b0830, 0x3b00d0, 0x3b4ec0. Video cases observe the root
//! at the Godot, replay and encoder boundaries. The encoder has its own byte comparison.
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
#[path = "support/root_model.rs"]
pub mod graphwar_root_node;
use graphwar_root_node::{
    CommandBusHost, GraphwarRootNode, MediaCaptureHost, MediaPathHost,
    PermissionsResult, RecordingFrame, RootControlState, Screen, VideoCaptureHost,
};
use serde_json::{json, Value};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

struct Host<'a> {
    state: RootControlState,
    log: Vec<String>,
    os_index: usize,
    row: &'a Value,
    index: usize,
    ops: Vec<Value>,
    now: Instant,
}

impl Host<'_> {
    fn utc_now_text(&mut self) -> String {
        chrono::DateTime::from_timestamp(self.row["second"].as_i64().unwrap(), 456_000_000)
            .unwrap()
            .to_string()
    }
}

impl MediaPathHost for Host<'_> {
    type Directory = String;

    fn media_log(&mut self, line: u32, message: std::fmt::Arguments<'_>) {
        let stamp = self.utc_now_text();
        self.log.push(format!("[{stamp}] src/graphwar_root_node.rs:{line} - {message}"));
    }

    fn system_dir(&mut self, dir: i32, shared: bool) -> String {
        self.ops.push(json!(["system_dir", dir, u8::from(shared)]));
        self.row["pictures"].as_str().unwrap().into()
    }

    fn os_name(&mut self) -> String {
        if let Some(sequence) = self.row["platforms"].as_array() {
            let name = &sequence[self.os_index];
            self.os_index += 1;
            self.ops.push(json!(["os", name]));
            name.as_str().unwrap().to_owned()
        } else {
            self.row["platform"].as_str().unwrap().into()
        }
    }

    fn globalize_media_dir(&mut self, path: &str) -> String {
        self.ops.push(json!(["globalize", path]));
        "/user/graphwar_media/".into()
    }
}

impl MediaPathHost for &mut Host<'_> {
    type Directory = String;
    fn media_log(&mut self, line: u32, message: std::fmt::Arguments<'_>) {
        (**self).media_log(line, message);
    }
    fn system_dir(&mut self, dir: i32, shared: bool) -> String {
        (**self).system_dir(dir, shared)
    }
    fn os_name(&mut self) -> String {
        (**self).os_name()
    }
    fn globalize_media_dir(&mut self, path: &str) -> String {
        (**self).globalize_media_dir(path)
    }
}

impl MediaCaptureHost for Host<'_> {
    type Image = ();

    fn media_paths(&mut self) -> &mut impl MediaPathHost {
        self
    }

    fn path_owner(&mut self) -> impl MediaPathHost + '_ {
        self
    }

    fn is_saving_summary(&self) -> bool {
        self.state.is_saving_summary
    }
    fn capture_countdown_mut(&mut self) -> Option<&mut u32> {
        self.state.capture_active.then_some(&mut self.state.capture_countdown)
    }
    fn clear_capture_countdown(&mut self) {
        self.state.capture_active = false;
    }
    fn waiting_for_permissions(&self) -> bool {
        self.state.waiting_for_permissions
    }
    fn media_deadline_mut(&mut self) -> &mut Option<Instant> {
        &mut self.state.clear_media_message_at
    }
    fn call_album_holder(&mut self, holder: &str, method: &str, path: &str) {
        self.ops.push(json!(["lookup", holder]));
        if self.row["present"] == true {
            self.ops.push(json!(["call", method, path]));
        }
    }

    fn viewport_image(&mut self) -> Option<()> {
        if self.row["missing"].as_bool().unwrap() {
            return None;
        }
        self.ops
            .extend([json!(["viewport"]), json!(["texture"]), json!(["image"])]);
        Some(())
    }
    fn make_directory(&mut self, path: &str) {
        self.ops.push(json!(["mkdir", path]));
    }
    fn capture_time(&mut self) -> SystemTime {
        if self.row["pre_epoch"] == true {
            return UNIX_EPOCH - Duration::from_secs(1);
        }
        UNIX_EPOCH + Duration::from_secs(self.row["second"].as_u64().unwrap())
    }
    fn save_png(&mut self, _: &(), path: &str) -> &'static str {
        self.ops.push(json!(["save_png", path]));
        match self.row["error"].as_i64().unwrap() {
            0 => "OK",
            13 => "ERR_FILE_CANT_WRITE",
            20 => "ERR_CANT_CREATE",
            other => panic!("unexpected test error {other}"),
        }
    }
    fn show_save_result(&mut self, message: impl FnOnce() -> String) {
        self.ops.push(json!(["clear"]));
        self.ops.push(json!(["debug", message()]));
    }
    fn enable_replay_buttons(&mut self) {
        self.ops.push(json!(["enable"]));
    }
    fn clear_message(&mut self) {
        self.ops.push(json!(["expire"]));
    }
    fn now(&self) -> Instant {
        self.now
    }
}

#[test]
fn pre_epoch_clock_stops_each_capture_after_mkdir() {
    use std::panic::{catch_unwind, AssertUnwindSafe};

    // Keep the log clock valid. Only the file timestamp precedes the epoch.
    let row = json!({
        "pre_epoch": true, "second": 1, "platform": "Android", "pictures": "/Pictures",
        "frames": [{"tick": 23}], "missing": false, "error": 0,
    });
    for mode in ["png", "summary", "clip"] {
        let mut state = RootControlState::new();
        state.capture_active = mode != "clip";
        state.capture_countdown = 0;
        state.is_saving_summary = mode == "summary";
        state.video_end_tick = (mode != "png").then_some(23);
        let mut host = Host {
            state, log: vec![], os_index: 0, row: &row, index: 0, ops: vec![], now: Instant::now(),
        };
        let failure = catch_unwind(AssertUnwindSafe(|| {
            GraphwarRootNode::process_capture(&mut host);
            GraphwarRootNode::process_video_capture(&mut host);
        }));
        assert!(failure.is_err(), "{mode}");
        assert_eq!(host.ops.last().unwrap()[0], "mkdir", "{mode}");
        assert_eq!(host.log.len(), 1);
        assert_eq!(host.state.video_end_tick.is_some(), mode != "png");
        assert_eq!(host.ops.iter().filter(|op| op[0] == "add").count(), usize::from(mode != "png"));
    }
}

#[test]
fn directory_permissions_and_png_capture_against_linux() {
    let fixture = include_str!("../fixtures/media_capture_truth.jsonl");
    assert_eq!(fixture.lines().count(), 9);
    for line in fixture.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let start = Instant::now();
        let mut host = Host {
            log: Vec::new(),
            state: RootControlState::new(),
            os_index: 0,
            row: &row,
            index: 0,
            ops: Vec::new(),
            now: start,
        };
        if let Some(permission) = row["permission"].as_str() {
            host.state.waiting_for_permissions = true;
            let stamp = host.utc_now_text();
            host.state.finish_permissions_request(
                |line| host.log.push(line),
                &stamp,
                &PermissionsResult {
                    permission: permission.into(),
                    granted: row["granted"].as_bool().unwrap(),
                },
            );
            assert_eq!(row["waiting"], host.state.waiting_for_permissions);
        } else if let Some(directory) = row["directory"].as_str() {
            assert_eq!(
                GraphwarRootNode::get_media_storage_path(&mut host),
                directory
            );
            assert_eq!(json!(host.ops), row["ops"]);
        } else {
            host.state.capture_active = true;
            host.state.capture_countdown = 1;
            for frame in row["frames"].as_array().unwrap() {
                let t = &frame["instant"];
                host.now =
                    start + Duration::new(t[0].as_u64().unwrap(), t[1].as_u64().unwrap() as u32);
                host.state.waiting_for_permissions = frame["waiting"].as_bool().unwrap();
                host.ops.clear();
                GraphwarRootNode::process_capture(&mut host);
                assert_eq!(frame["ops"], json!(host.ops), "{frame}");
                assert_eq!(frame["active"], u8::from(host.state.capture_active));
                assert_eq!(frame["countdown"], host.state.capture_countdown);
                let expiry = &frame["expires"];
                if let Some(at) = host.state.clear_media_message_at {
                    let d = at.duration_since(start);
                    assert_eq!(expiry, &json!([d.as_secs(), d.subsec_nanos()]));
                } else {
                    // The other word is stale for None.
                    assert_eq!(expiry[1], 1_000_000_000);
                }
            }
        }
        assert_eq!(row["logs"], json!(host.log));
    }
}

use graphwar_root_node as buttons;
#[path = "../scaffold/button_model.rs"]
mod button_model;
use button_model::{process_button_pressed, ModelHooks};

impl ModelHooks for button_model::Model<'_, Host<'_>> {
    fn start_video(&mut self, summary: bool) -> Option<()> {
        assert_eq!(self.state.capture_active, summary);
        assert_eq!(self.state.is_saving_summary, summary);
        self.viewport_image().unwrap();
        self.ops.push(json!(["new", 33, 31, u8::from(summary)]));
        Some(())
    }
    fn on_drop_video_writer(&mut self) {
        self.drop_writer();
    }
    fn with_video_target(&mut self, summary: bool, apply: impl FnOnce(&mut Self, Option<u32>)) {
        let mut backend = GraphwarBackend::default();
        let mut player = GraphwarReplayPlayer::new(Vec::new());
        player.clip_checkpoints = serde_json::from_value(self.row["clips"].clone()).unwrap();
        backend.replay = Some(player);
        let tick = if summary {
            backend.replay.as_ref().and_then(|p| p.clip_checkpoints.last().copied())
        } else {
            backend.get_next_clip_checkpoint(self.row["tick"].as_u64().unwrap() as u32)
        };
        apply(self, tick);
    }
}

impl CommandBusHost for button_model::Model<'_, Host<'_>> {
    button_model::model_fields!();

    fn on_show_screen(&mut self, _: Screen) {
        unreachable!()
    }
    fn on_show_pop_up(&mut self, _: Screen) {
        unreachable!()
    }
    fn on_request_permissions(&mut self) -> bool {
        self.ops.push(json!(["permit"]));
        true
    }
    fn on_play_screen_queue_redraw(&mut self) {
        self.ops.push(json!(["redraw"]));
    }
    fn on_disable_replay_buttons(&mut self) {
        self.ops.push(json!(["disable"]));
    }
    fn on_enable_replay_buttons(&mut self) {
        self.enable_replay_buttons();
    }
    fn on_set_hidden_muted(&mut self, hidden: bool) {
        self.ops.push(json!(["hidden", u8::from(hidden)]));
    }
    fn on_replay_pause(&mut self) {
        self.ops.push(json!(["pause"]));
    }
    fn on_replay_first_checkpoint(&mut self) {
        self.ops.push(json!(["first"]));
    }
}

impl RecordingFrame for &mut Host<'_> {
    type Image = ();
    fn video_end_tick(&self) -> u32 {
        self.state.video_end_tick.unwrap()
    }
    fn video_image(&mut self) -> Option<()> {
        self.viewport_image()
    }
    fn add_video_frame(&mut self, _: &()) {
        self.ops.push(json!(["add", 5]));
    }
    fn current_tick(&self) -> u32 {
        self.row["frames"][self.index]["tick"].as_u64().unwrap() as u32
    }
    fn video_destination(&mut self) -> (String, SystemTime) {
        let dir = GraphwarRootNode::get_media_storage_path(&mut **self);
        self.make_directory(&dir);
        (dir, self.capture_time())
    }
    fn write_video(&mut self, path: String) -> std::io::Result<()> {
        self.ops.push(json!(["save", path]));
        if self.row["error"] == true || self.row["error"] == 13 {
            return Err(std::io::Error::other("ERR_FILE_CANT_WRITE"));
        }
        Ok(())
    }
}

impl VideoCaptureHost for Host<'_> {
    fn recording(&mut self, summary: bool) -> Option<impl RecordingFrame + '_> {
        let s = &mut self.state;
        GraphwarRootNode::active_writer(
            summary,
            || s.capture_active.then_some(&mut s.capture_countdown),
            &mut s.video_end_tick,
            &s.waiting_for_permissions,
        )?;
        Some(self)
    }
    fn has_capture_panel(&self) -> bool {
        self.row["panel"] != false
    }
    fn clear_summary(&mut self) {
        self.state.is_saving_summary = false;
    }
    fn advance_summary(&mut self) {
        self.ops.push(json!(["next"]));
        self.state.capture_active = true;
        self.state.capture_countdown = 1;
    }
    fn next_tick(&mut self) {
        let tick = self.row["frames"][self.index]["player"].as_u64().unwrap();
        self.ops.push(json!(["inject", 14, tick + 1]));
    }
    fn drop_writer(&mut self) {
        self.ops.push(json!(["drop"]));
        self.state.video_end_tick = None;
    }
    fn set_hidden_muted(&mut self, hidden: bool) {
        self.ops.push(json!([
            "bus_mute",
            u8::from(hidden || self.row["muted"] == true)
        ]));
    }
}

fn assert_video(row: &Value, state: &RootControlState, ops: &[Value]) {
    assert_eq!(row["active"], u8::from(state.capture_active));
    assert_eq!(row["countdown"], state.capture_countdown);
    assert_eq!(row["writer"], state.video_end_tick.is_some());
    if let Some(end) = state.video_end_tick {
        assert_eq!(row["target"], end);
    }
    assert_eq!(row["summary"], state.is_saving_summary);
    // Direct RichTextLabel.clear and GraphwarPlayScreenControl.clear_state
    // both call the same Godot method. The oracle distinguishes the two sites.
    let mut expected = row["ops"].clone();
    for op in expected.as_array_mut().unwrap() {
        if op[0] == "expire" {
            op[0] = json!("clear");
        }
    }
    assert_eq!(expected, json!(ops));
}

#[test]
fn replay_buttons_and_capture_loop_against_linux() {
    let fixture = include_str!("../fixtures/replay_capture_truth.jsonl");
    let album = include_str!("../fixtures/album_truth.jsonl");
    assert_eq!(fixture.lines().count(), 6);
    assert_eq!(album.lines().count(), 24);
    for line in fixture.lines().chain(album.lines()) {
        let row: Value = serde_json::from_str(line).unwrap();
        let start = Instant::now();
        let mut host = Host {
            log: Vec::new(),
            state: RootControlState::new(),
            os_index: 0,
            row: &row,
            index: 0,
            ops: vec![],
            now: start,
        };
        let mut state = RootControlState::new();
        process_button_pressed(&mut state, &mut host, row["name"].as_str().unwrap());
        host.state = state;
        assert_video(&row["button"], &host.state, &host.ops);
        for (i, frame) in row["frames"].as_array().unwrap().iter().enumerate() {
            host.ops.clear();
            host.index = i;
            host.now = start + Duration::new(100, i as u32);
            host.state.waiting_for_permissions = frame["waiting"].as_bool().unwrap();
            GraphwarRootNode::process_capture(&mut host);
            GraphwarRootNode::process_video_capture(&mut host);
            assert_video(frame, &host.state, &host.ops);
            if let Some(at) = host.state.clear_media_message_at {
                let d = at.duration_since(start);
                assert_eq!(frame["expires"], json!([d.as_secs(), d.subsec_nanos()]));
            } else {
                assert_eq!(frame["expires"][1], 1_000_000_000);
            }
        }
        assert_eq!(host.os_index, row["platforms"].as_array().map_or(0, Vec::len));
        assert_eq!(row["logs"], json!(host.log));
    }
}
