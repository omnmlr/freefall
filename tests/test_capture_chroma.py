"""Color-only changes should advance the planner's screen observation."""

import unittest

from PIL import Image

from freefall.capture.capturer import Capturer
from freefall.capture.gate import ChangeGate
from freefall.types import DisplayGeometry


class CaptureChromaTests(unittest.TestCase):
    def test_equal_luma_status_color_advances_the_frame_without_heartbeat(self):
        red = Image.new("RGB", (200, 100), (255, 0, 0))
        green = Image.new("RGB", (200, 100), (0, 130, 0))
        assert red.convert("L").tobytes() == green.convert("L").tobytes()

        class Backend:
            name = "synthetic"
            image = red

            def grab(self, display, max_edge):
                return self.image

        class Clock:
            t = 0.0

            def now(self):
                return self.t

        backend, clock = Backend(), Clock()
        capturer = Capturer(backend, DisplayGeometry(1, 0, 0, 200, 100, scale=1), clock)
        first = capturer.capture_once()
        self.assertIsNotNone(first)
        clock.t = 0.25
        self.assertIsNone(capturer.capture_once())
        backend.image = green
        clock.t = 0.5
        updated = capturer.capture_once()
        self.assertIsNotNone(updated)
        self.assertTrue(updated.changed)
        self.assertIs(capturer.ring.changed_after(first.t), updated)
        clock.t = 0.75
        self.assertIsNone(capturer.capture_once())

    def test_gray_changes_keep_the_original_gate_boundary(self):
        for first, second, expected in ((9, 11, (True, True, 2.0)), (11, 12, (False, False, 1.0))):
            with self.subTest(first=first, second=second):
                gate = ChangeGate()
                gate.check(Image.new("RGB", (200, 100), (first,) * 3), 0.0)
                self.assertEqual(gate.check(Image.new("RGB", (200, 100), (second,) * 3), 0.25), expected)
