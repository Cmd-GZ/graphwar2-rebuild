"""Source checks for SG-04. The I/O and startup oracles exercise the original separately."""

from signal_source import clean, tokens


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def sequence(code, text, what):
    wanted = tokens([text])
    hits = [i for i, t in enumerate(code)
            if t == wanted[0] and code[i:i+len(wanted)] == wanted]
    require(len(hits) == 1, what)
    return hits[0]


def verify(root, alter=None):
    def read(module):
        s = (root / "src" / (module + ".rs")).read_text(encoding="utf-8")
        if alter and module == alter[0]:
            before, after = alter[1:]
            require(s.count(before) == 1, "bad source control")
            s = s.replace(before, after)
        return tokens(clean(s)[1])

    node = read("graphwar_root_node")
    bt = read("backtracer")
    worker = read("graphwar_crash_reporter")
    sequence(node, """
        fn ready(&mut self) {
            #[cfg(target_os = "linux")]
            crate::linux_signals::install();
            crate::backtracer::Backtracer::install_panic_log_hook();
            crate::graphwar_crash_reporter::GraphwarCrashReporter::send_pending_report(
                self.crash_report_address,
            );
            let prefix = format!("[{}] src/graphwar_root_node.rs:1302 - ", chrono::Utc::now());
            self.logger.borrow_mut().log(prefix + "Root node ready");
    """, "ready order or address")
    require(node.count("send_pending_report") == 1, "duplicate startup report")
    sequence(bt, """
        #[cfg(feature = "gdext-bindings")]
        pub fn install_panic_log_hook() {
            use godot::classes::{Os, ProjectSettings};
            use godot::obj::Singleton;
            let path = ProjectSettings::singleton().globalize_path(USER_LOG_PATH).to_string();
            let _ = CRASH_LOG_PATH.set(path);
            let _ = OS_NAME.set(Os::singleton().get_name().to_string());
            chain_panic_hook!();
        }
    """, "hook boundary")
    sequence(bt, """
        macro_rules! chain_panic_hook {
            () => {
                let previous = panic::take_hook();
                panic::set_hook(Box::new(move |info| {
    """, "hook capture")
    sequence(bt, "previous(info); }));", "hook forwarding")
    sequence(worker, """
        #[cfg(feature = "gdext-bindings")]
        pub fn send_pending_report(address: Option<std::net::SocketAddr>) {
            match std::env::var("GW2_CRASH_REPORTS").as_deref() {
                Ok("direct") if address.is_some() => (),
                Ok("global") => (),
                _ => return,
            }
            Self::send_pending_report_with(&mut Self, address);
        }
    """, "opt-in or direct-address guard")
    for trait in ("ReportHost", "ReportWorker", "ReportOutput"):
        sequence(worker, f'#[cfg(feature = "gdext-bindings")] impl {trait} for GraphwarCrashReporter {{',
                 f"missing production {trait}")
    for api in (
        "FileAccess::open(path, ModeFlags::READ)",
        "file.get_as_text().to_string()",
        "file.close();",
        "ProjectSettings::singleton().globalize_path(path).to_string()",
        "let handle = std::thread::spawn(move || job(&mut Self)); "
        "crate::bot_workers::WORKERS.retire(handle);",
        "reqwest::blocking::get(url).map_err(|_| DirectoryError::Get)?.text()"
        ".map_err(|_| DirectoryError::Text)",
        "std::net::TcpStream::connect_timeout(&address, timeout)",
    ):
        sequence(worker, api, f"missing production call: {api}")
    calls = [
        "host.open(CRASH_LOG_PATH, FILE_ACCESS_READ)",
        "host.read_as_text(&mut file)", "host.close(&mut file);",
        "if text.trim().is_empty() { return; }",
        "host.globalize_path(CRASH_LOG_PATH)",
        "host.spawn(move |worker| {",
        "address.or_else(|| Self::resolve_default_address(worker))",
        "let timeout = std::time::Duration::from_secs(10);",
        "worker.connect_timeout(address, timeout)",
        "socket.write_all(text.as_bytes())",
        'worker.outcome(SenderOutcome::Sent, &address.to_string(), "");',
        "Self::clear_report(&path, worker);",
    ]
    positions = [sequence(worker, expr, f"missing upload step: {expr}") for expr in calls]
    require(positions == sorted(positions), "upload ordering")
