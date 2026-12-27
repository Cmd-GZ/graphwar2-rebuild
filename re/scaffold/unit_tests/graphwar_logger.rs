    use super::*;

    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn extension_teardown_drops_the_last_logger_and_is_idempotent() {
        let logger = Rc::new(RefCell::new(GraphwarLogger::new(0)));
        let weak = Rc::downgrade(&logger);
        set_global_logger(logger);
        assert!(weak.upgrade().is_some());
        clear_global_logger();
        assert!(weak.upgrade().is_none());
        clear_global_logger();
        log_global("after shutdown".to_owned());
    }

    #[test]
    fn thread_slot_conflicts_and_replacement() {
        // The Linux trace supplies both borrow flags. An instance-only test
        // would miss the outer slot and the thread-local strong reference.
        log_global("before init".to_owned());
        let old = Rc::new(RefCell::new(GraphwarLogger::new(0)));
        set_global_logger(Rc::clone(&old));
        std::thread::spawn(|| log_global("other thread".to_owned()))
            .join()
            .unwrap();
        let actual = |logger: &RefCell<GraphwarLogger>| {
            logger
                .borrow()
                .lines()
                .iter()
                .map(|line| {
                    let (stamp, message) = line.split_once(" UTC] ").unwrap();
                    assert!(stamp.starts_with('['));
                    format!("[2025-01-01 00:00:00.456 UTC] {message}")
                })
                .collect::<Vec<_>>()
        };
        for line in include_str!("../../fixtures/logger_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            match row["kind"].as_str().unwrap() {
                "global" => {
                    GLOBAL_LOGGER.with(|slot| {
                        let _read = (row["outer"] == 1).then(|| slot.borrow());
                        let _write = (row["outer"] == -1).then(|| slot.borrow_mut());
                        let _inner_read = (row["inner"] == 1).then(|| old.borrow());
                        let _inner_write = (row["inner"] == -1).then(|| old.borrow_mut());
                        log_global("中文\nA".to_owned());
                    });
                    assert_eq!(row["kept"], serde_json::json!(actual(&old)));
                }
                "replace" => {
                    let new = Rc::new(RefCell::new(GraphwarLogger::new(0)));
                    set_global_logger(Rc::clone(&new));
                    log_global("中文\nA".to_owned());
                    assert_eq!(
                        row["references"],
                        serde_json::json!([Rc::strong_count(&old), Rc::strong_count(&new)])
                    );
                    assert_eq!(row["previous"], serde_json::json!(actual(&old)));
                    assert_eq!(row["current"], serde_json::json!(actual(&new)));
                }
                _ => {}
            }
        }
    }
