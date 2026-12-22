"""Fixed SSH requests for deployment inspection and private scratch files."""
import re
import shlex
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from . import core, router_transport

FILE_LIMIT = 2 * 1024 * 1024
SCRATCH = '/tmp/mervlan-tools'
HEX = re.compile(r'[0-9a-f]{64}')
VERSION_TOKEN = r'v?[0-9]+(?:\.[0-9]+)+(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?'
PUBLIC = '/www/user/mervlan/index.html'
PUBLIC_PHYSICAL = '/tmp/var/wwwext/mervlan/index.html'
PROTECTION = {
    'linked-parent': 'A parent directory is a symbolic link.',
    'unavailable-parent': 'A parent directory is absent, inaccessible or not a directory.',
    'linked-file': 'The path is a symbolic link.',
    'hard-linked-file': 'The file has more than one hard link.',
    'unreadable-file': 'The path is not a readable regular file.',
    'size-limit': 'The file exceeds the inspection size limit.',
    'public-layout': 'The served WebUI does not resolve to an approved MerVLAN location.',
}

# MerVLAN's installer and portable JSON publication use numeric ls metadata.
METADATA = r'''
path_metadata() {
    native=$(stat -c '%s %a %u %g %h' "$1" 2>/dev/null) && {
        printf '%s\n' "$native"
        return
    }
    native=$(LC_ALL=C ls -lnd "$1" 2>/dev/null) || return 1
    printf '%s\n' "$native" | awk '
        NR == 1 && length($1) == 10 && $1 ~ /^[-d][r-][w-][xsS-][r-][w-][xsS-][r-][w-][xtT-]$/ &&
            $2 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ && $4 ~ /^[0-9]+$/ && $5 ~ /^[0-9]+$/ {
            special = 0
            bits = ""
            for (p = 2; p < 10; p += 3) {
                r = substr($1, p, 1)
                w = substr($1, p + 1, 1)
                x = substr($1, p + 2, 1)
                bits = bits ((r == "r" ? 4 : 0) + (w == "w" ? 2 : 0) + (x ~ /[xst]/ ? 1 : 0))
                if (x ~ /[sStT]/) special += (p == 2 ? 4 : (p == 5 ? 2 : 1))
            }
            row = $5 " " special bits " " $3 " " $4 " " $2
        }
        END { if (NR == 1 && row != "") print row; else exit 1 }
    '
}
'''

# Only the fixed public WebUI directory can resolve through an ASUS alias.
INSPECT = METADATA + r'''
protected_path() {
    if [ "$show_version" = version ]; then printf 'protected %s\n' "$1"
    else printf 'protected\n'; fi
}
inspect() {
    p=$1
    show_version=${2:-}
    physical=-
    if [ "$p" = /www/user/mervlan/index.html ]; then
        public_dir=$(readlink -f /www/user/mervlan 2>/dev/null) ||
            { protected_path public-layout; return; }
        case "$public_dir" in
            /www/user/mervlan|/tmp/var/wwwext/mervlan) ;;
            *) protected_path public-layout; return ;;
        esac
        p=$public_dir/index.html
        physical=$p
    fi
    parent=${p%/*}
    while [ -n "$parent" ] && [ "$parent" != . ]; do
        [ ! -L "$parent" ] || { protected_path linked-parent; return; }
        [ -d "$parent" ] && [ -r "$parent" ] && [ -x "$parent" ] ||
            { protected_path unavailable-parent; return; }
        parent=${parent%/*}
    done
    [ ! -L "$p" ] || { protected_path linked-file; return; }
    if [ ! -e "$p" ]; then
        if [ "$physical" = - ]; then echo absent
        else printf 'absent %s\n' "$physical"; fi
        return
    fi
    [ -f "$p" ] && [ -r "$p" ] || { protected_path unreadable-file; return; }
    m=$(path_metadata "$p") || m=''
    set -- $m
    if [ "$#" -eq 5 ]; then
        n=$1
        [ "$5" = 1 ] || { protected_path hard-linked-file; return; }
        shift
    else
        head -c 0 /dev/null >/dev/null 2>&1 || { echo unknown; return; }
        n=$(head -c 2097153 "$p" | wc -c) || { echo unknown; return; }
        set -- - - - -
    fi
    [ "$n" -le 2097152 ] || { protected_path size-limit; return; }
    h=$(openssl dgst -sha256 <"$p") || { echo unknown; return; }
    printf 'file %s %s %s %s %s %s' "$n" "${h##* }" "$1" "$2" "$3" "$4"
    case "$p:$show_version" in
      *.sh:version)
        v=$(head -c 8192 "$p" | awk '
          /^#/ {
            sub(/\r$/, "")
            if (!match($0, /(\|\|[[:blank:]]*version[[:blank:]]*(="[0-9]+(\.[0-9]+)+"|:[[:blank:]]*[0-9]+(\.[0-9]+)+([[:blank:]]|$))|, version [0-9]+(\.[0-9]+)+\.)/)) next
            s=substr($0,RSTART,RLENGTH)
            sub(/^[^0-9]*/, "", s)
            sub(/[".[:blank:]]$/, "", s)
            if (first != "" && s != first) { first=""; exit }
            first=s
          }
          END { if (first != "" && length(first) <= 32) print first }
        ')
        ;;
      *.html:version|*.css:version)
        name=${p##*/}
        case "$name" in
          *.html) opening='<!--'; closing='-->' ;;
          *.css) opening='/*'; closing='*/' ;;
        esac
        v=$(head -c 8192 "$p" | awk -v prefix="$opening $name version=\"" -v suffix="\" $closing" '
          {
            sub(/^[[:blank:]]*/, "")
            sub(/[[:blank:]\r]*$/, "")
            headlen=length(prefix)
            endpos=length($0)-length(suffix)+1
            if (substr($0,1,headlen) != prefix || substr($0,endpos) != suffix) next
            s=substr($0,headlen+1,endpos-headlen-1)
            if (s !~ /^v?[0-9]+(\.[0-9]+)+(-[A-Za-z0-9][A-Za-z0-9.-]*)?$/) next
            if (first != "" && s != first) { first=""; exit }
            first=s
          }
          END { if (first != "" && length(first) <= 32) print first }
        ')
        ;;
      *) v='' ;;
    esac
    [ -z "$v" ] || printf ' %s' "$v"
    [ "$physical" = - ] || printf ' %s' "$physical"
    printf '\n'
}
'''

# A router may have a non-sticky /tmp. Never use an absolute scratch path
# for a payload. Pin the directory as the working directory on each request
# and verify that directory itself before touching any private files.
SCRATCH_SETUP = METADATA + r'''
set -eu
scratch_fail() {
    printf 'scratch %s\n' "$1"
    exit 78
}
scratch_owned() {
    [ ! -L "$1" ] && [ -d "$1" ] || return 1
    owner_record=$(path_metadata "$1") || return 1
    set -- $owner_record
    [ "$#" = 5 ] && [ "${2#0} $3" = "700 $uid" ]
}
[ ! -L /tmp ] && [ -d /tmp ] || scratch_fail tmp-type
scratch_metadata=$(path_metadata /tmp) || scratch_fail tmp-metadata
set -- $scratch_metadata
[ "$#" = 5 ] || scratch_fail tmp-metadata
[ "$3" = 0 ] || scratch_fail tmp-owner
case "${2#0}" in 7[0-7][0-7]|17[0-7][0-7]) ;; *) scratch_fail tmp-mode;; esac
uid=$(awk '$1 == "Uid:" { if ($3 == $5 && $3 ~ /^[0-9]+$/) print $3 }' /proc/self/status) || scratch_fail uid
[ -n "$uid" ] || scratch_fail uid
scratch_enter() {
    root=/tmp/mervlan-tools
    if [ "$1" = create ] && [ ! -e "$root" ] && [ ! -L "$root" ]; then
        (umask 077; mkdir "$root") || [ -d "$root" ] || scratch_fail mkdir
    fi
    [ ! -L "$root" ] && [ -d "$root" ] || scratch_fail type
    cd -P "$root" || scratch_fail enter
    scratch_owned . || scratch_fail private
    [ ! -L "$root" ] && [ "$(readlink /proc/self/cwd)" = "$root" ] || scratch_fail cwd
}
'''

SCRATCH_GUARD = SCRATCH_SETUP + 'scratch_enter existing\n'

SCRATCH_ERRORS = {
    'tmp-type': '/tmp must be a real directory, not a link.',
    'tmp-metadata': 'Cannot read /tmp metadata with stat or numeric ls.',
    'tmp-owner': '/tmp is not owned by root.',
    'tmp-mode': 'Unexpected /tmp permissions. Expected 07xx or 17xx.',
    'uid': 'Cannot verify the effective router account in /proc/self/status.',
    'mkdir': 'Cannot create /tmp/mervlan-tools. Check router permissions and free space.',
    'type': '/tmp/mervlan-tools is missing, a link or not a directory.',
    'enter': 'Cannot enter /tmp/mervlan-tools.',
    'private': 'Cannot verify /tmp/mervlan-tools as owned by the SSH account with mode 0700.',
    'cwd': 'Scratch directory moved or readlink could not confirm /proc/self/cwd.',
    'space': 'Cannot determine available scratch space with df.',
    'run': 'Cannot create or verify the unique private stage directory.',
}


def scratch_error(output):
    reason = output.decode('ascii', errors='replace').strip()
    space = re.fullmatch(r'scratch space ([0-9]{1,16}) ([0-9]{1,16})', reason)
    if space:
        return f'Insufficient scratch space. {space[1]} KiB available, {space[2]} KiB required.'
    return SCRATCH_ERRORS.get(reason.removeprefix('scratch '), 'Router could not verify the private staging area.')


def access_path(path):
    if not path.startswith(SCRATCH + '/'):
        return path
    relative = path[len(SCRATCH) + 1:]
    if not re.fullmatch(r'stage-[0-9a-f]{32}/[0-9]+', relative):
        raise core.Refusal('Invalid tool-owned scratch path.')
    return './' + relative


def metadata(line):
    if line in ('protected', 'absent', 'unknown'):
        return {'state': line}
    fields = line.split()
    physical = fields.pop() if fields and fields[-1] in (PUBLIC, PUBLIC_PHYSICAL) else None
    if fields == ['absent'] and physical:
        return {'state': 'absent', 'physical_path': physical}
    if len(fields) == 2 and fields[0] == 'protected' and fields[1] in PROTECTION:
        return {'state': 'protected', 'reason': PROTECTION[fields[1]]}
    if len(fields) in (7, 8) and fields[0] == 'file' and HEX.fullmatch(fields[2]):
        _, size, sha, mode, uid, gid, links = fields[:7]
        if size.isascii() and size.isdecimal() and len(size) <= 7 and int(size) <= FILE_LIMIT:
            result = {'state': 'file', 'size': int(size), 'sha256': sha}
            if physical:
                result['physical_path'] = physical
            if (re.fullmatch(r'[0-7]{1,4}', mode)
                    and all(re.fullmatch(r'[0-9]{1,10}', value) for value in (uid, gid, links))):
                if links != '1':
                    return {'state': 'protected'}
                result.update(mode=int(mode, 8), uid=int(uid), gid=int(gid))
            if len(fields) == 8 and re.fullmatch(VERSION_TOKEN, fields[7]) and len(fields[7]) <= 32:
                result['version'] = fields[7]
            return result
    return {'state': 'unknown'}


def valid_run(run):
    return re.fullmatch(SCRATCH + r'/stage-[0-9a-f]{32}', run) is not None


class RouterFiles:
    def __init__(self, settings, role):
        self.settings = settings
        self.endpoint = router_transport.endpoint(settings, role)
        self.pin = router_transport.read_pin(self.endpoint)
        self.target = {**self.endpoint, 'user': settings['user'],
                       'fingerprint': self.pin['fingerprint'] if self.pin else None}
        self.owner = None

    def _request(self, script, data=None, limit=65536, refusal_code=None, *, seconds=25, isolated=False):
        if not self.pin or router_transport.read_pin(self.endpoint) != self.pin:
            raise OSError('Router trust is missing or changed.')
        with tempfile.TemporaryDirectory(prefix='mervlan-deploy-trust-') as folder:
            known = Path(folder) / 'known_hosts'
            router_transport.write_known(known, self.pin)
            args = [router_transport.executable('ssh'),
                    *router_transport.ssh_options(self.settings, self.pin, known), '-T',
                    '-p', str(self.endpoint['port']), '-l', self.settings['user'], self.endpoint['host']]
            if data is None:
                args.append('env -i PATH=/sbin:/bin:/usr/sbin:/usr/bin /bin/sh -s' if isolated else 'sh -s')
                data = script.encode('ascii')
            else:
                args.append('sh -c ' + shlex.quote(script))
            try:
                code, output, _ = router_transport.bounded(args, data, seconds=seconds, output_limit=limit)
            except (subprocess.TimeoutExpired, core.Refusal) as exc:
                raise OSError('Router response timed out or exceeded its limit.') from exc
        if code and code == refusal_code:
            raise core.Refusal('Scratch admission refused. ' + scratch_error(output))
        if code:
            raise OSError('Pinned router request did not complete successfully.')
        return output

    def inspect(self, destinations, include_versions=False):
        if not destinations:
            return {}
        try:
            suffix = ' version' if include_versions else ''
            paths = [access_path(p) for p in destinations]
            guard = SCRATCH_GUARD if any(p.startswith('./') for p in paths) else ''
            script = guard + INSPECT + '\n'.join('inspect ' + shlex.quote(p) + suffix for p in paths) + '\n'
            lines = self._request(script).decode('ascii').splitlines()
        except (OSError, UnicodeError):
            lines = []
        if len(lines) != len(destinations):
            return {p: {'state': 'unknown'} for p in destinations}
        return dict(zip(destinations, map(metadata, lines)))

    def read(self, path, expected):
        local_path = access_path(path)
        q = shlex.quote(local_path)
        guard = SCRATCH_GUARD if local_path != path else ""
        # Compare metadata on the router immediately before reading, and
        # verify exact bytes on the operational host even if the file races.
        script = guard + INSPECT + f'''
set -- $(inspect {q})
[ "$1" = file ] && [ "$2" = {expected['size']} ] &&
    [ "$3" = {shlex.quote(expected['sha256'])} ] || exit 1
'''
        if {'mode', 'uid', 'gid'} <= expected.keys():
            mode = expected['mode']
            script += (f'case "$4" in {mode:o}|{mode:04o}) ;; *) exit 1 ;; esac\n'
                       f'[ "$5 $6 $7" = "{expected["uid"]} {expected["gid"]} 1" ] || exit 1\n')
        physical = expected.get('physical_path')
        if physical:
            if path != PUBLIC or physical not in (PUBLIC, PUBLIC_PHYSICAL):
                raise core.Refusal('Invalid reviewed public WebUI destination.')
            script += f'[ "${{8:-}}" = {shlex.quote(physical)} ] || exit 1\n'
        script += f'head -c {expected["size"] + 1} {shlex.quote(physical or local_path)}\n'
        return self._request(script, limit=FILE_LIMIT + 2)

    def start_stage(self, run, size):
        if not valid_run(run):
            raise core.Refusal('Invalid tool-owned scratch destination.')
        self.owner = None
        required = (size + 1023) // 1024 + 128
        local_run = './' + PurePosixPath(run).name
        script = SCRATCH_SETUP + f'''
scratch_enter create
space=$(df -Pk . 2>/dev/null || df -k .) || scratch_fail space
available=$(printf '%s\\n' "$space" | awk 'NR > 1 && NF >= 5 && $(NF-1) ~ /^[0-9]+%$/ {{ print $(NF-2) }}') || scratch_fail space
case "$available" in ''|*[!0-9]*) scratch_fail space;; esac
[ "$available" -ge {required} ] || scratch_fail "space $available {required}"
umask 077
mkdir {local_run} || scratch_fail run
scratch_owned {local_run} || scratch_fail run
printf '%s\\n' "$uid"
'''
        owner = self._request(script, refusal_code=78).decode('ascii').strip()
        if not re.fullmatch(r'[0-9]{1,10}', owner):
            raise OSError('Scratch ownership could not be verified.')
        self.owner = int(owner)
        return run

    def stage_file(self, run, index, data):
        if not valid_run(run) or type(index) is not int or index < 0:
            raise core.Refusal('Invalid tool-owned scratch destination.')
        path = str(PurePosixPath(run) / str(index))
        script = SCRATCH_GUARD + f'''
scratch_owned ./{PurePosixPath(run).name} || scratch_fail run
umask 077
set -C
cat >{access_path(path)}
'''
        self._request(script, data, refusal_code=78)
        return path
