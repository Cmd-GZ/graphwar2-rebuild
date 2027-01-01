# Reverse-Engineering & Verification Workspace (`re/`)

This directory isolates all reverse-engineering evidence, address mapping tables, binary-parity oracles, non-original test harnesses, and technical documentation from the clean recovered source tree (`../src/` and `../client/`).

The normal player build also uses `../compat/` and `../build_support/`. The offline test below archives the committed player source without `re/` and runs the shipped entry with a fresh target. Supply the package and Godot executable locally. Add `--video-codecs` to verify the video build. Passing this check says nothing about the completeness of the original function boundaries or behavior.

```bash
python3 re/tools/clean_player.py --check "$PACKAGE" --godot "$GODOT"
```

---

## Workspace Layout

```text
re/
├── Cargo.toml / src/      Workspace member crate (`gw2-re`) hosting tests & CLI tools
├── scaffold/              Non-original Rust harnesses, C ABI, replay diffing, diagnostics & probes
├── fixtures/              Truth fixtures (`.jsonl`/`.tsv`), coverage ledgers & `addr_pins.tsv`
├── tools/                 Static analysis, Unicorn machine-code oracles & ledger verifiers
├── tests/                 Binary-parity, protocol, UI cutover & replay acceptance tests
├── examples/              CLI attribution and simulation tools (`replay_attrib`, `batch_conv`, etc.)
├── recovered-src/         161 text source files recovered from `Graphwar.pck` (105 `.gd`, 31 `.tscn`, 22 `.tres`, `project.godot`, `Graphwar.gdextension`, `addons/admob/plugin.cfg`)
├── annotations/           Per-module RE comments migrated from `master` (`re/tools/extract_annotations.py --check`)
└── docs/                  Reverse-engineering documentation (`INDEX.md`, `CONFLICTS.md`) & `guide/`
```

### Separation Rules

1. **Pure Source vs. RE Artifacts**: `../src/` contains strictly `lib.rs` and the 82 original flat Rust modules with concise English comments and zero reverse-engineering hex citations or disassembly tables. All address-to-function attributions live in `re/fixtures/` (notably `addr_pins.tsv`, `function_coverage.tsv`, `denom_outside.tsv`, and `global_triage_entries.tsv`).
2. **Address Space Convention**: All Linux ELF addresses in ledgers and tools use **ELF virtual addresses (`vaddr` / RVA)**. Ghidra / REA addresses equal `vaddr + 0x100000`.
3. **Four-Tier Evidence Grading**: Every reverse-engineering claim is graded as `逐位` (bit/byte-exact parity against original binary execution or wire frames), `观测` (direct disassembly, live packet capture, or original rendered frame), `推断` (indirect inference with explicit evidence gap), or `未知` (unknown). Unit test counts (`cargo test`, `selftest`) serve strictly as regression guards, never as recovery metrics.

---

## Current Reconstruction Metrics

All numbers below are reproducible via the verification commands at the bottom of this file (external reference binaries reside in `../.reference/`):

| Dimension | Current Reading | Notes |
|---|---|---|
| **Function attribution** | A `426/527 (80.8%)`, B (excl. `na`) `426/426 (100.0%)`, B′ (excl. strong `na`) `426/433 (98.4%)`, D_A `426/660 (64.5%)` | Strict type match `M1_strict = 424/527 (80.5%)`; deduplicated source sites `M1_1to1 = 310/527 (58.8%)`. See [`docs/00-status.md`](docs/00-status.md#21-函数级进度). |
| **Bucket breakdown** | `F1 = 426` / `F2 = 0` / `F3 = 101` / `F4 = 0`, `na = 101` | Includes 2 historical C-23 registration misattributions preserved for frozen-denominator comparability ([`docs/CONFLICTS.md`](docs/CONFLICTS.md)). |
| **Module coverage** | `82 / 82` original modules (`66 scope=graphwar + 16 scope=other`) | Verified against unstripped Android 2.0.60 `.symtab`; 1-to-1 flat files in `../src/`. |
| **Unattributed entries** | The Linux ledger has 559 implemented entries (426 + 130 + 2 + 1) and 0 candidates for a missing entry. [Linux backtraces](docs/06-verification.md#235-linux-诊断信号与回溯) run on the next frame, so the timing difference remains open. [EffectDrawer::clear_state](docs/06-verification.md#232-特效清理与回放倒带) is counted under `entry:no-loc`. The remaining categories are `na:std-mono = 2,746`, `na:gdext-glue = 1,522`, `na:other = 8,436` and `unknown = 0`. All 248 historical candidates from the [historical audit](fixtures/triage_248_audit.tsv) carry independent evidence: 3 game functions, 228 library or compiler entries, and 17 internal splits (51 via prior `L6-*` + 194 via `L6-audit194-g1..g6`, see [`docs/06-verification.md` §226](docs/06-verification.md#226-194-条启发式候选的六组逐地址实证清底)). Campaign 1 verified 115 via `L6-unknown-b-*` (6 of the original 121 superseded by `L6-v2-task-b`) and 264 via `L6-unknown-c-*` (see [`docs/06-verification.md` §227](docs/06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)). Campaign v2 fixed `global_triage.py` call-target attribution (cache v3), closed C-08 (`202/202`), wired 970 v2 verdicts (936 via `L6-v2-*` retained; 34 superseded by `L6-v3-a3-errata`; 1,557 raw / 1,545 unique off-denominator `.text` FDEs strictly isolated), and flagged 5 `src/*.rs` gaps (incl. `0x3b7dd0` `GraphwarBackend::drop`, see [`docs/06-verification.md` §228](docs/06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)). Campaign v3 recorded 1,666 via `L6-v3-*` (1,632 new entries and 34 corrections) and left 121 unresolved at the time. [The v3 review](docs/06-verification.md#229-campaign-v3-验收加固源码缺口蓝图与剩余未知全量审计) also identified five source gaps and tracked 90 F1 and 1,232 F2 records outside the denominator. [Follow-up checks](docs/06-verification.md#234-teamwork-跨类标记与相邻入口复核) cover 104 via `L6-m6-*`, including two of those unresolved entries. [The later review](docs/06-verification.md#237-未定入口与区域推断的复核) covers 389 via `L6-review-*`, including the remaining 119. [§430](docs/06-verification.md#430-全表复核与历史裁决) recorded 176 sites. The [current review](fixtures/fde_review.tsv) lists 219 via `L6-sites-*`, including 67 entries, 148 instruction interiors and 4 internal block starts. Twelve revised labels leave 1,654 via `L6-v3-*`. The ledger still infers 4,505 entries from code regions and 604 from call relationships. | Android has 133 no-Location source groups with 132 same-type methods, 1 free function, 0 layered anchors and 0 pending review. Only project source paths count. The [input sizing method](docs/06-verification.md#247-项目行号与输入框字号入口) also appears in the Linux ledger. See [status](docs/00-status.md) for the evidence behind each count. |
| **3-axis replay parity** | Content matches in 1,080 batches were `fire` 652, `batch` 652 and `batch_conv` 652. All three matched the [projected event sequence](docs/06-verification.md#732-冻结回放的计算窗口与计分) in `1080/1080` batches and the unfiltered sequence in 1,066. Delayed deaths matched in `368/380`, `368/380` and `348/380` batches respectively. | Across 401 frozen replays, each axis matched the last blocker in `207/294` batches. [All associated explosion coordinates](docs/06-verification.md#736-最后阻挡全部爆炸坐标与挖洞确认) matched in 194 of those 294 batches. |

---

## Verification Commands

Public CI runs a subset in a checkout without `.reference/`. It lists ignored tests by name. Set `GW2_REQUIRE_REPLAY_SNAPSHOT=1` to require the frozen inventory for Cargo tests and the live replay menu check. The live check also accepts `--require-snapshot`. It verifies the snapshot hashes whenever files are present and reports a missing optional menu comparison as skipped. The three replay checks below also verify its contents. To run the additional parity comparison, set `GW2_PARITY_FULL=1`. See [native checks and local evidence](docs/18-build.md).

The metadata preview test belongs to `gw2-re`. It uses `GW2_REPLAYS_DIR`, then `GW2_REPLAY_DIR`, then the frozen snapshot. Clear both overrides to verify the snapshot. The clock test reports embedded sessions and local sessions separately. Without a snapshot, only the embedded sessions run.

Run from the repository root:

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

# 1. Build & test suite
cargo test --offline
cargo test --offline --features gdext-bindings

# With the frozen snapshot, run the separately ignored ending comparison.
unset GW2_REPLAY_DIR GW2_REPLAYS_DIR
GW2_REQUIRE_REPLAY_SNAPSHOT=1 cargo test --offline --locked --test replay_endings_truth -- --ignored --exact recorded_inputs_up_to_each_ending
# On Linux with the original library, enable the optional machine-code checks.
GW2_REQUIRE_REPLAY_SNAPSHOT=1 GW2_ORACLE_PYTHON="$PWD/.reference/venv/bin/python" cargo test --offline --locked --test replay_function_truth --test replay_reader_truth --test game_recorder_truth -- --include-ignored

# 2. Coverage & attribution ledgers
python3 re/tools/acceptance.py --inventory  # Lists unresolved issues. Does not certify the build.
.reference/venv/bin/python re/tools/coverage_matrix.py --check
.reference/venv/bin/python re/tools/boundary_audit.py --check
python3 re/tools/function_coverage.py --check
.reference/venv/bin/python re/tools/global_triage.py --denom-outside --check-ledger
python3 re/tools/impl_audit.py --check
python3 re/tools/shared_entries.py --check
python3 re/tools/check_status.py

# 3. Documentation & guide checks
python3 re/tools/docsec.py check re/docs/06-verification.md
python3 re/tools/docsec.py check re/docs/16-client.md
python3 re/tools/check_doc_refs.py
python3 re/fixtures/guide_debt_recount.py --check

# 4. 3-axis frozen replay guardrails
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json .agent-work/f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json .agent-work/b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch --json .agent-work/c.jsonl
python3 re/tools/bit_exact_attrib.py --json .agent-work/f.jsonl --check-baseline --axis fire --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json .agent-work/b.jsonl --check-baseline --axis batch --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json .agent-work/c.jsonl --check-baseline --axis batch_conv --snapshot "$R"
```

For a committed candidate, run the [merge checks](tools/merge_check.py) in a
clean checkout of that commit. The example covers the latest commit and leaves
the review of the written report to the reviewer.

```bash
.reference/venv/bin/python re/tools/merge_check.py --base HEAD^ --cg HEAD \
  --no-report --run-tests --snapshot "$R"
```

The three drivers write fresh per-batch records and schedules. The checks
compare the input inventory, scores, deaths and event queues. Matching totals
alone cannot identify the driver. Keep skipped tests separate from passes.

### Comparing captured frames

Use Python with Pillow and NumPy for `frame_diff.py`. Run
`python3 -B re/tools/test_frame_diff.py` and `python3 -B re/tools/test_frame_flow.py`
to check the comparator without a display. The pixel tests are skipped during
discovery if the image libraries are missing. Run the first command directly
to require them.

Follow the [paired capture procedure](docs/16-client.md#120-采集清单与整屏判定)
with separate output directories. By default all screens in the flow are
required. Exit 0 means every selected first frame met the pixel thresholds,
1 indicates a measured difference outside them, and 2 indicates missing or
incomparable evidence. Check the actual gameplay state separately.
