//! Raw f32 argument bits at all four Linux EffectDrawer draw calls.
//! No color conversion through a screenshot or rendered image.

use gw2_rebuild::_scaffold::effect_drawer_model::Particle;
use gw2_rebuild::effect_drawer::{board_draw_transform, Color, EffectData, Phase, Primitive, Vec2D};
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
struct Sample {
    case: String,
    packed: u32,
    now: u32,
    start: u32,
    duration: u32,
    inputs: [u64; 6],
    calls: Vec<Value>,
}

fn rgba(c: Color) -> [f32; 4] {
    [c.r, c.g, c.b, c.a]
}

fn args(p: Primitive) -> Value {
    let (name, values) = match p {
        Primitive::SetTransform(t) => (
            "t",
            vec![t.position.0, t.position.1, t.rotation, t.scale.0, t.scale.1],
        ),
        Primitive::Circle {
            center,
            radius,
            color,
            filled,
            width,
            antialiased,
        } => {
            assert!(filled && !antialiased);
            let mut v = vec![center.0, center.1, radius, width];
            v.extend(rgba(color));
            ("c", v)
        }
        Primitive::Line {
            from,
            to,
            color,
            width,
            antialiased,
        } => {
            assert!(!antialiased);
            let mut v = vec![from.0, from.1, to.0, to.1, width];
            v.extend(rgba(color));
            ("l", v)
        }
        Primitive::Polygon { points, colors } => {
            assert_eq!((points.len(), colors.len()), (3, 3));
            let mut v: Vec<_> = points.into_iter().flat_map(|p| [p.0, p.1]).collect();
            v.extend(colors.into_iter().flat_map(rgba));
            ("p", v)
        }
    };
    let mut call = vec![json!(name)];
    call.extend(values.into_iter().map(|x| json!(x.to_bits())));
    Value::Array(call)
}

#[test]
fn linux_transform_circle_line_polygon_all_phases() {
    for (i, line) in include_str!("../fixtures/effect_draw_truth.jsonl")
        .lines()
        .enumerate()
    {
        let row: Sample = serde_json::from_str(line).unwrap();
        let [cx, cy, x, y, vx, vy] = row.inputs.map(f64::from_bits);
        let group = EffectData {
            center: Vec2D::new(cx, cy),
            source_start_tick: 0,
            raw_group_2c: 10,
            raw_group_30: 15,
            particles: (0..7)
                .map(|phase| Particle {
                    pos: Vec2D::new(x, y),
                    vel: Vec2D::new(vx, vy),
                    start_tick: row.start,
                    duration_ticks: row.duration,
                    phase: Phase::from_byte(phase).unwrap(),
                })
                .collect(),
        };
        let transform = board_draw_transform(712.25, 427.75, row.packed);
        let mut actual = vec![args(Primitive::SetTransform(transform))];
        actual.extend(group.primitives(row.now).into_iter().map(args));
        let ctx = format!("{} sample {i}", row.case);
        assert_eq!(actual.len(), row.calls.len(), "{ctx}");
        for (n, (got, expected)) in actual.iter().zip(&row.calls).enumerate() {
            assert_eq!(got, expected, "{ctx} call {n}");
        }
    }
}

#[test]
fn empty_and_disconnected_frames_use_current_client_even_before_cache_refresh() {
    use gw2_rebuild::effect_drawer::runtime::EffectRuntime;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
    let mut rt = EffectRuntime::default();
    let size = (712.25, 427.75);
    let old = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let new = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    rt.process(&mut vec![], Some(&old), || unreachable!());
    let initial = rt.now();
    let modules = new.modules.borrow();
    modules
        .get_module::<GraphwarTickHandler>()
        .unwrap()
        .borrow_mut()
        .set_tick(6);
    modules
        .get_module::<GraphwarLocalPlayerManager>()
        .unwrap()
        .borrow_mut()
        .player_ids
        .push(94);
    modules
        .get_module::<GraphwarTeamManager>()
        .unwrap()
        .borrow_mut()
        .add_to_team(94, GraphwarTeam::Team2);
    drop(modules);
    let mut calls = Vec::new();
    let tick = rt
        .draw_frame(Some(&new), || size, |p| calls.push(p))
        .unwrap();
    let row: Sample = include_str!("../fixtures/effect_draw_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str::<Sample>(s).unwrap())
        .find(|s| s.packed == 0x100)
        .unwrap();
    assert_eq!(tick, row.now);
    assert_eq!(calls.len(), 1);
    assert_eq!(args(calls[0].clone()), row.calls[0]);
    assert_eq!(rt.now(), initial);
    assert!(rt
        .draw_frame(None, || unreachable!(), |_| unreachable!())
        .is_none());
}

#[test]
fn transform_precedes_clock_borrow_and_particles_hold_it_until_return() {
    use gw2_rebuild::effect_drawer::runtime::EffectRuntime;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;

    let mut rt = EffectRuntime::default();
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let clock = client.get_module::<GraphwarTickHandler>();
    clock.borrow_mut().set_tick(5);
    rt.groups.insert(
        42,
        EffectData {
            center: Vec2D::new(0.0, 0.0),
            source_start_tick: 0,
            raw_group_2c: 10,
            raw_group_30: 15,
            particles: [Phase::Polygon, Phase::CircleSmall, Phase::LineA]
                .map(|phase| Particle {
                    pos: Vec2D::new(2.0, 3.0),
                    vel: Vec2D::new(0.5, -0.25),
                    start_tick: 0,
                    duration_ticks: 20,
                    phase,
                })
                .to_vec(),
        },
    );
    let mut actual = vec![];
    let tick = rt.draw_frame(
        Some(&client),
        || (720., 360.),
        |p| {
            if let Primitive::SetTransform(_) = p {
                assert!(actual.is_empty());
                clock.borrow_mut().set_tick(6);
            } else {
                assert!(clock.try_borrow_mut().is_err());
                actual.push(p);
            }
        },
    );
    assert!(clock.try_borrow_mut().is_ok());
    assert_eq!(tick, Some(6));
    assert_eq!(actual.len(), 3);
    assert_eq!(actual, rt.groups[&42].primitives(6));
}
