//! 客户端接收诊断。原版槽 2 的订阅只捕获自身的 Weak。
//! 探针跟随调用事件泵的线程和作用域，既不订阅事件，也不保留连接或队列。
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_queue::GraphwarEventQueue;
use std::cell::RefCell;
use std::rc::{Rc, Weak};

type Queue = RefCell<GraphwarEventQueue>;

struct Probe {
    queue: Weak<Queue>,
    observe: Box<dyn Fn(&GraphwarEvent)>,
}

#[derive(Clone)]
pub struct ReceiveProbe(Rc<Probe>);

thread_local! {
    static ACTIVE: RefCell<Option<ReceiveProbe>> = const { RefCell::new(None) };
}

impl ReceiveProbe {
    pub fn new(queue: &Rc<Queue>, observe: impl Fn(&GraphwarEvent) + 'static) -> Self {
        Self(Rc::new(Probe {
            queue: Rc::downgrade(queue),
            observe: Box::new(observe),
        }))
    }

    /// 只观察本次调用。嵌套泵或 panic 展开时恢复外层探针。
    pub fn during<T>(&self, pump: impl FnOnce() -> T) -> T {
        struct Restore(Option<ReceiveProbe>);
        impl Drop for Restore {
            fn drop(&mut self) {
                ACTIVE.replace(self.0.take());
            }
        }
        let _restore = Restore(ACTIVE.replace(Some(self.clone())));
        pump()
    }
}

pub(crate) fn record(queue: &Rc<Queue>, event: &GraphwarEvent) {
    // Weak 保证指针在探针存活期间不会被另一队列重用。执行回调时不持有 TLS 借用。
    let probe = ACTIVE.with_borrow(Clone::clone);
    if let Some(ReceiveProbe(p)) = probe {
        if p.queue.as_ptr() == Rc::as_ptr(queue) {
            (p.observe)(event);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_event::TickRequestEvent;
    use std::cell::Cell;
    use std::panic::{catch_unwind, AssertUnwindSafe};

    #[test]
    fn nested_pumps_do_not_cross_queues_or_keep_a_failed_probe_installed() {
        let a = Rc::new(Queue::default());
        let b = Rc::new(Queue::default());
        let event = GraphwarEvent::TickRequest(TickRequestEvent {});
        let count = Rc::new(Cell::new(0));
        let outer = ReceiveProbe::new(&a, {
            let count = count.clone();
            move |_| count.set(count.get() + 1)
        });
        let inner = ReceiveProbe::new(&b, |_| panic!("test unwinding"));
        outer.during(|| {
            record(&a, &event);
            record(&b, &event);
            inner.during(|| record(&a, &event));
            assert!(catch_unwind(AssertUnwindSafe(|| {
                inner.during(|| record(&b, &event));
            }))
            .is_err());
            record(&a, &event);
        });
        record(&a, &event);
        record(&b, &event);
        assert_eq!(count.get(), 2);
        assert_eq!(Rc::strong_count(&a), 1);
        drop(a);
        assert!(outer.0.queue.upgrade().is_none());
    }
}
