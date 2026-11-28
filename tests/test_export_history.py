import tempfile
import unittest
from pathlib import Path
from batch import published_folders
from storage import write_json


class ExportHistoryTests(unittest.TestCase):
    def test_package_dialog_selects_all_three_srt_files(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication,QComboBox,QDialog
        from editor_panels import package_dialog
        app=QApplication.instance() or QApplication([])
        def choose(dialog):
            language=next(box for box in dialog.findChildren(QComboBox) if box.accessibleName()=='SRT 字幕语言')
            language.setCurrentIndex(language.findText('中英双语、中文、原文各一份'))
            return 1
        with patch.object(QDialog,'exec',choose):
            self.assertEqual(package_dialog(None,1,[]),{'video','cover','copy','srt','srt_zh','srt_en'})

    def test_restore_only_missing_delivery_without_reencoding_existing_video(self):
        from unittest.mock import patch
        from batch import BatchWorker
        with tempfile.TemporaryDirectory() as base:
            root=Path(base)
            source=root/'archive.mp4'
            clip={'title':'片段','start':1,'end':6,'summary':'已经校对'}
            dest=root/'成片'
            delivery=dest/'01_片段'
            delivery.mkdir(parents=True)
            video=delivery/'视频.mp4'
            video.write_bytes(b'original user video')
            worker=BatchWorker(source,'en',0,'',package={'video','copy','burn_zh'})
            with patch('storage.DATA',root/'data'),patch.object(worker,'check_source'),patch('batch.ClipEncoder') as encoder,patch('batch.bilingual_transcript') as translate:
                worker.produce_clip(source,root/'job',dest,1,1,clip)
                self.assertEqual(video.read_bytes(),b'original user video')
                self.assertIn('已经校对',(delivery/'投稿文案.txt').read_text(encoding='utf8'))
                encoder.assert_not_called()
                translate.assert_not_called()
                (delivery/'投稿文案.txt').write_text('手改文案',encoding='utf8')
                worker.produce_clip(source,root/'job',dest,1,1,clip)
                self.assertEqual((delivery/'投稿文案.txt').read_text(encoding='utf8'),'手改文案')

    def test_reopen_uses_only_finished_own_batches(self):
        with tempfile.TemporaryDirectory() as base:
            root=Path(base)
            job=root/'jobs'/'fixture'
            source=root/'archive.mp4'
            source.touch()
            for i,name in enumerate(['archive_成片','archive_成片_2','../other','other_成片','archive_成片']):
                write_json(job/f'batch-{i}.json',name)
            complete=root/'archive_成片'/'01_片段'
            complete.mkdir(parents=True)
            (complete/'中文字幕.srt').write_text('测试')
            (root/'archive_成片_2'/'.replay-batch-xyz').mkdir(parents=True)
            self.assertEqual(published_folders(source,job),[(complete.parent,[complete])])

