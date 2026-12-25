#!/usr/bin/env bash
# Entry point of the GitHub Action. xdclint has no dependencies, so it runs
# straight from the checkout of the action.
set -euo pipefail
shopt -s globstar

arguments=(--format github)
if [ -n "${INPUT_TOP:-}" ]; then
    arguments+=(--top "$INPUT_TOP")
fi
while IFS= read -r line; do
    if [ -n "$line" ]; then arguments+=("$line"); fi
done <<<"${INPUT_ARGS:-}"
arguments+=(--)
while IFS= read -r line; do
    # Expand wildcards, but do not split names that contain spaces.
    if [ -n "$line" ]; then IFS='' && arguments+=($line); fi
done <<<"$INPUT_PATHS"

PYTHONPATH="$ACTION_PATH/src" exec python3 -m xdclint "${arguments[@]}"
