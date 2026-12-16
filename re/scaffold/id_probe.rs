//! 对拍时重放原版进程的 CURRENT_ID 初值。探针只影响安装它的线程，
//! 不修改进程全局的原子，也不占用任何管理器字段。

use std::cell::Cell;
use std::marker::PhantomData;
use std::rc::Rc;

thread_local! {
    static NEXT: Cell<Option<u32>> = const { Cell::new(None) };
}

#[must_use]
pub struct IdProbe(PhantomData<Rc<()>>);

impl IdProbe {
    pub fn install(first: u32) -> Self {
        NEXT.with(|next| {
            assert!(next.get().is_none(), "nested ID probe");
            next.set(Some(first));
        });
        Self(PhantomData)
    }

    pub fn cursor(&self) -> u32 {
        NEXT.with(|next| next.get().unwrap())
    }
}

impl Drop for IdProbe {
    fn drop(&mut self) {
        NEXT.with(|next| next.set(None));
    }
}

#[inline]
pub(crate) fn take() -> Option<u32> {
    NEXT.with(|next| {
        let id = next.get()?;
        next.set(Some(id.wrapping_add(1)));
        Some(id)
    })
}
