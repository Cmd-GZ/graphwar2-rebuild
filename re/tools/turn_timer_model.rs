#![crate_type = "lib"]
// Synthetic valid Rust values only. Never read an inactive Option payload.
use std::{cell::RefCell, collections::HashMap, rc::Rc, sync::Mutex};
#[derive(Default)]
pub enum Mode {
    #[default]
    Sequential,
    Simultaneous,
}
#[derive(Default)]
pub struct Holder {
    order: Vec<u32>,
    cursor: usize,
}
#[derive(Default, Copy, Clone)]
pub enum Deadline {
    #[default]
    Cleared,
    Active(u32),
}
impl Deadline {
    fn is_some(self) -> bool {
        matches!(self, Self::Active(_))
    }
    fn unwrap(self) -> u32 {
        if let Self::Active(x) = self {
            x
        } else {
            panic!()
        }
    }
}
#[cfg(option)]
pub type T = Option<u32>;
#[cfg(option)]
use std::option::Option::{None as Off, Some as On};
#[cfg(custom)]
pub type T = Deadline;
#[cfg(custom)]
use Deadline::{Active as On, Cleared as Off};
#[cfg(pair)]
pub type T = (u32, u32);

#[derive(Default)]
#[cfg_attr(control, repr(C))]
pub struct Data {
    holder: Holder,
    deadline: T,
    players: HashMap<u32, Holder>,
    mode: Mode,
}
#[unsafe(no_mangle)]
pub static LAYOUT: [u8; 7] = [
    std::mem::size_of::<Data>() as u8,
    std::mem::offset_of!(Data, holder.order) as u8,
    std::mem::offset_of!(Data, holder.cursor) as u8,
    std::mem::offset_of!(Data, deadline) as u8,
    std::mem::offset_of!(Data, players) as u8,
    std::mem::offset_of!(Data, mode) as u8,
    std::mem::size_of::<T>() as u8,
];

#[unsafe(no_mangle)]
pub fn init(x: &mut Data) {
    x.deadline = T::default()
}
#[unsafe(no_mangle)]
pub fn read(x: &Data) -> T {
    x.deadline
}
#[unsafe(no_mangle)]
#[inline(never)]
pub fn shared(data: &Mutex<Data>) -> T {
    data.lock().unwrap().deadline
}

#[repr(C)]
pub struct Server {
    // Specified offsets are inputs to the experiment.
    prefix: [u8; 192],
    end: Option<u32>,
    filler: [u8; 84],
    host: bool,
}
#[unsafe(no_mangle)]
pub fn server(
    data: Rc<RefCell<Mutex<Data>>>,
    now: u32,
    s: &mut Server,
    act: fn(&mut Server),
    act2: fn(&mut Server),
) {
    let d = shared(&data.borrow());
    #[cfg(all(not(pair), not(pattern)))]
    if d.is_some() && now >= d.unwrap() && s.host {
        act(s)
    }
    #[cfg(pattern)]
    if let On(end) = d
        && now >= end
        && s.host
    {
        act(s)
    }
    #[cfg(pair)]
    if d.0 == 1 && now >= d.1 && s.host {
        act(s)
    }
    drop(data);
    if let Some(end) = s.end
        && now > end
        && s.host
    {
        s.end = None;
        act2(s)
    }
}
#[unsafe(no_mangle)]
pub fn panel(data: &Rc<RefCell<Mutex<Data>>>, now: u32, other: fn() -> u32) -> u32 {
    let d = shared(&data.borrow());
    #[cfg(not(pair))]
    match d {
        On(end) => end.saturating_sub(now),
        Off => other(),
    }
    #[cfg(pair)]
    if d.0 & 1 == 1 {
        d.1.saturating_sub(now)
    } else {
        other()
    }
}
