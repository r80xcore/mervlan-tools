import io
import json
import unittest
from unittest.mock import patch

import test_checkout_picker as fixture
from mervlan_tools import core
from mervlan_tools.backend import LocalBackend
from mervlan_tools.remote_session import Session


class InspectTests(unittest.TestCase):
    setUp = fixture.CheckoutTests.setUp

    def test_scoped_preview(self):
        (self.one/'install.sh').write_text('new content\n')
        (self.one/'README.md').write_text('untracked private data')
        index=self.one/'.git/index'
        before=index.stat().st_mtime_ns
        result=LocalBackend().inspect_workspace(self.config)
        self.assertIn('fixture',result['recent'][0])
        self.assertIn('+new content',result['changes'][0]['text'])
        self.assertEqual(index.stat().st_mtime_ns,before)
        self.assertNotIn('private',str(result))
        with patch.object(LocalBackend,'_replacement_context',return_value=(self.one,{self.one/'install.sh'})):
            self.assertNotIn('new content',str(LocalBackend().inspect_workspace(self.config)))

    def test_transport(self):
        for allowed in (False,True):
            ops = [('hello',dict(protocol=1)),('workspace.inspect',{}),
                   ('workspace.inspect',dict(path='../secret')),('session.close',{})]
            frames = ''.join(json.dumps(dict(id=i,op=op,params=params))+'\n'
                             for i,(op,params) in enumerate(ops,1))
            output=io.BytesIO()
            Session(LocalBackend(),io.BytesIO(frames.encode()),output,allow_artifact_download=allowed).run()
            hello,result,extra,*_=map(json.loads,output.getvalue().splitlines())
            self.assertEqual('workspace.inspect' in hello['result']['operations'],allowed)
            self.assertEqual('result' in result,allowed)
            self.assertNotIn('result',extra)

    def test_filter_refused(self):
        with (self.one/'.git/config').open('a') as config:
            config.write('\n[filter "fixture"]\n clean = false\n')
        with self.assertRaises(core.Refusal):
            LocalBackend().inspect_workspace(self.config)
