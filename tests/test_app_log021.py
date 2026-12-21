"""Exercise the actual store, process hooks and headless wire without SSH."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class LogTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.env=dict(os.environ,MERVLAN_TOOLS_LOG_DIR=str(self.root/'logs'),
                      MERVLAN_TOOLS_CONFIG=str(self.root/'config.json'))

    def script(self,body,code=0):
        proc=subprocess.run([sys.executable,'-c','from mervlan_tools import app_log as a\n'+body],
                            env=self.env,text=True,capture_output=True,timeout=15)
        self.assertEqual(proc.returncode,code,proc.stderr)
        return proc.stdout

    def test_levels_exception_and_private_export(self):
        self.script("""
a.start('desktop')
assert a.level()==1
a.emit(2,'app.start')
a.emit(1,'app.warning',severity='warning',message='SECRET')
try: raise ValueError('SECRET')
except Exception as exc: a.emit(1,'app.exception',exc=exc)
assert len(a.events())==2 and a.events()[-1]['frames']
a.set_level(0)
a.emit(1,'app.failed')
assert len(a.events())==2
for invalid in [True,4,-1,'1']:
    try: a.set_level(invalid)
    except ValueError: pass
    else: raise AssertionError
a.set_level(2)
a.emit(3,'ui.page',page=4)
assert a.events()[-1]['event']=='app.level'
a.set_level(3)
a.emit(3,'ui.page',page=4)
assert a.events()[-1]['page']==4
path=a.folder()/'support.zip'
a.export(path,a.events(),[dict(a.events()[0],key='SECRET',output='SECRET')])
try: a.export(path,[],[])
except FileExistsError: pass
else: raise AssertionError
""")
        with zipfile.ZipFile(self.root/'logs/support.zip') as archive:
            for name in archive.namelist():
                self.assertNotIn(b'SECRET',archive.read(name))
        self.assertNotIn(b'SECRET',(self.root/'logs/events.sqlite3').read_bytes())
        self.script('assert a.level()==3')

    def test_unclean_exit_and_uncaught_errors(self):
        self.script("a.start('desktop'); import os; os._exit(7)",7)
        self.script("a.start('desktop'); raise RuntimeError('SECRET')",1)
        self.script("""
a.start('desktop')
import threading
def fail(): raise ValueError('SECRET')
t=threading.Thread(target=fail)
t.start()
t.join()
assert [r['event'] for r in a.events()]==['app.interrupted','app.exception','app.thread']
""")

    def test_retention_and_bad_storage(self):
        self.script("""
a.start('desktop')
a.set_capacity(2000)
assert a.capacity()==2000
a.set_capacity(16000)
a.CAPS=()
a.MAX_ROWS=4
for i in range(10): a.emit(1,'app.failed',count=i)
assert [r['count'] for r in a.events()]==[6,7,8,9]
with a._open() as db: db.execute('UPDATE events SET ts=0')
a._last_cleanup=0
a.emit(1,'app.failed')
assert len(a.events())==1
""")
        self.env['MERVLAN_TOOLS_LOG_DIR']=str(self.root/'logs/events.sqlite3')
        self.script("a.start('desktop'); a.emit(1,'app.failed'); assert a.problem()")

    @unittest.skipIf(sys.platform=='win32','Ubuntu host required')
    def test_real_wire(self):
        ops=[('hello',dict(protocol=1)),('logging.set',dict(level=3)),('logging.read',dict(hours=24)),('session.close',{})]
        data=''.join(json.dumps(dict(id=i,op=op,params=params))+'\n' for i,(op,params) in enumerate(ops,1))
        p=subprocess.run([sys.executable,'-m','mervlan_tools','remote-session','--allow-config-write'],
                         env=self.env,input=data,text=True,capture_output=True,timeout=15)
        self.assertEqual(p.returncode,0,p.stderr)
        hello,setting,read,close=[json.loads(line)['result'] for line in p.stdout.splitlines()]
        self.assertEqual(setting['level'],3)
        self.assertTrue(any(r.get('session')==hello['log_session'] and r.get('request')==2
                            for r in read['events']))

    @unittest.skipIf(sys.platform=='win32','Ubuntu host required')
    def test_paired_request_logs_over_pipes(self):
        self.script("""
import sys,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,'tests')
from test_remote_gui_adapter import fixture_session
from mervlan_tools import remote_client as rc
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend
a.start('desktop')
a.set_level(3)
root=a.folder().parent
profile={**fixture_session(True)[0].profile,'host':'127.0.0.1','allow_config_write':True}
cmd=[sys.executable,'-m','mervlan_tools','remote-session','--allow-config-write','--allow-archive-create']
session=rc.RemoteBackend(profile,root=root/'client')
adapter=RemoteGuiBackend.__new__(RemoteGuiBackend)
adapter.session=session
with patch.object(rc,'ssh_argv',return_value=cmd),patch.dict(os.environ,MERVLAN_TOOLS_LOG_DIR=str(root/'ubuntu')):
    session.connect()
try:
    assert adapter.log_info(0)['level']==1
    adapter.set_log_level(2)
    result=adapter.log_info(24)
    assert a.level()==3 and result['level']==2
    host=next(r for r in result['events'] if r.get('operation')=='logging.set')
    assert host['role']=='host'
    assert any(r.get('session')==host['session'] and r['request']==host['request']
               and r['event']=='ssh.complete' for r in a.events())
finally:
    session.close()
""")
