#!/bin/zsh
set -eu
cd -- "${0:A:h}"
backend=${DOM6_DESKTOP_PYTHON:-$(command -v python3 || true)}
if [[ -x /opt/homebrew/bin/python3 ]] && ! "$backend" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  backend=/opt/homebrew/bin/python3
fi
if [[ -z "$backend" ]] || ! "$backend" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  print -u2 'Dom6Tester 需要 Python 3.10 或更新版本。'
  exit 1
fi
export DOM6_DESKTOP_PYTHON="$backend"
exec "$backend" -B -m dom6arena web "$@"
