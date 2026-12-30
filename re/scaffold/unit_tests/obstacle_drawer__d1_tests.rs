    use super::*;
    use crate::_scaffold::obstacle_drawer_model::{
        BYTES_PER_PIXEL, IMAGE_BYTES, IMAGE_FORMAT_LA8, fill_pixels,
    };
    use crate::graphwar_obstacle_manager::CELL_EMPTY as EMPTY;
    use crate::_scaffold::re_meta::obstacle_drawer as od;

    /// 掩膜字节 → 像素：障碍不透明、空全透明（`0x422cd0` 的 `mvn`）。
    #[test]
    fn mask_byte_maps_to_luma_and_alpha() {
        assert_eq!(alpha_of(0x00), 255, "障碍：不透明");
        assert_eq!(alpha_of(EMPTY), 0, "空：全透明");
        assert_eq!(OBSTACLE_LUMA, 0);

        let mut out = Vec::new();
        fill_pixels(&[0x00, EMPTY, 0x80], &mut out);
        assert_eq!(out, vec![0, 255, 0, 0, 0, 127], "每个掩膜字节 = (L=0, A=!m)");
        assert_eq!(out.len(), 3 * BYTES_PER_PIXEL);
        assert_eq!(out[2], 0, "empty pixel luminance");
    }

    /// 整张图的字节数 = 1000×600×2（原版 `create_from_data` 的实参，逐位）。
    #[test]
    fn image_bytes_match_the_1000x600_la8_immediates() {
        assert_eq!(CANVAS_W, 1000, "0x3e8");
        assert_eq!(CANVAS_H, 600, "0x258");
        assert_eq!(IMAGE_FORMAT_LA8, 1, "Format::LA8 = 1");
        assert_eq!(i64::from(IMAGE_FORMAT.ord()), IMAGE_FORMAT_LA8);
        assert_eq!(IMAGE_BYTES, 1_200_000);

        let mask = crate::_scaffold::plane::empty_mask();
        assert_eq!(mask.len(), CANVAS_W as usize * CANVAS_H as usize);
        assert!(mask.iter().all(|&b| b == EMPTY), "空掩膜全是 0xFF");

        let mut out = Vec::new();
        fill_pixels(&mask, &mut out);
        assert_eq!(out.len(), IMAGE_BYTES, "空掩膜也产出整张图（全透明）");
        assert!(out.chunks(2).all(|px| px == [0, 0]), "全透明像素");
    }

    /// Sprite2D 的摆法：`position = size*0.5`、`scale = (±size.x/1000, -size.x/1000)`。
    #[test]
    fn sprite_transform_matches_the_immediates() {
        let split = sprite_transform((712.25, 427.75), 333.5, true);
        assert_eq!(split, ((356.125, 213.875), (-0.3335, -0.3335)));
        let ((px, py), (sx, sy)) = sprite_transform((500.0, 300.0), 500.0, false);
        assert_eq!((px, py), (250.0, 150.0), "0x42261c / 0x42262c 的 ×0.5");
        assert_eq!((sx, sy), (0.5, -0.5), "k = 500/1000、y 永远取负");

        let ((px2, py2), (sx2, sy2)) = sprite_transform((1000.0, 600.0), 1000.0, true);
        assert_eq!((px2, py2), (500.0, 300.0));
        assert_eq!((sx2, sy2), (-1.0, -1.0), "flip_x ⇒ scale.x 取负（0x422678 的 fcsel）");
    }

    #[test]
    fn image_creation_sites_are_the_two_alternatives_in_update() {
        assert_eq!(od::IMAGE_CREATION_SITES, [0x3ee845, 0x3ee3ca]);
        // 纯逻辑里 `update` 的 x86 地址就是它唯一的方法符号（`0x3ee190`）。
        assert_eq!(od::func("update").map(|f| f.x86), Some(0x003e_e190));
    }
