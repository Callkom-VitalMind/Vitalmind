import io
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch
import review_live_window as bridge

class EndpointTests(unittest.TestCase):
    def test_lan_endpoint(self):
        seen=[]
        class Opener:
            def open(self,url,**kwargs):seen.append(url);return io.BytesIO(b'{"ok":true}')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'runtime').mkdir();(root/'runtime/dashboard_host.txt').write_text('10.132.21.206')
            with patch.object(bridge,'ROOT',root):self.assertTrue(bridge.read_dashboard(Opener())['ok'])
        self.assertEqual(seen,['http://10.132.21.206:8000/api/live'])
    def test_loopback_fallback(self):
        seen=[]
        class Opener:
            def open(self,url,**kwargs):
                seen.append(url)
                if '127.0.0.1' not in url:raise urllib.error.URLError('offline')
                return io.BytesIO(b'{}')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'runtime').mkdir();(root/'runtime/dashboard_host.txt').write_text('10.132.21.206')
            with patch.object(bridge,'ROOT',root):bridge.read_dashboard(Opener())
        self.assertEqual(len(seen),2)
    def test_invalid_endpoint_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'runtime').mkdir();(root/'runtime/dashboard_host.txt').write_text('https://unrelated.example')
            with patch.object(bridge,'ROOT',root):
                with self.assertRaises(ValueError):bridge.read_dashboard(None)

if __name__=='__main__':unittest.main()
