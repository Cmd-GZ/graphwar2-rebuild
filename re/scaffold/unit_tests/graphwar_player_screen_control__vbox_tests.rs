    use super::*;
    use crate::_scaffold::re_meta::graphwar_player_screen_control::{
        INSERT_ADD_CHILD_FLAGS, INSERT_ADD_CHILD_SITES,
    };

    /// 名字、容量、类名与 `.rodata`/立即数读出来的一致。
    #[test]
    fn constants_are_the_binary_ones() {
        assert_eq!(SKIN_BACKGROUND_BUTTON, "SkinBackgroundButton");
        assert_eq!(SKIN_BACKGROUND_BUTTON.len(), 20); // 0x4501dc mov w3,#0x14
        assert_eq!(INSERT_ROW_CLASS, "HBoxContainer");
        assert_eq!(INSERT_ROW_CAPACITY, 3); // 0x44fb24 cmp x0,#3
        assert_eq!(INSERT_ADD_CHILD_SITES.len(), 3); // 3 条 bl add_child_full
        assert_eq!(INSERT_ADD_CHILD_FLAGS, (false, 0)); // mov w2,wzr / mov w3,wzr
        for w in INSERT_ADD_CHILD_SITES.windows(2) {
            assert!(w[0] < w[1], "调用点必须按地址升序");
        }
    }

    /// 调用方 `update_buttons_background` 的两个 vbox 名与长度（9 / 8）。
    #[test]
    fn caller_vbox_names_and_lengths() {
        let names = [("FacesVbox", 9usize, 0x19_de28u64), ("HatsVbox", 8, 0x17_90f8)];
        for (n, len, slot) in names {
            assert_eq!(n.len(), len, "{} 的长度必须等于 mov w3 的立即数", n);
            assert!(slot != 0);
        }
    }
