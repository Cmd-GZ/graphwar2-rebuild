#!/usr/bin/env bash
# 安全合并一个 agent 分支（fail-closed）：
# - 必须显式传入集成分支 (--base) 与完整 40 位十六进制期望基线 SHA (--base-sha)，禁止写死 master 或可变引用；
# - 在检查与合并前固定基线 SHA 与待合入提交 SHA，防止分支引用在检查与合入之间漂移；
# - 合并前拒绝脏索引、脏工作区、已有 MERGE_HEAD、未解冲突、非法基线与 no-op 合并；
# - 绝不自动 `git checkout --ours` 覆盖文档或静默重写生成台账；
# - 任何必需检查脚本缺失或非零退出均立即终止，绝不使用 `|| true` 吞错；
# - 绝不使用 `git add -A` 或 `-c user.name=...`，`--stage` 仅接受显式字面相对文件路径（拒绝目录、目录符号链接、穿越符号链接子路径、通配符与 pathspec 魔法；显式仓库相对文件符号链接按 120000 链接对象本身暂存，不沿链接递归）；
# - 全程使用 `core.quotePath=false` + NUL 分隔（`-z`）+ `--no-renames` 核对变更，保留已暂存删除/改名，并在提交前复核最终索引；
# - 使用 `mktemp` 临时文件并在退出时清理，不使用共享 `/tmp/merge_out.txt`。
#
# 用法：
#   re/tools/merge_agent.sh <branch> \
#     --base <integration-branch> --base-sha <expected-40-hex-sha> \
#     --stage <reviewed-file> [--stage <reviewed-file> ...] \
#     [--title-match <regex>] [--message-file <file>] [--allow <path> ...]
set -euo pipefail

usage() {
  cat <<'EOF'
用法:
  re/tools/merge_agent.sh <branch> \
    --base <integration-branch> \
    --base-sha <expected-40-hex-sha> \
    --stage <reviewed-file> [--stage <reviewed-file> ...] \
    [--title-match <regex>] \
    [--message-file <file>] \
    [--allow <path> ...]

必填参数:
  <branch>                待合并的源分支或提交
  --base <branch>         显式指定的当前集成分支（不允许省略或默认 master）
  --base-sha <sha>        期望的当前集成分支 HEAD 完整 40 位小写十六进制提交哈希
  --stage <file>          显式审阅通过的字面仓库相对文件路径（可重复；拒绝目录、通配符与 pathspec 魔法）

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
RAW_STAGE_PATHS=()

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
      RAW_STAGE_PATHS+=("$2")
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
  echo "✗ 必须显式提供 --base-sha <expected-40-hex-sha>" >&2
  exit 2
fi
if [[ ! "$BASE_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "✗ 非法 --base-sha（必须为完整 40 位小写十六进制提交哈希，拒绝 HEAD/分支名/短哈希）：'$BASE_SHA'" >&2
  exit 2
fi
if [ "${#RAW_STAGE_PATHS[@]}" -eq 0 ]; then
  echo "✗ 必须至少提供一个显式审阅文件路径 --stage <file>（禁止批量暂存）" >&2
  exit 2
fi

in_array() {
  local needle="$1"
  shift
  local item
  for item in "$@"; do
    if [ "$item" = "$needle" ]; then
      return 0
    fi
  done
  return 1
}

validate_stage_path_syntax() {
  local p="$1"
  if [ -z "$p" ]; then
    return 1
  fi
  case "$p" in
    -*|/*|:*|*/|*"//"*)
      return 1
      ;;
    *"*"*|*"?"*|*"["*|*"]"*)
      return 1
      ;;
    *$'\n'*|*$'\r'*)
      return 1
      ;;
  esac
  case "/$p/" in
    *"/./"*|*"/../"*)
      return 1
      ;;
  esac
  return 0
}

STAGE_PATHS=()
STAGE_DIR_PREFIXES=()
for p in "${RAW_STAGE_PATHS[@]}"; do
  if ! validate_stage_path_syntax "$p"; then
    echo "✗ 非法 --stage 路径（仅接受规范的字面仓库相对文件路径，拒绝目录、通配符、相对跳转与 pathspec 魔法）：'$p'" >&2
    exit 2
  fi
  if ! in_array "$p" ${STAGE_PATHS[@]+"${STAGE_PATHS[@]}"}; then
    STAGE_PATHS+=("$p")
    STAGE_DIR_PREFIXES+=("${p}/")
  fi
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

# Read NUL-delimited (-z) output from a command into an indexed array variable
# without stripping non-ASCII bytes or spaces, propagating exact exit code.
read_nul_records() {
  local out_var="$1"
  shift
  local -n _out_ref="$out_var"
  _out_ref=()
  local _fd _pid _item _rc=0
  exec {_fd}< <("$@")
  _pid=$!
  while IFS= read -r -d '' _item <&"$_fd" || [ -n "$_item" ]; do
    _out_ref+=("$_item")
  done
  exec {_fd}<&-
  if wait "$_pid"; then
    _rc=0
  else
    _rc=$?
  fi
  return "$_rc"
}

reject_stage_symlink_ancestors() {
  local p="$1"
  local phase="${2:-pre-merge}"
  local parent="${p%/*}"
  if [ "$parent" = "$p" ]; then
    return 0
  fi
  local rest="$parent"
  local cur=""
  local seg=""
  while [ -n "$rest" ]; do
    if [[ "$rest" == */* ]]; then
      seg="${rest%%/*}"
      rest="${rest#*/}"
    else
      seg="$rest"
      rest=""
    fi
    cur="${cur:+$cur/}$seg"
    if [ -L "$cur" ]; then
      echo "✗ --stage 路径经过符号链接目录 '$cur'，拒绝经由符号链接暂存子路径：'$p'" >&2
      if [ "$phase" = "post-merge" ]; then
        git merge --abort >&2
      fi
      exit 2
    fi
  done
}

reject_stage_nonfile_on_disk() {
  local phase="${1:-pre-merge}"
  local p
  for p in "${STAGE_PATHS[@]}"; do
    reject_stage_symlink_ancestors "$p" "$phase"
    if [ -L "$p" ]; then
      if [ -d "$p" ]; then
        echo "✗ --stage 路径是指向目录的符号链接，拒绝目录级符号链接：'$p'" >&2
        if [ "$phase" = "post-merge" ]; then
          git merge --abort >&2
        fi
        exit 2
      fi
    elif [ -e "$p" ] && [ ! -f "$p" ]; then
      echo "✗ --stage 路径指向目录或非常规文件，拒绝目录级暂存（仅接受逐个字面文件路径）：'$p'" >&2
      if [ "$phase" = "post-merge" ]; then
        git merge --abort >&2
      fi
      exit 2
    fi
  done
}

reject_stage_dir_prefix_of() {
  local label="$1"
  shift
  local candidate stage_p
  for candidate in "$@"; do
    for stage_p in "${STAGE_PATHS[@]}"; do
      if [[ "$candidate" == "$stage_p/"* ]]; then
        echo "✗ --stage 路径 '$stage_p' 是${label}路径 '$candidate' 的目录前缀，拒绝目录级暂存" >&2
        exit 2
      fi
    done
  done
}

echo "== 0/5 基线与工作区预检 =="
if git rev-parse --verify --quiet MERGE_HEAD >/dev/null 2>&1; then
  echo "✗ 存在未完成的合并（MERGE_HEAD 已存在），拒绝继续" >&2
  exit 10
fi

read_nul_records PRE_UNMERGED git -c core.quotePath=false diff --name-only --diff-filter=U -z
if [ "${#PRE_UNMERGED[@]}" -gt 0 ]; then
  echo "✗ 当前存在未解冲突，拒绝继续：" >&2
  printf '%s\n' "${PRE_UNMERGED[@]}" >&2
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
if [ "$EXPECTED_BASE_SHA" != "$BASE_SHA" ]; then
  echo "✗ 基线提交解析结果 ($EXPECTED_BASE_SHA) 与 --base-sha ($BASE_SHA) 不一致" >&2
  exit 11
fi
if [ "$HEAD_SHA" != "$BASE_SHA" ]; then
  echo "✗ 当前 HEAD ($HEAD_SHA) 与期望基线 ($BASE_SHA) 不一致" >&2
  exit 11
fi

if ! TARGET_SHA="$(git rev-parse --verify --quiet "${BRANCH}^{commit}")"; then
  echo "✗ 待合并分支/提交不可解析：'$BRANCH'" >&2
  exit 11
fi
if [[ ! "$TARGET_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "✗ 待合并分支/提交未解析为完整 40 位提交哈希：'$BRANCH' -> '$TARGET_SHA'" >&2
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

# 合并前先拒绝指向目录的 --stage（含工作区目录、基线已跟踪目录与目标提交内目录）
reject_stage_nonfile_on_disk

read_nul_records PRE_TRACKED_UNDER_STAGE \
  git --literal-pathspecs -c core.quotePath=false ls-files -z -- "${STAGE_DIR_PREFIXES[@]}"
if [ "${#PRE_TRACKED_UNDER_STAGE[@]}" -gt 0 ]; then
  echo "✗ --stage 路径指向基线中含已跟踪文件的目录，拒绝目录级暂存：'${PRE_TRACKED_UNDER_STAGE[0]}'" >&2
  exit 2
fi

read_nul_records TARGET_UNDER_STAGE \
  git --literal-pathspecs -c core.quotePath=false ls-tree -r --name-only -z "$TARGET_SHA" -- "${STAGE_DIR_PREFIXES[@]}"
if [ "${#TARGET_UNDER_STAGE[@]}" -gt 0 ]; then
  echo "✗ --stage 路径指向待合入提交中含子文件的目录，拒绝目录级暂存：'${TARGET_UNDER_STAGE[0]}'" >&2
  exit 2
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
  python3 re/tools/merge_check.py --branch "$TARGET_SHA" --base "$BASE_SHA" --no-report "${ALLOWS[@]}"
else
  python3 re/tools/merge_check.py --branch "$TARGET_SHA" --base "$BASE_SHA" --no-report
fi

echo "== 2/5 git merge --no-commit --no-ff =="
merge_rc=0
if git merge --no-commit --no-ff "$TARGET_SHA" >"$MERGE_OUT" 2>&1; then
  merge_rc=0
else
  merge_rc=$?
fi
cat "$MERGE_OUT"

read_nul_records UNMERGED_PATHS git -c core.quotePath=false diff --name-only --diff-filter=U -z
if [ "${#UNMERGED_PATHS[@]}" -gt 0 ]; then
  echo "✗ 合并存在未解冲突（拒绝自动覆盖文档或继续提交）：" >&2
  printf '%s\n' "${UNMERGED_PATHS[@]}" >&2
  exit 3
fi
if [ "$merge_rc" -ne 0 ]; then
  echo "✗ git merge 失败（exit $merge_rc），且无未解冲突文件（U）" >&2
  exit 4
fi
if ! MERGE_HEAD_SHA="$(git rev-parse --verify --quiet MERGE_HEAD)"; then
  echo "✗ 无效合并：git merge 后未生成 MERGE_HEAD（no-op merge）" >&2
  exit 12
fi
if [ "$MERGE_HEAD_SHA" != "$TARGET_SHA" ]; then
  echo "✗ MERGE_HEAD ($MERGE_HEAD_SHA) 与已固定目标提交 ($TARGET_SHA) 不一致" >&2
  exit 11
fi

echo "== 3/5 可选 docs/06 插节（不自动覆盖文档） =="
if [ -n "$TITLE_MATCH" ]; then
  require_file "re/tools/doc06_insert.py"
  doc06_rc=0
  if python3 re/tools/doc06_insert.py --from-ref "$TARGET_SHA" --base-ref "$BASE_SHA" --title-match "$TITLE_MATCH"; then
    doc06_rc=0
  else
    doc06_rc=$?
  fi
  if [ "$doc06_rc" -ne 0 ]; then
    echo "✗ doc06_insert.py 失败（exit $doc06_rc），中止本次未提交合并以清理 MERGE_HEAD" >&2
    git merge --abort >&2
    exit "$doc06_rc"
  fi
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
reject_stage_nonfile_on_disk post-merge

read_nul_records POST_TRACKED_UNDER_STAGE \
  git --literal-pathspecs -c core.quotePath=false ls-files -z -- "${STAGE_DIR_PREFIXES[@]}"
if [ "${#POST_TRACKED_UNDER_STAGE[@]}" -gt 0 ]; then
  echo "✗ --stage 路径指向合并后含已跟踪/已暂存文件的目录，拒绝目录级暂存：'${POST_TRACKED_UNDER_STAGE[0]}'" >&2
  exit 2
fi

read_nul_records UNSTAGED_PATHS git -c core.quotePath=false diff --name-only --no-renames -z
read_nul_records PRE_STAGED_PATHS git -c core.quotePath=false diff --cached --name-only --no-renames -z "$BASE_SHA"
read_nul_records UNTRACKED_PATHS git -c core.quotePath=false ls-files --others --exclude-standard -z

reject_stage_dir_prefix_of "未暂存" ${UNSTAGED_PATHS[@]+"${UNSTAGED_PATHS[@]}"}
reject_stage_dir_prefix_of "已暂存" ${PRE_STAGED_PATHS[@]+"${PRE_STAGED_PATHS[@]}"}
reject_stage_dir_prefix_of "未跟踪" ${UNTRACKED_PATHS[@]+"${UNTRACKED_PATHS[@]}"}

for p in ${UNSTAGED_PATHS[@]+"${UNSTAGED_PATHS[@]}"}; do
  if ! in_array "$p" "${STAGE_PATHS[@]}"; then
    echo "✗ 发现未列入 --stage 的未暂存修改：$p（拒绝批量暂存）" >&2
    exit 5
  fi
done

for p in ${PRE_STAGED_PATHS[@]+"${PRE_STAGED_PATHS[@]}"}; do
  if ! in_array "$p" "${STAGE_PATHS[@]}"; then
    echo "✗ 发现未列入 --stage 的合并变更：$p（请审阅后显式传入 --stage）" >&2
    exit 5
  fi
done

# 仅对确有未暂存差异（含未暂存删除）或确为未跟踪普通文件/符号链接的已审路径执行字面 git add；
# 绝不对已暂存删除或改名旧路径（磁盘已不存在且无未暂存差异）重复执行 git add。
PATHS_TO_ADD=()
EXPECTED_ADDED_UNTRACKED=()
for p in "${STAGE_PATHS[@]}"; do
  if in_array "$p" ${UNSTAGED_PATHS[@]+"${UNSTAGED_PATHS[@]}"}; then
    PATHS_TO_ADD+=("$p")
  elif in_array "$p" ${UNTRACKED_PATHS[@]+"${UNTRACKED_PATHS[@]}"}; then
    if [ -L "$p" ] && [ -d "$p" ]; then
      echo "✗ --stage 路径是指向目录的符号链接，拒绝目录级符号链接：'$p'" >&2
      git merge --abort >&2
      exit 2
    elif [ -f "$p" ] || [ -L "$p" ]; then
      PATHS_TO_ADD+=("$p")
      EXPECTED_ADDED_UNTRACKED+=("$p")
    else
      echo "✗ --stage 未跟踪路径不是普通文件或符号链接：'$p'" >&2
      exit 2
    fi
  fi
done

if [ "${#PATHS_TO_ADD[@]}" -gt 0 ]; then
  git --literal-pathspecs add -- "${PATHS_TO_ADD[@]}"
fi

# 提交前最终索引闸：以固定基线 BASE_SHA 为基准，完整核对最终暂存集合
read_nul_records FINAL_STAGED_PATHS git -c core.quotePath=false diff --cached --name-only --no-renames -z "$BASE_SHA"
if [ "${#FINAL_STAGED_PATHS[@]}" -eq 0 ]; then
  echo "✗ 暂存区无有效合并变更（no-op merge），拒绝提交" >&2
  exit 12
fi

for p in "${FINAL_STAGED_PATHS[@]}"; do
  if ! in_array "$p" "${STAGE_PATHS[@]}"; then
    echo "✗ 最终暂存区发现未列入 --stage 的路径：$p（拒绝提交）" >&2
    exit 5
  fi
done

read_nul_records FINAL_UNSTAGED_PATHS git -c core.quotePath=false diff --name-only --no-renames -z
if [ "${#FINAL_UNSTAGED_PATHS[@]}" -gt 0 ]; then
  echo "✗ 暂存后仍存在未暂存修改，拒绝静默遗漏并提交：" >&2
  printf '%s\n' "${FINAL_UNSTAGED_PATHS[@]}" >&2
  exit 5
fi

for p in ${EXPECTED_ADDED_UNTRACKED[@]+"${EXPECTED_ADDED_UNTRACKED[@]}"}; do
  if ! in_array "$p" "${FINAL_STAGED_PATHS[@]}"; then
    echo "✗ 审阅过的未跟踪文件未被暂存，拒绝静默遗漏并提交：$p" >&2
    exit 5
  fi
done

read_nul_records POST_UNMERGED git -c core.quotePath=false diff --name-only --diff-filter=U -z
if [ "${#POST_UNMERGED[@]}" -gt 0 ]; then
  echo "✗ 提交前仍存在未解冲突：" >&2
  printf '%s\n' "${POST_UNMERGED[@]}" >&2
  exit 3
fi

if ! FINAL_HEAD_SHA="$(git rev-parse --verify --quiet HEAD)" || [ "$FINAL_HEAD_SHA" != "$BASE_SHA" ]; then
  echo "✗ 提交前 HEAD (${FINAL_HEAD_SHA:-<missing>}) 与固定基线 ($BASE_SHA) 不一致" >&2
  exit 11
fi
if ! FINAL_MERGE_HEAD_SHA="$(git rev-parse --verify --quiet MERGE_HEAD)" || [ "$FINAL_MERGE_HEAD_SHA" != "$TARGET_SHA" ]; then
  echo "✗ 提交前 MERGE_HEAD (${FINAL_MERGE_HEAD_SHA:-<missing>}) 与固定目标提交 ($TARGET_SHA) 不一致" >&2
  exit 11
fi

if [ -n "$MSG_FILE" ]; then
  git commit -q -F "$MSG_FILE"
else
  git commit -q -m "merge: $BRANCH"
fi

git log --oneline -1
