    use super::*;
    use crate::_scaffold::graphwar_ad_switch_model::AdSwitch;

    /// 默认值：首次启动 `owned = true` ⇒ **不显示广告**。
    #[test]
    fn default_owned_means_ads_off() {
        assert!(DEFAULT_OWNED);
        assert_eq!(DEFAULT_OWNED, graphwar_ad_switch::DEFAULT_OWNED);
        assert!(!graphwar_ad_switch::ads_enabled_from_owned(DEFAULT_OWNED));
    }

    /// 这里只检查离线模型和模块函数的接线。
    #[test]
    fn offline_model_uses_the_module_formula() {
        for owned in [true, false] {
            let model = AdSwitch::with_owned(owned);
            assert_eq!(
                model.are_ads_enabled(),
                graphwar_ad_switch::ads_enabled_from_owned(owned)
            );
            assert_eq!(model.owned(), owned);
        }
    }

    /// 开发构建的 Base 可能包含额外的调试信息。
    #[test]
    fn field_offset_and_id_length_match_the_evidence() {
        assert_eq!(
            std::mem::offset_of!(GraphwarAdSwitch, owned),
            std::mem::size_of::<Base<Control>>()
        );
        assert_eq!(graphwar_ad_switch::AD_UNIT_ID.len(), 38);
        assert_eq!(
            graphwar_ad_switch::AD_UNIT_ID.len() as u32,
            crate::_scaffold::re_meta::graphwar_ad_switch::AD_UNIT_ID_LEN
        );
    }
