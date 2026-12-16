//! Reverse-engineering audit metadata for `effect_drawer`.

pub const DRAW_VADDR: u64 = 0x4e1520;
pub const READY_VADDR: u64 = 0x4e25b0;
pub const TICK_CLOSURE_VADDR: u64 = 0x4e2a30;
pub const INFO_CLOSURE_VADDR: u64 = 0x4e2d50;
pub const PROCESS_VADDR: u64 = 0x4e2f80;
pub const STEP_EFFECT_VADDR: u64 = 0x4eb450;
pub const STEP_EFFECT_LEN: u64 = 0x3cc;

pub const DRAW_ARM64_VADDR: u64 = 0x43c578;
pub const STEP_EFFECT_ARM64_VADDR: u64 = 0x444d2c;
pub const EFFECT_DATA_NEW_VADDR: u64 = 0x4ea690;
pub const EFFECT_DATA_NEW_ARM64_VADDR: u64 = 0x44486c;

pub const CLASS_NAME: &str = "graphwarrust::effect_drawer::EffectDrawer";

pub const TIME_PROBE_THRESHOLD_NS: u32 = 5_000_000;
pub const TIME_PROBE_LOCATION: &str = "src/effect_drawer.rs:507";

pub const EFFECT_STRIDE: u32 = 0x30;

pub mod effect_data_offset {
    pub const POS: u32 = 0x00;
    pub const VEL: u32 = 0x10;
    pub const START_TICK: u32 = 0x20;
    pub const DURATION_TICKS: u32 = 0x24;
    pub const PHASE: u32 = 0x28;
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProcessStep {
    StartTimeProbe,
    ReadTickFromModule,
    RetainAlive,
    QueueRedraw,
    FinishTimeProbe,
}

pub const PROCESS_STEPS: [ProcessStep; 5] = [
    ProcessStep::StartTimeProbe,
    ProcessStep::ReadTickFromModule,
    ProcessStep::RetainAlive,
    ProcessStep::QueueRedraw,
    ProcessStep::FinishTimeProbe,
];

pub const READY_SUBSCRIPTIONS: [(&str, u64, u64); 2] = [
    ("effect_info_event", 0x1c4225, 0x95fb50),
    ("tick_event", 0x1c4236, 0x95fb78),
];
