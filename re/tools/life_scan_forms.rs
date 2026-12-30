// Compile-only comparison. The prefix places the table at the observed offset.
use std::collections::HashMap;

#[repr(C)]
pub struct Table {
    pub prefix: [usize; 3],
    pub pending: HashMap<u32, Vec<u32>>,
}

#[unsafe(no_mangle)]
pub fn via_slice(t: &Table, id: u32) -> bool {
    t.pending.values().any(|v| v.contains(&id))
}

#[unsafe(no_mangle)]
pub fn via_iter(t: &Table, id: u32) -> bool {
    t.pending.values().any(|v| v.iter().any(|&x| x == id))
}

#[unsafe(no_mangle)]
pub fn via_loops(t: &Table, id: u32) -> bool {
    for v in t.pending.values() {
        for &x in v {
            if x == id {
                return true;
            }
        }
    }
    false
}

#[unsafe(no_mangle)]
pub fn via_pairs(t: &Table, id: u32) -> bool {
    for (_, v) in &t.pending {
        for &x in v {
            if x == id {
                return true;
            }
        }
    }
    false
}
