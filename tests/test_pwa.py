"""PWA HTTP assets and authentication; no external services or production data."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app

class PwaTests(unittest.TestCase):
    def test_authenticated_pwa_assets(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pwa-check-')
        try:
            with patch.dict(os.environ, {'BASIC_AUTH_USER': 'pwa-test', 'BASIC_AUTH_PASSWORD': 'pwa-check-password'}):
                client = TestClient(create_app(Path(self.temp.name) / 'study.db'))
                paths = ['/', '/static/manifest.webmanifest']
                for path in paths:
                    self.assertEqual(client.get(path).status_code, 401, path)
                    self.assertEqual(client.get(path, auth=('pwa-test', 'wrong')).status_code, 401, path)
                page = client.get('/', auth=('pwa-test', 'pwa-check-password'))
                self.assertEqual(page.status_code, 200)
                self.assertIn('href="/static/manifest.webmanifest" crossorigin="use-credentials"', page.text)
                self.assertIn('name="theme-color"', page.text)
                response = client.get('/static/manifest.webmanifest', auth=('pwa-test', 'pwa-check-password'))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['content-type'].split(';')[0], 'application/manifest+json')
                manifest = response.json()
                self.assertEqual(manifest['name'], 'passpath')
                self.assertEqual(manifest['id'], '/')
                self.assertEqual(manifest['start_url'], '/')
                self.assertEqual(manifest['scope'], '/')
                self.assertEqual(manifest['display'], 'standalone')
                pngs = [icon for icon in manifest['icons'] if icon['type'] == 'image/png']
                self.assertEqual({i['sizes'] for i in pngs}, {'192x192', '512x512'})
                for icon in pngs:
                    # Use a fresh client: session cookies from earlier requests must not hide an auth regression.
                    anonymous = TestClient(client.app)
                    self.assertEqual(anonymous.get(icon['src']).status_code, 401, icon['src'])
                    image = client.get(icon['src'], auth=('pwa-test', 'pwa-check-password'))
                    self.assertEqual(image.status_code, 200)
                    self.assertEqual(image.headers['content-type'].split(';')[0], 'image/png')
                    self.assertEqual(image.content[:8], b'\x89PNG\r\n\x1a\n')
                    dimensions = struct.unpack('>II', image.content[16:24])
                    self.assertEqual(dimensions, tuple(map(int, icon['sizes'].split('x'))))
            with patch.dict(os.environ, {'BASIC_AUTH_PASSWORD': ''}):
                anonymous = TestClient(client.app)
                for path in paths + [i['src'] for i in pngs]:
                    self.assertEqual(anonymous.get(path).status_code, 401)
        finally:
            client.app.state.db.conn.close()
            self.temp.cleanup()


if __name__ == '__main__':
    unittest.main()
