#!/usr/bin/env bash

# Shared Ubuntu/Linux helpers for the MerVLAN collection tools.
# This file is sourced by the executable scripts in this directory.

if [[ ${MERVLAN_COMMON_LOADED:-0} == 1 ]]; then
    return 0
fi
MERVLAN_COMMON_LOADED=1

mervlan_write_text() {
    local path=$1
    shift
    local parent
    parent=$(dirname -- "$path")
    mkdir -p -- "$parent" || return 1
    if (($# == 0)); then
        printf '\n' > "$path"
    else
        printf '%s\n' "$@" > "$path"
    fi
}

mervlan_flatten() {
    local value=${1-}
    value=${value//$'\r'/ }
    value=${value//$'\n'/ }
    printf '%s' "$value"
}

# Print a JSON string, including its surrounding double quotes.
mervlan_json_string() {
    local value=${1-}
    value=${value//\\/\\\\}
    value=${value//\"/\\\"}
    value=${value//$'\n'/\\n}
    value=${value//$'\r'/\\r}
    value=${value//$'\t'/\\t}
    value=${value//$'\b'/\\b}
    value=${value//$'\f'/\\f}
    printf '"%s"' "$value"
}
