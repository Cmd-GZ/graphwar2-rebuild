//! 真值由 tools/player_config_oracle.py 执行原版 Linux 机器码产生。
//! 验收 `new` / `load` / setter / `lock` / `unlock` / `save` 的状态、FileAccess 接缝文本字节及 OS 环境变量调用序；
//! 不验证真实 Godot 磁盘 I/O 或进程环境。
use std::collections::BTreeMap;

#[path = "support/root_model.rs"]
pub mod graphwar_root_node;

use gw2_rebuild::_scaffold::player_config_file::{
    read_profile, PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile,
};
use gw2_rebuild::graphwar_player_config::{GraphwarPlayerConfig, PLAYER_CONFIG_PATH};
use serde::Deserialize;

#[derive(Debug, Deserialize, PartialEq)]
struct State {
    name: String,
    saved: [String; 3],
    active: [String; 3],
    counter: u32,
    unlocked: bool,
    muted: bool,
}

impl State {
    fn config(&self) -> GraphwarPlayerConfig {
        GraphwarPlayerConfig {
            name: self.name.clone(),
            saved_skin: self.saved[0].clone(),
            saved_face: self.saved[1].clone(),
            saved_hat: self.saved[2].clone(),
            skin: self.active[0].clone(),
            face: self.active[1].clone(),
            hat: self.active[2].clone(),
            change_counter: self.counter,
            selection_unlocked: self.unlocked,
            muted: self.muted,
        }
    }
}

#[derive(Deserialize)]
struct Step {
    method: String,
    value: String,
    state: State,
    at_save: Vec<State>,
    writes: Vec<String>,
    read_opens: usize,
    write_opens: usize,
    closes: usize,
    env_calls: Vec<[String; 2]>,
}

#[derive(Deserialize)]
struct Case {
    initial: Option<State>,
    opened: bool,
    file_text: Option<String>,
    env: BTreeMap<String, String>,
    steps: Vec<Step>,
}

#[derive(Default)]
struct File {
    opened: bool,
    file_text: Option<String>,
    active_write: bool,
    active_read: bool,
    write_opens: usize,
    read_opens: usize,
    closes: usize,
    writes: Vec<String>,
}

impl PlayerConfigFile for File {
    fn open_write(&mut self, path: &str) -> bool {
        assert_eq!(path, PLAYER_CONFIG_PATH);
        assert!(!self.active_write && !self.active_read);
        self.write_opens += 1;
        self.active_write = self.opened;
        self.opened
    }
    fn finish_write(&mut self, text: String) {
        assert!(self.active_write);
        self.writes.push(text.clone());
        assert!(self.active_write && !self.active_read);
        self.active_write = false;
        self.closes += 1;
        drop(text);
    }
}

impl PlayerConfigReadFile for File {
    fn open_read(&mut self, path: &str) -> bool {
        assert_eq!(path, PLAYER_CONFIG_PATH);
        assert!(!self.active_write && !self.active_read);
        self.read_opens += 1;
        let ok = self.file_text.is_some();
        self.active_read = ok;
        ok
    }
    fn get_as_text(&mut self) -> String {
        assert!(self.active_read);
        self.file_text.clone().expect("open_read succeeded")
    }
    fn finish_read(&mut self, text: String) {
        assert!(self.active_read && !self.active_write);
        assert_eq!(self.file_text.as_deref(), Some(text.as_str()));
        self.active_read = false;
        self.closes += 1;
        drop(text);
    }
}

struct Env {
    vars: BTreeMap<String, String>,
    calls: Vec<[String; 2]>,
}

impl PlayerConfigEnv for Env {
    type Value = String;

    fn has_environment(&mut self, key: &str) -> bool {
        self.calls.push(["has".into(), key.into()]);
        self.vars.contains_key(key)
    }
    fn get_environment(&mut self, key: &str) -> String {
        self.calls.push(["get".into(), key.into()]);
        self.vars.get(key).cloned().unwrap_or_default()
    }
}

#[test]
fn state_load_and_save_bytes_match_original_machine_code() {
    let lines: Vec<&str> = include_str!("../fixtures/player_config_truth.jsonl")
        .lines()
        .collect();
    assert!(
        lines.len() >= 110,
        "expected full new/load/on_text_change/toggle_mute/mutation oracle corpus"
    );

    for (line, text) in lines.iter().enumerate() {
        let case: Case = serde_json::from_str(text).unwrap();
        let mut cfg: Option<GraphwarPlayerConfig> = case.initial.as_ref().map(State::config);
        let mut file = File {
            opened: case.opened,
            file_text: case.file_text.clone(),
            ..File::default()
        };
        let mut env = Env {
            vars: case.env.clone(),
            calls: Vec::new(),
        };
        let mut saves = Vec::new();
        for (index, step) in case.steps.iter().enumerate() {
            let mut save = |profile: &GraphwarPlayerConfig| {
                saves.push(profile.clone());
                profile.write_to(&mut file);
            };
            match step.method.as_str() {
                "new" => cfg = Some(read_profile(&mut file, &mut env)),
                "load" => cfg
                    .as_mut()
                    .expect("load requires initial state")
                    .read_from(&mut file, &mut env),
                "on_text_change" => {
                    let cfg = cfg.as_mut().expect("state initialized");
                    let mut name = String::with_capacity(step.value.len() + 13);
                    name.push_str(&step.value);
                    let buffer = (name.as_ptr(), name.capacity(), name.len());
                    cfg.change_name(name, save);
                    assert_eq!(
                        (cfg.name.as_ptr(), cfg.name.capacity(), cfg.name.len()),
                        buffer,
                        "moved name buffer at fixture line {}, step {index}",
                        line + 1
                    );
                }
                "toggle_mute" => {
                    let c = cfg.as_mut().expect("state initialized");
                    let next = !c.muted;
                    c.change_muted(next, save);
                }
                "hat" => cfg
                    .as_mut()
                    .expect("state initialized")
                    .change_hat(step.value.clone(), save),
                "face" => cfg
                    .as_mut()
                    .expect("state initialized")
                    .change_face(step.value.clone(), save),
                "skin" => cfg
                    .as_mut()
                    .expect("state initialized")
                    .change_skin(step.value.clone(), save),
                "lock" => cfg.as_mut().expect("state initialized").lock(),
                "unlock" => cfg.as_mut().expect("state initialized").unlock(),
                "save" => save(cfg.as_ref().expect("state initialized")),
                other => panic!("unknown original operation: {other}"),
            }
            assert_eq!(
                cfg.as_ref().expect("state present"),
                &step.state.config(),
                "fixture line {}, step {index}",
                line + 1
            );
            assert_eq!(
                file.writes,
                step.writes,
                "serialized bytes, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                file.write_opens,
                step.write_opens,
                "write open calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                file.write_opens,
                step.at_save.len(),
                "save calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                file.read_opens,
                step.read_opens,
                "read open calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                file.closes,
                step.closes,
                "close calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                env.calls,
                step.env_calls,
                "os env calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(
                saves,
                step.at_save.iter().map(State::config).collect::<Vec<_>>(),
                "state at save entry, line {}, step {index}",
                line + 1
            );
            assert!(!file.active_write && !file.active_read);
        }
    }
}

#[test]
fn field_offsets_match_observed_linux_object() {
    use std::mem::{offset_of, size_of};
    assert_eq!(size_of::<GraphwarPlayerConfig>(), 0xb0);
    assert_eq!(offset_of!(GraphwarPlayerConfig, name), 0x00);
    assert_eq!(offset_of!(GraphwarPlayerConfig, saved_skin), 0x18);
    assert_eq!(offset_of!(GraphwarPlayerConfig, saved_face), 0x30);
    assert_eq!(offset_of!(GraphwarPlayerConfig, saved_hat), 0x48);
    assert_eq!(offset_of!(GraphwarPlayerConfig, skin), 0x60);
    assert_eq!(offset_of!(GraphwarPlayerConfig, face), 0x78);
    assert_eq!(offset_of!(GraphwarPlayerConfig, hat), 0x90);
    assert_eq!(offset_of!(GraphwarPlayerConfig, change_counter), 0xa8);
    assert_eq!(offset_of!(GraphwarPlayerConfig, selection_unlocked), 0xac);
    assert_eq!(offset_of!(GraphwarPlayerConfig, muted), 0xad);
}

/// Linux 0x3a22f0..0x3a2bab。原版嵌套构造器共享配置，文件与 OS 输入均由探针提供。
#[test]
fn root_init_and_backend_keep_the_same_profile() {
    use gw2_rebuild::graphwar_backend::GraphwarBackend;
    use gw2_rebuild::graphwar_campaign_control::CAMPAIGN_LEVEL_COUNT;
    use gw2_rebuild::graphwar_level_manager::GraphwarLevelManager;
    use crate::graphwar_root_node::{user_args_from, Args, RootControlState};
    use gw2_rebuild::graphwar_texture_loader::TextureCatalog;
    use serde_json::{json, Value};
    use std::{cell::RefCell, rc::Rc};

    for line in include_str!("../fixtures/root_init_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut file = File {
            file_text: serde_json::from_value(row["file"].clone()).unwrap(),
            ..File::default()
        };
        let mut env = Env {
            vars: serde_json::from_value(row["env"].clone()).unwrap(),
            calls: Vec::new(),
        };
        let cfg = Rc::new(RefCell::new(read_profile(&mut file, &mut env)));
        let argv: Vec<String> = serde_json::from_value(row["argv"].clone()).unwrap();
        let opts = Args::startup_from(user_args_from(argv), |_, _| {});
        assert_eq!(json!({
            "server_port": opts.server_port,
            "broadcast_port": opts.broadcast_port,
            "logger_port": opts.logger_port,
            "broker_address": opts.broker_address,
            "crash_report_address": opts.crash_report_address,
        }), row["config"]);
        let backend = GraphwarBackend::new(Rc::clone(&cfg));
        assert!(Rc::ptr_eq(&backend.player_config, &cfg));
        assert_eq!(Rc::strong_count(&cfg), row["profile_refs"].as_u64().unwrap() as usize);
        let expected: State = serde_json::from_value(row["profile"].clone()).unwrap();
        assert_eq!(*backend.player_config.borrow(), expected.config());
        assert_eq!((file.read_opens, file.write_opens), (1, 0));
        assert!(backend.client.is_none() && backend.server.is_none() && backend.replay.is_none());
        assert!(backend.broker.is_none() && backend.lan_broadcaster.is_none());
        assert!(backend.subscription_names().is_empty());
        assert_eq!(backend.room_name, row["room"]);
        assert_eq!(backend.function_text, row["text"]);
        let levels = GraphwarLevelManager::new();
        let found = (0..CAMPAIGN_LEVEL_COUNT)
            .filter(|i| levels.get_level_data(&format!("level_{i}")).is_some())
            .count();
        assert_eq!(json!(found), row["levels"]);
        assert_eq!(json!(TextureCatalog::paths().loaded_count()), row["textures"]);
        let root = RootControlState::new();
        assert!(root.clear_media_message_at.is_none());
        assert_eq!(json!([
            u8::from(root.is_saving_summary), u8::from(root.waiting_for_permissions),
            root.app_mode as u8, root.previous_game_state.map_or(8, |s| s as u8)
        ]), row["flags"]);
    }
}
