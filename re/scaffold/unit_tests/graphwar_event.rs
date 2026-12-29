    use super::*;
    use crate::_scaffold::re_meta::graphwar_event::*;

    #[test]
    fn tag_words_and_layout_are_the_immediates_from_0x4693c0_and_0x4691a4() {
        // 0x46941c/0x46942c 的常量首字
        assert_eq!(TAG_NEW_CONNECTION_REQUEST, 0x8000_0000_0000_0004);
        assert_eq!(TAG_NEW_CONNECTION_REQUEST & 0xffff_ffff, 4); // = Event::NewConnectionRequest
                                                                 // 0x469244 / 0x469318 的哨兵
        assert_eq!(TAG_INVALID, 0x8000_0000_0000_004a);
        assert_eq!(TAG_INVALID & 0xffff_ffff, 74); // = 变体数 ⇒ 落在 0..=73 之外
        assert_eq!(TAG_BASE, 0x8000_0000_0000_0000);
        // 0x469334..0x469350 逐字拷 0x48 字节
        assert_eq!(EVENT_BYTES, 72);
        assert_eq!(core::mem::size_of::<GraphwarEvent>(), EVENT_BYTES);
        assert_eq!(core::mem::size_of::<GameInfoPayload>(), EVENT_BYTES);
        assert_eq!(
            core::mem::size_of::<Option<GraphwarEvent>>(),
            EVENT_BYTES
        );
        assert_eq!(core::mem::size_of::<SocketAddr>(), 32);
        // 0x469498 mov w0,#0x80
        assert_eq!(SERIALIZE_VEC_CAPACITY, 128);
    }

    #[test]
    fn game_info_uses_the_entire_event() {
        let info = GameInfoPayload::default();
        let event = GraphwarEvent::GameInfo(GameInfoEvent { game_info: info });
        let GraphwarEvent::GameInfo(ref payload) = event else {
            unreachable!()
        };
        assert!(std::ptr::eq(
            std::ptr::from_ref(&event).cast::<u8>(),
            std::ptr::from_ref(&payload.game_info).cast::<u8>(),
        ));
    }

    #[test]
    fn make_new_connection_request_event_fills_the_two_heap_strings_from_immediates() {
        let e = GraphwarEvent::make_new_connection_request_event();
        let GraphwarEvent::NewConnectionRequest(p) = e else {
            panic!("变体必须 NEWConnectionRequest");
        };
        // 0x4693e8 mov w9,#0x2e32 = '2','.'  + 0x4693e4 mov w8,#0x30 = '0'
        assert_eq!(p.major_version, "2.0");
        assert_eq!(p.minor_version, "60");
        // cap/len 是两个串各自分配时的字节数（0x4693d4 alloc(3) / 0x4693fc alloc(2)）
        assert_eq!(p.major_version.len(), 3);
        assert_eq!(p.minor_version.len(), 2);
        assert_eq!(p.major_version.capacity(), 3); // 精确分配，无余量
        assert_eq!(p.minor_version.capacity(), 2);
    }

    #[test]
    fn deserialize_failure_lines_are_1149_for_json_and_1154_for_utf8() {
        // 0x4692f0 → .rodata 0x18cc2c（:1149）；0x469220 → .rodata 0x17c634（:1154）
        assert_eq!(DeserializeFailure::InvalidJson.source_line(), 1149);
        assert_eq!(DeserializeFailure::InvalidUtf8.source_line(), 1154);
        assert!(DeserializeFailure::InvalidJson
            .message()
            .contains("graphwar_event.rs:1149"));
        assert!(DeserializeFailure::InvalidUtf8
            .message()
            .contains("graphwar_event.rs:1154"));
        // 两条臂共用的内层串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22，
        // 正好是 `{}` **之前**那截 "Failed to deserialize "（22 字符），`{}.` 另占 3 字节
        assert_eq!(MSG_DESERIALIZE_INNER, "Failed to deserialize {}.");
        assert_eq!(MSG_DESERIALIZE_INNER.len(), 25);
        assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}.").unwrap().len(), 22);
    }
