import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
from batch import selected_cover_bytes
from cover import cover_record_path, encode_image
from delivery_preview import DeliveryPreview
from review import clip_id
from storage import write_json


class DeliveryPreviewTests(unittest.TestCase):
    def test_small_preview_matches_the_selected_export_image_after_trimming(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            job=Path(temp)/'jobs'/'check'
            clip={'start':1,'end':4,'category':'chat','title':'标题','summary':'简介'}
            path=cover_record_path(job,clip_id(clip))
            image=QImage(320,180,QImage.Format.Format_RGB32)
            image.fill(QColor('red'))
            write_json(path,{'image':encode_image(image)})
            effective={**clip,'start':1.5,'review_id':clip_id(clip)}
            preview=DeliveryPreview(None,Path('source.mp4'),job,effective,2.5)
            self.assertTrue(selected_cover_bytes(job,effective))
            preview.copy_menu.actions()[0].trigger()
            self.assertEqual(app.clipboard().text(),'标题')
            preview.copy_menu.actions()[1].trigger()
            self.assertEqual(app.clipboard().text(),'简介')
            errors=[]
            preview.reader.failed.connect(errors.append)
            with patch('delivery_preview.automatic_cover',side_effect=AssertionError):
                preview.reader.run()
                app.processEvents()
            self.assertFalse(preview.image.isNull(),errors)
            self.assertEqual(preview.art.pixmap().width(),176)
            preview.width_choice.setCurrentIndex(1)
            self.assertEqual(preview.art.pixmap().width(),320)
            self.assertEqual(preview.image.pixelColor(0,0),QColor('red'))
            alternative=Path(temp)/'备选.png'
            image.fill(QColor('blue'))
            self.assertTrue(image.save(str(alternative)))
            preview.read_alternative(alternative)
            self.assertEqual(preview.alt_art.pixmap().width(),320)
            self.assertEqual(preview.alternative.pixelColor(0,0),QColor('blue'))
            self.assertEqual(preview.image.pixelColor(0,0),QColor('red'))
            preview.width_choice.setCurrentIndex(0)
            self.assertEqual(preview.alt_art.pixmap().width(),176)
            self.assertFalse(preview.duration_badges[1].isHidden())
            preview.badges.setChecked(False)
            self.assertTrue(preview.duration_badges[0].isHidden())
            self.assertEqual(QImage.fromData(selected_cover_bytes(job,effective)).pixelColor(0,0),QColor('red'))
            write_json(path,{'image':base64.b64encode(b'broken').decode()})
            self.assertEqual(selected_cover_bytes(job,effective),b'')
            preview.close()

