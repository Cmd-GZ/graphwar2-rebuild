//! 服务线程的可重放随机流和接入统计。Linux 0x45acd0 订阅只有 8 B 的 Weak。
//! 它不持有这些对拍参数。作用域限于指定队列的一轮泵，允许同线程运行多个房间。
use super::rng::ChaCha12;
use crate::graphwar_event_queue::GraphwarEventQueue;
use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

type Queue = RefCell<GraphwarEventQueue>;
type Generator = Rc<RefCell<ChaCha12>>;
type Words = Rc<RefCell<dyn FnMut() -> u32>>;

struct Session {
    queue: Weak<Queue>,
    rng: Generator,
    accepted: Cell<u32>,
    turn_words: Option<Words>,
}

#[derive(Clone)]
pub struct ServerScope(Rc<Session>);

thread_local! {
    static ACTIVE: RefCell<Option<ServerScope>> = const { RefCell::new(None) };
}

impl ServerScope {
    pub fn new(queue: &Rc<Queue>, rng: Generator) -> Self {
        Self::create(queue, rng, None)
    }

    /// Feed one recorded u32 stream to both draws during turn initialization.
    pub fn with_turn_words(queue: &Rc<Queue>, read: impl FnMut() -> u32 + 'static) -> Self {
        // A nested replay overrides only the two turn draws, never terrain or colors.
        let rng = generator(queue).unwrap_or_else(|| Rc::new(RefCell::new(ChaCha12::Thread)));
        Self::create(queue, rng, Some(Rc::new(RefCell::new(read))))
    }

    fn create(queue: &Rc<Queue>, rng: Generator, turn_words: Option<Words>) -> Self {
        Self(Rc::new(Session {
            queue: Rc::downgrade(queue),
            rng,
            accepted: Cell::new(0),
            turn_words,
        }))
    }

    pub fn accepted(&self) -> u32 {
        self.0.accepted.get()
    }

    pub(crate) fn enter(&self) -> impl Drop {
        struct Restore(Option<ServerScope>);
        impl Drop for Restore {
            fn drop(&mut self) {
                ACTIVE.replace(self.0.take());
            }
        }
        Restore(ACTIVE.replace(Some(self.clone())))
    }

    pub fn during<T>(&self, pump: impl FnOnce() -> T) -> T {
        let _outer = self.enter();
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

pub(crate) fn generator(queue: &Rc<Queue>) -> Option<Generator> {
    ServerScope::current(queue).map(|s| s.0.rng.clone())
}

// Acquire the native handle at the call site, even when a shuffle is empty.
pub(crate) fn turn_stream(queue: &Rc<Queue>) -> impl Fn() -> TurnStream + '_ {
    move || {
        if let Some(ServerScope(room)) = ServerScope::current(queue) {
            if let Some(words) = &room.turn_words {
                return TurnStream::Recorded(words.clone());
            }
            if matches!(*room.rng.borrow(), ChaCha12::Fixed(_)) {
                return TurnStream::Seeded(room.rng.clone());
            }
        }
        TurnStream::Thread(rand::thread_rng())
    }
}

pub(crate) enum TurnStream {
    Recorded(Words),
    Seeded(Generator),
    Thread(rand::rngs::ThreadRng),
}

impl rand::RngCore for TurnStream {
    fn next_u32(&mut self) -> u32 {
        match self {
            Self::Recorded(words) => words.borrow_mut()(),
            Self::Seeded(rng) => rng.borrow_mut().next_u32(),
            Self::Thread(rng) => rng.next_u32(),
        }
    }

    fn next_u64(&mut self) -> u64 {
        match self {
            Self::Recorded(words) => {
                let mut read = words.borrow_mut();
                u64::from(read()) | (u64::from(read()) << 32)
            }
            Self::Seeded(rng) => rng.borrow_mut().next_u64(),
            Self::Thread(rng) => rng.next_u64(),
        }
    }

    fn fill_bytes(&mut self, out: &mut [u8]) {
        for chunk in out.chunks_mut(4) {
            chunk.copy_from_slice(&self.next_u32().to_le_bytes()[..chunk.len()]);
        }
    }

    fn try_fill_bytes(&mut self, out: &mut [u8]) -> Result<(), rand::Error> {
        self.fill_bytes(out);
        Ok(())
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
            assert!(Rc::ptr_eq(&generator(&a).unwrap(), &outer.0.rng));
            let failed = catch_unwind(AssertUnwindSafe(|| {
                inner.during(|| {
                    assert!(Rc::ptr_eq(&generator(&b).unwrap(), &inner.0.rng));
                    record_accept(&a);
                    record_accept(&b);
                    panic!("unwind nested server");
                })
            }));
            assert!(failed.is_err());
            assert!(Rc::ptr_eq(&generator(&a).unwrap(), &outer.0.rng));
            record_accept(&a);
        });
        record_accept(&a);
        assert_eq!((outer.accepted(), inner.accepted()), (2, 1));
        assert!(ServerScope::current(&a).is_none());
        drop(a);
        assert!(outer.0.queue.upgrade().is_none());
    }
}
