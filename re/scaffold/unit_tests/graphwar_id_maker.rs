    use super::*;

    #[test]
    fn nearby_ids_increase_without_resetting_the_process_counter() {
        // 计数器是进程全局的，别的测试线程也可能取号，所以只断言：不为 0、且单线程内严格递增。
        let a = GraphwarIdMaker::get_unique_id();
        let b = GraphwarIdMaker::get_unique_id();
        assert!(a >= 1);
        assert!(b > a);
    }

    #[test]
    fn ids_are_unique_across_threads() {
        let handles: Vec<_> = (0..4)
            .map(|_| {
                std::thread::spawn(|| {
                    (0..100)
                        .map(|_| GraphwarIdMaker::get_unique_id())
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        let mut all: Vec<u32> = handles.into_iter().flat_map(|h| h.join().unwrap()).collect();
        let n = all.len();
        all.sort_unstable();
        all.dedup();
        assert_eq!(all.len(), n, "lock xadd 保证并发下不重号");
    }
