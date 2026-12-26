//! Standalone scalar CRT comparison. Build with windows_math_link.py.
//! Run in a trusted directory containing .reference/windows/graphwarrust-2.0.60.dll
//! and its private dependencies alongside that DLL. No extension initialization.
#[cfg(windows)]
#[path = "../tests/support/windows_image.rs"]
mod windows_image;
#[cfg(windows)]
#[path = "../tests/support/windows_x87.rs"]
mod windows_x87;

const DATA: &str = include_str!("../fixtures/windows_math_truth.tsv");
type Op = (&'static str, usize, usize, fn(f64, f64) -> f64);

// Keep each ordinary f64 call visible for the builder's COFF and IAT checks.
macro_rules! unary {
    ($wrapper:ident, $method:ident, $rva:expr, $n:expr) => {{
        #[inline(never)]
        #[no_mangle]
        pub extern "C" fn $wrapper(x: f64) -> f64 {
            x.$method()
        }
        (stringify!($method), $rva, $n, |x, _| $wrapper(x))
    }};
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn probe_pow(x: f64, y: f64) -> f64 {
    x.powf(y)
}

const OPS: [Op; 7] = [
    unary!(probe_sin, sin, 0x1375fb0, 2901),
    unary!(probe_cos, cos, 0x13752a0, 2901),
    unary!(probe_tan, tan, 0x1374bd0, 2901),
    unary!(probe_exp, exp, 0x1375480, 5461),
    unary!(probe_ln, ln, 0x1375890, 4949),
    unary!(probe_log10, log10, 0x1374b78, 4949),
    ("pow", 0x1375a50, 6044, |x, y| probe_pow(x, y)),
];

fn parse(op: &str, row: &str) -> (f64, f64, u64) {
    fn bits(s: &str) -> u64 {
        assert_eq!(s.len(), 16);
        u64::from_str_radix(s, 16).unwrap()
    }
    let mut fields = row.split('\t');
    assert_eq!(fields.next(), Some(op));
    let x = f64::from_bits(bits(fields.next().unwrap()));
    let archived = bits(fields.next().unwrap());
    let y = fields.next().unwrap();
    assert_eq!(fields.next(), None);
    assert_eq!(op == "pow", y != "-");
    (
        x,
        if y == "-" {
            0.0
        } else {
            f64::from_bits(bits(y))
        },
        archived,
    )
}

#[derive(Default)]
struct Counts {
    n: usize,
    differences: usize,
    finite: usize,
    drift: usize,
}

impl Counts {
    fn add(&mut self, original: u64, actual: u64, archived: u64) {
        self.n += 1;
        self.differences += usize::from(original != actual);
        self.finite += usize::from(
            original != actual
                && f64::from_bits(original).is_finite()
                && f64::from_bits(actual).is_finite(),
        );
        self.drift += usize::from(original != archived);
    }

    #[cfg(windows)]
    fn report(&self, cw: u16, op: &str) {
        println!("SUMMARY variant={VARIANT} cw={cw:04x} op={op} n={} candidate_diff={} both_finite_diff={} original_vs_archive={}",
            self.n, self.differences, self.finite, self.drift);
    }
}

#[cfg(windows)]
const VARIANT: &str = env!("PROBE_VARIANT");

// C-12. The input is in [1,2). Compare the 80-bit result before the
// final store with the two adjacent binary64 values around the midpoint.
#[cfg(any(windows, test))]
fn round_log(significand: u64, archived: u64) -> (i128, u64) {
    // Here the exponent is -4. The low 11 bits are lost on conversion.
    let halfway = (archived << 11) | 0x8000_0000_0000_0400;
    let delta = i128::from(significand) - i128::from(halfway);
    let retained = significand >> 11;
    let low = significand & 2047;
    let up = low > 1024 || (low == 1024 && retained & 1 != 0);
    let rounded = (0x3fa_u64 << 52) + retained + u64::from(up);
    (delta, rounded)
}

#[test]
fn midpoint() {
    let archive = 0x3fbb_3115_8e24_bad3;
    let mid = 0xd988_ac71_25d6_9c00;
    assert_eq!(round_log(mid - 1, archive), (-1, archive));
    assert_eq!(round_log(mid, archive), (0, archive + 1));
    assert_eq!(round_log(mid + 1, archive), (1, archive + 1));
    assert_eq!(round_log(mid + 2048, archive), (2048, archive + 1));
}

#[cfg(windows)]
fn log_intermediate(base: *const u8, cw: u16, original: u64, archived: u64) {
    #[repr(C, align(16))]
    struct Extended(u64, u16, [u8; 6]);

    let input = Extended(0x8e581ca98102c800, 0x3fff, [0; 6]);
    let mut out = Extended(0, 0, [0; 6]);
    // SAFETY: the pinned Win64 __logl_internal takes an output pointer in
    // RCX and an extended input pointer in RDX. Both buffers are live.
    let result = unsafe {
        type Kernel = unsafe extern "C" fn(*mut Extended, *const Extended) -> *mut Extended;
        let kernel: Kernel = std::mem::transmute(base.add(0x1378a80));
        kernel(&mut out, &input)
    };
    assert_eq!(result, std::ptr::addr_of_mut!(out));
    assert_eq!(windows_x87::x87_control_word(), cw);
    assert_eq!(out.1, 0x3ffb);
    assert_eq!(out.0 >> 63, 1);
    assert_eq!(archived, 0x3fbb31158e24bad3);
    let (delta, rounded) = round_log(out.0, archived);
    assert_eq!(original, rounded);
    println!("LOG80 cw={cw:04x} ext={:04x}{:016x} delta={delta} f64={original:016x} archive={archived:016x}", out.1, out.0);
}

#[cfg(windows)]
fn compare(base: *const u8, cw: u16, all: bool) -> usize {
    use windows_x87::{x87_control_word, x87_select};
    assert_eq!(x87_select(cw), cw);
    let mut lines = DATA.lines().enumerate().skip(5);
    let mut total = Counts::default();
    for (op, rva, n, candidate) in OPS {
        let mut counts = Counts::default();
        for _ in 0..n {
            let (index, row) = lines.next().unwrap();
            let line = index + 1;
            let (x, y, archive) = parse(op, row);
            // SAFETY: windows_image verified the image hash. These fixed COFF
            // entries take one f64 (two for pow) and return one f64 on Win64.
            let original = unsafe {
                let addr = base.add(rva);
                if op == "pow" {
                    std::mem::transmute::<_, unsafe extern "C" fn(f64, f64) -> f64>(addr)(x, y)
                } else {
                    std::mem::transmute::<_, unsafe extern "C" fn(f64) -> f64>(addr)(x)
                }
            }
            .to_bits();
            assert_eq!(x87_control_word(), cw, "original {op} line={line}");
            if line == 17729 {
                assert_eq!((op, x.to_bits()), ("ln", 0x3ff1cb0395302059));
                log_intermediate(base, cw, original, archive);
            }
            let actual = candidate(x, y).to_bits();
            assert_eq!(x87_control_word(), cw, "candidate {op} line={line}");
            counts.add(original, actual, archive);
            total.add(original, actual, archive);
            if (original != actual && (all || counts.differences <= 3))
                || (original != archive && (all || counts.drift == 1))
            {
                let y = row.rsplit_once('\t').unwrap().1;
                println!("DETAIL variant={VARIANT} cw={cw:04x} op={op} line={line} x={:016x} y={y} original={original:016x} candidate={actual:016x} archive={archive:016x}", x.to_bits());
            }
        }
        counts.report(cw, op);
    }
    assert!(lines.next().is_none());
    assert_eq!(total.n, 30106);
    total.report(cw, "ALL");
    total.differences
}

fn passes(variant: &str, diffs: [usize; 2]) -> bool {
    match variant {
        "ucrt" => diffs.iter().all(|&d| d > 0),
        "os_ex" | "slice" => diffs == [0, 0],
        _ => panic!("unknown variant {variant}"),
    }
}

#[cfg(windows)]
fn main() -> std::process::ExitCode {
    use windows_x87::{x87_control_word, x87_select};
    let mut args = std::env::args_os().skip(1);
    let all = match (args.next(), args.next()) {
        (None, None) => false,
        (Some(s), None) if s == "--all-diffs" => true,
        _ => {
            eprintln!("Usage: probe_{VARIANT}.exe [--all-diffs]");
            return 2.into();
        }
    };
    let initial = x87_control_word();
    if !matches!(initial, 0x027f | 0x037f) {
        eprintln!("Unsupported x87 control word {initial:04x}");
        return 2.into();
    }
    let result = std::panic::catch_unwind(|| {
        let base = windows_image::image();
        let digest = DATA.lines().next().unwrap().split_once('=').unwrap().1;
        println!(
            "IMAGE variant={VARIANT} original_sha256={digest} fixture_sha256={}",
            env!("FIXTURE_SHA256")
        );
        println!(
            "CONTROL variant={VARIANT} incoming={initial:04x} after_load={:04x}",
            x87_control_word()
        );
        [0x027f, 0x037f].map(|cw| compare(base, cw, all))
    });
    let restored = x87_select(initial);
    if restored != initial || result.is_err() {
        eprintln!("ERROR variant={VARIANT} incoming={initial:04x} restored={restored:04x}");
        return 2.into();
    }
    let diffs = result.unwrap();
    let pass = passes(VARIANT, diffs);
    println!(
        "DONE variant={VARIANT} restored={restored:04x} candidate_diff={} pass={pass}",
        diffs.iter().sum::<usize>()
    );
    u8::from(!pass).into()
}

#[test]
fn inputs_and_entrypoints() {
    let mut rows = DATA.lines();
    let entries = OPS.map(|(op, rva, _, _)| format!("{op} RVA={rva:#x}"));
    assert_eq!(
        rows.nth(1).unwrap(),
        format!("# Direct COFF entrypoints: {}", entries.join("; "))
    );
    let mut rows = rows.skip(3);
    for (op, _, n, candidate) in OPS {
        for _ in 0..n {
            let (x, y, _) = parse(op, rows.next().unwrap());
            std::hint::black_box(candidate(x, y));
        }
    }
    assert!(rows.next().is_none());
}

#[test]
fn raw_bit_differences_and_controls() {
    let mut c = Counts::default();
    c.add(0, 1 << 63, 0);
    c.add(0x7ff8000000000001, 0x7ff8000000000002, 0x7ff8000000000001);
    c.add(0, 0, 1);
    assert_eq!((c.n, c.differences, c.finite, c.drift), (3, 2, 1, 1));
    assert!(passes("ucrt", [1, 1]));
    assert!(!passes("ucrt", [0, 1]));
    assert!(!passes("ucrt", [1, 0]));
    for v in ["os_ex", "slice"] {
        assert!(passes(v, [0, 0]));
        assert!(!passes(v, [0, 1]));
        assert!(!passes(v, [1, 0]));
    }
}
