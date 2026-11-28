import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from analysis import (describe_clips, recommended_and_reserves, review_candidates, WINDOW)
from storage import write_json


class ShortlistTests(unittest.TestCase):
    def clip(self, at, strength=4):
        return {'start': at, 'end': at+15, 'strength': strength, 'category': 'chat', 'basis':'transcript'}

    def test_tie_distribution_keeps_late_highlights_and_every_approved_candidate(self):
        clips = [self.clip(i*WINDOW) for i in range(30)]
        clips[6]['strength']=5
        ranked=recommended_and_reserves(clips,12)
        self.assertEqual(len(ranked),30)
        self.assertEqual(len({c['start'] for c in ranked}),30)
        self.assertEqual(ranked[0]['start'],clips[6]['start'])
        selected=[c for c in ranked if not c.get('reserve')]
        self.assertEqual(len(selected),12)
        self.assertIn(clips[-1]['start'],[c['start'] for c in selected])
        self.assertEqual(recommended_and_reserves([],12),[])

    def test_visual_only_candidates_require_manual_review_even_when_slots_are_empty(self):
        only_frames = {**self.clip(10,5), 'basis':'frames'}
        items = recommended_and_reserves([only_frames,self.clip(100)],12)
        self.assertFalse(items[0].get('reserve'))
        self.assertTrue(items[1]['visual_review'])
        self.assertTrue(items[1]['reserve'])
        self.assertTrue(recommended_and_reserves([only_frames],12)[0]['reserve'])

    def test_coverage_skips_only_the_window_already_represented(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=Path(tmp)
            for i in range(5):
                t=i*WINDOW
                write_json(job/f'audio-{i:03d}.json',{'lines':[[t,t+12,'A clear exchange here.']]})
            ask=Mock(return_value={'kind':'none','first':0,'last':0,'strength':1})
            result=review_candidates(job,WINDOW*5,[],ask,Mock(),Mock(),covered=[self.clip(t*WINDOW) for t in range(3)])
            self.assertEqual(result,[])
            self.assertEqual(ask.call_count,2)

    def test_reusable_description_and_optional_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=Path(tmp)
            clip=self.clip(0)
            ask=Mock(return_value={'title':'薯条到底是谁的？','summary':'主播解释了自己的说法。','hook':'把偷薯条说成营救薯条。'})
            lines=[[0,10,'I rescued your fries.']]
            first=describe_clips([clip],lines,ask,Mock(),Mock(),job)
            second=describe_clips([{**clip,'reserve':True}],lines,ask,Mock(),Mock(),job)
            self.assertEqual(ask.call_count,1)
            self.assertEqual(first[0]['hook'],second[0]['hook'])
            self.assertTrue(second[0]['reserve'])

