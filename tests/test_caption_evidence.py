import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from analysis import audit_copy
from inference import ModelResponseError
from transcript import caption_chunks, join_caption_fragments, render_srt


class CaptionEvidenceTests(unittest.TestCase):
    def test_clipped_boundary_keeps_only_words_in_cut_and_natural_short_replies(self):
        words = [[0, .3, ' No'], [.4, .7, ' way.'], [1.5, 1.8, ' Yes.']]
        line = (0, 1.8, 'No way. Yes.')
        self.assertEqual(caption_chunks(line, words, 1.4, 2), [(1.5, 1.8, 'Yes.')])
        self.assertEqual(caption_chunks((1.5, 1.8, 'Yes.'), [], 1.4, 2), [(1.5, 1.8, 'Yes.')])
        self.assertEqual(caption_chunks((0, 5, 'Old intro.'), [], 4.8, 6), [])
        self.assertEqual(caption_chunks(line, words, 0, 2, True), [line])
        chinese = [[0, .3, '真的'], [.4, .8, '吗？'], [1.4, 1.8, '对。']]
        self.assertEqual(caption_chunks((0,1.8,'真的吗？对。'), chinese, 0,.9), [(0,.8,'真的吗？')])

    def test_short_incomplete_word_groups_join_only_when_unedited(self):
        first, rest = (1,1.5,'can my'), (1.5,5,'laptop handle this?')
        self.assertEqual(join_caption_fragments([first,rest],{first,rest}),[(1,5,'can my laptop handle this?')])
        self.assertEqual(join_caption_fragments([first,rest],{rest}),[first,rest])

    def test_srt_language_and_visible_cues(self):
        rows = [(0,5,'Previous sentence.','上一句。'),(4.9,5.2,'Yes.','对。')]
        for mode, expected in [('original','Yes.'),('chinese','对。'),('bilingual','对。\nYes.')]:
            self.assertEqual(render_srt(rows,4800,6000,mode), f'1\n00:00:00,100 --> 00:00:00,400\n{expected}\n')

    def test_invalid_anchor_cannot_reinstate_an_unsupported_title(self):
        clip={'start':0,'end':12,'basis':'transcript','category':'chat','title':'观众逼她改名','summary':'她介绍了新电脑。'}
        lines=[[0,1,'Oh!'],[2,4,'I bought a laptop yesterday.']]
        with tempfile.TemporaryDirectory() as folder:
            ask=Mock(side_effect=[{'line':1234,'translation':'无关'}, {'verdict':'无依据'},
                                  {'verdict':'有依据'}, {'translation':'我昨天买了一台笔记本。'}])
            fixed=audit_copy(clip,lines,ask,Path(folder))
            self.assertEqual(fixed['title'],'我昨天买了一台笔记本。')
            self.assertEqual(fixed['title_evidence']['original'],lines[1][2])
            self.assertEqual(fixed['draft_title'],clip['title'])
            self.assertEqual(fixed['summary'],clip['summary'])

    def test_copy_audit_edits_each_field_without_dropping_selected_clip(self):
        clip={'start':0,'end':12,'basis':'transcript','category':'chat','title':'观众逼她改名','summary':'她介绍了新电脑。'}
        lines=[[2,6,'I named my laptop.']]
        with tempfile.TemporaryDirectory() as folder:
            directory=Path(folder)
            fail=Mock(side_effect=ModelResponseError('unavailable'))
            self.assertTrue(audit_copy(clip,lines,fail,directory)['copy_needs_review'])
            ask=Mock(side_effect=[{'line':1,'translation':'我给电脑起了个名字。'},
                                  {'reason':'原话没有观众要求。','verdict':'无依据'},
                                  {'reason':'原话在介绍电脑。','verdict':'有依据'}])
            fixed=audit_copy(clip,lines,ask,directory)
            self.assertEqual(fixed['title'],'我给电脑起了个名字。')
            self.assertEqual(fixed['summary'],clip['summary'])
            self.assertEqual(fixed['title_evidence']['original'],lines[0][2])
            self.assertEqual(fixed['title_evidence']['start'],2000)
            self.assertEqual(audit_copy(clip,lines,fail,directory),fixed)
            self.assertEqual(fail.call_count,1)

