    use super::*;
    use crate::_scaffold::live_runtime::{get_all_positions_sorted, positions_sorted};
    use crate::_scaffold::re_meta::graphwar_plane_pos_manager::ENTITY_REMOVED_EVENT_TAG;
    use std::mem::{offset_of, size_of};

    /// 24 字节 = 3 个 8 字节字段，偏移 `+0x00` / `+0x08` / `+0x10`
    /// （`观测`：三份构建逐偏移一致，见文件头 §二）。
    #[test]
    fn layout_matches_the_original_24_bytes() {
        assert_eq!(size_of::<GraphwarPlanePosManager>(), 24, "原版 24 字节");
        assert_eq!(offset_of!(GraphwarPlanePosManager, self_weak), 0x00);
        assert_eq!(offset_of!(GraphwarPlanePosManager, event_queue), 0x08);
        assert_eq!(offset_of!(GraphwarPlanePosManager, data), 0x10);
        assert_eq!(size_of::<Weak<RefCell<GraphwarPlanePosManager>>>(), 8, "弱自句柄一个指针");
        assert_eq!(size_of::<Rc<RefCell<GraphwarEventQueue>>>(), 8, "事件队列一个指针");
        assert_eq!(size_of::<Arc<Mutex<GraphwarPlanePosData>>>(), 8, "数据 Arc 一个指针");
        // 3 × 8 = 24：没有空洞、没有尾巴
        assert_eq!(
            8 + 8 + 8,
            size_of::<GraphwarPlanePosManager>(),
            "3 个字段正好铺满 24 字节"
        );
    }

    /// 内层 48 字节 = 一张 `HashMap<u32, PosDef>`（`观测`，`ArcInner` 分配常量 `0x48`）。
    #[test]
    fn inner_data_is_one_hashmap_of_48_bytes() {
        assert_eq!(size_of::<GraphwarPlanePosData>(), 48);
        assert_eq!(offset_of!(GraphwarPlanePosData, positions), 0);
        assert_eq!(size_of::<HashMap<u32, PosDef>>(), 48);
        // 桶步长 32 = key(4 → 补到 8) + value(24)，与 arm64 `lsl #5` / x86 `shl r10,5` 一致。
        assert_eq!(size_of::<(u32, PosDef)>(), 32);
        assert_eq!(size_of::<PosDef>(), 24, "值 24 字节（三个 f64，`推断`）");
    }

    /// 事件 tag 的两条硬数字：发 26、收 14（`观测`，见文件头 §三）。
    #[test]
    fn event_tags_are_the_original_constants() {
        assert_eq!(POS_INFO_EVENT_TAG, 26, "pos_info_event");
        assert_eq!(ENTITY_REMOVED_EVENT_TAG, 14, "entity_removed_event");
        // 名字 → 判别值的那张表（`0x3d38f0` 的派发层）必须同源
        assert_eq!(Event::from_dispatch_name("pos_info_event"), Some(Event::PosInfo));
        assert_eq!(Event::from_dispatch_name("entity_removed_event"), Some(Event::EntityRemoved));
        // 订阅名也必须是那张表里的原文（原版订的就是这两条）
        for name in SUBSCRIBED {
            assert!(Event::from_dispatch_name(name).is_some(), "{name} 不在派发表里");
        }
        assert_eq!(SUBSCRIBED.len(), 2, "原版 new 里正好两条 subscribe");
        // 与兄弟模块的同名常量必须同值（`graphwar_life_manager` 也在用 tag 14）
        assert_eq!(
            ENTITY_REMOVED_EVENT_TAG,
            crate::graphwar_life_manager::ENTITY_REMOVED_EVENT_TAG,
            "两个模块认的是同一条 `entity_removed_event`"
        );
    }

    /// 写 → 读回；全表；删除；`send_all_info_events` 的条数。
    #[test]
    fn position_table_reads_back_what_was_written() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let manager = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
        let mut m = manager.borrow_mut();

        assert_eq!(m.get_position(7), None);
        assert!(m.get_all_positions().is_empty());

        m.set_position(7, [1.5, -2.5, 0.5].into());
        assert_eq!(m.get_position(7), Some([1.5, -2.5, 0.5].into()));
        assert_eq!(m.get_all_positions(), vec![7]);
        // set_position 发一条 PosInfo
        assert_eq!(queue.borrow().len(), 1);

        // 覆盖同一格：不新增条目，仍发一条
        m.set_position(7, [0.0, 1.0, 2.0].into());
        assert_eq!(m.get_position(7), Some([0.0, 1.0, 2.0].into()));
        assert_eq!(m.get_all_positions().len(), 1);
        assert_eq!(queue.borrow().len(), 2);

        assert_eq!(
            queue.borrow_mut().drain_entries(),
            [
                GraphwarEvent::PosInfo(ge::PosInfoEvent {
                    entity_id: 7,
                    pos_x: 1.5,
                    pos_y: -2.5,
                    radius: 0.5
                }),
                GraphwarEvent::PosInfo(ge::PosInfoEvent {
                    entity_id: 7,
                    pos_x: 0.0,
                    pos_y: 1.0,
                    radius: 2.0
                }),
            ]
        );
        // 全量重播：表里 1 格 ⇒ 1 条
        m.send_all_info_events();
        assert_eq!(queue.borrow().len(), 1);
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            m.handle_entity_removed_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: 7,
            }));
        }))
        .is_err());
        assert_eq!(queue.borrow().len(), 1);
        assert!(m.get_position(7).is_some());
        queue.borrow_mut().drain_tags();
        for _ in 0..2 {
            m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: 7,
            }));
            assert_eq!(m.get_position(7), None);
            assert!(queue.borrow().is_empty());
        }
    }

    /// **两顺序插入 → 排序后的读法一致**（任务 41 的核心断言，见 §8.2）。
    ///
    /// 原版 `get_all_positions` 是散列序（§六 `未知`）⇒ 同一批 id 的 `Vec` 顺序不可依赖。
    /// 这条测试钉住"**排序后的读法与插入序无关**"，并且排序后 id 与自己的三份 f64 不错位。
    #[test]
    fn sorted_read_is_independent_of_insertion_order() {
        let pairs: [(u32, [f64; 3]); 6] = [
            (9, [9.0, 0.5, 1.0]),
            (2, [2.0, 0.5, 1.0]),
            (7, [7.0, 0.5, 1.0]),
            (1, [1.0, 0.5, 1.0]),
            (4, [4.0, 0.5, 1.0]),
            (3, [3.0, 0.5, 1.0]),
        ];
        let new_manager = || {
            GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(GraphwarEventQueue::new())))
        };
        let forward = new_manager();
        let backward = new_manager();
        // 正序插入 vs 逆序插入（同一批 6 对，一个字符都没差）
        for &(id, pos) in &pairs {
            forward.borrow().set_position(id, pos.into());
        }
        for &(id, pos) in pairs.iter().rev() {
            backward.borrow().set_position(id, pos.into());
        }

        // ① 两个顺序插入 ⇒ 稳定读法完全一致（id 升序 = 1..9 里那 6 个）
        assert_eq!(get_all_positions_sorted(&forward.borrow()), vec![1, 2, 3, 4, 7, 9]);
        assert_eq!(
            get_all_positions_sorted(&forward.borrow()),
            get_all_positions_sorted(&backward.borrow()),
            "两顺序插入 ⇒ 排序后的键序一致"
        );
        // ② 带值的快照也逐字节一致（id + 三份 f64）
        assert_eq!(
            positions_sorted(&forward.borrow()),
            positions_sorted(&backward.borrow()),
            "两顺序插入 ⇒ 排序后的 (id, pos) 快照一致"
        );
        // ③ 排序没有把值和键拆散：值的第一份就是自己的 id（构造时这么填的）
        for (id, pos) in positions_sorted(&forward.borrow()) {
            assert_eq!(pos, [id as f64, 0.5, 1.0], "id {id} 的三份 f64 错位了");
        }
        // ④ 只改顺序、不改集合：排序版的长度 = 原版 get_all_positions() 的长度
        assert_eq!(
            positions_sorted(&forward.borrow()).len(),
            forward.borrow().get_all_positions().len()
        );
        // ⑤ 一条数据都没有时是空表（不能"排出一个假条目"）
        let empty = new_manager();
        assert!(positions_sorted(&empty.borrow()).is_empty());
        assert!(get_all_positions_sorted(&empty.borrow()).is_empty());
    }

    /// `Rc::new_cyclic` 的弱自句柄指向自己（`+0x00` 那一格真的是 `Weak`），
    /// 且 `Arc<Mutex<…>>` 在 `+0x10`（指针非空、强计数 1）。
    #[test]
    fn self_weak_points_at_itself_and_data_arc_is_live() {
        let m = GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(GraphwarEventQueue::new())));
        assert_eq!(m.borrow().self_weak.strong_count(), 1, "弱句柄能升成强引用 ⇒ 指的就是自己");
        assert!(Rc::ptr_eq(
            &m.borrow().self_weak.upgrade().expect("弱自句柄必须能升级"),
            &m
        ));
        assert!(!m.borrow().data_arc_ptr().is_null());
        assert_eq!(Arc::strong_count(&m.borrow().data), 1);
        assert_eq!(GraphwarPlanePosManager::SIZE, 24);
    }
