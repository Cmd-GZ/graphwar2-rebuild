    //! 只做"类型能编译 + 最基本的往返"检查；判据在 `tests/graphwar_module_container.rs`。
    use super::*;
    use crate::_scaffold::re_meta::graphwar_module_container::CONTAINER_SIZE;

    #[test]
    fn container_is_48_bytes_and_roundtrips() {
        assert_eq!(std::mem::size_of::<GraphwarModuleContainer>(), CONTAINER_SIZE);
        let mut c = GraphwarModuleContainer::new();
        assert!(c.is_empty());
        let m = Rc::new(RefCell::new(7u8));
        c.add_module(Rc::clone(&m));
        assert_eq!(c.len(), 1);
        assert_eq!(*c.get_module::<u8>().unwrap().borrow(), 7);
        assert!(c.get_module::<u16>().is_none());
    }

    impl GraphwarModuleContainer {
        pub(crate) fn test_hasher(&self) -> &std::collections::hash_map::RandomState {
            self.modules.hasher()
        }
    }
