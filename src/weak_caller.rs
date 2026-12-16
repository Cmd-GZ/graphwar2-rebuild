use std::cell::RefCell;
use std::rc::Weak;

pub struct WeakCaller;

impl WeakCaller {
    /// Invokes a zero-argument callback if the weak handle is still alive.
    /// Does nothing once the target `Rc<RefCell<T>>` has been dropped.
    pub fn call_0<T>(weak: Weak<RefCell<T>>, f: fn(&mut T)) {
        if let Some(target) = weak.upgrade() {
            f(&mut *target.borrow_mut());
        }
    }

    pub fn call<T, A>(weak: Weak<RefCell<T>>, f: fn(&mut T, A), arg: A) {
        if let Some(target) = weak.upgrade() {
            f(&mut *target.borrow_mut(), arg);
        }
    }
}
