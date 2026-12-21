"""Fixed read-only Git views. Only mapped MerVLAN source and documentation."""
import os
import subprocess

from . import core, deployment

SOURCES = frozenset(deployment.MODES) | {'README.md', 'docs/HELP.md'}
LIMIT = 384 * 1024


def git(root, *args, allowed=(0,)):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
               GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0', LC_ALL='C')
    command = ['git','--no-pager','--no-replace-objects','-C',str(root),
               '-c','core.fsmonitor=false','-c','core.untrackedCache=false',
               '-c','core.hooksPath=/dev/null',*args]
    proc = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    if proc.returncode not in allowed:
        raise core.Refusal('Local Git inspection unavailable. Check checkout and local history.')
    return proc.stdout


def inspect(root, protected):
    # A configured clean/process filter could run an external command during diff.
    if git(root,'config','--name-only','--get-regexp',r'^filter\..*\.(clean|process)$',allowed=(0,1)):
        raise core.Refusal('Git clean filters are configured. Inspection skipped to avoid running them.')
    if os.fsdecode(git(root,'rev-parse','--show-toplevel').rstrip(b'\n')) != str(root):
        raise core.Refusal('Choose the top level of the MerVLAN checkout.')
    paths = sorted(p for p in SOURCES if (root/p).resolve() not in protected)
    if not paths:
        raise core.Refusal('No eligible source paths.')
    commits = git(root,'log','-8','--no-show-signature','--format=%H%x09%cI%x09%s','HEAD','--')
    recent = [row[:350] for row in commits.decode('utf8','replace').splitlines()]
    head = recent[0].split('\t')[0]
    views = [('Working tree vs HEAD',[head]), ('Staged vs HEAD',['--cached',head]), ('Unstaged',[])]
    if len(recent)>1:
        views.append(('Last commit', [head+'^',head]))
    results = []
    remaining = LIMIT
    for label, revisions in views:
        args = ['diff','--no-ext-diff','--no-textconv','--no-color','--no-renames',
                '--ignore-submodules=all','--no-relative']
        names = git(root,*args,'--name-only','-z',*revisions,'--',*paths)
        for raw in names.split(b'\0'):
            path = os.fsdecode(raw)
            if path not in paths:
                continue
            text = 'Preview budget reached.'
            if remaining:
                patch = git(root,*args,'--patch','--unified=3',*revisions,'--',path)
                size = min(remaining, 96*1024)
                text = patch[:size].decode('utf8','replace')
                remaining -= min(size,len(patch))
                if len(patch)>size:
                    text += '\n[Preview truncated]'
            results.append(dict(view=label,path=path,text=text))
    untracked = git(root,'ls-files','--others','--exclude-standard','-z','--',*paths)
    for name in untracked.split(b'\0'):
        if os.fsdecode(name) in paths:
            results.append(dict(view='Untracked',path=os.fsdecode(name),text='Untracked file. Contents withheld.'))
    if git(root,'rev-parse','HEAD').decode().strip()!=head:
        raise core.Refusal('HEAD changed during inspection. Refresh and retry.')
    return dict(repo=str(root),recent=recent,changes=results)
