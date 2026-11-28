import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import codex_cover
from cover import CoverDialog
from storage import read_json


class CodexCoverTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.enterContext(patch.object(codex_cover, 'PROJECT_ROOT', self.root))
        self.enterContext(patch.object(codex_cover, 'TASKS', self.root / '.codex-cover-requests'))
        self.record = self.root / 'drafts' / 'video-covers' / 'test.json'
        self.frame = QImage(120, 70, QImage.Format.Format_RGB32)
        self.frame.fill(0xffcc5522)

    def test_request_persists_only_selected_materials_and_can_be_resumed(self):
        task = codex_cover.prepare_task(self.record, '熔岩旁的蹦床', '往哪放啊？', 'high',
                                        self.frame, reference=self.frame)
        request = read_json(task.folder / 'request.json')
        self.assertEqual(request['materials'], {'frame': 'frame.jpg', 'style': 'style.jpg'})
        self.assertTrue(all((task.folder / name).is_file() for name in request['materials'].values()))
        self.assertIn('内置的图像生成工具', task.instruction())
        self.assertIn(f'{task.folder.name}/cover.png', task.instruction())
        self.assertEqual(codex_cover.latest_task(self.record), task)
        self.assertIsNone(codex_cover.latest_task(self.record.with_name('other.json')))

    def test_only_a_complete_png_is_imported(self):
        task = codex_cover.prepare_task(self.record, '测试场景', '测试标题', 'medium', self.frame)
        self.assertIsNone(task.image())
        task.result.write_bytes(b'\x89PNG\r\n\x1a\n')
        self.assertIsNone(task.image())
        self.assertTrue(self.frame.save(str(task.result), 'PNG'))
        result = task.image()
        self.assertIsNotNone(result)
        self.assertEqual(result.size(), self.frame.size())

    def test_editor_imports_previous_result_while_newer_request_is_pending(self):
        type(self).app = QApplication.instance() or QApplication([])
        previous = codex_cover.prepare_task(self.record, '测试场景', '测试标题', 'medium', self.frame)
        current = codex_cover.prepare_task(self.record, '测试场景', '测试标题', 'medium', self.frame)
        clip = {'start': 0, 'end': 5, 'title': '测试标题', 'category': 'chat'}
        with patch('cover.cover_record_path', return_value=self.record), patch.object(CoverDialog, 'start_worker'):
            editor = CoverDialog(self.root / 'video.mp4', clip, None, job=self.root, key='clip')
        self.addCleanup(editor.reject)
        editor.show_frames([(1, self.frame)])
        editor.check_codex_result()
        self.assertEqual(editor.options.count(), 0)

        self.assertTrue(self.frame.save(str(previous.result), 'PNG'))
        editor.check_codex_result()
        self.assertEqual(editor.options.itemAt(1).widget().text(), '上次 Codex 插画')
        self.assertEqual(editor.codex_task, current)

        newer_image = self.frame.copy()
        newer_image.fill(0xff441199)
        self.assertTrue(newer_image.save(str(current.result), 'PNG'))
        editor.check_codex_result()
        choice = editor.options.itemAt(1).widget()
        self.assertEqual(choice.text(), 'Codex 插画')
        choice.click()
        self.assertEqual(editor.artwork.pixel(0, 0), newer_image.pixel(0, 0))
        editor.apply_button.click()
        self.assertTrue(read_json(self.record)['use_in_batch'])
