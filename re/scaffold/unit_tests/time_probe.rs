    use super::*;

    #[test]
    fn threshold_is_the_binary_constant() {
        // .rodata 0x179fa0：7b 14 ae 47 e1 7a 74 3f
        assert_eq!(
            PRINT_THRESHOLD_SECS.to_le_bytes(),
            [0x7b, 0x14, 0xae, 0x47, 0xe1, 0x7a, 0x74, 0x3f]
        );
    }

    #[test]
    fn should_print_is_strictly_greater_than_threshold() {
        let quiet = TimeProbe::new("q", false);
        assert!(!quiet.should_print(0.004));
        assert!(!quiet.should_print(PRINT_THRESHOLD_SECS), "严格大于，等于不打印");
        assert!(quiet.should_print(0.0051));
        let loud = TimeProbe::new("l", true);
        assert!(loud.should_print(0.0));
    }

    #[test]
    fn report_matches_the_format_template() {
        let p = TimeProbe::new("physics", false);
        assert_eq!(p.format_report(0.25), "physics: dt:0.25");
    }
