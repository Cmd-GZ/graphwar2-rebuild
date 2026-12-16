    use super::*;
    use crate::graphwar_ad_switch::AdSwitch;

    /// 默认值：首次启动 `owned = true` ⇒ **不显示广告**。
    #[test]
    fn default_owned_means_ads_off() {
        assert!(DEFAULT_OWNED);
        assert_eq!(DEFAULT_OWNED, graphwar_ad_switch::DEFAULT_OWNED);
        assert!(!graphwar_ad_switch::ads_enabled_from_owned(DEFAULT_OWNED));
    }

    /// 类里那个 getter 与纯逻辑是同一条式子（拿模型对一遍）。
    #[test]
    fn getter_is_the_module_formula() {
        for owned in [true, false] {
            let model = AdSwitch::with_owned(owned);
            assert_eq!(
                model.are_ads_enabled(),
                graphwar_ad_switch::ads_enabled_from_owned(owned)
            );
            assert_eq!(model.owned(), owned);
        }
    }

    /// 字段偏移与 arm64 逐位证据一致；单元 id 是 38 字节。
    #[test]
    fn field_offset_and_id_length_match_the_evidence() {
        assert_eq!(graphwar_ad_switch::OWNED_FIELD_OFFSET, 0x18);
        assert_eq!(graphwar_ad_switch::AD_UNIT_ID.len(), 38);
        assert_eq!(
            graphwar_ad_switch::AD_UNIT_ID.len() as u32,
            graphwar_ad_switch::AD_UNIT_ID_LEN
        );
    }
