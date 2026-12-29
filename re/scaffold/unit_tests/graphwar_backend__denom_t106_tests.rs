    //! T106：**527 分母之外**的 5 条 `graphwar_backend` 源码函数。
    //!
    //! **期望值来源**：全部来自 Android 2.0.60 **arm64** 反汇编的具体指令
    //! （`llvm-objdump -d --start-address=<vaddr> --stop-address=<vaddr+size>
    //! `.reference/steam/android-2.0.60/libgraphwarrust.so``），**不来自**我方实现的输出
    //! （AGENTS.md §0.5）。x86 侧这些函数没有 `panic::Location` 锚 ⇒ 档位只能到 **观测**。
    use super::*;
    use crate::_scaffold::re_meta::graphwar_backend::{
        BackendField, LAN_FD_CLOSED, LAN_SLOT_EMPTY,
    };

    /// `get_next_clip_checkpoint` = **upper_bound**（严格大于）。用例覆盖
    /// 0x4074c4（等值 +1）、0x4074dc（小于 +1）、0x4074e0（大于不动）、0x4074cc/0x4074e4（越界 None）、
    /// 0x407464（槽空 None）、0x40746c（空表 None）六条分支。
    #[test]
    fn get_next_clip_checkpoint_is_a_strict_upper_bound() {
        let mut b = GraphwarBackend::default();
        b.replay = Some(Default::default()); // != 2 ⇒ 槽里有活的播放器（0x407460 判据）
        let p = b.replay.as_mut().unwrap();
        p.tick = 999;
        p.checkpoints = vec![1, 2, 3];
        p.clip_checkpoints = vec![100, 200, 300, 400];

        // ① 等值 ⇒ 返回**下一个**（0x4074c4 相等就 lo+1）
        assert_eq!(b.get_next_clip_checkpoint(200), Some(300), "0x4074c4：相等不算命中");
        // ② 落在两值之间 ⇒ 返回上一个的上界（0x4074dc 小于 ⇒ lo+1）
        assert_eq!(b.get_next_clip_checkpoint(250), Some(300), "0x4074dc cinc …lo");
        // ③ 小于首元素 ⇒ 返回首元素（0x4074e0 lo 不动）
        assert_eq!(b.get_next_clip_checkpoint(0), Some(100), "0x4074e0");
        // ④ 等于末元素 ⇒ 越界（0x4074cc cmp x10,x9 / b.hs）
        assert_eq!(b.get_next_clip_checkpoint(400), None, "0x4074e4 越界");
        // ⑤ 大于一切 ⇒ None
        assert_eq!(b.get_next_clip_checkpoint(u32::MAX), None, "0x4074e4 越界");
    }

    /// 重复值：`[100,100,200]` 对 `100` 必须返回 `200`（等值跳过**所有**相同值）。
    /// 原版靠"相等 ⇒ lo+1"这一条实现，没有去重逻辑（0x4074c4 之后没有回退循环）。
    #[test]
    fn get_next_clip_checkpoint_skips_duplicates() {
        let mut b = GraphwarBackend::default();
        b.replay = Some(Default::default());
        b.replay.as_mut().unwrap().clip_checkpoints = vec![100, 100, 200];
        assert_eq!(b.get_next_clip_checkpoint(100), Some(200));
        // 单个元素 + 等值 ⇒ 空（0x407478 len==1 的 `mov x10,xzr` 路径）
        b.replay.as_mut().unwrap().clip_checkpoints = vec![7];
        assert_eq!(b.get_next_clip_checkpoint(7), None, "len==1 且相等 ⇒ 越界 None");
        assert_eq!(b.get_next_clip_checkpoint(6), Some(7), "len==1 且小于 ⇒ 该元素");
    }

    /// 两个早退判据：槽空（0x407464）与空表（0x40746c → 0x407480）。
    #[test]
    fn get_next_clip_checkpoint_early_returns() {
        // ① 播放器槽空（判别字 2）
        let mut b = GraphwarBackend::default();
        assert_eq!(b.get_next_clip_checkpoint(5), None, "0x407464 b.eq");

        // ② 槽活着但表空
        b.replay = Some(Default::default());
        b.replay.as_mut().unwrap().clip_checkpoints.clear();
        assert_eq!(b.get_next_clip_checkpoint(5), None, "0x40746c cbz x9");
    }

    /// `0x407e10 mov x9,#-0x7fffffffffffffff` + `0x407e1c str x9,[x21,#0x110]`：LAN 槽的"空"编码。
    /// 契约断言（不含语义）：钉住常量与指令立即数的对应关系。
    #[test]
    fn lan_slot_empty_sentinel_matches_instructions() {
        assert_eq!(LAN_SLOT_EMPTY, 0x8000_0000_0000_0001, "0x407e10 / 0x407080 / 0x407234");
        assert_eq!(LAN_FD_CLOSED, -1, "0x3de0f0 str w8(=-1)；0x407090 cmn w0,#0x1");
        assert_eq!(BackendField::LAN_SLOT_SIZE, 0xc0, "8 组 ldp/stp q = 0xC0 字节");
        assert_eq!(BackendField::LAN_FD, 0x110 + 0xb8, "对象内 +0xb8 ⇒ 绝对 +0x1c8");
        assert_eq!(BackendField::LAN_TABLE, 0x110 + 0x78, "对象内 +0x78 ⇒ 绝对 +0x188");
        // 新后端里 LAN 槽必须是空的（new 写的就是那个哨兵）
        assert!(GraphwarBackend::default().lan_broadcaster.is_none());
    }

    #[test]
    fn lan_constructor_guard_and_stop_use_the_owned_socket() {
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let mut b = GraphwarBackend::default();
        b.stop_lan_broadcaster();
        let bound = b.start_lan_broadcaster(0).unwrap();
        let lan = b.lan_broadcaster.as_ref().unwrap();
        assert!(lan.is_live());
        assert_eq!((lan.port, lan.group.port()), (0, 0));
        assert_ne!(bound.port(), 0);
        assert_eq!(b.start_lan_broadcaster(9999).unwrap(), bound);
        assert_eq!(b.lan_broadcaster.as_ref().unwrap().port, 0);
        b.stop_lan_broadcaster();
        b.stop_lan_broadcaster();
        assert!(b.lan_broadcaster.is_none());
        assert!(std::net::UdpSocket::bind(bound).is_ok());
    }

    #[test]
    fn lan_bind_failure_still_installs_and_requires_a_stop() {
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let mut b = GraphwarBackend::default();
        let occupied = std::net::UdpSocket::bind("[::]:0").unwrap();
        let port = occupied.local_addr().unwrap().port();
        assert_eq!(b.start_lan_broadcaster(port).unwrap_err().kind(),
                   std::io::ErrorKind::AddrInUse);
        drop(occupied);
        assert_eq!(b.start_lan_broadcaster(port).unwrap_err().kind(),
                   std::io::ErrorKind::AlreadyExists);
        assert!(!b.is_live_lan_running());
        assert_eq!(b.lan_rooms(), Some(Vec::new()));
        b.stop_lan_broadcaster();
        assert_eq!(b.start_lan_broadcaster(port).unwrap().port(), port);
        b.stop_lan_broadcaster();
        assert!(b.lan_rooms().is_none());
    }

    /// broker 槽的布局契约：handler 对象 0x38 字节、`HashMap` 在对象内 +0x8（绝对 +0x230）、
    /// 空编码 = 首字 0（**不是** LAN 那个 0x8000…0001 哨兵）。指令：0x407800–0x40781c / 0x4077d0 / 0x407510。
    #[test]
    fn broker_slot_layout_matches_instructions() {
        assert_eq!(BackendField::BROKER_SLOT_SIZE, 0x38, "0x407800..0x40781c 拷 0x38 字节");
        assert_eq!(BackendField::BROKER_MAP, BackendField::BROKER + 8, "对象内 +0x8");
        assert_eq!(BackendField::BROKER + 0x38, 0x260, "槽结束位置（new 的 0x407e28 写 +0x258）");
        assert!(GraphwarBackend::default().broker.is_none(), "new 把这段写成 0（0x407e14/0x407e24）");
    }

    #[test]
    fn broker_start_and_stop_act_on_the_same_slot() {
        let mut b = GraphwarBackend::default();
        assert!(!b.live_broker_running());
        b.stop_server_broker_handler();
        assert!(!b.live_broker_running());
        let mut handler = GraphwarServerBrokerHandler::new();
        let info = crate::graphwar_game_info::GameInfo::default();
        let key = info.address;
        handler.rooms.insert(key, info);
        b.broker = Some(handler);
        assert!(b.live_broker_running());
        assert!(!b.start_server_broker_handler_live(Some("127.0.0.1:1".parse().unwrap())));
        assert_eq!(b.broker_rooms().unwrap().len(), 1);
        assert!(b.get_broker_game_info(&key).is_some());
        assert!(b.process_live_network().broker.is_some());
        assert!(b.live_broker_running());
        b.stop_server_broker_handler();
        assert!(!b.live_broker_running());
        assert!(b.broker_rooms().is_none());
        assert!(b.get_broker_game_info(&key).is_none());
        assert!(b.process_live_network().broker.is_none());
        assert!(!b.live_broker_running());
        b.stop_server_broker_handler();
        assert!(!b.live_broker_running());
    }

    /// 差分对拍：我方这段循环与 `partition_point(|&c| c <= current)`（upper_bound 的另一种写法）
    /// 在 200 组随机升序表上必须逐值相同 —— 这是**规格级**对拍（两边都是同一句话的实现），
    /// 用来抓"二分收敛位置差一"这类手抄错误，不当作复原证据。
    #[test]
    fn get_next_clip_checkpoint_matches_partition_point() {
        let mut seed: u64 = 0x1234_5678_9abc_def0;
        let mut next = || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            seed
        };
        for _ in 0..200 {
            let n = (next() % 12) as usize;
            let mut table: Vec<u32> = (0..n).map(|_| (next() % 64) as u32).collect();
            table.sort_unstable(); // 原版假设升序
            let mut b = GraphwarBackend::default();
            b.replay = Some(Default::default());
            b.replay.as_mut().unwrap().clip_checkpoints = table.clone();
            for key in 0..=66u32 {
                let want = {
                    let i = table.partition_point(|&c| c <= key);
                    table.get(i).copied()
                };
                assert_eq!(b.get_next_clip_checkpoint(key), want, "表={:?} key={}", table, key);
            }
        }
    }
