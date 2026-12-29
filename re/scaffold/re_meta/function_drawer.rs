//! Reverse-engineering audit metadata for `function_drawer`.

/// Address and size metadata for an original `function_drawer` method.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    pub name: &'static str,
    pub arm64: u32,
    pub arm64_len: u32,
    pub x86: Option<u32>,
    pub x86_len: u32,
    pub how: &'static str,
}

pub const FUNCTIONS: [Func; 5] = [
    Func {
        name: "remove_function",
        arm64: 0x0039_0a2c,
        arm64_len: 276,
        x86: Some(0x0049_8b70),
        x86_len: 256,
        how: "Callees: Node::queue_free + hashbrown::RawTable::remove_entry; ratio 0.93",
    },
    Func {
        name: "update_function",
        arm64: 0x0039_0b40,
        arm64_len: 848,
        x86: Some(0x0049_8c70),
        x86_len: 992,
        how: "Sole panic::Location anchor (src/function_drawer.rs:45:38) + 6 matching callees; ratio 1.17",
    },
    Func {
        name: "update_transform",
        arm64: 0x0039_0e90,
        arm64_len: 528,
        x86: Some(0x0049_9050),
        x86_len: 608,
        how: "Callees: set_width x2 / set_scale x2 / set_joint_mode x2; ratio 1.15",
    },
    Func {
        name: "update_function_fade",
        arm64: 0x0039_10a0,
        arm64_len: 276,
        x86: Some(0x0049_92b0),
        x86_len: 272,
        how: "Callee: Line2D::set_default_color x1; ratio 0.99",
    },
    Func {
        name: "draw",
        arm64: 0x0039_11b4,
        arm64_len: 560,
        x86: Some(0x0049_93c0),
        x86_len: 896,
        how: "Direct call from 0x4b6bd8, point count at 0x499479, 5 unrolled comet circle draws; ratio 1.60",
    },
];

pub const ANDROID_2060_ABSENT: [&str; 2] = ["clear_functions", "set_z_index"];

pub const LOCATIONS: [(u32, u32, u32, u32); 1] = [(45, 38, 0x0095_a270, 0x0049_8c70)];

pub const POINT_STRIDE: usize = 16;
pub const POINT_X_OFFSET: usize = 0;
pub const POINT_Y_OFFSET: usize = 8;

pub const ADD_POINT_SLOT: u32 = 0x009b_bf98;
pub const ADD_POINT_CALL_SITE: u32 = 0x0049_8fab;

pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

pub fn anchored_in_x86() -> usize {
    FUNCTIONS.iter().filter(|f| f.x86.is_some()).count()
}

pub fn size_ratio(f: &Func) -> Option<f64> {
    f.x86.map(|_| f.x86_len as f64 / f.arm64_len as f64)
}
