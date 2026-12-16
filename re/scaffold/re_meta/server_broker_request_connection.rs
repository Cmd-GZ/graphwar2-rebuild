//! Reverse-engineering audit metadata for `server_broker_request_connection`.

pub const MODULE_PATH: &str = "graphwarrust::server_broker_request_connection";
pub const TYPE_NAME: &str = "ServerBrokerRequestConnectionClient";
pub const PROCESS_ARM64: u64 = 0x3ea0cc;
pub const PROCESS_ARM64_SIZE: usize = 688;
pub const PROCESS_X86: u64 = 0x3e5a80;
pub const PROCESS_X86_SIZE: usize = 816;
pub const LOC_CONNECT: (&str, u32, u32) = ("src/server_broker_request_connection.rs", 66, 42);
