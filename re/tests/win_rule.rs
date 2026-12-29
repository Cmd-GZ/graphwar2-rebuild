//! 0x473520 按生命表查队伍。0x475a64 检查上限，0x478133..0x478236 写结果字节。
//! 冻结目录含 401 份回放和两份清单。217 份进入 EndingGame。见 docs/06 §139。
//! 复核 .reference/venv/bin/python tools/replay_endings_oracle.py --check
//! 以及 .reference/venv/bin/python tools/gen_test_expectations3.py --check

use gw2_rebuild::_scaffold::replaydiff::{Inputs, Replay};
use gw2_rebuild::_scaffold::offline_match::{Ending, EndingReason, Match};
use gw2_rebuild::_scaffold::shot_settle::Target;
use gw2_rebuild::_scaffold::turn_probe::Team;
use gw2_rebuild::_scaffold::server::RoomState;
use serde_json::json;

const TEAM_1: u8 = Team::One.id();
const TEAM_2: u8 = Team::Two.id();

fn room() -> RoomState {
    RoomState {
        room_name: "Graphwar Game".into(),
        game_state: "Setup".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "Timer1m".into(),
    }
}

fn soldier(id: i64, x: f64, y: f64) -> Target {
    Target { id, x, y, radius: 0.5 }
}

/// 打靶关的真值形态（`docs/123` §2.1 的回放逐条）：
/// `Team1` = 一个玩家 + 一名士兵；`Team2` = **只有靶子，一个士兵都没有**。
fn target_level() -> Match {
    let mut m = Match::new(room(), vec![], vec![soldier(10, -5.0, -5.1)], (0, 0));
    m.set_team(10, TEAM_1);
    m.load_live_target(1099, TEAM_2);
    m.load_live_target(1100, TEAM_2);
    m
}

/// 对战关的真值形态：两队各一名士兵，没有靶子。
fn versus_level() -> Match {
    let mut m = Match::new(
        room(),
        vec![],
        vec![soldier(10, -5.0, -5.1), soldier(20, 5.0, -5.1)],
        (0, 0),
    );
    m.set_team(10, TEAM_1);
    m.set_team(20, TEAM_2);
    m
}

// ---------------------------------------------------------------------------
// 0. **真终局局面**（冻结语料里逐份读出来的，见文件头 W 段）
// ---------------------------------------------------------------------------

fn truth(section: &str, key: &str) -> &'static str {
    include_str!("../fixtures/test_expectation_truth3.tsv")
        .lines()
        .find_map(|line| {
            let mut fields = line.split('\t');
            if fields.next()? == section && fields.next()? == key {
                fields.next()
            } else {
                None
            }
        })
        .unwrap_or_else(|| panic!("missing {section}/{key}"))
}

// 只重建队伍、身份和生命记录。特意不给 PosInfo，胜负与碰撞是两条路径。
fn match_from_corpus(section: &str) -> Match {
    let mut stream = String::new();
    let mut send = |event| {
        stream.push_str(&json!({"tick":1,"event":event}).to_string());
        stream.push('\n');
    };
    for part in truth(section, "composition").split('|') {
        let [id, side, kind, life]: [&str; 4] =
            part.split(':').collect::<Vec<_>>().try_into().unwrap();
        let id = id.parse::<u32>().unwrap();
        let team = ["Team1", "Team2"][side.parse::<usize>().unwrap()];
        send(json!({"TeamInfo":{"entity_id":id,"team":team}}));
        if kind == "target" {
            send(json!({"TargetInfo":{"target_id":id}}));
        }
        match life {
            "a" | "d" => send(json!({"LifeInfo":{"entity_id":id,"alive":life=="a"}})),
            "-" => assert_eq!(kind, "player"),
            _ => panic!("unknown life {life}"),
        }
    }
    let replay = Replay::from_bytes(stream.as_bytes()).unwrap();
    Inputs::scan(&replay, replay.msgs.len()).offline_match(1)
}

fn kinds(msgs: &[String]) -> Vec<String> {
    msgs.iter()
        .map(|m| {
            gw2_rebuild::_scaffold::protocol::parse_message(m)
                .expect("应为合法消息")
                .kind
        })
        .collect()
}

// ---------------------------------------------------------------------------
// 1. 两种关卡各打一条 —— 但**判出来的东西一模一样**
// ---------------------------------------------------------------------------

#[test]
fn target_level_all_cleared_is_a_win() {
    let mut m = target_level();
    // 靶子还在：不结束
    assert_eq!(m.ending(), None, "靶子还在 ⇒ 继续");
    // 一发打掉两个靶子（等价于两条 LifeInfo{alive:false}）
    assert!(m.kill_target(1099));
    assert!(m.kill_target(1100));
    assert_eq!(m.targets_alive(), 0);
    // Team2 的实体只剩靶子 ⇒ Team2 全灭 ⇒ 人类（Team1）胜
    assert_eq!(
        m.ending(),
        Some(Ending { reason: EndingReason::TeamWiped, winner: Some(TEAM_1) })
    );
    let out = m.end_turn();
    assert_eq!(kinds(&out), vec!["TurnCountInfo", "GameStateInfo"]);
    assert!(out[1].contains("EndingGame"));
}

#[test]
fn versus_level_enemy_wiped_is_a_win() {
    let mut m = versus_level();
    assert_eq!(m.ending(), None, "两边都有人 ⇒ 继续");
    m.soldiers.retain(|t| t.id != 20);
    assert_eq!(m.ending(), None, "只移走碰撞圆，生命记录仍存活");
    m.handle_entity_removed(20);
    assert_eq!(
        m.ending(),
        Some(Ending { reason: EndingReason::TeamWiped, winner: Some(TEAM_1) })
    );
    let out = m.end_turn();
    assert_eq!(kinds(&out), vec!["TurnCountInfo", "GameStateInfo"]);
    assert!(out[1].contains("EndingGame"));
}

/// 两份原版结算 1782640359 和 1782640836 的胜方字节均为 0。
#[test]
fn wiped_team_goes_through_the_same_predicate_in_both_level_kinds() {
    let t = match_from_corpus("W01/target_level");
    let v = match_from_corpus("W01/versus_level");
    assert!(!t.teams.contains_key(&349), "已移除的士兵不能记作死者");
    assert_eq!(t.life().get_alive(347), None);
    assert_eq!(t.life().get_alive(350), Some(false));
    assert_eq!(t.ending(), Some(Ending { reason: EndingReason::TeamWiped, winner: Some(TEAM_1) }));
    assert_eq!(v.ending(), Some(Ending { reason: EndingReason::TeamWiped, winner: Some(TEAM_1) }));
    assert_eq!(t.ending(), v.ending(), "打靶关/对战关必须判出同一个 Ending");

    // 判据本身（真值 `0x473520`）：两边都是"Team2 还有没有活实体"这一个问题。
    assert!(!t.team_has_survivor(TEAM_2), "打靶关：Team2 只剩一个死靶子");
    assert!(!v.team_has_survivor(TEAM_2), "对战关：Team2 两个士兵全死");
    assert!(t.team_has_survivor(TEAM_1), "打靶关：Team1 还有活士兵");
    assert!(v.team_has_survivor(TEAM_1), "对战关：Team1 还有活士兵");

    // `end_turn()` 的报文种类序列也相等（真值：`0x4759f0` 判结束 → `TurnCountInfo` + `GameStateInfo`）
    let mut t2 = t;
    let mut v2 = v;
    assert_eq!(kinds(&t2.end_turn()), kinds(&v2.end_turn()));
}

/// 反证：**靶子与士兵进的是同一张存活统计**。
///
/// `Team2` 同时有 1 名士兵和 1 个靶子；只把靶子打掉 —— 真值规则说**不结束**
/// （`Team2` 还有人）。任何"靶子清空 ⇒ 胜"的独立规则都会在这里判错。
#[test]
fn team2_with_soldier_and_target_does_not_end_on_targets_alone() {
    let mut m = versus_level();
    m.load_live_target(1099, TEAM_2);
    assert_eq!(m.targets_total(), 1);
    assert!(m.kill_target(1099));
    assert_eq!(m.ending(), None, "靶子清空但 Team2 还有士兵 ⇒ 不算结束");
    // 再把那名士兵打掉
    m.handle_entity_removed(20);
    assert_eq!(
        m.ending(),
        Some(Ending { reason: EndingReason::TeamWiped, winner: Some(TEAM_1) })
    );
}

// ---------------------------------------------------------------------------
// 2. 靶子的身份与生命（docs/15-target-life.md §3）
// ---------------------------------------------------------------------------

/// 靶子**不是**士兵：不进 `soldiers`（不可能开火、也不会被 `fire` 的士兵逻辑碰到），
/// 但**有队伍**、**有存活位**。
#[test]
fn targets_are_team_entities_but_not_soldiers() {
    let m = target_level();
    assert_eq!(m.targets_total(), 2);
    assert_eq!(m.targets_alive(), 2);
    assert!(m.is_target(1099) && m.is_target(1100));
    assert!(
        !m.soldiers.iter().any(|s| s.id == 1099 || s.id == 1100),
        "靶子不进士兵表"
    );
    // 队伍在**同一张表**里：这是"靶子属于 Team2"的可执行版本
    assert_eq!(m.teams.get(&1099).copied(), Some(TEAM_2));
    assert_eq!(m.teams.get(&1100).copied(), Some(TEAM_2));
    assert_eq!(m.teams.get(&10).copied(), Some(TEAM_1));
}

/// 复原 = **只翻 alive 位**（真值 `0x454b40(id, true)`），不新建 id、不加靶子。
#[test]
fn restoring_a_target_only_flips_its_alive_bit() {
    let mut m = target_level();
    assert!(m.kill_target(1099));
    assert!(!m.kill_target(1099), "已死再杀是幂等");
    assert_eq!(m.targets_total(), 2, "总数不变 ⇒ 没有重建实体");
    assert_eq!(m.targets_alive(), 1);
    assert!(m.restore_target(1099));
    assert!(!m.restore_target(1099), "已活再复原是幂等");
    assert_eq!(m.targets_alive(), 2);
    assert_eq!(m.targets_total(), 2);
}

// ---------------------------------------------------------------------------
// 3. 回合上限（docs/15-target-life.md §4）
// ---------------------------------------------------------------------------

#[test]
fn turn_limit_exhausted_ends_the_game_with_team2_winning() {
    let mut m = target_level();
    assert_eq!(m.set_turn_limit(1), vec![r#"{"TurnLimitInfo":{"turn_limit":1}}"#]);
    assert_eq!(m.turn_limit, Some(1));
    assert_eq!(m.ending(), None, "回合数还没走到上限");
    // 空放一发 → 走完一个回合；靶子一个没死
    let out = m.end_turn();
    assert_eq!(kinds(&out), vec!["TurnCountInfo", "GameStateInfo"]);
    assert_eq!(
        m.ending(),
        Some(Ending { reason: EndingReason::TurnLimit, winner: Some(TEAM_2) }),
        "原版胜方字节 1 对应第二队，离线队伍号为 2"
    );
}

/// 没有上限事件的回放只证明未记录，循环 50 回合另测本地无上限状态。
#[test]
fn without_a_turn_limit_the_game_never_ends_on_time() {
    let count = |section, key| truth(section, key).parse::<usize>().unwrap();
    assert_eq!(count("W/corpus", "replays"), 401);
    assert_eq!(count("P/TurnLimitInfo", "corpus_files"), 21);
    assert_eq!(count("W/corpus", "no_limit_record"), 380);

    let mut m = target_level();
    assert_eq!(m.turn_limit, None);
    for _ in 0..50 {
        let out = m.end_turn();
        assert_eq!(kinds(&out), vec!["TurnCountInfo"], "没上限 ⇒ 不判结束");
    }
    assert_eq!(m.ending(), None);
}

/// 1782642754 中两队均有队伍记录，双方玩家都没有生命记录。
/// 双方结算时均无活实体，死亡时刻未必相同。
#[test]
fn mutual_wipe_has_no_winner() {
    assert_eq!(truth("W02/corpus", "both_wiped"), "24");
    let m = match_from_corpus("W02/corpus");
    assert!(!m.team_has_survivor(TEAM_1) && !m.team_has_survivor(TEAM_2));
    assert_eq!(
        m.ending(),
        Some(Ending { reason: EndingReason::TeamWiped, winner: None }),
        "双方零活体，原版状态字段为 2"
    );
}

/// 一队都没登记（回放模式/空局）：**判不了**，不能"0 == 0 ⇒ 有人赢"。
///
/// ## 真值来源（T73 / 计划 C06）：从「我方分支」升到 **`0x473520` 的指令级分支**
///
/// 早期只验证下列空表指令。tools/replay_endings_oracle.py 在每个新建的原版客户端
/// 还会直接调用 0x473520，对照空表和加载后的存活位。
///
/// ```text
/// 0x4735a9  48 8b 5c 24 30      mov    0x30(%rsp),%rbx   ; rbx = 生命表长度（0x453c60 的输出三元组）
/// 0x4735ae  48 85 db            test   %rbx,%rbx
/// 0x4735b1  0f 84 b7 00 00 00   je     0x47366e          ; **空表 ⇒ 直接跳到清零块**
/// ...
/// 0x47366e  c7 44 24 04 00 00 00 00  movl $0x0,0x4(%rsp) ; Team2 有活体 = false
/// 0x473676  c7 04 24 00 00 00 00     movl $0x0,(%rsp)     ; Team1 有活体 = false
/// 0x47367d  ...（公共收尾：释放借用、按 (%rsp) / 0x4(%rsp) 返回两个 bool）
/// ```
///
/// 循环里都没找到活人时（`0x4735e3 je 0x47367d`）也落同一处，而两个返回值在进入循环前
/// 就被 `0x4735be`/`0x4735c5` 清成 0。⇒ **空生命表 ⇒ `get_alive_teams` = (false,false)**。
///
/// 本测试把这些字节**从真值表里读出来再解码一遍**（不信任我抄的注释）：
/// `je` 的 rel32 自己算跳转目标、清零块的两条 `movl` 自己解立即数。
///
/// 原版已经进入 EndingGame 时，双零给出平局。此处的空局尚未登记对局双方，
/// 不启动结算是离线工具的约定。
#[test]
fn empty_match_has_no_verdict() {
    // ── 真值：`0x473520` 在空生命表上的返回值（从真二进制字节解码）───────────
    const TRUTH4: &str = include_str!("../fixtures/test_expectation_truth4.tsv");
    let row = |key: &str| -> &'static str {
        for line in TRUTH4.lines() {
            let mut it = line.split('\t');
            if it.next() == Some("R") && it.next() == Some(key) {
                return it.next().unwrap_or("");
            }
        }
        panic!("truth4 里没有 R/{key}")
    };
    let parse_addr = |s: &str| u64::from_str_radix(s.trim().trim_start_matches("0x"), 16).unwrap();

    assert_eq!(row("alive_teams_function"),
               "GraphwarGameStateManager::get_alive_teams");
    assert_eq!(row("alive_teams_addr"), "0x473520");
    assert_eq!(row("alive_teams_len"), "640");

    // ① `test %rbx,%rbx` + `je rel32`：非 0（有生命表）才进循环
    let guard: Vec<&str> = row("alive_teams_guard").split(':').collect();
    let guard_addr = parse_addr(guard[0]);
    let bytes: Vec<u8> = (0..guard[1].len() / 2)
        .map(|i| u8::from_str_radix(&guard[1][i * 2..i * 2 + 2], 16).unwrap())
        .collect();
    assert_eq!(&bytes[..3], &[0x48, 0x85, 0xdb], "0x4735ae 应是 `test %rbx,%rbx`");
    assert_eq!(&bytes[3..5], &[0x0f, 0x84], "0x4735b1 应是 `je rel32`");
    let rel = i32::from_le_bytes([bytes[5], bytes[6], bytes[7], bytes[8]]) as i64;
    let target = guard_addr as i64 + 3 + 6 + rel; // 3(test) + 6(je) 之后再加 rel
    assert_eq!(format!("0x{target:x}"), row("alive_teams_guard_target"),
               "`je` 的跳转目标与真值表不一致（字节被改过？）");

    // ② 空表分支：两条 `movl $0x0`（Team1 与 Team2 的"有活体"都写成 false）
    let zero_t2: Vec<&str> = row("alive_teams_zero_t2").split(':').collect();
    assert_eq!(parse_addr(zero_t2[0]), target as u64, "清零块应正好在 je 的目标处");
    assert_eq!(zero_t2[1], "c744240400000000",
               "`movl $0x0,0x4(%rsp)`（Team2 = false）");
    let zero_t1: Vec<&str> = row("alive_teams_zero_t1").split(':').collect();
    assert_eq!(parse_addr(zero_t1[0]), target as u64 + 8);
    assert_eq!(zero_t1[1], "c7042400000000",
               "`movl $0x0,(%rsp)`（Team1 = false）");
    // 立即数确实是 0（不靠我抄的字面量：直接看编码里的 imm32）
    assert_eq!(&zero_t2[1][8..], "00000000", "清零块的立即数必须是 0"); // c7 44 24 04 | imm32
    assert_eq!(&zero_t1[1][6..], "00000000", "清零块的立即数必须是 0"); // c7 04 24 | imm32

    // ── 我方行为：空局不判胜负 ─────────────────────────────────────────
    let m = Match::new(room(), vec![], vec![], (0, 0));
    assert_eq!(m.get_alive_teams(), (false, false));
    assert_eq!(m.ending(), None, "离线工具对尚未登记队伍的空局不结算");
}
