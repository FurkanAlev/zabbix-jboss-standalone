#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd -P -- "$(dirname -- "$0")"
if (( $# > 1 )); then
    echo "Expected at most one option." >&2
    exit 2
fi
case "${1:---check}" in
    --check) exec /usr/bin/python3 -I -B setup/jboss_setup.py --check-remove ;;
    --remove) exec /usr/bin/python3 -I -B setup/jboss_setup.py --remove ;;
    --help) echo "Usage: bash uninstall.sh [--check|--remove]" ;;
    *) echo "Usage: bash uninstall.sh [--check|--remove]" >&2; exit 2 ;;
esac
