//! Read ordinary shots from stdin. Emit a JSON header followed by raw f64 pairs per shot.
//! The caller compares this stream with both original libraries.

use gw2_rebuild::_scaffold::{diffconv::ConvPredictor, sampler, shot_settle, token};
use gw2_rebuild::graphwar_path_calculator::Mode;
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};

fn main() -> io::Result<()> {
    let mut output = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let row: Value = serde_json::from_str(&line?)?;
        let text = row["text"].as_str().unwrap();
        let x = f64::from_bits(row["x"].as_u64().unwrap());
        let y = f64::from_bits(row["y"].as_u64().unwrap());
        let flip = row["flip"].as_bool().unwrap();
        let full = sampler::corrected_text(text, x, y, flip);
        let corrected = shot_settle::corrected_text(text, x, y, flip, Mode::Normal);
        assert_eq!(corrected.emitted, full);
        assert_eq!(corrected.sampled, full);
        let ode = shot_settle::corrected_text(text, x, y, flip, Mode::Ode);
        assert_eq!(ode.emitted, text);
        assert_eq!(ode.sampled, text);
        let mut predictor = ConvPredictor::new(&[], vec![], Mode::Normal);
        let (_, shot) = predictor.fire(1, text, x, y, flip, 0);
        assert_eq!(shot.corrected, full);
        assert_eq!(shot.sampling, full);
        let points = sampler::shot_points(
            &full,
            x,
            y,
            gw2_rebuild::SERVER_STEP,
            flip,
            Mode::Normal,
            false,
        );
        assert_eq!(shot.points.len(), points.len());
        let tokens = token::parse(&full)
            .iter()
            .map(|t| {
                let tag = t.tag() as u64;
                [tag, if tag == 17 { t.value().to_bits() } else { 0 }]
            })
            .collect::<Vec<_>>();
        writeln!(output, "{}", json!([full, tokens, points.len()]))?;
        for ((ax, ay), (bx, by)) in points.into_iter().zip(shot.points) {
            assert_eq!([ax.to_bits(), ay.to_bits()], [bx.to_bits(), by.to_bits()]);
            output.write_all(&ax.to_le_bytes())?;
            output.write_all(&ay.to_le_bytes())?;
        }
    }
    output.flush()
}
