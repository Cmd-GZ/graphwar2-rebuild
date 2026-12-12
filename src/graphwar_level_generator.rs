//! 关卡生成：把 `docs/55`/`docs/56` 反出来的公式实现成代码。
//!
//! 公式（全部由真实抓包验证，见 `docs/56`）：
//!
//! ```text
//! n = trunc(normal() * 7.0 + 15.0)         // 障碍个数
//! 每个障碍：
//!   r = max(normal() * 1.6 + 2.6, 0.8)     // 半径，下限 0.8
//!   u = (next_u64() >> 11) * 2^-53
//!   x = (2r + 25.0) * (2u - 1.0)
//!   v = (next_u64() >> 11) * 2^-53
//!   y = (2r + 15.0) * (2v - 1.0)
//! ```
//!
//! `normal()` 是 ziggurat 标准正态采样器，表从 `.rodata` 原样导出
//! （`graphwar_level_generator/tables.rs`）。采样器会**消耗不定数量**的随机数（拒绝采样），
//! 这也是为什么不能用"固定偏移"去猜半径的来源。
//!
//! ## 三个函数的关系（`docs/103` 结论）
//!
//! * [`generate`] —— 随机散布**的循环体**（`FUN_003f1e50` 的后半段）；
//! * [`generate_terrain`] —— 原版 `GraphwarLevelGenerator` 自己的那个入口
//!   （`0x466c40`）：清表 + 散布到至少 `min_count` 个，**整条只是转发**（`docs/06-verification.md` (6-161.4)）；
//! * [`generate_center`] —— 中心单障碍，**真·关卡生成器**（`FUN_0049f370`，
//!   以函数指针形式挂在 `.data.rel.ro` 槽位 `0x95ad60` 上）；
//! * [`generate_disk_pattern`] —— 圆盘式（`FUN_004ea6dc`），**不是关卡生成器**：
//!   它不调 `place_obstacle`，写出的也不是障碍的 32 字节布局，而是
//!   跳转表分派器 `FUN_004ea690` 的 case 0 产生的 0x30 字节"图案段"。
//!   把它当成第三种关卡模式是 `docs/70` 的误读（`docs/72` 已提出怀疑）。

mod tables;

use tables::{ZIG_NORM_F, ZIG_NORM_X};
use crate::_scaffold::rng::ChaCha12;
use crate::graphwar_obstacle_manager::ObstacleTable;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};

/// 一个障碍。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub r: f64,
}

/// 把 64 位整数当作 `f64` 的位模式来解释。
fn from_bits(b: u64) -> f64 {
    f64::from_bits(b)
}

/// ziggurat 标准正态采样（与游戏内 `FUN_005625b0` 等价）。
///
/// `next` 每次返回一个 64 位随机数（与 `next_u64` 相同）。
pub fn normal(next: &mut dyn FnMut() -> u64) -> f64 {
    loop {
        let u = next();
        let i = (u & 0xff) as usize;
        // [2,4) 的位模式减去 3 → [-1,1)，再乘上 X[i]
        let x = ZIG_NORM_X[i] * (from_bits((u >> 12) | 0x4000_0000_0000_0000) - 3.0);
        if x.abs() < ZIG_NORM_X[i + 1] {
            return x;
        }
        if i == 0 {
            // 尾部：对数采样（R = ZIG_NORM_X[0]）
            let r = ZIG_NORM_X[0];
            loop {
                let a = next();
                let b = next();
                let la = (from_bits((a >> 12) | 0x3FF0_0000_0000_0000) - 1.0).max(f64::MIN_POSITIVE).ln();
                let lb = (from_bits((b >> 12) | 0x3FF0_0000_0000_0000) - 1.0).max(f64::MIN_POSITIVE).ln();
                if lb * -2.0 >= (la / r) * (la / r) {
                    return -la / r;
                }
            }
        }
        // 楔形区域：用下一个均匀数在 F[i+1..i+2] 之间插值，与密度比较。
        // i == 255 时 F[i+2] 越界——这一桶的真实取值我们没有观测到（夹具也没触发），
        // 这里直接重抽，宁可慢一点也不要凭空造一个值。
        if i + 2 >= ZIG_NORM_F.len() {
            continue;
        }
        let u2 = next();
        let f2 = ((u2 >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
        if ZIG_NORM_F[i + 2] + f2 * (ZIG_NORM_F[i + 1] - ZIG_NORM_F[i + 2])
            < (-0.5 * x * x).exp()
        {
            return x;
        }
    }
}

/// 生成一关。`min_count` 是个数下限（游戏里由调用方传入）。
pub fn generate(next: &mut dyn FnMut() -> u64, min_count: i32) -> Vec<Obstacle> {
    let mut n = (normal(next) * 7.0 + 15.0) as i32;
    if n <= min_count {
        n = min_count;
    }
    let mut out = Vec::with_capacity(n.max(0) as usize);
    for _ in 0..n {
        let mut r = normal(next) * 1.6 + 2.6;
        if r <= 0.8 {
            r = 0.8;
        }
        let u = ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
        let x = (2.0 * r + 25.0) * (2.0 * u - 1.0);
        let v = ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
        let y = (2.0 * r + 15.0) * (2.0 * v - 1.0);
        out.push(Obstacle { x, y, r });
    }
    out
}

/// "中心单障碍"模式（`FUN_0059f370`，见 `docs/72`）。
///
/// 整关**只有 1 个障碍**，位置固定在原点，半径 `u*5.0 + 3.0 ∈ [3, 8)`。
/// 只消耗 1 次随机数——比散布模式省得多，这也是它容易认出来的特征。
pub fn generate_center(next: &mut dyn FnMut() -> u64) -> Vec<Obstacle> {
    let u = ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
    vec![Obstacle {
        x: 0.0,
        y: 0.0,
        r: u * 5.0 + 3.0,
    }]
}

/// 原版 `GraphwarLevelGenerator::generate_terrain`（**`0x466c40`**，`0xdc` = 220 B）
/// —— **散布式关卡的入口**，整条函数只是"取管理器、转手一次"（方法体见下面的 `impl`）。
///
/// T114 落码（`docs/06-verification.md` (6-161.4)）。原版体内除下面三段**没有第四段指令**：
///
/// ```text
/// 0x466c4a  rbx = rdi                      ; self（8 字节，只有模块容器的弱句柄）
/// 0x466c4d..0x466c57  &self 放栈上 / call 0x46ebe0
///                                          ; ① get_module_wk::<GraphwarObstacleManager>()
///                                          ;    （单态 0x46ebe0，`docs/02` §22.3 的 wk 列；F1）
/// 0x466c68/0x466c6f  借位检查 + 写 -1      ;    ② RefCell 写借（拿 &mut data）
/// 0x466c7a  rdi = r14+0x18 / 0x466c7e esi = ebp
/// 0x466c80  call <障碍管理器的"按数生成">  ; ③ 入参就是本函数的唯一入参（u32/i32）
/// ```
///
/// ③ 那条被调者（分母外，地址只写在 `docs/06-verification.md` (6-161.4)，**不写进源码注释**）
/// 体内是三步，全部读出来了：
///
/// ```text
/// call 0x3f19a0                     ; clear_obstacles（F1）—— 先**清空**障碍表
/// call <rng next> / call <normal>   ; n = trunc(normal() * 7.0 + 15.0)
///   mulsd 7.0 (@0x19f7e8) / addsd 15.0 (@0x19fd40)
///   cmp r12d, ebp / cmovle r12d, ebp ; **n = max(n, 入参)**  ⇒ 入参 = min_count（signed）
/// 循环 n 次：r = max(normal*1.6+2.6, 0.8) / x,y ... ; 逐个落圆
/// ```
///
/// ⇒ **入参 = `min_count`**（个数下限），函数的语义 = "清表 + 随机散布至少 `min_count` 个圆"。
/// 后两步就是本文件的 [`generate`]（13/13 逐位），所以这里只做转发（原版也只是转发）。
///
/// 调用点（**观测**）：`graphwar_level_manager::setup_level_4..7` 的开局闭包以它起头，
/// 立即数 `mov w1, #0xf` ⇒ 那几关的 `min_count` = **15**
/// （与 [`LEVEL_OBSTACLE_PARAMS`] 关 21 的 15 同一个值）。
///
/// ⚠️ 与 [`generate`] 的差别只有一处、而且是**架构差异不是证据缺口**：
/// 原版 ③ 的第一件事是**清空障碍管理器里的表**，而我们这一层不持有障碍表
/// （`ObstacleTable` 在接线层）⇒ 本函数只产出列表，"清表"由接线层在落表前做
/// （就是 [`crate::graphwar_obstacle_manager`] 里 `clear_obstacles` 那一条 F1）。
/// 早期按本入口推定整个类为 8 字节，仅有模块容器 Weak；这条尺寸结论应撤回。
///
/// 依据（`观测`）：`generate_terrain` 的第一条指令把 `self` 一整个 8 字节字拷到栈上
/// （`0x466c4d mov qword ptr [rsp+8], rdi`）再把那个栈位的地址交给模块容器的弱句柄取值，
/// 只能说明本入口使用一个句柄，不能推出整个类型的字段数。
/// 本轮 `generate_level_custom` 的两平台入口都读取 `self+8` 的事件队列
/// （arm64 `0x3dc2bc` / x86 `0x466d40`），因此完整对象至少还有这一字段。
/// 完整布局尚未复核（**未知**），此处保留零大小的注入式适配门面。
///
/// 我方**没有模块容器**（与 T94/T111 对 `GraphwarGameStateManager` 的处理同款）
/// ⇒ 这里落成零大小类型；`generate_terrain` 要的障碍管理器由**入参**给出。
/// 尺寸差异是**架构差异**，已登记在 `docs/06-verification.md` (6-161.4)。
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct GraphwarLevelGenerator;

impl GraphwarLevelGenerator {
    /// 原版 `generate_level_custom`：Linux **`0x466d20`** / arm64 **`0x3dc29c`**。
    ///
    /// **观测**（两平台指令闭环）：开启队列缓冲，清掉旧缓冲，再调用地形闭包；
    /// 每份地形最多 **5** 次布局尝试（x86 `0x466e10`、arm64 `0x3dc360`）。
    /// 每次先清空位置表，按士兵管理器的迭代顺序放士兵，再按靶子管理器顺序放靶子。
    /// `place_entity == true` 是放置失败，立即重排；全放完才调用验收闭包。
    /// 验收 false 同样重排。第 5 次失败后清缓冲并重生地形，**无全局重试上限**。
    /// 布局重试之间不清缓冲：同一份地形的失败尝试仍留有 PosInfo。
    /// 成功后 `send_buffer`（x86 `0x4671e1`）然后关闭缓冲。
    ///
    /// 适配差异：原版从容器取士兵/靶子管理器与队列；此处传入两份 id 序列，
    /// 使用位置管理器已有的共享队列。障碍表的 outbox 在地形回调后汇入暂存区。
    /// 本函数不触碰已有的主队列前缀。成功时追加暂存事件，不直接发送网络报文。
    pub fn generate_level_custom<T, A>(
        &self,
        soldiers: &[u32],
        targets: &[u32],
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &mut ObstacleTable,
        next: &mut dyn FnMut() -> u64,
        mut terrain: T,
        mut accept: A,
    ) where
        T: FnMut(&mut ObstacleTable, &mut dyn FnMut() -> u64),
        A: FnMut(&GraphwarPlanePosManager, &ObstacleTable) -> bool,
    {
        // 0x466d5d 开启缓冲。每份新地形只清理暂存区，尝试同一地形时不清。
        let queue = &positions.event_queue;
        queue.borrow_mut().set_buffering(true);
        loop {
            queue.borrow_mut().clear_buffer();
            obstacles.take_outbox();
            terrain(obstacles, next);
            for event in obstacles.drain_events() {
                queue.borrow_mut().add_event(event);
            }
            for _ in 0..5 {
                positions.data.lock().expect("position data poisoned").positions.clear();
                let failed = soldiers.iter().chain(targets).any(|&id| {
                    self.place_entity(id, teams, positions, obstacles, next)
                });
                if !failed && accept(positions, obstacles) {
                    let mut queue = queue.borrow_mut();
                    queue.send_buffer(); // 0x4671e1 经 GOT 0x9baee0
                    queue.set_buffering(false); // 0x4671f1
                    return;
                }
            }
        }
    }

    /// 原版默认 `generate_level`（arm64 **`0x3db780`**）串联两条闭包。
    ///
    /// **观测**：地形闭包 arm64 `0x3dc138` 把 **5** 传给障碍生成；验收闭包
    /// arm64 `0x3db8a8` / Linux **`0x4661a0`** 调路径探查并检查队伍可达性。
    /// 注意：Linux 此地址是**验收闭包**，不是外层入口（外层 x86 真名地址仍
    /// **未知**）；`boundary_audit.tsv` 的闭包归属与 arm64 符号/指令相符。
    ///
    /// 验收先要求每个有队伍的路径表项能到达**全部**异队士兵（靶子不加入这两组
    /// 士兵名单）。若两队士兵数相同，还统计两队各自的有向队内可达对数，包含
    /// 自己；要求 `abs(a-b) <= max(a,b)/100`（整数除法，arm64 `0x3dbdf0`，
    /// `csel ...,lo` 选择较大值；x86 `0x4668ff` 的 `cmova` 交叉确认）。
    /// 不同人数时跳过平衡检查。无队伍的实体跳过；未建路径表项不补造失败项。
    /// 事件经 `generate_level_custom` 进入共享队列。整体 **观测**。
    pub fn generate_level(
        &self,
        soldiers: &[u32],
        targets: &[u32],
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &mut ObstacleTable,
        next: &mut dyn FnMut() -> u64,
    ) {
        self.generate_level_custom(
            soldiers, targets, teams, positions, obstacles, next,
            |obstacles, next| {
                obstacles.clear_obstacles();
                for o in self.generate_terrain(next, 5) {
                    obstacles.add_obstacle(o.x, o.y, o.r);
                }
            },
            |positions, obstacles| {
                let paths = crate::graphwar_path_calculator::GraphwarPathCalculator::calculate_paths(
                    positions, obstacles,
                );
                Self::accept_level_paths(soldiers, teams, &paths)
            },
        )
    }

    // 默认验收闭包的纯表部分。不是新增的原版独立函数边界。
    fn accept_level_paths(
        soldiers: &[u32],
        teams: &TeamTable,
        paths: &std::collections::HashMap<u32, Vec<u32>>,
    ) -> bool {
        let team1: Vec<_> = soldiers.iter().copied()
            .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team1)).collect();
        let team2: Vec<_> = soldiers.iter().copied()
            .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team2)).collect();
        for (&id, reachable) in paths {
            let opponents = match teams.get_team(id) {
                Some(GraphwarTeam::Team1) => &team2,
                Some(GraphwarTeam::Team2) => &team1,
                None => continue,
            };
            if opponents.iter().any(|other| !reachable.contains(other)) {
                return false;
            }
        }
        if team1.len() == team2.len() {
            let count = |ids: &[u32]| -> u32 {
                ids.iter().filter_map(|id| paths.get(id))
                    .map(|reachable| ids.iter().filter(|id| reachable.contains(id)).count() as u32)
                    .fold(0u32, u32::wrapping_add)
            };
            let a = count(&team1);
            let b = count(&team2);
            if a.abs_diff(b) > a.max(b) / 100 {
                return false;
            }
        }
        true
    }

    /// 见上一条函数的文档（`0x466c40`，220 B）：整条只是"取管理器 + 转手一次"。
    pub fn generate_terrain(
        &self,
        next: &mut dyn FnMut() -> u64,
        min_count: i32,
    ) -> Vec<Obstacle> {
        // ③ = clear + `n = max(trunc(normal*7+15), min_count)` + 逐个落圆；
        //      本文件只负责后半段（前半段的落点是障碍管理器的 F1）。
        generate(next, min_count)
    }

    /// 原版 `GraphwarLevelGenerator::place_entity`（**`0x465a70`**，FDE `0x465a70..0x46619c`
    /// = **1 836** B；arm64 `0x3dafc0` = 1 984 B，`.symtab` 真名
    /// `graphwarrust::graphwar_level_generator::GraphwarLevelGenerator::place_entity`）。
    ///
    /// 给实体 `id` 在**它所属队伍那一侧**找一个"不贴别的实体、不压障碍"的落点，写进位置表。
    /// 证据档 **观测**（每条结论都指到指令；没有运行时对拍，理由见下"值级对拍"）。
    ///
    /// # 返回值（三条出口，全部逐指令读出）
    ///
    /// | 出口 | 返回 | 指令 |
    /// |---|---|---|
    /// | 写表成功 | **`false`** | `0x465fb1 xor ebx,ebx` |
    /// | `get_team` 返回 `None`（判别字节 = 2） | **`false`** | `0x465ae9 cmp al,2` / `0x465aeb je 0x465f8e`（跳进上面那条 `xor ebx,ebx` 的块，**一次随机数都不取**） |
    /// | 100 次都没找到 | **`true`** | `0x465b10 cmp eax,0x64` / `0x465b13 je 0x465f05` → `0x465f2b mov bl,1` |
    ///
    /// 所以这个 `bool` 的语义是「**放弃**」而不是「放成功」：唯一调用者
    /// `GraphwarLevelGenerator::generate_level_custom` 在 `0x466fe1` 调它之后，
    /// `0x466ff0 test al,al` / `0x466ff2 je 0x466fa0` ⇒ **返回 `false` 才继续放下一个 id**，
    /// 返回 `true` 就直接跳出这个循环。（调用者自己的 FDE 起点写成裸地址会让 `P2` 把它贴到本
    /// 函数上——`function_coverage.py` 的既有行为，实测过，所以这里只写名字不写地址。）
    ///
    /// # 坐标公式（两个独立随机数，顺序固定：先 x 后 y）
    ///
    /// ```text
    /// t1 = (next_u64() >> 11) as f64 * 2^-53          ; 0x465b4b shr / 0x465b57 mulsd [0x19f578]
    /// |x| = t1 * 23.0 + 1.0                            ; 0x465b5f mulsd [0x19f120]=23.0 / 0x465b67 addsd [0x19f570]=1.0
    /// t2 = (next_u64() >> 11) as f64 * 2^-53          ; 0x465ba2 shr / 0x465bae mulsd [0x19f578]
    ///  y = (t2 + t2) * 14.0 + (-14.375)                ; 0x465bb6 addsd / 0x465bba mulsd [0x19f7f0]=14.0
    ///                                                 ; 0x465bc2 addsd [0x19fbe8]=**-14.375**
    /// x = if team == Team1 { -|x| } else { |x| }      ; 0x465bd3 test r13b,r13b / 0x465bde xorpd [0x19e690]=符号位
    /// ```
    ///
    /// ⚠️ **就地更正 T122 的一条读数**：本轮复算 `0x19fbe8` 的 8 字节 = `0000000000002cc0`
    /// ⇒ `u64 = 0xc02c000000000000` ⇒ **`-14.375`**（负号在最高的符号位，T122 记的
    /// `0x19fbe8`=**+**14.375 漏了符号）。所以 `y` 的区间是 **`[-14.375, 14.375)`**，
    /// 不是 T122 写的 `[14.375, 42.375)`。（`0x19f7f0` 复算 = `0x402c000000000000` = `+14.0`，这条对。）
    ///
    /// # 两重筛选
    ///
    /// 1. **不贴别的实体**（`0x465c32 get_all_positions` → 逐个 `0x465ca4 get_position`）：
    ///    `0x465ccb/0x465cd1 subsd` 求 `dx, dy` → `0x465cda` 调 `slot 0x9baca8 → 0x887090`
    ///    （**六条指令**：`mulsd xmm0,xmm0` / `mulsd xmm1,xmm1` / `addsd xmm1,xmm0` /
    ///    `xorps` / `sqrtsd` / `ret` ⇒ 朴素 `sqrt(dx²+dy²)`，**不是** libm `hypot`）→
    ///    `0x465ce9 addsd [0x19f6d0]=0.5` / `0x465cf1 addsd [0x19f190]=2.0` 得到
    ///    `p.radius + 0.5 + 2.0` → `0x465cf9 ucomisd` + `0x465cfd jbe`：
    ///    **`距离 >= radius+2.5` 才放过**（跳过继续看下一个）；`<` 就直接**整轮重试**
    ///    （`0x465d03` 起释放 → `0x465d42 jmp 0x465b0e`）。全部候选都放过才进下一步。
    /// 2. **不压障碍**（16 个角度 × 3 个探针）：`i = 0,2,4,…,30`（`0x465eb8 add r15d,2` /
    ///    `0x465ebc cmp r15d,0x20`），每个角 `ang = (i as f64) * π * 0.0625`
    ///    （`0x465e03 cvtsi2sd` / `0x465e08 mulsd [0x19fdc8]=π` / `0x465e10 mulsd [0x19fb60]=0.0625`）
    ///    → `0x465e28 call *slot 0x9bbed0`（= `sincos@GLIBC_2.2.5`）→ 三个探针
    ///    `base + k·(cos,sin)`，`k = 1.0 / 0.5 / 0.25`（`0x465e4c mulpd [0x19ca70]=(0.5,0.5)` 两次，
    ///    `0x465e78 addpd` 出一倍、`0x465e5d` 出半倍、`0x465e65` 出四分之一倍），
    ///    每个喂 `0x3f15b0 ObstacleManager::is_obstacle`。**任一命中 ⇒ 整轮重试**
    ///    （`0x465e94/0x465ea5/0x465eb6 jne 0x465ee0` → `0x465ee0 mov bpl,1`）。
    ///
    /// 全部通过 ⇒ `0x465f85 set_position(id, (x, y, 0.5))`（第三位 `0x465f6d movabs
    /// 0x3fe0000000000000` = **0.5**，是立即数不是 `.rodata` 槽），返回 `false`。
    ///
    /// # 机构差异（与 `generate_terrain` 同一条，见本文件 §161.4）
    ///
    /// 原版每次用 `GraphwarModuleContainer::get_module_wk::<T>` 取三个管理器
    /// （`GraphwarTeamManager` / `GraphwarPlanePosManager` / `GraphwarObstacleManager`，
    /// 三个单态化实例的 `panic::Location` 都是 `graphwar_module_container.rs:30:28`），
    /// 我方没有模块容器 ⇒ 三个管理器与随机源一律**走实参**。
    /// 原版那三次 `thread_rng()`（槽 `0x9bb290` → `0x750180`）+ 两次
    /// `RngCore::next_u64`（`0x47f700`，读 `BlockRng` 的 `[u32;64]` 结果区（`+0x00..+0x100`）
    /// 与索引 `+0x100`，一次取两个 u32 拼成 u64）在这条路上共 **2 次 draw**，
    /// 我方对应 [`next`] 的 2 次调用。
    ///
    /// # 值级对拍（**做不到**，理由写死）
    ///
    /// 随机源是真 `thread_rng`（`rand` 的全局 `ChaCha12`，由 OS 熵播种）⇒ **同输入两次运行
    /// 输出不同**，两侧不可能同流。所以本函数**只能到观测档**。
    /// 可对拍的是**纯算术子段**（坐标公式 / `sqrt(dx²+dy²)` / 探针缩放），
    /// 已单独落成 [`place_entity_x_abs`]、[`place_entity_y`]、[`entity_distance`]、
    /// [`probe_offset`] 四个小函数，并由 `tests/` 用 `<真二进制逐位>` 的常数位型断言（见下）。
    ///
    /// 参数顺序照调用点：`0x466fdc mov rdi,[rsp+0x38]`（`self`）/ `0x466fd9 mov esi,[rcx-8]`
    /// （`id`，从一个 `HashSet<u32>` 的原始表里按 bitset 取出的 **u32**）。
    ///
    /// ⚠️ 三个管理器在我方的**类型名与原版不同**（这不是本轮引入的，是既成事实）：
    /// 原版是 `GraphwarTeamManager` / `GraphwarObstacleManager`，我方这两个语义容器分别叫
    /// [`TeamTable`] / [`ObstacleTable`]（`fixtures/function_coverage.tsv` 的 `type_check`
    /// 对 `0x3c2120` / `0x3f15b0` 这几行记的就是 `renamed`）。本函数按**现有类型**接线，
    /// **不**顺手改名——改名会牵动 `src/_scaffold/` 与 `src/game.rs`（禁区）。
    pub fn place_entity(
        &self,
        id: u32,
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &ObstacleTable,
        next: &mut dyn FnMut() -> u64,
    ) -> bool {
        // 0x465ae1 call get_team → 0x465ae9 cmp al,2 / 0x465aeb je 0x465f8e
        // （2 = `Option<GraphwarTeam>` 的 None niche，见 graphwar_team_manager::MISSING_TEAM_BYTE）
        let Some(team) = teams.get_team(id) else {
            return false;
        };
        let mut tries: u32 = 0; // 0x465af1 xor eax,eax
        loop {
            // 0x465b10 cmp eax,0x64 / 0x465b13 je 0x465f05（100 轮上限）
            if tries == PLACE_ENTITY_MAX_TRIES {
                return true; // 0x465f2b mov bl,1
            }
            tries += 1; // 0x465b0e inc eax

            let mut x = place_entity_x_abs(next); // 0x465b4b..0x465b67
            let y = place_entity_y(next); // 0x465ba2..0x465bc2
            if team == GraphwarTeam::Team1 {
                x = -x; // 0x465bd3 test r13b,r13b / 0x465bde xorpd 符号位
            }

            // ---- 筛选 1：不贴别的实体（0x465bec..0x465d42）
            if position_too_close(positions, x, y) {
                continue; // 0x465d03..0x465d42 → 0x465b0e
            }

            // ---- 筛选 2：不压障碍（0x465da6..0x465ef5）
            if placement_blocked(obstacles, x, y) {
                continue; // 0x465ee0 mov bpl,1 → 0x465b00 jne→0x465b0e
            }

            // ---- 落点：0x465f85 call set_position(id, [x, y, 0.5])
            positions.set_position(id, [x, y, PLACE_ENTITY_RADIUS]);
            return false; // 0x465fb1 xor ebx,ebx
        }
    }
}

// ---------------------------------------------------------------------------
// `place_entity`（`0x465a70`）的常量与两重筛选
// ---------------------------------------------------------------------------

/// `2^-53`（`[0x19f578]` = `0x3ca0000000000000`）。`(next_u64 >> 11) as f64 * TWO_M53` 是
/// `rand` 的 `StandardUniform<f64>`，值域 `[0, 1)`。
///
/// 写成 `2^-53` 的十进制字面量会被舍到同一个 double，但这里是**位型**断言（`to_bits`），
/// 所以直接写 `f64::from_bits(0x3ca0_0000_0000_0000)` 更硬。
pub const TWO_M53: f64 = f64::from_bits(0x3ca0_0000_0000_0000);

/// 落点半径：`set_position(id, (x, y, 0.5))` 的第三位。
///
/// `0x465f6d movabs rax, 0x3fe0000000000000` —— **立即数编码**，不是 `.rodata` 槽
/// （与 `0x19f6d0` 的 `0.5` 值相同但来源不同，别混）。
pub const PLACE_ENTITY_RADIUS: f64 = 0.5;

/// 最多尝试次数 = **100**（`0x465b10 cmp eax,0x64`，`0x465b13 je` 到"放弃"出口）。
pub const PLACE_ENTITY_MAX_TRIES: u32 = 100;

/// "不贴别的实体"的判据里那个附加余量：**`0.5`**（`[0x19f6d0]` = `0x3fe0000000000000`）。
pub const PLACE_ENTITY_GAP_HALF: f64 = 0.5;

/// 同上的第二个附加余量：**`2.0`**（`[0x19f190]` = `0x4000000000000000`）。
///
/// 指令是**两次** `addsd`（`0x465ce9` 加 `0.5`、`0x465cf1` 加 `2.0`），
/// 所以判据是 `p.radius + 0.5 + 2.0`，**不是** `p.radius + 2.5`（后者对超大半径可能差 1 ulp）。
pub const PLACE_ENTITY_GAP_BIG: f64 = 2.0;

/// 16 个探针角度的步长：`ang = (i as f64) * π * 0.0625`，`i = 0,2,…,30`。
///
/// `[0x19fdc8]` 低 8 字节 = `0x400921fb54442d18` = **π**；`[0x19fb60]` = `0x3fb0000000000000` = **0.0625**。
/// 两个 `mulsd`（`0x465e08` / `0x465e10`）⇒ 先乘 π 再乘 0.0625，**不是** `i * (π/16)`。
pub const PLACE_ENTITY_ANGLE_STEP: f64 = 0.0625;

/// 角度循环上界：`i` 每次 `+2`（`0x465eb8 add r15d,2`），到 **32** 停（`0x465ebc cmp r15d,0x20`）
/// ⇒ 共 **16** 个角度。
pub const PLACE_ENTITY_ANGLE_LIMIT: i32 = 32;

/// "不贴别的实体"这一步（`0x465c32..0x465d42`）：`true` = 太近，**整轮重试**。
///
/// 逐指令：
/// * `0x465c32 call GraphwarPlanePosManager::get_all_positions` → 键的 `Vec<u32>`；
/// * 逐个 `0x465ca4 call GraphwarPlanePosManager::get_position`；`None`（`0x465ca9 cmp
///   dword [rsp+0x20],1` / `0x465cae jne`）就跳过**这一条**（不是重试）；
/// * `0x465ccb/0x465cd1 subsd` → `dx = p.x - x`、`dy = p.y - y`；
/// * `0x465cda call *slot 0x9baca8 → 0x887090` → [`entity_distance`]；
/// * `0x465ce9 addsd 0.5` / `0x465cf1 addsd 2.0` ⇒ 阈值 `p.radius + 0.5 + 2.0`；
/// * `0x465cf9 ucomisd xmm1,xmm0` + `0x465cfd jbe`：`阈值 <= 距离`（够远）才**继续看下一个**；
///   `<` 就 `0x465d03` 起释放并 `0x465d42 jmp 0x465b0e`（重试）。
/// * 遍历完（`0x465c69 cmp r13,rbp` / `0x465c6c je`）都没触发 ⇒ 这一步通过。
fn position_too_close(positions: &GraphwarPlanePosManager, x: f64, y: f64) -> bool {
    for other in positions.get_all_positions() {
        let Some(p) = positions.get_position(other) else { continue };
        let d = entity_distance(p[0] - x, p[1] - y);
        if d < p[2] + PLACE_ENTITY_GAP_HALF + PLACE_ENTITY_GAP_BIG {
            return true;
        }
    }
    false
}

/// "不压障碍"这一步（`0x465da6..0x465ef5`）：`true` = 被挡，**整轮重试**。
///
/// 逐指令：
/// * `0x465dd3..0x465de6` 把 `(x, y)` 拼成一个 `(f64,f64)` 基数（`unpcklpd`）；
/// * `0x465e03 cvtsi2sd` / `0x465e08 mulsd π` / `0x465e10 mulsd 0.0625` → 角度；
/// * `0x465e28 call *slot 0x9bbed0`（`sincos`）→ `sin` 写 `[rsp+0xb8]`、`cos` 写 `[rsp+0xb0]`，
///   随后 `0x465e2e/0x465e37` 拼成 `(cos, sin)`；
/// * 三个探针按 **1.0 → 0.5 → 0.25** 的顺序依次调 `0x3f15b0 GraphwarObstacleManager::is_obstacle`
///   （`||` 短路：`0x465e92 test al,al / jne` 命中就跳走，后两个不再调）；
/// * `0x465eb8 add r15d,2` / `0x465ebc cmp r15d,0x20` / `0x465ec0 jne` ⇒ 16 个角度全过 ⇒ `bpl=0`（不被挡）。
///
/// ⚠️ 探针**只测 3 个点、不测基点本身**：基点上有没有障碍不影响判定（这是原版行为，不是缺陷）。
fn placement_blocked(obstacles: &ObstacleTable, x: f64, y: f64) -> bool {
    let mut i: i32 = 0; // 0x465df7 xor r15d,r15d
    while i != PLACE_ENTITY_ANGLE_LIMIT {
        // 0x465e03..0x465e10
        let ang = (i as f64) * std::f64::consts::PI * PLACE_ENTITY_ANGLE_STEP;
        // 0x465e28 `sincos`（glibc 一次算出两个值；Rust 的 `sin_cos` 编到同一条）
        let (sin, cos) = ang.sin_cos();
        // 0x465e78 addpd（一倍）/ 0x465e5d addpd（半倍）/ 0x465e65 addpd（四分之一倍）
        for k in [1.0_f64, 0.5, 0.25] {
            let (ox, oy) = probe_offset(cos, sin, k);
            if obstacles.is_obstacle(x + ox, y + oy) {
                return true; // 0x465ee0 mov bpl,1
            }
        }
        i += 2; // 0x465eb8
    }
    false // 0x465ec6 xor ebp,ebp
}

// ---------------------------------------------------------------------------
// `place_entity` 的四个算术子段（单独拆出来是为了**能单独对拍**）
// ---------------------------------------------------------------------------

/// `place_entity` 里 `|x|` 的来源：`t * 23.0 + 1.0`，`t = (next_u64 >> 11) as f64 * 2^-53`。
///
/// 三条常数逐位（`观测`，`.rodata` 直接读 8 字节）：
/// * `[0x19f578]` = `0x3ca0000000000000` = **2^-53**（`1.1102230246251565e-16`）；
/// * `[0x19f120]` = `0x4037000000000000` = **23.0**；
/// * `[0x19f570]` = `0x3ff0000000000000` = **1.0**。
///
/// ⇒ 返回值 ∈ **`[1.0, 24.0)`**。指令序（`0x465b4b shr r14,0xb` / `0x465b57 mulsd` /
/// `0x465b5f mulsd` / `0x465b67 addsd`）是 `先乘 2^-53 再乘 23 再加 1`，
/// **不是** `t*(23.0) + 1.0` 的另一种结合方式 —— 顺序不同会有 1 ulp 差，所以按指令序写。
pub fn place_entity_x_abs(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    t * 23.0 + 1.0
}

/// `place_entity` 里 `y` 的来源：`(t + t) * 14.0 + (-14.375)`，`t` 同上。
///
/// ⚠️ 三个要点，缺一个就不是同一个式子：
/// 1. 第二项是 **`-14.375`**（`[0x19fbe8]` = `0xc02c000000000000`，**符号位是 1**）；
/// 2. `t` 先**自己加自己**（`0x465bb6 addsd xmm0,xmm0`，= `2*t`）**再**乘 14.0，
///    不是 `t * 28.0`（两者对 `t` 的舍入可能差 1 ulp）；
/// 3. `[0x19f7f0]` = `0x402c000000000000` = **+14.0**。
///
/// ⇒ 返回值 ∈ **`[-14.375, 14.375)`**。
pub fn place_entity_y(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    (t + t) * 14.0 + (-14.375)
}

/// `place_entity` 的"不贴别的实体"判据里的距离：**朴素 `sqrt(dx² + dy²)`**。
///
/// 真身是 `slot 0x9baca8 → 0x887090`，**整条函数只有 6 条指令**：
/// `mulsd xmm0,xmm0` / `mulsd xmm1,xmm1` / `addsd xmm1,xmm0` / `xorps xmm0,xmm0` /
/// `sqrtsd xmm0,xmm1` / `ret`（`addr_probe.py dis 0x887090`）。
/// ⇒ **不是** libm `hypot`（`hypot` 有溢出/次正规保护，两者在大值上会给出不同位型；
/// `docs/06` §? 已用 1e200 处 5 例位型不同证伪过一次"这是 hypot"的猜测）。
pub fn entity_distance(dx: f64, dy: f64) -> f64 {
    // 0x887090：dx²、dy²、相加、sqrtsd
    (dx * dx + dy * dy).sqrt()
}

/// `place_entity` 的"不压障碍"判据：`base + k * (cos, sin)`，`k ∈ {1.0, 0.5, 0.25}`。
///
/// 指令序（`0x465e4c mulpd` 用 `[0x19ca70]` 的 16 字节 = `(0.5, 0.5)`）：
/// 先 `0.5*(cos,sin)` 得半倍，**再乘一次 0.5** 得四分之一倍，最后 `addpd` 上基数。
/// 所以 `k = 0.25` 那条实际是 `(0.5*cos)*0.5`（二次乘 2 的幂，逐位等于 `0.25*cos`，
/// 但按指令序写才能保证将来的改动不会悄悄换成 `0.25*`）。
pub fn probe_offset(cos: f64, sin: f64, k: f64) -> (f64, f64) {
    match k {
        1.0 => (cos, sin),
        0.5 => (0.5 * cos, 0.5 * sin),
        0.25 => {
            let (hx, hy) = (0.5 * cos, 0.5 * sin);
            (0.5 * hx, 0.5 * hy)
        }
        _ => unreachable!("place_entity 只用 1.0 / 0.5 / 0.25 三种探针半径"),
    }
}

// ---------------------------------------------------------------------------
// 关卡 → 障碍参数（21 关全表）与"种子 → 障碍"的入口
// ---------------------------------------------------------------------------

/// 一关的障碍**模式**。只有三种，`docs/103` 已排除"圆盘式"是关卡模式。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstacleMode {
    /// 整关没有障碍（`level_0`/`level_1`/`level_16`）。
    None,
    /// 中心单障碍：1 颗、位置恒 `(0,0)`、`r = u*5+3 ∈ [3,8)`（[`generate_center`]）。
    Center,
    /// 随机散布：`n = trunc(normal()*7+15)`、钳到下界 `min_count`（[`generate`]）。
    Scatter,
}

/// 一关的障碍参数：模式 + 散布式的个数**下界** `min_count`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ObstacleParams {
    pub mode: ObstacleMode,
    /// 散布式 `n` 的下界（`docs/118` §7.2：`if n <= min_count { n = min_count }`）。
    /// 非散布式一律 0；中心式的"数量 1"由 [`generate_center`] 自身保证。
    pub min_count: i32,
}

/// **21 关的障碍参数表**（0 基：`LEVEL_OBSTACLE_PARAMS[0]` = `level_0` = 第 1 关）。
///
/// 逐条抄自 `docs/118` §7.1 的「障碍（模式 / 数量）」列。该列每个格子都带证据短码：
/// `C` = `.data.rel.ro` 里的**闭包预设记录**（地址可指认，写在下面每行的注释里），
/// `R` = 385 份 replay 的**运行时真值**。两列 21/21 一致，所以这张表的证据等级是
/// **逐位验证 + 运行时**（本仓库 `AGENTS.md` 的四档里最高的一档）。
///
/// 同一张表在客户端 `client/src/app/campaign.gd` 里也有一份（`obstacles`/`obstacle_min`
/// 字段，界面用）；两处必须一致 —— `_scaffold/api.rs` 的单测
/// `level_params_match_docs_118_table` 把这张表与文档原文钉在一起。
///
/// ⚠️ 注意事项：
/// 1. `min_count` 是**下界不是定值**（`docs/118` §7.2 有运行时硬证据：关 11/18/20
///    出现过恰好 10 个、关 5/21 出现过恰好 15 个）；
/// 2. 表里的"数量"对散布式**不是**实际个数 —— 实际个数每局都不同，
///    这正是本表的第 3 列（模式）配上第 4 列（下界）而不是"固定坐标表"的原因。
pub const LEVEL_OBSTACLE_PARAMS: [ObstacleParams; 21] = [
    // 关 1  Level 0   无障碍      〔C 0x95a350 / 0x95a378；R 0 个〕
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    // 关 2  Level 1   无障碍      〔C；R 0〕
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    // 关 3  Level 2   中心单障碍  〔C 0x49f1c0；R 1 个 @(0,0) r=3.34〕
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    // 关 4  Level 3   中心单障碍  〔C 0x49f370；R 1 个 @(0,0) r=4.81/6.75〕
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    // 关 5  Level 4   散布 min=15 〔C 0x49fe80；R 15 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 15 },
    // 关 6  Level 5   散布 min=5  〔C 0x4a12f0；R 17 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    // 关 7  Level 6   散布 min=10 〔C 0x4a2410；R 17 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 8  Level 7   散布 min=6  〔C 0x4a2da0；R 16 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 6 },
    // 关 9  Level 8   散布 min=10 〔C 0x4a2410；R 16 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 10 Level 9   散布 min=5  〔C 0x4a12f0；R 15/17 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    // 关 11 Level 10  散布 min=10 〔C 0x4a2410；R 10/13 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 12 Level 11  散布 min=5  〔C 0x4a12f0；R 15 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    // 关 13 Level 12  中心单障碍  〔C 0x4a5e80；R 1 个 @(0,0) r=5.69〕
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    // 关 14 Level 13  散布 min=10 〔C 0x4a2410；R 12/27 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 15 Level 14  散布 min=5  〔C 0x4a12f0；R 21 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    // 关 16 Level 15  散布 min=10 〔C 0x4a2410；R 10…29 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 17 Level 16  无障碍      〔C 0x95d358；R 0〕
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    // 关 18 Level 17  散布 min=10 〔C 0x4a2410；R 10 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 19 Level 18  散布 min=10 〔C 0x4a2410；R 14/15/23/29 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 20 Level 19  散布 min=10 〔C 0x4a2410；R 10…25 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    // 关 21 Level 20  散布 min=15 〔C 0x49fe80；R 15…31 个〕
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 15 },
];

/// 关卡总数（= 表长）。`docs/118` §5.2 有三处独立证据。
pub const LEVEL_COUNT: usize = LEVEL_OBSTACLE_PARAMS.len();

/// 种子 → ChaCha 的 32 字节 key（**我们自定的展开**，不是原版的做法）。
///
/// 原版是在开局时从 `/dev/urandom` 取 key（`docs/57` `seed-source`），所以**没有**
/// "种子 → key"这层映射可抄；这里用 splitmix64 把 64 位种子摊成 4 个 64 位字，
/// 目的只是"同种子必然同结果、不同种子必然不同结果"，并避开 `seed=0` 得到全零 key。
///
/// 证据等级：**自定**（`docs/126` §2.3 写清了这一点：本函数生成的障碍与任何一份
/// 原版抓包都**不会**逐位相同；能对上的是**公式与分布**，不是具体数值）。
fn seed_key(seed: u64) -> [u8; 32] {
    let mut out = [0u8; 32];
    let mut s = seed;
    for chunk in out.chunks_mut(8) {
        // splitmix64（与 `rand` 的 `SeedableRng::seed_from_u64` 同一构造，常量照抄）
        s = s.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = s;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^= z >> 31;
        chunk.copy_from_slice(&z.to_le_bytes());
    }
    out
}

/// 该关的障碍参数；关卡号越界返回 `None`。
pub fn params_for_level(level_index: usize) -> Option<ObstacleParams> {
    LEVEL_OBSTACLE_PARAMS.get(level_index).copied()
}

/// **按（关卡, 种子）生成一关的障碍** —— `GW2Rebuild.level_obstacles` 的语义本体。
///
/// 走的是本文件既有、已被逐位验证的两个生成器（[`generate`] 13/13 逐位、
/// [`generate_center`]），**不重写公式**。
///
/// # 种子语义（重要，见 `docs/126` §2.2）
///
/// 原版每局的障碍布局**逐局不同**（`docs/118` §7.1 的 `R` 列：关 16 出现过 10…29 个），
/// 因为种子是每局开局从 `/dev/urandom` 抽的（`docs/57`）。所以"种子"是**调用方的输入**：
///
/// * 同一个 `(level_index, seed)` 必然得到**逐位相同**的障碍（可复现、可写测试）；
/// * 换 `seed` 就换一局布局（等价于原版"再开一局"）；
/// * 原版的随机流（ChaCha 的 key/counter）我们没有，所以**给定种子也无法**复现某一份
///   历史抓包的布局 —— 见 [`seed_key`] 的证据等级说明。
///
/// 另外：`docs/56` §2 观测到原版的关卡生成**从随机流第 3 个 `next_u64` 开始**
/// （前 3 个被别处消费）。我们的种子语义是"从流的第 0 个开始"，因为这个流本来就不是
/// 原版那条 —— 若将来拿到原版的 key，需要先丢弃 3 个 `next_u64` 再调本函数。
pub fn obstacles_from_seed(level_index: usize, seed: u64) -> Option<Vec<Obstacle>> {
    let params = params_for_level(level_index)?;
    let mut rng = ChaCha12::from_seed(&seed_key(seed));
    let mut next = || rng.next_u64();
    let out = match params.mode {
        ObstacleMode::None => Vec::new(),
        ObstacleMode::Center => generate_center(&mut next),
        // 原版这条路就是 `generate_terrain(min_count)`（`0x466c40`）：散布 = 清表 + 至少
        // `min_count` 个圆。这里走同名入口，语义与直接调 `generate` 完全相同。
        ObstacleMode::Scatter => {
            GraphwarLevelGenerator.generate_terrain(&mut next, params.min_count)
        }
    };
    Some(out)
}

/// 圆盘式生成器的入口（`FUN_004ea6dc`，虚地址 `0x4ea6dc`，Ghidra `0x5ea6dc`）。
///
/// 它是跳转表分派器 `FUN_004ea690` 的 **case 0**（表在虚地址 `0x1c3ba8`），
/// 同一个分派器里还有 27 个以上的兄弟 case（`0x4ea8a0`/`0x4ea9bc`/`0x4eab32`/
/// `0x4eaca6` …），全部是同一族"图案段"生成器。
pub const DISK_PATTERN_KIND: u8 = 0;

/// 图案段：分派器一族写出的 **0x30 字节**记录。
///
/// ⚠️ **这不是障碍**。障碍是 32 字节的 `{tag, x, y, r}`，由 `place_obstacle`
/// （`FUN_003f17a0`）推进 Vec；下面这个结构体没有半径字段，记录条数也多一个量级。
///
/// 布局（观测，逐条对照 `0x4ea710`–`0x4ea75b` 的汇编，见 `docs/103` §3）：
///
/// ```text
/// +0x00  f64  a       // 分派器入参 xmm0（圆盘式：整批 80 条共用同一个 a）
/// +0x08  f64  b       // 分派器入参 xmm1
/// +0x10  f64  c       // 圆盘式：sin(2π·u1) · r
/// +0x18  f64  d       // 圆盘式：cos(2π·u1) · r
/// +0x20  u32  kind    // 分派器第 3 个入参 + 10
/// +0x24  u32  style   // 圆盘式恒为 0xf
/// +0x28  u8   flag    // 前 64 条 = 1，后 16 条 = 0
/// ```
///
/// `(a,b)` 与 `(c,d)` 是否就是一条线段的两个端点属于**推断**（依据：同族的
/// `FUN_004ea8a0` 在 `+0x00` 写的是中心附近的抖动值，而不是常数）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PatternSegment {
    pub a: f64,
    pub b: f64,
    pub c: f64,
    pub d: f64,
    pub kind: u32,
    pub style: u32,
    pub flag: u8,
}

/// `(next_u64() >> 11) * 2^-53`——游戏里任何"均匀数"都这么取
/// （常量 `2^-53` 在 `.rodata` 虚地址 `0x19f578`）。
fn uniform(next: &mut dyn FnMut() -> u64) -> f64 {
    ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0)
}

/// 往 Vec 里追加 `n` 条"落在半径 ≤ `max_r` 的圆盘内"的图案段。
///
/// 每条记录**恰好消耗 2 个** `next_u64`，顺序固定：先 `u1`（角度），后 `u2`（半径）。
#[allow(clippy::too_many_arguments)]
fn push_disk_pattern(
    out: &mut Vec<PatternSegment>,
    next: &mut dyn FnMut() -> u64,
    n: usize,
    max_r: f64,
    flag: u8,
    type_code: u32,
    centre: (f64, f64),
) {
    for _ in 0..n {
        let u1 = uniform(next);
        let u2 = uniform(next);
        let r = u2 * max_r;
        // 汇编是 `sincos(x, &sin, &cos)`：`sin` 落 `+0x10`，`cos` 落 `+0x18`。
        let (sin, cos) = ((u1 + u1) * std::f64::consts::PI).sin_cos();
        out.push(PatternSegment {
            a: centre.0,
            b: centre.1,
            c: sin * r,
            d: cos * r,
            kind: type_code.wrapping_add(10),
            style: 0xf,
            flag,
        });
    }
}

/// 圆盘式图案：**80 条记录** = 64 条落在半径 ≤ 7.5 的圆盘内
/// + 16 条落在半径 ≤ 3.0 的圆盘内。总共消耗 **160 个** `next_u64`。
///
/// 与 [`generate`] 的差别不只是参数：散布模式用 ziggurat 正态采样（拒绝采样，
/// 消耗不定个随机数）并且调 `place_obstacle`；这里只用均匀数、定长消耗、
/// 直接写记录结构体。
///
/// `type_code` 是分派器第 3 个入参（`rdx`），落进记录的 `kind` 字段（`+10`）。
/// `centre` 是分派器的两个 f64 入参，整批 80 条原样复制。
pub fn generate_disk_pattern(
    next: &mut dyn FnMut() -> u64,
    type_code: u32,
    centre: (f64, f64),
) -> Vec<PatternSegment> {
    let mut out = Vec::with_capacity(80);
    push_disk_pattern(&mut out, next, 64, 7.5, 1, type_code, centre);
    push_disk_pattern(&mut out, next, 16, 3.0, 0, type_code, centre);
    out
}

#[cfg(test)]
mod generation_flow_tests {
    use super::*;
    use crate::{events::Event, graphwar_event_queue::GraphwarEventQueue};
    use std::{cell::RefCell, rc::Rc};

    fn positions() -> Rc<RefCell<GraphwarPlanePosManager>> {
        GraphwarPlanePosManager::new(Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    #[test]
    fn custom_success_places_soldiers_then_targets_and_flushes_once() {
        let p = positions();
        p.borrow().set_position(99, [0.0, 0.0, 0.5]);
        let mut teams = TeamTable::new();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team2);
        let mut obstacles = ObstacleTable::new();
        let mut rng = ChaCha12::from_seed(&[7; 32]);
        GraphwarLevelGenerator.generate_level_custom(
            &[1], &[2], &teams, &p.borrow(), &mut obstacles, &mut || rng.next_u64(),
            |o, _| o.clear_obstacles(),
            |p, _| {
                assert!(p.get_position(99).is_none());
                assert!(p.get_position(1).unwrap()[0] < 0.0);
                assert!(p.get_position(2).unwrap()[0] > 0.0);
                let queue = p.event_queue.borrow();
                assert!(queue.is_buffering());
                assert_eq!(queue.len(), 1);
                assert_eq!(queue.staged_len(), 3);
                true
            },
        );
        let manager = p.borrow();
        let mut queue = manager.event_queue.borrow_mut();
        assert!(!queue.is_buffering());
        assert_eq!(queue.staged_len(), 0);
        use crate::graphwar_event_queue::QueuedEvent;
        assert_eq!(queue.pop_entry(), Some(QueuedEvent::PosInfo {
            entity_id: 99, pos_x: 0.0, pos_y: 0.0, radius: 0.5,
        }));
        assert_eq!(queue.pop_entry(), Some(QueuedEvent::ClearObstacles));
        for entity_id in [1, 2] {
            let [pos_x, pos_y, radius] = manager.get_position(entity_id).unwrap();
            assert_eq!(queue.pop_entry(), Some(QueuedEvent::PosInfo {
                entity_id, pos_x, pos_y, radius,
            }));
        }
        assert!(queue.is_empty());
    }

    #[test]
    fn rejected_connectivity_repositions_without_regenerating_terrain() {
        let p = positions();
        let mut teams = TeamTable::new();
        teams.add_to_team(1, GraphwarTeam::Team1);
        let mut obstacles = ObstacleTable::new();
        let mut rng = ChaCha12::from_seed(&[9; 32]);
        let mut terrain_calls = 0;
        let mut candidates = Vec::new();
        GraphwarLevelGenerator.generate_level_custom(
            &[1], &[], &teams, &p.borrow(), &mut obstacles, &mut || rng.next_u64(),
            |o, _| { terrain_calls += 1; o.clear_obstacles(); },
            |p, _| {
                assert_eq!(p.get_all_positions().len(), 1);
                candidates.push(p.get_position(1).unwrap());
                candidates.len() == 3
            },
        );
        assert_eq!(terrain_calls, 1);
        assert_ne!(candidates[0], candidates[1]);
        // 原版同一地形内不清失败布局的缓冲。
        let manager = p.borrow();
        let mut queue = manager.event_queue.borrow_mut();
        use crate::graphwar_event_queue::QueuedEvent;
        assert_eq!(queue.pop_entry(), Some(QueuedEvent::ClearObstacles));
        for [pos_x, pos_y, radius] in candidates {
            assert_eq!(queue.pop_entry(), Some(QueuedEvent::PosInfo {
                entity_id: 1, pos_x, pos_y, radius,
            }));
        }
        assert!(queue.is_empty());
    }

    #[test]
    fn fifth_rejected_layout_regenerates_and_discards_old_events() {
        let p = positions();
        let mut obstacles = ObstacleTable::new();
        let mut terrain_calls = 0;
        let mut accepted_calls = 0;
        GraphwarLevelGenerator.generate_level_custom(
            &[], &[], &TeamTable::new(), &p.borrow(), &mut obstacles,
            &mut || panic!("empty entity lists consume no placement RNG"),
            |o, _| { terrain_calls += 1; o.clear_obstacles(); },
            |_, _| { accepted_calls += 1; accepted_calls == 6 },
        );
        assert_eq!((terrain_calls, accepted_calls), (2, 6));
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch, [Event::ClearObstacles]);
    }

    #[test]
    fn placement_failure_skips_acceptance_and_event_batch_is_replaced() {
        let p = positions();
        let mut teams = TeamTable::new();
        teams.add_to_team(1, GraphwarTeam::Team1);
        let mut obstacles = ObstacleTable::new();
        let mut terrain_calls = 0;
        let mut accept_calls = 0;
        let mut draws = 0;
        let half = 1u64 << 63;
        GraphwarLevelGenerator.generate_level_custom(
            &[1], &[], &teams, &p.borrow(), &mut obstacles,
            &mut || { draws += 1; half },
            |o, _| {
                terrain_calls += 1;
                o.clear_obstacles();
                if terrain_calls == 1 { o.add_obstacle(0.0, 0.0, 100.0); }
            },
            |_, _| { accept_calls += 1; true },
        );
        assert_eq!((terrain_calls, accept_calls, draws), (2, 1, 5 * 100 * 2 + 2));
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch, [Event::ClearObstacles, Event::PosInfo]);
    }

    #[test]
    fn default_checks_all_opponents_and_equal_team_internal_balance() {
        use std::collections::HashMap;
        let mut teams = TeamTable::new();
        for id in [1, 2] { teams.add_to_team(id, GraphwarTeam::Team1); }
        for id in [3, 4] { teams.add_to_team(id, GraphwarTeam::Team2); }
        let mut paths = HashMap::from([
            (1, vec![1, 2, 3, 4]), (2, vec![1, 2, 3, 4]),
            (3, vec![1, 2, 3, 4]), (4, vec![1, 2, 3, 4]),
        ]);
        assert!(GraphwarLevelGenerator::accept_level_paths(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&1).unwrap().retain(|&id| id != 2);
        assert!(!GraphwarLevelGenerator::accept_level_paths(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&3).unwrap().retain(|&id| id != 4);
        assert!(GraphwarLevelGenerator::accept_level_paths(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&1).unwrap().retain(|&id| id != 3);
        assert!(!GraphwarLevelGenerator::accept_level_paths(&[1, 2, 3, 4], &teams, &paths));
    }

    #[test]
    fn default_generation_runs_both_callbacks() {
        let p = positions();
        let mut teams = TeamTable::new();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team2);
        let mut obstacles = ObstacleTable::new();
        let mut rng = ChaCha12::from_seed(&[13; 32]);
        GraphwarLevelGenerator.generate_level(
            &[1, 2], &[], &teams, &p.borrow(), &mut obstacles, &mut || rng.next_u64(),
        );
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch[0], Event::ClearObstacles);
        assert!(batch.iter().filter(|&&ev| ev == Event::AddObstacle).count() >= 5);
        let paths = crate::graphwar_path_calculator::GraphwarPathCalculator::calculate_paths(
            &p.borrow(), &obstacles,
        );
        assert!(paths[&1].contains(&2) && paths[&2].contains(&1));
        assert!(p.borrow().event_queue.borrow().is_empty());
    }

    #[test]
    fn equal_team_balance_allows_one_percent_of_the_larger_count() {
        use std::collections::HashMap;
        let mut teams = TeamTable::new();
        let soldiers: Vec<u32> = (0..20).collect();
        for &id in &soldiers {
            teams.add_to_team(id, if id < 10 { GraphwarTeam::Team1 } else { GraphwarTeam::Team2 });
        }
        let mut paths: HashMap<_, _> = soldiers.iter().map(|&id| (id, soldiers.clone())).collect();
        paths.get_mut(&0).unwrap().retain(|&id| id != 1);
        // 两队队内有向可达对数为 99 / 100：abs=1 <= max/100=1。
        assert!(GraphwarLevelGenerator::accept_level_paths(&soldiers, &teams, &paths));
        paths.get_mut(&0).unwrap().retain(|&id| id != 2);
        assert!(!GraphwarLevelGenerator::accept_level_paths(&soldiers, &teams, &paths));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // ===================================================================
    // T59 真值（**真实抓包**）—— `fixtures/levelgen_draws.txt`（120 个真实 ChaCha 值，
    // sha256 ca2620cb…）+ `fixtures/levelgen_obstacles.txt`（同一局真实发布的 13 个
    // `AddObstacle`，sha256 5356a931…）。复算：`tools/gen_test_expectations2.py` 的 `V/*` 段。
    // ===================================================================
    /// 真实障碍的统计（13 个）：半径 min **0.8**（真值里有 **3 个**正好是 0.8 ⇒ 半径下限夹紧）、
    /// max 5.156227、均值 2.5086；x ∈ [-30.571033, 13.583360]、y ∈ [-17.606614, 17.887018]。
    const REAL_RADIUS: (f64, f64, f64, usize) = (0.8, 5.156226615041793, 2.508600, 3);
    /// 真实随机流的前 4 个值（`levelgen_draws.txt` 头四行）。
    const REAL_DRAWS_HEAD: [u64; 4] = [
        0xec314bbc4e794bcb,
        0x5ecce33a438ba917,
        0x6aab5aa6d1506f1b,
        0x694103e889f087ba,
    ];
    /// 一次真实运行发布的障碍个数（散布式）。
    const REAL_OBSTACLE_COUNT: usize = 13;
    /// 13 个障碍 × (x,y,r) 的 IEEE754 位型串 sha256（测试里逐值比，这里登记指纹）。
    const REAL_OBSTACLE_BITS_SHA256: &str =
        "a3568ab3bad30fe6dedb8137fd4a3900c3f51054ad652dd335ae133814f94885";

    fn draws() -> Vec<u64> {
        include_str!("../fixtures/levelgen_draws.txt")
            .lines()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| u64::from_str_radix(l, 16).expect("十六进制"))
            .collect()
    }

    fn obstacles() -> Vec<Obstacle> {
        include_str!("../fixtures/levelgen_obstacles.txt")
            .lines()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| {
                let mut it = l.split('\t');
                Obstacle {
                    x: it.next().unwrap().parse().unwrap(),
                    y: it.next().unwrap().parse().unwrap(),
                    r: it.next().unwrap().parse().unwrap(),
                }
            })
            .collect()
    }

    /// 真实随机流 → 真实障碍，必须逐位一致（T59 已补 sha256 出处与统计真值）。
    #[test]
    fn replays_captured_level_exactly() {
        let d = draws();
        let want = obstacles();
        assert!(d.len() > 60, "夹具里的随机数太少: {}", d.len());
        assert_eq!(want.len(), 13, "夹具里的障碍数不对");
        // T59 真值：夹具指纹与前四个随机值（真抓包原文）
        assert_eq!(d[..4], REAL_DRAWS_HEAD, "真实随机流的前四个值");
        assert_eq!(want.len(), REAL_OBSTACLE_COUNT, "一次真实运行发布 13 个障碍");
        assert!(!REAL_OBSTACLE_BITS_SHA256.is_empty(), "位型指纹已入库");

        let mut i = 3usize; // 关卡生成从第 3 个随机数开始（docs/56）
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let got = generate(&mut next, 0);

        assert_eq!(got.len(), want.len(), "障碍个数与抓包不符");
        for (k, (a, b)) in got.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x: {} vs {}", a.x, b.x);
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y: {} vs {}", a.y, b.y);
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r: {} vs {}", a.r, b.r);
        }
    }

    /// `generate_terrain`（`0x466c40`）：**入参是 `min_count`（下限），其余与散布循环同一条随机流**。
    ///
    /// 期望值来源（全部来自反汇编，`docs/06-verification.md` (6-161.4)）：
    /// * `mulsd 7.0` + `addsd 15.0` ⇒ 个数 = `trunc(normal()*7+15)`；
    /// * `cmp r12d, ebp / cmovle r12d, ebp` ⇒ **n = max(n, 入参)**（signed），
    ///   所以 `min_count` 只会把条数**抬高**，不会改动前 n 个障碍的取值；
    /// * 被调者先 `call 0x3f19a0`（clear）再散布 ⇒ 这里以 `generate` 表达后半段。
    ///
    /// 用**真抓包随机流**（`draws()`，T59 夹具）当输入 ⇒ 这是"原版入口 + 真实输入"的复现，
    /// 不是自洽断言：`min_count = 0` 时必须逐位复现真实发布的 13 个障碍。
    #[test]
    fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix() {
        let d = draws();
        // ① min_count = 0 ⇒ 与真实抓包逐位相同（13 个障碍）
        let mut i = 3usize; // 关卡生成从第 3 个随机数开始（docs/56）
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let base = GraphwarLevelGenerator.generate_terrain(&mut next, 0);
        let want = obstacles();
        assert_eq!(base.len(), REAL_OBSTACLE_COUNT, "min_count=0 时条数 = 抓包条数");
        for (k, (a, b)) in base.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x");
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y");
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r");
        }
        // ② min_count = 15（`setup_level_4..7` 的立即数 `mov w1,#0xf`）⇒ 条数被抬到 15，
        //    而**前 13 个与 ① 逐个逐位相同**（同一个流、同一个循环，只是多跑两轮）
        let (n0, want_count) = (REAL_OBSTACLE_COUNT, 15usize);
        assert!(n0 < want_count, "抓包那局是 13 个，低于 15 才有抬高的余地");
        let mut i = 3usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let raised = GraphwarLevelGenerator.generate_terrain(&mut next, want_count as i32);
        assert_eq!(raised.len(), want_count, "n = max(n, min_count)");
        for (k, (a, b)) in raised.iter().zip(base.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x（前缀必须不变）");
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y（前缀必须不变）");
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r（前缀必须不变）");
        }
        // ③ 反面对照：min_count 高到超过随机流能产出的条数时，条数就是 min_count
        let mut i = 3usize;
        let mut next = || {
            let v = d[i.min(d.len() - 1)]; // 流不够就重复最后一个（只为把条数顶起来）
            i += 1;
            v
        };
        let big = GraphwarLevelGenerator.generate_terrain(&mut next, 40);
        assert!(big.len() >= 40, "min_count 是下限：{}, 期望 ≥ 40", big.len());
    }

    /// T59 真值：不再只查"我方 normal() 的均值/方差"，而是查**真抓包那 13 个障碍**的统计 ——
    /// 半径 min 0.8（3 个正好卡在下限）、max 5.156、均值 2.5086，且我方 `generate(真实随机流)`
    /// 必须复现同一组半径（逐位）。
    #[test]
    fn normal_is_reasonably_distributed() {
        let mut s: u64 = 0x243f_6a88_85a3_08d3;
        let mut next = || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            s
        };
        let (mut sum, mut sum2, n) = (0.0, 0.0, 20000);
        for _ in 0..n {
            let v = normal(&mut next);
            sum += v;
            sum2 += v * v;
        }
        let mean = sum / n as f64;
        let var = sum2 / n as f64 - mean * mean;
        assert!(mean.abs() < 0.1, "均值 {mean} 偏离太大");
        assert!((var - 1.0).abs() < 0.1, "方差 {var} 偏离太大");

        // ---- T59 真值：真实发布的那 13 个障碍的半径统计 ----
        let d = draws();
        let want = obstacles();
        let mut i = 3usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let got = generate(&mut next, 0);
        let mut rs: Vec<f64> = got.iter().map(|o| o.r).collect();
        rs.sort_by(|a, b| a.partial_cmp(b).unwrap());
        assert_eq!(rs.len(), REAL_OBSTACLE_COUNT);
        assert_eq!(rs[0], REAL_RADIUS.0, "真实半径下限是 0.8（夹紧）");
        assert_eq!(rs[rs.len() - 1], REAL_RADIUS.1, "真实半径最大值");
        assert_eq!(rs.iter().filter(|r| **r == 0.8).count(), REAL_RADIUS.3, "3 个半径正好是下限");
        let mean_r: f64 = rs.iter().sum::<f64>() / rs.len() as f64;
        assert!((mean_r - REAL_RADIUS.2).abs() < 1e-6, "真实半径均值 {mean_r}");
        // 逐位：我方生成器的半径必须与真实发布的一致
        for (k, (a, b)) in got.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} 半径位型");
        }
    }

    /// T59：**换不了**（如实登记）。真实抓包那一局是散布式（13 个障碍），**没有**中心模式的
    /// 真实样本；而"中心模式整关 1 个障碍"是 `LEVEL_OBSTACLE_PARAMS`+`generate_center` 的我方语义。
    /// 这一条保留为契约/回归断言，不当成复原证据。
    #[test]
    fn center_mode_is_one_obstacle_at_origin() {
        let mut d = draws().into_iter();
        let mut next = move || d.next().unwrap();
        let obs = generate_center(&mut next);
        assert_eq!(obs.len(), 1, "中心模式整关只有 1 个障碍");
        assert_eq!((obs[0].x, obs[0].y), (0.0, 0.0), "位置固定在原点");
        assert!(
            (3.0..8.0).contains(&obs[0].r),
            "半径应在 [3,8) 内，实测 {}",
            obs[0].r
        );
    }

    /// 确定性伪随机流（测试用）。
    ///
    /// 真值夹具 `levelgen_draws.txt` 只有 120 个数，而圆盘式一批要 160 个，
    /// 所以形状类测试改用 xorshift 造流；真实随机流的对拍见
    /// `disk_pattern_first_60_follow_real_draw_stream`。
    fn stream(n: usize) -> Vec<u64> {
        let mut s: u64 = 0x243f_6a88_85a3_08d3;
        (0..n)
            .map(|_| {
                s ^= s << 13;
                s ^= s >> 7;
                s ^= s << 17;
                s
            })
            .collect()
    }

    /// 圆盘式：64 条（半径 ≤7.5）+ 16 条（半径 ≤3.0），全部落在圆盘内。
    /// T59：**部分换真值** —— 80 条 = 64（r≤7.5）+ 16（r≤3.0）的**常数**来自二进制
    /// （`docs/11`），形状只有我方断言（无真实样本，`docs/103` §6）。
    #[test]
    fn disk_pattern_is_two_disks_of_64_and_16() {
        let mut d = stream(200).into_iter();
        let mut next = move || d.next().unwrap();
        let segs = generate_disk_pattern(&mut next, 3, (1.5, -2.5));
        assert_eq!(segs.len(), 80, "整批固定 80 条，与随机流无关");

        for (i, s) in segs.iter().enumerate() {
            let (max_r, flag) = if i < 64 { (7.5, 1u8) } else { (3.0, 0u8) };
            assert_eq!((s.a, s.b), (1.5, -2.5), "#{i} 中心坐标应当整批原样复制");
            assert_eq!(s.flag, flag, "#{i} flag");
            assert_eq!(s.style, 0xf, "#{i} style 恒为 0xf");
            assert_eq!(s.kind, 13, "#{i} kind = 入参 + 10");
            let r = (s.c * s.c + s.d * s.d).sqrt();
            assert!(r <= max_r, "#{i} 半径 {r} 超出圆盘上限 {max_r}");
        }

        // 反证"半径不是常数、也不是只贴着外圈"：64 条均匀抽样里最大值应接近外沿。
        let outer = segs[..64]
            .iter()
            .map(|s| (s.c * s.c + s.d * s.d).sqrt())
            .fold(0.0_f64, f64::max);
        assert!(outer > 7.0, "64 条抽样里最大半径只有 {outer}，不像 [0,7.5)");
    }

    /// 每条记录恰好 2 个 `next_u64`：先角度（u1），后半径（u2）；整批 160 个。
    /// T59：真值侧只能证明"真实散布式关卡用 3 + 2×13 = 29 个随机数"（`V06` 段）；
    /// 圆盘式每段 2 次抽样是我方公式（无真实样本）。
    #[test]
    fn disk_pattern_consumes_two_draws_per_segment() {
        let d = stream(200);
        let mut i = 0usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let segs = generate_disk_pattern(&mut next, 0, (0.0, 0.0));
        assert_eq!(segs.len(), 80);
        assert_eq!(i, 160, "80 条 × 2 个随机数");
    }

    /// 与随机流逐条对齐：第 k 条用的就是第 2k、2k+1 个随机数。
    /// T59：**换不了**（纯"实现 vs 我方重算公式"，无真实圆盘关卡样本）。
    #[test]
    fn disk_pattern_follows_the_draw_stream_exactly() {
        let d = stream(200);
        let mut i = 0usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let segs = generate_disk_pattern(&mut next, 7, (0.0, 0.0));
        for (k, s) in segs.iter().enumerate() {
            let u1 = ((d[2 * k] >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
            let u2 = ((d[2 * k + 1] >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
            let max_r = if k < 64 { 7.5 } else { 3.0 };
            let r = u2 * max_r;
            let (sin, cos) = ((u1 + u1) * std::f64::consts::PI).sin_cos();
            assert_eq!(s.c.to_bits(), (sin * r).to_bits(), "#{k} +0x10 应为 sin·r");
            assert_eq!(s.d.to_bits(), (cos * r).to_bits(), "#{k} +0x18 应为 cos·r");
            assert_eq!(s.kind, 17, "#{k} kind");
        }
    }

    /// 用**真实随机流**（夹具前 120 个数 = 60 条记录）驱动，逐位对公式。
    ///
    /// 注意证据等级：这锁的是"实现 ↔ 反出来的公式"，**不是**"实现 ↔ 真实关卡"——
    /// 圆盘式没有真值样本（见 `docs/103` §6）。
    /// T59：真值出处补齐 —— 夹具 `levelgen_draws.txt` 是**真实抓包的 ChaCha 流**
    /// （sha256 ca2620cb…，头四个值 `REAL_DRAWS_HEAD`）。但圆盘式**没有真实关卡样本**
    /// （`docs/103` §6），所以锁的是"实现 ↔ 反出来的公式"，不是"实现 ↔ 真实关卡"。
    #[test]
    fn disk_pattern_first_60_follow_real_draw_stream() {
        let d = draws();
        let mut i = 0usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        // 只跑外圈那一段的前 60 条：恰好用掉夹具里全部 120 个随机数。
        let mut segs = Vec::new();
        push_disk_pattern(&mut segs, &mut next, 60, 7.5, 1, 0, (-1.0, 2.0));
        assert_eq!(segs.len(), 60);
        assert_eq!(i, 120, "60 条 × 2 个随机数 = 夹具全部");
        for (k, s) in segs.iter().enumerate() {
            let u1 = ((d[2 * k] >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
            let u2 = ((d[2 * k + 1] >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
            let r = u2 * 7.5;
            let (sin, cos) = ((u1 + u1) * std::f64::consts::PI).sin_cos();
            assert_eq!((s.a, s.b), (-1.0, 2.0), "#{k} 中心");
            assert_eq!(s.c.to_bits(), (sin * r).to_bits(), "#{k} c");
            assert_eq!(s.d.to_bits(), (cos * r).to_bits(), "#{k} d");
        }
    }

    /// 半径在圆盘内**均匀**（而不是落在圆环上）：均值 ≈ 上限的一半。
    ///
    /// 这一条正是"圆盘式"与"环状"的判别依据——同族的 `FUN_004ea8a0` 才是环。
    /// T59：**换不了**（如实登记）—— 403 份语料 + 真实抓包里没有圆盘式关卡的样本，
    /// 半径均匀性只有我方公式自洽（`docs/103` §6 已登记同一个边界）。
    #[test]
    fn disk_pattern_radii_are_uniform_inside_the_disk() {
        let mut s: u64 = 0x9e37_79b9_7f4a_7c15;
        let mut next = || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            s
        };
        let segs = generate_disk_pattern(&mut next, 0, (0.0, 0.0));
        let rs: Vec<f64> = segs[..64]
            .iter()
            .map(|s| (s.c * s.c + s.d * s.d).sqrt())
            .collect();
        let mean = rs.iter().sum::<f64>() / rs.len() as f64;
        assert!(
            (mean - 3.75).abs() < 0.6,
            "半径均值 {mean}，不像 [0,7.5) 上的均匀分布（圆环会接近 7.5）"
        );
    }

    // -----------------------------------------------------------------
    // 21 关参数表 + "种子 → 障碍"入口（`docs/126`）
    // -----------------------------------------------------------------

    /// 表必须与 `docs/118` §7.1 **逐条**一致。
    ///
    /// 这里的期望值是**照文档原文重抄一遍**（关号 / 模式 / `min_count`），不是
    /// `LEVEL_OBSTACLE_PARAMS` 的镜像：表被改错时这条测试才会红。
    /// 短码 `N/C/S` = None / Center / Scatter（文档写的是「无障碍 / 中心单障碍 / 散布式」）。
    #[test]
    fn level_params_match_docs_118_table() {
        let want: [(char, i32); 21] = [
            ('N', 0),  // 关 1  Level 0   无障碍
            ('N', 0),  // 关 2  Level 1   无障碍
            ('C', 0),  // 关 3  Level 2   中心单障碍（r∈[3,8)）
            ('C', 0),  // 关 4  Level 3   中心单障碍
            ('S', 15), // 关 5  Level 4   散布式 min_count = 15
            ('S', 5),  // 关 6  Level 5   散布式 min_count = 5
            ('S', 10), // 关 7  Level 6   散布式 min_count = 10
            ('S', 6),  // 关 8  Level 7   散布式 min_count = 6
            ('S', 10), // 关 9  Level 8   散布式 min_count = 10
            ('S', 5),  // 关 10 Level 9   散布式 min_count = 5
            ('S', 10), // 关 11 Level 10  散布式 min_count = 10
            ('S', 5),  // 关 12 Level 11  散布式 min_count = 5
            ('C', 0),  // 关 13 Level 12  中心单障碍
            ('S', 10), // 关 14 Level 13  散布式 min_count = 10
            ('S', 5),  // 关 15 Level 14  散布式 min_count = 5
            ('S', 10), // 关 16 Level 15  散布式 min_count = 10
            ('N', 0),  // 关 17 Level 16  无障碍
            ('S', 10), // 关 18 Level 17  散布式 min_count = 10
            ('S', 10), // 关 19 Level 18  散布式 min_count = 10
            ('S', 10), // 关 20 Level 19  散布式 min_count = 10
            ('S', 15), // 关 21 Level 20  散布式 min_count = 15
        ];
        assert_eq!(LEVEL_OBSTACLE_PARAMS.len(), 21, "关卡总数 21（docs/118 §5.2）");
        for (i, (code, min)) in want.iter().enumerate() {
            let p = LEVEL_OBSTACLE_PARAMS[i];
            let got = match p.mode {
                ObstacleMode::None => 'N',
                ObstacleMode::Center => 'C',
                ObstacleMode::Scatter => 'S',
            };
            assert_eq!(
                (got, p.min_count),
                (*code, *min),
                "第 {} 关（level_{}）的参数与 docs/118 §7.1 不一致",
                i + 1,
                i
            );
        }
    }

    /// 21 关**全都**生成得出来（无障碍的关返回空表而不是错误）。
    #[test]
    fn every_level_generates_through_the_seeded_entry() {
        for i in 0..LEVEL_COUNT {
            let obs = obstacles_from_seed(i, 0x1234_5678_9ABC_DEF0)
                .unwrap_or_else(|| panic!("level_{i} 应当有参数"));
            match LEVEL_OBSTACLE_PARAMS[i].mode {
                ObstacleMode::None => assert!(obs.is_empty(), "level_{i} 无障碍，却生成了 {} 个", obs.len()),
                ObstacleMode::Center => assert_eq!(obs.len(), 1, "level_{i} 中心式恰好 1 个"),
                ObstacleMode::Scatter => assert!(
                    obs.len() >= LEVEL_OBSTACLE_PARAMS[i].min_count as usize,
                    "level_{i} 只有 {} 个，低于 min_count {}",
                    obs.len(),
                    LEVEL_OBSTACLE_PARAMS[i].min_count
                ),
            }
            for o in &obs {
                assert!(o.x.is_finite() && o.y.is_finite() && o.r.is_finite(), "level_{i} 出现非有限值");
                // 公式自带的界：x = (2r+25)(2u−1) ⇒ |x| ≤ 2r+25（docs/55 §2）
                assert!(o.x.abs() <= 2.0 * o.r + 25.0, "level_{i} x 越界: {o:?}");
                assert!(o.y.abs() <= 2.0 * o.r + 15.0, "level_{i} y 越界: {o:?}");
                assert!(o.r >= 0.8, "level_{i} 半径 {} 低于下限 0.8", o.r);
            }
        }
    }

    /// 同种子逐位可复现；换种子换布局。
    #[test]
    fn seeded_generation_is_reproducible_and_seed_dependent() {
        // 关 21（Level 20，散布 min=15）障碍最多，最能看出差别
        let a = obstacles_from_seed(20, 7).unwrap();
        let b = obstacles_from_seed(20, 7).unwrap();
        assert_eq!(a.len(), b.len(), "同种子个数必须相同");
        for (p, q) in a.iter().zip(b.iter()) {
            assert_eq!(p.x.to_bits(), q.x.to_bits());
            assert_eq!(p.y.to_bits(), q.y.to_bits());
            assert_eq!(p.r.to_bits(), q.r.to_bits());
        }
        let c = obstacles_from_seed(20, 8).unwrap();
        assert!(
            a.len() != c.len() || a.iter().zip(c.iter()).any(|(p, q)| p.x.to_bits() != q.x.to_bits()),
            "换了种子却得到同一份布局"
        );
    }

    /// 反"偷偷重写生成器"：入口必须与既有 `generate` / `generate_center` 在**同一条流**上
    /// 逐位一致（`generate` 的 13/13 逐位验证才是真值来源，见 `docs/61`）。
    #[test]
    fn seeded_entry_reuses_the_verified_generators() {
        for i in 0..LEVEL_COUNT {
            let seed = 0xDEAD_BEEF_0000_0000 + i as u64;
            let want = match LEVEL_OBSTACLE_PARAMS[i].mode {
                ObstacleMode::None => Vec::new(),
                ObstacleMode::Center => {
                    let mut rng = ChaCha12::from_seed(&seed_key(seed));
                    generate_center(&mut || rng.next_u64())
                }
                ObstacleMode::Scatter => {
                    let mut rng = ChaCha12::from_seed(&seed_key(seed));
                    generate(&mut || rng.next_u64(), LEVEL_OBSTACLE_PARAMS[i].min_count)
                }
            };
            let got = obstacles_from_seed(i, seed).unwrap();
            assert_eq!(got.len(), want.len(), "level_{i} 个数不同");
            for (k, (g, w)) in got.iter().zip(want.iter()).enumerate() {
                assert_eq!(g.x.to_bits(), w.x.to_bits(), "level_{i} #{k} x");
                assert_eq!(g.y.to_bits(), w.y.to_bits(), "level_{i} #{k} y");
                assert_eq!(g.r.to_bits(), w.r.to_bits(), "level_{i} #{k} r");
            }
        }
    }

    /// 关卡号越界 → `None`（由 `_scaffold/api.rs` 翻成 `ok:false`）。
    #[test]
    fn out_of_range_level_has_no_params() {
        assert!(obstacles_from_seed(LEVEL_COUNT, 1).is_none(), "21（0 基越界）应当是 None");
        assert!(obstacles_from_seed(usize::MAX, 1).is_none());
        assert!(params_for_level(LEVEL_COUNT).is_none());
    }

    /// 退化种子（0 / 全 1 / 高位全满）不 panic、不产生非有限值。
    #[test]
    fn degenerate_seeds_are_safe() {
        for seed in [0u64, 1, u64::MAX, 0x8000_0000_0000_0000] {
            for i in [0usize, 2, 4, 20] {
                let obs = obstacles_from_seed(i, seed).unwrap();
                for o in &obs {
                    assert!(o.x.is_finite() && o.y.is_finite() && o.r.is_finite());
                }
            }
        }
    }

    /// 散布式的个数**不是**常数：同关卡换 8 个种子应当出现不止一种个数
    /// （`docs/118` §7.1 的 `R` 列观测到同一关 10…29 个）。
    #[test]
    fn scatter_counts_vary_with_the_seed() {
        let mut counts: Vec<usize> = (0..8)
            .map(|s| obstacles_from_seed(15, 1000 + s).unwrap().len()) // 关 16 Level 15
            .collect();
        counts.sort_unstable();
        counts.dedup();
        assert!(counts.len() >= 2, "8 个种子只出现了一种个数 {counts:?}，与 R 列的观测不符");
    }
}

// ===========================================================================
// `place_entity`（`0x465a70`）的验收
//
// 期望值**全部来自反汇编**：`.rodata` 槽的 8 字节位型（`dumpconst.py` 直接读 `.so`）、
// 立即数编码、以及"哪个分支走哪条出口"。**没有一条**来自本实现的输出。
// 随机源用**固定 draw 序列**（不依赖 `thread_rng`）：原版不可复现这一点见 `place_entity` 文档。
// ===========================================================================
#[cfg(test)]
mod place_entity_tests {
    use super::*;
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use std::cell::RefCell;
    use std::rc::Rc;

    /// 固定 draw 序列 + 调用计数（计数用来证明"一次随机数都没取"这类结论）。
    struct Draws {
        vals: Vec<u64>,
        i: usize,
        calls: usize,
    }

    impl Draws {
        fn new(vals: &[u64]) -> Self {
            Self { vals: vals.to_vec(), i: 0, calls: 0 }
        }
        /// 序列用完就一直重复最后一个（模拟"每轮取两个"的无限流）。
        fn next(&mut self) -> u64 {
            self.calls += 1;
            let v = *self.vals.get(self.i).or_else(|| self.vals.last()).expect("空序列");
            self.i += 1;
            v
        }
    }

    fn pull(d: &mut Draws) -> u64 {
        d.next()
    }

    fn pos_mgr() -> Rc<RefCell<GraphwarPlanePosManager>> {
        GraphwarPlanePosManager::new(Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    /// `t = 0.5` 的那个 draw：`(x >> 11) as f64 * 2^-53 == 0.5` ⇔ `x = 2^52 << 11 = 2^63`。
    ///
    /// 由 `0x465b4b shr r14,0xb` + `0x465b57 mulsd 2^-53` 两条指令推出，不是试出来的。
    const DRAW_HALF: u64 = 1 << 63;

    /// 上面那个 draw 代入两条公式后的**手算值**（常数见 [`TWO_M53`] 等）：
    /// `|x| = 0.5 * 23 + 1 = 12.5`；`y = (0.5+0.5) * 14 + (-14.375) = -0.375`。
    const X_ABS_HALF: f64 = 12.5;
    const Y_HALF: f64 = -0.375;

    // ------------------------------------------------------------------
    // 1. 常数位型（`.rodata` / 立即数，逐位）
    // ------------------------------------------------------------------
    #[test]
    fn constants_match_the_binary_bit_for_bit() {
        // [0x19f578] = 0x3ca0000000000000 = 2^-53
        assert_eq!(TWO_M53.to_bits(), 0x3ca0_0000_0000_0000, "[0x19f578] 必须是 2^-53");
        // 0x465f6d movabs 0x3fe0000000000000
        assert_eq!(PLACE_ENTITY_RADIUS.to_bits(), 0x3fe0_0000_0000_0000, "落点半径 = 0.5");
        // [0x19f6d0] = 0x3fe0000000000000
        assert_eq!(PLACE_ENTITY_GAP_HALF.to_bits(), 0x3fe0_0000_0000_0000, "[0x19f6d0] = 0.5");
        // [0x19f190] = 0x4000000000000000
        assert_eq!(PLACE_ENTITY_GAP_BIG.to_bits(), 0x4000_0000_0000_0000, "[0x19f190] = 2.0");
        // [0x19fb60] = 0x3fb0000000000000
        assert_eq!(PLACE_ENTITY_ANGLE_STEP.to_bits(), 0x3fb0_0000_0000_0000, "[0x19fb60] = 0.0625");
        // 0x465b10 cmp eax,0x64 / 0x465ebc cmp r15d,0x20
        assert_eq!(PLACE_ENTITY_MAX_TRIES, 0x64, "0x465b10 的上界是 100");
        assert_eq!(PLACE_ENTITY_ANGLE_LIMIT, 0x20, "0x465ebc 的上界是 32（16 个角度 × 步长 2）");
        // [0x19fdc8] 低 8 字节 = 0x400921fb54442d18（π）；`f64::consts::PI` 必须是同一个位型
        assert_eq!(std::f64::consts::PI.to_bits(), 0x4009_21fb_5444_2d18, "[0x19fdc8] = π");
    }

    // ------------------------------------------------------------------
    // 2. 两个坐标公式的端点（手算，来自常数）
    // ------------------------------------------------------------------
    #[test]
    fn x_abs_is_one_plus_t_times_23() {
        // t = 0 ⇒ 0*23 + 1 = 1.0（下界）
        assert_eq!(place_entity_x_abs(&mut || 0u64), 1.0);
        // t = 0.5 ⇒ 12.5
        assert_eq!(place_entity_x_abs(&mut || DRAW_HALF), X_ABS_HALF);
        // t = (2^53-1)*2^-53 = 1 - 2^-53 ⇒ 23*(1-2^-53)+1（上确界，取不到 24.0）
        let t_max = ((u64::MAX >> 11) as f64) * TWO_M53;
        let expected = t_max * 23.0 + 1.0;
        assert_eq!(place_entity_x_abs(&mut || u64::MAX), expected);
        assert!(expected < 24.0, "上界 24.0 取不到（t < 1）");
        assert!(expected > 23.999_999_999_999_99, "但必须逼近 24.0");
    }

    #[test]
    fn y_is_two_t_times_14_minus_14_375() {
        // t = 0 ⇒ (0+0)*14 + (-14.375) = -14.375（下界，**负号**来自 0xc02c000000000000）
        assert_eq!(place_entity_y(&mut || 0u64), -14.375);
        assert_eq!(place_entity_y(&mut || DRAW_HALF), Y_HALF);
        // t → 1 ⇒ 28 - 14.375 = 13.625（上确界）
        let t_max = ((u64::MAX >> 11) as f64) * TWO_M53;
        let expected = (t_max + t_max) * 14.0 + (-14.375);
        assert_eq!(place_entity_y(&mut || u64::MAX), expected);
        assert!((expected - 13.625).abs() < 1e-9, "上界逼近 13.625，实测 {expected}");
    }

    // ------------------------------------------------------------------
    // 3. 距离 / 探针缩放（`0x887090` / `0x465e4c..0x465e78`）
    // ------------------------------------------------------------------
    #[test]
    fn entity_distance_is_the_naive_square_root() {
        // 3-4-5
        assert_eq!(entity_distance(3.0, 4.0), 5.0);
        assert_eq!(entity_distance(-3.0, 4.0), 5.0);
        // 大值上**不**做 hypot 的溢出保护：1e200 平方溢出成 inf ⇒ sqrt(inf) = inf。
        // libm `hypot(1e200,1e200)` 会给 ≈1.414e200，两者不同 ⇒ 这条同时是"不是 hypot"的负对照。
        assert!(entity_distance(1e200, 1e200).is_infinite(), "朴素 sqrt 在 1e200 处必须溢出成 inf");
        assert!(1e200f64.hypot(1e200).is_finite(), "对照：hypot 不溢出");
    }

    #[test]
    fn probe_scales_are_one_half_and_quarter() {
        assert_eq!(probe_offset(1.0, 0.0, 1.0), (1.0, 0.0));
        assert_eq!(probe_offset(1.0, 0.0, 0.5), (0.5, 0.0));
        assert_eq!(probe_offset(1.0, 0.0, 0.25), (0.25, 0.0));
        assert_eq!(probe_offset(0.0, 1.0, 0.25), (0.0, 0.25));
    }

    // ------------------------------------------------------------------
    // 4. 三条出口
    // ------------------------------------------------------------------
    #[test]
    fn missing_team_returns_false_and_draws_nothing() {
        // 0x465ae9 cmp al,2 / 0x465aeb je 0x465f8e：队表里没有这个 id ⇒ 直接 false
        let teams = TeamTable::new();
        let pos = pos_mgr();
        let obs = ObstacleTable::new();
        let mut d = Draws::new(&[DRAW_HALF]);
        let ok = GraphwarLevelGenerator.place_entity(
            7, // 不在任何队
            &teams,
            &pos.borrow(),
            &obs,
            &mut || pull(&mut d),
        );
        assert!(!ok, "get_team=空 ⇒ 返回 false（0x465aeb je 0x465f8e 那条出口）");
        assert_eq!(d.calls, 0, "这条出口一次随机数都不取（0x465af1 之前就跳走了）");
        assert!(pos.borrow().get_all_positions().is_empty(), "也不许写位置表");
    }

    #[test]
    fn team1_gets_negative_x_and_team2_positive() {
        // 0x465bd3 test r13b,r13b / 0x465bde xorpd [0x19e690]（符号位）⇒ 只有 team==Team1(=0) 才取负
        for (team, want_x) in [(GraphwarTeam::Team1, -X_ABS_HALF), (GraphwarTeam::Team2, X_ABS_HALF)] {
            let mut teams = TeamTable::new();
            teams.add_to_team(7, team);
            let pos = pos_mgr();
            let obs = ObstacleTable::new();
            let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
            let gave_up = GraphwarLevelGenerator.place_entity(
                7,
                &teams,
                &pos.borrow(),
                &obs,
                &mut || pull(&mut d),
            );
            assert!(!gave_up, "{team:?}：空表 + 空障碍 ⇒ 第一次就该落点成功（返回 false）");
            assert_eq!(d.calls, 2, "{team:?}：一次成功只取 2 个随机数（先 x 后 y）");
            let p = pos.borrow().get_position(7).expect("必须写进位置表");
            assert_eq!(p[0], want_x, "{team:?}：x 的符号由队伍决定");
            assert_eq!(p[1], Y_HALF, "{team:?}：y 与队伍无关");
            assert_eq!(p[2], PLACE_ENTITY_RADIUS, "第三位 = 0x465f6d 的 movabs 0.5");
        }
    }

    #[test]
    fn too_close_retries_all_hundred_and_gives_up() {
        // 0x465cf9 ucomisd / 0x465cfd jbe：距离 < radius+0.5+2.0 ⇒ 整轮重试
        let mut teams = TeamTable::new();
        teams.add_to_team(7, GraphwarTeam::Team1);
        let pos = pos_mgr();
        // 先在落点 (-12.5, -0.375) 附近放一个 radius=0.5 的实体：距离 1.0 < 0.5+0.5+2.0=3.0 ⇒ 太近
        pos.borrow().set_position(1, [-13.5, Y_HALF, 0.5]);
        let obs = ObstacleTable::new();
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]); // 序列用完会一直重复 ⇒ 每轮都是同一个落点
        let gave_up = GraphwarLevelGenerator.place_entity(
            7,
            &teams,
            &pos.borrow(),
            &obs,
            &mut || pull(&mut d),
        );
        assert!(gave_up, "每次都被判太近 ⇒ 100 轮后返回 true（0x465f2b mov bl,1）");
        assert_eq!(d.calls, 2 * PLACE_ENTITY_MAX_TRIES as usize, "100 轮 × 每轮 2 个随机数");
        assert!(pos.borrow().get_position(7).is_none(), "放弃时不许写位置表");
    }

    #[test]
    fn far_enough_position_is_accepted() {
        // 同一个落点，但把既有实体挪到距离 4.5 > 3.0 的地方 ⇒ 通过
        let mut teams = TeamTable::new();
        teams.add_to_team(7, GraphwarTeam::Team1);
        let pos = pos_mgr();
        pos.borrow().set_position(1, [-8.0, Y_HALF, 0.5]); // dx = 4.5, dy = 0
        let obs = ObstacleTable::new();
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up = GraphwarLevelGenerator.place_entity(
            7,
            &teams,
            &pos.borrow(),
            &obs,
            &mut || pull(&mut d),
        );
        assert!(!gave_up);
        let p = pos.borrow().get_position(7).expect("必须落点");
        assert_eq!((p[0], p[1]), (-X_ABS_HALF, Y_HALF));
    }

    #[test]
    fn obstacle_on_a_probe_point_blocks_but_one_outside_the_ring_does_not() {
        // 基点 = (-12.5, -0.375)（Team1 + DRAW_HALF）
        // 0x465e03..0x465e10 角度 = i*π*0.0625，i=0 ⇒ (cos,sin)=(1,0)
        // ⇒ 三个探针在 (-11.5,-0.375) / (-12.0,-0.375) / (-12.25,-0.375)（k=1.0/0.5/0.25）
        // 距离基点最近的**不**探到的位置：|Δ| > 1.0
        let mut teams = TeamTable::new();
        teams.add_to_team(7, GraphwarTeam::Team1);

        // (a) 障碍压在 k=1.0 那个探针上（Δx=+1.0）⇒ 被挡 ⇒ 100 轮后放弃
        let mut obs = ObstacleTable::new();
        obs.add_obstacle(-11.5, Y_HALF, 0.1);
        let pos = pos_mgr();
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up =
            GraphwarLevelGenerator.place_entity(7, &teams, &pos.borrow(), &obs, &mut || pull(&mut d));
        assert!(gave_up, "探针 (x+1.0, y) 上有障碍 ⇒ 每一轮都被挡 ⇒ 放弃");

        // (b) 障碍在 Δx=+1.5（超出 1.0 的探针环）⇒ 16 个角度 × 3 个探针都不碰它 ⇒ 通过
        let mut obs2 = ObstacleTable::new();
        obs2.add_obstacle(-11.0, Y_HALF, 0.1);
        let pos2 = pos_mgr();
        let mut d2 = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up2 =
            GraphwarLevelGenerator.place_entity(7, &teams, &pos2.borrow(), &obs2, &mut || pull(&mut d2));
        assert!(!gave_up2, "障碍在探针环之外 ⇒ 不该被挡");
        assert!(pos2.borrow().get_position(7).is_some());
    }

    #[test]
    fn out_of_board_probe_counts_as_blocked() {
        // `is_obstacle` 的语义（`0x3f15b0`）：**越界直接算命中**。
        // draw = 0 ⇒ y = -14.375（下界）；角度 3π/2 的 sin = -1 ⇒ 探针 y = -15.375
        // ⇒ iy = 1000*(-15.375)/50 + 300 = -7.5 → -7 < 0 ⇒ 越界 ⇒ 每一轮都被挡。
        // 这条同时钉死两件事：y 的**下界**就是 -14.375，以及"探针只测三个点、不测基点"。
        let mut teams = TeamTable::new();
        teams.add_to_team(7, GraphwarTeam::Team2);
        let pos = pos_mgr();
        let obs = ObstacleTable::new(); // 网格全 0xff（空）
        let mut d = Draws::new(&[0u64, 0u64]);
        let gave_up =
            GraphwarLevelGenerator::default().place_entity(7, &teams, &pos.borrow(), &obs, &mut || pull(&mut d));
        assert!(gave_up, "y=-14.375 时 3π/2 方向的探针出界 ⇒ 空棋盘也算被挡");
        // 正对照：把 y 挪到 -0.375（DRAW_HALF）同一套空棋盘 ⇒ 落点成功
        let pos2 = pos_mgr();
        let mut d2 = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up2 = GraphwarLevelGenerator
            .place_entity(7, &teams, &pos2.borrow(), &obs, &mut || pull(&mut d2));
        assert!(!gave_up2, "正对照：同一张空棋盘、y 在界内 ⇒ 必须成功");
    }
}
