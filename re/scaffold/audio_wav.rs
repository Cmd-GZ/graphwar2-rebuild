// Development-only audio inspection and synthetic PCM checks.
/// Trajectory snapshot used by standalone audio verification probes.
#[derive(Debug, Clone)]
pub struct ActiveFunctionSnapshot {
    pub id: u32,
    pub active_tick: u32,
    pub points: Vec<vector2d::Vector2D<f64>>,
}

/// Diagnostic record emitted when a queued one-shot `AudioStreamPlayer` begins playing.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct AudioPlayedRecord {
    pub slot: SoundSlot,
    pub event: &'static str,
    pub start_tick: u32,
    pub played_tick: u32,
    pub volume_db: f32,
}

impl GraphwarAudioControl {
    audio_probe_events!();
    fn slot_of(
        streams: &[Gd<AudioStreamMp3>],
        player: &Gd<AudioStreamPlayer>,
    ) -> Option<SoundSlot> {
        let stream = player.get_stream()?.try_cast::<AudioStreamMp3>().ok()?;
        let i = streams.iter().position(|s| s == &stream)?;
        Some(SoundSlot::ALL[i])
    }

    fn record_effect(
        parent: &Gd<Node>,
        streams: &[Gd<AudioStreamMp3>],
        data: &EffectAudioData,
        now: u32,
    ) {
        let Some(slot) = Self::slot_of(streams, &data.player) else {
            return;
        };
        let event = match slot {
            SoundSlot::Pop => "soldier_info_event",
            SoundSlot::Unpop => "entity_removed_event",
            _ => "effect_info_event",
        };
        let play = AudioPlayedRecord {
            slot,
            event,
            start_tick: data.value,
            played_tick: now,
            volume_db: data.player.get_volume_db(),
        };
        crate::graphwar_root_node::record_audio_play(parent.obj_sys() as usize, play);
    }
}

impl GraphwarAudioControl {
    /// Returns `(field_name, byte_offset, byte_size)` for all 10 flattened controller fields.
    pub const fn field_layout() -> [(&'static str, usize, usize); 10] {
        use std::mem::{offset_of, size_of};
        [
            (
                "queue",
                offset_of!(Self, queue),
                size_of::<Vec<EffectAudioData>>(),
            ),
            (
                "weak_self",
                offset_of!(Self, weak_self),
                size_of::<std::rc::Weak<RefCell<Self>>>(),
            ),
            (
                "loader",
                offset_of!(Self, loader),
                size_of::<Rc<RefCell<GraphwarTextureLoader>>>(),
            ),
            (
                "humm_players",
                offset_of!(Self, humm_players),
                size_of::<HashMap<u32, FunctionAudioData>>(),
            ),
            (
                "humm_pcm",
                offset_of!(Self, humm_pcm),
                size_of::<Rc<Vec<i16>>>(),
            ),
            ("parent", offset_of!(Self, parent), size_of::<Gd<Node>>()),
            (
                "mute_button",
                offset_of!(Self, mute_button),
                size_of::<Gd<Button>>(),
            ),
            (
                "slot_streams",
                offset_of!(Self, slot_streams),
                size_of::<[Gd<AudioStreamMp3>; 5]>(),
            ),
            ("muted", offset_of!(Self, muted), size_of::<bool>()),
            (
                "hidden_muted",
                offset_of!(Self, hidden_muted),
                size_of::<bool>(),
            ),
        ]
    }

    pub(crate) fn process_manual(&mut self, now: u32, entries: &[ActiveFunctionSnapshot]) {
        let active: Vec<_> = entries.iter().map(|f| f.id).collect();
        self.create_new_function_audios(&active, now);
        for (&id, entry) in &mut self.humm_players {
            let Some(playback) = entry.player.get_stream_playback() else {
                continue;
            };
            let mut playback = playback.cast::<AudioStreamGeneratorPlayback>();
            let f = entries.iter().find(|f| f.id == id).unwrap();
            entry.push(&mut playback, || Some((&f.points, f.active_tick)));
        }
        self.process_effect_audio(now);
    }

    pub(crate) fn probe_missing_assets(root: &str) -> PackedStringArray {
        let mut missing = PackedStringArray::new();
        for path in SoundSlot::ALL
            .map(SoundSlot::path)
            .into_iter()
            .chain([SFX_HUMM])
        {
            let local = format!("{root}/{}", path.strip_prefix("res://").unwrap());
            let valid = if !FileAccess::file_exists(&local) {
                false
            } else if path == SFX_HUMM {
                let data = FileAccess::get_file_as_bytes(&local);
                hound::WavReader::new(data.as_slice())
                    .is_ok_and(|mut r| r.samples::<i16>().all(|sample| sample.is_ok()))
            } else {
                godot::classes::ResourceLoader::singleton().exists(&local)
                    && try_load::<AudioStreamMp3>(&local).is_ok()
            };
            if !valid {
                missing.push(&GString::from(path));
            }
        }
        missing
    }

    pub fn missing_assets(&self) -> Vec<String> {
        let mut paths: Vec<_> = SoundSlot::ALL
            .into_iter()
            .filter(|s| !self.slot_loaded(*s))
            .map(|s| s.path().to_owned())
            .collect();
        if !self.humm_loaded() {
            paths.push(SFX_HUMM.to_owned());
        }
        paths
    }

    pub fn slot_loaded(&self, slot: SoundSlot) -> bool {
        self.slot_streams[Self::slot_index(slot)].is_instance_valid()
    }

    pub fn humm_loaded(&self) -> bool {
        !self.humm_pcm.is_empty()
    }

    pub fn humm_sample_count(&self) -> usize {
        self.humm_pcm.len()
    }

    pub fn loaded_asset_count(&self) -> usize {
        SoundSlot::ALL
            .iter()
            .filter(|s| self.slot_loaded(**s))
            .count()
            + usize::from(self.humm_loaded())
    }

    pub fn has_active_humm_players(&self) -> bool {
        !self.humm_players.is_empty()
    }

    pub fn active_effect_player_volumes(&self) -> Vec<(SoundSlot, f32)> {
        self.queue
            .iter()
            .filter_map(|data| {
                let p = &data.player;
                if !p.is_instance_valid() {
                    return None;
                }
                Some((Self::slot_of(&self.slot_streams, p)?, p.get_volume_db()))
            })
            .collect()
    }

    pub fn stop_all(&mut self) {
        for mut item in self.queue.drain(..) {
            if item.player.is_instance_valid() {
                item.player.stop();
            }
        }
        for entry in self.humm_players.values_mut() {
            if entry.player.is_instance_valid() {
                entry.player.stop();
            }
        }
        self.humm_players.clear();
    }
}

#[cfg(test)]
mod wav_tests {
    use serde_json::Value;

    // Check the decoder independently. audio_wav_pair.py exercises the compiled constructor.
    #[derive(Debug, PartialEq)]
    enum Failure {
        Reader,
        Sample,
    }

    fn check(names: &[&str]) {
        let mut seen = Vec::new();
        for line in include_str!("../fixtures/audio_start_truth.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let key = row["case"].as_str().unwrap();
            if !names.contains(&key) {
                continue;
            }
            let wav: Vec<u8> = serde_json::from_value(row["wav"].clone()).unwrap();
            let got = hound::WavReader::new(wav.as_slice())
                .map_err(|_| Failure::Reader)
                .and_then(|mut reader| {
                    reader
                        .samples::<i16>()
                        .collect::<Result<Vec<_>, _>>()
                        .map_err(|_| Failure::Sample)
                });
            let expected = match row["panic"][0].as_u64() {
                None if row["panic"].is_null() => {
                    Ok(serde_json::from_value(row["pcm"].clone()).unwrap())
                }
                Some(245) => Err(Failure::Reader),
                Some(247) => Err(Failure::Sample),
                other => panic!("unexpected failure site for {key}: {other:?}"),
            };
            assert_eq!(got, expected, "{key}");
            seen.push(key.to_string());
        }
        assert_eq!(seen, names);
    }

    #[test]
    fn signed_samples_and_interleaved_channels() {
        check(&["mono", "stereo"]);
    }

    #[test]
    fn eight_bit_pcm_is_centered_without_rescaling() {
        check(&["unsigned8"]);
    }

    #[test]
    fn zero_samples_and_empty_input() {
        check(&["empty-data", "empty-file"]);
    }

    #[test]
    fn junk_chunks() {
        check(&["even-chunk", "padded-chunk"]);
    }

    #[test]
    fn malformed_header_and_truncated_samples() {
        check(&["bad-header", "no-data-tag", "truncated"]);
    }

    #[test]
    fn unsupported_sample_types() {
        check(&["signed24", "float32"]);
    }
}
