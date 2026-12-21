#!/usr/bin/env bash

# MerVLAN reboot qualification runner for Ubuntu/Linux.
# Router mutation allowed here: reboot only. This runner never applies,
# syncs, heals, edits NVRAM, or changes router state beyond rebooting the
# explicitly selected qualification targets.

set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC1091
source "$SCRIPT_DIR/ubuntu_common.sh"

VERSION='2.0-ubuntu'
SETTLEMENT_SEC=600
POLL_SEC=5
CONNECT_TIMEOUT_SEC=10
DISPATCH_TIMEOUT_SEC=15
OFFLINE_DEADLINE_SEC=180
RETURN_DEADLINE_SEC=900

LOG=''

declare -A ROUTERS=()
declare -a DISPATCH_TOKENS=()
declare -A DISPATCH_PID=()
declare -A DISPATCH_OUT=()
declare -A DISPATCH_ERR=()
declare -A DISPATCH_STARTED=()
declare -A DISPATCH_STARTED_FLOAT=()
declare -A STATE_ROLE=()
declare -A STATE_HOST=()
declare -A STATE_DISPATCH=()
declare -A STATE_SEEN_OFFLINE=()
declare -A STATE_OFFLINE_AT=()
declare -A STATE_ONLINE_AT=()
declare -A STATE_ONLINE_EPOCH=()

DISPATCH_COUNTER=0
RUN_REBOOT_SENT=0
RUN_BASELINE_ATTEMPTED=0
LAST_DISPATCH_TOKEN=''
LAST_ERROR=''

log() {
    local message=$1
    local level=${2:-INFO}
    local line
    line="$(date --iso-8601=seconds) [$level] $message"
    printf '%s\n' "$line" >> "$LOG"
    printf '%s\n' "$line"
}

cleanup_dispatches() {
    local token pid
    for token in "${DISPATCH_TOKENS[@]}"; do
        pid=${DISPATCH_PID[$token]:-}
        [[ -n $pid ]] || continue
        if kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
        fi
        wait "$pid" 2>/dev/null || true
    done
}
trap cleanup_dispatches EXIT

finish_dispatch() {
    local token=$1
    local pid=${DISPATCH_PID[$token]}
    if kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
    fi
    wait "$pid" 2>/dev/null || true
}

probe_host() {
    PROBE_OK=0
    PROBE_TIMED_OUT=0
    PROBE_EXIT_CODE='unavailable'
    PROBE_STDERR='A separately qualified pinned reboot transport is required.'
    return 1
}

preflight() {
    local role host rc_text
    for role in "$@"; do
        [[ -n $role ]] || continue
        host=${ROUTERS[$role]}
        printf '[%s] SSH preflight...\n' "$role"
        if ! probe_host "$host"; then
            printf ' FAILED\n'
            rc_text=${PROBE_EXIT_CODE:-none}
            log "$role SSH preflight failed host=$host timeout=$PROBE_TIMED_OUT ssh_exit=$rc_text" ERROR
            if [[ -n ${PROBE_STDERR:-} ]]; then
                log "$role SSH preflight stderr: $(mervlan_flatten "$PROBE_STDERR")" WARN
            fi
            LAST_ERROR="$role SSH preflight failed. No reboot dispatched."
            return 1
        fi
        printf ' OK\n'
    done
    return 0
}

start_reboot() {
    LAST_ERROR='Live reboot execution is disabled pending separate native qualification.'
    return 1
}

confirm_reboot() {
    local token=$1
    local role=${STATE_ROLE[$token]:-}
    local deadline=$(( $(date +%s) + DISPATCH_TIMEOUT_SEC ))
    local rc stderr_text

    while (( $(date +%s) < deadline )); do
        if [[ -f ${DISPATCH_OUT[$token]} ]] && grep -Fq '__MERVLAN_REBOOT_DISPATCHED__' "${DISPATCH_OUT[$token]}"; then
            log "$role reboot dispatch marker observed." OK
            return 0
        fi
        if ! kill -0 "${DISPATCH_PID[$token]}" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done

    finish_dispatch "$token"
    rc='none'
    stderr_text=$(cat -- "${DISPATCH_ERR[$token]}" 2>/dev/null || true)
    log "$role dispatch marker=false timeout=true ssh_exit=$rc" ERROR
    if [[ -n $stderr_text ]]; then
        log "$role ssh stderr: $(mervlan_flatten "$stderr_text")" WARN
    fi
    LAST_ERROR="$role reboot marker was not observed within ${DISPATCH_TIMEOUT_SEC}s; refusing to assume reboot was accepted."
    return 1
}

new_state() {
    local token=$1
    local role=$2
    STATE_ROLE[$token]=$role
    STATE_HOST[$token]=${ROUTERS[$role]}
    STATE_DISPATCH[$token]=${DISPATCH_STARTED[$token]}
    STATE_SEEN_OFFLINE[$token]=0
    STATE_OFFLINE_AT[$token]=''
    STATE_ONLINE_AT[$token]=''
}

update_state() {
    local token=$1
    local role=${STATE_ROLE[$token]}
    local now online

    [[ -n ${STATE_ONLINE_AT[$token]} ]] && return 0
    now=$(date +%s)
    online=0
    probe_host "${STATE_HOST[$token]}" && online=1

    if ((STATE_SEEN_OFFLINE[$token] == 0)); then
        if ((online == 0)); then
            STATE_SEEN_OFFLINE[$token]=$now
            STATE_OFFLINE_AT[$token]=$(date --iso-8601=seconds)
            log "$role observed OFFLINE at ${STATE_OFFLINE_AT[$token]}" OK
        elif ((now > STATE_DISPATCH[$token] + OFFLINE_DEADLINE_SEC)); then
            LAST_ERROR="$role never became SSH-offline within ${OFFLINE_DEADLINE_SEC}s."
            return 1
        fi
    elif ((online == 1)); then
        STATE_ONLINE_AT[$token]=$(date --iso-8601=seconds)
        STATE_ONLINE_EPOCH[$token]=$now
        log "$role SSH returned at ${STATE_ONLINE_AT[$token]}" OK
    elif ((now > STATE_DISPATCH[$token] + RETURN_DEADLINE_SEC)); then
        LAST_ERROR="$role did not regain SSH within ${RETURN_DEADLINE_SEC}s."
        return 1
    fi
    return 0
}

wait_cycles() {
    local token pending
    log 'Waiting for intended reboot targets to show SSH online -> offline -> online.'
    while :; do
        pending=0
        for token in "$@"; do
            if [[ -z ${STATE_ONLINE_AT[$token]} ]]; then
                ((pending++))
                if ! update_state "$token"; then return 1; fi
            fi
        done
        ((pending == 0)) && return 0
        sleep "$POLL_SEC"
    done
}

observe_during_stagger() {
    local token=$1
    local second_at=$2
    local now remaining sleep_for
    while (( $(date +%s) < second_at )); do
        now=$(date +%s)
        remaining=$((second_at - now))
        ((remaining <= CONNECT_TIMEOUT_SEC + 2)) && break
        update_state "$token" || return 1
        [[ -n ${STATE_ONLINE_AT[$token]} ]] && break
        remaining=$((second_at - $(date +%s)))
        ((remaining <= CONNECT_TIMEOUT_SEC + 2)) && break
        sleep_for=$POLL_SEC
        ((sleep_for > remaining - CONNECT_TIMEOUT_SEC - 2)) && sleep_for=$((remaining - CONNECT_TIMEOUT_SEC - 2))
        ((sleep_for < 1)) && sleep_for=1
        sleep "$sleep_for"
    done
    while (( $(date +%s) < second_at )); do sleep 0.2; done
}

settle() {
    local last_return=$1
    local until=$((last_return + SETTLEMENT_SEC))
    local left
    log "Settlement starts from last intended SSH return=$(date -d "@$last_return" --iso-8601=seconds); baseline not before=$(date -d "@$until" --iso-8601=seconds)"
    while (( $(date +%s) < until )); do
        left=$((until - $(date +%s)))
        printf '\rNatural settlement remaining: %02d:%02d' $((left / 60)) $((left % 60))
        sleep $((left < 5 ? left : 5))
    done
    printf '\n'
    log 'Full 10-minute natural settlement completed.' OK
}

baseline() {
    LAST_ERROR='A separately qualified evidence adapter is required.'
    return 1
}

run_one() {
    local run_name=$1
    local first=$2
    local second=$3
    local delay=$4
    local first_token second_token second_at delta last_return token
    local -a run_states=()

    RUN_REBOOT_SENT=0
    RUN_BASELINE_ATTEMPTED=0
    printf '\n======================================================================\n'
    printf '%s first=%s second=%s delay=%ss\n' "$run_name" "$first" "${second:--}" "$delay"
    printf '======================================================================\n'
    log "$run_name START first=$first second=${second:--} delay=$delay"
    preflight "$first" "$second" || return 1

    start_reboot "$first" || return 1
    RUN_REBOOT_SENT=1
    first_token=$LAST_DISPATCH_TOKEN
    new_state "$first_token" "$first"
    run_states+=("$first_token")

    if [[ -n $second ]]; then
        if ((delay == 0)); then
            start_reboot "$second" || return 1
            second_token=$LAST_DISPATCH_TOKEN
            new_state "$second_token" "$second"
            run_states+=("$second_token")
            confirm_reboot "$first_token" || return 1
            confirm_reboot "$second_token" || return 1
        else
            confirm_reboot "$first_token" || return 1
            second_at=$((DISPATCH_STARTED[$first_token] + delay))
            if (( $(date +%s) >= second_at )); then
                LAST_ERROR="$run_name missed +${delay}s window; refusing late compensation."
                return 1
            fi
            observe_during_stagger "$first_token" "$second_at" || return 1
            start_reboot "$second" || return 1
            second_token=$LAST_DISPATCH_TOKEN
            new_state "$second_token" "$second"
            run_states+=("$second_token")
            confirm_reboot "$second_token" || return 1
        fi
    else
        confirm_reboot "$first_token" || return 1
    fi

    if ((${#run_states[@]} > 1)); then
        delta=$(awk -v a="${DISPATCH_STARTED_FLOAT[${run_states[0]}]}" -v b="${DISPATCH_STARTED_FLOAT[${run_states[1]}]}" 'BEGIN { printf "%.3f", b-a }')
        log "$run_name actual host-side dispatch delta=${delta}s intended=${delay}s"
    fi

    wait_cycles "${run_states[@]}" || return 1
    last_return=0
    for token in "${run_states[@]}"; do
        log "$run_name ${STATE_ROLE[$token]} dispatch=$(date -d "@${STATE_DISPATCH[$token]}" --iso-8601=seconds) offline=${STATE_OFFLINE_AT[$token]} returned=${STATE_ONLINE_AT[$token]}"
        if ((STATE_ONLINE_EPOCH[$token] > last_return)); then
            last_return=${STATE_ONLINE_EPOCH[$token]}
        fi
    done
    settle "$last_return"
    RUN_BASELINE_ATTEMPTED=1
    baseline "$run_name" || return 1
    RUN_REBOOT_SENT=0
    log "$run_name COMPLETE" OK
    return 0
}

best_effort_baseline() {
    local name=$1
    log "$name failed after reboot dispatch; running one read-only best-effort baseline before stopping." WARN
    baseline "${name}-FAILED" || log "Best-effort baseline failed: $LAST_ERROR" ERROR
}

run_sequence() {
    local specification run_name first second delay
    for specification in "$@"; do
        IFS='|' read -r run_name first second delay <<< "$specification"
        if ! run_one "$run_name" "$first" "$second" "$delay"; then
            log "$run_name ABORTED: ${LAST_ERROR:-qualification failed}" ERROR
            if ((RUN_REBOOT_SENT == 1 && RUN_BASELINE_ATTEMPTED == 0)); then
                best_effort_baseline "$run_name"
            fi
            return 1
        fi
    done
    return 0
}

MATRIX=(
    'RUN01|MAIN|NODE1|0'
    'RUN02|MAIN|NODE1|0'
    'RUN03|MAIN|NODE1|0'
    'RUN04|MAIN|NODE1|20'
    'RUN05|MAIN|NODE1|40'
    'RUN06|MAIN|NODE1|60'
    'RUN07|MAIN|NODE1|120'
    'RUN08|NODE1|MAIN|60'
    'RUN09|NODE1|MAIN|120'
    'RUN10|MAIN||0'
    'RUN11|NODE1||0'
)

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    case "${1:-}" in
        --dry-run)
            (($# == 2)) || exit 2
            case "${2:-}" in
                matrix) printf '%s\n' "${MATRIX[@]}" ;;
                both) printf '%s\n' 'BOTH|MAIN|NODE1|0' ;;
                MAIN|NODE1) printf 'SINGLE|%s||0\n' "$2" ;;
                RUN0[1-9]|RUN1[01])
                    for specification in "${MATRIX[@]}"; do
                        [[ ${specification%%|*} != "$2" ]] || printf '%s\n' "$specification"
                    done
                    ;;
                *) printf 'Choose matrix, both, MAIN, NODE1, or RUN01–RUN11.\n' >&2; exit 2 ;;
            esac
            ;;
        *)
            printf 'Live reboot execution is disabled pending separate native qualification. Use --dry-run or tools.sh router collect.\n' >&2
            exit 3
            ;;
    esac
fi
