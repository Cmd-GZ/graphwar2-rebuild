#!/usr/bin/env bash
# Match the virtual monitor to the window even when Xvfb defaults to a
# separate 1280x1024 RandR output. Older servers only accept -screen.
set -euo pipefail
size=$1
shift
[[ $size =~ ^[1-9][0-9]*x[1-9][0-9]*$ ]] || exit 2
args="-screen 0 ${size}x24 -nolisten tcp"
if [[ "$(LC_ALL=C Xvfb -help 2>&1)" == *"-crtcs "*"@WxH"* ]]; then
    args+=" -crtcs 1@$size"
fi
exec xvfb-run -a -s "$args" "$@"
