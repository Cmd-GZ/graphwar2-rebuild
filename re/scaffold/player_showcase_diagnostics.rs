// 开发版 Godot 自测接口。通过 include! 与节点共用模块，诊断状态存于侧挂表不占节点布局。
use crate::_scaffold::player_showcase_model as psm;
use crate::_scaffold::re_meta::player_showcase::{self as ps_meta, TextureKind};
use crate::graphwar_player_config::GraphwarPlayerConfig;
use godot::classes::{image::Format, Image, ImageTexture, Sprite2D, Texture2D};
use std::cell::RefCell;
use std::collections::HashMap;

/// Default edge length in pixels for fallback solid-color textures in standalone tests.
pub const DEFAULT_TEXTURE_SIZE: i32 = 8;

/// Fallback RGBA colors for standalone tests without a live `GraphwarRootNode`,
/// ordered back-to-front (skin, face, hat).
const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
    (0.93, 0.76, 0.62, 1.0), // Skin
    (1.00, 1.00, 1.00, 1.0), // Face
    (0.20, 0.32, 0.62, 1.0), // Hat
];

/// Builds an `edge x edge` solid-color `ImageTexture` for standalone fallback rendering.
fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>> {
    let edge = edge.max(1);
    let bytes_per_pixel = 4usize;
    let pixel_count = (edge as usize) * (edge as usize);

    let channel = |v: f32| -> u8 { (v.clamp(0.0, 1.0) * 255.0 + 0.5) as u8 };
    let pixel = [
        channel(rgba.0),
        channel(rgba.1),
        channel(rgba.2),
        channel(rgba.3),
    ];

    let mut data = PackedByteArray::new();
    data.resize(pixel_count * bytes_per_pixel);
    for i in 0..pixel_count {
        for (k, &b) in pixel.iter().enumerate() {
            data[i * bytes_per_pixel + k] = b;
        }
    }

    let image = Image::create_from_data(edge, edge, false, Format::RGBA8, &data)?;
    let texture = ImageTexture::create_from_image(&image)?;
    Some(texture.upcast::<Texture2D>())
}

/// Maps a [`TextureKind`] to its back-to-front layer index.
fn layer_index(kind: TextureKind) -> usize {
    match kind {
        TextureKind::Skin => 0,
        TextureKind::Face => 1,
        TextureKind::Hat => 2,
    }
}

/// Returns the configured appearance identifier for `kind`.
fn appearance_name(config: &GraphwarPlayerConfig, kind: TextureKind) -> &str {
    match kind {
        TextureKind::Skin => &config.skin,
        TextureKind::Face => &config.face,
        TextureKind::Hat => &config.hat,
    }
}

struct ShowcaseDiagnostics {
    texture_size: i64,
    config: GraphwarPlayerConfig,
    edit_created: bool,
    draw_calls: i64,
    rect_total: i64,
    process_calls: i64,
    ready_calls: i64,
    redraw_requests: i64,
    root_lookup_failures: i64,
    demo_children: i64,
}

impl Default for ShowcaseDiagnostics {
    fn default() -> Self {
        let config = GraphwarPlayerConfig {
            name: String::new(),
            skin: ps_meta::DEFAULT_SKIN.to_string(),
            face: ps_meta::DEFAULT_FACE.to_string(),
            hat: ps_meta::DEFAULT_HAT.to_string(),
            change_counter: 0,
            ..GraphwarPlayerConfig::default()
        };
        Self {
            texture_size: DEFAULT_TEXTURE_SIZE as i64,
            config,
            edit_created: false,
            draw_calls: 0,
            rect_total: 0,
            process_calls: 0,
            ready_calls: 0,
            redraw_requests: 0,
            root_lookup_failures: 0,
            demo_children: 0,
        }
    }
}

thread_local! {
    static SHOWCASE_DIAGNOSTICS: RefCell<HashMap<usize, ShowcaseDiagnostics>> =
        RefCell::new(HashMap::new());
}

fn reset_showcase_diagnostics(key: usize) {
    let _ = SHOWCASE_DIAGNOSTICS.try_with(|map| {
        if let Ok(mut guard) = map.try_borrow_mut() {
            guard.remove(&key);
        }
    });
}

impl Drop for PlayerShowcase {
    fn drop(&mut self) {
        reset_showcase_diagnostics(self.base.obj_sys() as usize);
    }
}

impl PlayerShowcase {
    fn diag_key(&self) -> usize {
        self.base.obj_sys() as usize
    }

    fn with_diag<R>(&self, f: impl FnOnce(&ShowcaseDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SHOWCASE_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn with_diag_mut<R>(&self, f: impl FnOnce(&mut ShowcaseDiagnostics) -> R) -> R {
        let key = self.diag_key();
        SHOWCASE_DIAGNOSTICS.with(|map| {
            let mut guard = map.borrow_mut();
            let entry = guard.entry(key).or_default();
            f(entry)
        })
    }

    fn diag_inc_ready(&self) {
        self.with_diag_mut(|d| d.ready_calls += 1);
    }

    fn diag_inc_process(&self) {
        self.with_diag_mut(|d| d.process_calls += 1);
    }

    fn diag_inc_draw(&self) {
        self.with_diag_mut(|d| d.draw_calls += 1);
    }

    fn diag_inc_redraw_requests(&self) {
        self.with_diag_mut(|d| d.redraw_requests += 1);
    }

    fn diag_add_rect_total(&self, drawn: i64) {
        self.with_diag_mut(|d| d.rect_total += drawn);
    }

    fn diag_change_counter(&self) -> u32 {
        self.with_diag(|d| d.config.change_counter)
    }

    fn diag_on_text_change(&self, text: String) {
        self.with_diag_mut(|d| {
            d.config.name = text;
            d.config.change_counter = d.config.change_counter.wrapping_add(1);
        });
    }

    fn diag_on_get(&self, property: StringName) -> Option<Variant> {
        if property == StringName::from("texture_size") {
            Some(self.with_diag(|d| d.texture_size).to_variant())
        } else {
            None
        }
    }

    fn diag_on_set(&mut self, property: StringName, value: Variant) -> bool {
        if property == StringName::from("texture_size") {
            if let Ok(size) = value.try_to::<i64>() {
                self.with_diag_mut(|d| d.texture_size = size);
                return true;
            }
        }
        false
    }

    fn ensure_name_edit(&mut self) {
        let (already_created, name) = self.with_diag(|d| (d.edit_created, d.config.name.clone()));
        if already_created {
            return;
        }
        let mut edit = LineEdit::new_alloc();
        edit.set_name(&StringName::from(ps::NODE_NAME_EDIT));
        edit.set_text(&GString::from(name.as_str()));
        let node = edit.clone().upcast::<Node>();
        self.base_mut().add_child(&node);
        self.with_diag_mut(|d| d.edit_created = true);
    }

    fn lookup_name_edit(&self) -> Option<Gd<LineEdit>> {
        let node = self
            .base()
            .get_node_or_null(&NodePath::from(ps::NODE_NAME_EDIT))?;
        node.try_cast::<LineEdit>().ok()
    }

    fn ready_standalone_fallback(&mut self) {
        self.ensure_name_edit();
        let name = self.with_diag_mut(|d| {
            d.root_lookup_failures += 1;
            d.config.name.clone()
        });

        let first = self.lookup_name_edit();
        if let Some(mut edit) = first {
            edit.set_text(&GString::from(name.as_str()));
        }

        let second = self.lookup_name_edit();
        if let Some(mut edit) = second {
            let (signal, handler) = ps::TEXT_CHANGED_LINK;
            let myself = self.to_gd();
            let callable = myself.callable(handler);
            if !edit.is_connected(signal, &callable) {
                let err = edit.connect(signal, &callable);
                if err != godot::global::Error::OK {
                    godot_warn!("PlayerShowcase::ready failed to connect {signal}: {err:?}");
                }
            }
        }
    }

    fn available_flags(&self) -> [bool; 3] {
        self.with_diag(|d| {
            [
                !appearance_name(&d.config, TextureKind::Skin).is_empty(),
                !appearance_name(&d.config, TextureKind::Face).is_empty(),
                !appearance_name(&d.config, TextureKind::Hat).is_empty(),
            ]
        })
    }

    fn process_standalone_fallback(&mut self) {
        let counter = self.diag_change_counter();
        if self.last_counter != counter {
            self.diag_inc_redraw_requests();
            self.base_mut().queue_redraw();
            self.last_counter = counter;
        }
    }

    fn draw_standalone_fallback(&mut self) {
        let rect = Rect2::new(Vector2::ZERO, self.base().get_size());
        for kind in [TextureKind::Skin, TextureKind::Face, TextureKind::Hat] {
            if let Some(texture) = self.texture_for(kind) {
                self.base_mut().draw_texture_rect(&texture, rect, false);
                self.diag_add_rect_total(1);
            }
        }
    }

    fn texture_for(&self, kind: TextureKind) -> Option<Gd<Texture2D>> {
        let (empty, size) = self.with_diag(|d| {
            (appearance_name(&d.config, kind).is_empty(), d.texture_size)
        });
        if empty {
            return None;
        }
        solid_texture(size as i32, LAYER_COLORS[layer_index(kind)])
    }
}

#[godot_api(secondary)]
impl PlayerShowcase {
    /// 玩家名字（档案 `+0x00`）。
    #[func]
    fn player_name(&self) -> GString {
        if let Some(root) = self.live_root() {
            return GString::from(root.bind().player_config().borrow().name.as_str());
        }
        self.with_diag(|d| GString::from(d.config.name.as_str()))
    }

    /// 皮肤名（档案 `+0x60`）。
    #[func]
    fn skin(&self) -> GString {
        if let Some(root) = self.live_root() {
            return GString::from(root.bind().player_config().borrow().skin.as_str());
        }
        self.with_diag(|d| GString::from(d.config.skin.as_str()))
    }

    /// 脸名（档案 `+0x78`）。
    #[func]
    fn face(&self) -> GString {
        if let Some(root) = self.live_root() {
            return GString::from(root.bind().player_config().borrow().face.as_str());
        }
        self.with_diag(|d| GString::from(d.config.face.as_str()))
    }

    /// 帽子名（档案 `+0x90`）。
    #[func]
    fn hat(&self) -> GString {
        if let Some(root) = self.live_root() {
            return GString::from(root.bind().player_config().borrow().hat.as_str());
        }
        self.with_diag(|d| GString::from(d.config.hat.as_str()))
    }

    /// 变更计数器（档案 `+0xa8`）。
    #[func]
    fn change_counter(&self) -> i64 {
        if let Some(root) = self.live_root() {
            return root.bind().player_config().borrow().change_counter as i64;
        }
        self.with_diag(|d| d.config.change_counter as i64)
    }

    /// 原版 `ready` 的 6 步（[`ps_meta::READY_PLAN`]），给验收脚本对着看。
    #[func]
    fn ready_steps(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for step in ps_meta::READY_PLAN {
            out.push(&GString::from(ps_meta::ready_step_label(step)));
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
        let counter = self.with_diag_mut(|d| {
            d.config.name = text.to_string();
            d.config.change_counter as i64
        });
        self.base_mut().queue_redraw();
        counter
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
        let (existing, tex_size, names, player_name) = self.with_diag(|d| {
            (
                d.demo_children,
                d.texture_size,
                [
                    appearance_name(&d.config, TextureKind::Skin).to_string(),
                    appearance_name(&d.config, TextureKind::Face).to_string(),
                    appearance_name(&d.config, TextureKind::Hat).to_string(),
                ],
                d.config.name.clone(),
            )
        });
        if existing > 0 {
            return existing;
        }
        let mut made = 0i64;
        for (kind, name) in psm::DRAW_ORDER.into_iter().zip(names) {
            let Some(texture) = solid_texture(tex_size as i32, LAYER_COLORS[layer_index(kind)])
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
        label.set_text(&GString::from(player_name.as_str()));
        let node = label.clone().upcast::<Node>();
        self.base_mut().add_child(&node);
        made += 1;
        self.with_diag_mut(|d| d.demo_children = made);
        made
    }

    /// `build_demo_children` 建了几个（0 = 没建）。
    #[func]
    fn demo_child_count(&self) -> i64 {
        self.with_diag(|d| d.demo_children)
    }

    /// 本类读不读段位 / 队色 —— 恒 `false`。
    ///
    /// 有界否定：原版本模块 10 个函数的具名被调者穷举在 [`ps_meta::CALLEES`]，
    /// 没有 `graphwar_color_manager`、没有段位函数（[`ps_meta::touches_color_manager`] 也是 `false`）。
    #[func]
    fn touches_rank(&self) -> bool {
        ps_meta::touches_color_manager()
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.with_diag(|d| d.draw_calls)
    }

    /// 累计发出过几条 `draw_texture_rect`。
    #[func]
    fn drawn_texture_rect_total(&self) -> i64 {
        self.with_diag(|d| d.rect_total)
    }

    /// 计数器变了 ⇒ `queue_redraw()` 的次数。
    #[func]
    fn redraw_request_count(&self) -> i64 {
        self.with_diag(|d| d.redraw_requests)
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.with_diag(|d| d.process_calls)
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.with_diag(|d| d.ready_calls)
    }

    /// `ready` 第 1 步（找 `GraphwarRootNode`）失败过几次。
    #[func]
    fn root_lookup_failures(&self) -> i64 {
        self.with_diag(|d| d.root_lookup_failures)
    }
}
