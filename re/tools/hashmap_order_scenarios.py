"""Scenario definitions, GDScript driver extensions, and strict selector validation (D1)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bot_opening_scene import CONFIG as BOT_CFG, inputs as bot_inputs
from id_lifetime_cases import CHACHA_PIN, HOST, MID, SEED_A, SEED_B
from id_lifetime_probe import FROZEN_REPLAY
from id_lifetime_templates import DRIVER_GDSCRIPT
from paired_turn_scene import CONFIG as PAIRED_CFG


EXTRA_CASES_GD = r'''
	elif scenario == "p2_team_swap":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("p2_create_game")
		if not await wait_screen("GameSetup"): quit(1); return
		if not await wait_player_count(1): quit(1); return
		await wait_frames(15)
		var gs := screen_node("GameSetup")
		for tier in [0, 3]:
			press_key(gs, "add_bot")
			if not await wait_screen("AddBotPopUp"): quit(1); return
			await wait_frames(4)
			press_key(screen_node("AddBotPopUp"), "add_bot_%d" % tier)
			await wait_frames(15)
		if not await wait_player_count(3): quit(1); return
		mark("p2_3players_ready")
		var entries := setup_player_entries()
		var ct0 := entries[0].find_child("ChangeTeamButton", true, false) as Button
		if ct0: ct0.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_swap_1")
		entries = setup_player_entries()
		var ct1 := entries[-1].find_child("ChangeTeamButton", true, false) as Button
		if ct1: ct1.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_swap_2")
		entries = setup_player_entries()
		var add_s := entries[0].find_child("AddSoldierButton", true, false) as Button
		if add_s: add_s.emit_signal("pressed")
		await wait_frames(10)
		var rm_s := entries[1].find_child("RemoveSoldierButton", true, false) as Button
		if rm_s: rm_s.emit_signal("pressed")
		await wait_frames(10)
		mark("p2_after_soldier_edits")
		var t1_box := gs.find_child("Team1Container", true, false)
		var t2_box := gs.find_child("Team2Container", true, false)
		var t1_list: Array[Node] = []
		var t2_list: Array[Node] = []
		for c in t1_box.get_children():
			if c.find_child("RemovePlayerButton", true, false) != null: t1_list.append(c)
		for c in t2_box.get_children():
			if c.find_child("RemovePlayerButton", true, false) != null: t2_list.append(c)
		var victim: Node = t1_list[-1] if t1_list.size() >= 2 else t2_list[-1]
		var rm_p := victim.find_child("RemovePlayerButton", true, false) as Button
		if rm_p: rm_p.emit_signal("pressed")
		await wait_frames(15)
		mark("p2_after_remove_player")
		press_key(gs, "start_game")
		mark("p2_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		mark("p2_play_active")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("p2_exited")

	elif scenario == "p3_bot4_same_room_rematch":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("m1_create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("m1_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(10)
		mark("m1_play_active")
		if not await wait_screen("EndGamePopUp", 2400): quit(1); return
		mark("m1_endgame_popup")
		if not await wait_screen("GameSetup", 900): quit(1); return
		mark("m1_endgame_returned")
		await wait_frames(15)
		mark("m1_returned_setup")
		press_key(screen_node("GameSetup"), "start_game")
		mark("m2_same_room_start")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		mark("m2_play_active")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("m2_exited")

	elif scenario == "p3_diffeq_fire":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("diffeq_create_game")
		if not await configure_setup_room("m1"): quit(1); return
		var gs := screen_node("GameSetup")
		press_named(gs, "FunctionModeButton")
		await wait_frames(10)
		mark("diffeq_mode_set")
		press_key(gs, "start_game")
		mark("diffeq_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(20)
		mark("diffeq_play_active")
		fire_formula("0")
		mark("diffeq_human_fired")
		await wait_frames(int(cfg.get("diffeq_wait_frames", 300)))
		mark("diffeq_before_exit")
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("diffeq_exited")

	elif scenario == "p4_campaign_switch":
		press_key(screen_node("MainMenu"), "campaign")
		if not await wait_screen("Campaign"): quit(1); return
		await wait_frames(10)
		for lvl in ["level_0", "level_6", "level_7", "level_8"]:
			mark("camp_" + lvl + "_select")
			press_key(screen_node("Campaign"), lvl)
			if not await wait_screen("JoinLevelPopUp"): quit(1); return
			await wait_frames(5)
			press_key(screen_node("JoinLevelPopUp"), "start_level")
			mark("camp_" + lvl + "_start")
			if not await wait_screen("PlayScreen", 900): quit(1); return
			await wait_frames(20)
			if lvl == "level_7":
				fire_formula("0")
				await wait_frames(120)
			mark("camp_" + lvl + "_before_exit")
			press_key(screen_node("PlayScreen"), "ask_exit_play")
			if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
			press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
			if not await wait_screen("Campaign"): quit(1); return
			await wait_frames(15)
			mark("camp_" + lvl + "_exited")
		press_key(screen_node("Campaign"), "exit_campaign")
		if not await wait_screen("MainMenu"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		press_key(screen_node("LanLobby"), "create_game")
		mark("camp_to_mp_create")
		if not await configure_setup_room("mp"): quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("camp_to_mp_start")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(15)
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(15)
		mark("camp_to_mp_exited")

	elif scenario == "p5_client_screens":
		press_key(screen_node("MainMenu"), "player_settings")
		if not await wait_screen("PlayerScreen"): quit(1); return
		await wait_frames(15)
		mark("p5_player_screen")
		var tabs := screen_node("PlayerScreen").find_child("TabContainer", true, false) as TabContainer
		if tabs == null or tabs.current_tab != 0 or tabs.get_tab_count() != 3:
			push_error("Missing player tabs"); quit(1); return
		var names := ["SkinsContainer", "FacesContainer", "HatsScroll"]
		for index in [1, 2, 0]:
			if not click_player_tab(tabs.get_tab_bar(), index):
				push_error("Player tab not hit"); quit(1); return
			await wait_frames(8)
			var panel := tabs.get_current_tab_control()
			if tabs.current_tab != index or panel == null or panel.name != names[index] or not panel.is_visible_in_tree():
				push_error("Player tab not active"); quit(1); return
			print("PLAYER_TAB ", panel.name)
		press_key(screen_node("PlayerScreen"), "exit_player_settings")
		if not await wait_screen("MainMenu"): quit(1); return
		await wait_frames(10)
		mark("p5_after_player_screen")
		press_key(screen_node("MainMenu"), "replay")
		if not await wait_screen("ReplayLobby"): quit(1); return
		await wait_frames(20)
		mark("p5_replay_lobby")
		var play_btn := find_graphwar_button(screen_node("ReplayLobby"), "play_replay")
		if play_btn == null: push_error("No play_replay"); quit(1); return
		play_btn.emit_signal("pressed")
		if not await wait_screen("PlayScreen", 600): quit(1); return
		await wait_frames(20)
		mark("p5_replay_playing")
		var play := screen_node("PlayScreen")
		press_key(play, "\u23ed")
		await wait_frames(15)
		press_key(play, "\u23ee\ufe0e")
		await wait_frames(15)
		press_key(play, "ask_exit_play")
		if not await wait_screen("ReplayLobby", 600): quit(1); return
		await wait_frames(15)
		mark("p5_replay_exited")

	elif scenario == "p2_remote_host":
		press_key(screen_node("MainMenu"), "multiplayer")
		if not await wait_screen("LanLobby"): quit(1); return
		await wait_frames(10)
		mark("m1_lan_lobby")
		press_key(screen_node("LanLobby"), "create_game")
		mark("m1_create_game_pressed")
		if not await configure_setup_room("m1"): quit(1); return
		# The two processes can advance at different frame rates.
		await wait_frames(int(cfg.get("host_pre_start_frames", 20)))
		var ack_path := str(cfg["read_setup_ack"])
		for _i in range(1200):
			if FileAccess.file_exists(ack_path):
				break
			await process_frame
		if not FileAccess.file_exists(ack_path):
			push_error("TIMEOUT waiting for remote GameSetup acknowledgement")
			quit(1); return
		press_key(screen_node("GameSetup"), "start_game")
		mark("m1_start_pressed")
		if not await wait_screen("PlayScreen"): quit(1); return
		await wait_frames(30)
		mark("m1_play_active")
		await wait_frames(int(cfg.get("play_wait_frames", 90)))
		press_key(screen_node("PlayScreen"), "ask_exit_play")
		if not await wait_screen("ConfirmPlayExitPopUp"): quit(1); return
		press_key(screen_node("ConfirmPlayExitPopUp"), "exit_play")
		if not await wait_screen("LanLobby"): quit(1); return
		mark("m1_exited_to_lobby")
'''

# Player settings uses a TabBar, not GraphwarButton commands.
TAB_CLICK_GD = r'''
func click_player_tab(bar: TabBar, idx: int) -> bool:
	if not bar.is_visible_in_tree() or bar.is_tab_disabled(idx):
		return false
	var point := bar.get_global_transform_with_canvas() * bar.get_tab_rect(idx).get_center()
	var motion := InputEventMouseMotion.new()
	motion.position = point
	motion.global_position = point
	root.push_input(motion, true)
	if root.gui_get_hovered_control() != bar:
		return false
	for down in [true, false]:
		var evt := InputEventMouseButton.new()
		evt.position = point
		evt.global_position = point
		evt.button_index = MOUSE_BUTTON_LEFT
		evt.pressed = down
		evt.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
		root.push_input(evt, true)
	return true
'''

CUSTOM_DRIVER = DRIVER_GDSCRIPT.replace(
    '\telse:\n\t\tpush_error("Unknown scenario: " + scenario)',
    EXTRA_CASES_GD + '\n\telse:\n\t\tpush_error("Unknown scenario: " + scenario)',
) + TAB_CLICK_GD


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    tier: str
    driver_cfg: dict
    seed: str
    chacha: str
    bot_inputs: tuple[str, ...] | None = None
    seed_campaign_save: str | None = None
    seed_replay: Path | None = None
    allowed_polling_phases: frozenset[str] = frozenset()
    kind: str = "single"
    timeout_s: float = 150.0


def scenarios_list(*, include_tier3: bool = False, include_extended: bool = False) -> list[ScenarioSpec]:
    """Return active scenario specifications for the requested tier flags."""
    specs: list[ScenarioSpec] = [
        ScenarioSpec("p1_mid", "default", MID, SEED_A, CHACHA_PIN),
        ScenarioSpec("p2_team_swap", "default", dict(scenario="p2_team_swap"), SEED_A, CHACHA_PIN),
        ScenarioSpec("p3_paired_turn", "default", PAIRED_CFG, SEED_A, CHACHA_PIN, bot_inputs=bot_inputs(1)[:4]),
        ScenarioSpec(
            "p3_diffeq_fire", "default",
            dict(scenario="p3_diffeq_fire", turn_mode="sim", soldiers=2, bot_tier=0),
            SEED_A, CHACHA_PIN, bot_inputs=bot_inputs(1)[:4],
        ),
        ScenarioSpec(
            "p4_same_room_skip", "default",
            dict(scenario="same_room_skip", matches=3, turn_mode="sim", soldiers=2, bot_tier=0),
            SEED_A, CHACHA_PIN,
        ),
        ScenarioSpec(
            "p4_campaign_switch", "default",
            dict(scenario="p4_campaign_switch", turn_mode="seq", soldiers=2, bot_tier=3),
            SEED_A, CHACHA_PIN, seed_campaign_save="level_20",
        ),
        ScenarioSpec(
            "p5_client_screens", "default",
            dict(scenario="p5_client_screens"),
            SEED_A, CHACHA_PIN, seed_replay=FROZEN_REPLAY,
        ),
    ]
    if include_tier3:
        specs.extend([
            ScenarioSpec(
                "p3_bot_case1", "tier3", BOT_CFG, SEED_B, CHACHA_PIN,
                bot_inputs=bot_inputs(1),
                allowed_polling_phases=frozenset({"m1_play_active"}),
            ),
            ScenarioSpec(
                "p3_bot4_rematch", "tier3",
                dict(MID, scenario="p3_bot4_same_room_rematch", play_wait_frames=972),
                SEED_B, CHACHA_PIN,
                bot_inputs=bot_inputs(4),
                allowed_polling_phases=frozenset({"m1_play_active", "m1_endgame_popup", "m2_same_room_start"}),
            ),
        ])
    if include_extended:
        specs.extend([
            ScenarioSpec(
                "p3_diffeq_tier3", "extended",
                dict(scenario="p3_diffeq_fire", turn_mode="sim", soldiers=2, bot_tier=3, diffeq_wait_frames=600),
                SEED_A, CHACHA_PIN,
                bot_inputs=bot_inputs(1),
            ),
            ScenarioSpec(
                "p2_two_process_remote", "extended",
                dict(HOST, scenario="p2_remote_host", host_pre_start_frames=20),
                SEED_A, CHACHA_PIN,
                kind="two_process",
            ),
        ])
    return specs


def parse_only_selector(only_arg: str) -> list[str]:
    """Parse --only comma-separated names strictly (reject empty tokens and duplicates)."""
    raw_parts = only_arg.split(",")
    names: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        name = part.strip()
        if not name:
            raise ValueError(f"Empty or malformed scenario token in --only={only_arg!r}")
        if name in seen:
            raise ValueError(f"Duplicate scenario name {name!r} in --only={only_arg!r}")
        seen.add(name)
        names.append(name)
    if not names:
        raise ValueError("Empty --only selector")
    return names


def resolve_selected_scenarios(
    only_arg: str | None,
    *,
    include_tier3: bool = False,
    include_extended: bool = False,
) -> list[ScenarioSpec]:
    """Validate and resolve requested scenarios; fail loudly on unknown, empty, partial, or gated misses."""
    active_specs = scenarios_list(include_tier3=include_tier3, include_extended=include_extended)
    all_specs = scenarios_list(include_tier3=True, include_extended=True)
    active_by_name = {s.name: s for s in active_specs}
    all_by_name = {s.name: s for s in all_specs}

    if only_arg is None:
        if not active_specs:
            raise ValueError("Resolved scenario selection is empty")
        return active_specs

    requested_names = parse_only_selector(only_arg)
    unknown: list[str] = []
    gated_by_flag: dict[str, list[str]] = {}
    for name in requested_names:
        if name in active_by_name:
            continue
        if name in all_by_name:
            tier = all_by_name[name].tier
            flag = "--include-tier3" if tier == "tier3" else "--include-extended"
            gated_by_flag.setdefault(flag, []).append(name)
        else:
            unknown.append(name)

    errors: list[str] = []
    if unknown:
        errors.append(
            f"Unknown scenario(s) in --only: {unknown} "
            f"(available active: {[s.name for s in active_specs]})"
        )
    for flag, names in sorted(gated_by_flag.items()):
        errors.append(f"Scenario(s) {names} require {flag}")
    if errors:
        raise ValueError("; ".join(errors))

    requested_set = set(requested_names)
    resolved = [s for s in active_specs if s.name in requested_set]
    if len(resolved) != len(requested_names) or {s.name for s in resolved} != requested_set:
        raise ValueError(
            f"Resolved scenario mismatch: requested={requested_names}, resolved={[s.name for s in resolved]}"
        )
    if not resolved:
        raise ValueError("Resolved scenario selection is empty")
    return resolved


def assert_executed_matches_requested(
    requested_specs: list[ScenarioSpec],
    executed_rows: list[dict],
) -> None:
    """Assert strict 1-to-1 equality between requested/resolved scenarios and executed scenarios."""
    if not requested_specs:
        raise ValueError("Refusing empty requested scenario set")
    requested_names = [s.name for s in requested_specs]
    executed_names: list[str] = []
    for r in executed_rows:
        if not isinstance(r, dict) or not isinstance(r.get("scenario"), str) or not r["scenario"]:
            raise ValueError(f"Malformed executed result row (missing scenario name): {r!r}")
        executed_names.append(r["scenario"])
    if not executed_names:
        raise ValueError(f"0 scenarios executed (expected {requested_names})")
    if len(executed_names) != len(set(executed_names)):
        raise ValueError(f"Duplicate executed scenario(s): {executed_names}")
    if executed_names != requested_names:
        missing = [n for n in requested_names if n not in set(executed_names)]
        extra = [n for n in executed_names if n not in set(requested_names)]
        raise ValueError(
            f"Executed scenarios mismatch requested set: missing={missing}, extra={extra}, "
            f"requested={requested_names}, executed={executed_names}"
        )
