    use super::*;
    use crate::_scaffold::re_meta::server_broker_request_connection::{
        LOC_CONNECT, MODULE_PATH, PROCESS_ARM64_SIZE, PROCESS_X86_SIZE, TYPE_NAME,
    };

    #[test]
    #[cfg(all(target_pointer_width = "64", any(target_os = "linux", windows)))]
    fn connection_offsets_match_original_worker_stores() {
        use std::mem::{offset_of, size_of};
        type Client = ServerBrokerRequestConnectionClient;
        let (time, addr, stream) = if cfg!(windows) { (40, 0, 32) } else { (0, 16, 48) };
        assert_eq!(offset_of!(Client, connected_at), time);
        assert_eq!(offset_of!(Client, peer_addr), addr);
        assert_eq!(offset_of!(Client, stream), stream);
        assert_eq!(size_of::<Client>(), 56);
        assert_eq!(size_of::<Option<Client>>(), 56);
        assert_eq!(size_of::<std::sync::Mutex<Option<Client>>>(), 64);
    }

    #[test]
    fn identity_constants() {
        assert_eq!(
            MODULE_PATH,
            "graphwarrust::server_broker_request_connection"
        );
        assert_eq!(TYPE_NAME, "ServerBrokerRequestConnectionClient");
        assert_eq!(LOC_CONNECT.0, "src/server_broker_request_connection.rs");
        assert_eq!(LOC_CONNECT.1, 66);
        assert_eq!(MSG_NONBLOCKING, "Cannot set non-blocking");
        assert_eq!(MSG_NONBLOCKING.len(), 23);
        // arm64 / x86 的尺寸比在闸内（0.61–1.19）
        let ratio = PROCESS_X86_SIZE as f64 / PROCESS_ARM64_SIZE as f64;
        assert!((0.61..=1.19).contains(&ratio), "ratio={ratio}");
    }
