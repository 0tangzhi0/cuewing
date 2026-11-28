import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QImage
from PySide6.QtWidgets import QApplication

from app import ReplayWindow, STYLE
from batch import BatchWorker, PACKAGE_FILES
from cover import cover_record_path
from codex_cover import prepare_task
from editor_panels import cover_info, StoryFrames
from editorial import context_bounds, save_translation, update_mapping
from media import motion_peaks, probe
from review import ReviewStore, clip_id
from storage import job_directory, write_json
from transcript import TranscriptRequest, translate_group


class EditorialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')
        font = Path('C:/Windows/Fonts/msyh.ttc')
        if font.exists():
            QFontDatabase.addApplicationFont(str(font))
        cls.app.setFont(QFont('Microsoft YaHei UI', 10))
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch('storage.DATA', self.root))
        self.enterContext(patch('editorial.DATA', self.root))
        self.enterContext(patch('codex_cover.TASKS', self.root / 'requests'))
        self.source = self.root / 'replay.mp4'
        self.clip = dict(title='测试切片', category='game', summary='角色突然跳起', start=1, end=5,
                         basis='frames', strength=4)

    def video(self):
        with av.open(str(self.source), mode='w') as output:
            stream = output.add_stream('mpeg4', rate=12)
            stream.width, stream.height = 160, 90
            for i in range(72):
                pixels = np.full((90, 160, 3), 230 if 30 <= i < 42 else 24, dtype=np.uint8)
                output.mux(stream.encode(av.VideoFrame.from_ndarray(pixels, format='rgb24')))
            output.mux(stream.encode())
        return job_directory(self.source, 'en')

    def test_real_clip_motion_and_publication_package(self):
        job = self.video()
        peaks = motion_peaks(self.source, 0, 6, lambda: None)
        self.assertTrue(any(2.4 <= p <= 4.1 for p in peaks))
        strip = StoryFrames(self.source, 0, 6, peaks[0], None)
        frames = []
        strip.ready.connect(frames.extend, Qt.ConnectionType.DirectConnection)
        strip.run()
        self.assertEqual(len(frames), 3)
        row = [1.2, 2.5, 'Here we go', '走吧']
        cache = TranscriptRequest(self.source, 'en', 1000, 5000, 0).cache_file(job)
        write_json(cache, [row])
        save_translation(job, 0, row, '开始啦')
        worker = BatchWorker(self.source, 'en', 0, self.app.font(), reviewed_clips=[self.clip],
                             package=set(PACKAGE_FILES))
        self.assertEqual(worker.produce(), 1)
        folder = next(self.root.glob('*_成片/01_*'))
        self.assertEqual({f.name for f in folder.iterdir()}, set(PACKAGE_FILES.values()))
        self.assertIn('开始啦\nHere we go', (folder / '字幕.srt').read_text(encoding='utf8'))
        self.assertIn(self.clip['summary'], (folder / '投稿文案.txt').read_text(encoding='utf8'))
        self.assertTrue(probe(folder / '视频.mp4')[2])
        self.assertFalse(QImage(str(folder / '封面.png')).isNull())
        self.assertEqual(worker.produce(), 1)
        self.assertEqual(len(list(self.root.glob('*_成片*'))), 1)

    def test_context_glossary_and_cover_list(self):
        job = self.root / 'jobs' / 'example'
        write_json(job / 'audio-000.json', {'lines': [[0, 0.8, 'why?'], [1, 3, 'answer'], [5.1, 5.9, 'ha!']]})
        self.assertEqual(context_bounds(job, 1000, 5000, 6000, 0, 240000), (0, 5900))
        update_mapping(self.root / 'drafts' / 'glossary.json', {'Mew': '喵'})
        prompts = []
        translate_group([(0, 1, 'Hey Mew')], lambda prompt, _: prompts.append(prompt) or {'1': '嗨，喵'})
        self.assertIn('喵', prompts[0])
        path = cover_record_path(job, clip_id(self.clip))
        frame = QImage(100, 60, QImage.Format.Format_RGB32)
        frame.fill(0xff335566)
        task = prepare_task(path, '测试', '标题', 'high', frame)
        cache = {}
        self.assertEqual(cover_info(path, cache)[0], '等待 Codex')
        self.assertTrue(frame.save(str(task.result)))
        self.assertEqual(cover_info(path, cache)[0], '已出图')
        window = ReplayWindow()
        try:
            window.drafts = ReviewStore(job)
            window.clips = [self.clip]
            window.refresh_table()
            self.assertEqual(window.table.item(0, 3).text(), '已出图')
            self.assertFalse(window.table.item(0, 3).icon().isNull())
            window.publication.refresh()
            self.assertEqual(window.publication.thumb.text(),'导出使用自动封面')
            self.assertGreaterEqual(window.detail_tabs.indexOf(window.publication), 0)
            window.resize(960, 700)
            window.show()
            self.app.processEvents()
            self.assertLessEqual(window.minimumSizeHint().width(), 960)
        finally:
            window.close()

