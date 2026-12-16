//! Reverse-engineering audit metadata for `graphwar_module_container`.

pub const CONTAINER_SIZE: usize = 48;
pub const BUCKET_ENTRY_SIZE: usize = 32;
pub const ANY_VTABLE_WORDS: usize = 4;
pub const WK_BORROW_LOCATION: (u32, u32) = (30, 28);

pub const ADD_MODULE_COUNT: usize = 25;
pub const GET_MODULE_COUNT: usize = 23;
pub const GET_MODULE_WK_COUNT: usize = 20;
pub const FUNCTION_COUNT: usize = ADD_MODULE_COUNT + GET_MODULE_COUNT + GET_MODULE_WK_COUNT;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Slots {
    pub add: u32,
    pub get: u32,
    pub wk: u32,
}

impl Slots {
    pub const fn has_get(&self) -> bool {
        self.get != 0
    }
    pub const fn has_wk(&self) -> bool {
        self.wk != 0
    }
}

#[derive(Debug, Clone, Copy)]
pub struct ModuleEntry {
    pub name: &'static str,
    pub module_path: &'static str,
    pub size: u32,
    pub arm64: Slots,
    pub x86: Slots,
}

#[derive(Debug, Clone, Copy)]
pub struct Block {
    pub base: u32,
    pub stride: u32,
    pub count: usize,
}

impl Block {
    pub const fn nth(&self, i: usize) -> u32 {
        self.base + (i as u32) * self.stride
    }

    pub const fn index_of(&self, addr: u32) -> Option<usize> {
        if addr < self.base || self.stride == 0 {
            return None;
        }
        let off = addr - self.base;
        if off % self.stride != 0 {
            return None;
        }
        let i = (off / self.stride) as usize;
        if i < self.count {
            Some(i)
        } else {
            None
        }
    }
}

pub const ARM64_ADD_MODULE: Block = Block {
    base: 0x49e520,
    stride: 212,
    count: ADD_MODULE_COUNT,
};
pub const ARM64_GET_MODULE: Block = Block {
    base: 0x49f9d4,
    stride: 432,
    count: GET_MODULE_COUNT,
};
pub const ARM64_GET_MODULE_WK: Block = Block {
    base: 0x4a20a4,
    stride: 644,
    count: GET_MODULE_WK_COUNT,
};

pub const X86_ADD_MODULE: Block = Block {
    base: 0x4694f0,
    stride: 160,
    count: ADD_MODULE_COUNT,
};
pub const X86_GET_MODULE: Block = Block {
    base: 0x46a490,
    stride: 368,
    count: GET_MODULE_COUNT,
};
pub const X86_GET_MODULE_WK: Block = Block {
    base: 0x46c5a0,
    stride: 544,
    count: GET_MODULE_WK_COUNT,
};

#[derive(Debug, Clone, Copy)]
pub struct RegistrationSite {
    pub what: &'static str,
    pub arm64: u32,
    pub x86: u32,
    pub count: usize,
}

pub const REGISTRATION_SITES: &[RegistrationSite] = &[
    RegistrationSite {
        what: "GraphwarGameClient::new",
        arm64: 0x409c70,
        x86: 0x517690,
        count: 22,
    },
    RegistrationSite {
        what: "graphwar_game_server::game_server_thread",
        arm64: 0x483574,
        x86: 0x4500c0,
        count: 20,
    },
    RegistrationSite {
        what: "GraphwarBackend::start_* (第 1 个单态化)",
        arm64: 0x407848,
        x86: 0x515590,
        count: 1,
    },
    RegistrationSite {
        what: "GraphwarBackend::start_* (第 2 个单态化)",
        arm64: 0x407b9c,
        x86: 0x5159a0,
        count: 1,
    },
];

pub const MODULES: &[ModuleEntry] = &[
    ModuleEntry {
        name: "GraphwarBanList",
        module_path: "graphwar_ban_list",
        size: 96,
        arm64: Slots { add: 0x49e79c, get: 0, wk: 0x4a3240 },
        x86: Slots { add: 0x4699f0, get: 0, wk: 0x46d260 },
    },
    ModuleEntry {
        name: "GraphwarClientConnectionHandler",
        module_path: "graphwar_client_connection_handler",
        size: 112,
        arm64: Slots { add: 0x49f758, get: 0x4a05a4, wk: 0 },
        x86: Slots { add: 0x469950, get: 0x46b180, wk: 0 },
    },
    ModuleEntry {
        name: "GraphwarColorManager",
        module_path: "graphwar_color_manager",
        size: 120,
        arm64: Slots { add: 0x49e6c8, get: 0x4a1684, wk: 0x4a20a4 },
        x86: Slots { add: 0x469590, get: 0x46b5d0, wk: 0x46dd00 },
    },
    ModuleEntry {
        name: "GraphwarComputerPlayerManager",
        module_path: "graphwar_computer_player_manager",
        size: 72,
        arm64: Slots { add: 0x49e5f4, get: 0x4a0e14, wk: 0x4a4660 },
        x86: Slots { add: 0x469e50, get: 0x46b460, wk: 0x46c5a0 },
    },
    ModuleEntry {
        name: "GraphwarEffectManager",
        module_path: "graphwar_effect_manager",
        size: 72,
        arm64: Slots { add: 0x49f0b8, get: 0x49f9d4, wk: 0x4a2328 },
        x86: Slots { add: 0x469630, get: 0x46a600, wk: 0x46cc00 },
    },
    ModuleEntry {
        name: "GraphwarEntityEffectManager",
        module_path: "graphwar_entity_effect_manager",
        size: 72,
        arm64: Slots { add: 0x49ebc0, get: 0, wk: 0x4a2830 },
        x86: Slots { add: 0x469d10, get: 0, wk: 0x46dae0 },
    },
    ModuleEntry {
        name: "GraphwarFunctionManager",
        module_path: "graphwar_function_manager",
        size: 32,
        arm64: Slots { add: 0x49ea18, get: 0x4a1834, wk: 0x4a39cc },
        x86: Slots { add: 0x469db0, get: 0x46bb90, wk: 0x46e9c0 },
    },
    ModuleEntry {
        name: "GraphwarGameRecorder",
        module_path: "graphwar_game_recorder",
        size: 56,
        arm64: Slots { add: 0x49f5b0, get: 0x4a19e4, wk: 0 },
        x86: Slots { add: 0x469c70, get: 0x46aea0, wk: 0 },
    },
    ModuleEntry {
        name: "GraphwarGameStateManager",
        module_path: "graphwar_game_state_manager",
        size: 296,
        arm64: Slots { add: 0x49ee3c, get: 0x4a0094, wk: 0x4a3748 },
        x86: Slots { add: 0x46a210, get: 0x46be70, wk: 0x46c7c0 },
    },
    ModuleEntry {
        name: "GraphwarGraphicsManager",
        module_path: "graphwar_graphics_manager",
        size: 168,
        arm64: Slots { add: 0x49e944, get: 0x49fb84, wk: 0x4a4dec },
        x86: Slots { add: 0x4698b0, get: 0x46a8e0, wk: 0x46d480 },
    },
    ModuleEntry {
        name: "GraphwarLifeManager",
        module_path: "graphwar_life_manager",
        size: 72,
        arm64: Slots { add: 0x49eaec, get: 0x4a1324, wk: 0x4a48e4 },
        x86: Slots { add: 0x469b30, get: 0x46c2c0, wk: 0x46d6a0 },
    },
    ModuleEntry {
        name: "GraphwarLocalPlayerManager",
        module_path: "graphwar_local_player_manager",
        size: 64,
        arm64: Slots { add: 0x49f334, get: 0x4a0c64, wk: 0 },
        x86: Slots { add: 0x4694f0, get: 0x46c430, wk: 0 },
    },
    ModuleEntry {
        name: "GraphwarModeManager",
        module_path: "graphwar_mode_manager",
        size: 32,
        arm64: Slots { add: 0x49e520, get: 0x4a0754, wk: 0x4a5070 },
        x86: Slots { add: 0x469a90, get: 0x46abc0, wk: 0x46e140 },
    },
    ModuleEntry {
        name: "GraphwarNameManager",
        module_path: "graphwar_name_manager",
        size: 72,
        arm64: Slots { add: 0x49ec94, get: 0x4a1174, wk: 0x4a3ed4 },
        x86: Slots { add: 0x46a2b0, get: 0x46ba20, wk: 0x46df20 },
    },
    ModuleEntry {
        name: "GraphwarObstacleManager",
        module_path: "graphwar_obstacle_manager",
        size: 80,
        arm64: Slots { add: 0x49f82c, get: 0x4a14d4, wk: 0x4a4b68 },
        x86: Slots { add: 0x46a3f0, get: 0x46bd00, wk: 0x46ebe0 },
    },
    ModuleEntry {
        name: "GraphwarPlanePosManager",
        module_path: "graphwar_plane_pos_manager",
        size: 24,
        arm64: Slots { add: 0x49efe4, get: 0x4a0904, wk: 0x4a25ac },
        x86: Slots { add: 0x46a0d0, get: 0x46ad30, wk: 0x46c9e0 },
    },
    ModuleEntry {
        name: "GraphwarPlayerManager",
        module_path: "graphwar_player_manager",
        size: 72,
        arm64: Slots { add: 0x49f260, get: 0x4a0244, wk: 0x4a3c50 },
        x86: Slots { add: 0x469f90, get: 0x46a490, wk: 0x46d8c0 },
    },
    ModuleEntry {
        name: "GraphwarRankManager",
        module_path: "graphwar_rank_manager",
        size: 72,
        arm64: Slots { add: 0x49ef10, get: 0x49fee4, wk: 0x4a2ab4 },
        x86: Slots { add: 0x469ef0, get: 0x46bfe0, wk: 0x46e360 },
    },
    ModuleEntry {
        name: "GraphwarServerConnectionHandler",
        module_path: "graphwar_server_connection_handler",
        size: 128,
        arm64: Slots { add: 0x49f684, get: 0x4a1ef4, wk: 0 },
        x86: Slots { add: 0x4696d0, get: 0x46b2f0, wk: 0 },
    },
    ModuleEntry {
        name: "GraphwarSoldierManager",
        module_path: "graphwar_soldier_manager",
        size: 72,
        arm64: Slots { add: 0x49f18c, get: 0x4a1b94, wk: 0x4a2d38 },
        x86: Slots { add: 0x46a170, get: 0x46a770, wk: 0x46e580 },
    },
    ModuleEntry {
        name: "GraphwarTargetManager",
        module_path: "graphwar_target_manager",
        size: 72,
        arm64: Slots { add: 0x49f408, get: 0x4a1d44, wk: 0x4a4158 },
        x86: Slots { add: 0x46a350, get: 0x46c150, wk: 0x46ee00 },
    },
    ModuleEntry {
        name: "GraphwarTeamManager",
        module_path: "graphwar_team_manager",
        size: 32,
        arm64: Slots { add: 0x49f4dc, get: 0x4a0fc4, wk: 0x4a43dc },
        x86: Slots { add: 0x469770, get: 0x46b8b0, wk: 0x46e7a0 },
    },
    ModuleEntry {
        name: "GraphwarTickHandler",
        module_path: "graphwar_tick_handler",
        size: 72,
        arm64: Slots { add: 0x49e870, get: 0x4a0ab4, wk: 0x4a34c4 },
        x86: Slots { add: 0x469810, get: 0x46aa50, wk: 0x46d040 },
    },
    ModuleEntry {
        name: "GraphwarTurnManager",
        module_path: "graphwar_turn_manager",
        size: 32,
        arm64: Slots { add: 0x49f900, get: 0x49fd34, wk: 0x4a2fbc },
        x86: Slots { add: 0x46a030, get: 0x46b740, wk: 0x46ce20 },
    },
    ModuleEntry {
        name: "FunctionHistoryRecorder",
        module_path: "function_history_recorder",
        size: 48,
        arm64: Slots { add: 0x49ed68, get: 0x4a03f4, wk: 0 },
        x86: Slots { add: 0x469bd0, get: 0x46b010, wk: 0 },
    },
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Arch {
    Arm64,
    X86,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Method {
    Add,
    Get,
    Wk,
}

pub fn find(name: &str) -> Option<&'static ModuleEntry> {
    MODULES.iter().find(|m| m.name == name)
}

pub fn find_by_module(module_path: &str) -> Option<&'static ModuleEntry> {
    MODULES.iter().find(|m| m.module_path == module_path)
}

pub const fn block_of(arch: Arch, method: Method) -> Block {
    match (arch, method) {
        (Arch::Arm64, Method::Add) => ARM64_ADD_MODULE,
        (Arch::Arm64, Method::Get) => ARM64_GET_MODULE,
        (Arch::Arm64, Method::Wk) => ARM64_GET_MODULE_WK,
        (Arch::X86, Method::Add) => X86_ADD_MODULE,
        (Arch::X86, Method::Get) => X86_GET_MODULE,
        (Arch::X86, Method::Wk) => X86_GET_MODULE_WK,
    }
}

pub fn addr_of(entry: &ModuleEntry, arch: Arch, method: Method) -> Option<u32> {
    let slots = match arch {
        Arch::Arm64 => entry.arm64,
        Arch::X86 => entry.x86,
    };
    match method {
        Method::Add => Some(slots.add),
        Method::Get => {
            if slots.has_get() {
                Some(slots.get)
            } else {
                None
            }
        }
        Method::Wk => {
            if slots.has_wk() {
                Some(slots.wk)
            } else {
                None
            }
        }
    }
}

pub fn slot_of(arch: Arch, addr: u32) -> Option<(&'static ModuleEntry, Method)> {
    for method in [Method::Add, Method::Get, Method::Wk] {
        if block_of(arch, method).index_of(addr).is_none() {
            continue;
        }
        if let Some(e) = MODULES
            .iter()
            .find(|m| addr_of(m, arch, method) == Some(addr))
        {
            return Some((e, method));
        }
    }
    None
}
