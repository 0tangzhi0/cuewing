import base64
import io
import json
import unittest

from PIL import Image
from PySide6.QtGui import QImage

from cloud_cover import IMAGE_EDIT_URL, IMAGE_MODEL, illustration_request, illustration_response


class CloudCoverTests(unittest.TestCase):
    def test_request_sends_only_the_selected_stills_and_scene(self):
        frame = QImage(64, 64, QImage.Format.Format_RGB32)
        frame.fill(0xff456789)
        request, body = illustration_request('mock-secret', '蹦床放在熔岩旁', 'medium', frame, reference=frame)
        payload = json.loads(body)
        self.assertEqual(request.url().toString(), IMAGE_EDIT_URL)
        self.assertEqual(bytes(request.rawHeader('Authorization')), b'Bearer mock-secret')
        self.assertNotIn(b'mock-secret', body)
        self.assertEqual(payload['model'], IMAGE_MODEL)
        self.assertEqual(payload['size'], '1536x864')
        self.assertEqual(payload['n'], 1)
        self.assertEqual(len(payload['images']), 2)
        self.assertTrue(all(image['image_url'].startswith('data:image/jpeg;base64,') for image in payload['images']))
        self.assertIn('蹦床放在熔岩旁', payload['prompt'])

    def test_decodes_an_image_and_keeps_server_error_details_out_of_the_ui(self):
        buffer = io.BytesIO()
        Image.new('RGB', (160, 90), 'orange').save(buffer, 'PNG')
        encoded = base64.b64encode(buffer.getvalue()).decode('ascii')
        image = illustration_response(200, json.dumps({'data': [{'b64_json': encoded}]}).encode())
        self.assertEqual((image.width(), image.height()), (160, 90))
        with self.assertRaisesRegex(ValueError, '密钥无效'):
            illustration_response(401, b'{"error": {"message": "mock-secret"}}')
        with self.assertRaisesRegex(ValueError, '没有返回可读取'):
            illustration_response(200, b'{"data": [{"b64_json": "not an image"}]}')
