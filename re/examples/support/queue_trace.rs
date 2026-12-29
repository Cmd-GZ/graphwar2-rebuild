//! Optional private JSONL for the selected driver, before recorder projection.
use gw2_rebuild::_scaffold::replaydiff::Msg;
use std::fs::{File, OpenOptions};
use std::io::{BufWriter, Write};
use std::path::Path;

pub struct Trace(File);

fn private_output(path: &Path) -> File {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options
        .open(path)
        .expect("trace output requires a new file")
}

pub fn outputs(
    json: Option<&Path>,
    queues: Option<&str>,
    drive: &str,
    policy: &str,
) -> (Box<dyn Write>, Option<Trace>) {
    let Some(path) = queues.map(Path::new) else {
        let sink: Box<dyn Write> = match json {
            Some(p) => Box::new(BufWriter::new(File::create(p).expect("--json 打不开"))),
            None => Box::new(std::io::stdout()),
        };
        return (sink, None);
    };
    // Check both names before opening either. Exclusive creation also covers
    // directory aliases, dangling links and collisions after the preflight.
    assert_ne!(json, Some(path), "queue and JSON paths coincide");
    for output in [Some(path), json].into_iter().flatten() {
        assert!(
            matches!(output.symlink_metadata(), Err(e) if e.kind() == std::io::ErrorKind::NotFound),
            "--queues requires a new file for each output"
        );
    }
    let mut file = private_output(path);
    let sink: Box<dyn Write> = match json {
        Some(p) => Box::new(BufWriter::new(private_output(p))),
        None => Box::new(std::io::stdout()),
    };
    let header = [env!("CARGO_CRATE_NAME"), drive, policy];
    writeln!(file, "{}", serde_json::to_string(&header).unwrap()).unwrap();
    (sink, Some(Trace(file)))
}

impl Trace {
    pub fn record(&mut self, name: &str, batch: usize, tick: i64, messages: &[Msg]) {
        // Preserve wire order, repetition and the exact decimal spelling of each payload.
        let scheduled: Vec<_> = messages
            .iter()
            .filter(|m| matches!(m.kind.as_str(), "LifeQueuedDeath" | "QueueDestroyObstacle"))
            .map(Msg::canonical)
            .collect();
        let row = (name, batch, tick, scheduled);
        writeln!(self.0, "{}", serde_json::to_string(&row).unwrap()).unwrap();
    }
}
