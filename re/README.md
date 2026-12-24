# Reverse-Engineering & Verification Workspace (`re/`)

This directory isolates all reverse-engineering evidence, address mapping tables, binary-parity oracles, non-original test harnesses, and technical documentation from the clean recovered source tree (`../src/` and `../client/`).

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
| **Function attribution** | A `426/527 (80.8%)`, B (excl. `na`) `426/426 (100.0%)`, B′ (excl. strong `na`) `426/433 (98.4%)`, D_A `426/659 (64.6%)` | Strict type match `M1_strict = 424/527 (80.5%)`; deduplicated source sites `M1_1to1 = 311/527 (59.0%)`. See [`docs/00-status.md`](docs/00-status.md#21-函数级进度). |
| **Bucket breakdown** | `F1 = 426` / `F2 = 0` / `F3 = 101` / `F4 = 0`, `na = 101` | Includes 2 historical C-23 registration misattributions preserved for frozen-denominator comparability ([`docs/CONFLICTS.md`](docs/CONFLICTS.md)). |
| **Module coverage** | `82 / 82` original modules (`66 scope=graphwar + 16 scope=other`) | Verified against unstripped Android 2.0.60 `.symtab`; 1-to-1 flat files in `../src/`. |
| **Unattributed entries** | The Linux ledger has 558 implemented entries (426 + 127 + 2 + 3) and 0 candidates (`na:std-mono = 1,879`, `na:gdext-glue = 1,480`, `na:other = 6,838`, `unknown = 2,508`). All 248 historical candidates from the [historical audit](fixtures/triage_248_audit.tsv) now carry independent evidence: 3 game functions, 228 library or compiler entries, and 17 internal splits (51 via prior `L6-*` + 194 via `L6-audit194-g1..g6`, 194 `观测` in single-cell TSV grade with G1's 25 rows scoping `逐位[Linux stub+Unicorn TypeId+vtable]` in `evidence_detail` and 25/25 per-item Android/Windows bindings; 7-bucket reconciliation `194 = 159 unique + 18 closed-ICF + 17 G3 fragments`, 0 unresolved after closing G4's 8 ICF/subscribers rows and correcting `#209`/`#216`/`#061`/`#034`; see [`docs/06-verification.md` §226](docs/06-verification.md#226-194-条启发式候选的六组逐地址实证清底)). An additional 385 formerly `unknown` starts are now individually verified: 121 via `L6-unknown-b-*` (`39 core + 66 std + 16 weak`, including 3 thread closures `closure:recovered` already present in `src/`, 0 missed independent game methods, clearing all 27 `str-weak-game` rows) and 264 via `L6-unknown-c-*` (`167 mid + 97 edge`, 251 `dup:ghidra-split` + 13 standalone asm/runtime entries, plus read-only C5 `1,545 / 183` pre-audit; see [`docs/06-verification.md` §227](docs/06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)). | Android has 132 no-Location source groups with 131 same-type methods, 1 free function, 0 layered anchors and 0 pending review. These groups can overlap the Linux entries. See [status](docs/00-status.md) for the evidence behind each count. |
| **3-axis replay parity** | Content match `fire` 652 / `batch` 652 / `batch_conv` 652 (each out of 1080 batches); kind sequence `1080/1080` across all three; delayed deaths `fire` `368/380`, `batch` `368/380`, `batch_conv` `348/380`; crater coordinates `207/294` across all three. | Evaluated on the frozen 401-replay corpus (`../.reference/replays/gw2-replays-snapshot/replays`). |

---

## Verification Commands

Run from the repository root:

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target

# 1. Build & test suite
cargo test --offline
cargo test --offline --features gdext-bindings

# 2. Coverage & attribution ledgers
.reference/venv/bin/python re/tools/coverage_matrix.py --check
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
```
