#!/usr/bin/env bash
set -eu
here="$(cd -- "$(dirname -- "$0")" && pwd)"
python="${GW2_PYTHON:-python3}"
if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo '需要 Python 3.9 或更高版本，请检查 python3 或 GW2_PYTHON。' >&2
    exit 1
fi
exec "$python" -X utf8 -u "$here/tools/build_client.py" "$@"
