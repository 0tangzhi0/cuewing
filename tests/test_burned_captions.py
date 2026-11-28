import unittest
from burned_captions import render_overlay


class BurnedCaptionTests(unittest.TestCase):
    def test_cues_on_edited_timeline_and_literal_source_text(self):
        rows=[(0,1.5,'First','第一句'),(1.5,3.7,r'{\pos(4,5)}Second','第二句')]
        both=render_overlay(rows,True)
        self.assertIn(r'第二句\N{\fs30}｛＼pos(4,5)｝Second',both)
        self.assertIn('0:00:01.50,0:00:03.70',both)
        self.assertNotIn('｝Second',render_overlay(rows,False))
        self.assertEqual(render_overlay([],False),'')

