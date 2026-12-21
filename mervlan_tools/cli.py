"""Standard-library command line; Qt imported only for the GUI command."""
from . import app_log
import argparse
import json
import sys
from . import VERSION, core


def emit(data):
    print(json.dumps({'schema': 1, **data}, indent=2, ensure_ascii=True))


def interactive(repo=None,profile=None):
    if not sys.stdin.isatty():
        raise core.Refusal('Interactive menu requires a terminal. Use --help for direct commands.')
    while True:
        print('\nMerVLAN Tools / v' + VERSION + '\nNATIVE WORKSPACE\n'
              '1  Overview\n2  Configure paths\n3  Light audit ZIP\n4  Full diagnostic ZIP\n'
              '5  Complete folder backup (private)\n6  Verify Light archive\n7  Launch desktop GUI\n8  View/edit connection profile\n9  Create local SSH key\n10 List or delete selected audits\n11 ASUS router identity guide\n12 Router trust and diagnostics\n13 Create private profile template\n14 Review documentation branch\n15 Compare or stage mapped files\nQ  Quit')
        try:
            choice = input('Select: ').strip().lower()
        except EOFError:
            print()
            return 0
        if choice == 'q': return 0
        try:
            c = core.load_config()
            if choice == '1': emit(core.context(c,repo,profile))
            elif choice == '2':
                print('Blank keeps current setting; - clears an optional path.\nConfig file: ' + str(core.config_path()))
                for field in ('repo','profile_source','profile','key','data','archive_location','archive_dir'):
                    prompt = input(f'{field} [{c[field] or "automatic"}]: ').strip()
                    if prompt: c[field] = '' if prompt == '-' else prompt
                if input('Save private configuration? [y/N] ').lower() == 'y': emit(core.save_config(c))
            elif choice in ('3','4','5'):
                privacy='private' if choice=='5' or input('Include designated repository connection profile? [y/N] ').lower()=='y' else 'shareable'
                print(core.PRIVATE_WARNING if privacy=='private' else core.REVIEW_WARNING)
                root = core.resolve_repo(c,repo)
                print('Source:', root)
                mode={'3':'light','4':'full','5':'backup'}[choice]
                out = input('Output file (blank = configured default): ').strip() or str(core.archive_output(c,root,mode))
                print('Destination:',out)
                if input('Create archive? [y/N] ').lower() == 'y':
                    emit(core.archive(c,mode,repo=repo,output=out,acknowledged=True,profile=profile,privacy=privacy))
            elif choice == '6':
                filename=input('Light ZIP path: ').strip(); privacy='private' if input('Was this a private agent archive? [y/N] ').lower()=='y' else 'shareable'
                emit(core.verify_light(c,filename,repo,profile,privacy))
            elif choice == '7': return launch_gui(repo,profile)
            elif choice == '8':
                v=core.profile_view(c,repo,profile); emit(v)
                if input('Edit this exact profile? [y/N] ').lower()=='y':
                    changes={}
                    for field in sorted(core.FIELDS):
                        value=input(f'{field} [{v["fields"].get(field,"")}]: ').strip()
                        if value: changes[field]=value
                    if changes and input('Write validated profile? [y/N] ').lower()=='y':
                        emit(core.edit_profile(c,changes,v['sha256'],repo,profile))
            elif choice == '9':
                print('Local ED25519 key only. Unencrypted; keep private. No enrollment or router contact.')
                destination=input('New private key path: ').strip()
                if destination and input('Create unencrypted key pair? [y/N] ').lower()=='y': emit(core.generate_key(destination,True))
            elif choice == '10':
                from .audit_library import list_audits, delete_audits
                result=list_audits(c,repo,profile); emit(result)
                rows=result['entries']
                for i,row in enumerate(rows,1): print(i,row['path'], 'deletable' if row['deletable'] else 'protected')
                raw=input('Numbers to delete (space separated; blank cancels): ').strip()
                if raw:
                    numbers=[int(n) for n in raw.split()]
                    if any(n<1 or n>len(rows) for n in numbers): raise core.Refusal('Invalid selection.')
                    selected=[rows[n-1] for n in numbers]
                    print('Selected:', *[r['path'] for r in selected], sep='\n')
                    if input('Permanently delete these exact audits? [y/N] ').lower()=='y':
                        emit(delete_audits(c,selected,True,repo,profile))
            elif choice == '11':
                from . import router_identity
                key=input('Private identity path (blank = configured identity): ').strip()
                emit(router_identity.inspect(key) if key else router_identity.configured(c,repo,profile))
            elif choice == '12':
                from .backend import LocalBackend
                backend = LocalBackend(repo, profile)
                action = input('Choose discover, pin, probe, collect, list, or plan: ').strip().lower()
                if action == 'plan':
                    emit(backend.reboot_plan(input('Qualification case: ').strip()))
                elif action in ('discover', 'pin', 'probe', 'collect', 'list'):
                    emit(backend.router_targets(c))
                    if action == 'discover':
                        emit(backend.discover_router(c, input('Role: ').strip()))
                    elif action == 'pin':
                        role = input('Role: ').strip()
                        reviewed = backend.discover_router(c, role)
                        emit(reviewed)
                        fingerprint = input('Fingerprint from independent trusted evidence (blank cancels): ').strip()
                        if fingerprint and input('Pin the independently verified fingerprint? [y/N] ').lower() == 'y':
                            emit(backend.pin_router(c, role, reviewed['endpoint'], fingerprint))
                    elif action == 'probe':
                        emit(backend.probe_router(c, input('Role: ').strip()))
                    elif action == 'collect':
                        roles = input('Explicit roles (space separated) or all: ').split()
                        name = input('Evidence name (blank = baseline): ').strip()
                        if input('Store private router evidence on this host? [y/N] ').lower() == 'y':
                            emit(backend.collect_router(c, roles, 'evidence' if name else 'baseline', name, True, print))
                    elif action == 'list':
                        emit(backend.list_evidence(c))
                else:
                    print('Unknown router action. Choose discover, pin, probe, collect, list, or plan.')
            elif choice == '13':
                suggested = core.config_path().parent / 'mervlan_ssh_credentials.md'
                destination = input(f'New profile destination [{suggested}]: ').strip()
                if input(f'Create a new data-only template at {destination or suggested}? [y/N] ').lower() == 'y':
                    emit(core.create_profile_template(destination or None))
            elif choice == '14':
                from .backend import LocalBackend
                backend = LocalBackend(repo, profile)
                branch = input('Documentation source branch (blank cancels): ').strip()
                if not branch:
                    continue
                review = backend.preview_docs(c, branch)
                emit(review)
                if (review['status'] == 'preview'
                        and input('Create private fixture ZIP for this exact review? [y/N] ').lower() == 'y'):
                    emit(backend.apply_docs_fixture(c, branch, review['id']))
            elif choice == '15':
                from .backend import LocalBackend
                deployment_menu(LocalBackend(repo, profile), c)
            else: print('Unknown selection.')
        except Exception as exc: print(f'Operation refused/failed: {exc}', file=sys.stderr)


def deployment_menu(backend, config):
    action = input('Choose compare, diff, plan or list (blank cancels): ').strip()
    if not action:
        return
    if action == 'list':
        emit(backend.list_deployment_operations(config))
        return
    if action not in ('compare', 'diff', 'plan'):
        raise core.Refusal('Choose compare, diff, plan or list.')
    emit(backend.router_targets(config))
    role = input('Explicit router role (blank cancels): ').strip()
    if not role:
        return
    if action == 'compare':
        emit(backend.compare_deployment(config, role))
    elif action == 'diff':
        key = input('Exact mapped file key (blank cancels): ').strip()
        if key:
            emit(backend.diff_deployment(config, role, key))
    else:
        mode = input('Plan mode (preview, selected or full): ').strip()
        if not mode:
            return
        keys = input('Exact mapped file keys (space separated): ').split()
        plan = backend.plan_deployment(config, role, mode, keys)
        emit(plan)
        if input('Create private backup for this exact plan? [y/N] ').lower() != 'y':
            return
        backup = backend.backup_deployment(config, role, plan, plan['id'])
        emit(backup)
        if input('Stage this exact verified backup in router scratch? [y/N] ').lower() == 'y':
            emit(backend.stage_deployment(config, role, plan, plan['id'], backup['id']))


def launch_gui(repo=None,profile=None,remote=False,local=False):
    app_log.start('desktop')
    from .environment import gui_environment, advice
    check=gui_environment()
    if not check['ready']: raise core.Refusal(advice(check))
    from .gui import launch
    return launch(repo,profile,remote=remote,local=local)


def parser():
    p = argparse.ArgumentParser(prog='mervlan-tools', description=f'MerVLAN Tools v{VERSION} — native toolkit and remote SSH client.')
    p.add_argument('--version', action='version', version=VERSION)
    p.add_argument('--repo', help='Override repository for this invocation')
    p.add_argument('--profile', help='Override connection profile for this invocation')
    s = p.add_subparsers(dest='command')
    s.add_parser('menu', help='Interactive terminal menu')
    g=s.add_parser('gui', help='Launch the desktop workspace chooser'); mode=g.add_mutually_exclusive_group(); mode.add_argument('--remote',action='store_true',help='Open the SSH connection manager directly'); mode.add_argument('--local',action='store_true',help='Open the local workspace directly')
    s.add_parser('doctor', help='Local dependency information (JSON)')
    check=s.add_parser('gui-check',help='Check Qt desktop prerequisites without starting Qt'); check.add_argument('--libraries-only',action='store_true')
    remote=s.add_parser('remote-session', help='Headless JSON-lines session; read-only by default, no listener')
    remote.add_argument('--allow-archive-create', action='store_true', help='Allow reviewed non-overwriting audit creation using server configuration')
    remote.add_argument('--allow-config-write', action='store_true', help='Allow reviewed Ubuntu configuration saves and managed router key creation')
    remote.add_argument('--allow-router-collect', action='store_true', help='Allow reviewed private evidence creation on Ubuntu')
    remote.add_argument('--allow-deployment-write', action='store_true', help='Allow reviewed private backups and scratch staging only')
    remote.add_argument('--allow-live-replacement', action='store_true', help='Allow reviewed live replacement and restore')
    remote.add_argument('--allow-device-restarts', action='store_true', help='Allow confirmed grouped device restarts')
    remote.add_argument('--allow-test-restarts', action='store_true', help='Allow reviewed guarded router test interruptions')
    remote.add_argument('--allow-tests', action='store_true', help='Run trusted checkout tests and focused router selftests')
    remote.add_argument('--allow-router-actions', action='store_true', help='Allow confirmed router actions and settings saves')
    remote.add_argument('--allow-router-backups', action='store_true', help='Allow pulling, pushing, and deleting MAIN router backups')
    remote.add_argument('--allow-artifact-download', action='store_true', help='Allow scoped private artifact transfer')
    from .router_commands import register_router
    register_router(s)
    from .deployment_commands import register as register_deployment
    register_deployment(s)
    from .release_commands import register as register_release
    register_release(s)
    from .ubuntu_desktop import register as register_desktop
    register_desktop(s)
    s.add_parser('status', help='Local configuration and repository overview (JSON)')
    conf = s.add_parser('config', help='Shared private configuration').add_subparsers(dest='action',required=True)
    conf.add_parser('show'); conf.add_parser('validate')
    t=conf.add_parser('template', help='Create a new blank profile template, never overwrite'); t.add_argument('--output')
    setp = conf.add_parser('set', help='Save explicit settings; empty string clears path')
    for key in ('repo','profile','key','data','archive-dir'): setp.add_argument('--'+key)
    setp.add_argument('--archive-location', choices=['private','custom','repository'])
    setp.add_argument('--profile-source', choices=['auto','repository','custom'])
    prof=s.add_parser('profile',help='Explicit local connection profile inspection/editing').add_subparsers(dest='action',required=True)
    prof.add_parser('show'); edit=prof.add_parser('edit'); edit.add_argument('--expect-sha256',required=True); edit.add_argument('--field',action='append',required=True,metavar='NAME=VALUE')
    keys=s.add_parser('key',help='Local keys only; no enrollment').add_subparsers(dest='action',required=True)
    create=keys.add_parser('create'); create.add_argument('destination'); create.add_argument('--ack-unencrypted',action='store_true')
    pub=keys.add_parser('public'); pub.add_argument('key_path')
    guide=keys.add_parser('guide',help='ASUS manual enrollment/removal guidance; no router contact'); guide.add_argument('--key-path')
    keys.add_parser('managed-list')
    keys.add_parser('managed-create').add_argument('--ack-unencrypted', action='store_true')
    r = s.add_parser('repo').add_subparsers(dest='action',required=True); r.add_parser('info')
    arc = s.add_parser('archive', help='Archive engine; private agent or credential-excluding audit').add_subparsers(dest='action',required=True)
    for mode in ('light','full','backup'):
        a = arc.add_parser(mode); a.add_argument('--output','-o'); a.add_argument('--ack-private',action='store_true'); a.add_argument('--ack-review',action='store_true'); a.add_argument('--privacy',choices=['private','shareable'],help='Default: credential-excluding audit; --ack-private selects legacy private workflow') ; a.add_argument('--force',action='store_true',help='Replace an existing ZIP (never a backup)')
    a = arc.add_parser('verify-light'); a.add_argument('filename'); a.add_argument('--privacy',choices=['private','shareable'],default='private')
    a=arc.add_parser('list',help='Discover audit ZIPs in configured locations'); a.add_argument('--directory',help='Additional browse-only directory')
    a=arc.add_parser('delete',help='Delete explicitly reviewed audit identities'); a.add_argument('--select',nargs=2,action='append',required=True,metavar=('PATH','IDENTITY')); a.add_argument('--confirm-delete',action='store_true')
    from .remote_cli import register
    register(s)
    return p


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    # Retain familiar archive aliases, but deliberately require private acknowledgement.
    if args and args[0] in ('compress','compress-for-audit','compress_for_audit','backup'):
        alias = args.pop(0); modes = [x for x in args if x in ('--light','--full','--backup')]
        if len(modes)>1 or (alias=='backup' and modes and modes != ['--backup']):
            print('Select exactly one archive mode.',file=sys.stderr); return 2
        mode = 'backup' if alias == 'backup' else modes[0][2:] if modes else 'light'
        args = [x for x in args if x not in modes and x != '--no-force']
        # Legacy --root accepted after alias; canonical form puts --repo before archive.
        prefix = []
        if '--root' in args or '-r' in args:
            flag = '--root' if '--root' in args else '-r'; i = args.index(flag)
            if i+1 >= len(args): print('Missing root path.',file=sys.stderr); return 2
            prefix = ['--repo',args[i+1]]; del args[i:i+2]
        args = prefix + ['archive',mode] + args
    if args and args[0] in ('collection','collection-agent','collection_agent'):
        print(f'Use tools.sh router collect for read-only collection.',file=sys.stderr); return 3
    p = parser(); a = p.parse_args(args)
    if a.command not in ('remote-session','gui'):
        app_log.start('desktop' if a.command in (None,'menu') else 'cli')
    try:
        if sys.platform == 'win32':
            if a.command is None:
                return launch_gui(remote=True)
            if a.command not in ('gui','remote','gui-check') or getattr(a,'local',False):
                raise core.Refusal('Windows is a remote-only client. Use gui --remote or remote commands.')
            if a.repo is not None or a.profile is not None:
                raise core.Refusal('Windows cannot override the Ubuntu workspace.')
        if a.command in (None,'menu'): return interactive(a.repo,a.profile)
        if a.command == 'remote-session':
            from .remote_session import serve
            return serve(a.repo, a.profile, a.allow_archive_create, a.allow_config_write, a.allow_router_collect,
                         a.allow_deployment_write, a.allow_artifact_download, a.allow_live_replacement,
                         a.allow_router_actions, a.allow_router_backups, a.allow_tests, a.allow_test_restarts, a.allow_device_restarts)
        if a.command == 'remote':
            if a.repo is not None or a.profile is not None: raise core.Refusal('Remote clients cannot override the server repository or router profile.')
            from .remote_cli import execute
            return execute(a,emit)
        if a.command == 'gui':
            if a.remote and (a.repo is not None or a.profile is not None):raise core.Refusal('Remote clients cannot override server workspace settings.')
            return launch_gui(a.repo,a.profile,a.remote or sys.platform == 'win32',a.local)
        if a.command == 'doctor': emit(core.doctor()); return 0
        if a.command == 'gui-check':
            from .environment import gui_environment,advice
            result=gui_environment(a.libraries_only); emit(result)
            if not result['ready']: print(advice(result),file=sys.stderr); return 3
            return 0
        if a.command == 'key':
            if a.action in ('managed-list', 'managed-create'):
                from . import router_identity
                if a.action == 'managed-list':
                    emit(router_identity.list_managed())
                elif a.ack_unencrypted:
                    emit(router_identity.create_managed(core.load_config()))
                else:
                    raise core.Refusal('Explicit approval is required for a new unencrypted router identity.')
                return 0
            if a.action=='guide':
                from . import router_identity
                emit(router_identity.inspect(a.key_path) if a.key_path else router_identity.configured(core.load_config(),a.repo,a.profile)); return 0
            emit(core.generate_key(a.destination,a.ack_unencrypted) if a.action=='create' else core.public_key(a.key_path)); return 0
        if a.command == 'config' and a.action == 'template': emit(core.create_profile_template(a.output)); return 0
        if a.command == 'desktop-entry':
            from .ubuntu_desktop import create_entry
            emit(create_entry(a.kind, a.ack_desktop))
            return 0
        if a.command == 'docs':
            from .release_commands import execute
            from .backend import LocalBackend
            return execute(a, LocalBackend(a.repo, a.profile), core.load_config(), emit)
        if a.command == 'deployment':
            from .deployment_commands import execute
            from .backend import LocalBackend
            return execute(a, LocalBackend(a.repo, a.profile), core.load_config(), emit)
        if a.command == 'router':
            from .router_commands import execute_router
            from .backend import LocalBackend
            config = None if a.router_action == 'reboot-plan' else core.load_config()
            return execute_router(a, LocalBackend(a.repo, a.profile), config, emit)
        c = core.load_config()
        if a.command == 'status': emit(core.context(c,a.repo,a.profile))
        elif a.command == 'config':
            if a.action == 'show': emit({'configuration':c,'config_path':str(core.config_path())})
            elif a.action == 'validate':
                result = core.context(c,a.repo,a.profile); emit(result)
                if result['repo_status'] != 'ready' or result['profile_status'] != 'local validation passed (not connected)': return 3
            else:
                for key in core.DEFAULTS:
                    if getattr(a,key,None) is not None: c[key] = getattr(a,key)
                emit({'configuration':core.save_config(c),'config_path':str(core.config_path())})
        elif a.command == 'profile':
            if a.action=='show': emit(core.profile_view(c,a.repo,a.profile))
            else:
                changes={}
                for item in a.field:
                    if '=' not in item: raise core.Refusal('Use --field NAME=VALUE.')
                    k,v=item.split('=',1)
                    if k in changes: raise core.Refusal('Duplicate update field.')
                    changes[k]=v
                emit(core.edit_profile(c,changes,a.expect_sha256,a.repo,a.profile))
        elif a.command == 'repo': emit(core.repo_info(core.resolve_repo(c,a.repo)))
        elif a.command == 'archive':
            if a.action == 'list':
                from .audit_library import list_audits
                emit(list_audits(c,a.repo,a.profile,a.directory))
            elif a.action == 'delete':
                from .audit_library import delete_audits
                result=delete_audits(c,[{'path':p,'identity':i} for p,i in a.select],a.confirm_delete,a.repo,a.profile)
                emit(result)
                return 0 if result['status']=='PASS' else 2 if result['status']=='PARTIAL' else 1
            elif a.action == 'verify-light': emit(core.verify_light(c,a.filename,a.repo,a.profile,a.privacy))
            else:
                privacy=a.privacy or ('private' if a.action=='backup' or a.ack_private else 'shareable')
                if a.ack_private and a.ack_review: raise core.Refusal('Choose one archive review acknowledgement.')
                emit(core.archive(c,a.action,a.repo,a.output,a.ack_private if privacy=='private' else a.ack_review,a.force,a.profile,privacy))
        return 0
    except core.Refusal as exc: app_log.emit(1,'app.failed',exc=exc,severity='warning'); print(f'[REFUSED] {exc}',file=sys.stderr); return 3
    except ModuleNotFoundError as exc:
        app_log.emit(1,'app.startup_failed',exc=exc)
        if exc.name == 'PySide6': print('GUI requires PySide6. See README.md for virtual environment setup.',file=sys.stderr)
        else: print(f'[ERROR] {exc}',file=sys.stderr)
        return 1
    except Exception as exc: app_log.emit(1,'app.failed',exc=exc); print(f'[ERROR] {exc}',file=sys.stderr); return 1
    except KeyboardInterrupt: print('Interrupted.',file=sys.stderr); return 130
