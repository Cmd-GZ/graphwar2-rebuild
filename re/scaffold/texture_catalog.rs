// Records requested logical paths and optional test values without constructing Godot handles.
#[derive(Debug)]
pub struct TextureCatalog<T = String> {
    pub axis: HashMap<AxisMode, T>,
    pub function: HashMap<FunctionMode, T>,
    pub turns: HashMap<TurnMode, T>,
    pub time: HashMap<TimeMode, T>,
    pub view: HashMap<ViewFunctionMode, T>,
    pub names: HashMap<bool, T>,
    pub mute: HashMap<bool, T>,
    pub skin: HashMap<String, T>,
    pub face: HashMap<String, T>,
    pub hat: HashMap<String, T>,
    pub ranks: HashMap<u32, T>,
    pub play: Option<T>,
    pub pause: Option<T>,
    pub lock: Option<T>,
    pub unlock: Option<T>,
    pub empty: Option<T>,
    pub empty_set: Option<T>,
    pub chat: HashMap<ChatTextures, T>,
}

impl TextureCatalog {
    pub fn paths() -> Self {
        Self::load_with(|path| Some(path.to_owned()))
    }
}

impl<T: Clone> Default for TextureCatalog<T> {
    fn default() -> Self {
        Self::load_with(|_| None)
    }
}

impl<T: Clone> TextureCatalog<T> {
    pub fn load_with(mut load: impl FnMut(&str) -> Option<T>) -> Self {
        fn table<K: Eq + std::hash::Hash, T>(
            keys: impl IntoIterator<Item = K>,
            mut get: impl FnMut(&K) -> Option<T>,
        ) -> HashMap<K, T> {
            let mut result = HashMap::new();
            for key in keys {
                if let Some(texture) = get(&key) {
                    result.insert(key, texture);
                }
            }
            result
        }

        let axis = table(AxisMode::ALL, |mode| load(mode.icon_path()));
        let function = table(FunctionMode::ALL, |mode| load(mode.icon_path()));
        let turns = table(TurnMode::ALL, |mode| load(mode.icon_path()));
        let time = table(TimeMode::ALL, |mode| load(mode.icon_path()));
        let view = table([ViewFunctionMode::Recent, ViewFunctionMode::All], |mode| {
            load(&ui_icon_path(view_functions_button_icon_name(
                *mode == ViewFunctionMode::All,
            )))
        });
        let names = table([true, false], |show| {
            load(&ui_icon_path(names_button_icon_name(*show)))
        });
        let mute = table([true, false], |muted| {
            load(&ui_icon_path(mute_button_icon_name(*muted)))
        });
        let skin = table(SKINS.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Skin, name))
        });
        let face = table(FACES.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Face, name))
        });
        let hat = table(HATS.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Hat, name))
        });
        let ranks = table(0..RANKS.len() as u32, |rank| {
            load(&rank_icon_path(RANKS[*rank as usize]))
        });
        let play = load("res://play_option.svg");
        let pause = load("res://pause_option.svg");
        let lock = load("res://lock.svg");
        let unlock = load("res://unlock.svg");
        let empty = load(NO_HAT_TYPO_PATH);
        let empty_set = load("res://empty_set.svg");
        let chat = table(ChatTextures::ALL, |state| load(state.icon_path()));
        Self {
            axis,
            function,
            turns,
            time,
            view,
            names,
            mute,
            skin,
            face,
            hat,
            ranks,
            play,
            pause,
            lock,
            unlock,
            empty,
            empty_set,
            chat,
        }
    }
}

impl<T: Clone> TextureCatalog<T> {
    pub fn get_skin_texture(&self, name: &str) -> Option<T> {
        self.skin.get(name).cloned()
    }

    pub fn get_face_texture(&self, name: &str) -> Option<T> {
        self.face.get(name).cloned()
    }

    pub fn get_hat_texture(&self, name: &str) -> Option<T> {
        self.hat.get(name).cloned()
    }

    pub fn get_rank_texture(&self, rank: u32) -> Option<T> {
        self.ranks.get(&rank).cloned()
    }

    pub fn get_axis_mode_texture(&self, mode: &AxisMode) -> Option<T> {
        self.axis.get(mode).cloned()
    }

    pub fn get_function_mode_texture(&self, mode: &FunctionMode) -> Option<T> {
        self.function.get(mode).cloned()
    }

    pub fn get_turn_mode_texture(&self, mode: &TurnMode) -> Option<T> {
        self.turns.get(mode).cloned()
    }

    pub fn get_time_mode_texture(&self, mode: &TimeMode) -> Option<T> {
        self.time.get(mode).cloned()
    }

    pub fn get_view_function_texture(&self, mode: &ViewFunctionMode) -> Option<T> {
        self.view.get(mode).cloned()
    }

    pub fn get_names_button_texture(&self, show: &bool) -> Option<T> {
        self.names.get(show).cloned()
    }

    pub fn get_mute_button_texture(&self, muted: &bool) -> Option<T> {
        self.mute.get(muted).cloned()
    }

    /// Looks up a chat button texture by value, panicking if the state key is absent.
    pub fn get_chat_texture(&self, state: ChatTextures) -> T {
        self.chat.get(&state).unwrap().clone()
    }

    pub fn get_play_option_texture(&self) -> Option<T> {
        self.play.clone()
    }

    pub fn get_pause_option_texture(&self) -> Option<T> {
        self.pause.clone()
    }

    pub fn get_lock_option_texture(&self, locked: bool) -> Option<T> {
        if locked {
            self.lock.clone()
        } else {
            self.unlock.clone()
        }
    }

    pub fn get_empty_texture(&self) -> Option<T> {
        self.empty.clone()
    }

    pub fn get_empty_set_texture(&self) -> Option<T> {
        self.empty_set.clone()
    }

    /// Resolves a UI icon slot by stem name without maintaining a separate string table.
    pub fn ui_by_name(&self, name: &str) -> Option<T> {
        fn key<K: Copy>(keys: &[K], path: fn(K) -> &'static str, name: &str) -> Option<K> {
            keys.iter().copied().find(|&k| {
                path(k)
                    .strip_prefix("res://")
                    .and_then(|s| s.strip_suffix(".svg"))
                    == Some(name)
            })
        }
        match name {
            "play_option" => self.get_play_option_texture(),
            "pause_option" => self.get_pause_option_texture(),
            "lock" | "unlock" => self.get_lock_option_texture(name == "lock"),
            EMPTY_SET_ICON => self.get_empty_set_texture(),
            "view_names" | "hide_names" => self.get_names_button_texture(&(name == "view_names")),
            "mute" | "unmute" => self.get_mute_button_texture(&(name == "mute")),
            "view_recent_functions" => self.get_view_function_texture(&ViewFunctionMode::Recent),
            "view_all_functions" => self.get_view_function_texture(&ViewFunctionMode::All),
            _ => {
                if let Some(mode) = key(&AxisMode::ALL, AxisMode::icon_path, name) {
                    return self.get_axis_mode_texture(&mode);
                }
                if let Some(mode) = key(&FunctionMode::ALL, FunctionMode::icon_path, name) {
                    return self.get_function_mode_texture(&mode);
                }
                if let Some(mode) = key(&TurnMode::ALL, TurnMode::icon_path, name) {
                    return self.get_turn_mode_texture(&mode);
                }
                if let Some(mode) = key(&TimeMode::ALL, TimeMode::icon_path, name) {
                    return self.get_time_mode_texture(&mode);
                }
                let state = key(&ChatTextures::ALL, ChatTextures::icon_path, name)?;
                self.chat
                    .contains_key(&state)
                    .then(|| self.get_chat_texture(state))
            }
        }
    }
}

impl<T> TextureCatalog<T> {
    /// Total count of entries across the three cosmetic tables (`skin`, `face`, `hat`).
    pub fn len(&self) -> usize {
        self.skin.len() + self.face.len() + self.hat.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Total count of populated slots across all 12 maps and 6 direct icon fields.
    pub fn loaded_count(&self) -> usize {
        let direct = [
            &self.play,
            &self.pause,
            &self.lock,
            &self.unlock,
            &self.empty,
            &self.empty_set,
        ];
        self.axis.len()
            + self.function.len()
            + self.turns.len()
            + self.time.len()
            + self.view.len()
            + self.names.len()
            + self.mute.len()
            + self.len()
            + self.ranks.len()
            + self.chat.len()
            + direct.iter().filter(|slot| slot.is_some()).count()
    }
}

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
impl GraphwarTextureLoader {
    pub fn loaded_count(&self) -> usize {
        self.axis.len()
            + self.function.len()
            + self.turns.len()
            + self.time.len()
            + self.view.len()
            + self.names.len()
            + self.mute.len()
            + self.skin.len()
            + self.face.len()
            + self.hat.len()
            + self.ranks.len()
            + self.chat.len()
            + 6
    }
}
