//! 服务线程的可重放随机流和接入统计。Linux 0x45acd0 订阅只有 8 B 的 Weak。
//! 它不持有这些对拍参数。作用域限于指定队列的一轮泵，允许同线程运行多个房间。
use super::rng::ChaCha12;
use crate::graphwar_event_queue::GraphwarEventQueue;
use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

type Queue = RefCell<GraphwarEventQueue>;
type Generator = Rc<RefCell<ChaCha12>>;
type Words = Rc<RefCell<dyn FnMut() -> u32>>;

pub(crate) struct LevelWords {
    read: RefCell<Box<dyn FnMut() -> u64>>,
    groups: RefCell<Vec<usize>>,
}

struct Session {
    queue: Weak<Queue>,
    rng: Generator,
    accepted: Cell<u32>,
    turn_words: Option<Words>,
    level_words: Option<Rc<LevelWords>>,
}

#[derive(Clone)]
pub struct ServerScope(Rc<Session>);

thread_local! {
    static ACTIVE: RefCell<Option<ServerScope>> = const { RefCell::new(None) };
}

impl ServerScope {
    pub fn new(queue: &Rc<Queue>, rng: Generator) -> Self {
        Self::create(queue, rng, None, None)
    }

    /// Feed one recorded u32 stream to both draws during turn initialization.
    pub fn with_turn_words(queue: &Rc<Queue>, read: impl FnMut() -> u32 + 'static) -> Self {
        let source = Self::current(queue).and_then(|s| s.0.level_words.clone());
        Self::create(queue, room_rng(queue), Some(Rc::new(RefCell::new(read))), source)
    }

    /// Feed a recorded u64 stream to terrain and placement without changing the turn stream.
    pub fn with_level_words(queue: &Rc<Queue>, read: impl FnMut() -> u64 + 'static) -> Self {
        let turns = Self::current(queue).and_then(|s| s.0.turn_words.clone());
        let source = LevelWords {
            read: RefCell::new(Box::new(read)),
            groups: RefCell::new(Vec::new()),
        };
        Self::create(queue, room_rng(queue), turns, Some(Rc::new(source)))
    }

    /// Number of words consumed by each handle, including retries within a normal draw.
    pub fn level_draws(&self) -> Vec<usize> {
        self.0.level_words.as_ref().expect("no recorded level").groups.borrow().clone()
    }

    fn create(
        queue: &Rc<Queue>,
        rng: Generator,
        turn_words: Option<Words>,
        level_words: Option<Rc<LevelWords>>,
    ) -> Self {
        Self(Rc::new(Session {
            queue: Rc::downgrade(queue),
            rng,
            accepted: Cell::new(0),
            turn_words,
            level_words,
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

fn room_rng(queue: &Rc<Queue>) -> Generator {
    generator(queue).unwrap_or_else(|| Rc::new(RefCell::new(ChaCha12::Thread)))
}

fn acquire(active: Option<ServerScope>) -> RoomStream {
    if let Some(ServerScope(room)) = active {
        if matches!(*room.rng.borrow(), ChaCha12::Fixed(_)) {
            return RoomStream::Seeded(room.rng.clone());
        }
    }
    RoomStream::Thread(rand::thread_rng())
}

// Acquire the native handle at the call site, even when a shuffle is empty.
pub(crate) fn turn_stream(queue: &Rc<Queue>) -> impl Fn() -> RoomStream + '_ {
    move || {
        let active = ServerScope::current(queue);
        if let Some(words) = active.as_ref().and_then(|s| s.0.turn_words.as_ref()) {
            return RoomStream::Recorded(words.clone());
        }
        acquire(active)
    }
}

pub(crate) fn level_stream(queue: &Rc<Queue>) -> impl Fn() -> RoomStream + '_ {
    move || {
        let active = ServerScope::current(queue);
        if let Some(words) = active.as_ref().and_then(|s| s.0.level_words.as_ref()) {
            let mut groups = words.groups.borrow_mut();
            let index = groups.len();
            groups.push(0);
            return RoomStream::Level(words.clone(), index);
        }
        acquire(active)
    }
}

pub(crate) enum RoomStream {
    Level(Rc<LevelWords>, usize),
    Recorded(Words),
    Seeded(Generator),
    Thread(rand::rngs::ThreadRng),
}

impl rand::RngCore for RoomStream {
    fn next_u32(&mut self) -> u32 {
        match self {
            Self::Level(..) => panic!("expected a 64-bit level draw"),
            Self::Recorded(words) => words.borrow_mut()(),
            Self::Seeded(rng) => rng.borrow_mut().next_u32(),
            Self::Thread(rng) => rng.next_u32(),
        }
    }

    fn next_u64(&mut self) -> u64 {
        match self {
            Self::Level(words, index) => {
                words.groups.borrow_mut()[*index] += 1;
                words.read.borrow_mut()()
            }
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
    use rand::RngCore;
    use std::panic::{catch_unwind, AssertUnwindSafe};

    #[test]
    fn recorded_turn_and_terrain_streams_share_only_the_room_scope() {
        let a = Rc::new(Queue::default());
        let b = Rc::new(Queue::default());
        let mut sequence = 10_u64..;
        let level = ServerScope::with_level_words(&a, move || sequence.next().unwrap());
        level.during(|| {
            assert!(matches!(level_stream(&b)(), RoomStream::Thread(_)));
            let mut outer = level_stream(&a)();
            assert_eq!(outer.next_u64(), 10);
            let mut turn = 20_u32..;
            let turns = ServerScope::with_turn_words(&a, move || turn.next().unwrap());
            turns.during(|| {
                assert_eq!(level_stream(&a)().next_u64(), 11);
                assert_eq!(turn_stream(&a)().next_u32(), 20);
                ServerScope::with_level_words(&a, || 99).during(|| {
                    assert_eq!(turn_stream(&a)().next_u32(), 21);
                    assert_eq!(level_stream(&a)().next_u64(), 99);
                });
            });
            assert_eq!(outer.next_u64(), 12);
            assert_eq!(level.level_draws(), [2, 1]);
        });
        assert!(ServerScope::current(&a).is_none());
    }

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
