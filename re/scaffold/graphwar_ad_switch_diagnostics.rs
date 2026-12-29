// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。

/// The compiled node's field offset, including any debug RTTI overhead.
#[doc(hidden)]
pub const fn live_owned_field_offset() -> usize {
    std::mem::offset_of!(GraphwarAdSwitch, owned)
}

#[godot_api(secondary)]
impl GraphwarAdSwitch {
    /// 字段当前值（观测点）：绕开 `!` 直接读 `owned`。
    ///
    /// 验收脚本用它区分「`are_ads_enabled` 算错了」和「`owned` 根本没写进去」。
    #[func]
    fn owned_raw(&self) -> bool {
        self.owned
    }

    #[func]
    fn owned_field_offset(&self) -> i64 {
        live_owned_field_offset() as i64
    }

    #[func]
    fn base_control_size(&self) -> i64 {
        std::mem::size_of::<Base<Control>>() as i64
    }

    /// Compare the bound Rust getters with the offline model.
    #[func]
    fn model_matches(&mut self) -> bool {
        let model = crate::_scaffold::graphwar_ad_switch_model::AdSwitch::with_owned(self.owned);
        self.are_ads_enabled() == model.are_ads_enabled()
            && self.get_ad_unit_id() == model.get_ad_unit_id()
    }
}
