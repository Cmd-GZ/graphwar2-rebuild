//! The original loader feeds each file into Linux 0x3d6d70.
//! The live replay tests use the same fixture's operation traces.
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_replay_reader::load_game;
use std::path::Path;

#[derive(serde::Deserialize)]
struct Tables {
    replay: String,
    count: usize,
    checkpoints: Vec<u32>,
    clips: Vec<u32>,
    lookups: Vec<(u32, Option<u32>)>,
}

#[test]
fn original_checkpoint_tables_on_every_frozen_replay() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(".reference/replays/gw2-replays-snapshot/replays");
    if !dir.exists() {
        eprintln!("no local replay snapshot");
        return;
    }
    let mut files = 0;
    let mut ordinary = 0;
    let mut clips = 0;
    let mut lookups = 0;
    let mut backend = GraphwarBackend::default();
    assert_eq!(backend.get_next_clip_checkpoint(0), None);
    for line in include_str!("../fixtures/replay_player_truth.jsonl")
        .lines()
        .filter(|l| l.starts_with("{\"replay\""))
    {
        let expected: Tables = serde_json::from_str(line).unwrap();
        let name = expected.replay;
        let events = load_game(&name, &std::fs::read(dir.join(&name)).unwrap());
        assert_eq!(events.len(), expected.count, "{name}");
        let p = GraphwarReplayPlayer::new(events);
        assert_eq!((p.cursor, p.tick), (None, 0), "{name}");
        assert_eq!(p.checkpoints, expected.checkpoints, "{name}");
        assert_eq!(p.clip_checkpoints, expected.clips, "{name}");
        ordinary += p.checkpoints.len();
        clips += p.clip_checkpoints.len();
        backend.replay = Some(p);
        for (tick, value) in expected.lookups {
            assert_eq!(
                backend.get_next_clip_checkpoint(tick),
                value,
                "{name} @ {tick}"
            );
            lookups += 1;
        }
        files += 1;
    }
    assert_eq!(files, 401);
    eprintln!("{files} replays, {ordinary} checkpoints, {clips} clips, {lookups} lookups");
}
