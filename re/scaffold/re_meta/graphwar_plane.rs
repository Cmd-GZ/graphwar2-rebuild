//! Reverse-engineering audit metadata for `graphwar_plane`.

pub const CLASS_NAME_SLOT: u64 = 0x1c41b7;
pub const OBSTACLE_PARTIAL_UPDATE_LOCATION_SLOT: u64 = 0x95e930;

#[derive(Clone, Copy, Debug)]
pub struct FuncAddr {
    pub name: &'static str,
    pub x86: u64,
    pub x86_span: u64,
    pub arm64: u64,
    pub arm64_len: u64,
    pub evidence: &'static str,
}

pub const PLANE_FUNCS: [FuncAddr; 9] = [
    FuncAddr {
        name: "draw",
        x86: 0x4b5df0,
        x86_span: 0x1590,
        arm64: 0x4bc54c,
        arm64_len: 4592,
        evidence: "观测(key)：9 个 Location 键 {84,87,90,93,108,110,274,276,292} 与 arm64 draw 逐个相等",
    },
    FuncAddr {
        name: "init",
        x86: 0x4b7380,
        x86_span: 0x06f0,
        arm64: 0x4bd73c,
        arm64_len: 1336,
        evidence: "观测(key)：`src/obstacle_drawer.rs:37:97` 两侧双向唯一（内联进来的 ObstacleDrawer 构造）",
    },
    FuncAddr {
        name: "ready",
        x86: 0x4b7a70,
        x86_span: 0x05a0,
        arm64: 0x4bdc74,
        arm64_len: 1400,
        evidence: "观测(key+call)：4 个 Location 键 {218,222,230,238} 相等；3× subscribe_to_event 两侧相等",
    },
    FuncAddr {
        name: "ready::{{closure}}",
        x86: 0x4b8210,
        x86_span: 0x01e0,
        arm64: 0x4be1ec,
        arm64_len: 404,
        evidence: "观测(call)：两侧都调 obstacle_partial_update_event（arm64 0x4be1ec → 0x4c38d8；x86 0x4b8210 → 0x4be3e0）",
    },
    FuncAddr {
        name: "process",
        x86: 0x4b83f0,
        x86_span: 0x03f0,
        arm64: 0x4be534,
        arm64_len: 956,
        evidence: "观测(key+call)：2 个 Location 键 {254,256} 相等；2× ObstacleDrawer::update + 1× get_team_overview 两侧相等",
    },
    FuncAddr {
        name: "on_resized",
        x86: 0x4bddb0,
        x86_span: 0x0120,
        arm64: 0x4c3308,
        arm64_len: 256,
        evidence: "观测(chain)：唯一游戏内调用者 = ready（两侧相同）；两侧都紧接 clear_state",
    },
    FuncAddr {
        name: "clear_state",
        x86: 0x4bded0,
        x86_span: 0x03a0,
        arm64: 0x4c3408,
        arm64_len: 900,
        evidence: "观测(chain)：调用者 = GraphwarRootNode::process + process_button_pressed（两侧相同）；体内 queue_free ×2",
    },
    FuncAddr {
        name: "update_entities",
        x86: 0x4be270,
        x86_span: 0x0170,
        arm64: 0x4c378c,
        arm64_len: 332,
        evidence: "观测(chain)：调用者只有 GraphwarRootNode::process_button_pressed（两侧相同）",
    },
    FuncAddr {
        name: "obstacle_partial_update_event",
        x86: 0x4be3e0,
        x86_span: 0x0150,
        arm64: 0x4c38d8,
        arm64_len: 260,
        evidence: "观测(key)：`src/graphwar_plane.rs:174:18` 两侧双向唯一",
    },
];

pub const PLANE_GDEXT_ENTRIES: [FuncAddr; 6] = [
    FuncAddr {
        name: "_::__init::__inner_init(:33:10)",
        x86: 0x4bc490,
        x86_span: 0x0220,
        arm64: 0x4c1e28,
        arm64_len: 472,
        evidence: "观测：Struct 登记类和属性回调，Location 33:10",
    },
    FuncAddr {
        name: "__register_methods",
        x86: 0x4b2260,
        x86_span: 0x0180,
        arm64: 0x4b8e60,
        arm64_len: 400,
        evidence: "观测：方法表先执行，Linux 0x4d9b00 登记 on_resized",
    },
    FuncAddr {
        name: "__register_constants",
        x86: 0x4b23e0,
        x86_span: 0x0180,
        arm64: 0x4b8ff0,
        arm64_len: 400,
        evidence: "观测：常量表后执行，Linux 回调 0x4d9820 为空",
    },
    FuncAddr {
        name: "_::__init::__inner_init(:179:1)",
        x86: 0x4bc860,
        x86_span: 0x0250,
        arm64: 0x4c1c58,
        arm64_len: 464,
        evidence: "观测：ITraitImpl 登记虚方法，Location 179:1",
    },
    FuncAddr {
        name: "_::__init::__inner_init(:68:1)a",
        x86: 0x4bc6b0,
        x86_span: 0x01b0,
        arm64: 0x4c21c0,
        arm64_len: 436,
        evidence: "观测：InherentImpl 写入注册入口 0x40e620 / 0x389c94",
    },
    FuncAddr {
        name: "_::__init::__inner_init(:68:1)b",
        x86: 0x4bcab0,
        x86_span: 0x01b0,
        arm64: 0x4c2000,
        arm64_len: 448,
        evidence: "观测：写入两张回调表，存储基址 0x9c0e48 / 0x8b42c0",
    },
];

pub const PLANE_TAIL_CHAIN: [u64; 4] = [0x4bddb0, 0x4bded0, 0x4be270, 0x4be3e0];

pub const ON_RESIZED_ENGINE_SLOTS: [(&str, &str, u32, u32); 2] = [
    ("Control", "get_size", 0x9bb000, 0x8925f0),
    ("Control", "set_size", 0x9bc0c8, 0x8910e0),
];

pub const ON_RESIZED_CHILD_OFFSETS: [u32; 3] = [0xc8, 0xe0, 0xf8];

pub const DRAW_SET_TRANSFORM_SLOT: u64 = 0x9bc018;
pub const DRAW_RECT_SLOT: u64 = 0x9bc028;
pub const DRAW_LINE_SLOT: u64 = 0x9bc228;
pub const DRAW_LINE_CALLS_IN_PLANE: usize = 0;

pub const OBSTACLE_UPDATE_CALL_SITES: [u32; 2] = [0x4b8649, 0x4b867f];

pub const READY_EVENTS: [(&str, u64); 3] = [
    ("add_obstacle_event", 0x1c2b32),
    ("destroy_obstacle_event", 0x1c2b44),
    ("clear_obstacles_event", 0x1c2b5a),
];

pub const DRAW_GAME_CALLS: [(&str, u64); 16] = [
    ("graphwar_draw_util::get_team_overview", 0x4be6e0),
    ("function_drawer::FunctionDrawer::update_transform", 0x499050),
    ("get_module::<GraphwarFunctionManager>", 0x46bb90),
    ("get_module::<GraphwarSoldierManager>", 0x46a770),
    ("get_module::<GraphwarColorManager>", 0x46b5d0),
    ("get_module::<GraphwarTickHandler>", 0x46aa50),
    ("graphwar_tick_handler::get_fractional_tick", 0x519530),
    ("graphwar_function_manager::get_active_functions_on_tick", 0x456df0),
    ("collect::<Vec<i32>> (line keys)", 0x3bf010),
    ("function_drawer::FunctionDrawer::remove_function", 0x498b70),
    ("function_drawer::FunctionDrawer::update_function", 0x498c70),
    ("graphwar_function_manager::GraphwarFunctionData::get_function_fade_on_tick", 0x455a40),
    ("function_drawer::FunctionDrawer::update_function_fade", 0x4992b0),
    ("clear (line table)", 0x4971e0),
    ("function_drawer::FunctionDrawer::draw", 0x4993c0),
    ("get_module::<GraphwarModeManager>", 0x46abc0),
];

pub const ACTIVE_FUNCTIONS_CALL_SITE: u32 = 0x004b_6339;
pub const UPDATE_FUNCTION_CALL_SITE: u32 = 0x004b_69ec;
pub const REMOVE_FUNCTION_CALL_SITE: u32 = 0x004b_6418;
pub const UPDATE_TRANSFORM_CALL_SITE: u32 = 0x004b_6147;

pub const UNKNOWNS: [&str; 2] = [
    "draw 的部分无 Location 被调者仍缺跨构建名称",
    "GraphwarPlane 的源码字段拼写和未访问区域的布局",
];
