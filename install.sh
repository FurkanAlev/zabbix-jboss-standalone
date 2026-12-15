#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd -P -- "$(dirname -- "$0")"
if (( $# > 1 )); then
    echo "Expected at most one option." >&2
    exit 2
fi
case "${1:---check}" in
    --check|--verify|--install|--upgrade|--help) exec /usr/bin/python3 -I -B setup/jboss_setup.py "${1:---check}" ;;
    *) echo "Usage: bash install.sh [--check|--verify|--install|--upgrade]" >&2; exit 2 ;;
esac
