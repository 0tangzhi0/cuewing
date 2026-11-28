import unittest

from transcript import render_srt


class SubtitleTests(unittest.TestCase):
    def test_srt_is_relative_to_the_cut_and_respects_both_boundaries(self):
        rows = [(6.9, 7.9, 'Before', '之前'), (8.9, 10.135, 'Wait there', '等一下'),
                (10.786, 13.2, 'I fell', '我掉下去了'), (12.2, 14.0, 'After', '之后')]
        self.assertEqual(
            render_srt(rows, 9000, 12000, 'bilingual'),
            '1\n00:00:00,000 --> 00:00:01,135\n等一下\nWait there\n\n'
            '2\n00:00:01,786 --> 00:00:03,000\n我掉下去了\nI fell\n',
        )

    def test_each_language_can_be_written_separately(self):
        rows = [(4, 5, '  Good\nnews  ', '有好消息')]
        self.assertEqual(render_srt(rows, 3000, 6000, 'original'),
                         '1\n00:00:01,000 --> 00:00:02,000\nGood news\n')
        self.assertEqual(render_srt(rows, 3000, 6000, 'chinese'),
                         '1\n00:00:01,000 --> 00:00:02,000\n有好消息\n')
        self.assertEqual(render_srt([(4, 5, 'News', '')], 3000, 6000, 'bilingual'), '')
