import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app import ReplayWindow
from review import ReviewStore


class WorkspaceLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui=QApplication.instance() or QApplication([])

    def test_compact_review_layout_and_empty_filter(self):
        with tempfile.TemporaryDirectory() as folder:
            window=ReplayWindow()
            try:
                window.resize(900,640)
                window.show()
                self.gui.processEvents()
                self.assertIs(window.list_stack.currentWidget(),window.empty)
                self.assertLessEqual(window.minimumSizeHint().width(),900)
                self.assertLessEqual(window.minimumSizeHint().height(),640)
                clip={'category':'chat','start':10,'end':60,'title':'这个名字还要带上「我的」','summary':'简介','basis':'transcript'}
                window.drafts=ReviewStore(Path(folder)/'jobs'/'test')
                window.clips=[clip]
                window.refresh_table()
                self.assertIs(window.list_stack.currentWidget(),window.table)
                self.assertEqual(window.table.item(0,0).text(),clip['title'])
                self.assertIn('待审',window.table.item(0,0).data(Qt.ItemDataRole.AccessibleDescriptionRole))
                self.assertTrue(window.points_bar.isHidden())
                window.show_review_points({'highlight':23000})
                self.assertFalse(window.points_bar.isHidden())
                self.assertFalse(window.point_buttons['highlight'].isHidden())
                self.assertTrue(window.point_buttons['setup'].isHidden())
                window.set_filter('song')
                self.assertIs(window.list_stack.currentWidget(),window.empty)
                self.assertIn('当前筛选',window.empty.text())
            finally:
                window.close()

