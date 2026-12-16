//! Reverse-engineering audit metadata for `graphwar_server_broker_handler`.

/// Mangled module path prefix in `.symtab`.
pub const MODULE_PATH: &str = "graphwarrust::graphwar_server_broker_handler";

/// Original struct name.
pub const TYPE_NAME: &str = "GraphwarServerBrokerHandler";

/// Byte offset of `Option<GraphwarServerBrokerHandler>` inside `GraphwarBackend`.
pub const BACKEND_OFFSET: usize = 0x228;

/// Byte stride of a `(SocketAddr, GameInfo)` bucket in the global room table.
pub const BUCKET_STRIDE: usize = 0x68;

/// `TimeProbe` warning threshold in seconds (`0.005`).
pub const TIME_PROBE_THRESHOLD_SECS: f64 = 0.005;

/// `panic::Location` anchor for `GraphwarServerBrokerHandler::stop`.
pub const LOC_STOP: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 90, 52);

/// Representative `panic::Location` anchor for `GraphwarServerBrokerHandler::process`.
pub const LOC_PROCESS: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 98, 105);

/// `panic::Location` anchor for the broker connection worker closure.
pub const LOC_THREAD_BODY: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 60, 55);

/// Function address and size ledger: `(name, arm64_vaddr, arm64_size, x86_vaddr, x86_size)`.
pub const FUNCTIONS: &[(&str, u64, usize, Option<u64>, Option<usize>)] = &[
    ("get_game_info", 0x489b98, 460, Some(0x458030), Some(416)),
    ("new", 0x489d64, 236, Some(0x4585e0), Some(240)),
    ("stop", 0x489e50, 344, Some(0x4586d0), Some(288)),
    ("start", 0x489fa8, 208, Some(0x4587f0), Some(224)),
    ("process", 0x48a078, 2088, Some(0x4588d0), Some(2560)),
    (
        "start::{{closure}}",
        0x48e130,
        1984,
        Some(0x437ce0),
        Some(1344),
    ),
];

/// Look up a row in [`FUNCTIONS`] by short method name.
pub fn function_named(
    name: &str,
) -> Option<&'static (&'static str, u64, usize, Option<u64>, Option<usize>)> {
    FUNCTIONS.iter().find(|f| f.0 == name)
}
