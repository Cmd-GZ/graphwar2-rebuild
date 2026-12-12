//! Linux 0x4625b0. The hook in tools/normal_oracle.py supplies the exact
//! input stream. Draw order is read from the machine-code return addresses.

use gw2_rebuild::graphwar_level_generator::normal;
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
