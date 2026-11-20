import builtins
import threading
import unittest
from unittest.mock import patch
from camera_preview import CameraPreview

class CameraDependencyTests(unittest.TestCase):
    def test_missing_opencv_reports_actionable_environment_fix(self):
        original_import = builtins.__import__

        def import_without_cv2(name, *args, **kwargs):
            if name == 'cv2':
                raise ModuleNotFoundError("No module named 'cv2'", name='cv2')
            return original_import(name, *args, **kwargs)

        camera = CameraPreview('/dev/video0')
        with patch('builtins.__import__', side_effect=import_without_cv2):
            camera.run(threading.Event())
        result = camera.snapshot()
        self.assertIn('setup_jetson_camera.sh', result['error'])
        self.assertIn('.venv/bin/python', result['error'])
        self.assertEqual(result['frames'], 0)


if __name__ == '__main__':
    unittest.main()
