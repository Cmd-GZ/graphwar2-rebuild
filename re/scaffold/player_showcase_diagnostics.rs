// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::_scaffold::player_showcase_model as psm;
use godot::classes::Sprite2D;

#[godot_api(secondary)]
impl PlayerShowcase {
    /// 玩家名字（档案 `+0x00`）。
    #[func]
    fn player_name(&self) -> GString {
        if let Some(cfg) = &self.live_config {
            return GString::from(cfg.borrow().name.as_str());
        }
        GString::from(self.config.name.as_str())
    }

    /// 皮肤名（档案 `+0x60`）。
    #[func]
    fn skin(&self) -> GString {
        if let Some(cfg) = &self.live_config {
            return GString::from(cfg.borrow().skin.as_str());
        }
        GString::from(self.config.skin.as_str())
    }

    /// 脸名（档案 `+0x78`）。
    #[func]
    fn face(&self) -> GString {
        if let Some(cfg) = &self.live_config {
            return GString::from(cfg.borrow().face.as_str());
        }
        GString::from(self.config.face.as_str())
    }

    /// 帽子名（档案 `+0x90`）。
    #[func]
    fn hat(&self) -> GString {
        if let Some(cfg) = &self.live_config {
            return GString::from(cfg.borrow().hat.as_str());
        }
        GString::from(self.config.hat.as_str())
    }

    /// 变更计数器（档案 `+0xa8`）。
    #[func]
    fn change_counter(&self) -> i64 {
        if let Some(cfg) = &self.live_config {
            return cfg.borrow().change_counter as i64;
        }
        self.config.change_counter as i64
    }

    /// 原版 `ready` 的 6 步（[`ps::READY_PLAN`]），给验收脚本对着看。
    #[func]
    fn ready_steps(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for step in ps::READY_PLAN {
            out.push(&GString::from(ps::ready_step_label(step)));
        }
        out
    }

    /// 原版那个控件的名字（`"PlayerNameLineEdit"`，字面量长 18）。
    #[func]
    fn name_edit_path(&self) -> GString {
        GString::from(ps::NODE_NAME_EDIT)
    }

    /// 只改档案里的名字（不过控件、不算 `on_text_change` 的计数 +1）。
    ///
    /// 验收脚本用它准备初始状态；游戏里没有这条路径（名字只能从 `LineEdit` 来）。
    #[func]
    fn set_player_name(&mut self, text: GString) -> i64 {
        self.config.name = text.to_string();
        self.base_mut().queue_redraw();
        self.config.change_counter as i64
    }

    /// 这一帧 `draw_plan` 会画几层（`0..=3`）。
    #[func]
    fn layer_count(&self) -> i64 {
        let flags = self.available_flags();
        psm::draw_plan(0.0, 0.0, flags).len() as i64
    }

    /// 哪几层有贴图（按 [`psm::DRAW_ORDER`] 的顺序，`0` / `1` 各一项）。
    #[func]
    fn available_layers(&self) -> PackedInt32Array {
        let mut out = PackedInt32Array::new();
        for flag in self.available_flags() {
            out.push(i32::from(flag));
        }
        out
    }

    /// **非原版**：建 3 个 `Sprite2D`（皮肤 / 脸 / 帽子，各挂程序生成贴图、名字 = 配置里的
    /// 外观名）+ 1 个 `Label`（玩家名字）。
    ///
    /// 原版**没有**这些子节点（见文件头的对照表），它们只是"读配置 → 建节点"这条链路的演示。
    /// 幂等：建过就不再建。返回这次创建了几个（恒 `4`）。
    #[func]
    fn build_demo_children(&mut self) -> i64 {
        if self.demo_children > 0 {
            return self.demo_children;
        }
        let mut made = 0i64;
        for kind in psm::DRAW_ORDER {
            let name = appearance_name(&self.config, kind).to_string();
            let Some(texture) = solid_texture(self.texture_size as i32, LAYER_COLORS[layer_index(kind)])
            else {
                continue;
            };
            let mut sprite = Sprite2D::new_alloc();
            // 名字 = **档案里的外观名**（这就是"读配置"最直白的演示）。
            sprite.set_name(&StringName::from(name.as_str()));
            sprite.set_texture(&texture);
            let node = sprite.clone().upcast::<Node>();
            self.base_mut().add_child(&node);
            made += 1;
        }
        let mut label = godot::classes::Label::new_alloc();
        label.set_text(&GString::from(self.config.name.as_str()));
        let node = label.clone().upcast::<Node>();
        self.base_mut().add_child(&node);
        made += 1;
        self.demo_children = made;
        made
    }

    /// `build_demo_children` 建了几个（0 = 没建）。
    #[func]
    fn demo_child_count(&self) -> i64 {
        self.demo_children
    }

    /// 本类读不读段位 / 队色 —— 恒 `false`。
    ///
    /// 有界否定：原版本模块 10 个函数的具名被调者穷举在 [`ps::CALLEES`]，
    /// 没有 `graphwar_color_manager`、没有段位函数（[`ps::touches_color_manager`] 也是 `false`）。
    #[func]
    fn touches_rank(&self) -> bool {
        ps::touches_color_manager()
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// 累计发出过几条 `draw_texture_rect`。
    #[func]
    fn drawn_texture_rect_total(&self) -> i64 {
        self.rect_total
    }

    /// 计数器变了 ⇒ `queue_redraw()` 的次数。
    #[func]
    fn redraw_request_count(&self) -> i64 {
        self.redraw_requests
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// `ready` 第 1 步（找 `GraphwarRootNode`）失败过几次。
    #[func]
    fn root_lookup_failures(&self) -> i64 {
        self.root_lookup_failures
    }
}
