//! 真值由 `tools/campaign_control_oracle.py` 执行原版 Linux `libgraphwarrust.so` 机器码产生。
//! 覆盖原版 `GraphwarCampaignControl` 全部 5 个方法：
//! `get_level_as_int`、`get_current_level`、`load_current_level`（`RootNode::ready` 内联段）、
//! `save_current_level`、`show_hide_campaign_levels`（含缺节点 `Option::unwrap` panic 边界）。
//! 仅验收状态、按钮可见性调用序列与 `FileAccess` 接缝字节；不验证真实 Godot 场景树或磁盘 I/O。

use std::panic::{catch_unwind, AssertUnwindSafe};

use gw2_rebuild::graphwar_campaign_control::{
    CampaignFileAccess, CampaignFileMode, CampaignLevelNodes, GraphwarCampaignControl,
    JoinLevelTimeDisplay, CAMPAIGN_LEVEL_COUNT, CAMPAIGN_SAVE_PATH, LEVEL_INFO,
};
use serde::Deserialize;

#[derive(Debug, Deserialize)]
#[serde(tag = "op")]
enum Case {
    #[serde(rename = "get_level_as_int")]
    GetLevelAsInt { input: String, result: Option<u32> },
    #[serde(rename = "get_current_level")]
    GetCurrentLevel {
        file_text: Option<String>,
        result: Option<u32>,
        opens: Vec<(u32, bool)>,
        closes: usize,
    },
    #[serde(rename = "load_current_level")]
    LoadCurrentLevel {
        file_text: Option<String>,
        opens: Vec<(u32, bool)>,
        closes: usize,
        show_hide_limits: Vec<u32>,
        visibility: Vec<(String, bool)>,
    },
    #[serde(rename = "show_hide_campaign_levels")]
    ShowHide {
        limit: u32,
        visibility: Vec<(String, bool)>,
    },
    #[serde(rename = "show_hide_missing_node")]
    ShowHideMissingNode {
        limit: u32,
        missing_node: String,
        panic: String,
        visibility_before_panic: Vec<(String, bool)>,
    },
    #[serde(rename = "save_current_level")]
    SaveCurrentLevel {
        existing: Option<String>,
        new_text: String,
        write_ok: bool,
        opens: Vec<(u32, bool)>,
        closes: usize,
        writes: Vec<String>,
        final_file: Option<String>,
        show_hide_limits: Vec<u32>,
        visibility: Vec<(String, bool)>,
    },
    #[serde(rename = "sequence")]
    Sequence { steps: Vec<SeqStep> },
}

#[derive(Debug, Deserialize)]
struct SeqStep {
    kind: String,
    arg: Option<String>,
    result: Option<u32>,
    opens: Vec<(u32, bool)>,
    writes: Vec<String>,
    show_hide_limits: Vec<u32>,
    file_text: Option<String>,
}

struct MockFile {
    file_text: Option<String>,
    write_ok: bool,
    active_mode: Option<CampaignFileMode>,
    opens: Vec<(u32, bool)>,
    closes: usize,
    writes: Vec<String>,
}

impl MockFile {
    fn new(file_text: Option<String>, write_ok: bool) -> Self {
        Self {
            file_text,
            write_ok,
            active_mode: None,
            opens: Vec::new(),
            closes: 0,
            writes: Vec::new(),
        }
    }
}

impl CampaignFileAccess for MockFile {
    fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool {
        assert_eq!(path, CAMPAIGN_SAVE_PATH);
        assert!(self.active_mode.is_none(), "overlapping FileAccess handles");
        let ok = match mode {
            CampaignFileMode::Read => self.file_text.is_some(),
            CampaignFileMode::Write => self.write_ok,
        };
        self.opens.push((mode as u32, ok));
        if ok {
            self.active_mode = Some(mode);
        }
        ok
    }

    fn get_as_text(&mut self) -> String {
        assert_eq!(self.active_mode, Some(CampaignFileMode::Read));
        self.file_text
            .clone()
            .expect("get_as_text called without existing file")
    }

    fn store_string(&mut self, text: &str) {
        assert_eq!(self.active_mode, Some(CampaignFileMode::Write));
        self.writes.push(text.to_string());
        self.file_text = Some(text.to_string());
    }

    fn close(&mut self) {
        assert!(self.active_mode.is_some(), "close without active handle");
        self.active_mode = None;
        self.closes += 1;
    }
}

#[derive(Default)]
struct MockNodes {
    missing_node: Option<String>,
    visibility: Vec<(String, bool)>,
}

impl CampaignLevelNodes for MockNodes {
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
        if self.missing_node.as_deref() == Some(node_name) {
            return None;
        }
        self.visibility.push((node_name.to_string(), visible));
        Some(())
    }
}

fn expected_visibility(limit: u32) -> Vec<(String, bool)> {
    (0..CAMPAIGN_LEVEL_COUNT)
        .map(|i| (format!("level_{i}"), i <= limit))
        .collect()
}

#[test]
fn campaign_control_matches_original_machine_code() {
    let fixture = include_str!("../fixtures/campaign_control_truth.jsonl");
    let mut count = 0usize;

    for (line, text) in fixture.lines().enumerate() {
        count += 1;
        let case: Case = serde_json::from_str(text)
            .unwrap_or_else(|e| panic!("fixture line {}: {e}", line + 1));

        match case {
            Case::GetLevelAsInt { input, result } => {
                assert_eq!(
                    GraphwarCampaignControl::get_level_as_int(&input),
                    result,
                    "get_level_as_int({input:?}) line {}",
                    line + 1
                );
            }
            Case::GetCurrentLevel {
                file_text,
                result,
                opens,
                closes,
            } => {
                let mut fs = MockFile::new(file_text, true);
                let got = GraphwarCampaignControl::get_current_level(&mut fs);
                assert_eq!(got, result, "get_current_level result line {}", line + 1);
                assert_eq!(fs.opens, opens, "get_current_level opens line {}", line + 1);
                assert_eq!(
                    fs.closes,
                    closes,
                    "get_current_level closes line {}",
                    line + 1
                );
                assert!(fs.active_mode.is_none());
            }
            Case::LoadCurrentLevel {
                file_text,
                opens,
                closes,
                show_hide_limits,
                visibility,
            } => {
                let mut fs = MockFile::new(file_text, true);
                let mut ctrl = GraphwarCampaignControl::new(MockNodes::default());
                ctrl.load_current_level(&mut fs);
                assert_eq!(fs.opens, opens, "load_current_level opens line {}", line + 1);
                assert_eq!(
                    fs.closes,
                    closes,
                    "load_current_level closes line {}",
                    line + 1
                );
                assert!(fs.active_mode.is_none());
                assert_eq!(show_hide_limits.len(), 1);
                assert_eq!(
                    ctrl.root_node.visibility,
                    visibility,
                    "load_current_level visibility line {}",
                    line + 1
                );
                assert_eq!(
                    ctrl.root_node.visibility,
                    expected_visibility(show_hide_limits[0]),
                    "load_current_level limit={} line {}",
                    show_hide_limits[0],
                    line + 1
                );
            }
            Case::ShowHide { limit, visibility } => {
                let mut ctrl = GraphwarCampaignControl::new(MockNodes::default());
                ctrl.show_hide_campaign_levels(limit);
                assert_eq!(
                    ctrl.root_node.visibility,
                    visibility,
                    "show_hide_campaign_levels({limit}) line {}",
                    line + 1
                );
            }
            Case::ShowHideMissingNode {
                limit,
                missing_node,
                panic,
                visibility_before_panic,
            } => {
                assert_eq!(panic, "option_unwrap");
                let mut ctrl = GraphwarCampaignControl::new(MockNodes {
                    missing_node: Some(missing_node),
                    visibility: Vec::new(),
                });
                let res = catch_unwind(AssertUnwindSafe(|| {
                    ctrl.show_hide_campaign_levels(limit);
                }));
                assert!(res.is_err(), "expected panic when level node is missing");
                assert_eq!(
                    ctrl.root_node.visibility,
                    visibility_before_panic,
                    "visibility before panic line {}",
                    line + 1
                );
            }
            Case::SaveCurrentLevel {
                existing,
                new_text,
                write_ok,
                opens,
                closes,
                writes,
                final_file,
                show_hide_limits,
                visibility,
            } => {
                let mut fs = MockFile::new(existing, write_ok);
                let mut ctrl = GraphwarCampaignControl::new(MockNodes::default());
                ctrl.save_current_level(&new_text, &mut fs);
                assert_eq!(fs.opens, opens, "save opens line {}", line + 1);
                assert_eq!(fs.closes, closes, "save closes line {}", line + 1);
                assert_eq!(fs.writes, writes, "save writes line {}", line + 1);
                assert_eq!(
                    fs.file_text,
                    final_file,
                    "save final_file line {}",
                    line + 1
                );
                assert!(fs.active_mode.is_none());
                assert_eq!(
                    ctrl.root_node.visibility,
                    visibility,
                    "save visibility line {}",
                    line + 1
                );
                let expected_vis: Vec<(String, bool)> = show_hide_limits
                    .iter()
                    .flat_map(|&lim| expected_visibility(lim))
                    .collect();
                assert_eq!(
                    ctrl.root_node.visibility,
                    expected_vis,
                    "save show_hide_limits line {}",
                    line + 1
                );
            }
            Case::Sequence { steps } => {
                let mut fs = MockFile::new(None, true);
                let mut ctrl = GraphwarCampaignControl::new(MockNodes::default());
                for (idx, step) in steps.iter().enumerate() {
                    let prev_opens = fs.opens.len();
                    let prev_writes = fs.writes.len();
                    let prev_vis = ctrl.root_node.visibility.len();
                    let got = match step.kind.as_str() {
                        "get" => GraphwarCampaignControl::get_current_level(&mut fs),
                        "save" => {
                            let arg = step.arg.as_deref().expect("save step missing arg");
                            ctrl.save_current_level(arg, &mut fs);
                            None
                        }
                        other => panic!("unknown sequence step kind: {other}"),
                    };
                    assert!(fs.active_mode.is_none());
                    assert_eq!(got, step.result, "sequence step {idx} result");
                    assert_eq!(&fs.opens[prev_opens..], step.opens.as_slice(), "step {idx} opens");
                    assert_eq!(
                        &fs.writes[prev_writes..],
                        step.writes.as_slice(),
                        "step {idx} writes"
                    );
                    assert_eq!(fs.file_text, step.file_text, "step {idx} file_text");
                    let expected_vis: Vec<(String, bool)> = step
                        .show_hide_limits
                        .iter()
                        .flat_map(|&lim| expected_visibility(lim))
                        .collect();
                    assert_eq!(
                        &ctrl.root_node.visibility[prev_vis..],
                        expected_vis.as_slice(),
                        "step {idx} visibility"
                    );
                }
            }
        }
    }

    assert_eq!(count, 91, "expected all 91 oracle fixture scenarios");
}

#[test]
fn popup_turn_limit_and_time_button_match_linux_and_windows_level_data() {
    // 原版 LevelData +0x30..+0x38 (Option<u32>) 21 关逐位真值：
    // 除 level_10 弹窗显示 Some(4)（对局内为 Some(6)）外，其余 20 关与 turn_limit 一致。
    let expected: [Option<u32>; 21] = [
        None,
        Some(5),
        Some(5),
        Some(10),
        Some(10),
        None,
        Some(6),
        Some(1),
        Some(6),
        None,
        Some(4),
        None,
        Some(5),
        Some(5),
        None,
        None,
        None,
        Some(6),
        None,
        None,
        None,
    ];
    for (idx, lv) in LEVEL_INFO.iter().enumerate() {
        assert_eq!(lv.popup_turn_limit(), expected[idx], "level_{idx}");
        let disp = lv.join_level_time_display();
        match expected[idx] {
            Some(n) => assert_eq!(disp, JoinLevelTimeDisplay::TurnLimit(n), "level_{idx}"),
            None => assert_eq!(
                disp,
                JoinLevelTimeDisplay::TimeIcon(lv.modes.time()),
                "level_{idx}"
            ),
        }
    }
    // 明确钉住原版 level_10 的弹窗 vs 对局差异
    assert_eq!(LEVEL_INFO[10].turn_limit, Some(6));
    assert_eq!(LEVEL_INFO[10].popup_turn_limit(), Some(4));
}
