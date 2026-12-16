//! Reverse-engineering audit metadata for `src/graphwar_level_manager.rs`.

use crate::graphwar_level_manager::LEVEL_COUNT;

/// Call-site role of an attributed function in `graphwar_level_manager.rs`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    /// Campaign command dispatcher (`level_<n>` -> level setup arm).
    Dispatch,
    /// Standalone per-level setup arm configuring modes, teams, and terrain generation.
    StartArm,
    /// Obstacle-generation preset closure passed to `generate_level_custom`.
    ObstaclePreset,
    /// Layout-acceptance predicate closure passed to `generate_level_custom`.
    SecondClosure,
}

/// Attribution record for one function with a `panic::Location` anchor in `graphwar_level_manager.rs`.
#[derive(Debug, Clone, Copy)]
pub struct FunctionEntry {
    pub addr: u32,
    pub role: Role,
    /// Zero-based campaign level index, or `None` for the top-level dispatcher.
    pub level: Option<u8>,
}

/// All 40 `panic::Location`-anchored functions in `graphwar_level_manager.rs`, ordered by virtual address.
pub const FUNCTIONS: [FunctionEntry; 40] = [
    FunctionEntry { addr: 0x499740, role: Role::Dispatch, level: None },
    FunctionEntry { addr: 0x49e570, role: Role::ObstaclePreset, level: Some(0) },
    FunctionEntry { addr: 0x49e650, role: Role::SecondClosure, level: Some(0) },
    FunctionEntry { addr: 0x49e880, role: Role::SecondClosure, level: Some(1) },
    FunctionEntry { addr: 0x49eab0, role: Role::ObstaclePreset, level: Some(1) },
    FunctionEntry { addr: 0x49eb90, role: Role::SecondClosure, level: Some(2) },
    FunctionEntry { addr: 0x49f1c0, role: Role::ObstaclePreset, level: Some(2) },
    FunctionEntry { addr: 0x49f370, role: Role::ObstaclePreset, level: Some(3) },
    FunctionEntry { addr: 0x49f510, role: Role::StartArm, level: Some(4) },
    FunctionEntry { addr: 0x49fea0, role: Role::SecondClosure, level: Some(4) },
    FunctionEntry { addr: 0x4a04d0, role: Role::StartArm, level: Some(5) },
    FunctionEntry { addr: 0x4a0db0, role: Role::SecondClosure, level: Some(5) },
    FunctionEntry { addr: 0x4a1310, role: Role::StartArm, level: Some(6) },
    FunctionEntry { addr: 0x4a1cd0, role: Role::SecondClosure, level: Some(6) },
    FunctionEntry { addr: 0x4a2430, role: Role::StartArm, level: Some(7) },
    FunctionEntry { addr: 0x4a2dc0, role: Role::SecondClosure, level: Some(7) },
    FunctionEntry { addr: 0x4a33f0, role: Role::StartArm, level: Some(8) },
    FunctionEntry { addr: 0x4a3df0, role: Role::SecondClosure, level: Some(8) },
    FunctionEntry { addr: 0x4a43a0, role: Role::StartArm, level: Some(9) },
    FunctionEntry { addr: 0x4a4c80, role: Role::SecondClosure, level: Some(9) },
    FunctionEntry { addr: 0x4a5390, role: Role::SecondClosure, level: Some(10) },
    FunctionEntry { addr: 0x4a5940, role: Role::SecondClosure, level: Some(11) },
    FunctionEntry { addr: 0x4a5e80, role: Role::ObstaclePreset, level: Some(12) },
    FunctionEntry { addr: 0x4a6020, role: Role::SecondClosure, level: Some(12) },
    FunctionEntry { addr: 0x4a63d0, role: Role::SecondClosure, level: Some(13) },
    FunctionEntry { addr: 0x4a6980, role: Role::StartArm, level: Some(14) },
    FunctionEntry { addr: 0x4a73b0, role: Role::SecondClosure, level: Some(14) },
    FunctionEntry { addr: 0x4a78f0, role: Role::StartArm, level: Some(15) },
    FunctionEntry { addr: 0x4a8320, role: Role::SecondClosure, level: Some(15) },
    FunctionEntry { addr: 0x4a8860, role: Role::StartArm, level: Some(16) },
    FunctionEntry { addr: 0x4a91b0, role: Role::SecondClosure, level: Some(16) },
    FunctionEntry { addr: 0x4a93e0, role: Role::ObstaclePreset, level: Some(16) },
    FunctionEntry { addr: 0x4a94c0, role: Role::StartArm, level: Some(17) },
    FunctionEntry { addr: 0x4a9f00, role: Role::SecondClosure, level: Some(17) },
    FunctionEntry { addr: 0x4aa640, role: Role::StartArm, level: Some(18) },
    FunctionEntry { addr: 0x4aafc0, role: Role::SecondClosure, level: Some(18) },
    FunctionEntry { addr: 0x4ab500, role: Role::StartArm, level: Some(19) },
    FunctionEntry { addr: 0x4abf00, role: Role::SecondClosure, level: Some(19) },
    FunctionEntry { addr: 0x4ac440, role: Role::StartArm, level: Some(20) },
    FunctionEntry { addr: 0x4ace40, role: Role::SecondClosure, level: Some(20) },
];

/// Per-level `reset_targets_on_partial_hit` table verified across Linux, Android, and Windows.
pub const C04_TARGET_RESET_FLAGS: [bool; LEVEL_COUNT] = [
    false, false, false, false, false, false, true, false, true, false, true, false, false, true,
    false, false, false, true, false, false, false,
];

/// Indices of the five campaign levels that reset hit targets at turn end on partial hits.
pub const C04_TARGET_RESET_LEVELS: [usize; 5] = [6, 8, 10, 13, 17];
