//! Decide which replay tests libtest can schedule. Evidence stays outside the build.
use std::{collections::HashSet, env, fs, path::Path};

// Validate availability only. bit_exact_attrib.py checks the actual digests.
fn require_snapshot(snapshot: &Path) {
    assert!(
        snapshot.is_dir(),
        "required frozen replay snapshot is missing"
    );
    assert!(
        snapshot.join("MANIFEST.tsv").is_file(),
        "missing replay manifest"
    );
    let sums = fs::read_to_string(snapshot.join("SHA256SUMS")).expect("missing replay checksums");
    let mut seen = HashSet::new();
    for line in sums.lines() {
        let (_, file) = line.split_once("  ").expect("invalid replay checksum row");
        assert!(!file.is_empty() && file.bytes().all(|b| b.is_ascii_digit()));
        assert!(seen.insert(file), "duplicate frozen replay");
        assert!(
            snapshot.join(file).is_file(),
            "incomplete frozen replay snapshot"
        );
    }
    assert_eq!(seen.len(), 401, "unexpected frozen replay count");
}

fn main() {
    let snapshot = Path::new("../.reference/replays/gw2-replays-snapshot/replays");
    for name in [
        "gw2_snapshot",
        "gw2_corpus",
        "gw2_meta_corpus",
        "gw2_full_parity",
    ] {
        println!("cargo:rustc-check-cfg=cfg({name})");
    }
    for name in [
        "GW2_REPLAY_DIR",
        "GW2_REPLAYS_DIR",
        "GW2_PARITY_FULL",
        "GW2_REQUIRE_REPLAY_SNAPSHOT",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed={}", snapshot.display());
    let present = snapshot.is_dir();
    if env::var("GW2_REQUIRE_REPLAY_SNAPSHOT").as_deref() == Ok("1") {
        require_snapshot(snapshot);
    }
    if present {
        println!("cargo:rustc-cfg=gw2_snapshot");
    }
    // An explicit but incorrect path must fail the selected test.
    let corpus = present || env::var_os("GW2_REPLAY_DIR").is_some();
    if corpus {
        println!("cargo:rustc-cfg=gw2_corpus");
    }
    // Older metadata checks accepted the plural form. Keep that choice local.
    if corpus || env::var_os("GW2_REPLAYS_DIR").is_some() {
        println!("cargo:rustc-cfg=gw2_meta_corpus");
    }
    if env::var("GW2_PARITY_FULL").as_deref() == Ok("1") {
        println!("cargo:rustc-cfg=gw2_full_parity");
    }
}
