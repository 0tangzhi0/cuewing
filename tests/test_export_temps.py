import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QLockFile
from export_temps import MARKER,LOCK,WEEK,clean_interrupted_exports,temporary_export
from storage import write_json


class ExportTempTests(unittest.TestCase):
    def test_cancelled_export_clears_both_temp_file_and_receipt(self):
        with tempfile.TemporaryDirectory() as directory, patch('storage.DATA',Path(directory)/'data'):
            root=Path(directory)
            with self.assertRaises(InterruptedError):
                with temporary_export(root,'clip') as work:
                    (work/'clip.mp4').write_bytes(b'partial')
                    raise InterruptedError('cancel')
            self.assertFalse(work.exists())
            self.assertFalse(list((root/'data'/'export-temporaries').glob('*.json')))

    def test_only_registered_expired_inactive_export_is_cleared(self):
        with tempfile.TemporaryDirectory() as directory, patch('storage.DATA',Path(directory)/'data'):
            root=Path(directory)
            registry=root/'data'/'export-temporaries'
            with temporary_export(root,'clip') as active:
                self.assertEqual(len(list(registry.glob('*.json'))),1)
                (active/'clip.mp4').write_bytes(b'active')
                self.assertEqual(clean_interrupted_exports(),0)
            self.assertFalse(list(registry.glob('*.json')))
            stale=root/'.replay-clip-orphan'
            stale.mkdir()
            token='a'*32
            (stale/MARKER).write_text(token)
            file=stale/'clip.mp4'
            file.write_bytes(b'export')
            old=time.time()-2*WEEK
            os.utime(file,(old,old))
            receipt=registry/(token+'.json')
            write_json(receipt,{'folder':str(stale),'kind':'clip','created':old})
            user_file=stale/'keep-this.txt'
            user_file.write_text('keep')
            self.assertEqual(clean_interrupted_exports(),0)
            self.assertTrue(file.exists())
            user_file.unlink()
            lock=QLockFile(str(stale/LOCK))
            self.assertTrue(lock.tryLock(0))
            try:self.assertEqual(clean_interrupted_exports(),0)
            finally:lock.unlock()
            self.assertEqual(clean_interrupted_exports(),6)
            self.assertFalse(stale.exists())
            self.assertFalse(receipt.exists())

