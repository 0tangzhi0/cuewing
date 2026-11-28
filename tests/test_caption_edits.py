import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from batch import BatchWorker
from editorial import corrected_rows,save_translation
from storage import job_directory,write_json
from transcript import TranscriptRequest


class CaptionEditsTests(unittest.TestCase):
    def test_source_only_package_applies_spelling_without_starting_translation(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as root, patch('storage.DATA',Path(root)):
            source=Path(root)/'video.mp4'
            source.touch()
            job=job_directory(source,'en')
            clip={'title':'电脑名字','category':'chat','start':1,'end':4}
            raw=(1,3,'My Think Pat.','我的电脑。')
            write_json(TranscriptRequest(source,'en',1000,4000,0).cache_file(job),[raw])
            save_translation(job,0,raw,None,original='My ThinkPad.')
            self.assertEqual(corrected_rows(job,0,[raw])[0][3],'我的电脑。')
            worker=BatchWorker(source,'en',0,app.font(),package={'srt_en'})
            with patch('batch.bilingual_transcript',side_effect=AssertionError):
                worker.produce_clip(source,job,Path(root),1,1,clip)
            subtitle=(Path(root)/'01_电脑名字'/'原文字幕.srt').read_text(encoding='utf8')
            self.assertIn('My ThinkPad.',subtitle)
            self.assertNotIn('Think Pat',subtitle)
            self.assertNotIn('我的电脑',subtitle)

