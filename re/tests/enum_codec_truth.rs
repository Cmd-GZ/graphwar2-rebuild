//! Exercise the public Rust enums against original Linux and macOS inputs.
//! The ABI-specific Err sentinel and internal visitor PCs are tested separately
//! by tools/enum_codec_oracle.py, never through a transmute of a Rust Result.
use gw2_rebuild::{
    graphwar_effect_manager::EffectType,
    graphwar_event::GraphwarEvent,
    graphwar_game_state_manager::GraphwarGameState,
    graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode},
    graphwar_team_manager::GraphwarTeam,
    graphwar_turn_manager::TurnMode,
};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
enum Record {
    Enum {
        name: String,
        variants: Vec<String>,
        checks: Vec<(String, Option<u8>)>,
    },
    Payload {
        name: String,
        tag: usize,
        checks: Vec<(String, Option<bool>)>,
    },
    Fragment,
}

#[derive(Deserialize)]
struct Baseline {
    tag: usize,
    event: String,
}

fn records() -> impl Iterator<Item = Record> {
    include_str!("../fixtures/enum_codecs.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
}

#[test]
fn value_enum_names_indices_and_rejections() {
    let mut count = 0;
    let mut seen = std::collections::BTreeSet::new();
    for row in records() {
        let Record::Enum {
            name,
            variants,
            checks,
        } = row
        else {
            continue;
        };
        assert!(seen.insert(name.clone()));
        if name == "GraphwarEvent" {
            assert_eq!(variants.len(), 74);
            assert!(checks.is_empty());
            continue;
        }
        for (text, expected) in checks {
            macro_rules! decode {
                ($ty:ty) => {
                    serde_json::from_str::<$ty>(&text)
                        .ok()
                        .map(|v| (v as u8, serde_json::to_string(&v).unwrap()))
                };
            }
            let got = match name.as_str() {
                "GraphwarTeam" => decode!(GraphwarTeam),
                "GraphwarGameState" => decode!(GraphwarGameState),
                "EffectType" => decode!(EffectType),
                "AxisMode" => decode!(AxisMode),
                "FunctionMode" => decode!(FunctionMode),
                "TurnMode" => decode!(TurnMode),
                "TimeMode" => decode!(TimeMode),
                _ => panic!("unhandled enum {name}"),
            };
            let want =
                expected.map(|i| (i, serde_json::to_string(&variants[usize::from(i)]).unwrap()));
            assert_eq!(got, want, "{name} input {text}");
            count += 1;
        }
    }
    assert_eq!((seen.len(), count), (8, 182));
}

#[test]
fn event_names_arity_and_ignored_nested_fields() {
    let baseline: Vec<Baseline> = include_str!("../fixtures/event_layout_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    let mut variants = vec![];
    let mut payloads = 0;
    let mut checks_run = 0;
    for row in records() {
        match row {
            Record::Enum {
                name,
                variants: names,
                ..
            } if name == "GraphwarEvent" => variants = names,
            Record::Payload { name, tag, checks } => {
                assert_eq!(tag, payloads);
                assert_eq!(baseline[tag].tag, tag);
                assert_eq!(variants[tag], name);
                for (text, expected) in checks {
                    let decoded = GraphwarEvent::deserialize(text.as_bytes());
                    match expected {
                        None => assert!(decoded.is_none(), "unexpected success on {text}"),
                        Some(true) => {
                            let event = decoded.unwrap_or_else(|| panic!("failed on {text}"));
                            assert_eq!(usize::from(event.wire_tag()), tag);
                            assert_eq!(
                                event.serialize().unwrap(),
                                baseline[tag].event.as_bytes(),
                                "{text}"
                            );
                        }
                        Some(false) => panic!("invalid original result marker"),
                    }
                    checks_run += 1;
                }
                payloads += 1;
            }
            _ => {}
        }
    }
    assert_eq!((payloads, checks_run), (74, 508));
}
