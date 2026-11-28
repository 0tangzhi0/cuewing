import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from app import ReplayWindow
from review import ReviewStore,clip_id


class ReviewQueueTests(unittest.TestCase):
    def test_empty_export_explains_real_review_decisions(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            window=ReplayWindow()
            try:
                window.drafts=ReviewStore(Path(temp)/'jobs'/'q')
                window.batch_succeeded(0)
                self.assertIn('尚未找到',window.status.text())
                base={'title':'台词','category':'chat','start':0,'end':8,'reserve':True}
                skipped={**base,'start':12,'end':23}
                window.drafts.save(skipped,state='skip')
                window.clips=[base,skipped]
                window.batch_succeeded(0)
                self.assertIn('1 条备选待审',window.status.text())
                self.assertIn('1 条已跳过',window.status.text())
                window.start_button.setText('继续补查')
                window.batch_succeeded(0)
                self.assertIn('继续补查',window.status.text())
            finally:
                window.close()

    def test_pending_filter_advances_and_undo_keeps_edited_ranges(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            w=ReplayWindow()
            try:
                w.drafts=ReviewStore(Path(temp)/'jobs'/'q')
                def clip(t):
                    return {'start':t,'end':t+20,'category':'chat','basis':'transcript','title':str(t),'summary':'简介'}
                first,second,third=clip(0),clip(40),clip(90)
                w.drafts.save(first,ranges=[(0,5000),(9000,15000)])
                w.drafts.save(second,state='skip')
                w.clips=[first,second,third]
                w.review_filter.setCurrentIndex(w.review_filter.findData('pending'))
                w.refresh_table()
                with patch.object(w,'preview_row') as preview:
                    w.apply_review('keep',True)
                    self.assertEqual(clip_id(w.editing_clip),clip_id(third))
                    preview.assert_called_once()
                w.undo_review()
                self.assertEqual(w.drafts.state(first),'pending')
                self.assertEqual(clip_id(w.editing_clip),clip_id(first))
                self.assertEqual(len(w.drafts.effective_clip(first)['ranges']),2)
                w.apply_review('keep')
                other=ReviewStore(w.drafts.job)
                other.save(first,state='context')
                w.undo_review()
                self.assertEqual(ReviewStore(w.drafts.job).state(first),'context')
                self.assertEqual(w.drafts.state(first),'context')
                self.assertFalse(w.review_history)
            finally:w.close()

