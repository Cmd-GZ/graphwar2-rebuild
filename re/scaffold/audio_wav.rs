// Development-only audio inspection and synthetic PCM checks.
impl GodotAudioControl {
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
        self.resources.slot_streams[Self::slot_index(slot)].is_instance_valid()
    }

    pub fn humm_loaded(&self) -> bool {
        !self.resources.humm_pcm.is_empty()
    }

    pub fn humm_sample_count(&self) -> usize {
        self.resources.humm_pcm.len()
    }

    pub fn loaded_asset_count(&self) -> usize {
        SoundSlot::ALL
            .iter()
            .filter(|s| self.slot_loaded(**s))
            .count()
            + usize::from(self.humm_loaded())
    }

    pub fn has_active_humm_players(&self) -> bool {
        !self.resources.humm_players.is_empty()
    }

    pub fn active_effect_player_volumes(&self) -> Vec<(SoundSlot, f32)> {
        self.queue
            .iter()
            .filter_map(|data| {
                let p = &data.slot.0;
                if !p.is_instance_valid() {
                    return None;
                }
                Some((self.resources.slot_of(p)?, p.get_volume_db()))
            })
            .collect()
    }

    pub fn stop_all(&mut self) {
        for mut item in self.queue.drain(..) {
            if item.slot.0.is_instance_valid() {
                item.slot.0.stop();
            }
        }
        for entry in self.resources.humm_players.values_mut() {
            if entry.player.is_instance_valid() {
                entry.player.stop();
            }
        }
        self.resources.humm_players.clear();
    }
}

#[cfg(test)]
mod wav_tests {
    use super::read_humm;
    use serde_json::Value;

    fn check(names: &[&str]) {
        let mut seen = Vec::new();
        for line in include_str!("../fixtures/audio_start_truth.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let key = row["case"].as_str().unwrap();
            if !names.contains(&key) {
                continue;
            }
            let wav: Vec<u8> = serde_json::from_value(row["wav"].clone()).unwrap();
            let got = std::panic::catch_unwind(|| read_humm(&wav));
            if row["panic"].is_null() {
                let expected: Vec<i16> = serde_json::from_value(row["pcm"].clone()).unwrap();
                assert_eq!(got.unwrap(), expected, "{key}");
            } else {
                assert!(matches!(row["panic"][0].as_u64(), Some(245 | 247)));
                assert!(got.is_err(), "{key}");
            }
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
