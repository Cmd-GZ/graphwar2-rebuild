    use super::*;
    use std::mem::{offset_of, size_of};

    /// 5 个字段偏移 + 总尺寸 == 原版（`观测`，三份构建逐偏移一致，见文件头表格）。
    #[test]
    fn layout_matches_the_original_80_bytes() {
        assert_eq!(size_of::<GraphwarObstacleManager>(), 80, "原版 80 字节");
        assert_eq!(offset_of!(GraphwarObstacleManager, self_weak), 0x00);
        assert_eq!(offset_of!(GraphwarObstacleManager, event_queue), 0x08);
        assert_eq!(offset_of!(GraphwarObstacleManager, container), 0x10);
        assert_eq!(offset_of!(GraphwarObstacleManager, data), 0x18);
        assert_eq!(offset_of!(GraphwarObstacleManager, pending_destroy), 0x20);
        type Crater = (vector2d::Vector2D<f64>, f64);
        assert_eq!(size_of::<Crater>(), 24);
        assert_eq!(offset_of!(Crater, 0.x), 0);
        assert_eq!(offset_of!(Crater, 0.y), 8);
        assert_eq!(offset_of!(Crater, 1), 16);
        assert_eq!(size_of::<HashMap<u32, Vec<Crater>>>(), 48);
        assert_eq!(0x20 + size_of::<HashMap<u32, Vec<Crater>>>(), 80);
    }

    /// 内层 24 字节 = 一个 `Vec<u8>`（`观测`）；网格 1000×600 = 600000。
    #[test]
    fn inner_data_is_a_600000_byte_grid() {
        assert_eq!(size_of::<GraphwarObstacleData>(), 24);
        assert_eq!(offset_of!(GraphwarObstacleData, cells), 0);
        assert_eq!(size_of::<Vec<u8>>(), 24);
        assert_eq!(GRID_COLS * GRID_ROWS, 600_000);
        let d = GraphwarObstacleData::new();
        assert_eq!(d.cells.len(), 600_000);
        assert!(d.cells.iter().all(|b| *b == CELL_EMPTY));
        // 索引式：(0,0) 落在网格中心 ⇒ 500 + 1000*300
        assert_eq!(
            GraphwarObstacleData::index_of(0.0, 0.0),
            Some(300 * 1000 + 500)
        );
        assert_eq!(GraphwarObstacleData::index_of(-25.0, -15.0), Some(0));
        assert_eq!(GraphwarObstacleData::index_of(25.0, 15.0), None); // x=1000 越界
    }

    #[test]
    fn a_short_row_keeps_the_pixels_written_before_the_missing_column() {
        for fill in [0_u8, 255] {
            for (y, len) in [(-15.0, 10), (-14.85, 15)] {
                let mut row = vec![255 - fill; len];
                let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    GraphwarObstacleData::draw_circle(&mut row, -24.5, y, 0.25, fill);
                }));
                assert!(result.is_err());
                assert_eq!(row[..5], [255 - fill; 5]);
                if len == 10 {
                    assert_eq!(row[5..], [fill; 5]);
                } else {
                    assert_eq!(row[5], if fill == 0 { 211 } else { 43 });
                    assert_eq!(row[6..], [fill; 9]);
                }
            }
        }
    }

    #[test]
    fn get_image_copies_only_live_cells_and_releases_the_lock() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarObstacleManager::new(&mut handler, queue, Weak::new());
        let manager = manager.borrow();
        for cells in [vec![], vec![0, 1, 2, 5, 255], (0..250).cycle().take(600_000).collect()] {
            manager.data.lock().unwrap().cells.clone_from(&cells);
            let snapshot = manager.get_image();
            let mut live = manager.data.try_lock().unwrap();
            if let Some(first) = live.cells.first_mut() {
                *first ^= 255;
            }
            assert_eq!(snapshot, cells);
        }
    }

    #[test]
    fn weak_subscription_does_not_retain_the_manager() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let m = GraphwarObstacleManager::new(&mut handler, queue.clone(), Weak::new());
        let weak = Rc::downgrade(&m);
        assert!(m.borrow().self_weak.ptr_eq(&weak));
        assert_eq!(handler.subscriber_count("tick_event"), 1);
        assert_eq!(std::mem::size_of_val(&*m.borrow()), 80);
        m.borrow_mut().queue_destroy_obstacle([0.0, 0.0], 0.85, 12);
        drop(m);
        assert!(weak.upgrade().is_none());
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 12 }));
        assert_eq!(
            handler.process_observed(),
            vec![crate::_scaffold::events::Event::TickEvent]
        );
        assert!(queue.borrow().is_empty());
    }

    #[test]
    #[should_panic(expected = "explicit panic")]
    fn bad_dispatch_matches_explicit_panic_at_line_295() {
        let mut handler = GraphwarEventHandler::default();
        let m = GraphwarObstacleManager::new(&mut handler, Rc::default(), Weak::new());
        m.borrow_mut().handle_tick_event(&GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
    }
