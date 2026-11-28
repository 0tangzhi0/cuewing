import unittest

from PySide6.QtGui import QColor, QImage

from cover import generated_options


class CoverDesignTests(unittest.TestCase):
    def setUp(self):
        game = QImage(320, 180, QImage.Format.Format_RGB32)
        game.fill(QColor('red'))
        face = QImage(320, 180, QImage.Format.Format_RGB32)
        face.fill(QColor('blue'))
        self.frames = [(2.0, game), (5.0, face)]
        self.clip = {'title': '蹦床放反了？', 'category': 'game'}

    def test_game_and_expression_can_come_from_different_times(self):
        notes = {'frame': 1, 'portrait_frame': 2, 'x1': 300, 'y1': 150, 'x2': 600, 'y2': 850,
                 'titles': ['你这蹦床往哪放啊？']}
        first, _, _ = generated_options(self.frames, [1, 0], notes, self.clip)
        self.assertEqual(first.when, 2.0)
        self.assertEqual(first.title, notes['titles'][0])
        self.assertEqual((first.layout, first.style, first.position), ('split', 'clean', 'bottom_left'))
        self.assertEqual(first.portrait.pixelColor(0, 0), QColor('blue'))

    def test_unusable_portrait_returns_a_framed_cover_and_keeps_user_crop(self):
        notes = {'portrait_frame': 2, 'x1': 950, 'y1': 50, 'x2': 1150, 'y2': 650}
        options = generated_options(self.frames, [0, 1], notes, self.clip)
        self.assertEqual(len(options), 3)
        self.assertEqual(options[0].title, self.clip['title'])
        self.assertIsNone(options[0].portrait)
        self.assertEqual(options[0].layout, 'overlay')
        picked = self.frames[0][1].copy(30, 30, 100, 110)
        with_crop = generated_options(self.frames, [0, 1], notes, self.clip, picked)
        self.assertIs(with_crop[0].portrait, picked)
        self.assertEqual(with_crop[0].layout, 'split')
