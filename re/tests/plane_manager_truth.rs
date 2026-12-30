//! Linux machine-code inputs and outputs from the draw_util, plane and obstacle_drawer oracles.

use gw2_rebuild::graphwar_computer_player_manager::ComputerPlayers;
use gw2_rebuild::graphwar_draw_util::GraphwarDrawUtil;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::_scaffold::live_runtime::LiveGameClient;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::_scaffold::graphwar_plane_model::{self as model, PixelRect, PlaneIntent};
use gw2_rebuild::graphwar_plane::self as gp;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::_scaffold::obstacle_drawer_model::fill_pixels;
use gw2_rebuild::obstacle_drawer as od;
use serde::Deserialize;
use std::rc::Rc;

#[derive(Deserialize)]
struct Roster {
    case: String,
    local: Vec<u32>,
    teams: Vec<(u32, u8)>,
    bots: Vec<u32>,
    turn: Vec<u32>,
    mode: u8,
}

impl Roster {
    fn client(&self) -> LiveGameClient {
        let c = LiveGameClient::from_replay(vec![], None, Default::default());
        self.populate(&c.remote_host.modules().upgrade().unwrap().borrow());
        assert!(Rc::ptr_eq(
            &c.module::<GraphwarLocalPlayerManager>(),
            &c.local_player_mgr
        ));
        c
    }

    fn populate(&self, modules: &GraphwarModuleContainer) {
        let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();
        local.borrow_mut().player_ids.clone_from(&self.local);
        for &(id, team) in &self.teams {
            modules
                .get_module::<GraphwarTeamManager>()
                .unwrap()
                .borrow_mut()
                .add_to_team(id, GraphwarTeam::from_byte(team).unwrap());
        }
        for &bot in &self.bots {
            modules
                .get_module::<ComputerPlayers>()
                .unwrap()
                .borrow_mut()
                .add_computer_player(bot, 1, 1, 5, 100);
        }
        let turns = modules.get_module::<GraphwarTurnManager>().unwrap();
        for (i, id) in self.turn.iter().enumerate() {
            turns.borrow_mut().set_turn(*id, i as u32 + 1000);
        }
        turns.borrow_mut().set_turn_mode(if self.mode == 0 {
            TurnMode::SequentialTurns
        } else {
            TurnMode::SimultaneousTurns
        });
    }
}

#[test]
fn packed_team_overview_matches_linux_for_both_turn_modes() {
    #[derive(Deserialize)]
    struct Row {
        #[serde(flatten)]
        roster: Roster,
        packed: u32,
    }
    for (i, line) in include_str!("../fixtures/draw_util_truth.jsonl")
        .lines()
        .enumerate()
    {
        let row: Row = serde_json::from_str(line).unwrap();
        let client = row.roster.client();
        let strong = Rc::strong_count(&client.local_player_mgr);
        let core = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        row.roster.populate(&core.modules.borrow());
        let overview = GraphwarDrawUtil::get_team_overview(Some(&core));
        assert_eq!(overview.packed(), row.packed, "{} #{i}", row.roster.case);
        assert_eq!(client.team_overview(), overview);
        assert_eq!(Rc::strong_count(&client.local_player_mgr), strong);
    }
}

fn corners(r: PixelRect) -> [i32; 4] {
    [r.min_x, r.min_y, r.max_x, r.max_y]
}

#[test]
fn partial_update_matches_native_rects_and_panic_gate() {
    #[derive(Deserialize)]
    struct Sample {
        tag: u64,
        bits: [u64; 3],
        rect: Option<[i32; 4]>,
        panic: Option<[u32; 2]>,
    }

    for line in include_str!("../fixtures/plane_event_truth.jsonl").lines() {
        let row: Sample = serde_json::from_str(line).unwrap();
        let [x, y, r] = row.bits.map(f64::from_bits);
        // A non-niche first word encodes GameInfo (62), even if its low byte is 40.
        let tag = u32::try_from(row.tag).unwrap_or(62);
        let actual = std::panic::catch_unwind(|| {
            let mut rects = vec![];
            let rect = model::obstacle_partial_update_event(&mut rects, tag, x, y, r);
            assert_eq!(rects, [rect]);
            corners(rect)
        });
        match (row.rect, row.panic) {
            (Some(rect), None) => assert_eq!(actual.unwrap(), rect, "{line}"),
            (None, Some([174, 18])) => {
                let err = actual.unwrap_err();
                assert_eq!(
                    err.downcast_ref::<&str>(),
                    Some(&"explicit panic"),
                    "{line}"
                );
            }
            _ => panic!("unexpected original result: {line}"),
        }
    }
}

#[test]
fn obstacle_callbacks_match_native_order_and_per_frame_uploads() {
    #[derive(Deserialize)]
    struct Frame {
        edits: Vec<Vec<serde_json::Value>>,
        tags: Vec<u16>,
        before: Vec<[i32; 4]>,
        redraw: usize,
        lookups: usize,
        draws: Vec<(String, [i32; 4], u8)>,
    }
    #[derive(Deserialize)]
    struct Row {
        #[serde(flatten)]
        roster: Roster,
        bound: bool,
        client: bool,
        ready: Vec<[i32; 4]>,
        hooks: Vec<serde_json::Value>,
        frames: Vec<Frame>,
    }

    for line in include_str!("../fixtures/plane_frame_truth.jsonl").lines() {
        let row: Row = serde_json::from_str(line).unwrap();
        let mut c = row.roster.client();
        let manager = c.module::<GraphwarObstacleManager>();
        assert_eq!(c.take_plane_events(), [GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {})]);
        let mut plane = PlaneIntent::new();
        let ((signal, method), events) = plane.ready_plan();
        assert_eq!(row.hooks[0], method);
        assert_eq!(row.hooks[1], signal);
        assert_eq!(events, gp::PLANE_READY_EVENTS);
        let names: Vec<_> = row.hooks[2..]
            .iter()
            .map(|v| v[0].as_str().unwrap())
            .collect();
        assert_eq!(events, names);
        let rects = &mut plane.partial_updates;
        gp::reset_partial_updates(rects);
        assert_eq!(
            rects.iter().copied().map(corners).collect::<Vec<_>>(),
            row.ready
        );
        for (index, frame) in row.frames.iter().enumerate() {
            let case = format!("{} frame {index}", row.roster.case);
            for edit in &frame.edits {
                let m = manager.borrow();
                let num = |i: usize| edit[i].as_f64().unwrap();
                match edit[0].as_str().unwrap() {
                    "add" => m.add_obstacle([num(1), num(2)], num(3)),
                    "destroy" => m.destroy_obstacle([num(1), num(2)], num(3)),
                    "clear" => m.clear_obstacles(),
                    "resize" => gp::reset_partial_updates(rects),
                    other => panic!("{other}"),
                }
            }
            c.drain_client_events();
            let received = c.take_plane_events();
            let tags: Vec<_> = received.iter().map(GraphwarEvent::wire_tag).collect();
            assert_eq!(tags, frame.tags, "{case}");
            for event in &received {
                if matches!(event, GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {})) {
                    gp::reset_partial_updates(rects);
                } else {
                    rects.push(gp::queued_obstacle_rect(event));
                }
            }
            assert_eq!(
                rects.iter().copied().map(corners).collect::<Vec<_>>(),
                frame.before,
                "{case}"
            );
            let capacity = rects.capacity();
            let queued: Vec<_> = rects.iter().map(std::ptr::from_ref).collect();
            let mut draws = vec![];
            let mut reads = 0;
            let uploads = model::flush_obstacle_updates(
                rects,
                || {
                    row.client.then(|| {
                        reads += 1;
                        ((), c.mirror_x())
                    })
                },
                |_, rect, flip| {
                    assert_eq!(std::ptr::from_ref(rect), queued[draws.len()], "{case}");
                    draws.push((corners(*rect), u8::from(flip)));
                },
            );
            assert_eq!(frame.redraw, 1);
            assert_eq!(reads * 4, frame.lookups, "{case}");
            assert_eq!(uploads, frame.draws.len(), "{case}");
            let site = gw2_rebuild::_scaffold::re_meta::graphwar_plane::OBSTACLE_UPDATE_CALL_SITES[usize::from(!row.bound)];
            for ((r, f), (caller, expected_rect, expected_flip)) in draws.iter().zip(&frame.draws) {
                assert_eq!(caller, &format!("{site:#x}"));
                assert_eq!((r, f), (expected_rect, expected_flip), "{case}");
            }
            assert_eq!(draws.len(), frame.draws.len(), "{case}");
            assert!(rects.is_empty());
            assert_eq!(rects.capacity(), capacity);
        }
    }
}

#[test]
fn obstacle_la8_builder_and_clipped_alpha_writes_match_native() {
    use std::ops::{Index, IndexMut};

    struct Pixels {
        bytes: Vec<u8>,
        indices: Vec<usize>,
    }

    impl Index<usize> for Pixels {
        type Output = u8;

        fn index(&self, _: usize) -> &u8 {
            panic!("unexpected packed array read")
        }
    }

    impl IndexMut<usize> for Pixels {
        fn index_mut(&mut self, index: usize) -> &mut u8 {
            self.indices.push(index);
            &mut self.bytes[index]
        }
    }

    #[derive(Deserialize)]
    struct Row {
        case: String,
        rect: [i32; 4],
        dims: [f32; 2],
        flip: bool,
        sprite: bool,
        transform: Vec<[u32; 2]>,
        initial: Option<String>,
        writes: Option<Vec<(usize, u8)>>,
    }
    let mask: Vec<_> = (0..600_000).map(|i| i as u8).collect();
    for line in include_str!("../fixtures/obstacle_drawer_truth.jsonl").lines() {
        let row: Row = serde_json::from_str(line).unwrap();
        if let Some(initial) = row.initial {
            let mut pixels = Vec::new();
            fill_pixels(&mask[..256], &mut pixels);
            let hex: String = pixels.iter().map(|b| format!("{b:02x}")).collect();
            assert_eq!(hex, initial);
            continue;
        }
        let [min_x, min_y, max_x, max_y] = row.rect;
        let rect = PixelRect {
            min_x,
            min_y,
            max_x,
            max_y,
        };
        let writes = row.writes.unwrap();
        let mut pixels = Pixels {
            bytes: vec![0x96; 2 * mask.len()],
            indices: Vec::new(),
        };
        let mut expected = pixels.bytes.clone();
        for &(index, byte) in &writes {
            expected[index] = byte;
        }
        od::update_alpha(&mask, &mut pixels, &rect);
        assert_eq!(pixels.indices.len(), writes.len(), "{}", row.case);
        assert!(pixels.indices.iter().copied().eq(writes.iter().map(|w| w.0)), "{}", row.case);
        assert!(pixels.bytes == expected, "{} changed unexpected pixels", row.case);
        if row.sprite {
            let ((x, y), (sx, sy)) = od::sprite_transform(row.dims.into(), row.dims[0], row.flip);
            assert_eq!(
                row.transform,
                [[x.to_bits(), y.to_bits()], [sx.to_bits(), sy.to_bits()]],
                "{}",
                row.case
            );
        } else {
            assert!(row.transform.is_empty());
        }
    }
}
