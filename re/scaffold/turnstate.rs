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

/// 原版 `handle_tick`（`0x470840`）第 ② 段的判定：**这一 tick 要不要自动结算这一回合**。
///
/// 反汇编（`0x470989`–`0x4709ec`，见 `docs/14` §11.3）逐条对应：
///
/// ```text
/// 0x470989  cmp BYTE [self+0x120], 2      ; state == WaitingForFunctions
/// 0x470999  call TurnManager::get_end_of_turn_tick
/// 0x4709d7  cmp eax, 1                    ; 取到了截止 tick（`Some`）
/// 0x4709dc  cmp tick, end                 ; now_tick >= end_of_turn_tick
/// 0x4709e0  cmp BYTE [self+0x11c], 0      ; "有人在等"标志
/// 0x4709ec  call fire_functions           ; ⇒ 自动开火
/// ```
///
/// 这条就是 `docs/117` §6 记的"回合超时的**检测**没有证据"：检测点在这里，
/// 判据是**时钟**（`end_of_turn_tick`），不是"谁按了按钮"。本函数只做判定，
/// 不接线——`Match` 上没有 `[+0x11c]` 那一位（`docs/14` §11.3 的"未接线"）。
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

#[cfg(test)]
mod tests {
    use super::*;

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
