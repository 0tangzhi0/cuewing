import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from analysis import (ModelResponseError, Paused, SELECTION_VERSION, completed_result, describe_clips,
                      review_candidates, select_candidates, trim_context_tail, validate_selections, verify_dialogue,
                      verify_recommendations)
from storage import write_json


class HighlightReviewTests(unittest.TestCase):
    def setUp(self):
        self.lines = [(18, 23, 'Did you steal my fries?'),
                      (23, 28, 'No, I rescued them from your plate.')]
        self.status = Mock()
        self.check = Mock()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.job = Path(directory.name)

    def select_highlight(self, last=2):
        write_json(self.job / 'audio-000.json', {'lines': self.lines, 'cues': []})
        ask = Mock(side_effect=[
            {'kind': 'chat', 'first': 1, 'last': last, 'strength': 5},
            {'kind': '玩笑', 'first': 1, 'last': last},
            {'decision': 'highlight'},
        ])
        candidates = review_candidates(self.job, 60, [], ask, self.status, self.check)
        verified = verify_recommendations(self.job, candidates, self.lines, [], 60, ask, self.status, self.check)
        selected = select_candidates(self.job, verified, self.lines, 3, ask, self.status, self.check)
        self.assertEqual(len(selected), 1)
        self.assertEqual((selected[0]['start'], selected[0]['end']), (17.65, 28.45))
        return selected

    def test_complete_highlight_can_fit_in_one_transcript_line(self):
        self.lines = [(18, 28, 'Did you steal my fries? No, I rescued them from your plate.')]
        self.select_highlight(last=1)

    def test_clip_recovers_setup_and_reply_from_neighboring_windows(self):
        lines = [
            (235, 239, "I bet I can catch the fries from here."),
            (240, 244, "Okay, toss them over."),
            (245, 248, "Oh, I"),
            (248.4, 250, "caught them with my sleeve."),
            (255, 259, "Anyway, what should we play next?"),
        ]
        clip = {'start': 239.65, 'end': 244.45, 'category': 'chat', 'basis': 'transcript'}
        ask = Mock(return_value={'kind': '反转', 'first': 1, 'last': 3})
        result = verify_dialogue(clip, lines, [], 300, ask)
        self.assertIn(lines[0][2], ask.call_args.args[0])
        self.assertIn(lines[3][2], ask.call_args.args[0])
        self.assertEqual((result['start'], result['end']), (234.65, 250.45))

    def test_context_cannot_replace_a_candidate_with_an_unrelated_neighbor(self):
        lines = [(20, 28, 'This bridge is starting to fall.'), (35, 46, 'A different story happened later.')]
        clip = {'start': 19.65, 'end': 28.45, 'category': 'game', 'basis': 'transcript'}
        ask = Mock(return_value={'kind': '故事', 'first': 2, 'last': 2})
        self.assertIsNone(verify_dialogue(clip, lines, [], 60, ask))

    def test_extended_tail_keeps_the_payoff_and_stops_at_the_next_exchange(self):
        lines = [
            (20, 26, "Everyone stay here. I can do this myself."),
            (27, 29, "Wait, this is harder than I thought."),
            (30, 32, "Oh no, I can't do this myself."),
            (35, 37, 'Yes, I do remember you, Daniel.'),
            (38, 41, 'What did you want to ask me?'),
        ]
        candidate = {'start': 19.65, 'end': 29.45}
        verified = {'start': 19.65, 'end': 41.45}
        self.assertEqual(trim_context_tail(candidate, verified, lines)['end'], 32.45)

    def test_missing_or_bad_description_cannot_remove_a_highlight(self):
        selected = self.select_highlight()
        for response in (
            Mock(side_effect=ModelResponseError('Incomplete JSON')),
            Mock(side_effect=RuntimeError('Model unavailable')),
            Mock(return_value={'title': 'Fries', 'summary': '全场爆笑'}),
        ):
            with self.subTest(response=response):
                result = describe_clips(selected, self.lines, response, self.status, self.check)
                self.assertEqual(len(result), 1)
                self.assertEqual((result[0]['start'], result[0]['end']), (17.65, 28.45))
                self.assertEqual(result[0]['title'], '精彩闲聊 00:00:17')
                self.assertIn('简介暂缺', result[0]['summary'])

    def test_failed_review_does_not_cache_an_empty_decision(self):
        write_json(self.job / 'audio-000.json', {'lines': self.lines, 'cues': []})
        ask = Mock(side_effect=ModelResponseError('Incomplete JSON'))
        with self.assertRaises(ModelResponseError):
            review_candidates(self.job, 60, [], ask, self.status, self.check)
        self.assertEqual(list(self.job.glob('review-*.json')), [])

    def test_valid_title_and_summary_describe_the_selected_range(self):
        selected = self.select_highlight()
        description = {'title': '薯条救援', 'summary': '有人调侃自己只是在救薯条。'}
        result = describe_clips(selected, self.lines, Mock(return_value=description), self.status, self.check)
        self.assertEqual(result[0]['title'], description['title'])
        self.assertEqual(result[0]['summary'], description['summary'])

    def test_primary_selection_can_propose_a_clip_without_copy(self):
        proposal = {'start': 17, 'end': 30, 'category': 'chat', 'basis': 'transcript', 'strength': 4}
        result = validate_selections({'clips': [proposal]}, self.lines, [], [], 0, 40, 0, 40)
        self.assertEqual(len(result), 1)

    def test_ordinary_material_can_still_leave_the_list_empty(self):
        selected = self.select_highlight()
        for path in self.job.glob('editor-*.json'):
            path.unlink()
        ask = Mock(return_value={'decision': 'ordinary'})
        self.assertEqual(select_candidates(self.job, selected, self.lines, 3, ask, self.status, self.check), [])

    def test_pause_during_description_is_respected(self):
        selected = self.select_highlight()
        with self.assertRaises(Paused):
            describe_clips(selected, self.lines, Mock(side_effect=Paused), self.status, self.check)

    def test_stale_empty_cache_is_rechecked(self):
        write_json(self.job / 'result.json', {'version': 10, 'duration': 60, 'clips': []})
        write_json(self.job / f'review-000-v{SELECTION_VERSION - 1}.json', [])
        self.assertIsNone(completed_result(self.job))
        self.select_highlight()


if __name__ == '__main__':
    unittest.main()
