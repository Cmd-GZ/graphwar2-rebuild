//! 回合状态机（观测自真实对局的 `GameStateInfo` 序列）。
//!
//! 抓包得到的顺序（每一回合都相同）：
//!
//! ```text
//! WaitingForFunctions
//!   --(玩家开火)-->          CalculatingResults
//!   --(算出结果)-->          SynchronizingResults
//!   --(到激活 tick)-->       ExecutingResults
//!   --(回合结束)-->          WaitingForFunctions
//! ```
//!
//! 全局还有 `Setup`（开局）与 `EndingGame`（分出胜负后）。
//!
//! 观测依据（一局 3 回合的完整序列，含一次 `EndingGame`）：
//!
//! ```text
//! Setup → WaitingForFunctions → CalculatingResults → SynchronizingResults
//!       → ExecutingResults → WaitingForFunctions → … → EndingGame → Setup
//! ```
//!
//! 原版枚举和结果判据在 `graphwar_game_state_manager`。这里保留离线转换、
//! 旧工具的类型导出及数字输出，运行中的客户端不借此推进状态。

pub use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_game_state_manager::GraphwarGameResult;
use crate::graphwar_mode_manager::TimeMode;
use crate::_scaffold::server::TICKS_PER_SECOND;

impl GraphwarGameResult {
    /// Parses a decided outcome byte (`0..=2`), returning `None` for undecided sentinel values.
    pub const fn from_u8(raw: u8) -> Option<Self> {
        match raw {
            0 => Some(Self::Team1),
            1 => Some(Self::Team2),
            2 => Some(Self::Draw),
            _ => None,
        }
    }

    /// Resolves the match outcome from team survival flags and whether a turn limit is configured.
    /// When both teams still have living entities, a configured turn limit awards victory to `Team2`.
    pub const fn from_alive(team1: bool, team2: bool, limit_set: bool) -> Self {
        match (team1, team2) {
            (true, false) => Self::Team1,
            (false, true) => Self::Team2,
            (true, true) if limit_set => Self::Team2,
            _ => Self::Draw,
        }
    }
}

/// Raw machine probes also cover disabled payloads and noncanonical tags.
/// No Rust enum is created from these words.
#[repr(C)]
#[derive(Default, Debug, Copy, Clone)]
pub struct RawDeadline {
    pub flag: u32,
    pub tick: u32,
}

impl From<(u32, u32)> for RawDeadline {
    fn from((flag, tick): (u32, u32)) -> Self {
        Self { flag, tick }
    }
}

impl From<Option<u32>> for RawDeadline {
    fn from(tick: Option<u32>) -> Self {
        Self { flag: u32::from(tick.is_some()), tick: tick.unwrap_or_default() }
    }
}

impl RawDeadline {
    pub fn words(self) -> (u32, u32) {
        (self.flag, self.tick)
    }

    pub(crate) fn take(&mut self) {
        self.flag = 0;
    }

    pub(crate) fn replace(&mut self, tick: u32) {
        *self = (1, tick).into();
    }

    // Room, panel and queued event inspect different widths.
    pub(crate) fn is_some(self) -> bool {
        self.flag == 1
    }

    pub(crate) fn unwrap(self) -> u32 {
        assert!(self.is_some());
        self.tick
    }

    pub(crate) fn as_ref(&self) -> Option<&u32> {
        (self.flag & 1 != 0).then_some(&self.tick)
    }

    pub(crate) fn unwrap_or(self, default: u32) -> u32 {
        if self.flag as u8 == 0 { default } else { self.tick }
    }
}

/// 驱动状态机的事件。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnEvent {
    /// 玩家开火
    Fire,
    /// 结算完成（服务端算出结果）
    ResultsComputed,
    /// 到达激活 tick
    Activate,
    /// 回合结束
    TurnEnded,
    /// 分出胜负
    GameEnded,
    /// 开局（`Setup` -> 第一回合）
    GameStarted,
    /// 回到房间重开
    Reset,
}

/// 一次状态迁移。返回 `None` 表示该事件在当前状态下无意义（忽略）。
pub fn next_state(state: GameState, event: TurnEvent) -> Option<GameState> {
    use GameState::*;
    use TurnEvent::*;
    Some(match (state, event) {
        (Setup, GameStarted) => WaitingForFunctions,
        (WaitingForFunctions, Fire) => CalculatingResults,
        (CalculatingResults, ResultsComputed) => SynchronizingResults,
        (SynchronizingResults, Activate) => ExecutingResults,
        (ExecutingResults, TurnEnded) => WaitingForFunctions,
        (ExecutingResults, GameEnded) => EndingGame,
        (EndingGame, Reset) => Setup,
        _ => return None,
    })
}

/// 旧离线工具按传入的等待标志决定是否自动开火。
///
/// 线上逻辑见 `GraphwarGameStateManager::handle_tick`。Linux 0x470989 检查状态，
/// 0x4709ce 取截止值，0x4709d7..0x4709de 检查有效性并按无符号时刻比较。
/// 0x4709e0 的 +0x11c 在复原端对应 `is_server`，与这里的离线标志语义不同。
pub fn should_auto_fire(
    state: GameState,
    now_tick: i64,
    end_of_turn_tick: Option<i64>,
    waiting_for_functions: bool,
) -> bool {
    state == GameState::WaitingForFunctions
        && waiting_for_functions
        && matches!(end_of_turn_tick, Some(end) if now_tick >= end)
}

/// Linux 0x478133..0x478236，旧工具按 Linux 的字节表示比较结果。
pub fn winner_byte(team1_alive: bool, team2_alive: bool, turn_limit_set: bool) -> u8 {
    GraphwarGameResult::from_alive(team1_alive, team2_alive, turn_limit_set) as u8
}

/// Turn budget for the offline model and its event checks.
pub const fn time_mode_turn_ticks(mode: TimeMode) -> Option<u32> {
    match mode.seconds() {
        Some(seconds) => Some(seconds * TICKS_PER_SECOND as u32),
        None => None,
    }
}

/// Unknown names and untimed turns have no deadline in the offline model.
pub fn turn_duration_ticks(time_mode: &str) -> Option<i64> {
    time_mode_turn_ticks(TimeMode::from_str(time_mode)?).map(i64::from)
}

/// Preserve the signed offline timeline. The live turn manager wraps at u32.
pub fn end_of_turn_tick(turn_start_tick: i64, time_mode: &str) -> Option<i64> {
    turn_duration_ticks(time_mode).map(|duration| turn_start_tick + duration)
}

pub fn end_of_turn_tick_wire(turn_start_tick: i64, time_mode: &str) -> i64 {
    end_of_turn_tick(turn_start_tick, time_mode).unwrap_or(0)
}

/// Outcome of a single turn-clock check.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnAction {
    /// Turn has not timed out (or has already auto-fired).
    Nothing,
    /// Turn deadline reached: submit pending functions immediately.
    AutoFire,
}

/// 60 Hz turn countdown and timeout auto-fire tracker for offline/flow harnesses.
#[derive(Debug, Clone)]
pub struct TurnClock {
    time_mode: TimeMode,
    elapsed_ticks: i64,
    tick_remainder: f64,
    auto_fired: bool,
    auto_fired_total: i64,
}

impl Default for TurnClock {
    fn default() -> Self {
        TurnClock::new(5) // TimerInf
    }
}

impl TurnClock {
    /// Creates a turn clock for `time_mode` (`0 = Timer30s .. 4 = Timer5m, 5 = TimerInf`).
    pub fn new(time_mode: u8) -> Self {
        TurnClock {
            time_mode: time_mode_at(time_mode),
            elapsed_ticks: 0,
            tick_remainder: 0.0,
            auto_fired: false,
            auto_fired_total: 0,
        }
    }

    /// Updates `time_mode` and resets the current turn timer.
    pub fn set_time_mode(&mut self, time_mode: u8) {
        self.time_mode = time_mode_at(time_mode);
        self.restart();
    }

    /// Resets elapsed ticks and clears the per-turn auto-fire latch.
    pub fn restart(&mut self) {
        self.elapsed_ticks = 0;
        self.tick_remainder = 0.0;
        self.auto_fired = false;
    }

    /// Returns the turn duration in 60 Hz ticks, or `None` for `TimerInf`.
    pub fn turn_duration_ticks(&self) -> Option<i64> {
        time_mode_turn_ticks(self.time_mode).map(i64::from)
    }

    /// Returns the deadline tick relative to the start of the turn.
    pub fn end_of_turn_tick(&self) -> Option<i64> {
        self.turn_duration_ticks()
    }

    /// Advances the clock by `seconds` (accumulating fractional 60 Hz ticks) and returns total elapsed ticks.
    pub fn advance(&mut self, seconds: f64) -> i64 {
        if seconds > 0.0 {
            self.tick_remainder += seconds * TICKS_PER_SECOND as f64;
            let whole = self.tick_remainder.floor();
            self.tick_remainder -= whole;
            self.elapsed_ticks += whole as i64;
        }
        self.elapsed_ticks
    }

    /// Returns remaining seconds clamped to `0.0`, or `None` for `TimerInf`.
    pub fn seconds_left(&self) -> Option<f64> {
        let total = self.turn_duration_ticks()? as f64;
        Some(
            ((total - self.elapsed_ticks as f64)
                / TICKS_PER_SECOND as f64)
                .max(0.0),
        )
    }

    /// Returns elapsed whole ticks in the current turn.
    pub fn elapsed_ticks(&self) -> i64 {
        self.elapsed_ticks
    }

    /// Evaluates whether the turn should auto-fire given `in_flight` and `running` match flags.
    pub fn decide(&mut self, in_flight: bool, running: bool) -> TurnAction {
        if self.auto_fired {
            return TurnAction::Nothing;
        }
        let state = if !running {
            GameState::EndingGame
        } else if in_flight {
            GameState::ExecutingResults
        } else {
            GameState::WaitingForFunctions
        };
        let waiting = running && !in_flight;
        if should_auto_fire(state, self.elapsed_ticks, self.end_of_turn_tick(), waiting) {
            self.auto_fired = true;
            self.auto_fired_total += 1;
            TurnAction::AutoFire
        } else {
            TurnAction::Nothing
        }
    }

    /// Returns the cumulative count of auto-fires triggered by this clock.
    pub fn auto_fired_total(&self) -> i64 {
        self.auto_fired_total
    }

    /// Captures a read-only [`ClockSnapshot`] of the current turn timer state.
    pub fn snapshot(&self) -> ClockSnapshot {
        ClockSnapshot {
            time_mode: self.time_mode as u8,
            duration_ticks: self.turn_duration_ticks(),
            elapsed_ticks: self.elapsed_ticks,
            seconds_left: self.seconds_left(),
            auto_fired: self.auto_fired,
            auto_fired_total: self.auto_fired_total,
        }
    }
}

/// Read-only snapshot of [`TurnClock`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ClockSnapshot {
    pub time_mode: u8,
    pub duration_ticks: Option<i64>,
    pub elapsed_ticks: i64,
    pub seconds_left: Option<f64>,
    pub auto_fired: bool,
    pub auto_fired_total: i64,
}

fn time_mode_at(index: u8) -> TimeMode {
    TimeMode::from_u8(index).unwrap_or(TimeMode::TimerInf)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deadline_keeps_offline_width_and_fallbacks() {
        let mut clock = TurnClock::new(5);
        let start = i64::from(u32::MAX);
        for (index, name, duration) in [
            (0, "Timer30s", 1800),
            (1, "Timer1m", 3600),
            (2, "Timer2m", 7200),
            (3, "Timer3m", 10800),
            (4, "Timer5m", 18000),
        ] {
            clock.set_time_mode(index);
            assert_eq!(clock.turn_duration_ticks(), Some(duration));
            assert_eq!(end_of_turn_tick_wire(start, name), start + duration);
            assert_eq!(end_of_turn_tick(-duration, name), Some(0));
        }
        for name in ["TimerInf", "timer1m", "Timer1m ", "", "Timer4m"] {
            assert_eq!(end_of_turn_tick(start, name), None);
            assert_eq!(end_of_turn_tick_wire(start, name), 0);
        }
        for index in [5, 6, 255] {
            clock.set_time_mode(index);
            assert_eq!(clock.snapshot().time_mode, 5);
            assert_eq!(clock.end_of_turn_tick(), None);
        }
    }

    /// 真实对局里观察到的状态序列（相邻重复已去掉）。
    const CAPTURED: [GameState; 14] = [
        GameState::Setup,
        GameState::WaitingForFunctions,
        GameState::CalculatingResults,
        GameState::SynchronizingResults,
        GameState::ExecutingResults,
        GameState::WaitingForFunctions,
        GameState::CalculatingResults,
        GameState::SynchronizingResults,
        GameState::ExecutingResults,
        GameState::WaitingForFunctions,
        GameState::CalculatingResults,
        GameState::SynchronizingResults,
        GameState::ExecutingResults,
        GameState::EndingGame,
    ];

    /// 与上面状态序列一一对应的事件（从抓包的事件流推出，共 13 次迁移）。
    const EVENTS: [TurnEvent; 13] = [
        TurnEvent::GameStarted,
        TurnEvent::Fire,
        TurnEvent::ResultsComputed,
        TurnEvent::Activate,
        TurnEvent::TurnEnded,
        TurnEvent::Fire,
        TurnEvent::ResultsComputed,
        TurnEvent::Activate,
        TurnEvent::TurnEnded,
        TurnEvent::Fire,
        TurnEvent::ResultsComputed,
        TurnEvent::Activate,
        TurnEvent::GameEnded,
    ];

    #[test]
    fn reproduces_captured_state_sequence() {
        let mut state = CAPTURED[0];
        for (i, ev) in EVENTS.iter().enumerate() {
            state = next_state(state, *ev)
                .unwrap_or_else(|| panic!("第 {i} 个事件 {ev:?} 在 {state:?} 下无迁移"));
            let expect = CAPTURED[i + 1];
            assert_eq!(state, expect, "第 {i} 步：得到 {state:?}，抓包是 {expect:?}");
        }
    }

    #[test]
    fn state_names_round_trip() {
        for s in CAPTURED {
            assert_eq!(GameState::from_str(s.as_str()), Some(s));
        }
        assert_eq!(GameState::from_str("Nope"), None);
    }

    #[test]
    fn meaningless_events_are_ignored() {
        assert_eq!(next_state(GameState::WaitingForFunctions, TurnEvent::Activate), None);
        assert_eq!(next_state(GameState::Setup, TurnEvent::Reset), None);
    }
}
