"""Reviewed documentation previews and private fixture copies."""

import io
import os
import re
import stat
import tempfile
import zipfile

from . import core
from .deployment import digest, encode, regular

DOC_LIMIT = 256 * 1024
BRANCH = r'[A-Za-z0-9][A-Za-z0-9._/-]{0,39}'
README_INSTALL = '<h2 id="install">Install <sub><sup><a href="#index">. . . [back to index]</a></sup></sub></h2>'
INSTALL_COMMAND = '    "https://raw.githubusercontent.com/r80xcore/mervlan/refs/heads/$BRANCH/install.sh" \\'
REPAIR_COMMAND = '            -o - "https://raw.githubusercontent.com/r80xcore/mervlan/$BRANCH/functions/update_mervlan_repair.sh"'
UPDATE_COMMAND = '/bin/sh /jffs/addons/mervlan/functions/update_mervlan.sh \\'
TARBALL = 'https://codeload.github.com/r80xcore/mervlan/tar.gz/refs/heads/{branch}'
TARBALL_LINES = (
    f'   Invoke-WebRequest -Uri "{TARBALL}" -OutFile "$HOME\\Downloads\\mervlan-local.tar.gz"',
    f'   curl -fL --retry 3 "{TARBALL}" -o "$HOME/Downloads/mervlan-local.tar.gz"',
)

# A section must occur once outside fenced code. Each target is a whole
# known line within that section, optionally in a fence with the given command.
TARGETS = {
    'README.md': {
        README_INSTALL: (
            ('BRANCH={branch}', INSTALL_COMMAND),
            ('For directed pre-release testing, change `BRANCH={branch}` in the installation command to the requested branch name. Select **Custom branch (advanced)** in the installer and enter the same branch name when prompted. Custom branches must contain a compatible MerVLAN installer and support files.', None),
        ),
    },
    'docs/HELP.md': {
        '#### Install': (('BRANCH={branch}', INSTALL_COMMAND),),
        '#### Install from a Local Tarball': (
            ('deliberately want an offline installation. Download the `{branch}` branch archive', None),
            *((line, line) for line in TARBALL_LINES),
        ),
        '#### Update': (
            ('The examples explicitly select `{branch}` for v0.53.29-dev. The updater defaults to `main` when no source is supplied. For directed testing, set `BRANCH` to the supplied compatible source.', None),
        ),
        '##### Ordinary Update (Repair OFF)': (('BRANCH={branch}', UPDATE_COMMAND),),
        '##### Integrated Repair + Update': (('BRANCH={branch}', UPDATE_COMMAND),),
        '##### Update from a Local Tarball': (
            ('Download the `{branch}` branch archive for v0.53.29-dev. For a directed test,', None),
            *((line, line) for line in TARBALL_LINES),
        ),
        '##### Standalone Repair': (('BRANCH={branch}', REPAIR_COMMAND),),
        '##### Emergency Repair followed by ordinary Update': (('BRANCH={branch}', REPAIR_COMMAND),),
    },
}


def validate_branch(branch):
    if (not isinstance(branch, str) or not re.fullmatch(BRANCH, branch)
            or '..' in branch or branch.endswith('.') or branch.startswith('refs/')
            or any(not part or part.startswith('.') or part.endswith('.lock') for part in branch.split('/'))
            or re.fullmatch(r'[0-9a-fA-F]{40}', branch)):
        raise core.Refusal('Use a branch name of up to 40 safe characters, such as test/rc3.')
    return branch


def document_lines(text):
    """Identify headings and complete backtick or tilde fences."""
    lines = io.StringIO(text, newline="\n").readlines()
    headings, fences = [], {}
    opened = None
    for index, line in enumerate(lines):
        value = line.rstrip('\r\n')
        marker = re.fullmatch(r' {0,3}(`{3,}|~{3,})(.*)', value)
        if opened is not None:
            start, token = opened
            if (marker and marker[1][0] == token[0] and len(marker[1]) >= len(token)
                    and not marker[2].strip()):
                fences.update(dict.fromkeys(range(start + 1, index), (start + 1, index)))
                opened = None
        elif marker:
            opened = (index, marker[1])
        elif value.startswith('<h2 ') or re.match(r'^#{1,6} ', value):
            headings.append((index, value))
    if opened is not None:
        raise core.Refusal('Documentation contains an unclosed code fence.')
    return lines, headings, fences


def branch_pattern(template):
    return re.compile(re.escape(template).replace(re.escape('{branch}'), f'({BRANCH})'))


def rewrite(relative, original, branch):
    try:
        text = original.decode('utf-8')
    except UnicodeError as exc:
        raise core.Refusal(f'{relative} must contain UTF-8 documentation.') from exc
    lines, headings, fences = document_lines(text)
    plain = [line.rstrip('\r\n') for line in lines]
    if any('Switch to <code>' in line for line in plain):
        return development_examples(relative, lines, fences, branch)
    source_branches, changed_lines = set(), []
    for heading, targets in TARGETS[relative].items():
        positions = [position for position, (_, name) in enumerate(headings) if name == heading]
        if len(positions) != 1:
            raise core.Refusal(f'{relative} requires exactly one {heading} section.')
        position = positions[0]
        start = headings[position][0] + 1
        stop = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        for template, command in targets:
            pattern = branch_pattern(template)
            matches = []
            for index in range(start, stop):
                match = pattern.fullmatch(plain[index])
                if match is None:
                    continue
                fence = fences.get(index)
                if command is None and fence is None:
                    matches.append((index, match))
                elif command is not None and fence and fence[0] >= start and fence[1] <= stop:
                    anchor = branch_pattern(command)
                    if sum(bool(anchor.fullmatch(line)) for line in plain[fence[0]:fence[1]]) == 1:
                        matches.append((index, match))
            if len(matches) != 1:
                raise core.Refusal(f'{relative} has a missing or ambiguous branch reference in {heading}.')
            index, match = matches[0]
            source_branches.add(validate_branch(match[1]))
            if match[1] != branch:
                candidate = lines[index][:match.start(1)] + branch + lines[index][match.end(1):]
                changed_lines.append((index, lines[index], candidate))
                lines[index] = candidate
    return ''.join(lines).encode('utf-8'), source_branches, sorted(changed_lines)


def unified_diff(relative, changes):
    if not changes:
        return ''
    rows = [f'--- a/{relative}\n', f'+++ b/{relative}\n']
    for index, before, after in changes:
        rows.append(f'@@ -{index + 1} +{index + 1} @@\n')
        for prefix, line in (('-', before), ('+', after)):
            rows.append(prefix + line)
            if not line.endswith('\n'):
                rows.append('\n\\ No newline at end of file\n')
    return ''.join(rows)


def prepare(root, branch):
    branch = validate_branch(branch)
    checkout = core.repo_info(root)
    tracked, _ = core.git(root, 'ls-files', '-z', '--', *TARGETS)
    if set(tracked.rstrip('\0').split('\0')) != set(TARGETS):
        raise core.Refusal('Both reviewed documentation paths must be tracked in the selected checkout.')
    originals, replacements, source_branches = {}, {}, set()
    diffs = []
    for relative in TARGETS:
        try:
            _, original = regular(root, relative, DOC_LIMIT)
        except OSError as exc:
            raise core.Refusal(f'Cannot safely read {relative}.') from exc
        replacement, found, changes = rewrite(relative, original, branch)
        originals[relative], replacements[relative] = original, replacement
        source_branches.update(found)
        # Zero context keeps the companion response limited to allowlisted lines.
        diffs.append(unified_diff(relative, changes))
    if checkout != core.repo_info(root):
        raise core.Refusal('Checkout identity changed while reading documentation.')
    if len(source_branches) != 1:
        raise core.Refusal('The reviewed documentation examples use different source branches.')
    if source_branches == {'main'} and branch != 'main':
        raise core.Refusal('Only stable main examples were found. No development examples to retarget.')
    identity = {'checkout': checkout, 'source_branch': source_branches.pop(), 'branch': branch,
                'files': {name: {'original_sha256': digest(originals[name]),
                                 'candidate_sha256': digest(replacements[name])}
                          for name in TARGETS}}
    diff = ''.join(diffs)
    review = {**identity, 'id': digest(encode(identity)), 'diff': diff,
              'status': 'preview' if diff else 'unchanged'}
    return review, replacements


def fixture_directory(config, root):
    data = core.path(config['data']) if config['data'] else core.default_data()
    folder = data / 'documentation-fixtures'
    if (folder.resolve() != folder or any(folder.is_relative_to(path) for path in (root, core.TOOLS))
            or any((parent / '.git').is_file() or (parent / '.git' / 'HEAD').exists()
                   for parent in (folder, *folder.parents))):
        raise core.Refusal('Documentation fixtures require private data outside source worktrees.')
    core.private_dir(data)
    return core.private_dir(folder)


def apply_fixture(config, root, branch, reviewed):
    review, replacements = prepare(root, branch)
    if review['id'] != reviewed:
        raise core.Refusal('Documentation review changed. Preview the exact checkout and branch again.')
    if review['status'] == 'unchanged':
        return review
    folder = fixture_directory(config, root)
    name = review['id'] + '.zip'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for relative, content in replacements.items():
            entry = zipfile.ZipInfo(relative)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, content)
    fixture = buffer.getvalue()
    status = 'fixture-created'
    with tempfile.NamedTemporaryFile(dir=folder, prefix='.docs-fixture-') as staged:
        staged.write(fixture)
        staged.flush()
        os.fsync(staged.fileno())
        # Recheck after staging so the exact reviewed originals still apply.
        if prepare(root, branch)[0]['id'] != reviewed:
            raise core.Refusal('Documentation review changed while preparing the fixture.')
        try:
            os.link(staged.name, folder / name)
        except FileExistsError:
            try:
                meta, existing = regular(folder, name, len(fixture))
            except OSError as exc:
                raise core.Refusal('Existing documentation fixture is unsafe.') from exc
            if meta['uid'] != os.getuid() or meta['mode'] != 0o600 or existing != fixture:
                raise core.Refusal('Existing documentation fixture differs and was preserved.')
            status = 'fixture-exists'
    return {**review, 'status': status, 'fixture': str(folder / name), 'fixture_sha256': digest(fixture)}


def development_examples(relative, lines, fences, branch):
    """Retarget expandable development examples only. Never rewrite stable blocks."""
    plain = [line.rstrip('\r\n') for line in lines]
    summary = '<summary>Switch to <code>dev</code> branch</summary>'
    starts = [i for i, line in enumerate(plain) if i not in fences and line.strip() == summary]
    expected = 1 if relative == 'README.md' else 10
    if len(starts) != expected:
        raise core.Refusal(f'{relative}: expected {expected} development examples, found {len(starts)}.')
    changes = []
    def replace(i, marker, value):
        before = lines[i]
        after = before.replace(marker, value, 1)
        if before != after:
            changes.append((i, before, after))
            lines[i] = after

    mapper = ('   mkdir -p /tmp/mervlan_tmp && /usr/sbin/curl -fsL --retry 3 '
              '"https://raw.githubusercontent.com/r80xcore/mervlan/dev/functions/device_support_mapper.sh" '
              '-o "/tmp/mervlan_tmp/device_support_mapper.sh" && chmod 0755 /tmp/mervlan_tmp/device_support_mapper.sh '
              '&& sh /tmp/mervlan_tmp/device_support_mapper.sh')
    # Only the surrounding guidance that names an expandable section changes.
    references = (
        '(or expand the `dev` section below for development builds). For a directed test,',
        'The examples select `main` (the default). Expand the `dev` section below each block to update from the development branch, or set `BRANCH` to the supplied compatible source for directed testing.',
        'Download the `main` branch archive (or expand the `dev` section below for',
        '> Set `BRANCH` to a trusted source containing the intended Repair engine. The examples use `main` (expand the `dev` section below for development builds). Legacy compatibility varies by installation and firmware. Repair refuses incompatible sources, unsafe runtime state and unresolved transactions. If refused, retain the diagnostics and resolve the reported problem before retrying.',
    )
    if relative == 'docs/HELP.md':
        for i, line in enumerate(plain):
            if i not in fences and line in references:
                replace(i, '`dev` section', f'`{branch}` section')
    for start in starts:
        if start == 0 or plain[start-1].strip() != '<details>':
            raise core.Refusal('Expected a development details block.')
        end = next((i for i in range(start+1, len(lines)) if i not in fences
                    and plain[i].strip() in ('</details>', '<details>')), None)
        if end is None or plain[end].strip() != '</details>':
            raise core.Refusal('Incomplete development example.')
        replace(start, '<code>dev</code>', f'<code>{branch}</code>')
        matches = []
        for i in range(start+1, end):
            if i not in fences:
                continue
            line = plain[i]
            if line == 'BRANCH=dev':
                a, b = fences[i]
                anchors = (INSTALL_COMMAND, UPDATE_COMMAND, REPAIR_COMMAND,
                           UPDATE_COMMAND.replace('update_mervlan.sh', 'update_mervlan_manager.sh'))
                if not any(anchor in plain[a:b] for anchor in anchors):
                    raise core.Refusal('Unknown development command.')
                matches.append('shell')
                replace(i, '=dev', '=' + branch)
            elif line in [t.format(branch='dev') for t in TARBALL_LINES]:
                matches.append('archive')
                replace(i, '/heads/dev"', '/heads/' + branch + '"')
            elif line == '   SOURCE_DIR=/tmp/mervlan_staging/mervlan-dev':
                matches.append('folder')
                replace(i, 'mervlan-dev', 'mervlan-' + branch.replace('/', '-'))
            elif line == mapper:
                matches.append('mapper')
                replace(i, '/dev/functions/', '/' + branch + '/functions/')
        if matches not in (['shell'], ['archive', 'archive'], ['folder'], ['mapper']):
            raise core.Refusal(f'{relative}: unrecognized development example at line {start+1}.')
    return ''.join(lines).encode(), {'dev'}, sorted(changes)
