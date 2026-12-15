//! Linux 0x3a5760, 0x3b0830, 0x3b00d0, 0x3b4ec0. Video cases observe the root
//! at the Godot, replay and encoder boundaries. The encoder has its own byte comparison.
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_logger::GraphwarLogger;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_root_node::{
    process_button_pressed, CommandBusHost, GraphwarRootNode, MediaCaptureHost, MediaPathHost,
    PermissionsResult, RootControlState, Screen, VideoCaptureHost,
};
use serde_json::{json, Value};
use std::time::{Duration, Instant};

struct Host<'a> {
    row: &'a Value,
    index: usize,
    ops: Vec<Value>,
    now: Instant,
}

impl MediaPathHost for Host<'_> {
    fn system_dir(&mut self, dir: i32, shared: bool) -> String {
        self.ops.push(json!(["system_dir", dir, u8::from(shared)]));
        self.row["pictures"].as_str().unwrap().into()
    }

    fn utc_now_text(&mut self) -> String {
        chrono::DateTime::from_timestamp(self.row["second"].as_i64().unwrap(), 456_000_000)
            .unwrap()
            .to_string()
    }

    fn os_name(&mut self) -> String {
        self.row["platform"].as_str().unwrap().into()
    }

    fn globalize_media_dir(&mut self, path: &str) -> String {
        self.ops.push(json!(["globalize", path]));
        "/user/graphwar_media/".into()
    }
}

impl MediaCaptureHost for Host<'_> {
    type Image = ();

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
    fn unix_seconds(&mut self) -> u64 {
        self.row["second"].as_u64().unwrap()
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
    fn show_save_result(&mut self, message: String) {
        self.ops.push(json!(["clear"]));
        self.ops.push(json!(["debug", message]));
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
fn directory_permissions_and_png_capture_against_linux() {
    let fixture = include_str!("../fixtures/media_capture_truth.jsonl");
    assert_eq!(fixture.lines().count(), 9);
    for line in fixture.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut log = GraphwarLogger::default();
        let mut state = RootControlState::new();
        let start = Instant::now();
        let mut host = Host {
            row: &row,
            index: 0,
            ops: Vec::new(),
            now: start,
        };
        if let Some(permission) = row["permission"].as_str() {
            state.waiting_for_permissions = true;
            state.finish_permissions_request(
                &mut log,
                &host.utc_now_text(),
                &PermissionsResult {
                    permission: permission.into(),
                    granted: row["granted"].as_bool().unwrap(),
                },
            );
            assert_eq!(row["waiting"], state.waiting_for_permissions);
        } else if let Some(directory) = row["directory"].as_str() {
            assert_eq!(
                GraphwarRootNode::get_media_storage_path(&mut host, &mut log),
                directory
            );
            assert_eq!(json!(host.ops), row["ops"]);
        } else {
            state.capture_active = true;
            state.capture_countdown = 1;
            for frame in row["frames"].as_array().unwrap() {
                let t = &frame["instant"];
                host.now =
                    start + Duration::new(t[0].as_u64().unwrap(), t[1].as_u64().unwrap() as u32);
                state.waiting_for_permissions = frame["waiting"].as_bool().unwrap();
                host.ops.clear();
                state.process_capture(&mut host, &mut log);
                assert_eq!(frame["ops"], json!(host.ops), "{frame}");
                assert_eq!(frame["active"], u8::from(state.capture_active));
                assert_eq!(frame["countdown"], state.capture_countdown);
                let expiry = &frame["expires"];
                if let Some(at) = state.clear_media_message_at {
                    let d = at.duration_since(start);
                    assert_eq!(expiry, &json!([d.as_secs(), d.subsec_nanos()]));
                } else {
                    // The other word is stale for None.
                    assert_eq!(expiry[1], 1_000_000_000);
                }
            }
        }
        assert_eq!(row["logs"], json!(log.process()));
    }
}

impl CommandBusHost for Host<'_> {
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
    fn on_start_video_clip(&mut self) {
        self.viewport_image().unwrap();
        self.ops.push(json!(["new", 33, 31, 0]));
    }
    fn on_start_video_summary(&mut self) {
        self.viewport_image().unwrap();
        self.ops.push(json!(["new", 33, 31, 1]));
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
    fn on_drop_video_writer(&mut self) {
        self.drop_writer();
    }
    fn on_video_end_tick(&self, summary: bool) -> Option<u32> {
        let mut backend = GraphwarBackend::new();
        let mut player = GraphwarReplayPlayer::new(Vec::new());
        player.clip_checkpoints = serde_json::from_value(self.row["clips"].clone()).unwrap();
        backend.replay = Some(player);
        if summary {
            backend.replay.as_ref()?.clip_checkpoints.last().copied()
        } else {
            backend.get_next_clip_checkpoint(self.row["tick"].as_u64().unwrap() as u32)
        }
    }
}

impl VideoCaptureHost for Host<'_> {
    fn add_video_frame(&mut self, _: &()) -> std::io::Result<()> {
        self.ops.push(json!(["add", 5]));
        Ok(())
    }
    fn current_tick(&self) -> u32 {
        self.row["frames"][self.index]["tick"].as_u64().unwrap() as u32
    }
    fn next_checkpoint(&mut self) {
        self.ops.push(json!(["next"]));
    }
    fn next_tick(&mut self) {
        let tick = self.row["frames"][self.index]["player"].as_u64().unwrap();
        self.ops.push(json!(["inject", 14, tick + 1]));
    }
    fn write_video(&mut self, path: &str) -> std::io::Result<()> {
        self.ops.push(json!(["save", path]));
        if self.row["error"] == true {
            return Err(std::io::Error::other("ERR_FILE_CANT_WRITE"));
        }
        Ok(())
    }
    fn drop_writer(&mut self) {
        self.ops.push(json!(["drop"]));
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
    assert_eq!(fixture.lines().count(), 6);
    for line in fixture.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut log = GraphwarLogger::default();
        let mut state = RootControlState::new();
        let start = Instant::now();
        let mut host = Host {
            row: &row,
            index: 0,
            ops: vec![],
            now: start,
        };
        process_button_pressed(&mut state, &mut host, row["name"].as_str().unwrap());
        assert_video(&row["button"], &state, &host.ops);
        for (i, frame) in row["frames"].as_array().unwrap().iter().enumerate() {
            host.ops.clear();
            host.index = i;
            host.now = start + Duration::new(100, i as u32);
            state.waiting_for_permissions = frame["waiting"].as_bool().unwrap();
            state.process_capture(&mut host, &mut log);
            state.process_video_capture(&mut host, &mut log);
            assert_video(frame, &state, &host.ops);
            if let Some(at) = state.clear_media_message_at {
                let d = at.duration_since(start);
                assert_eq!(frame["expires"], json!([d.as_secs(), d.subsec_nanos()]));
            } else {
                assert_eq!(frame["expires"][1], 1_000_000_000);
            }
        }
        assert_eq!(row["logs"], json!(log.process()));
    }
}
