//! Linux 0x4625b0. The hook in tools/normal_oracle.py supplies the exact
//! input stream. Draw order is read from the machine-code return addresses.

use gw2_rebuild::_scaffold::rng::normal;
use serde::Deserialize;

#[derive(Deserialize)]
struct Case {
    path: String,
    words: Vec<u64>,
    bits: u64,
}

#[test]
fn all_buckets_wedges_and_both_tails_match_linux() {
    let mut buckets = [false; 256];
    let mut tails = [false; 2];
    for (i, row) in include_str!("../fixtures/normal_truth.jsonl")
        .lines()
        .enumerate()
    {
        let Case { path, words, bits } = serde_json::from_str(row).unwrap();
        buckets[(words[0] & 255) as usize] = true;
        assert_eq!(path.len(), words.len());
        let mut input = words.iter().copied();
        let actual = normal(&mut || {
            input.next().unwrap_or_else(|| {
                panic!("extra draw in case {i}, ELF path {path}, input {words:x?}")
            })
        });
        assert_eq!(
            input.len(),
            0,
            "unconsumed words in case {i}, ELF path {path}"
        );
        assert_eq!(
            actual.to_bits(),
            bits,
            "case {i}, ELF path {path}, input {words:x?}"
        );
        if path.ends_with("ab") {
            tails[usize::from(actual.is_sign_negative())] = true;
        }
    }
    assert!(buckets.iter().all(|&present| present));
    assert_eq!(tails, [true; 2]);
}

#[test]
fn generated_circles_match_terrain_call_arguments() {
    use gw2_rebuild::graphwar_level_generator::generate;

    #[derive(Deserialize)]
    struct Input {
        case: String,
        minimum: i32,
        words: Vec<u64>,
        draws: Vec<usize>,
        circles: Vec<String>,
    }

    for row in include_str!("../fixtures/scatter_truth.jsonl").lines() {
        let Input { case, minimum, words, draws, circles } = serde_json::from_str(row).unwrap();
        let mut input = words.iter().copied();
        let actual = generate(&mut || input.next().expect("extra draw"), minimum);
        assert_eq!(input.len(), 0, "{case}");
        assert_eq!(actual.len(), circles.len(), "{case}");
        let mut cursor = 0;
        for (i, count) in draws.into_iter().enumerate() {
            // The count and each radius have a separate normal draw. A wedge
            // rejection or a tail consumes more than one word within that draw.
            if i == 0 || i % 3 == 1 {
                let mut stream = words[cursor..cursor + count].iter().copied();
                normal(&mut || stream.next().expect("extra normal draw"));
                assert_eq!(stream.len(), 0, "{case} sample {i}");
            } else {
                assert_eq!(count, 1, "{case} sample {i}");
            }
            cursor += count;
        }
        assert_eq!(cursor, words.len(), "{case}");
        for (i, (circle, bytes)) in actual.iter().zip(circles).enumerate() {
            let bits = [circle.x, circle.y, circle.r]
                .into_iter()
                .map(|d| format!("{:016x}", d.to_bits().swap_bytes()))
                .collect::<String>();
            assert_eq!(bits, bytes, "{case} circle {i}");
        }
    }
}
