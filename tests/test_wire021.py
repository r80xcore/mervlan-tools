"""Log capabilities and request correlation. No network or real preferences."""
import io
import json
import unittest
from unittest.mock import patch,Mock
from mervlan_tools import remote_session as wire, core
from mervlan_tools.remote_gui_adapter import RemoteGuiBackend,ClientError


class LoggingWireTests(unittest.TestCase):
    def make(self,write=False):
        backend=Mock()
        backend.load_config.return_value={}
        return wire.Session(backend,io.BytesIO(),io.BytesIO(),allow_config_write=write)

    @patch.object(wire,'app_log')
    def test_scoped_preferences(self,log):
        read=self.make()
        with self.assertRaises(core.Refusal):
            read.dispatch(1,'logging.set',{'level':2})
        w=self.make(True)
        for params in ({'level':True},{'level':4},{'level':-1},{'level':1,'path':'unsafe'}):
            with self.assertRaises(core.Refusal):
                w.dispatch(1,'logging.set',params)
        log.set_level.assert_not_called()
        log.level.return_value=3
        self.assertEqual(w.dispatch(1,'logging.set',{'level':3}),{'level':3})
        log.set_level.assert_called_once_with(3)
        self.assertFalse(read.dispatch(1,'logging.read',{'hours':0})['events'])
        log.events.assert_not_called()
        for hours in (True,337,-1,1.2):
            with self.assertRaises(core.Refusal):
                read.dispatch(1,'logging.read',{'hours':hours})
        log.events.return_value=[{'request':n} for n in range(1001)]
        out=read.dispatch(1,'logging.read',{'hours':24})
        self.assertTrue(out['limited'])
        self.assertEqual(out['events'][0]['request'],1)

    @patch.object(wire,'app_log')
    def test_handshake_correlation(self,log):
        host=self.make()
        host.source=io.BytesIO(b'{"op":"hello","id":1,"params":{"protocol":1}}\n'
                               b'{"op":"session.close","id":2,"params":{}}\n')
        self.assertEqual(host.run(),0)
        sid=json.loads(host.sink.getvalue().splitlines()[0])['result']['log_session']
        self.assertRegex(sid,r'^[a-f0-9]{16}$')
        self.assertEqual([x.kwargs['request'] for x in log.emit.call_args_list
                          if x.kwargs['session']==sid],[1,1,2,2])

    def test_invalid_remote_response(self):
        backend=RemoteGuiBackend.__new__(RemoteGuiBackend)
        backend.session=Mock()
        backend.session._operation.return_value=dict(level=True,events=[],limited=False,session='a'*16)
        with self.assertRaises(ClientError):
            backend.log_info(24)
