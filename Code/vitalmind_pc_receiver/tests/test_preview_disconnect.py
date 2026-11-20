import threading
import unittest
from unittest.mock import Mock

import numpy as np
from serial import SerialException

from dashboard_server import LiveState, run_input
from test_control_d_vitals import packet


class PreviewDisconnectTests(unittest.TestCase):
    def test_disconnect_invalidates_readings_and_reopens_same_reader(self):
        state = LiveState(audio=True, vitals=True)
        state.vitals(packet(12, 12), [], [], [], ())
        state.temperatures["tmp117"] = {"value": 25}
        stop = threading.Event()

        def during_backoff(seconds):
            self.assertGreater(seconds, 0)
            self.assertFalse(stop.is_set())
            state.audio(1, 1, 44100, np.ones((16, 1), dtype=np.int32))
            snapshot = state.snapshot()
            self.assertTrue(snapshot["audio_clip"]["available"])
            self.assertIsNone(snapshot["oximeter_vitals"]["spo2_percent"])
            self.assertEqual(snapshot["temperatures"], {})
            self.assertIn("reconnecting", snapshot["errors"][0])
            return False

        stop.wait = during_backoff
        attempts = []
        def reader(port, *args, **kwargs):
            attempts.append(port)
            if len(attempts) == 1:
                raise SerialException("radio lost")
            state.vitals(packet(1, 1), [], [], [], ())

        run_input("vitals", reader, "port", None, None, stop, None, state, False)
        self.assertEqual(attempts, ["port", "port"])
        self.assertEqual(state.snapshot()["oximeter_vitals"]["status"], "valid")
        self.assertEqual(state.snapshot()["errors"], [])

    def test_recording_stops_on_disconnect(self):
        stop = threading.Event()
        worker = Mock(side_effect=SerialException("radio lost"))
        run_input("vitals", worker, "port", None, None, stop, None, LiveState(), True)
        self.assertTrue(stop.is_set())
        worker.assert_called_once()
