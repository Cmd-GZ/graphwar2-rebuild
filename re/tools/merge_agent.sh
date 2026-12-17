#!/usr/bin/env bash
# 安全合并一个 agent 分支（fail-closed）：
# - 必须显式传入集成分支 (--base) 与期望基线 SHA (--base-sha)，禁止写死 master；
# - 合并前拒绝脏索引、脏工作区、已有 MERGE_HEAD、未解冲突、非法基线与 no-op 合并；
# - 绝不自动 `git checkout --ours` 覆盖文档或静默重写生成台账；
# - 任何必需检查脚本缺失或非零退出均立即终止，绝不使用 `|| true` 吞错；
# - 绝不使用 `git add -A` 或 `-c user.name=...`，仅暂存显式审阅过的 `--stage <path>`；
# - 使用 `mktemp` 临时文件并在退出时清理，不使用共享 `/tmp/merge_out.txt`。
#
# 用法：
#   re/tools/merge_agent.sh <branch> \
#     --base <integration-branch> --base-sha <expected-sha> \
#     --stage <reviewed-path> [--stage <reviewed-path> ...] \
#     [--title-match <regex>] [--message-file <file>] [--allow <path> ...]
set -euo pipefail

usage() {
  cat <<'EOF'
用法:
  re/tools/merge_agent.sh <branch> \
    --base <integration-branch> \
    --base-sha <expected-sha> \
    --stage <reviewed-path> [--stage <reviewed-path> ...] \
    [--title-match <regex>] \
    [--message-file <file>] \
    [--allow <path> ...]

必填参数:
  <branch>                待合并的源分支或提交
  --base <branch>         显式指定的当前集成分支（不允许省略或默认 master）
  --base-sha <sha>        期望的当前集成分支 HEAD 提交哈希
  --stage <path>          显式审阅通过的待暂存路径（可重复；禁止批量暂存）

可选参数:
  --title-match <regex>   调用 re/tools/doc06_insert.py 按内容插入新节
  --message-file <file>   提交说明文件路径（使用全局 git 作者配置）
  --allow <path>          透传给 re/tools/merge_check.py 的放行路径（可重复）
  -h, --help              显示此帮助并退出
EOF
}

if [ $# -eq 0 ]; then
  usage >&2
  exit 2
fi

case "$1" in
  -h|--help)
    usage
    exit 0
    ;;
  -*)
    echo "✗ 首参必须为待合并分支名，不能是选项：$1" >&2
    usage >&2
    exit 2
    ;;
esac

BRANCH="$1"
shift

BASE_BRANCH=""
BASE_SHA=""
TITLE_MATCH=""
MSG_FILE=""
ALLOWS=()
STAGE_PATHS=()

require_opt_arg() {
  local opt="$1"
  local remaining="$2"
  if [ "$remaining" -lt 2 ]; then
    echo "✗ 参数 $opt 缺少取值" >&2
    exit 2
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --base)
      require_opt_arg "$1" "$#"
      BASE_BRANCH="$2"
      shift 2
      ;;
    --base-sha)
      require_opt_arg "$1" "$#"
      BASE_SHA="$2"
      shift 2
      ;;
    --stage)
      require_opt_arg "$1" "$#"
      STAGE_PATHS+=("$2")
      shift 2
      ;;
    --title-match)
      require_opt_arg "$1" "$#"
      TITLE_MATCH="$2"
      shift 2
      ;;
    --message-file)
      require_opt_arg "$1" "$#"
      MSG_FILE="$2"
      shift 2
      ;;
    --allow)
      require_opt_arg "$1" "$#"
      ALLOWS+=("--allow" "$2")
      shift 2
      ;;
    *)
      echo "✗ 未知参数：$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -z "$BASE_BRANCH" ]; then
  echo "✗ 必须显式提供 --base <integration-branch>（禁止默认 master）" >&2
  exit 2
fi
if [ -z "$BASE_SHA" ]; then
  echo "✗ 必须显式提供 --base-sha <expected-sha>" >&2
  exit 2
fi
if [ "${#STAGE_PATHS[@]}" -eq 0 ]; then
  echo "✗ 必须至少提供一个显式审阅路径 --stage <path>（禁止批量暂存）" >&2
  exit 2
fi

for p in "${STAGE_PATHS[@]}"; do
  case "$p" in
    ""|-*|.|./|/*|*[*?[]*|..|../*|*/..|*/../*)
      echo "✗ 非法 --stage 路径（仅接受明确的仓库相对路径，禁止通配符或批量参数）：'$p'" >&2
      exit 2
      ;;
  esac
done

if [ -n "$MSG_FILE" ]; then
  if [[ "$MSG_FILE" != /* ]]; then
    MSG_FILE="$PWD/$MSG_FILE"
  fi
  if [ ! -f "$MSG_FILE" ] || [ ! -s "$MSG_FILE" ]; then
    echo "✗ 提交说明文件不存在或为空：$MSG_FILE" >&2
    exit 2
  fi
fi

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

MERGE_OUT="$(mktemp "${TMPDIR:-/tmp}/merge_agent.XXXXXX")"
cleanup() {
  rm -f "${MERGE_OUT:-}"
}
trap cleanup EXIT

require_file() {
  local path="$1"
  if [ ! -f "$path" ]; then
    echo "✗ 缺少必需检查脚本或目标文件：$path" >&2
    exit 20
  fi
}

echo "== 0/5 基线与工作区预检 =="
if git rev-parse --verify --quiet MERGE_HEAD >/dev/null 2>&1; then
  echo "✗ 存在未完成的合并（MERGE_HEAD 已存在），拒绝继续" >&2
  exit 10
fi

PRE_UNMERGED="$(git diff --name-only --diff-filter=U)"
if [ -n "$PRE_UNMERGED" ]; then
  echo "✗ 当前存在未解冲突，拒绝继续：" >&2
  printf '%s\n' "$PRE_UNMERGED" >&2
  exit 10
fi

if ! git diff --cached --quiet; then
  echo "✗ 暂存区（index）非空，请先清理后再执行合并" >&2
  exit 10
fi

if ! git diff --quiet; then
  echo "✗ 工作区存在未暂存修改，请先清理后再执行合并" >&2
  exit 10
fi

if ! CURRENT_BRANCH="$(git symbolic-ref --quiet --short HEAD)"; then
  echo "✗ 当前处于分离头指针（detached HEAD），无法核对集成分支 '$BASE_BRANCH'" >&2
  exit 11
fi
if [ "$CURRENT_BRANCH" != "$BASE_BRANCH" ]; then
  echo "✗ 当前分支为 '$CURRENT_BRANCH'，与显式指定的集成分支 '$BASE_BRANCH' 不一致" >&2
  exit 11
fi

if ! HEAD_SHA="$(git rev-parse --verify --quiet HEAD)"; then
  echo "✗ 无法解析当前 HEAD 提交" >&2
  exit 11
fi
if ! EXPECTED_BASE_SHA="$(git rev-parse --verify --quiet "${BASE_SHA}^{commit}")"; then
  echo "✗ 非法基线提交 --base-sha '$BASE_SHA'" >&2
  exit 11
fi
if [ "$HEAD_SHA" != "$EXPECTED_BASE_SHA" ]; then
  echo "✗ 当前 HEAD ($HEAD_SHA) 与期望基线 ($EXPECTED_BASE_SHA) 不一致" >&2
  exit 11
fi

if ! TARGET_SHA="$(git rev-parse --verify --quiet "${BRANCH}^{commit}")"; then
  echo "✗ 待合并分支/提交不可解析：'$BRANCH'" >&2
  exit 11
fi

anc_rc=0
if git merge-base --is-ancestor "$TARGET_SHA" "$HEAD_SHA"; then
  anc_rc=0
else
  anc_rc=$?
fi
if [ "$anc_rc" -eq 0 ]; then
  echo "✗ 无效合并：'$BRANCH' ($TARGET_SHA) 已经是 '$BASE_BRANCH' ($HEAD_SHA) 的祖先（no-op merge）" >&2
  exit 12
elif [ "$anc_rc" -ne 1 ]; then
  echo "✗ git merge-base --is-ancestor 检查失败（exit $anc_rc）" >&2
  exit "$anc_rc"
fi

# 合并前先确认所有必需检查脚本均存在（缺失则绝不触发 git merge）
require_file "re/tools/merge_check.py"
require_file "re/tools/coverage_matrix.py"
require_file "re/tools/function_coverage.py"
require_file "re/tools/docsec.py"
require_file "re/tools/check_doc_refs.py"
require_file "re/docs/06-verification.md"
require_file "re/docs/16-client.md"
if [ -n "$TITLE_MATCH" ]; then
  require_file "re/tools/doc06_insert.py"
fi

echo "== 1/5 re/tools/merge_check.py =="
if [ "${#ALLOWS[@]}" -gt 0 ]; then
  python3 re/tools/merge_check.py --branch "$BRANCH" --base "$BASE_BRANCH" --no-report "${ALLOWS[@]}"
else
  python3 re/tools/merge_check.py --branch "$BRANCH" --base "$BASE_BRANCH" --no-report
fi

echo "== 2/5 git merge --no-commit --no-ff =="
merge_rc=0
if git merge --no-commit --no-ff "$BRANCH" >"$MERGE_OUT" 2>&1; then
  merge_rc=0
else
  merge_rc=$?
fi
cat "$MERGE_OUT"

UNMERGED="$(git diff --name-only --diff-filter=U)"
if [ -n "$UNMERGED" ]; then
  echo "✗ 合并存在未解冲突（拒绝自动覆盖文档或继续提交）：" >&2
  printf '%s\n' "$UNMERGED" >&2
  exit 3
fi
if [ "$merge_rc" -ne 0 ]; then
  echo "✗ git merge 失败（exit $merge_rc），且无未解冲突文件（U）" >&2
  exit 4
fi
if ! git rev-parse --verify --quiet MERGE_HEAD >/dev/null 2>&1; then
  echo "✗ 无效合并：git merge 后未生成 MERGE_HEAD（no-op merge）" >&2
  exit 12
fi

echo "== 3/5 可选 docs/06 插节（不自动覆盖文档） =="
if [ -n "$TITLE_MATCH" ]; then
  require_file "re/tools/doc06_insert.py"
  python3 re/tools/doc06_insert.py --from-ref "$BRANCH" --title-match "$TITLE_MATCH"
else
  echo "（未给 --title-match，跳过插节）"
fi

echo "== 4/5 校验门槛 =="
require_file "re/tools/coverage_matrix.py"
require_file "re/tools/function_coverage.py"
require_file "re/tools/docsec.py"
require_file "re/tools/check_doc_refs.py"
require_file "re/docs/06-verification.md"
require_file "re/docs/16-client.md"

COV_PYTHON="python3"
if [ -x "$REPO_ROOT/.reference/venv/bin/python" ]; then
  COV_PYTHON="$REPO_ROOT/.reference/venv/bin/python"
fi
COVERAGE_MATRIX_UPSTREAM="${COVERAGE_MATRIX_UPSTREAM:-$REPO_ROOT/.reference/upstream}" \
  "$COV_PYTHON" re/tools/coverage_matrix.py --check
python3 re/tools/function_coverage.py --check
python3 re/tools/docsec.py check re/docs/06-verification.md
python3 re/tools/docsec.py check re/docs/16-client.md
python3 re/tools/check_doc_refs.py

echo "== 5/5 显式审阅路径暂存与提交 =="
is_reviewed_path() {
  local needle="$1"
  local item
  for item in "${STAGE_PATHS[@]}"; do
    if [ "$item" = "$needle" ]; then
      return 0
    fi
  done
  return 1
}

UNSTAGED_PATHS="$(git diff --name-only)"
if [ -n "$UNSTAGED_PATHS" ]; then
  while IFS= read -r p; do
    [ -z "$p" ] && continue
    if ! is_reviewed_path "$p"; then
      echo "✗ 发现未列入 --stage 的未暂存修改：$p（拒绝批量暂存）" >&2
      exit 5
    fi
  done <<< "$UNSTAGED_PATHS"
fi

PRE_STAGED_PATHS="$(git diff --cached --name-only)"
if [ -n "$PRE_STAGED_PATHS" ]; then
  while IFS= read -r p; do
    [ -z "$p" ] && continue
    if ! is_reviewed_path "$p"; then
      echo "✗ 发现未列入 --stage 的合并变更：$p（请审阅后显式传入 --stage）" >&2
      exit 5
    fi
  done <<< "$PRE_STAGED_PATHS"
fi

git add -- "${STAGE_PATHS[@]}"

STAGED_AFTER="$(git diff --cached --name-only)"
if [ -z "$STAGED_AFTER" ]; then
  echo "✗ 暂存区无有效合并变更（no-op merge），拒绝提交" >&2
  exit 12
fi

POST_UNMERGED="$(git diff --name-only --diff-filter=U)"
if [ -n "$POST_UNMERGED" ]; then
  echo "✗ 提交前仍存在未解冲突：" >&2
  printf '%s\n' "$POST_UNMERGED" >&2
  exit 3
fi

if [ -n "$MSG_FILE" ]; then
  git commit -q -F "$MSG_FILE"
else
  git commit -q -m "merge: $BRANCH"
fi

git log --oneline -1
