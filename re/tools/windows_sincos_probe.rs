//! Compare the pinned Windows x64 sincos with Rust's f64::sin_cos on one thread.
//! Build with CARGO_MANIFEST_DIR=. and rustc --edition 2021 --cfg test
//! --target x86_64-pc-windows-gnu -C opt-level=3 -C codegen-units=1.
//! Run from the directory containing .reference/windows. The --inputs mode
//! also works on non-Windows hosts and never loads the DLL.

use std::f64::consts::{PI, TAU};
use std::process::ExitCode;

#[cfg(all(windows, target_arch = "x86_64", not(test)))]
compile_error!("Pass --cfg test to enable the shared x87 precision guard.");
#[cfg(all(windows, target_arch = "x86_64"))]
#[path = "../tests/support/windows_x87.rs"]
mod fp;
#[cfg(all(windows, target_arch = "x86_64"))]
#[path = "../tests/support/windows_image.rs"]
mod windows_image;

fn samples() -> Vec<(&'static str, Vec<u64>)> {
    let placement = (0..32)
        .step_by(2)
        .map(|i| (i as f64 * PI * 0.0625).to_bits())
        .collect();
    // The 240 explosion angles use the same three streams as sincos_oracle.py.
    let explosion = |words: Vec<u64>| {
        assert_eq!(words.len(), 160);
        words
            .iter()
            .step_by(2)
            .map(|w| {
                let u = (w >> 11) as f64 / ((1u64 << 53) as f64);
                ((u + u) * PI).to_bits()
            })
            .collect()
    };
    let stream = |mut w: u64| {
        (0..160)
            .map(move |_| {
                w ^= w << 13;
                w ^= w >> 7;
                w ^= w << 17;
                w
            })
            .collect()
    };
    let mut capture: Vec<_> = include_str!("../fixtures/levelgen_draws.txt")
        .lines()
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
        .map(|line| u64::from_str_radix(line, 16).unwrap())
        .collect();
    assert_eq!(capture.len(), 120);
    capture.extend(
        [
            1 << 63,
            u64::MAX,
            0,
            0,
            u64::MAX,
            u64::MAX,
            1 << 62,
            1 << 63,
        ]
        .repeat(5),
    );
    let mut edge = vec![0, 1 << 63, 1, f64::MIN_POSITIVE.to_bits()];
    for x in [PI / 2.0, PI, 1.5 * PI, TAU] {
        edge.extend([x.to_bits() - 1, x.to_bits()]);
        if x != TAU {
            edge.push(x.to_bits() + 1);
        }
    }
    let grid = (1..=4096)
        .map(|i| ((i as f64 / 4097.0) * TAU).to_bits())
        .collect();
    let outside = vec![(1 << 63) | 1, (-PI).to_bits(), TAU.to_bits() + 1];
    let c2 = 0x43e0000000000000u64; // 2^63, x87's reduction threshold
    let large = [c2 - 1, c2, c2 + 1, f64::MAX.to_bits()]
        .into_iter()
        .flat_map(|x| [x, x ^ (1 << 63)])
        .collect();
    let special = [
        0x7ff0000000000000u64,
        0x7ff8123456789abc,
        0x7ff0123456789abc,
    ]
    .into_iter()
    .flat_map(|x| [x, x ^ (1 << 63)])
    .collect();
    vec![
        ("place", placement),
        ("outer", explosion(stream(0x243f6a8885a308d3))),
        ("mean", explosion(stream(0x9e3779b97f4a7c15))),
        ("capture", explosion(capture)),
        ("edge", edge),
        ("grid", grid),
        ("outside", outside),
        ("large", large),
        ("special", special),
    ]
}

fn main() -> ExitCode {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let groups = samples();
    let inputs: Vec<_> = groups.iter().flat_map(|(_, xs)| xs).collect();
    assert_eq!(inputs.len(), 4384);
    assert_eq!(
        inputs
            .iter()
            .collect::<std::collections::BTreeSet<_>>()
            .len(),
        4360
    );
    match args.as_slice() {
        [arg] if arg == "--inputs" => {
            for (name, xs) in groups {
                for x in xs {
                    println!("{name} {x:016x}");
                }
            }
            ExitCode::SUCCESS
        }
        [arg] if arg == "--help" || arg == "-h" => {
            println!("Usage: windows_sincos_probe [--rows | --inputs]");
            println!("Default: group counts and first 12 mismatches. --rows: all comparisons.");
            println!("--inputs: list one set of raw input bits without loading Windows code.");
            ExitCode::SUCCESS
        }
        [] => compare(&groups, false),
        [arg] if arg == "--rows" => compare(&groups, true),
        _ => {
            eprintln!("Usage: windows_sincos_probe [--rows | --inputs]");
            ExitCode::from(2)
        }
    }
}

#[cfg(not(all(windows, target_arch = "x86_64")))]
fn compare(_: &[(&str, Vec<u64>)], _: bool) -> ExitCode {
    eprintln!("The comparison requires Windows x64. Use --inputs for offline checks.");
    ExitCode::from(2)
}

#[cfg(all(windows, target_arch = "x86_64"))]
use native::compare;

#[cfg(all(windows, target_arch = "x86_64"))]
mod native {
    use super::{fp, windows_image, ExitCode};
    use std::hint::black_box;

    type Kernel = unsafe extern "C" fn(f64, *mut f64, *mut f64);
    const ENTRY: usize = 0x13753d0;

    #[no_mangle]
    #[inline(never)]
    unsafe extern "C" fn candidate_plain(x: f64, s: *mut f64, c: *mut f64) {
        // SAFETY: run() supplies distinct, writable f64 outputs.
        unsafe {
            (*s, *c) = x.sin_cos();
        }
    }

    fn original() -> Kernel {
        // Checks the exact 2.0.60 SHA-256 before loading any original code.
        let image = windows_image::image();

        // SAFETY: each pinned RVA is in the checked .text. Confirm loaded CALL rel32
        // targets (place_entity plus all five EffectData branches) before dispatch.
        unsafe {
            for site in [0xd67e1, 0xc75b1, 0xc774a, 0xc793e, 0xc7ade, 0xc7c31] {
                let p = image.add(site);
                assert_eq!(*p, 0xe8, "expected call at {site:x}");
                let delta = p.add(1).cast::<i32>().read_unaligned();
                assert_eq!(site as i64 + 5 + delta as i64, ENTRY as i64);
            }
            // XMM0 holds the argument. FSTP [RDX] and [R8] write sine then cosine.
            std::mem::transmute::<*const u8, Kernel>(image.add(ENTRY))
        }
    }

    fn state() -> (u16, u16, u32) {
        let (mut sw, mut mxcsr) = (0u16, 0u32);
        // Sticky exception flags may vary. Only check TOP and MXCSR controls.
        // SAFETY: the destinations are live u16 and u32 locals.
        unsafe {
            core::arch::asm!("fnstsw word ptr [{}]", "stmxcsr dword ptr [{}]",
            in(reg) &mut sw, in(reg) &mut mxcsr, options(nostack, preserves_flags));
        }
        (fp::x87_control_word(), (sw >> 11) & 7, mxcsr & !63)
    }

    fn run(label: &str, kernel: Kernel, raw: u64, expected_state: (u16, u16, u32)) -> [u64; 2] {
        let (mut s, mut c) = (0.0, 0.0);
        // SAFETY: a pinned original or a local adapter, with live, distinct outputs.
        unsafe { black_box(kernel)(f64::from_bits(black_box(raw)), &mut s, &mut c) }
        assert_eq!(
            state(),
            expected_state,
            "{label}: control or TOP changed at {raw:016x}"
        );
        [s.to_bits(), c.to_bits()]
    }

    pub(super) fn compare(groups: &[(&str, Vec<u64>)], verbose: bool) -> ExitCode {
        let original = original();
        let before = state();
        println!("x64 graphwarrust-2.0.60.dll sha256=ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8 sites=6 entry={ENTRY:#x} initial_cw={:04x} top={} mxcsr_controls={:08x}",
        before.0, before.1, before.2);
        let mut errors = 0usize;
        for cw in [0x027f, 0x037f] {
            let restore = fp::Precision::select(cw);
            let expected = (cw, before.1, before.2);
            assert_eq!(state(), expected);
            for (name, inputs) in groups {
                let mut diff = 0usize;
                for (index, &x) in inputs.iter().enumerate() {
                    let o = run("original", original, x, expected);
                    let b = run("plain", candidate_plain, x, expected);
                    if x << 1 == 0 {
                        assert_eq!(o, [x, 1.0f64.to_bits()], "signed-zero ABI control");
                    }
                    if verbose || (o != b && errors < 12) {
                        println!("ROW cw={cw:04x} {name}[{index}] x={x:016x} original={o:016x?} plain={b:016x?}");
                    }
                    diff += usize::from(o != b);
                    errors += usize::from(o != b);
                }
                println!(
                    "cw={cw:04x} group={name} pairs={} orig_plain={diff}",
                    inputs.len()
                );
            }
            drop(restore);
            assert_eq!(state(), before);
        }
        println!("restored_cw={:04x} differing_rows={errors}", before.0);
        ExitCode::from(u8::from(errors != 0))
    }
}
