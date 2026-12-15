//! 玩家页使用的 Godot 接口。商品、回调、查找顺序与排布规则见 graphwar_player_screen_control。

use super::player_config_file::PlayerConfigFile;
use crate::graphwar_player_screen_control::ConfigField;
use crate::graphwar_player_screen_control::GraphwarPlayerScreenControl;

/// 对应 VBoxContainer 的直接子节点。新行要先接收控件，再挂到容器。
pub trait ButtonRows<T> {
    fn row_size(&self, index: usize) -> Option<usize>;
    fn push_to_row(&mut self, index: usize, button: T);
    fn append_row(&mut self, button: T);
}

impl<T> ButtonRows<T> for Vec<Vec<T>> {
    fn row_size(&self, index: usize) -> Option<usize> {
        self.get(index).map(Vec::len)
    }
    fn push_to_row(&mut self, index: usize, button: T) {
        self[index].push(button);
    }
    fn append_row(&mut self, button: T) {
        self.push(vec![button]);
    }
}

pub trait ButtonIconSink {
    type Node;
    type Button;
    type Texture;

    fn children(&self, node: Self::Node) -> Vec<Self::Node>;
    fn node_by_name_rec(&self, node: &Self::Node, name: &str) -> Option<Self::Button>;
    fn set_button_icon(&mut self, button: Self::Button, icon: &Self::Texture);
}

pub trait PlayerScreenHost: PlayerConfigFile + ButtonIconSink {
    /// Godot passes only &str. The test host also supplies its own mutable scene.
    type Input<'a>;
    const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);
    const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>);

    fn root_loader(&mut self, name: &str) -> Option<()>;
    fn set_block_visible(&mut self, block: &str, visible: bool) -> Option<()>;
    fn vbox(&self, name: &str) -> Option<Self::Node>;
    fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture>;
    fn new_button(&mut self) -> (Self::Node, Self::Button);
    fn instantiate(&mut self, scene: &str) -> Self::Node;
    fn configure(
        &mut self,
        button: Self::Button,
        icon: Self::Texture,
        item: &str,
        handler: Box<dyn for<'a> FnMut(Self::Input<'a>)>,
    );
    fn insert(&mut self, vbox: &Self::Node, entry: Self::Node);
}

#[cfg(feature = "gdext-bindings")]
pub(crate) use live::GodotPlayerScreenHost;

#[cfg(feature = "gdext-bindings")]
mod live {
    use super::*;
    use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_root_node::GraphwarRootNode;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use godot::classes::control::MouseFilter;
    use godot::classes::{Button, Control, HBoxContainer, Node, Texture2D, VBoxContainer};
    use godot::prelude::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    /// 短借用。启动时由根节点传入加载器，按钮回调则通过 root_loader 重取它。
    pub(crate) struct GodotPlayerScreenHost {
        node: Gd<Node>,
        loader: Option<Rc<RefCell<GodotTextureLoader>>>,
        file: GodotPlayerConfigFile,
    }

    impl GodotPlayerScreenHost {
        pub(crate) fn new(
            ctrl: &GraphwarPlayerScreenControl,
            loader: Option<Rc<RefCell<GodotTextureLoader>>>,
        ) -> Self {
            Self {
                node: ctrl.node.clone().expect("mounted player screen"),
                loader,
                file: GodotPlayerConfigFile::default(),
            }
        }
    }

    impl PlayerConfigFile for GodotPlayerScreenHost {
        fn open_write(&mut self, path: &str) -> bool {
            self.file.open_write(path)
        }
        fn store_string(&mut self, text: &str) {
            self.file.store_string(text);
        }
        fn close(&mut self) {
            self.file.close();
        }
    }

    struct Rows {
        vbox: Gd<Node>,
        rows: Array<Gd<Node>>,
    }

    impl ButtonRows<Gd<Node>> for Rows {
        fn row_size(&self, index: usize) -> Option<usize> {
            self.rows.get(index).map(|row| row.get_children().len())
        }
        fn push_to_row(&mut self, index: usize, button: Gd<Node>) {
            self.rows.at(index).add_child(&button);
        }
        fn append_row(&mut self, button: Gd<Node>) {
            let mut row = HBoxContainer::new_alloc();
            row.add_child(&button);
            self.vbox.add_child(&row.upcast::<Node>());
        }
    }

    impl ButtonIconSink for GodotPlayerScreenHost {
        type Node = Gd<Node>;
        type Button = Gd<GraphwarButton>;
        type Texture = Gd<Texture2D>;

        fn children(&self, node: Gd<Node>) -> Vec<Gd<Node>> {
            node.get_children().iter_shared().collect()
        }
        fn node_by_name_rec(&self, node: &Gd<Node>, name: &str) -> Option<Self::Button> {
            GraphwarNodes::get_node_by_name_rec::<GraphwarButton>(node.clone(), name)
        }
        fn set_button_icon(&mut self, button: Self::Button, icon: &Self::Texture) {
            button.upcast::<Button>().set_button_icon(icon);
        }
    }

    impl PlayerScreenHost for GodotPlayerScreenHost {
        type Input<'a> = &'a str;

        const SKIN_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.skin_button_pressed(&mut Self::new(target, None), name);
            };
        const FACE_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.face_button_pressed(&mut Self::new(target, None), name);
            };
        const HAT_PRESSED: fn(&mut GraphwarPlayerScreenControl, Self::Input<'_>) =
            |target, name| {
                target.hat_button_pressed(&mut Self::new(target, None), name);
            };

        fn root_loader(&mut self, name: &str) -> Option<()> {
            let root =
                GraphwarNodes::get_node_by_name::<GraphwarRootNode>(self.node.clone(), name)?;
            self.loader = Some(root.bind().texture_loader());
            Some(())
        }

        fn set_block_visible(&mut self, block: &str, visible: bool) -> Option<()> {
            GraphwarNodes::get_node_by_name::<Control>(self.node.clone(), block)?
                .set_visible(visible);
            Some(())
        }

        fn vbox(&self, name: &str) -> Option<Gd<Node>> {
            GraphwarNodes::get_node_by_name::<VBoxContainer>(self.node.clone(), name)
                .map(|vbox| vbox.upcast::<Node>())
        }

        fn texture(&self, kind: ConfigField, name: &str) -> Option<Self::Texture> {
            let loader = self.loader.as_ref()?.borrow();
            match kind {
                ConfigField::Skin => loader.get_skin_texture(name),
                ConfigField::Face => loader.get_face_texture(name),
                ConfigField::Hat => loader.get_hat_texture(name),
            }
        }

        fn new_button(&mut self) -> (Gd<Node>, Self::Button) {
            let button = GraphwarButton::new_alloc();
            (button.clone().upcast::<Node>(), button)
        }

        fn instantiate(&mut self, path: &str) -> Gd<Node> {
            load::<PackedScene>(path)
                .instantiate_as::<Control>()
                .upcast()
        }

        fn configure(
            &mut self,
            button: Self::Button,
            icon: Self::Texture,
            item: &str,
            handler: Box<dyn for<'a> FnMut(Self::Input<'a>)>,
        ) {
            let mut base = button.clone().upcast::<Button>();
            base.set_button_icon(&icon);
            base.set_expand_icon(true);
            base.set_mouse_filter(MouseFilter::PASS);
            base.set_force_pass_scroll_events(true);
            let mut button = button;
            let mut bound = button.bind_mut();
            bound.set_input_text_native(item);
            bound.add_pressed_callback(handler);
        }

        fn insert(&mut self, vbox: &Gd<Node>, entry: Gd<Node>) {
            let mut rows = Rows {
                vbox: vbox.clone(),
                rows: vbox.get_children(),
            };
            GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, entry);
        }
    }
}
