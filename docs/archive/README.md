# archive/ —— 逐轮变更记录：**已删除**（2026-11-30，T156）

这里原有 **140 篇**（`docs/archive/*.md` 128 篇 + `docs/archive/ai/*.md` 12 篇 / 2.8 MB）逐轮记录：
每篇都是"这一轮做了什么、当轮读数是多少"。按用户令整批删除 —— **变更记录属于 `git log` / PR，
仓库只留知识：结论 + 证据指针 + 可复跑命令。**

- **逐份判定与依据**：`fixtures/archive_cleanup_plan.txt`（先提交、后执行；改判须在该表 §C 追加）。
- **旧文件 → 现正文档** 的映射：`docs/MIGRATION.md`（现在只是一份历史台账）。
- **要知道某一轮的过程与当轮读数**：读 `git log`，例如
  `git log --oneline -- docs/archive/155-round-log.md` / `git show <commit>:docs/archive/155-round-log.md`。
  删除动作本身在提交 `305fe5a`，其**父提交**是全部 140 篇的最后一份完整快照。
- **要找结论**：`docs/INDEX.md`（根文档索引）；某条旧结论被推翻时，看对应正文档节末尾的
  「**否证**」行 —— 这是本仓库保留否证型结论的固定位置。
- **独有知识已蒸馏**（删除前搬进正文档，各带地址/数值 + 复跑命令）：`docs/10` §10（颜色模块边界）、
  `docs/16` §2.2 / §3.1 / §11.1、`docs/13` §18.2。
- 三处原本"只留索引、正文在 archive"的节已改写：`docs/06` §24、`docs/16` §42、`docs/02` §34。
- 全仓旧引用（1787 处）已改指正文档等价节；`python3 tools/check_doc_refs.py` = rc 0。
