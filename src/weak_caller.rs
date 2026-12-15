use std::cell::RefCell;
use std::rc::Weak;

pub struct WeakCaller;

impl WeakCaller {
    // 0x3d2610 0x3d26f0 0x3d27d0 0x3d28b0 0x3d2990 0x3d2a70 0x3d2b50 0x3d2c30
    // 0x3d2d10 0x3d2df0 0x3d2ed0 0x3d2fb0 0x3d3090 0x3d3170 0x3d3250 0x3d3330
    pub fn call_0<T>(weak: Weak<RefCell<T>>, f: fn(&mut T)) {
        if let Some(target) = weak.upgrade() {
            f(&mut *target.borrow_mut());
        }
    }

    pub fn call<T, A>(weak: Weak<RefCell<T>>, f: fn(&mut T, A), arg: A) {
        if let Some(target) = weak.upgrade() {
            f(&mut *target.borrow_mut(), arg);
        }
        // Linux 实例及其注册者见 fixtures/weak_specializations.tsv。
        // 0x3d10e0 0x3d11d0 0x3d12c0 0x3d13b0 0x3d1490 0x3d1580 0x3d1670 0x3d1760
        // 0x3d1850 0x3d1940 0x3d1a30 0x3d1b20 0x3d1c10 0x3d1d00 0x3d1df0 0x3d1ee0
        // 0x3d1fd0 0x3d20c0 0x3d21b0 0x3d22a0 0x3d2340 0x3d2430 0x3d2520
    }
}
