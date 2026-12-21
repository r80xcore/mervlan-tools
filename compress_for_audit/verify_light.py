#!/usr/bin/env python3
"""Independent Light selection via Git ls-files, then exact ZIP/hash comparison.

This does not reuse the packager's directory walker or manifest as the expected
inventory. Shared descriptor helpers only enforce no-follow source reads.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

import audit_zip


# Presence is checked independently of policy selection, so policy drift cannot
# silently remove accepted RC2 libraries, tests, reports, or source manifests.
RC2_ANCHORS = (
    'functions/update_child_bootstrap.sh', 'settings/lib_operation_owner.sh',
    'settings/lib_update_source_pin.sh', 'settings/lib_update_bootstrap.sh',
    'settings/lib_update_state.sh',
) + tuple('dev-tools/tests/local/' + name for name in (
    'operation_owner_a3_test.py', 'update_source_pin_s6_test.py',
    'update_bootstrap_s7_test.py', 'update_s7_child_lifetime_test.py',
    'update_application_source_s10_test.py', 'update_bootstrap_s10_generation_test.py',
    'update_journal_a3_s11_test.py', 'update_s11_generation_test.py',
    'update_probe_s12_p1_test.py', 'update_probe_s12_p1_source_test.py',
    'update_s12_p1_generation_test.py',
)) + tuple('dev-tools/experiments/' + area + '/' + name
           for area in ('rc2-i1-s1', 'rc2-i1-s4', 'rc2-i1-s8', 'rc2-i1-s9',
                        'rc2-i1-s10', 'rc2-i1-s11', 'rc2-i1-s12',
                        'rc2-i1-s12-l1', 'rc2-i1-s12-p1')
           for name in ('REPORT.md', 'QC_HANDOFF.md', 'VALIDATION.md',
                        'application-source.sha256', 'final-source.sha256',
                        'source-identities.json', 'SOURCE_SHA256.txt', 'FINAL_SHA256.txt'))


def verify(root, output, *, extra_exclusions=(), privacy='private'):
    if privacy not in ('private','shareable') or (privacy=='shareable' and audit_zip.PROFILE not in extra_exclusions):
        raise audit_zip.AuditError('Invalid independent privacy selection')
    extra_exclusions = tuple(sorted(set(extra_exclusions)))
    for item in extra_exclusions: audit_zip.safe_name(item)
    root = Path(os.path.abspath(root))
    policy = Path(__file__).with_name('light.gitignore')
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_OPTIONAL_LOCKS='0')
    with tempfile.TemporaryDirectory(prefix='audit-verify-') as temp:
        env['GIT_INDEX_FILE'] = temp + '/empty-index'
        raw = subprocess.check_output(['git', '-C', str(root), 'ls-files', '--others', '-z',
                                       '--exclude-from=' + str(policy)], env=env)
    expected = {os.fsdecode(p) for p in raw.split(b'\0') if p}
    # Derive membership independently from Git and explicitly selected local policy,
    # never from exclusions claimed by the archive being verified.
    expected = {p for p in expected if not any(p == item or p.startswith(item + '/') for item in extra_exclusions)}
    # Safety policy must already exclude these, rather than verifier filtering them.
    if any(audit_zip.blocked(p) for p in expected):
        raise audit_zip.AuditError('Policy selected a mandatory exclusion')
    prefix = root.name + '/'
    root_fd = audit_zip.open_directory(root)
    try:
        for path in RC2_ANCHORS:
            try:
                with audit_zip.open_source(root_fd, path):
                    pass
            except FileNotFoundError:
                continue
            if path not in expected:
                raise audit_zip.AuditError('Present RC2 source omitted by policy: ' + ascii(path))
        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            actual = set(names)
            required = {prefix + p for p in expected} | {prefix + audit_zip.MANIFEST}
            if len(names) != len(actual) or actual != required:
                missing = sorted(required - actual)
                extra = sorted(actual - required)
                raise audit_zip.AuditError('Independent inventory mismatch: ' +
                                          ascii({'missing': missing, 'extra': extra}))
            manifest = json.loads(archive.read(prefix + audit_zip.MANIFEST))
            if manifest.get('privacy','private') != privacy:
                raise audit_zip.AuditError('Archive privacy policy mismatch')
            if extra_exclusions or privacy != 'private' or 'exclusion_sha256' in manifest:
                if manifest.get('exclusion_sha256') != audit_zip.exclusion_digest(extra_exclusions):
                    raise audit_zip.AuditError('Archive exclusion identity mismatch')
            if set(manifest['files']) != expected:
                raise audit_zip.AuditError('Manifest inventory mismatch')
            if manifest['policy_sha256'] != hashlib.sha256(policy.read_bytes()).hexdigest():
                raise audit_zip.AuditError('Policy identity mismatch')
            for path in sorted(expected):
                audit_zip.safe_name(path)
                with audit_zip.open_source(root_fd, path) as fd:
                    digest = hashlib.sha256()
                    size = 0
                    while True:
                        chunk = os.read(fd, 1024 * 1024)
                        if not chunk:
                            break
                        digest.update(chunk)
                        size += len(chunk)
                data = archive.read(prefix + path)
                record = {'sha256': digest.hexdigest(), 'bytes': size}
                if (hashlib.sha256(data).hexdigest() != record['sha256'] or
                        len(data) != size or manifest['files'][path] != record):
                    raise audit_zip.AuditError('Independent byte check failed: ' + ascii(path))
            if not set(audit_zip.REQUIRED) <= expected:
                raise audit_zip.AuditError('Required entrypoints absent')
    finally:
        os.close(root_fd)
    tracked = set(os.fsdecode(p) for p in audit_zip.git(root, 'ls-files', '-z').split(b'\0') if p)
    data = b''.join(os.fsencode(p) + b'\0' for p in sorted(expected))
    ignored = set(os.fsdecode(p) for p in audit_zip.git(root, 'check-ignore', '--no-index',
                                                      '-z', '--stdin', input=data).split(b'\0') if p)
    return {'completeness': 'PASS', 'files': len(expected),
            'selected_tracked': len(expected & tracked),
            'selected_untracked': len(expected - tracked),
            'selected_matching_repository_ignores': len(ignored),
            'tracked_excluded': sorted(tracked - expected),
            'current_source_checks': sorted(p for p in expected if
                ('s12_p1' in p or 's12-p1/' in p or p in (
                    'settings/lib_operation_owner.sh', 'settings/lib_update_source_pin.sh',
                    'settings/lib_update_bootstrap.sh', 'functions/update_child_bootstrap.sh',
                    'settings/lib_update_state.sh')))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('archive')
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.root, args.archive), sort_keys=True, ensure_ascii=True))
    except (audit_zip.AuditError, OSError, ValueError, KeyError, zipfile.BadZipFile,
            subprocess.CalledProcessError) as exc:
        parser.exit(1, '[ERROR] Independent verification failed: ' + ascii(str(exc)) + '\n')
