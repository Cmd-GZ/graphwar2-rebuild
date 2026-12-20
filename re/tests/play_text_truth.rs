//! Compare the actual control's RichTextLabel calls with the two original ELF runs.
use gw2_rebuild::graphwar_play_screen_control::{
    GraphwarPlayScreenControl, PlayScreenState, RichTextDebugSink, ZERO_WIDTH_OPERATORS, ZERO_WIDTH_SPACE,
};
use serde_json::{json, Value};

struct Label {
    width: f32,
    ops: Vec<Value>,
}

impl RichTextDebugSink for Label {
    type Label = ();
    fn debug_text_label(&mut self) {}
    fn push_color(&mut self, _: (), color: [f32; 4]) {
        let [r, g, b, a] = color.map(f32::to_bits);
        self.ops.push(json!(["color", r, g, b, a]));
    }
    fn get_size(&mut self, _: ()) -> (f32, f32) {
        self.ops.push(json!(["size"]));
        (self.width, 987.0)
    }
    fn push_font_size(&mut self, _: (), size: i32) {
        self.ops.push(json!(["font", size]));
    }
    fn push_outline_size(&mut self, _: (), size: i32) {
        self.ops.push(json!(["outline_size", size]));
    }
    fn push_outline_color(&mut self, _: (), color: [f32; 4]) {
        let [r, g, b, a] = color.map(f32::to_bits);
        self.ops.push(json!(["outline_color", r, g, b, a]));
    }
    fn append_text(&mut self, _: (), text: &str) {
        self.ops.push(json!(["append", text]));
    }
    fn pop(&mut self, _: ()) {
        self.ops.push(json!(["pop"]));
    }
}

#[test]
fn play_text_matches_linux_and_android() {
    let control = PlayScreenState::default();
    let cases = include_str!("../fixtures/play_text_truth.jsonl");
    assert_eq!(cases.lines().count(), 7);
    for line in cases.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut label = Label {
            width: row["width"].as_f64().unwrap() as f32,
            ops: Vec::new(),
        };
        let text = row["text"].as_str().unwrap().to_owned();
        if let Some(name) = row["player"].as_str() {
            let pairs = ZERO_WIDTH_OPERATORS
                .map(|c| json!([c, format!("{ZERO_WIDTH_SPACE}{c}{ZERO_WIDTH_SPACE}")]));
            assert_eq!(row["replacements"], json!(pairs));
            GraphwarPlayScreenControl::append_function_entry(
                &mut label,
                name.into(),
                text,
                row["derivative"].as_bool().unwrap(),
                serde_json::from_value(row["color"].clone()).unwrap(),
            );
        } else {
            control.append_debug_text(&mut label, text);
        }
        assert_eq!(json!(label.ops), row["ops"], "{line}");
    }
}
