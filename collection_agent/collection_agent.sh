#!/usr/bin/env bash

# MerVLAN read-only collection agent for Ubuntu/Linux.
#
# This is the Linux equivalent of collection_agent.cmd/.ps1. It deliberately
# sends the same read-only router commands and never performs Save, Apply,
# Sync, HEAL, lock changes, NVRAM writes, file changes, or reboots.

set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck disable=SC1091
source "$SCRIPT_DIR/ubuntu_common.sh"

SCRIPT_VERSION='3.0-ubuntu'
umask 077
SSH_EXE=''
SCP_EXE=''
COMPUTER_NAME=$(hostname 2>/dev/null || printf 'unknown')

declare -a COLLECTION_ERROR_ROLE=()
declare -a COLLECTION_ERROR_STEP=()
declare -a COLLECTION_ERROR_MESSAGE=()
declare -a SUCCESSFUL_ROUTERS=()
declare -a FAILED_ROUTERS=()
declare -a ROUTER_ROLES=()

usage() {
    cat <<'USAGE'
MerVLAN read-only collection agent for Ubuntu/Linux

Use tools.sh router collect with explicitly selected targets.
USAGE
}

add_collection_error() {
    local role=$1
    local step=$2
    local message
    message=$(mervlan_flatten "${3-}")
    COLLECTION_ERROR_ROLE+=("$role")
    COLLECTION_ERROR_STEP+=("$step")
    COLLECTION_ERROR_MESSAGE+=("$message")
    printf '[WARN] [%s] %s - %s\n' "$role" "$step" "$message"
}

get_stable_file_sha256() {
    local path=$1
    local attempt hash
    for ((attempt = 1; attempt <= 5; attempt++)); do
        if hash=$(sha256sum -- "$path" 2>/dev/null); then
            printf '%s' "${hash%% *}"
            return 0
        fi
        ((attempt < 5)) && sleep 0.2
    done
    return 1
}

ssh_run_script() {
    local target=$1
    local command_text=$2
    local stdout_path=$3
    local stderr_path=$4
    local -a pipe_status=()

    # Sending the exact script on stdin avoids a second shell interpreting
    # quote-heavy ASUSWRT commands. This is the Linux equivalent of the
    # PowerShell ProcessStartInfo/stdin implementation.
    printf '%s\n' "$command_text" |
        timeout --foreground -k 2 20 "$SSH_EXE" "${SSH_ARGS[@]}" "$target" sh -s >"$stdout_path" 2>"$stderr_path"
    pipe_status=("${PIPESTATUS[@]}")
    SSH_RESULT_RC=${pipe_status[1]:-255}
    if ((SSH_RESULT_RC == 255 || SSH_RESULT_RC == 124 || SSH_RESULT_RC == 137)); then
        TRANSPORT_LOST=yes
    fi
    return 0
}

write_ssh_result() {
    local destination=$1
    local stdout_path=$2
    local stderr_path=$3

    : > "$destination" || return 1
    if [[ -s $stdout_path ]]; then
        cat -- "$stdout_path" >> "$destination" || return 1
    fi
    if [[ -s $stderr_path ]]; then
        printf '%s\n' '--- STDERR ---' >> "$destination"
        cat -- "$stderr_path" >> "$destination" || return 1
    fi
    printf '\n' >> "$destination"
}

invoke_ssh_capture() {
    local role=$1
    local router_root=$2
    local target=$3
    local relative_path=$4
    local command_text=$5
    local destination="$router_root/$relative_path"
    local temp_dir rc

    mkdir -p -- "$(dirname -- "$destination")" || return 1
    temp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mervlan-collection.XXXXXX") || return 1
    ssh_run_script "$target" "$command_text" "$temp_dir/stdout" "$temp_dir/stderr"
    rc=$SSH_RESULT_RC
    write_ssh_result "$destination" "$temp_dir/stdout" "$temp_dir/stderr" || rc=1
    rm -f -- "$temp_dir/stdout" "$temp_dir/stderr"
    rmdir -- "$temp_dir" 2>/dev/null || true

    if ((rc != 0)); then
        add_collection_error "$role" "SSH:$relative_path" "remote command exited $rc"
        return 1
    fi
    return 0
}

PATH_ABSENCE='
    parent=${p%/*}
    while [ -n "$parent" ]; do
        if [ -e "$parent" ] || [ -L "$parent" ]; then
            [ -d "$parent" ] && [ -x "$parent" ] || exit 43
            exit 42
        fi
        parent=${parent%/*}
    done
    exit 42
'

copy_remote_file() {
    local role=$1 target=$2 remote_path=$3 local_path=$4
    local temp_dir rc
    mkdir -p -- "$(dirname -- "$local_path")" || return 1
    temp_dir=$(mktemp -d) || return 1
    ssh_run_script "$target" "p='$remote_path'; if [ -f \"\$p\" ]; then exit 0; elif [ -e \"\$p\" ] || [ -L \"\$p\" ]; then exit 43; fi; $PATH_ABSENCE" "$temp_dir/stdout" "$temp_dir/stderr"
    rc=$SSH_RESULT_RC
    if ((rc == 42)); then
        mervlan_write_text "$local_path.missing.txt" "Remote file was absent at capture time: $remote_path"
    elif ((rc != 0)); then
        add_collection_error "$role" "CHECK:$remote_path" "presence check exited $rc"
    elif [[ $HAS_SCP == yes ]]; then
        timeout --foreground -k 2 25 "$SCP_EXE" "${SCP_ARGS[@]}" "$SCP_TARGET:$remote_path" "$local_path.incomplete" \
            >"$temp_dir/stdout" 2>"$temp_dir/stderr"
        rc=$?
        if ((rc == 255 || rc == 124 || rc == 137)); then
            TRANSPORT_LOST=yes
        fi
        if ((rc != 0)); then
            add_collection_error "$role" "SCP:$remote_path" "transfer exited $rc"
        else
            mv -- "$local_path.incomplete" "$local_path" || return 1
        fi
    else
        ssh_run_script "$target" "exec cat '$remote_path'" "$local_path.incomplete" "$temp_dir/stderr"
        if ((SSH_RESULT_RC != 0)); then
            add_collection_error "$role" "READ:$remote_path" "transfer exited $SSH_RESULT_RC"
        else
            mv -- "$local_path.incomplete" "$local_path" || return 1
        fi
    fi
    if [[ -s $temp_dir/stderr ]]; then
        cp -- "$temp_dir/stderr" "$local_path.transfer.txt"
    fi
    rm -f -- "$temp_dir/stdout" "$temp_dir/stderr"
    rmdir -- "$temp_dir"
}

copy_remote_directory() {
    local role=$1 target=$2 remote_path=$3 local_parent=$4
    local marker_name destination
    marker_name=${remote_path##*/}
    mkdir -p -- "$local_parent" || return 1
    destination="$local_parent/$marker_name"
    if [[ $HAS_TAR != yes ]]; then
        add_collection_error "$role" "TREE:$remote_path" 'Remote tar capability unavailable.'
        return 1
    fi
    # Keep the original read-only tree as a tar stream. The router tar defaults
    # to recording symlink entries as links. Never extract it as a side effect.
    ssh_run_script "$target" "p='$remote_path'; if [ -L \"\$p\" ]; then exit 43; elif [ -d \"\$p\" ]; then exec tar -cf - -C '${remote_path%/*}' '$marker_name'; elif [ -e \"\$p\" ]; then exit 43; fi; $PATH_ABSENCE" "$destination.tar.incomplete" "$destination.transfer.txt"
    case $SSH_RESULT_RC in
        0) mv -- "$destination.tar.incomplete" "$destination.tar" ;;
        42) rm -f -- "$destination.tar.incomplete"
            mervlan_write_text "$destination.missing.txt" "Remote directory was absent at capture time: $remote_path" ;;
        *) add_collection_error "$role" "TREE:$remote_path" "tree transfer exited $SSH_RESULT_RC" ;;
    esac
    if [[ ! -s $destination.transfer.txt ]]; then rm -f -- "$destination.transfer.txt"; fi
}

new_notes_template() {
    local path=$1
    local capture_mode=$2
    local capture_name=$3
    local timestamp=$4
    local body

    if [[ $capture_mode == baseline ]]; then
        body=$(cat <<EOF
MerVLAN live qualification notes

Mode: baseline
Capture: $capture_name
Timestamp: $timestamp

Before this capture:
- Router(s) rebooted normally:
- Approximate reboot time:
- Approximate settle time before capture:
- MerVLAN UI opened after reboot: yes/no
- Any manual action performed after reboot: yes/no

What I observed:
- MAIN reachable:
- NODE(s) reachable:
- Wi-Fi/network behavior:
- MerVLAN UI status:
- Any visible error/warning:
- Anything unusual:
EOF
)
    else
        body=$(cat <<EOF
MerVLAN live qualification notes

Mode: evidence
Capture: $capture_name
Timestamp: $timestamp

Action performed immediately before this capture:
- UI action:
- Approximate start time:
- Approximate finish time:

What I observed in the UI:
- Progress/status:
- Final color/status:
- Error/warning text:
- Anything unexpected:

Network observation:
- MAIN remained reachable:
- NODE(s) remained reachable:
- Clients/network behaved normally:
- Anything unusual:
EOF
)
    fi
    mervlan_write_text "$path" "$body"
}

write_json_array() {
    local array_name=$1
    local -n values_ref=$array_name
    local index
    printf '['
    for index in "${!values_ref[@]}"; do
        ((index > 0)) && printf ', '
        mervlan_json_string "${values_ref[$index]}"
    done
    printf ']'
}

write_manifest() {
    local capture_root=$1
    local capture_mode=$2
    local capture_name=$3
    local timestamp=$4
    local hash_path="$capture_root/manifest.sha256.txt"
    local json_path="$capture_root/manifest.json"
    local item relative hash
    local index

    : > "$hash_path" || return 1
    while IFS= read -r -d '' item; do
        [[ $item == "$hash_path" || $item == "$json_path" ]] && continue
        [[ $(basename -- "$item") == notes.txt ]] && continue
        relative=${item#"$capture_root"/}
        if hash=$(get_stable_file_sha256 "$item"); then
            printf '%s  %s\n' "$hash" "$relative" >> "$hash_path"
        else
            printf 'ERROR  %s\n' "$relative" >> "$hash_path"
            add_collection_error 'LOCAL' 'HASH' "Could not hash $relative"
        fi
    done < <(find "$capture_root" -type f -print0 | sort -z)

    {
        printf '{\n'
        printf '  "collector_version": '; mervlan_json_string "$SCRIPT_VERSION"; printf ',\n'
        printf '  "mode": '; mervlan_json_string "$capture_mode"; printf ',\n'
        printf '  "name": '; mervlan_json_string "$capture_name"; printf ',\n'
        printf '  "timestamp_local": '; mervlan_json_string "$timestamp"; printf ',\n'
        printf '  "computer": '; mervlan_json_string "$COMPUTER_NAME"; printf ',\n'
        printf '  "router_roles": '; write_json_array ROUTER_ROLES; printf ',\n'
        printf '  "successful_routers": '; write_json_array SUCCESSFUL_ROUTERS; printf ',\n'
        printf '  "failed_routers": '; write_json_array FAILED_ROUTERS; printf ',\n'
        printf '  "collection_errors": ['
        for index in "${!COLLECTION_ERROR_ROLE[@]}"; do
            ((index > 0)) && printf ', '
            printf '{"role": '; mervlan_json_string "${COLLECTION_ERROR_ROLE[$index]}"
            printf ', "step": '; mervlan_json_string "${COLLECTION_ERROR_STEP[$index]}"
            printf ', "message": '; mervlan_json_string "${COLLECTION_ERROR_MESSAGE[$index]}"; printf '}'
        done
        printf '],\n'
        printf '  "read_only_router_run": true\n'
        printf '}\n'
    } > "$json_path"
}

main() {
    if [[ ${1:-} != --host-adapter || $# -lt 12 ]]; then
        usage >&2
        return 2
    fi
    shift
    local mode=$1 capture_name=$2 capture_root=$3 role=$4 host=$5 user=$6 port=$7
    local ssh_bin=$8 scp_bin=$9
    HAS_SCP=${10} HAS_TAR=${11}
    shift 11
    if [[ ! $role =~ ^(MAIN|NODE([1-9]|10))$ ||
          ! $host =~ ^[A-Za-z0-9][A-Za-z0-9.:_-]*$ && ! $host =~ ^::[A-Fa-f0-9:]*$ ||
          ! $user =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ || ! $port =~ ^[0-9]+$ ||
          ! $capture_name =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ||
          $mode != baseline && $mode != evidence ]]; then
        printf 'Invalid host adapter inputs.\n' >&2
        return 2
    fi
    local -a SSH_ARGS=(-T -p "$port" -l "$user" "$@")
    local -a SCP_ARGS=(-O -P "$port" "$@")
    local target=$host router_root temp_dir rc probe_text relative_path command_text index
    local timestamp
    timestamp=$(date +%Y-%m-%d_%H%M%S)
    SSH_EXE=$ssh_bin
    SCP_EXE=$scp_bin
    SCP_TARGET="$user@$host"
    [[ $host != *:* ]] || SCP_TARGET="$user@[$host]"
    ROUTER_ROLES=("$role")
    # Limit each host-side capture file to 4 MiB. The host adapter also imposes
    # a shared deadline and uses a unique private output directory.
    ulimit -f 4096 || return 2

    mervlan_write_text "$capture_root/collector-info.txt" \
        "collector_version=$SCRIPT_VERSION" \
        "mode=$mode" \
        "name=$capture_name" \
        "timestamp_local=$timestamp" \
        'profile=loaded' \
        'ssh=available' \
        'ssh_remote_transport=redirected_LF_stdin_to_sh_-s' \
        "scp_capability=$HAS_SCP" \
        "tar_capability=$HAS_TAR" \
        'mervlan_logs_recursive=yes' \
        'worker_trees_recursive=yes' \
        'client_collection_recursive=yes' \
        'mac_shield_identity_sources=yes' \
        'mac_shield_active_db=yes' \
        'router_mutations=none'
    new_notes_template "$capture_root/notes.txt" "$mode" "$capture_name" "$timestamp"

    local -a remote_paths=(
        'metadata/system.txt'
        'metadata/router.txt'
        'metadata/mervlan-version.txt'
        'metadata/filesystem.txt'
        'settings/hashes.txt'
        'settings/custom-settings-vlanmgr.txt'
        'settings/public-path.txt'
        'runtime/processes.txt'
        'runtime/cron.txt'
        'metadata/boot-id.txt'
        'network/bridge-members.txt'
        'network/ifconfig.txt'
        'network/ip-link.txt'
        'network/ip-address.txt'
        'network/routes.txt'
        'network/bridges.txt'
        'network/bridge-vlans.txt'
        'network/proc-vlan.txt'
        'network/arp.txt'
        'network/switch.txt'
        'mac-shield/interface-macs.txt'
        'mac-shield/interface-mac-ul-pairs.txt'
        'mac-shield/wireless-observations.txt'
        'mac-shield/bridge-fdb.txt'
        'mac-shield/ebtables-counters.txt'
        'mac-shield/dhcp-hold-state.txt'
        'l2/ebtables-full.txt'
        'l2/MERV_QT.txt'
        'l2/MERV_MAC.txt'
        'l2/MERV_DHCP_HOLD.txt'
        'l2/iptables.txt'
        'lifecycle/locks-tree.txt'
        'lifecycle/locks-content.txt'
        'lifecycle/state-tree.txt'
        'lifecycle/state-core.txt'
        'lifecycle/recovery-markers.txt'
        'workers/node-jobs-tree.txt'
        'workers/results-tree.txt'
        'workers/progress-tree.txt'
        'workers/job-metadata.txt'
        'hooks/mervlan-hooks.txt'
        'hooks/mervlan-cron.txt'
        'hooks/live-test-guard.txt'
        'logs/dmesg.txt'
        'logs/logread.txt'
        'logs/syslog-mervlan-filter.txt'
        'logs/mervlan-logs-tree.txt'
    )
    local -a remote_commands=(
        'printf "date="; date; printf "uptime="; uptime; printf "proc_uptime="; cat /proc/uptime 2>/dev/null || :; printf "uname="; uname -a'
        'printf "productid="; nvram get productid 2>/dev/null || :; printf "odmpid="; nvram get odmpid 2>/dev/null || :; printf "sw_mode="; nvram get sw_mode 2>/dev/null || :; printf "lan_ipaddr="; nvram get lan_ipaddr 2>/dev/null || :'
        'if [ -f /jffs/addons/mervlan/changelog.txt ]; then head -n 25 /jffs/addons/mervlan/changelog.txt; else echo "MISSING /jffs/addons/mervlan/changelog.txt"; fi'
        'df -h 2>&1; printf "\n--- mounts ---\n"; mount 2>&1'
        'for f in /jffs/addons/mervlan/settings/settings.json /www/user/mervlan/settings/settings.json /jffs/addons/custom_settings.txt; do echo "=== $f ==="; if [ -f "$f" ]; then if type md5sum >/dev/null 2>&1; then md5sum "$f" 2>/dev/null || :; fi; if type openssl >/dev/null 2>&1; then openssl dgst -sha256 "$f" 2>/dev/null || :; fi; ls -l "$f" 2>/dev/null || :; else echo MISSING; fi; done'
        'if [ -f /jffs/addons/custom_settings.txt ]; then grep "^vlanmgr_" /jffs/addons/custom_settings.txt 2>/dev/null || :; else echo "MISSING /jffs/addons/custom_settings.txt"; fi'
        'ls -ld /www/user/mervlan /www/user/mervlan/settings /www/user/mervlan/settings/settings.json 2>&1 || :'
        'ps w 2>&1 || ps 2>&1 || :'
        'cru l 2>&1 || :'
        'cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo UNAVAILABLE'
        'for p in /sys/class/net/*/brif/*; do [ -e "$p" ] || continue; br=${p%/brif/*}; printf "%s/%s\n" "${br##*/}" "${p##*/}"; done; :'
        'ifconfig -a 2>&1 || :'
        'if type ip >/dev/null 2>&1; then ip link show 2>&1; else echo "ip command unavailable"; fi'
        'if type ip >/dev/null 2>&1; then ip addr show 2>&1; else echo "ip command unavailable"; fi'
        'if type ip >/dev/null 2>&1; then ip route show 2>&1; else route -n 2>&1 || :; fi'
        'brctl show 2>&1 || :'
        'if type bridge >/dev/null 2>&1; then bridge vlan show 2>&1 || :; else echo "bridge command unavailable"; fi'
        'if [ -f /proc/net/vlan/config ]; then cat /proc/net/vlan/config; else echo "MISSING /proc/net/vlan/config"; fi'
        'arp -an 2>&1 || :'
        'if type robocfg >/dev/null 2>&1; then robocfg show 2>&1 || :; else echo "robocfg unavailable"; fi'
        'for p in /sys/class/net/*; do [ -d "$p" ] || continue; iface=${p##*/}; printf "%s\t" "$iface"; if [ -r "$p/address" ]; then cat "$p/address" 2>/dev/null || echo UNREADABLE; else echo NO_ADDRESS; fi; done'
        'for p in /sys/class/net/*; do [ -d "$p" ] || continue; [ -r "$p/address" ] || continue; iface=${p##*/}; mac=$(cat "$p/address" 2>/dev/null | tr "A-F" "a-f"); case "$mac" in [0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]:[0-9a-f][0-9a-f]) ;; *) continue ;; esac; first=${mac%%:*}; rest=${mac#*:}; val=$((0x$first ^ 2)); pair=$(printf "%02x:%s" "$val" "$rest" 2>/dev/null || printf "UNAVAILABLE"); printf "%s\t%s\t%s\n" "$iface" "$mac" "$pair"; done'
        'if type wl >/dev/null 2>&1; then found=0; for p in /sys/class/net/wl*; do [ -d "$p" ] || continue; found=1; iface=${p##*/}; echo "=== $iface ==="; printf "sysfs_mac="; cat "$p/address" 2>/dev/null || echo UNAVAILABLE; echo "--- status ---"; wl -i "$iface" status 2>&1 || :; echo "--- assoclist ---"; wl -i "$iface" assoclist 2>&1 || :; echo; done; [ "$found" -eq 1 ] || echo "NO wl* interfaces"; else echo "wl command unavailable"; fi'
        'if type brctl >/dev/null 2>&1; then found=0; for p in /sys/class/net/*; do [ -d "$p/bridge" ] || continue; found=1; br=${p##*/}; echo "=== $br ==="; brctl showmacs "$br" 2>&1 || :; echo; done; [ "$found" -eq 1 ] || echo "NO bridge interfaces"; else echo "brctl unavailable"; fi'
        'if type ebtables >/dev/null 2>&1; then for chain in MERV_MAC MERV_DHCP_HOLD; do echo "=== $chain ==="; ebtables -L "$chain" --Lc 2>&1; rc=$?; echo "rc=$rc"; echo; done; else echo "ebtables unavailable"; fi'
        'root=/tmp/mervlan_tmp/locks; echo "=== $root/dhcp_hold ==="; if [ -d "$root/dhcp_hold" ]; then find "$root/dhcp_hold" -print 2>/dev/null || :; find "$root/dhcp_hold" -type f -print 2>/dev/null | while IFS= read -r f; do echo "=== $f ==="; cat "$f" 2>/dev/null || :; echo; done; else echo "ABSENT $root/dhcp_hold"; fi; echo "=== boot/dhcp marker files ==="; found=0; for f in "$root"/merv_boot_shield* "$root"/merv_dhcp_hold.active; do [ -e "$f" ] || continue; found=1; ls -ld "$f" 2>/dev/null || :; if [ -f "$f" ]; then cat "$f" 2>/dev/null || :; fi; echo; done; [ "$found" -eq 1 ] || echo NONE'
        'if type ebtables >/dev/null 2>&1; then ebtables -L 2>&1 || :; else echo "ebtables unavailable"; fi'
        'if type ebtables >/dev/null 2>&1; then ebtables -L MERV_QT 2>&1; rc=$?; echo "rc=$rc"; else echo "ebtables unavailable"; fi'
        'if type ebtables >/dev/null 2>&1; then ebtables -L MERV_MAC 2>&1; rc=$?; echo "rc=$rc"; else echo "ebtables unavailable"; fi'
        'if type ebtables >/dev/null 2>&1; then ebtables -L MERV_DHCP_HOLD 2>&1; rc=$?; echo "rc=$rc"; else echo "ebtables unavailable"; fi'
        'if type iptables >/dev/null 2>&1; then iptables -S 2>&1 || :; else echo "iptables unavailable"; fi'
        'root=/tmp/mervlan_tmp/locks; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "MISSING $root"; fi'
        'root=/tmp/mervlan_tmp/locks; if [ -d "$root" ]; then find "$root" -type f -print 2>/dev/null | while IFS= read -r f; do echo "=== $f ==="; cat "$f" 2>/dev/null || :; echo; done; else echo "MISSING $root"; fi'
        'root=/jffs/addons/mervlan_state; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "MISSING $root"; fi'
        'for f in /jffs/addons/mervlan_state/settings_reconcile.state /jffs/addons/mervlan_state/node_reconcile.pending /jffs/addons/mervlan_state/update.journal /jffs/addons/mervlan_state/update.quiesce; do echo "=== $f ==="; if [ -f "$f" ]; then cat "$f" 2>/dev/null || :; else echo ABSENT; fi; done'
        'root=/jffs/addons/mervlan_state; if [ -d "$root" ]; then find "$root" -type f -print 2>/dev/null | grep -Ei "recover|quiesce|journal|reconcile|maintenance" || :; else echo "MISSING $root"; fi'
        'root=/tmp/mervlan_tmp/node_jobs; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "MISSING $root"; fi'
        'root=/tmp/mervlan_tmp/results; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "MISSING $root"; fi'
        'root=/tmp/mervlan_tmp/progress; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "MISSING $root"; fi'
        'for root in /tmp/mervlan_tmp/node_jobs /tmp/mervlan_tmp/results/node_runs; do if [ -d "$root" ]; then find "$root" -type f -print 2>/dev/null | while IFS= read -r f; do echo "=== $f ==="; wc -c "$f" 2>/dev/null || :; case "$f" in *.log) echo "[log content collected separately when available]" ;; *) cat "$f" 2>/dev/null || : ;; esac; echo; done; fi; done'
        'for f in /jffs/scripts/services-start /jffs/scripts/service-event; do echo "=== $f ==="; if [ -f "$f" ]; then ls -l "$f"; grep -n -i "mervlan" "$f" 2>/dev/null || :; else echo ABSENT; fi; done'
        'cru l 2>&1 | grep -i "mervlan" || :'
        'root=/tmp/mervlan_tmp/live_test_guard; if [ -d "$root" ]; then find "$root" -print 2>/dev/null; else echo "ABSENT $root"; fi; cru l 2>&1 | grep -i "MerVLANLiveTestGuard" || :'
        'dmesg 2>&1 || :'
        'if type logread >/dev/null 2>&1; then logread 2>&1 || :; else echo "logread unavailable"; fi'
        'for f in /tmp/syslog.log-1 /tmp/syslog.log; do if [ -f "$f" ]; then echo "=== $f ==="; grep -Ei "mervlan|vlanmgr|merv_qt|merv_mac|merv_dhcp_hold" "$f" 2>/dev/null || :; fi; done'
        'root=/tmp/mervlan_tmp/logs; if [ -d "$root" ]; then find "$root" -type f -print 2>/dev/null | while IFS= read -r f; do ls -l "$f" 2>/dev/null || :; done; else echo "MISSING $root"; fi'
    )

    local -a exact_files_remote=(
        '/jffs/addons/mervlan/settings/settings.json'
        '/www/user/mervlan/settings/settings.json'
        '/tmp/mervlan_tmp/logs/vlan_manager.log'
        '/tmp/mervlan_tmp/logs/cli_output.log'
        '/tmp/mervlan_tmp/logs/boot_wrap.log'
        '/tmp/syslog.log'
        '/tmp/syslog.log-1'
        '/tmp/mervlan_tmp/mac_shield.db'
        '/jffs/addons/mervlan/tmp/mac_shield.db'
        '/jffs/addons/mervlan/tmp/mac_shield_override.db'
        '/jffs/addons/mervlan_state/settings_reconcile.state'
        '/jffs/addons/mervlan_state/node_reconcile.pending'
        '/jffs/addons/mervlan_state/update.journal'
        '/jffs/addons/mervlan_state/update.quiesce'
    )
    local -a exact_files_local=(
        'raw/settings.json'
        'raw/public-settings.json'
        'logs/vlan_manager.log'
        'logs/cli_output.log'
        'logs/boot_wrap.log'
        'logs/syslog.log'
        'logs/syslog.log-1'
        'raw/mac_shield-active.db'
        'raw/mac_shield.db'
        'raw/mac_shield_override.db'
        'raw/state/settings_reconcile.state'
        'raw/state/node_reconcile.pending'
        'raw/state/update.journal'
        'raw/state/update.quiesce'
    )
    local -a exact_dirs_remote=(
        '/tmp/mervlan_tmp/logs'
        '/tmp/mervlan_tmp/results'
        '/tmp/mervlan_tmp/node_jobs'
        '/tmp/mervlan_tmp/progress'
        '/tmp/mervlan_tmp/client_collection'
        '/tmp/mervlan_tmp/live_test_guard'
    )
    local -a exact_dirs_local_parent=(raw raw raw raw raw raw)

    printf '\nMerVLAN read-only collection agent v%s\n' "$SCRIPT_VERSION"
    printf 'Mode:    %s\nCapture: %s\nOutput:  %s\n\n' "$mode" "$capture_name" "$capture_root"

    for role in "${ROUTER_ROLES[@]}"; do
        TRANSPORT_LOST=no
        router_root="$capture_root/$role"
        mkdir -p -- "$router_root" || return 2
        mervlan_write_text "$router_root/connection.txt" \
            "role=$role" \
            "host=$host" \
            "ssh_port=$port" \
            'private_key_contents_collected=no'

        printf '[%s] Checking SSH...\n' "$role"
        temp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mervlan-collection.XXXXXX") || return 2
        ssh_run_script "$target" 'printf "__MERVLAN_COLLECTION_OK__\n"' "$temp_dir/stdout" "$temp_dir/stderr"
        rc=$SSH_RESULT_RC
        write_ssh_result "$router_root/ssh-probe.txt" "$temp_dir/stdout" "$temp_dir/stderr"
        probe_text=$(cat -- "$temp_dir/stdout")
        rm -f -- "$temp_dir/stdout" "$temp_dir/stderr"
        rmdir -- "$temp_dir" 2>/dev/null || true

        if ((rc != 0)) || [[ $probe_text != *__MERVLAN_COLLECTION_OK__* ]]; then
            add_collection_error "$role" 'SSH-PROBE' 'Could not establish read-only SSH session.'
            FAILED_ROUTERS+=("$role")
            continue
        fi

        printf '[%s] SSH OK. Capturing state...\n' "$role"
        for index in "${!remote_paths[@]}"; do
            [[ $TRANSPORT_LOST == no ]] || break
            relative_path=${remote_paths[$index]}
            command_text=${remote_commands[$index]}
            invoke_ssh_capture "$role" "$router_root" "$target" "$relative_path" "$command_text" || add_collection_error "$role" LOCAL "Capture step could not complete."
        done

        printf '[%s] Downloading exact files...\n' "$role"
        for index in "${!exact_files_remote[@]}"; do
            [[ $TRANSPORT_LOST == no ]] || break
            copy_remote_file "$role" "$target" "${exact_files_remote[$index]}" "$router_root/${exact_files_local[$index]}" || add_collection_error "$role" LOCAL "Capture step could not complete."
        done

        printf '[%s] Downloading transient evidence trees...\n' "$role"
        for index in "${!exact_dirs_remote[@]}"; do
            [[ $TRANSPORT_LOST == no ]] || break
            copy_remote_directory "$role" "$target" "${exact_dirs_remote[$index]}" "$router_root/${exact_dirs_local_parent[$index]}" || add_collection_error "$role" LOCAL "Capture step could not complete."
        done

        if [[ $TRANSPORT_LOST == yes ]]; then
            add_collection_error "$role" TRANSPORT 'Stopped remaining capture steps after transport loss.'
        fi
        if ((${#COLLECTION_ERROR_ROLE[@]} == 0)); then
            SUCCESSFUL_ROUTERS+=("$role")
        else
            FAILED_ROUTERS+=("$role")
        fi
        printf '[%s] Capture complete.\n' "$role"
    done

    write_manifest "$capture_root" "$mode" "$capture_name" "$timestamp" || {
        printf '[ERROR] Could not write the capture manifest.\n' >&2
        return 2
    }

    printf '\nCapture complete.\nEvidence folder:\n  %s\n\n' "$capture_root"
    printf 'Router mutations performed by collector: NONE\n'
    printf 'Private-key contents collected: NO\n\n'

    if ((${#COLLECTION_ERROR_ROLE[@]} > 0 || ${#FAILED_ROUTERS[@]} > 0)); then
        printf 'Collection completed with warnings/errors. Review manifest.json.\n' >&2
        return 2
    fi
    printf 'Collection completed successfully.\n'
    return 0
}

main "$@"
exit $?
