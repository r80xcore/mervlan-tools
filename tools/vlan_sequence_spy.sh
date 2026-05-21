#!/bin/sh
# vlan_sequence_spy.sh (Upgraded)

LOG_DIR="/tmp/mervlan_tmp/logs"
LOG="$LOG_DIR/vlan_sequence_spy.log"
MAX_SECONDS=240
mkdir -p "$LOG_DIR"
> "$LOG"

log_ts() {
  # Using uptime for higher precision
  printf '%s %s\n' "$(awk '{print $1}' /proc/uptime)" "$*" >> "$LOG"
}

ebtables_state() {
  # Count how many times MERV_QT is referenced in FORWARD, and total rules in MERV_QT
  fwd_jumps=$(ebtables -t filter -L FORWARD 2>/dev/null | grep -c 'MERV_QT')
  merv_rules=$(ebtables -t filter -L MERV_QT 2>/dev/null | grep -c '^-')
  echo "Jumps:$fwd_jumps Rules:$merv_rules"
}

br0_wl_members() {
  ls /sys/class/net/br0/brif/ 2>/dev/null | grep '^wl\.' | tr '\n' ' '
}

vlan_br_wl_members() {
  for br in /sys/class/net/br[1-9]*/brif; do
    [ -d "$br" ] || continue
    ls "$br" 2>/dev/null | grep '^wl\.' | while read iface; do
      printf '%s:%s ' "${br%/brif}" "$iface"
    done
  done
}

wl_iface_state() {
  for iface_path in /sys/class/net/wl*.*; do
    [ -e "$iface_path" ] || continue
    iface="${iface_path##*/}"
    flags=$(cat "$iface_path/flags" 2>/dev/null || echo "?")
    printf '%s=%s ' "$iface" "$flags"
  done
}

rc_queue() {
  cat /tmp/rc_service 2>/dev/null || echo "(empty)"
}

prev_ebt=""
prev_br0_wl=""
prev_vlan_wl=""
prev_wl_state=""

log_ts "=== SPY START (Timeout: ${MAX_SECONDS}s) ==="
END_TIME=$(($(date +%s) + MAX_SECONDS))

while [ "$(date +%s)" -lt "$END_TIME" ]; do
  ebt=$(ebtables_state)
  br0_wl=$(br0_wl_members)
  vlan_wl=$(vlan_br_wl_members)
  wl_st=$(wl_iface_state)
  rc=$(rc_queue)

  if [ "$ebt" != "$prev_ebt" ] || \
     [ "$br0_wl" != "$prev_br0_wl" ] || \
     [ "$vlan_wl" != "$prev_vlan_wl" ] || \
     [ "$wl_st" != "$prev_wl_state" ]; then

    log_ts "---"
    log_ts "ebtables state : $ebt"
    log_ts "wl in br0      : ${br0_wl:-none}"
    log_ts "wl in VLAN brs : ${vlan_wl:-none}"
    log_ts "wl iface flags : ${wl_st:-none}"
    log_ts "rc_service     : $rc"

    prev_ebt="$ebt"
    prev_br0_wl="$br0_wl"
    prev_vlan_wl="$vlan_wl"
    prev_wl_state="$wl_st"
  fi

  sleep 1
done

log_ts "=== SPY STOP ==="
