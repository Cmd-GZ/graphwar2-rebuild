"""Inputs shared by the Linux ID experiment and its offline evidence checker."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Iterator

TARGETS = ("original", "rebuilt")
SEED_A = "00112233445566778899aabbccddeeff"
SEED_B = "aabbccddeeff00112233445566778899"
SEED_C = "0102030405060708090a0b0c0d0e0f10"
CHACHA_PIN = "deadbeefcafebabe0123456789abcdef0123456789abcdefdeadbeefcafebabe"

REMOTE = dict(scenario="remote_client", play_wait_frames=25, disconnect_midmatch=True)
HOST = dict(scenario="restart_proc", matches=1, turn_mode="seq", soldiers=2, add_bot=False,
            wait_remote_players=1, action="exit_immediately", play_wait_frames=90)
MID = dict(scenario="exit_recreate_midmatch", matches=2, turn_mode="seq", soldiers=2,
           bot_tier=3, tt_presses=2, play_wait_frames=5)
# Three independent maps can each consume up to 180 seconds before teardown.
PLAY_THREE_TIMEOUT = 620


@dataclass(frozen=True)
class Case:
    group: str
    run_id: str
    rnd: int
    config: dict
    pin: str = ""
    timeout: int = 90
    traced: bool = True

    @property
    def campaign(self) -> str | None:
        return "level_20" if self.config["scenario"] == "campaign_consecutive" else None

    @property
    def roles(self) -> tuple[str, ...]:
        return ("host", "remote") if self.config.get("wait_remote_players") else ("single",)

    def inputs(self, target: str, role: str) -> dict:
        # The archived 451 pair used different inputs. Never replay this substitution.
        game_input = CHACHA_PIN if self.pin else ""
        if self.run_id == "g4c_seedB_1shot_bot3" and target == "rebuilt":
            game_input = "0" * 63 + "1"
        return dict(group=self.group, run_id=self.run_id, round=self.rnd, target=target,
                    proc_role=role, instrumented=self.traced, pin_hash=self.pin,
                    pin_chacha=game_input, seed_campaign_save=self.campaign,
                    config=REMOTE if role == "remote" else self.config)


def matrix(*, archived: bool = False) -> Iterator[Case]:
    """Two targets per case. For G7, each target has a host and a remote process."""
    rounds = (1, 2)
    restart = dict(MID, scenario="restart_proc", matches=1, action="exit_immediately")
    rematch = dict(scenario="same_room_rematch", matches=3, turn_mode="sim", soldiers=1,
                   bot_tier=0, auto_aim=True, fire_interval_frames=15)
    skip = dict(scenario="same_room_skip", matches=3, turn_mode="sim", soldiers=2, bot_tier=0)
    campaign = dict(scenario="campaign_consecutive", matches=3, level_key="level_7", action="play_to_end")
    for r in rounds:
        for m in (1, 2, 3):
            yield Case("G1_restart_proc", f"g1_r{r}_m{m}", r, restart)
    for r in rounds:
        yield Case("G2_same_room_rematch", f"g2_rematch_r{r}", r, rematch, timeout=PLAY_THREE_TIMEOUT)
    yield Case("G2b_same_room_skip", "g2b_skip_r1", 1, skip, SEED_A)
    yield Case("G2b_same_room_roster_edit", "g2b_roster_r1", 1,
               dict(skip, scenario="same_room_roster_edit", matches=1), SEED_A)
    for r in rounds:
        yield Case("G3a_exit_recreate_after_end", f"g3a_after_end_r{r}", r,
                   dict(rematch, scenario="exit_recreate_after_end"), timeout=PLAY_THREE_TIMEOUT)
    for r in rounds:
        yield Case("G3b_exit_recreate_midmatch", f"g3b_midmatch_r{r}", r, dict(MID, matches=3))
    yield Case("G4a_pin_seedA_0shot_450", "g4a_seedA_0shot", 1, MID, SEED_A)
    yield Case("G4b_pin_seedC_0shot_446", "g4b_seedC_0shot", 1, MID, SEED_C)
    yield Case("G4c_pin_seedB_0shot_450", "g4c_seedB_0shot", 1, MID, SEED_B)
    wait = dict(MID, play_wait_frames=720)
    if archived:
        yield Case("G4c_pin_seedB_1shot_451", "g4c_seedB_1shot_bot3", 1, wait, SEED_B, 120)
    else:
        yield Case("G4c_matched_wait", "g4c_seedB_wait", 1, wait, SEED_B, 120)
    yield Case("G4c_paired_1turn_exit", "g4c_paired_1turn", 1,
               dict(scenario="exit_recreate_midmatch", matches=2, turn_mode="sim", soldiers=2,
                    bot_tier=0, fire_once_before_exit=True, play_wait_frames=240), SEED_A)
    for r in rounds:
        yield Case("G4d_ablation_exit_setup", f"g4d_setup_exit_r{r}", r,
                   dict(skip, scenario="exit_setup_before_start", turn_mode="seq"))
    for r in rounds:
        yield Case("G5_campaign_consecutive", f"g5_campaign_r{r}", r, campaign, timeout=180)
    for r in rounds:
        yield Case("G6_replay_playback", f"g6_replay_r{r}", r, dict(scenario="replay_playback", matches=3))
    for r in rounds:
        yield Case("G7_two_process_remote", f"g7_remote_r{r}", r, HOST)
    for r in rounds:
        yield Case("G8_uninstrumented_midmatch", f"g8_nofrida_mid_r{r}", r, dict(MID, matches=3), traced=False)
        yield Case("G8_uninstrumented_campaign", f"g8_nofrida_camp_r{r}", r, campaign, timeout=180, traced=False)
    yield Case("G8_uninstrumented_rematch", "g8_nofrida_rematch_r1", 1, rematch, timeout=PLAY_THREE_TIMEOUT, traced=False)
