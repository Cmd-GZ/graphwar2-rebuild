"""Check SG-03 source placement separately from the original binary oracles."""
import re

from extract_annotations import lex_rust_comments


def check(condition, reason):
    if not condition:
        raise ValueError("SG-03: " + reason)


def clean(text):
    """Return tokens on source lines and keep quoted strings intact for format checks."""
    code, display, *_ = lex_rust_comments(text)
    return code, display


def tokens(lines):
    return re.findall(r'"(?:[^"\\]|\\.)*"|\w+|\S', "\n".join(lines))


def check_method(text, name, expected):
    code, display = clean(text)
    hits = [i for i, line in enumerate(code) if re.search(rf"\bfn\s+{name}\s*\(", line)]
    check(len(hits) == 1, f"missing or duplicate {name}")
    i = hits[0]
    while i and code[i-1].lstrip().startswith("#["):
        i -= 1
    want = tokens([expected])
    got = tokens(display[i:])
    check(got[:len(want)] == want, f"{name}: body or cfg changed")


def verify(root):
    def read(rel):
        return (root / rel).read_text(encoding="utf-8")

    bt = read("src/backtracer.rs")
    check_method(bt, "handle_interrupt", '''
        #[cfg(target_os = "linux")]
        pub(crate) extern "C" fn handle_interrupt(signal: libc::c_int) {
            println!("Signal {signal}");
            let trace = std::backtrace::Backtrace::force_capture();
            println!("Backtrace: {trace}");
        }
    ''')
    node = read("src/graphwar_root_node.rs")
    check_method(node, "ready", '''
        fn ready(&mut self) {
            #[cfg(target_os = "linux")]
            crate::linux_signals::install();
            crate::backtracer::Backtracer::install_panic_log_hook(
    ''')
    check_method(node, "process", '''
        fn process(&mut self, _delta: f64) {
            #[cfg(target_os = "linux")]
            crate::linux_signals::dispatch(crate::backtracer::handle_interrupt);
    ''')
    check_method(read("src/lib.rs"), "on_stage_deinit", '''
        fn on_stage_deinit(stage: godot::init::InitStage) {
            if matches!(stage, godot::init::InitStage::MainLoop | godot::init::InitStage::Scene) {
                #[cfg(target_os = "linux")]
                linux_signals::restore();
    ''')
    mod, shown = clean(read("src/lib.rs"))
    decl = [i for i, s in enumerate(mod) if "mod linux_signals;" in s]
    check(len(decl) == 1 and tokens(shown[decl[0]-2:decl[0]+1]) == tokens(['''
        #[cfg(all(target_os = "linux", any(feature = "gdext-bindings", test)))]
        #[path = "../compat/runtime/linux_signals.rs"]
        pub(crate) mod linux_signals;
    ''']), "signal adapter must be compiled in both Linux builds")
    bridge = read("compat/runtime/linux_signals.rs")
    check_method(bridge, "record", '''
        extern "C" fn record(signal: c_int) {
            let bit = match signal {
                SIGUSR1 => 0, SIGUSR2 => 1, _ => return,
            };
            let _ = PENDING.try_update(Relaxed, Relaxed, |queue| {
                (queue <= usize::MAX >> 1).then_some((queue << 1) | bit)
            });
        }
    ''')

    # These are checks on the local adapter, not on the original signal policy.
    # Bind ownership checks and the final pending reset to their actual methods.
    check_method(bridge, "action", '''
        fn action(signal: c_int) -> Option<sigaction> {
            let mut current = MaybeUninit::uninit();
            unsafe {
                if sigaction(signal, std::ptr::null(), current.as_mut_ptr()) != 0 {
                    return None;
                }
                Some(current.assume_init())
            }
        }
    ''')
    check_method(bridge, "install", '''
        pub(crate) fn install() {
            let handler = record as *const () as libc::sighandler_t;
            let mut saved = SAVED.lock().unwrap();
            for (signal, slot) in SIGNALS.into_iter().zip(saved.iter_mut()) {
                let Some(old) = action(signal) else { continue };
                if old.sa_sigaction != handler {
                    if unsafe { libc::signal(signal, handler) } != libc::SIG_ERR {
                        *slot = Some(old);
                    }
                }
            }
        }
    ''')
    check_method(bridge, "dispatch", '''
        pub(crate) fn dispatch(handler: extern "C" fn(c_int)) {
            if PENDING.load(Relaxed) == 1 {
                return;
            }
            let queue = PENDING.swap(1, Relaxed);
            let len = usize::BITS - queue.leading_zeros() - 1;
            for shift in (0..len).rev() {
                handler(SIGNALS[(queue >> shift) & 1]);
            }
        }
    ''')
    check_method(bridge, "restore", '''
        pub(crate) fn restore() {
            let handler = record as *const () as libc::sighandler_t;
            let mut saved = SAVED.lock().unwrap();
            for (signal, slot) in SIGNALS.into_iter().zip(saved.iter_mut()) {
                let Some(old) = slot.take() else { continue };
                if action(signal).is_some_and(|a| a.sa_sigaction == handler) {
                    unsafe { sigaction(signal, &old, std::ptr::null_mut()) };
                }
            }
            PENDING.store(1, Relaxed);
        }
    ''')
    declarations = tokens(clean(bridge)[1])
    for decl in (
        "const SIGNALS: [c_int; 2] = [SIGUSR1, SIGUSR2];",
        "static SAVED: Mutex<[Option<sigaction>; 2]> = Mutex::new([None, None]);",
        "static PENDING: AtomicUsize = AtomicUsize::new(1);",
    ):
        target = tokens([decl])
        count = sum(declarations[i:i+len(target)] == target for i in range(len(declarations)))
        check(count == 1, f"missing or ambiguous {decl}")
