"""Client history and debugging package actions shared by all three pages."""
import json
from pathlib import Path
from PySide6.QtWidgets import QMessageBox,QFileDialog
from . import debug_records as records


def folder(w):
    return Path(w.settings.fileName()).with_suffix('.runs')


def baselines(w):
    try:
        refs=json.loads(w.settings.value('knownGoodV1','{}',type=str))
    except ValueError:
        return {}
    if not isinstance(refs,dict):
        return {}
    return {key:ref for key,ref in refs.items() if isinstance(ref,dict)
            and all(isinstance(ref.get(k),str) and ref[k] for k in ('id','digest'))}


def schedule(w, *operation):
    if w.worker:
        w.pending_operation = operation
    else:
        w.start(*operation)


def remember(w, record):
    record['finished'] = records.stamp()
    try:
        records.archive_run(folder(w),record)
    except Exception as exc:
        QMessageBox.warning(w,'History was not saved',str(exc))


def export(w, record):
    if (record['captures'] or records.has_logs(record)) and w.remote and not w.backend.supports('artifact.review'):
        QMessageBox.information(w,'Private files','Enable private artifact downloads and reconnect to export evidence.')
        return False
    if QMessageBox.question(w,'Export private debugging package?',
            'Includes test output, retained full suite logs, raw captures, findings, comparisons and referenced known-good captures. '
            'These may expose settings, client addresses and logs. Review before sharing. Save a private ZIP?',
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
        return False
    path = QFileDialog.getSaveFileName(w,'New private debugging package',record['run']+'.zip','ZIP (*.zip)')[0]
    if not path:
        return False
    refs = baselines(w)
    def complete(result):
        w.footer.setText('Debug package verified')
        QMessageBox.information(w,'Private package saved',result['path'])
    schedule(w,'Building private package',lambda progress: records.bundle(
        w.backend,w.config,record,path,refs,progress),complete,True)
    return True


def history(w):
    from .history_gui import history as show
    show(w)
