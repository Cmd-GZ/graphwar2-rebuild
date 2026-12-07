//! 真值由 tools/player_config_oracle.py 执行原版 Linux 机器码产生。
//! 仅验收状态和 FileAccess 接缝处的文本字节；不验证真实 Godot I/O 或载入。
use gw2_rebuild::_scaffold::player_config_file::PlayerConfigFile;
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
}

#[derive(Deserialize)]
struct Case {
    initial: State,
    opened: bool,
    steps: Vec<Step>,
}

#[derive(Default)]
struct File {
    opened: bool,
    active: bool,
    opens: usize,
    closes: usize,
    writes: Vec<String>,
}

impl PlayerConfigFile for File {
    fn open_write(&mut self, path: &str) -> bool {
        assert_eq!(path, PLAYER_CONFIG_PATH);
        assert!(!self.active);
        self.opens += 1;
        self.active = self.opened;
        self.opened
    }
    fn store_string(&mut self, text: &str) {
        assert!(self.active);
        self.writes.push(text.into());
    }
    fn close(&mut self) {
        assert!(self.active);
        self.active = false;
        self.closes += 1;
    }
}

#[test]
fn state_and_save_bytes_match_original_machine_code() {
    for (line, text) in include_str!("../fixtures/player_config_truth.jsonl")
        .lines()
        .enumerate()
    {
        let case: Case = serde_json::from_str(text).unwrap();
        let mut cfg = case.initial.config();
        let mut file = File {
            opened: case.opened,
            ..File::default()
        };
        for (index, step) in case.steps.iter().enumerate() {
            match step.method.as_str() {
                "hat" => cfg.set_hat(&step.value, &mut file),
                "face" => cfg.set_face(&step.value, &mut file),
                "skin" => cfg.set_skin(&step.value, &mut file),
                "lock" => cfg.lock(),
                "unlock" => cfg.unlock(),
                "save" => cfg.save(&mut file),
                other => panic!("unknown original operation: {other}"),
            }
            assert_eq!(
                cfg,
                step.state.config(),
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
                file.opens,
                step.at_save.len(),
                "save calls, line {}, step {index}",
                line + 1
            );
            assert_eq!(file.closes, step.writes.len());
            assert!(!file.active);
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
