#!/bin/sh
# ebtables_interceptor.sh
# This captures EVERY ebtables command the system runs behind the scenes.

LOG_DIR="/tmp/mervlan_tmp/logs"
LOG="$LOG_DIR/ebtables_calls.log"
REAL_EBT="/tmp/ebtables.real"

mkdir -p "$LOG_DIR"
> "$LOG"

# 1. Back up the real binary to a safe location in /tmp
if [ ! -f "$REAL_EBT" ]; then
    cp /usr/sbin/ebtables "$REAL_EBT"
    chmod +x "$REAL_EBT"
fi

# 2. Create the spy wrapper
# Using /proc/uptime for millisecond-accurate timestamps
cat << 'EOF' > /tmp/ebtables_fake.sh
#!/bin/sh
UPTIME=$(awk '{print $1}' /proc/uptime)
echo "[$UPTIME] ebtables $*" >> /tmp/mervlan_tmp/logs/ebtables_calls.log

# Pass execution to the real binary
exec /tmp/ebtables.real "$@"
EOF

chmod +x /tmp/ebtables_fake.sh

# 3. Hijack the system binary
mount -o bind /tmp/ebtables_fake.sh /usr/sbin/ebtables

echo "=== Ebtables Interceptor Active ==="
echo "Run your restart_wireless test now."
echo "View logs: cat $LOG"
echo "To remove the interceptor run: umount /usr/sbin/ebtables"
