//! 服务线程的可重放随机流和接入统计。Linux 0x45acd0 订阅只有 8 B 的 Weak。
//! 它不持有这些对拍参数。作用域限于指定队列的一轮泵，允许同线程运行多个房间。
use super::rng::{seed_from_os, ChaCha12};
use crate::graphwar_event_queue::GraphwarEventQueue;
use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

type Queue = RefCell<GraphwarEventQueue>;
type Generator = Rc<RefCell<ChaCha12>>;

struct Session {
    queue: Weak<Queue>,
    rng: Generator,
    accepted: Cell<u32>,
}

#[derive(Clone)]
pub struct ServerScope(Rc<Session>);

thread_local! {
    static ACTIVE: RefCell<Option<ServerScope>> = const { RefCell::new(None) };
    // 独立调用上行入口时没有指定种子，沿用本线程随机流。
    static DEFAULT_RNG: Generator = Rc::new(RefCell::new(ChaCha12::from_seed(&seed_from_os())));
}

impl ServerScope {
    pub fn new(queue: &Rc<Queue>, rng: Generator) -> Self {
        Self(Rc::new(Session {
            queue: Rc::downgrade(queue),
            rng,
            accepted: Cell::new(0),
        }))
    }

    pub fn accepted(&self) -> u32 {
        self.0.accepted.get()
    }

    pub fn during<T>(&self, pump: impl FnOnce() -> T) -> T {
        struct Restore(Option<ServerScope>);
        impl Drop for Restore {
            fn drop(&mut self) {
                ACTIVE.replace(self.0.take());
            }
        }
        let _outer = Restore(ACTIVE.replace(Some(self.clone())));
        pump()
    }

    fn current(queue: &Rc<Queue>) -> Option<Self> {
        ACTIVE.with_borrow(|scope| {
            scope
                .as_ref()
                .filter(|s| s.0.queue.as_ptr() == Rc::as_ptr(queue))
                .cloned()
        })
    }
}

pub(crate) fn record_accept(queue: &Rc<Queue>) {
    if let Some(ServerScope(session)) = ServerScope::current(queue) {
        session.accepted.set(session.accepted.get().wrapping_add(1));
    }
}

pub(crate) fn generator(queue: &Rc<Queue>) -> Generator {
    match ServerScope::current(queue) {
        Some(ServerScope(session)) => session.rng.clone(),
        None => DEFAULT_RNG.with(Clone::clone),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::panic::{catch_unwind, AssertUnwindSafe};

    #[test]
    fn nested_pumps_restore_the_same_room_stream_on_unwind() {
        let a = Rc::new(Queue::default());
        let b = Rc::new(Queue::default());
        let outer = ServerScope::new(&a, Rc::new(RefCell::new(ChaCha12::from_seed(&[4; 32]))));
        let inner = ServerScope::new(&b, Rc::new(RefCell::new(ChaCha12::from_seed(&[9; 32]))));
        outer.during(|| {
            record_accept(&a);
            record_accept(&b);
            assert!(Rc::ptr_eq(&generator(&a), &outer.0.rng));
            let failed = catch_unwind(AssertUnwindSafe(|| {
                inner.during(|| {
                    assert!(Rc::ptr_eq(&generator(&b), &inner.0.rng));
                    record_accept(&a);
                    record_accept(&b);
                    panic!("unwind nested server");
                })
            }));
            assert!(failed.is_err());
            assert!(Rc::ptr_eq(&generator(&a), &outer.0.rng));
            record_accept(&a);
        });
        record_accept(&a);
        assert_eq!((outer.accepted(), inner.accepted()), (2, 1));
        assert!(ServerScope::current(&a).is_none());
        drop(a);
        assert!(outer.0.queue.upgrade().is_none());
    }
}
