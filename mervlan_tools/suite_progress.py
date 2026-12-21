"""Incremental reader for the serial and queued run_all event formats."""
import os
import re


class Tracker:
    def __init__(self,total,workers):
        self.total,self.workers = total,workers
        self.offset = 0
        self.fragment = b''
        self.active,self.done,self.failed = set(),set(),set()
        self.serial = None
        self.summary = {}

    def line(self,text):
        if text.startswith(('SELECTED_GROUPS=', 'RERUN_FAILED ')):
            match = re.search(r'tests=(\d{1,8})\b',text)
            if match:
                self.total = int(match[1])
        match = re.match(r'^== (.+_test\.\w+) ==$',text)
        if match:
            self.finish_serial()
            self.serial = os.path.basename(match[1])
            self.active.add(self.serial)
        match = re.match(r'^\[[^]]+\] START (\S+)',text)
        if match:
            self.active.add(match[1])
        match = re.match(r'^DONE (\S+) exit=(-?\d+)',text)
        if match:
            name = match[1]
            self.active.discard(name)
            self.done.add(name)
            if match[2]!='0':
                self.failed.add(name)
        match = re.match(r'^FAIL: (.+) \(exit ',text)
        if match:
            self.failed.add(os.path.basename(match[1]))
        if re.match(r'^LOCAL_TEST_(GROUP_|RERUN_)?SUMMARY ',text):
            self.finish_serial()
            fields = {k:int(v) for k,v in re.findall(r'(shell|node|failures|skips)=(\d{1,8})\b',text)}
            if len(fields)==4:
                self.total = fields['shell']+fields['node']
                self.summary = dict(completed=self.total,failed=fields['failures'],skipped=fields['skips'])

    def finish_serial(self):
        if self.serial:
            self.active.discard(self.serial)
            self.done.add(self.serial)
            self.serial = None

    def read(self,fd,elapsed,final=False):
        end = os.fstat(fd).st_size
        while self.offset<end:
            chunk = os.pread(fd,min(end-self.offset,65536),self.offset)
            if not chunk:
                break
            self.offset += len(chunk)
            lines = (self.fragment+chunk).split(b'\n')
            self.fragment = lines.pop()[-4096:]
            for line in lines:
                self.line(line[:4096].decode('utf8','replace').strip())
        if final and self.fragment:
            self.line(self.fragment.decode('utf8','replace').strip())
            self.fragment = b''
        result = dict(total=self.total,workers=self.workers,elapsed=int(elapsed),completed=len(self.done),
                      failed=len(self.failed),skipped=0,active=', '.join(sorted(self.active))[:240])
        result.update(self.summary)
        if final:
            result['failures']=sorted(self.failed)[:500]
        return result
