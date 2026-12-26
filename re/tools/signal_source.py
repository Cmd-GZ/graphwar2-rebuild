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
    check_method(bt, "signal_handler", '''
        #[cfg(target_os = "linux")]
        pub(crate) extern "C" fn signal_handler(signal: libc::c_int) {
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
            crate::linux_signals::dispatch(crate::backtracer::signal_handler);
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
    code = "".join("".join(clean(bridge)[0]).split()).partition("#[cfg(test)]")[0]
    for key in ("constSIGNALS:[c_int;2]=[SIGUSR1,SIGUSR2];",
                "fninstall(){lethandler=recordas*const()aslibc::sighandler_t;",
                "inSIGNALS.into_iter().zip(saved.iter_mut())",
                "libc::signal(signal,handler)", "fnrestore()", "sigaction(signal,&old,",
                "fndispatch(handler:", "PENDING.swap(1,Relaxed)", "handler(SIGNALS["):
        check(key in code, f"adapter missing {key}")
