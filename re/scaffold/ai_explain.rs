//! 记录 `graphwar_function_evolutionator` 两套代循环的评分和最终选择。
//! 起点是首次出手，普通模式没有上一轮种群，微分方程模式已有一条空函数。
//!
//! # 决策链（vaddr；Ghidra = +0x100000）
//!
//! ```text
//! 0x479520  回合体：按 soldier key 去表里**取走**上次留下的种群（没有就是空 Vec），
//!    ↓       并从同一条表项的参数区读出 (代数, 种群/5, 每槽个体数, 复杂度上限)
//!    ↓       表项由 0x478fc0(self, key, 难度, 代数, 每槽=5, 上限) 写入（docs/147 §2）
//! 0x47a300  分派：function_mode==0 → A(0x51b440)，否则 B(0x51d080)（docs/110）
//! 0x51b440  变体 A 主循环（每代开头查一次 25 s 墙钟，0x51b7cf）
//!    ├─ 每槽：简化继承的父代，缺槽先随机新生再简化（0x51b82c / 0x51b993）
//!    ├─ 每槽：再来 per_slot-1 个工厂子代，**共用同一个父代**（0x4ee3a0 只有三个参数）
//!    ├─ 超长换为常量 0，随后修正、粗评 step=0.5（0x51bc8b / 0x51c0c1）
//!    ├─ 代末降序排序（0x51cb6f）→ 截断到 s = 种群/5（0x51c208）
//!    └─ 前 3 名精评 step=0.01（0x51c3b3 / 0x51c6ee / 0x51c9a8）
//!         判据不一致 ⇒ 整条换成"随机 + 补齐 + 变异"，**分数留旧值**
//! 0x51d080  变体 B 每槽一条，依粗评名次逐条精评，至首个通过或全失败。
//! ```
//!
//! # 一个反直觉的事实：它的"估算"不是估算
//!
//! 适应度函数 `0x51a750` 里**没有**自己写一套近似：它 `call [0x9bacb0]` → `0x3c2bc0`，
//! 也就是**真正开火时用的那个结算函数**（`graphwar_shot_calculator`；全 `.so` 只有两个
//! 调用点：`0x471825` 真开火、`0x51a9a1` 这里）。那个函数内部 `call [0x9bac98]` →
//! `0x3c2530`。进化器可以截断轨迹或统计穿过障碍的点，两种模式均不挖洞。
//! 逐位对拍范围见 `fixtures/evolutionator_truth.jsonl`。解释器按首次出手建局，
//! 没有上一次出手的历史，故只用普通裁剪。进化过程报告本身仅作回归检查。

use crate::_scaffold::evolution_trials::{self, Params, Words};
use crate::graphwar_function_evolutionator::{
    self, Evaluation, FunctionResult, Phase, VarMode, COARSE_STEP,
    DIST_SENTINEL, FINE_RANKS, FINE_STEP,
};
use crate::_scaffold::token::to_text;
use crate::math_function::MathFunction;
use crate::graphwar_function_evolutionator::GraphwarFunctionEvolutionator;
use crate::_scaffold::offline_evolution::ScoringContext;
use crate::_scaffold::shot_settle::Target;
use crate::_scaffold::plane::{rasterize, EMPTY};
use crate::_scaffold::rng::ChaCha12;
use crate::{_scaffold::token::Function, Token};

/// 队伍字节"查不到"时的哨兵 —— **转发**模块侧的唯一一份
/// （[`crate::graphwar_function_evolutionator::TEAM_UNKNOWN`]，依据见那里的注释）。
pub use crate::graphwar_function_evolutionator::TEAM_UNKNOWN;

// ---------------------------------------------------------------------------
// 局面
// ---------------------------------------------------------------------------

/// 场上的一个可命中实体。
///
/// `team` 的语义照搬 `ctx+0x08` 那张表的值域：`0`/`1` = 两方，`2` = 查不到（无主）。
/// `is_target` 仅为解释器的显示标签。原版按生命、位置和队伍处理所有实体。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Entity {
    pub id: i64,
    pub x: f64,
    pub y: f64,
    pub radius: f64,
    /// 0/1 = 两方；[`TEAM_UNKNOWN`] = 不属于任何人（训练靶、中立物）。
    pub team: u8,
    /// 仅影响打印时的名称。
    pub is_target: bool,
}

impl Entity {
    /// 一个士兵（会进命中数）。
    pub fn soldier(id: i64, x: f64, y: f64, radius: f64, team: u8) -> Self {
        Self { id, x, y, radius, team, is_target: false }
    }

    /// 一个标为靶的存活实体。
    pub fn target(id: i64, x: f64, y: f64, radius: f64, team: u8) -> Self {
        Self { id, x, y, radius, team, is_target: true }
    }
}

/// 一个局面：射手位置 + 障碍掩膜 + 场上实体 + 复杂度上限。
#[derive(Debug, Clone)]
pub struct Situation {
    pub x0: f64,
    pub y0: f64,
    /// 是否左右翻转（队 2 的射击方向；`docs/127` §2.1 的 `flip`）。
    pub flip: bool,
    /// 射手自己的队伍字节。查不到时无法生成轨迹。
    pub shooter_team: u8,
    /// 障碍掩膜（`plane::empty_mask()` 的 1000×600，`0xFF` = 空）。
    pub mask: Vec<u8>,
    pub entities: Vec<Entity>,
    /// 复杂度硬上限（`ctx+0x58`），来自难度档。
    pub limit: u32,
}

impl Situation {
    /// 一个没有任何障碍的空局面。
    pub fn empty(x0: f64, y0: f64, flip: bool, shooter_team: u8, limit: u32) -> Self {
        Self {
            x0,
            y0,
            flip,
            shooter_team,
            mask: crate::_scaffold::plane::empty_mask(),
            entities: Vec::new(),
            limit,
        }
    }

    /// 按 `(x, y, size)` 把障碍烧进掩膜（与真开火同一个光栅化器 `0x3f11e0`）。
    pub fn add_obstacle(&mut self, x: f64, y: f64, size: f64) {
        rasterize(&mut self.mask, x, y, size, 0x00);
    }

    /// 被障碍占掉的像素数（打印局面时用来确认掩膜真的非空）。
    pub fn occupied_pixels(&self) -> usize {
        self.mask.iter().filter(|b| **b != EMPTY).count()
    }
}

// ---------------------------------------------------------------------------
// 评分（照着 0x51a750 的尾部逐条实现）
// ---------------------------------------------------------------------------

/// 一次评分的完整结果。
///
/// 字段与评分核心 sret 的对应（`0x51b10d` / `0x51b11d` / `0x51b111`）：
/// `score` = `+0x00`、`dist` = `+0x08`、命中数 = `+0x10`。
/// 唯一的扩展是这里把**击杀**与**误伤**分开记，因为 `+0x10` 存的是两者之差。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Score {
    /// 排序键 = `hits*2e6 − dist − V²/100 − (V>limit ? 5e7 : 0)`。
    pub score: f64,
    /// 距离项：初值 [`DIST_SENTINEL`]，被 tag 3 事件取 min（`0x51aee2`）。
    pub dist: f64,
    /// 打死的**敌人**数。
    pub kills: u32,
    /// 打死的**自己人**数（`0x51ae4c` 的 `dec`）。
    pub friendly: u32,
}

impl Score {
    /// `+0x10` 那个整数 = 敌人 − 友军（可为负）。
    ///
    /// ⚠️ 这条与 `docs/AI.md` §4 的"不分敌我、友军项是死代码"**相反**：
    /// 反汇编 `0x51ae21`–`0x51ae5a` 明确分了两支；`docs/97` §3.1 的记法才对。
    pub fn net_hits(self) -> i64 {
        self.kills as i64 - self.friendly as i64
    }

    /// 什么也没打到的基准分（`−1e6 − V²/100 − 惩罚`）。
    pub fn is_empty_hit(self) -> bool {
        self.kills == 0 && self.friendly == 0 && self.dist >= DIST_SENTINEL
    }
}

/// 命中一个实体算"自己人"还是"敌人" —— **转发**模块侧的唯一一份
/// （[`crate::graphwar_function_evolutionator::is_friendly`]）。
///
/// 收口理由（`docs/06-verification.md` (6-128.6)）：这条规则原来在两边各写一份（这里一份、评分核心实现一份），
/// 2026-11-27 的 unicorn 对拍证明两边的判据**语义一致**，于是留一处。
/// 触发它的地址是 `0x51ae21`–`0x51ae4a`（`dec`/`inc` 两支见
/// `graphwar_function_evolutionator::is_friendly` 的注释）。
pub use crate::graphwar_function_evolutionator::is_friendly;

/// 按给定步长评一次分（Normal 模式，`step` = [`COARSE_STEP`] 或 [`FINE_STEP`]）。
///
/// Normal 模式下调用方会先插入修正常数（临时长度 `V = source_len + 2`）再送入
/// 评分核心；DiffEq 模式见 [`evaluate_in_mode`]（不插修正常数，`V = source_len`）。
///
/// 两个入口都调用进化器，由同一批结果项分别统计敌人和队友命中数。
pub fn evaluate(tokens: &[Token], sit: &Situation, step: f64) -> Score {
    evaluate_in_mode(tokens, sit, step, VarMode::Normal)
}

/// 按给定步长与函数模式评一次分：
/// - `VarMode::Normal`：先通过 [`graphwar_function_evolutionator::prepare_score_tokens`]
///   插入偏移（`V = source_len + 2`）再按 Normal 路径采样与评分；
/// - `VarMode::DiffEq`：不插偏移（`V = source_len`），按 ODE 路径采样与评分。
pub fn evaluate_in_mode(tokens: &[Token], sit: &Situation, step: f64, mode: VarMode) -> Score {
    Scorer::new(sit, mode).evaluate(tokens, step)
}

/// 每次搜索只复制一次地图。选择未占用的 u32 作为局面中未显式给出的射手编号。
struct Scorer {
    ai: GraphwarFunctionEvolutionator,
    owner: u32,
    origin: (f64, f64),
    flip: bool,
}

impl Scorer {
    fn new(sit: &Situation, mode: VarMode) -> Self {
        let owner = (0..=u32::MAX).find(|&id| !sit.entities.iter().any(|e| e.id as u32 == id)).unwrap();
        let targets: Vec<_> = sit.entities.iter().map(|e| Target {
            id: e.id, x: e.x, y: e.y, radius: e.radius,
        }).collect();
        let mut teams = vec![(i64::from(owner), sit.shooter_team)];
        teams.extend(sit.entities.iter().map(|e| (e.id, e.team)));
        let ctx = ScoringContext {
            x0: sit.x0, y0: sit.y0, flip: sit.flip, step: COARSE_STEP,
            mask: &sit.mask, targets: &targets, limit: sit.limit,
            shooter_id: i64::from(owner), teams: &teams,
        };
        let ai = GraphwarFunctionEvolutionator::from_context(&ctx, mode, false);
        Self { ai, owner, origin: (sit.x0, sit.y0), flip: sit.flip }
    }

    fn evaluate(&mut self, tokens: &[Token], step: f64) -> Score {
        self.detail(tokens, step).1
    }

    fn detail(&mut self, tokens: &[Token], step: f64) -> (Evaluation, Score) {
        let prepared = graphwar_function_evolutionator::prepare_score_function(
            tokens, self.ai.mode, self.origin, self.flip,
        );
        let (evaluation, kills, friendly) = self.ai.score_with_contacts(&prepared, self.owner, step);
        (evaluation, Score { score: evaluation.score, dist: evaluation.dist, kills, friendly })
    }
}

// ---------------------------------------------------------------------------
// 进化过程的可读记录
// ---------------------------------------------------------------------------

/// 一个个体是怎么来的。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Origin {
    /// 从上一轮继承。普通模式先简化，微分方程模式取当前函数。
    Clone,
    /// 单亲子代。微调或片段替换（`0x4ee3a0`）。
    Factory,
    /// 槽号 ≥ 上一代长度 ⇒ 随机新生（`0x51b82c jbe 0x51b900`）。
    RandomParent,
    /// 普通搜索在坐标修正前判长，原序列超限。
    OverLength(usize),
    /// 代末前 3 名精评不一致 ⇒ 整条换新（`0x51c3ea`）。
    Replaced,
}

impl Origin {
    pub fn label(self) -> &'static str {
        match self {
            Origin::Clone => "克隆",
            Origin::Factory => "微调或片段替换",
            Origin::RandomParent => "随机父代",
            Origin::OverLength(_) => "超长改为零",
            Origin::Replaced => "精评不一致->换新",
        }
    }
}

/// 一个候选函数的完整画像。
#[derive(Debug, Clone)]
pub struct Candidate {
    pub tokens: Vec<Token>,
    /// `_scaffold::token::to_text` 的产物（`0x4ec160`，`docs/119` 逐字符对拍 1032/1032）。
    pub text: String,
    pub score: Score,
    /// 精评失败换新或旧算法最后简化时，保留得分对应的原始表达式。
    pub scored_source: Option<Vec<Token>>,
    pub origin: Origin,
    /// 属于哪个槽（0..s）。
    pub slot: usize,
}

impl Candidate {
    fn new(tokens: Vec<Token>, score: Score, origin: Origin, slot: usize) -> Self {
        let text = to_text(&tokens);
        Self { tokens, text, score, scored_source: None, origin, slot }
    }

    /// 是否超复杂度上限（吃 −5e7；Normal 模式下评分长度为 `source_len + 2`）。
    pub fn over_limit(&self, limit: u32) -> bool {
        self.over_limit_in_mode(limit, VarMode::Normal)
    }

    /// 按模式判断是否超复杂度上限（Normal: `source_len + 2 > limit`；DiffEq: `source_len > limit`）。
    pub fn over_limit_in_mode(&self, limit: u32, mode: VarMode) -> bool {
        let source = self.scored_source.as_ref().unwrap_or(&self.tokens);
        let scored_len = source.len() + usize::from(mode == VarMode::Normal) * 2;
        scored_len as u32 > limit
    }
}

/// 一代的记录。
#[derive(Debug, Clone)]
pub struct Generation {
    pub index: u32,
    /// 本代造了多少个个体（= 种群）。
    pub born: usize,
    /// 本代截断后的存活者数（= s）。
    pub survivors: usize,
    /// 本代冠军（截断后第一名）。
    pub champion: Candidate,
    /// 本代存活者的完整名单（降序，`len == survivors`）。
    pub ranking: Vec<Candidate>,
    /// 前 3 名里被"精评不一致"顶掉的槽位（升序）。
    pub replaced: Vec<usize>,
    /// 粗评 vs 精评的分歧细节（`(名次, 粗净命中, 精净命中, 粗 dist, 精 dist)`）。
    pub fine_disagreements: Vec<(usize, i64, i64, f64, f64)>,
}

/// 一次"思考"的完整记录。
#[derive(Debug, Clone)]
pub struct Report {
    pub params: Params,
    /// 若来源是关卡难度值，记下它（见 [`evolution_trials::difficulty_params`]）。
    pub difficulty: Option<u32>,
    pub mode: VarMode,
    pub generations: Vec<Generation>,
    /// 最终交出去的那条函数（= 最后一代的第一个存活者）。
    pub winner: Candidate,
    /// 普通模式每代粗评加前三名精评，旧算法精评数取决于通过顺序。
    pub evaluations: u64,
    /// 是否撞到墙钟预算（原版调用方无法得知这一点，`docs/93` §2.2）。
    pub truncated: bool,
}

impl Report {
    /// 一句话结论：它是靠什么赢的。
    pub fn why(&self) -> String {
        let w = &self.winner;
        if let Some(scored) = &w.scored_source {
            if w.origin == Origin::Replaced {
                return format!("原候选 {} 的粗评和精评不一致。换新后仍显示原候选的粗评分，新函数未重评。", to_text(scored));
            }
        }
        let net = w.score.net_hits();
        let over = if w.over_limit_in_mode(self.params.limit, self.mode) {
            "（超上限，吃了 −5e7）"
        } else {
            ""
        };
        if net > 0 {
            format!(
                "打死 {} 名敌人、误伤 {} 名自己人（净 {}），距离项 {:.3}，{} 个 token{}",
                w.score.kills,
                w.score.friendly,
                net,
                w.score.dist,
                w.tokens.len(),
                over
            )
        } else if w.score.dist < DIST_SENTINEL {
            format!("没有命中，未命中敌方的距离项为 {:.3}", w.score.dist)
        } else {
            format!(
                "谁都没打到（净命中 {}，距离项还是哨兵 1e6），只是同批里最不差的那条",
                net
            )
        }
    }
}

/// 进化的设置。
#[derive(Debug, Clone)]
pub struct Settings {
    pub params: Params,
    pub mode: VarMode,
    pub difficulty: Option<u32>,
    /// 只跑前 `n` 代（`None` = 按 `params.generations`）。
    /// 用途：难度 6 在真机上会被 25 s 截断，本地复算时可以只跑一段做对照。
    pub max_generations: Option<u32>,
    /// 墙钟预算（秒）。`None` = 不限时（测试与可复现演示用）。
    pub budget_secs: Option<f64>,
}

impl Settings {
    /// 按**关卡难度值**建设置（真链路：`bot_added_event` 载荷 +0x10）。
    pub fn from_difficulty(difficulty: u32, mode: VarMode) -> Self {
        Self {
            params: evolution_trials::difficulty_params(difficulty),
            mode,
            difficulty: Some(difficulty),
            max_generations: None,
            budget_secs: None,
        }
    }

    /// 按 `docs/AI.md` 的六档建设置（那是**实测**的一套参数组合，不是关卡难度值）。
    pub fn from_level(level: u8, mode: VarMode) -> Self {
        Self {
            params: evolution_trials::params(level),
            mode,
            difficulty: None,
            max_generations: None,
            budget_secs: None,
        }
    }
}

fn rng_from_seed(seed: u64) -> ChaCha12 {
    let mut key = [0u8; 32];
    key[..8].copy_from_slice(&seed.to_le_bytes());
    ChaCha12::from_seed(&key)
}

/// 用工作线程的单代函数逐轮记录首次出手。仅对解释信息排序，生成、取舍及
/// 随机读均由原循环执行。固定种子便于复算，实际操作系统线程的熵未知。
pub fn explain(sit: &Situation, settings: &Settings, seed: u64) -> Report {
    let mode = settings.mode;
    let p = settings.params.for_mode(mode);
    let mut scorer = Scorer::new(sit, mode);
    scorer.ai.limit = p.limit;
    let mut rng = rng_from_seed(seed);
    let mut next = || rng.next_u64();
    let mut words = Words::new(&mut next);
    let mut evaluations = 0u64;
    let per = p.per_slot.max(1) as usize;
    let gens = settings.max_generations.unwrap_or(p.generations).min(p.generations);
    let mut population = Vec::new();
    let mut old_best = FunctionResult::with_evaluation(
        Vec::new(), Evaluation { score: 0., dist: 0., hits: 0, esi: 0 },
    );
    let mut winner = Candidate::new(
        Vec::new(),
        Score { score: 0., dist: old_best.dist, kills: 0, friendly: 0 },
        Origin::Clone, 0,
    );
    let mut history = Vec::new();
    let mut truncated = false;
    let started = std::time::Instant::now();
    for index in 0..gens {
        if settings.budget_secs.is_some_and(|s| started.elapsed().as_secs_f64() > s) {
            truncated = true;
            break;
        }
        let mut coarse = Vec::with_capacity(p.population as usize);
        let mut fine = Vec::new();
        let mut lengths = Vec::new();
        let mut score = |tokens: &[Token], phase: Phase| {
            let (result, detail) = scorer.detail(tokens, phase.step());
            evaluations += 1;
            match phase {
                Phase::Coarse => coarse.push((coarse.len(), tokens.to_vec(), detail)),
                Phase::Fine => fine.push(detail),
            }
            result
        };
        let inherited = population.len();
        let mut accepted = None;
        match mode {
            VarMode::Normal => {
                population = evolution_trials::generation_with_lengths(
                    &population, &p, mode, &mut words, &mut score, |len| lengths.push(len),
                );
            }
            VarMode::DiffEq => {
                let simplified = old_best.function.simplify();
                let raw = old_best.function.clone();
                if graphwar_function_evolutionator::select_candidate(
                    &mut old_best, &raw, &simplified, p.population, mode, &mut words,
                    |t, phase| (score(t, phase), ()),
                ) {
                    accepted = Some(fine.len() - 1);
                }
            }
        }
        let born = coarse.len();
        coarse.sort_by(|a, b| graphwar_function_evolutionator::score_ordering(b.2.score, a.2.score));
        let mut fine_disagreements = Vec::new();
        let mut replaced = Vec::new();
        for (rank, check) in fine.iter().enumerate() {
            let initial = coarse[rank].2;
            let differs = match mode {
                VarMode::Normal => initial.net_hits() != check.net_hits()
                    || (initial.dist - check.dist).abs() > graphwar_function_evolutionator::CONSISTENCY_TOL,
                VarMode::DiffEq => Some(rank) != accepted,
            };
            if differs {
                fine_disagreements.push((rank, initial.net_hits(), check.net_hits(), initial.dist, check.dist));
                if mode == VarMode::Normal {
                    replaced.push(rank);
                }
            }
        }
        let ranking = match mode {
            VarMode::Normal => population.iter().zip(coarse).enumerate().map(|(rank, (ind, (i, source, score)))| {
                let slot = i / per;
                let origin = if replaced.contains(&rank) {
                    Origin::Replaced
                } else if lengths[i] > p.limit as usize {
                    Origin::OverLength(lengths[i])
                } else if i % per != 0 {
                    Origin::Factory
                } else if slot < inherited {
                    Origin::Clone
                } else {
                    Origin::RandomParent
                };
                let mut c = Candidate::new(ind.function.tokens().to_vec(), score, origin, slot);
                if origin == Origin::Replaced {
                    c.scored_source = Some(source);
                }
                c
            }).collect::<Vec<_>>(),
            VarMode::DiffEq => {
                if let Some(rank) = accepted {
                    let (i, tokens, detail) = coarse.swap_remove(rank);
                    let origin = match i {
                        0 => Origin::Clone,
                        1..=20 => Origin::RandomParent,
                        _ => Origin::Factory,
                    };
                    winner = Candidate::new(tokens, detail, origin, i);
                }
                vec![winner.clone()]
            }
        };
        if let Some(first) = ranking.first() {
            winner = first.clone();
        }
        history.push(Generation {
            index, born, survivors: ranking.len(), champion: winner.clone(), ranking,
            replaced, fine_disagreements,
        });
    }
    if mode == VarMode::DiffEq {
        let simplified = MathFunction::simplify_recursive(&winner.tokens, &mut 0);
        if simplified.len() != winner.tokens.len() {
            winner.scored_source = Some(std::mem::replace(&mut winner.tokens, simplified));
            winner.text = to_text(&winner.tokens);
        }
    }
    Report {
        params: p, difficulty: settings.difficulty, mode, generations: history,
        winner, evaluations, truncated,
    }
}

// ---------------------------------------------------------------------------
// 文本渲染
// ---------------------------------------------------------------------------

/// 把一次"思考"渲染成给人看的文本。
pub fn render(sit: &Situation, report: &Report, verbose: bool) -> String {
    let mut out = String::new();
    let p = report.params;
    out.push_str("=== 局面 ===\n");
    out.push_str(&format!(
        "射手 ({:.2}, {:.2}) flip={} 队伍={} · 障碍占用 {} 像素 · 场上实体 {} 个\n",
        sit.x0,
        sit.y0,
        sit.flip,
        sit.shooter_team,
        sit.occupied_pixels(),
        sit.entities.len()
    ));
    for e in &sit.entities {
        out.push_str(&format!(
            "  - id={} ({:.2}, {:.2}) r={:.2} 队伍={}{}\n",
            e.id,
            e.x,
            e.y,
            e.radius,
            e.team,
            if e.is_target { " [靶]" } else { " [士兵]" }
        ));
    }

    out.push_str("\n=== 参数 ===\n");
    match report.difficulty {
        Some(d) => out.push_str(&format!(
            "关卡难度值 {d}（`bot_added_event` 载荷 +0x10）\n"
        )),
        None => out.push_str("六档难度（`docs/AI.md` §1 的实测参数组合）\n"),
    }
    let selection = match report.mode {
        VarMode::Normal => format!(
            "每槽 {} 条，每代保留 {} 条，精评前 {FINE_RANKS} 名",
            p.per_slot, p.population / p.per_slot.max(1),
        ),
        VarMode::DiffEq => "按粗评顺序精评，首个通过者入选，全未通过时沿用原函数".into(),
    };
    out.push_str(&format!(
        "代数 {} · 每代粗评 {} 条 · 复杂度上限 {}\n模式 {:?} · {}\n",
        p.generations, p.population, p.limit, report.mode, selection,
    ));
    out.push_str(&format!(
        "粗评步长 {COARSE_STEP} · 精评步长 {FINE_STEP} · 总评分次数 {} · 超时={}\n",
        report.evaluations, report.truncated,
    ));

    out.push_str("\n=== 逐代 ===\n");
    for g in &report.generations {
        let c = &g.champion;
        out.push_str(&format!(
            "第 {:4} 代：造 {} → 留 {} | 冠军 {:>12.1} 分 净命中 {:>3} 长 {:>2} | {}\n",
            g.index,
            g.born,
            g.survivors,
            c.score.score,
            c.score.net_hits(),
            c.tokens.len(),
            truncate(&c.text, 58)
        ));
        if !g.replaced.is_empty() {
            out.push_str(&format!(
                "            精评不一致 → 换掉名次 {:?}（名次,粗净,精净,粗dist,精dist = {:?}）\n",
                g.replaced, g.fine_disagreements
            ));
        }
        if report.mode == VarMode::DiffEq && !g.fine_disagreements.is_empty() {
            out.push_str(&format!("            精评跳过 {} 条\n", g.fine_disagreements.len()));
        }
        if verbose {
            for (rank, cand) in g.ranking.iter().enumerate().take(3) {
                out.push_str(&format!(
                    "            #{rank} {:>12.1} 净{:>3} 长{:>2} {:<10} {}\n",
                    cand.score.score,
                    cand.score.net_hits(),
                    cand.tokens.len(),
                    cand.origin.label(),
                    truncate(&cand.text, 50)
                ));
            }
        }
    }

    out.push_str("\n=== 最终选择 ===\n");
    let w = &report.winner;
    out.push_str(&format!("函数：{}\n", w.text));
    out.push_str(&format!(
        "分数 {:.1}（净命中 {} = 击杀 {} − 误伤 {}；距离项 {:.3}；长度 {}）\n",
        w.score.score,
        w.score.net_hits(),
        w.score.kills,
        w.score.friendly,
        w.score.dist,
        w.tokens.len()
    ));
    if w.origin != Origin::Replaced {
        if let Some(source) = &w.scored_source {
            out.push_str(&format!("最终简化前的计分函数为 {}\n", to_text(source)));
        }
    }
    out.push_str(&format!("为什么是它：{}\n", report.why()));
    out
}

fn truncate(s: &str, n: usize) -> String {
    if s.chars().count() <= n {
        s.to_string()
    } else {
        let mut out: String = s.chars().take(n).collect();
        out.push('…');
        out
    }
}

/// 把 token 序列变成函数文本（薄包装，方便 example 里少一个 import）。
pub fn text_of(tokens: &[Token]) -> String {
    to_text(tokens)
}

/// 该序列是否含某个 tag（粗筛用）。
pub fn contains_tag(tokens: &[Token], tag: Function) -> bool {
    tokens.iter().any(|t| t.tag() == tag)
}

/// 一个最小的示范局面：射手在原点，两个敌人在斜前方，一个自己在近处。
pub fn demo_situation() -> Situation {
    let mut sit = Situation::empty(0.0, 0.0, false, 0, 15);
    sit.entities.push(Entity::soldier(101, -10.0, 2.0, 0.5, 1));
    sit.entities.push(Entity::soldier(102, 12.0, -3.0, 0.5, 1));
    sit.entities.push(Entity::soldier(103, 5.0, 1.5, 0.5, 0));
    sit
}
