#!/usr/bin/env bash
set -eu
here="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
python="${GW2_PYTHON:-python3}"
if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo 'Python 3.9 or newer is required. Check python3 or set GW2_PYTHON.' >&2
    exit 1
fi
exec "$python" -X utf8 -u "$here/build_support/build_client.py" "$@"
