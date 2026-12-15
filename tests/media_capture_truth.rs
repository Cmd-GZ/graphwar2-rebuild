//! Linux 0x3a5760..0x3a619c, 0x3b00d0, 0x3b4ec0. Only the Godot boundary is faked.
use gw2_rebuild::graphwar_logger::GraphwarLogger;
use gw2_rebuild::graphwar_root_node::{
    GraphwarRootNode, MediaCaptureHost, MediaPathHost, PermissionsResult, RootControlState,
};
use serde_json::{json, Value};
use std::time::{Duration, Instant};

struct Host<'a> {
    row: &'a Value,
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
