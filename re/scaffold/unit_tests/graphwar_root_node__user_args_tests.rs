    use super::*;
    use crate::_scaffold::re_meta::graphwar_root_node::CLI_ARG_TABLE;

    fn argv(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    /// 合成 argv[0] 是 `"graphwar"`（8 字节），且**真实 argv[0] 被丢弃**。
    #[test]
    fn first_element_is_the_synthesized_program_name() {
        assert_eq!(USER_ARGS_PROGRAM_NAME, "graphwar");
        assert_eq!(USER_ARGS_PROGRAM_NAME.len(), 8); // str x8,[x0] 写 8 字节
        let got = user_args_from(argv(&["/opt/Graphwar.x86_64", "--", "a"]));
        assert_eq!(got, argv(&["graphwar", "a"]));
    }

    /// 只取 `--` **之后**的参数；`--` 本身不进结果。
    #[test]
    fn only_arguments_after_the_separator_survive() {
        let got = user_args_from(argv(&["exe", "--broadcast_port", "1", "--", "--logger_port", "2"]));
        assert_eq!(got, argv(&["graphwar", "--logger_port", "2"]));
    }

    /// 没有 `--` ⇒ 只剩 `["graphwar"]`（前面的 `--broker-address` 也会被丢弃）。
    #[test]
    fn without_separator_everything_is_dropped() {
        assert_eq!(
            user_args_from(argv(&["exe", "--broker-address", "127.0.0.1:42970"])),
            argv(&["graphwar"])
        );
        assert_eq!(user_args_from(Vec::new()), argv(&["graphwar"]));
    }

    /// 取**第一个** `--`（命中即跳进构造臂，不再扫）。
    #[test]
    fn the_first_separator_wins() {
        let got = user_args_from(argv(&["exe", "--", "a", "--", "b"]));
        assert_eq!(got, argv(&["graphwar", "a", "--", "b"]));
    }

    /// 判据是「长度 == 2 且两字节 == `--`」：不是 `--` 的 2 字节串不命中，
    /// 更长的 `--xxx` 也不命中（`0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
    #[test]
    fn only_the_exact_two_byte_separator_matches() {
        for other in ["--", "-x", "-", "---", "--x", ""] {
            let got = user_args_from(argv(&["exe", other, "tail"]));
            let expected: Vec<String> = if other == "--" {
                argv(&["graphwar", "tail"])
            } else {
                argv(&["graphwar"])
            };
            assert_eq!(got, expected, "case {:?}", other);
        }
    }

    /// 真进程 argv 也必须走同一条规则（本测试跑在 `cargo test` 里，argv 里没有 `--`）。
    #[test]
    fn real_argv_starts_with_the_synthesized_name() {
        let got = GraphwarRootNode::user_args();
        assert_eq!(got.first().map(String::as_str), Some("graphwar"));
        assert!(!got.is_empty());
    }

    /// 参数表：5 条、3 个端口、2 个必填，且每条串的字节数必须等于反汇编里读出的长度。
    #[test]
    fn cli_arg_table_matches_the_binary_lengths() {
        assert_eq!(CLI_ARG_TABLE.len(), 5);
        assert_eq!(CLI_ARG_TABLE.iter().filter(|a| a.is_port).count(), 3);
        assert_eq!(CLI_ARG_TABLE.iter().filter(|a| a.required).count(), 2);
        // 必填的正好是两个端口（Error::raw 的两条消息只点名这两个）
        let required: Vec<&str> = CLI_ARG_TABLE.iter().filter(|a| a.required).map(|a| a.id).collect();
        assert_eq!(required, vec!["broadcast_port", "logger_port"]);
        // 长度（= .rodata 里紧邻槽之间的差，全部由反汇编的 (ptr,len) 实参读出）
        let lens: Vec<(usize, usize, usize, usize)> = CLI_ARG_TABLE
            .iter()
            .map(|a| (a.id.len(), a.value_name.len(), a.help.len(), a.long.len()))
            .collect();
        assert_eq!(
            lens,
            vec![
                (14, 14, 149, 14),
                (14, 14, 43, 14),
                (11, 11, 30, 11),
                (11, 11, 95, 11),
                (20, 20, 152, 20),
            ]
        );
        // value_name 必须就是 id 的大写
        for a in CLI_ARG_TABLE {
            assert_eq!(a.value_name, a.id.to_uppercase());
        }
        assert_eq!(CLI_COMMAND_NAME, "Graphwar II");
        assert_eq!(CLI_COMMAND_NAME.len(), 11);
        assert_eq!(CLI_VERSION, "0.1.0");
        assert_eq!(CLI_VERSION.len(), 5);
    }
