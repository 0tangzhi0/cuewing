import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import analysis
from storage import job_directory,write_json


class SpeechModeTests(unittest.TestCase):
    def test_unique_recommendations_filter_handles_unfinished_and_overlapping_modes(self):
        from PySide6.QtWidgets import QApplication
        from app import ReplayWindow
        from review import ReviewStore
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            w=ReplayWindow()
            try:
                w.drafts=ReviewStore(Path(temp)/'jobs'/'q')
                def clip(start,end,**extra):
                    return {'start':start,'end':end,'category':'chat','title':str(start),'summary':'简介','basis':'transcript',**extra}
                shared,unique,reserve=clip(2,24),clip(55,90),clip(130,140,reserve=True)
                w.clips=[shared,unique,reserve]
                def result(mode,clips):
                    write_json(analysis.result_path(w.drafts.job,mode),{'version':analysis.RESULT_VERSION,'mode':mode,'clips':clips})
                result('full',w.clips)
                w.clip_order.setCurrentIndex(w.clip_order.findData('exclusive'))
                self.assertIn('都完成后',w.empty.text())
                result('speech',[clip(4,25),clip(55,90,reserve=True),clip(55,90,category='game')])
                w.refresh_table()
                self.assertEqual(w.visible_clips,[unique])
            finally:
                w.close()

    def test_reuses_evidence_without_reading_video_and_can_still_upgrade_to_full(self):
        with tempfile.TemporaryDirectory() as temp, patch('storage.DATA',Path(temp)), patch('analysis.DATA',Path(temp)):
            source=Path(temp)/'replay.mp4'
            source.touch()
            job=job_directory(source,'en')
            rows=[[0,4,'Who took the chips?'],[4,11,'I rescued them from the plate.']]
            write_json(job/'audio-000.json',{'lines':rows,'cues':[]})
            engine=Mock()
            engine.vision=False
            def answer(prompt,schema,*picture):
                if schema is analysis.REVIEW_SCHEMA:return {'kind':'chat','first':1,'last':2,'strength':5}
                if schema is analysis.CHECK_SCHEMA:return {'kind':'玩笑','first':1,'last':2}
                if schema is analysis.EDITOR_SCHEMA:return {'decision':'highlight'}
                if schema is analysis.DESCRIPTION_SCHEMA:return {'title':'谁救走了薯片？','summary':'主播说是营救薯片。','hook':'营救薯片'}
                if schema is analysis.ANCHOR_SCHEMA:return {'line':2,'translation':'我把它们从盘子里救出来了。'}
                if schema is analysis.CLAIM_SCHEMA:return {'reason':'来自原话。','verdict':'有依据'}
                raise AssertionError(schema)
            engine.ask.side_effect=answer
            with patch('analysis.probe',return_value=(16,True,True)), patch('analysis.contact_sheet',side_effect=AssertionError), patch('analysis.motion_peaks',side_effect=AssertionError), patch('analysis.LocalAnalyzer') as model:
                model.return_value.__enter__.return_value=engine
                first=analysis.analyze(source,'en',Mock(),Mock(),mode='speech')
                self.assertEqual(len(first['clips']),1)
                self.assertEqual(first['mode'],'speech')
                self.assertFalse(model.call_args.args[2])
                self.assertEqual(analysis.completed_result(job,'speech'),first)
                self.assertIsNone(analysis.completed_result(job,'full'))
                again=analysis.analyze(source,'en',Mock(),Mock(),mode='speech')
                self.assertEqual(again,first)
                self.assertEqual(model.call_count,1)

