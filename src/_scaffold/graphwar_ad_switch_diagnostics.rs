// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::graphwar_ad_switch::AdSwitch;

#[godot_api(secondary)]
impl GraphwarAdSwitch {
    /// 字段当前值（观测点）：绕开 `!` 直接读 `owned`。
    ///
    /// 验收脚本用它区分「`are_ads_enabled` 算错了」和「`owned` 根本没写进去」。
    #[func]
    fn owned_raw(&self) -> bool {
        self.owned
    }

    /// `owned` 字段的偏移（`+0x18`），让 GDScript 侧也能对一遍文档里的数。
    #[func]
    fn owned_field_offset(&self) -> i64 {
        graphwar_ad_switch::OWNED_FIELD_OFFSET as i64
    }

    /// 纯逻辑模型（`AdSwitch`）与实例字段是否同源。
    ///
    /// 两个 getter 都只经 [`AdSwitch`]：本方法把同一份 `owned` 灌进模型再比一次，
    /// 校验绑定与纯模型的判据一致。
    #[func]
    fn model_matches(&self) -> bool {
        AdSwitch::with_owned(self.owned).are_ads_enabled()
            == graphwar_ad_switch::ads_enabled_from_owned(self.owned)
            && AdSwitch::with_owned(self.owned).owned() == self.owned
    }
}
