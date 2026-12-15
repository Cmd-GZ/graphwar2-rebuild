//! The original 0x47f700/0x47f400 stream including a refill across a u64.
//! Only the deterministic adapter substitutes for the thread-local OS source.
use gw2_rebuild::_scaffold::rng::ChaCha12;
use rand::{rngs::adapter::ReseedingRng, rngs::mock::StepRng, RngCore, SeedableRng};
use rand_chacha::ChaCha12Core;

#[derive(serde::Deserialize)]
struct Case {
    crossing: bool,
    seeds: [String; 2],
    samples: Vec<(usize, u32, String, usize, usize, usize)>,
    fnv64: String,
}

#[test]
fn linux_refills_between_words_and_reseeds_after_64_kib() {
    for line in include_str!("../fixtures/random_stream_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let [first, second] = case.seeds.map(|s| {
            std::array::from_fn::<u8, 32, _>(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap())
        });
        let mut entropy = StepRng::new(0xa7a6a5a4a3a2a1a0, 0x0808080808080808);
        let mut check = [0; 32];
        entropy.clone().fill_bytes(&mut check);
        assert_eq!(check, second);
        let mut stream = ReseedingRng::new(ChaCha12Core::from_seed(first), 65536, &mut entropy);
        let mut fixed = ChaCha12::from_seed(&first);
        let mut samples = case.samples.iter().peekable();
        let mut digest = 0xcbf29ce484222325_u64;
        let mut words = 0;
        let tail = if case.crossing { [32, 64, 32, 64] } else { [64, 64, 32, 64] };
        for width in std::iter::repeat_n(64_u32, 8191).chain(tail) {
            let actual = if width == 32 { u64::from(stream.next_u32()) } else { stream.next_u64() };
            if words < 16384 {
                let pinned = if width == 32 { u64::from(fixed.next_u32()) } else { fixed.next_u64() };
                if words == 16383 && width == 64 {
                    // The pinned stream stays on the same key. Only the low word is shared.
                    assert_eq!(pinned as u32, actual as u32);
                    assert_ne!(pinned, actual);
                } else {
                    assert_eq!(pinned, actual);
                }
            }
            if samples.peek().is_some_and(|row| row.0 == words) {
                let (_, bits, value, _, _, _) = samples.next().unwrap();
                assert_eq!(width, *bits);
                assert_eq!(actual, u64::from_str_radix(value, 16).unwrap(), "word {words}");
            }
            for byte in actual.to_le_bytes().into_iter().take(width as usize / 8) {
                digest = (digest ^ u64::from(byte)).wrapping_mul(0x100000001b3);
            }
            words += width as usize / 32;
        }
        assert!(samples.next().is_none());
        assert_eq!(format!("{digest:016x}"), case.fnv64);
    }
}
