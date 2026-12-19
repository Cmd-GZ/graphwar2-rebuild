# Reverse-Engineering Source Annotations (Migrated from `master`)

This directory preserves 100% of the reverse-engineering comments (addresses, instructions, constant bit patterns, behavioral derivations, and evidence grades) from `master @ 670cee9f` across all **91** preserved baseline `src/*.rs` files (89 non-scaffold + 2 promoted/archived scaffold; **25516** full-line comments, including **12202** evidence-bearing lines).

Generated and verified by `re/tools/extract_annotations.py` (`--write` / `--check`).

| Module (`master`) | Current Location | Full Comments | Evidence Lines | Annotation File |
|---|---|---:|---:|---|
| `src/_scaffold/gdext_mod.rs` | `re/scaffold/gdext_mod.rs (baseline scaffold archive)` | 88 | 16 | [`_scaffold_gdext_mod.md`](_scaffold_gdext_mod.md) |
| `src/_scaffold/server_broker_request_connection.rs` | `src/server_broker_request_connection.rs (promoted from src/_scaffold/; re-exported by re/scaffold/server_broker_request_connection.rs)` | 6 | 4 | [`_scaffold_server_broker_request_connection.md`](_scaffold_server_broker_request_connection.md) |
| `src/axis_drawer.rs` | `src/axis_drawer.rs` | 197 | 84 | [`axis_drawer.md`](axis_drawer.md) |
| `src/backtracer.rs` | `src/backtracer.rs` | 14 | 12 | [`backtracer.md`](backtracer.md) |
| `src/button_manager.rs` | `src/button_manager.rs` | 32 | 21 | [`button_manager.md`](button_manager.md) |
| `src/effect_drawer.rs` | `src/effect_drawer.rs` | 380 | 189 | [`effect_drawer.md`](effect_drawer.md) |
| `src/entity_drawer.rs` | `src/entity_drawer.rs` | 1117 | 476 | [`entity_drawer.md`](entity_drawer.md) · [`entity_drawer.part2.md`](entity_drawer.part2.md) |
| `src/events.rs` | `re/scaffold/events.rs (legacy scaffold moved out of src/)` | 160 | 31 | [`events.md`](events.md) |
| `src/function_button_manager.rs` | `src/function_button_manager.rs` | 38 | 22 | [`function_button_manager.md`](function_button_manager.md) |
| `src/function_drawer.rs` | `src/function_drawer.rs` | 239 | 102 | [`function_drawer.md`](function_drawer.md) |
| `src/function_history_recorder.rs` | `src/function_history_recorder.rs` | 169 | 94 | [`function_history_recorder.md`](function_history_recorder.md) |
| `src/function_token.rs` | `src/function_token.rs` | 24 | 15 | [`function_token.md`](function_token.md) |
| `src/game.rs` | `re/scaffold/offline_match.rs (legacy scaffold moved out of src/)` | 1069 | 312 | [`game.md`](game.md) · [`game.part2.md`](game.part2.md) |
| `src/graphwar_ad_switch.rs` | `src/graphwar_ad_switch.rs` | 331 | 150 | [`graphwar_ad_switch.md`](graphwar_ad_switch.md) |
| `src/graphwar_audio_control.rs` | `src/graphwar_audio_control.rs` | 389 | 228 | [`graphwar_audio_control.md`](graphwar_audio_control.md) |
| `src/graphwar_backend.rs` | `src/graphwar_backend.rs` | 598 | 361 | [`graphwar_backend.md`](graphwar_backend.md) |
| `src/graphwar_ban_list.rs` | `src/graphwar_ban_list.rs` | 110 | 60 | [`graphwar_ban_list.md`](graphwar_ban_list.md) |
| `src/graphwar_button.rs` | `src/graphwar_button.rs` | 261 | 161 | [`graphwar_button.md`](graphwar_button.md) |
| `src/graphwar_campaign_control.rs` | `src/graphwar_campaign_control.rs` | 395 | 173 | [`graphwar_campaign_control.md`](graphwar_campaign_control.md) |
| `src/graphwar_client_connection_handler.rs` | `src/graphwar_client_connection_handler.rs` | 492 | 246 | [`graphwar_client_connection_handler.md`](graphwar_client_connection_handler.md) |
| `src/graphwar_color_manager.rs` | `src/graphwar_color_manager.rs` | 274 | 119 | [`graphwar_color_manager.md`](graphwar_color_manager.md) |
| `src/graphwar_computer_player_manager.rs` | `src/graphwar_computer_player_manager.rs` | 123 | 52 | [`graphwar_computer_player_manager.md`](graphwar_computer_player_manager.md) |
| `src/graphwar_crash_reporter.rs` | `src/graphwar_crash_reporter.rs` | 164 | 87 | [`graphwar_crash_reporter.md`](graphwar_crash_reporter.md) |
| `src/graphwar_draw_util.rs` | `src/graphwar_draw_util.rs` | 10 | 7 | [`graphwar_draw_util.md`](graphwar_draw_util.md) |
| `src/graphwar_effect_manager.rs` | `src/graphwar_effect_manager.rs` | 148 | 83 | [`graphwar_effect_manager.md`](graphwar_effect_manager.md) |
| `src/graphwar_entity_effect_manager.rs` | `src/graphwar_entity_effect_manager.rs` | 233 | 102 | [`graphwar_entity_effect_manager.md`](graphwar_entity_effect_manager.md) |
| `src/graphwar_event.rs` | `src/graphwar_event.rs` | 996 | 495 | [`graphwar_event.md`](graphwar_event.md) |
| `src/graphwar_event_handler.rs` | `src/graphwar_event_handler.rs` | 103 | 46 | [`graphwar_event_handler.md`](graphwar_event_handler.md) |
| `src/graphwar_event_queue.rs` | `src/graphwar_event_queue.rs` | 64 | 22 | [`graphwar_event_queue.md`](graphwar_event_queue.md) |
| `src/graphwar_function_evolutionator.rs` | `src/graphwar_function_evolutionator.rs` | 916 | 382 | [`graphwar_function_evolutionator.md`](graphwar_function_evolutionator.md) |
| `src/graphwar_function_input.rs` | `src/graphwar_function_input.rs` | 612 | 295 | [`graphwar_function_input.md`](graphwar_function_input.md) |
| `src/graphwar_function_manager.rs` | `src/graphwar_function_manager.rs` | 398 | 204 | [`graphwar_function_manager.md`](graphwar_function_manager.md) |
| `src/graphwar_game_client.rs` | `src/graphwar_game_client.rs` | 644 | 343 | [`graphwar_game_client.md`](graphwar_game_client.md) |
| `src/graphwar_game_info.rs` | `src/graphwar_game_info.rs` | 73 | 31 | [`graphwar_game_info.md`](graphwar_game_info.md) |
| `src/graphwar_game_recorder.rs` | `src/graphwar_game_recorder.rs` | 119 | 65 | [`graphwar_game_recorder.md`](graphwar_game_recorder.md) |
| `src/graphwar_game_server.rs` | `src/graphwar_game_server.rs` | 436 | 193 | [`graphwar_game_server.md`](graphwar_game_server.md) |
| `src/graphwar_game_state_manager.rs` | `src/graphwar_game_state_manager.rs` | 1122 | 623 | [`graphwar_game_state_manager.md`](graphwar_game_state_manager.md) · [`graphwar_game_state_manager.part2.md`](graphwar_game_state_manager.part2.md) |
| `src/graphwar_graphics_manager.rs` | `src/graphwar_graphics_manager.rs` | 199 | 108 | [`graphwar_graphics_manager.md`](graphwar_graphics_manager.md) |
| `src/graphwar_id_maker.rs` | `src/graphwar_id_maker.rs` | 19 | 8 | [`graphwar_id_maker.md`](graphwar_id_maker.md) |
| `src/graphwar_lan_broadcaster_v6.rs` | `src/graphwar_lan_broadcaster_v6.rs` | 104 | 69 | [`graphwar_lan_broadcaster_v6.md`](graphwar_lan_broadcaster_v6.md) |
| `src/graphwar_lan_vbox.rs` | `src/graphwar_lan_vbox.rs` | 523 | 238 | [`graphwar_lan_vbox.md`](graphwar_lan_vbox.md) |
| `src/graphwar_level_generator.rs` | `src/graphwar_level_generator.rs` | 399 | 208 | [`graphwar_level_generator.md`](graphwar_level_generator.md) |
| `src/graphwar_level_manager.rs` | `src/graphwar_level_manager.rs` | 726 | 421 | [`graphwar_level_manager.md`](graphwar_level_manager.md) |
| `src/graphwar_life_manager.rs` | `src/graphwar_life_manager.rs` | 112 | 52 | [`graphwar_life_manager.md`](graphwar_life_manager.md) |
| `src/graphwar_lobby_control.rs` | `src/graphwar_lobby_control.rs` | 46 | 28 | [`graphwar_lobby_control.md`](graphwar_lobby_control.md) |
| `src/graphwar_local_player_manager.rs` | `src/graphwar_local_player_manager.rs` | 298 | 169 | [`graphwar_local_player_manager.md`](graphwar_local_player_manager.md) |
| `src/graphwar_logger.rs` | `src/graphwar_logger.rs` | 19 | 12 | [`graphwar_logger.md`](graphwar_logger.md) |
| `src/graphwar_long_press_animation.rs` | `src/graphwar_long_press_animation.rs` | 252 | 109 | [`graphwar_long_press_animation.md`](graphwar_long_press_animation.md) |
| `src/graphwar_mode_manager.rs` | `src/graphwar_mode_manager.rs` | 117 | 48 | [`graphwar_mode_manager.md`](graphwar_mode_manager.md) |
| `src/graphwar_module_container.rs` | `src/graphwar_module_container.rs` | 352 | 122 | [`graphwar_module_container.md`](graphwar_module_container.md) |
| `src/graphwar_name_manager.rs` | `src/graphwar_name_manager.rs` | 180 | 95 | [`graphwar_name_manager.md`](graphwar_name_manager.md) |
| `src/graphwar_nodes.rs` | `src/graphwar_nodes.rs` | 380 | 167 | [`graphwar_nodes.md`](graphwar_nodes.md) |
| `src/graphwar_obstacle_manager.rs` | `src/graphwar_obstacle_manager.rs` | 130 | 87 | [`graphwar_obstacle_manager.md`](graphwar_obstacle_manager.md) |
| `src/graphwar_path_calculator.rs` | `src/graphwar_path_calculator.rs` | 30 | 12 | [`graphwar_path_calculator.md`](graphwar_path_calculator.md) |
| `src/graphwar_plane.rs` | `src/graphwar_plane.rs` | 635 | 297 | [`graphwar_plane.md`](graphwar_plane.md) |
| `src/graphwar_plane_pos_manager.rs` | `src/graphwar_plane_pos_manager.rs` | 342 | 200 | [`graphwar_plane_pos_manager.md`](graphwar_plane_pos_manager.md) |
| `src/graphwar_play_screen_control.rs` | `src/graphwar_play_screen_control.rs` | 1176 | 517 | [`graphwar_play_screen_control.md`](graphwar_play_screen_control.md) · [`graphwar_play_screen_control.part2.md`](graphwar_play_screen_control.part2.md) |
| `src/graphwar_player_config.rs` | `src/graphwar_player_config.rs` | 41 | 22 | [`graphwar_player_config.md`](graphwar_player_config.md) |
| `src/graphwar_player_manager.rs` | `src/graphwar_player_manager.rs` | 158 | 71 | [`graphwar_player_manager.md`](graphwar_player_manager.md) |
| `src/graphwar_player_screen_control.rs` | `src/graphwar_player_screen_control.rs` | 372 | 197 | [`graphwar_player_screen_control.md`](graphwar_player_screen_control.md) |
| `src/graphwar_rank_manager.rs` | `src/graphwar_rank_manager.rs` | 159 | 82 | [`graphwar_rank_manager.md`](graphwar_rank_manager.md) |
| `src/graphwar_remote_event_handler.rs` | `src/graphwar_remote_event_handler.rs` | 213 | 85 | [`graphwar_remote_event_handler.md`](graphwar_remote_event_handler.md) |
| `src/graphwar_replay_control.rs` | `src/graphwar_replay_control.rs` | 113 | 51 | [`graphwar_replay_control.md`](graphwar_replay_control.md) |
| `src/graphwar_replay_player.rs` | `src/graphwar_replay_player.rs` | 178 | 126 | [`graphwar_replay_player.md`](graphwar_replay_player.md) |
| `src/graphwar_replay_reader.rs` | `src/graphwar_replay_reader.rs` | 37 | 15 | [`graphwar_replay_reader.md`](graphwar_replay_reader.md) |
| `src/graphwar_root_node.rs` | `src/graphwar_root_node.rs` | 1068 | 570 | [`graphwar_root_node.md`](graphwar_root_node.md) · [`graphwar_root_node.part2.md`](graphwar_root_node.part2.md) |
| `src/graphwar_server_broker_handler.rs` | `src/graphwar_server_broker_handler.rs` | 122 | 61 | [`graphwar_server_broker_handler.md`](graphwar_server_broker_handler.md) |
| `src/graphwar_server_connection_handler.rs` | `src/graphwar_server_connection_handler.rs` | 46 | 40 | [`graphwar_server_connection_handler.md`](graphwar_server_connection_handler.md) |
| `src/graphwar_setup_control.rs` | `src/graphwar_setup_control.rs` | 1262 | 615 | [`graphwar_setup_control.md`](graphwar_setup_control.md) · [`graphwar_setup_control.part2.md`](graphwar_setup_control.part2.md) |
| `src/graphwar_shot_calculator.rs` | `src/graphwar_shot_calculator.rs` | 447 | 182 | [`graphwar_shot_calculator.md`](graphwar_shot_calculator.md) |
| `src/graphwar_shot_calculator/settle.rs` | `re/scaffold/shot_settle.rs (legacy scaffold moved out of src/)` | 177 | 27 | [`graphwar_shot_calculator_settle.md`](graphwar_shot_calculator_settle.md) |
| `src/graphwar_soldier_manager.rs` | `src/graphwar_soldier_manager.rs` | 194 | 90 | [`graphwar_soldier_manager.md`](graphwar_soldier_manager.md) |
| `src/graphwar_stream_buffer.rs` | `src/graphwar_stream_buffer.rs` | 129 | 71 | [`graphwar_stream_buffer.md`](graphwar_stream_buffer.md) |
| `src/graphwar_target_manager.rs` | `src/graphwar_target_manager.rs` | 145 | 63 | [`graphwar_target_manager.md`](graphwar_target_manager.md) |
| `src/graphwar_team_manager.rs` | `src/graphwar_team_manager.rs` | 185 | 58 | [`graphwar_team_manager.md`](graphwar_team_manager.md) |
| `src/graphwar_texture_loader.rs` | `src/graphwar_texture_loader.rs` | 83 | 47 | [`graphwar_texture_loader.md`](graphwar_texture_loader.md) |
| `src/graphwar_tick_handler.rs` | `src/graphwar_tick_handler.rs` | 168 | 79 | [`graphwar_tick_handler.md`](graphwar_tick_handler.md) |
| `src/graphwar_turn_manager.rs` | `src/graphwar_turn_manager.rs` | 87 | 54 | [`graphwar_turn_manager.md`](graphwar_turn_manager.md) |
| `src/graphwar_version.rs` | `src/graphwar_version.rs` | 5 | 4 | [`graphwar_version.md`](graphwar_version.md) |
| `src/graphwar_video_writer.rs` | `src/graphwar_video_writer.rs` | 20 | 13 | [`graphwar_video_writer.md`](graphwar_video_writer.md) |
| `src/lib.rs` | `src/lib.rs` | 77 | 46 | [`lib.md`](lib.md) |
| `src/math_function.rs` | `src/math_function.rs` | 363 | 194 | [`math_function.md`](math_function.md) |
| `src/math_function/to_text.rs` | `src/math_function.rs (merged back into flat module)` | 28 | 14 | [`math_function_to_text.md`](math_function_to_text.md) |
| `src/obstacle_drawer.rs` | `src/obstacle_drawer.rs` | 138 | 62 | [`obstacle_drawer.md`](obstacle_drawer.md) |
| `src/plane.rs` | `re/scaffold/plane.rs (legacy scaffold moved out of src/)` | 93 | 23 | [`plane.md`](plane.md) |
| `src/player_showcase.rs` | `src/player_showcase.rs` | 682 | 286 | [`player_showcase.md`](player_showcase.md) |
| `src/polish_notation_converter.rs` | `src/polish_notation_converter.rs` | 61 | 32 | [`polish_notation_converter.md`](polish_notation_converter.md) |
| `src/server.rs` | `re/scaffold/server.rs (legacy scaffold moved out of src/)` | 7 | 2 | [`server.md`](server.md) |
| `src/server_broker_request_connection.rs` | `src/server_broker_request_connection.rs` | 43 | 27 | [`server_broker_request_connection.md`](server_broker_request_connection.md) |
| `src/time_probe.rs` | `src/time_probe.rs` | 26 | 15 | [`time_probe.md`](time_probe.md) |
| `src/weak_caller.rs` | `src/weak_caller.rs` | 6 | 5 | [`weak_caller.md`](weak_caller.md) |
