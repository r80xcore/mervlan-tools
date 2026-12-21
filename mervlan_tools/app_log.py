"""Private per-user diagnostics. Never persist free-form messages or frame locals."""
import atexit
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import zipfile
import warnings
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from . import VERSION

PROCESS = secrets.token_hex(8)
_role = None
_problem = ''
_lock = threading.RLock()
_db = None
_marker = None
_last_cleanup = 0
MAX_ROWS = 16000
CAPS = (2000,8000,16000)
EVENTS = frozenset("""
app.start app.exit app.interrupted app.exception app.thread app.startup_failed
app.stall app.resumed app.level app.qt app.warning app.failed
worker.start worker.complete worker.failed worker.callback worker.progress
ssh.request ssh.complete ssh.failed ssh.lost ssh.setup
ui.page ui.log_received ui.log_render ui.poll ui.dialog
tests.stage router.status history.failed support.export
""".split())


def folder():
    base = (os.environ.get('LOCALAPPDATA') if os.name=='nt' else os.environ.get('XDG_STATE_HOME'))
    root = Path(base or (Path.home()/('AppData/Local' if os.name=='nt' else '.local/state')))
    return Path(os.environ.get('MERVLAN_TOOLS_LOG_DIR',root/'mervlan-tools'/'diagnostics'))


def problem():
    return _problem


def _warn():
    global _problem
    _problem='Application log storage unavailable or incomplete. Check free space and folder permissions.'


def _open():
    global _db
    if _db is None:
        root=folder()
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        path=root/'events.sqlite3'
        if root.is_symlink() or path.is_symlink():
            raise OSError('Unsafe log location')
        os.close(os.open(path,os.O_CREAT|os.O_RDWR,0o600))
        with closing(sqlite3.connect(path,timeout=.25)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts REAL, data TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS retention (id INTEGER PRIMARY KEY, records INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, level INTEGER)')
        _db=sqlite3.connect(path,timeout=.1,check_same_thread=False)
        _db.execute('PRAGMA synchronous=NORMAL')
        _db.execute('PRAGMA max_page_count=8192')
    return _db


def level():
    with _lock:
        try:
            if _db is None and not (folder()/'events.sqlite3').exists():
                return 1
            row=_open().execute('SELECT level FROM settings WHERE id=1').fetchone()
            return row[0] if row and row[0] in range(4) else 1
        except Exception:
            _warn()
            return 1


def capacity():
    with _lock:
        try:
            row=_open().execute('SELECT records FROM retention WHERE id=1').fetchone()
            return row[0] if row and row[0] in CAPS else MAX_ROWS
        except Exception:
            _warn()
            return MAX_ROWS


def set_capacity(n):
    if type(n) is not int or n not in CAPS:
        raise ValueError('Invalid event limit.')
    try:
        with _lock, _open() as db:
            db.execute('INSERT OR REPLACE INTO retention VALUES (1,?)',(n,))
    except sqlite3.Error as exc:
        _warn()
        raise OSError('Could not save event limit.') from exc


def set_level(n):
    if type(n) is not int or n not in range(4):
        raise ValueError('Choose a logging level from 0 to 3.')
    try:
        with _lock:
            with _open() as db:
                db.execute('INSERT OR REPLACE INTO settings VALUES (1,?)',(n,))
    except sqlite3.Error as exc:
        _warn()
        raise OSError('Could not save logging level.') from exc
    emit(2,'app.level',count=n)


def sanitize(row):
    """Also applied to records read from disk and untrusted SSH peers."""
    if not isinstance(row,dict) or not isinstance(row.get('event'),str) or row['event'] not in EVENTS:
        return None
    clean={'event':row['event']}
    for key,pattern in (
        ('time',r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z'),
        ('process','[a-f0-9]{16}'),('session','[a-f0-9]{16}'),('previous','[a-f0-9]{16}'),
        ('severity','error|warning|info|debug'),('role','desktop|host|cli'),
        ('version',r'\d{1,3}\.\d{1,5}'),('platform','win32|linux|darwin'),
        ('python',r'\d{1,2}\.\d{1,2}\.\d{1,3}'),
        ('exception','[A-Za-z_]{1,48}'),('operation','[a-z][a-z.-]{0,48}'),
        ('callback','[a-z_]{1,64}'),('reason','timeout|permission|missing|disconnected|refused|unknown|failed|stale|truncated|unavailable|cancelled|fail|error|partial|incomplete|complete|pending|running|ok')):
        value=row.get(key)
        if isinstance(value,str) and re.fullmatch(pattern,value,re.ASCII):
            clean[key]=value
    for key in ('request','duration_ms','page','count','size','errno','code','job','line'):
        value=row.get(key)
        if type(value) is int and abs(value)<2**63:
            clean[key]=value
    for key in ('changed','paused','remote','visible','follow','busy'):
        if type(row.get(key)) is bool:
            clean[key]=row[key]
    frames=row.get('frames')
    if isinstance(frames,list):
        clean['frames']=[f for f in frames[-12:] if isinstance(f,str) and
                         re.fullmatch(r'[a-zA-Z_0-9]{1,48}:[0-9]{1,7}:[a-zA-Z_0-9<>]{1,60}',f)]
    if all(k in clean for k in ('process','time','severity','role')):
        return clean


def _frame(frame,line):
    name=frame.f_globals.get('__name__','')
    module=name.rsplit('.',1)[-1] if name.startswith('mervlan_tools.') else 'external'
    return f'{module}:{line}:{frame.f_code.co_name}'


def _stack(frame):
    frames=[]
    while frame and len(frames)<12:
        frames.append(_frame(frame,frame.f_lineno))
        frame=frame.f_back
    return frames[::-1]


def _details(exc):
    tb=exc.__traceback__
    frames=[]
    while tb:
        frames.append(_frame(tb.tb_frame,tb.tb_lineno))
        tb=tb.tb_next
    msg=str(exc).lower()
    reason=next((v for k,v in [('timed out','timeout'),('timeout','timeout'),('permission','permission'),
                ('not found','missing'),('lost','disconnected'),('refus','refused'),('unknown','unknown')]
                if k in msg),'failed')
    return dict(exception=type(exc).__name__,frames=frames,errno=getattr(exc,'errno',None),reason=reason)


def emit(n,event,**fields):
    global _last_cleanup
    if not _role:
        return
    try:
        with _lock:
            if n>level():
                return
            now=datetime.now(timezone.utc)
            exc=fields.pop('exc',None)
            if isinstance(exc,BaseException):
                fields.update(_details(exc))
            fields.setdefault('severity',('','error','info','debug')[n])
            fields.update(event=event,time=now.isoformat(timespec='milliseconds').replace('+00:00','Z'),
                          process=PROCESS,role=_role,version=VERSION,platform=sys.platform,
                          python='.'.join(map(str,sys.version_info[:3])))
            row=sanitize(fields)
            if not row:
                return
            with _open() as db:
                if now.timestamp()-_last_cleanup>3600:
                    db.execute('DELETE FROM events WHERE ts<?',((now-timedelta(days=14)).timestamp(),))
                    _last_cleanup=now.timestamp()
                db.execute('DELETE FROM events WHERE id <= (SELECT max(id) FROM events)-?+1',(capacity(),))
                # Leave room for unusually large stacks even at the database ceiling.
                if db.execute('PRAGMA page_count').fetchone()[0] >= 8000 and db.execute('PRAGMA freelist_count').fetchone()[0]<64:
                    db.execute('DELETE FROM events WHERE id IN (SELECT id FROM events ORDER BY id LIMIT 1000)')
                db.execute('INSERT INTO events(ts,data) VALUES (?,?)',(now.timestamp(),json.dumps(row)))
    except Exception:
        _warn()


def events(hours=24,limit=1000):
    rows=[]
    with _lock:
        try:
            if _db is None and not (folder()/'events.sqlite3').exists():
                return []
            for data, in _open().execute('SELECT data FROM events WHERE ts>=? ORDER BY id DESC LIMIT ?',
                    (time.time()-min(336,max(0,hours))*3600,min(MAX_ROWS,max(0,limit)))):
                try:
                    row=sanitize(json.loads(data))
                    if row:
                        rows.append(row)
                except (ValueError,RecursionError):
                    _warn()
        except Exception:
            _warn()
    return rows[::-1]


def export(path,rows,host_rows):
    def lines(items):
        return ''.join(json.dumps(row,sort_keys=True)+'\n' for item in items if (row:=sanitize(item)))
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'wb') as stream, zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('client.jsonl',lines(rows))
            if host_rows:
                z.writestr('ubuntu.jsonl',lines(host_rows))
            z.writestr('README.txt',f'MerVLAN Tools {VERSION}. UTC timestamps. Match SSH session + request across logs. Frames are module:line:function.\n')
        emit(2,'support.export',count=len(rows)+len(host_rows or []))
    except Exception:
        Path(path).unlink(missing_ok=True)
        raise


def _claim(path):
    stream=open(path,'a+b')
    try:
        if os.name=='nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return stream
    except Exception:
        stream.close()
        raise


def _finish():
    global _marker,_role
    emit(2,'app.exit')
    _role=None
    if _db:
        with _lock:
            _db.close()
    if _marker:
        path=Path(_marker.name)
        _marker.close()
        _marker=None
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def start(role):
    global _role,_marker
    if _role:
        return
    _role=role
    atexit.register(_finish)
    try:
        _open()
        if role in ('desktop','host'):
            if level():
                for path in folder().glob('*.active'):
                    if not re.fullmatch('[a-f0-9]{16}',path.stem) or path.is_symlink():
                        continue
                    try:
                        _claim(path).close()
                        path.unlink()
                    except OSError:
                        continue
                    emit(1,'app.interrupted',previous=path.stem,severity='warning')
            _marker=_claim(folder()/(PROCESS+'.active'))
        emit(2,'app.start')
    except Exception:
        _warn()
    prior_warning=warnings.showwarning
    def warning(message,category,filename,lineno,file=None,line=None):
        emit(1,'app.warning',severity='warning',exception=category.__name__,line=lineno)
        prior_warning(message,category,filename,lineno,file,line)
    warnings.showwarning=warning
    old=sys.excepthook
    thread_old=threading.excepthook
    def error(kind,value,tb):
        emit(1,'app.exception',exc=value)
        old(kind,value,tb)
    def thread_error(args):
        emit(1,'app.thread',exc=args.exc_value)
        thread_old(args)
    sys.excepthook=error
    threading.excepthook=thread_error


def watch_desktop(app):
    """Observe heartbeat from a separate thread without touching Qt widgets."""
    from PySide6.QtCore import QTimer, QtMsgType, qInstallMessageHandler
    def qt_message(kind,context,message):
        if kind in (QtMsgType.QtCriticalMsg,QtMsgType.QtFatalMsg,QtMsgType.QtWarningMsg):
            emit(1,'app.qt',severity='warning' if kind==QtMsgType.QtWarningMsg else 'error',
                 code=kind.value,line=context.line)
        if previous:
            previous(kind,context,message)
    previous=qInstallMessageHandler(qt_message)
    from PySide6.QtCore import QObject,QEvent
    from PySide6.QtWidgets import QMessageBox
    class DialogObserver(QObject):
        def eventFilter(self,obj,event):
            if event.type()==QEvent.Show and isinstance(obj,QMessageBox):
                icon=obj.icon()
                if icon in (QMessageBox.Warning,QMessageBox.Critical):
                    emit(1,'ui.dialog',severity='error' if icon==QMessageBox.Critical else 'warning',
                         frames=_stack(sys._getframe(1)))
            return False
    observer=DialogObserver(app)
    app.installEventFilter(observer)
    stop=threading.Event()
    ident=threading.get_ident()
    last=time.monotonic()
    def beat():
        nonlocal last
        last=time.monotonic()
    timer=QTimer(app)
    timer.timeout.connect(beat)
    timer.start(1000)
    def watch():
        stalled=False
        while not stop.wait(2):
            delay=time.monotonic()-last
            if delay>12 and not stalled:
                stalled=True
                frame=sys._current_frames().get(ident)
                emit(1,'app.stall',severity='warning',duration_ms=int(delay*1000),frames=_stack(frame))
                del frame
            elif delay<4 and stalled:
                emit(1,'app.resumed',severity='warning')
                stalled=False
    def finish():
        stop.set()
        app.removeEventFilter(observer)
        timer.stop()
        qInstallMessageHandler(previous)
    app.aboutToQuit.connect(finish)
    threading.Thread(target=watch,daemon=True,name='Desktop heartbeat').start()
