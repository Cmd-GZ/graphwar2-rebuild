//! Godot bridge for the replay list. Actual nodes, the reader and the
//! pending filenames all live in GraphwarReplayScreenControl. The directory
//! override and selected-path diagnostics belong only to the test host.
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_replay_control::{LoadedGame, ReplayEntryInfo, ReplaySelection};
use crate::graphwar_replay_reader::GraphwarReplayReader;
use crate::graphwar_turn_manager::TurnMode;

/// 离线宿主的两个不透明字。Godot 模式直接存 Gd<Node>。
pub type ReplayRowId = [u64; 2];

/// 当前帧列表处理结果，只供宿主与验收查看。原版内层不保存条目镜像。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReplayProcessStep<N = ReplayRowId> {
    Idle,
    SkippedEmptyGameName { file_name: String },
    SkippedDuplicate { file_name: String },
    Added { row_id: N, info: ReplayEntryInfo },
}

/// 目录读取和文件打开由宿主提供。刷新及逐帧加载共用一个读取器，点击时另建。
pub trait ReplayFiles {
    fn load_games(&mut self) -> Vec<String>;
    fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame;
}

/// Godot 节点操作。真实宿主以 Gd<Node> 和 Gd<VBoxContainer> 实例化控制器。
pub trait ReplayScreenHost: ReplayFiles {
    type Node: Clone;
    type Container;
    type Button;

    fn find_replays_container(&mut self, root: &Self::Node) -> Option<Self::Container>;
    fn queue_free_row(&mut self, row: &mut Self::Node);
    fn instantiate_replay_row(
        &mut self,
        container: &mut Self::Container,
        file_name: &str,
        selection: ReplaySelection,
    ) -> Self::Node;
    fn set_replay_name(&mut self, row: &Self::Node, text: &str);
    fn set_game_name(&mut self, row: &Self::Node, text: &str);
    fn set_axis_mode_icon(&mut self, row: &Self::Node, mode: AxisMode);
    fn set_function_mode_icon(&mut self, row: &Self::Node, mode: FunctionMode);
    fn set_turn_mode_icon(&mut self, row: &Self::Node, mode: TurnMode);
    fn time_mode_button(&mut self, row: &Self::Node) -> Self::Button;
    fn time_mode_button_text(&self, button: &Self::Button) -> String;
    fn set_time_mode_icon(&mut self, button: &mut Self::Button, mode: TimeMode);
    fn clear_time_mode_icon_and_set_text(&mut self, button: &mut Self::Button, text: &str);
}

#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::rc::Rc;
    use std::sync::mpsc::{self, Receiver, Sender};

    use godot::classes::file_access::ModeFlags;
    use godot::classes::{
        Button, FileAccess, Label, Node, PackedScene, ResourceLoader, Texture2D, VBoxContainer,
    };
    use godot::prelude::*;

    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_replay_control::{
        GraphwarReplayScreenControl, LoadedGame, ReplayFiles, ReplayScreenHost, ReplaySelection,
        ENTRY_GAME_NAME_LABEL, ENTRY_NAME_LABEL, ENTRY_SCENE, MODE_BUTTONS, PLAY_REPLAY_BUTTON,
        REPLAYS_CONTAINER, SET_BUTTON_ICON,
    };
    use crate::graphwar_replay_reader::{GraphwarReplayReader, REPLAY_DIR};
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::graphwar_turn_manager::TurnMode;

    type Control = GraphwarReplayScreenControl<Gd<Node>, Gd<VBoxContainer>>;

    // Debug gdext can keep an additional checked class id on every Gd.
    // Release Gd has the original two words, including in the entry buckets.
    #[cfg(all(target_pointer_width = "64", not(debug_assertions)))]
    const _: () = {
        assert!(size_of::<Gd<Node>>() == 16);
        assert!(size_of::<(String, Gd<Node>)>() == 40);
        assert!(size_of::<Control>() == 160);
        assert!(size_of::<RefCell<Control>>() + 16 == 184);
    };

    #[derive(Clone)]
    struct Directory(String);

    impl Directory {
        fn path(&self, file_name: &str) -> String {
            let separator = if self.0.ends_with('/') { "" } else { "/" };
            format!("{}{separator}{file_name}", self.0)
        }
    }

    impl ReplayFiles for Directory {
        fn load_games(&mut self) -> Vec<String> {
            let packed = crate::_scaffold::replay_store::replay_file_names(&self.0);
            packed.as_slice().iter().map(ToString::to_string).collect()
        }

        fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame {
            reader.load_game(file_name.to_owned(), |path, cap| {
                let path = if self.0 == REPLAY_DIR {
                    GString::from(path)
                } else {
                    GString::from(self.path(file_name).as_str())
                };
                let mut file = FileAccess::open(&path, ModeFlags::READ)?;
                Some(file.get_buffer(i64::from(cap)).to_vec())
            })
        }
    }

    fn child<T>(row: &Gd<Node>, name: &str) -> Gd<T>
    where
        T: Inherits<Node>,
    {
        row.find_child_ex(name)
            .recursive(true)
            .owned(false)
            .done()
            .unwrap_or_else(|| panic!("missing {name} in {ENTRY_SCENE}"))
            .cast::<T>()
    }

    fn mode_icon(button: &mut Gd<Button>, texture: Option<Gd<Texture2D>>) {
        if let Some(texture) = texture {
            button.set_button_icon(&texture);
        }
    }

    struct GodotReplayHost {
        directory: Directory,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
        selected_path_tx: Sender<String>,
    }

    impl ReplayFiles for GodotReplayHost {
        fn load_games(&mut self) -> Vec<String> {
            self.directory.load_games()
        }

        fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame {
            self.directory.load_game(reader, file_name)
        }
    }

    impl ReplayScreenHost for GodotReplayHost {
        type Node = Gd<Node>;
        type Container = Gd<VBoxContainer>;
        type Button = Gd<Button>;

        fn find_replays_container(&mut self, root: &Self::Node) -> Option<Self::Container> {
            root.find_child_ex(REPLAYS_CONTAINER)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<VBoxContainer>()
                .ok()
        }

        fn queue_free_row(&mut self, row: &mut Self::Node) {
            row.queue_free();
        }

        fn instantiate_replay_row(
            &mut self,
            container: &mut Self::Container,
            file_name: &str,
            mut selection: ReplaySelection,
        ) -> Self::Node {
            let mut row = ResourceLoader::singleton()
                .load(ENTRY_SCENE)
                .expect("replay_entry.tscn")
                .cast::<PackedScene>()
                .instantiate()
                .expect("instantiate replay_entry");
            let mut directory = self.directory.clone();
            let full_path = directory.path(file_name);
            row.set_meta(
                "replay_path",
                &GString::from(full_path.as_str()).to_variant(),
            );
            row.set_meta(
                "replay_file",
                &GString::from(file_name).to_variant(),
            );
            container.add_child(&row);
            let path_tx = self.selected_path_tx.clone();
            child::<GraphwarButton>(&row, PLAY_REPLAY_BUTTON)
                .bind_mut()
                .add_pressed_callback(Box::new(move |_text| {
                    if selection(&mut directory) {
                        let _ = path_tx.send(full_path.clone());
                    }
                }));
            row
        }

        fn set_replay_name(&mut self, row: &Self::Node, text: &str) {
            child::<Label>(row, ENTRY_NAME_LABEL).set_text(&GString::from(text));
        }

        fn set_game_name(&mut self, row: &Self::Node, text: &str) {
            child::<Label>(row, ENTRY_GAME_NAME_LABEL).set_text(&GString::from(text));
        }

        fn set_axis_mode_icon(&mut self, row: &Self::Node, mode: AxisMode) {
            mode_icon(
                &mut child(row, MODE_BUTTONS[0]),
                self.texture_loader
                    .borrow()
                    .get_axis_mode_texture(mode as u8),
            );
        }

        fn set_function_mode_icon(&mut self, row: &Self::Node, mode: FunctionMode) {
            mode_icon(
                &mut child(row, MODE_BUTTONS[1]),
                self.texture_loader
                    .borrow()
                    .get_function_mode_texture(mode as u8),
            );
        }

        fn set_turn_mode_icon(&mut self, row: &Self::Node, mode: TurnMode) {
            mode_icon(
                &mut child(row, MODE_BUTTONS[2]),
                self.texture_loader
                    .borrow()
                    .get_turn_mode_texture(mode as u8),
            );
        }

        fn time_mode_button(&mut self, row: &Self::Node) -> Self::Button {
            child(row, MODE_BUTTONS[3])
        }

        fn time_mode_button_text(&self, button: &Self::Button) -> String {
            button.get_text().to_string()
        }

        fn set_time_mode_icon(&mut self, button: &mut Self::Button, mode: TimeMode) {
            mode_icon(
                button,
                self.texture_loader
                    .borrow()
                    .get_time_mode_texture(mode as u8),
            );
        }

        fn clear_time_mode_icon_and_set_text(&mut self, button: &mut Self::Button, text: &str) {
            button.call(SET_BUTTON_ICON, &[Variant::nil()]);
            button.set_text(&GString::from(text));
        }
    }

    /// Only the control is in the Rc. The host supplies external services.
    pub struct LiveReplayScreenControl {
        control: Rc<RefCell<Control>>,
        host: GodotReplayHost,
    }

    impl LiveReplayScreenControl {
        pub fn mount(
            root: &Gd<Node>,
            texture_loader: Rc<RefCell<GodotTextureLoader>>,
        ) -> Option<(Rc<RefCell<Self>>, Receiver<LoadedGame>, Receiver<String>)> {
            let (selected_path_tx, path_rx) = mpsc::channel();
            let mut host = GodotReplayHost {
                directory: Directory(REPLAY_DIR.to_owned()),
                texture_loader,
                selected_path_tx,
            };
            let (control, rx) = Control::new(root.clone(), &mut host)?;
            Some((Rc::new(RefCell::new(Self { control, host })), rx, path_rx))
        }

        pub fn set_scan_dir(&mut self, dir: &str) {
            let dir = dir.trim();
            self.host.directory.0 = if dir.is_empty() { REPLAY_DIR } else { dir }.to_owned();
            self.update();
        }

        pub fn update(&mut self) {
            self.control.borrow_mut().update(&mut self.host);
        }

        pub fn process(&mut self) {
            self.control.borrow_mut().process(&mut self.host);
        }

        pub fn entry_count(&self) -> usize {
            self.control.borrow().entry_count()
        }

        pub fn pending_count(&self) -> usize {
            self.control.borrow().pending_replays().len()
        }
    }
}
