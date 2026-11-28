import tempfile
import unittest
from pathlib import Path
from editorial import save_translation
from storage import write_json
from transcript_search import search, searchable_rows


class TranscriptSearchTests(unittest.TestCase):
    def test_track_scope_joined_query_and_manually_corrected_text(self):
        with tempfile.TemporaryDirectory() as temp:
            job=Path(temp)/'jobs'/'demo'
            write_json(job/'audio-000.json',{'lines':[[2,3,'My new laptop.'],[3.4,4.2,'Its name is Mai.'],[10,11,'Good night.']]})
            row=[2,3,'My new laptop.','旧译文']
            write_json(job/'transcript-0-2000-3000-v2.json',[row])
            write_json(job/'transcript-0-2000-3000-v2-points-abc.json',{'setup':2})
            save_translation(job,0,row,'我的新笔记本')
            write_json(job/'transcript-1-8000-9000-v2.json',[[8,9,'Other track','另一条音轨']])
            rows=searchable_rows(job,0)
            self.assertEqual(len(rows),3)
            self.assertEqual(search(rows,'笔记本')[0][:2],(2000,3000))
            self.assertEqual(search(rows,'LAPTOP mai')[0][:2],(2000,4200))
            self.assertFalse(search(rows,'另一条'))
            self.assertFalse(search(rows,'旧译文'))
            self.assertFalse(search(rows,'laptop night'))
            self.assertEqual(len(searchable_rows(job,1)),1)
            save_translation(job,0,row,'我的新笔记本',original='My new ThinkPad.')
            indexed=searchable_rows(job,0)
            self.assertEqual(len(indexed),3)
            self.assertFalse(search(indexed,'laptop'))
            self.assertEqual(search(indexed,'ThinkPad')[0][2],'My new ThinkPad.')
            save_translation(job,0,row,'我的新 ThinkPad')
            self.assertEqual(search(searchable_rows(job,0),'ThinkPad')[0][2],'My new ThinkPad.')

