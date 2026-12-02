"""Control D packet -> display -> recording regressions, without radio hardware."""
import io
import json
import tempfile
import threading
import time
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from dashboard_server import LiveState, PreviewWindows, handler_for
from camera_preview import CameraPreview
from processed_vitals import ProcessedVitals, validate_packet
from vitals_processing import calibrated_temperatures, temperature_celsius
import receive_vitalmind as receiver


def packet(number=1, reading_id=1, stamp=None, hr=72, spo2=98, status="valid"):
    stamp = time.time_ns() // 1000 if stamp is None else stamp
    return dict(schema_version=2, sensor_type="vitals", packet_number=number,
                first_sample_timestamp_us=stamp, timestamp_clock="unix_us",
                timestamp_source="control_d_ble_receive", vitals_source="control_d",
                oximeter_connected=status != "disconnected", oximeter_status=status,
                oximeter_reading_id=reading_id,
                vitals_measurement_timestamp_us=stamp if reading_id is not None else None,
                heart_rate_bpm=hr if reading_id is not None else None,
                spo2_percent=spo2 if reading_id is not None else None,
                spo2_confidence_percent=None, ecg_samples=[], ecg_sample_rate_hz=500,
                lead_off=None, ds18b20_raw_1_16_c=[])


class FakeSerial:
    """Fragment each JSON line to exercise serial reassembly, not just parsing."""
    def __init__(self, packets, stop):
        self.raw = bytearray(b"".join(json.dumps(p).encode()+b"\n" for p in packets))
        self.stop = stop

    def __enter__(self): return self
    def __exit__(self, *args): pass

    def readline(self):
        if not self.raw:
            self.stop.set()
            return b""
        end = min(29, self.raw.index(10)+1)
        result = bytes(self.raw[:end])
        del self.raw[:end]
        return result


class ControlDVitalsTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.epoch = 1700000000.0
        self.base = int(self.epoch * 1_000_000)
        self.tracker = ProcessedVitals(clock=lambda: self.now, epoch_clock=lambda: self.epoch)

    def test_device_values_are_not_recalculated(self):
        for index, hr in enumerate((72, 127, 128, 180, 250)):
            self.tracker.update(packet(index, index+1, self.base+index*1000, hr=hr, spo2=97))
            result = self.tracker.snapshot()
            self.assertEqual(result["heart_rate_bpm"], hr)
            self.assertEqual(result["spo2_percent"], 97)
            self.assertEqual(result["source"], "control_d")

    def test_temperature_and_heartbeat_do_not_refresh_reading(self):
        self.tracker.update(packet(stamp=self.base))
        self.now += 2
        self.tracker.update(packet(2, None, self.base+2_000_000))
        self.now += 1.1
        result = self.tracker.snapshot()
        self.assertEqual(result["status"], "stale")
        self.assertIsNone(result["heart_rate_bpm"])

    def test_source_age_also_expires_delayed_packets(self):
        self.tracker.update(packet(stamp=self.base-5_000_000))
        self.assertEqual(self.tracker.snapshot()["status"], "stale")

    def test_future_clock_error_is_not_shown_as_fresh(self):
        self.tracker.update(packet(stamp=self.base+10_000_000))
        self.assertEqual(self.tracker.snapshot()["status"], "stale")

    def test_duplicates_and_reordered_readings_do_not_refresh(self):
        self.tracker.update(packet(stamp=self.base))
        self.now += 2
        self.assertIsNone(self.tracker.update(packet(stamp=self.base)))
        self.assertIsNone(self.tracker.update(packet(2, 1, self.base)))
        self.assertEqual(self.tracker.snapshot()["age_s"], 2)
        self.now += 1.1
        self.assertEqual(self.tracker.snapshot()["status"], "stale")

    def test_reboot_resets_identity_and_values(self):
        self.tracker.update(packet(100, 300, self.base))
        self.tracker.update(packet(0, None, self.base, status="waiting"))
        self.assertIsNone(self.tracker.snapshot()["heart_rate_bpm"])
        self.tracker.update(packet(1, 1, self.base+1000))
        self.assertEqual(self.tracker.snapshot()["heart_rate_bpm"], 72)

    def test_invalid_and_disconnected_clear_immediately(self):
        self.tracker.update(packet(stamp=self.base))
        row = self.tracker.update(packet(2, 2, self.base+1000, hr=None, spo2=None, status="invalid"))
        self.assertFalse(row["valid"])
        self.assertIsNone(self.tracker.snapshot()["spo2_percent"])
        self.tracker.update(packet(3, None, self.base+2000, status="disconnected"))
        self.assertEqual(self.tracker.snapshot()["status"], "disconnected")

    def test_reconnection_needs_new_reading(self):
        self.tracker.update(packet(stamp=self.base))
        self.tracker.update(packet(2, None, self.base+1000, status="disconnected"))
        self.tracker.update(packet(3, None, self.base+2000, status="waiting"))
        self.assertIsNone(self.tracker.snapshot()["spo2_percent"])
        self.tracker.update(packet(4, 2, self.base+3000, hr=90))
        self.assertEqual(self.tracker.snapshot()["heart_rate_bpm"], 90)

    def test_status_heartbeat_does_not_relabel_invalid_row_as_valid(self):
        self.tracker.update(packet(1, 1, self.base, hr=None, spo2=None, status="invalid"))
        self.tracker.update(packet(2, None, self.base+1000))
        self.assertEqual(self.tracker.snapshot()["status"], "waiting")

    def test_invalid_values_timestamps_and_raw_schema_are_rejected(self):
        for changes in (dict(heart_rate_bpm=255), dict(heart_rate_bpm=True),
                        dict(spo2_percent=101), dict(spo2_percent=float("nan")),
                        dict(vitals_measurement_timestamp_us=None), dict(oximeter_reading_id=None),
                        dict(spo2_confidence_percent=100), dict(ppg_red=[100]),
                        dict(schema_version=1), dict(oximeter_connected=False),
                        dict(timestamp_clock="local_us")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_packet(dict(packet(), **changes))

    def test_live_dashboard_reads_processed_values_without_optical_buffers(self):
        state = LiveState(vitals=True)
        p = packet(hr=180, spo2=96)
        state.vitals(p, [], np.empty((0, 2)), np.empty((0, 2), bool), None)
        result = state.snapshot()
        self.assertEqual(result["oximeter_vitals"]["heart_rate_bpm"], 180)
        self.assertEqual(result["oximeter_vitals"]["spo2_percent"], 96)
        self.assertEqual(set(result["traces"]), {"ecg", "left", "right"})
        self.assertNotIn("ppg_vitals", result)
        json.dumps(result, allow_nan=False)

    def test_http_dashboard_exposes_device_values(self):
        state = LiveState(vitals=True)
        state.vitals(packet(hr=180, spo2=96), [], [], [], None)
        page = (Path(__file__).parents[1]/"dashboard.html").read_bytes()
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(state, CameraPreview(None), page))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            address = f"http://127.0.0.1:{server.server_port}"
            with opener.open(address+"/api/live", timeout=5) as response:
                data = json.load(response)
            self.assertEqual(data["oximeter_vitals"]["heart_rate_bpm"], 180)
            self.assertEqual(data["oximeter_vitals"]["spo2_percent"], 96)
            with opener.open(address, timeout=5) as response:
                html = response.read().decode()
            self.assertIn("Control D · device-reported vitals", html)
            self.assertNotIn("PPG · estimated", html)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_temperature_offsets_and_missing_masks_preserved(self):
        self.assertEqual(temperature_celsius(464, "skin"), 29.25)
        self.assertEqual(temperature_celsius(519, "ambient"), 32.9375)
        self.assertEqual(temperature_celsius(-16, "ambient"), -0.5)
        self.assertIsNone(temperature_celsius(0, "skin", False))
        result = calibrated_temperatures([[464, 519], [0, 0]], [[True, True], [False, True]], ("skin", "ambient"))
        self.assertTrue(np.isnan(result[1, 0]))
        self.assertEqual(result[1, 1], .5)

    def run_worker(self, packets, directory, record=True):
        stop = threading.Event()
        serial = FakeSerial(packets, stop)
        state = LiveState(vitals=True)
        windows = receiver.FiveSecondWindows(Path(directory), require_audio=False) if record else PreviewWindows()
        with patch.object(receiver.serial, "Serial", return_value=serial), patch.object(receiver, "synchronize_clock"), redirect_stdout(io.StringIO()):
            receiver.vitals_worker("fake", Path(directory), windows, stop, receiver.TerminalDebug(False, 1), state, record)
            windows.flush_all()
        return state

    def test_serial_to_storage_has_processed_rows_and_no_raw_ppg(self):
        stamp = time.time_ns() // 1000
        readings = [packet(0, 1, stamp), packet(1, None, stamp+1000),
                    packet(2, 1, stamp),  # Repeated cached reading, not a new observation.
                    packet(3, 2, stamp+2000, hr=None, spo2=None, status="invalid"),
                    packet(4, 3, stamp+3000, hr=180, spo2=96)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root/"windows").mkdir()
            state = self.run_worker(readings, root)
            self.assertEqual(state.snapshot()["oximeter_vitals"]["heart_rate_bpm"], 180)
            files = sorted((root/"windows").glob("*.npz"))
            rows = []
            for path in files:
                with np.load(path, allow_pickle=False) as saved:
                    self.assertFalse(any(name.startswith("ppg_") for name in saved.files))
                    self.assertTrue(np.isnan(saved["spo2_confidence_percent"]).all())
                    rows.extend(zip(saved["heart_rate_bpm"], saved["spo2_percent"], saved["oximeter_valid"]))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0], (72, 98, True))
            self.assertTrue(np.isnan(rows[1][0]) and not rows[1][2])
            self.assertEqual(rows[2], (180, 96, True))
            self.assertNotIn('"ppg_', (root/"vitals.jsonl").read_text())

    def test_legacy_raw_packet_is_not_written_even_to_json_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/"windows").mkdir()
            self.run_worker([dict(packet(), ppg_red=[1], ppg_ir=[2])], root)
            self.assertEqual((root/"vitals.jsonl").read_text(), "")
            self.assertEqual(list((root/"windows").iterdir()), [])

    def test_processed_preview_creates_no_recordings(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_worker([packet()], directory, record=False)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_ecg_preview_restarts_with_attached_samples_after_lead_off(self):
        state = LiveState(vitals=True)
        stamp = time.time_ns() // 1000 - 100_000
        for index, lead_off, samples in ((1, 0, [400, 410]), (2, 3, [4095, 0]), (3, 0, [600, 610])):
            current = packet(index, index, stamp + index * 4_000)
            current['lead_off'] = lead_off
            state.vitals(current, samples, [], [], None)
            preview = state.snapshot()
            self.assertEqual(preview['lead_off'], lead_off)
            self.assertEqual([sample[1] for sample in preview['traces']['ecg']], [] if lead_off else samples)
            self.assertIsNotNone(preview['ecg_sample_age_s'])

        state.vitals(packet(4, 4, stamp + 500_000), [], [], [], None)
        with patch.object(time, 'time_ns', return_value=(stamp + 1_000_000) * 1_000):
            preview = state.snapshot()
        self.assertAlmostEqual(preview['ecg_sample_age_s'], .986)
        self.assertAlmostEqual(preview['nodes']['vitals']['sample_age_s'], .5)

    def test_temperature_and_ecg_still_record_with_processed_vitals(self):
        p = packet()
        p.update(ecg_samples=[100, 101], lead_off=0, ds18b20_raw_1_16_c=[464, 519],
                 ds18b20_valid=[True, True], ds18b20_sensor_labels=["skin", "ambient"],
                 ds18b20_rom_hex=["2800000000000001", "2800000000000002"],
                 ds18b20_sample_timestamp_us=p["first_sample_timestamp_us"], ds18b20_sample_rate_hz=1)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); (root/"windows").mkdir()
            state=self.run_worker([p], root)
            result=state.snapshot()
            self.assertEqual(result["temperatures"]["skin"]["value"], 29.25)
            self.assertEqual(result["temperatures"]["ambient"]["value"], 32.9375)
            self.assertEqual(len(result["traces"]["ecg"]), 2)
            with np.load(next((root/"windows").glob("*.npz"))) as saved:
                np.testing.assert_array_equal(saved["ecg_adc_counts"], [100, 101])
                np.testing.assert_array_equal(saved["ds18b20_raw_1_16_c"], [[464, 519]])
                self.assertEqual(saved["heart_rate_bpm"].tolist(), [72])

    def test_tmp117_signed_counts_and_invalid_reading(self):
        stamp = time.time_ns() // 1000
        readings = [
            dict(packet(1, 1, stamp), tmp117_sample_timestamp_us=stamp,
                 tmp117_raw_1_128_c=-128, tmp117_valid=True,
                 ecg_samples=[100, 101], lead_off=0),
            dict(packet(2, None, stamp+1), tmp117_sample_timestamp_us=stamp+1,
                 tmp117_raw_1_128_c=0, tmp117_valid=True),
            dict(packet(3, None, stamp+2), tmp117_sample_timestamp_us=stamp+2,
                 tmp117_raw_1_128_c=None, tmp117_valid=False),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "windows").mkdir()
            state = self.run_worker(readings, root)
            self.assertIsNone(state.snapshot()["temperatures"]["tmp117"]["value"])
            self.assertEqual(state.snapshot()["oximeter_vitals"]["heart_rate_bpm"], 72)
            self.assertEqual(len(state.snapshot()["traces"]["ecg"]), 2)
            counts, temperatures, validity, timestamps = [], [], [], []
            for window in sorted((root / "windows").glob("*.npz")):
                with np.load(window, allow_pickle=False) as saved:
                    counts.extend(saved["tmp117_raw_1_128_c"])
                    temperatures.extend(saved["tmp117_celsius"])
                    validity.extend(saved["tmp117_valid"])
                    timestamps.extend(saved["tmp117_timestamp_unix_us"])
            self.assertEqual(counts, [-128, 0, 0])
            self.assertEqual(temperatures[:2], [-1.0, 0.0])
            self.assertTrue(np.isnan(temperatures[-1]))
            self.assertEqual(validity, [True, True, False])
            self.assertEqual(timestamps, [stamp, stamp+1, stamp+2])


    def test_raw_regular_sample_storage_is_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            windows = receiver.FiveSecondWindows(Path(directory), require_audio=False)
            with self.assertRaises(ValueError):
                windows.add_regular_samples("ppg", self.base, 100, np.ones((10, 2)))


if __name__ == "__main__": unittest.main()
