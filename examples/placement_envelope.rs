//! Offline compatibility test, not a predictor. One setup assignment is used
//! for every shot in a replay. Scores are computed only after prediction.
//! See docs/06-verification.md §65 for the bounded position hypothesis.
use gw2_rebuild::_scaffold::recording::PlacementPredictor;
use gw2_rebuild::_scaffold::replaydiff::{
    compare_batch, default_corpus_dir, split_batches, Batch, Policy, Replay,
};
use std::{io::Write, path::PathBuf};

fn run(replay: &Replay, batches: &[Batch], index: usize) -> Result<Vec<[bool; 2]>, String> {
    let policy = Policy::default();
    let mut predictor =
        PlacementPredictor::with_variant(replay, batches[0].start, policy.clone(), Some(index))?;
    batches
        .iter()
        .filter(|b| !b.shots.is_empty())
        .map(|b| {
            let (prediction, _) = predictor.predict(b, replay.msgs[b.start].tick)?;
            let verdict = compare_batch(&prediction, &replay.msgs[b.start..=b.end], &policy, 0);
            Ok([verdict.content_ok, verdict.order_ok])
        })
        .collect()
}

fn analyze(replay: &Replay, file: &str, jobs: usize) -> Result<Option<serde_json::Value>, String> {
    let batches = split_batches(replay);
    let indices: Vec<_> = batches
        .iter()
        .enumerate()
        .filter_map(|(i, b)| (!b.shots.is_empty()).then_some(i))
        .collect();
    if indices.is_empty() {
        return Ok(None);
    }
    let variants = PlacementPredictor::combinations(replay, batches[0].start)?;
    if variants > 4096 {
        return Err(format!(
            "refusing {variants} combinations (limit 4096); no partial results"
        ));
    }
    let jobs = jobs.min(variants);
    let mut counts = vec![[0usize; 2]; indices.len()];
    let mut joint = [0usize; 2];
    let batches = &batches;
    std::thread::scope(|scope| -> Result<(), String> {
        let workers: Vec<_> = (0..jobs)
            .map(|offset| {
                scope.spawn(move || {
                    (offset..variants)
                        .step_by(jobs)
                        .map(|i| run(replay, batches, i))
                        .collect::<Result<Vec<_>, _>>()
                })
            })
            .collect();
        for worker in workers {
            for scores in worker.join().expect("placement worker panicked")? {
                for field in 0..2 {
                    joint[field] += usize::from(scores.iter().all(|v| v[field]));
                    for (count, score) in counts.iter_mut().zip(&scores) {
                        count[field] += usize::from(score[field]);
                    }
                }
            }
        }
        Ok(())
    })?;
    Ok(Some(serde_json::json!({
        "file":file, "variants":variants, "batch":indices,
        "counts":counts, "joint":joint, "shots":batches.iter().map(|b| b.shots.len()).sum::<usize>()
    })))
}

fn main() -> Result<(), String> {
    let mut dir = default_corpus_dir();
    let mut output: Option<PathBuf> = None;
    let mut jobs = 1usize;
    let mut args = std::env::args().skip(1);
    while let Some(flag) = args.next() {
        let value = args
            .next()
            .ok_or_else(|| format!("missing argument to {flag}"))?;
        match flag.as_str() {
            "--dir" => dir = value.into(),
            "--json" => output = Some(value.into()),
            "--jobs" => jobs = value.parse().map_err(|_| "invalid --jobs")?,
            _ => return Err(format!("unknown option {flag}")),
        }
    }
    if !(1..=64).contains(&jobs) {
        return Err("expected --jobs 1..64".into());
    }
    let mut paths: Vec<_> = std::fs::read_dir(dir)
        .map_err(|e| e.to_string())?
        .map(|e| e.unwrap().path())
        .filter(|p| p.is_file())
        .collect();
    paths.sort();
    let mut sink: Box<dyn Write> = match output {
        Some(path) => Box::new(std::fs::File::create(path).map_err(|e| e.to_string())?),
        None => Box::new(std::io::stdout()),
    };
    for path in paths {
        let file = path.file_name().unwrap().to_string_lossy();
        if matches!(file.as_ref(), "MANIFEST.tsv" | "SHA256SUMS") {
            continue;
        }
        let replay = Replay::load(&path).map_err(|e| format!("{file}: {e}"))?;
        if let Some(row) = analyze(&replay, &file, jobs).map_err(|e| format!("{file}: {e}"))? {
            writeln!(sink, "{row}").map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}
