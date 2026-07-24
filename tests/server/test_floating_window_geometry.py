import sys
import unittest
from pathlib import Path


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from floating_window_geometry import compute_window_geometry


class FloatingWindowGeometryTests(unittest.TestCase):
    def test_standard_dpi_uses_compact_readable_size(self):
        geometry = compute_window_geometry(1920, 1040, 96)

        self.assertEqual((442, 562), (geometry.width, geometry.height))
        self.assertEqual(1.0, geometry.ui_scale)

    def test_intermediate_dpi_scales_continuously(self):
        geometry = compute_window_geometry(2560, 1400, 120)

        self.assertEqual((640, 1022), (geometry.width, geometry.height))
        self.assertEqual(1.25, geometry.ui_scale)

    def test_high_dpi_profiles_follow_work_area_not_resolution_names(self):
        geometry_150 = compute_window_geometry(3840, 2088, 144)
        geometry_175 = compute_window_geometry(3440, 1392, 168)
        geometry_200 = compute_window_geometry(2880, 1704, 192)

        self.assertEqual((1037, 1920), (
            geometry_150.width,
            geometry_150.height,
        ))
        self.assertEqual((929, 1281), (
            geometry_175.width,
            geometry_175.height,
        ))
        self.assertEqual((778, 1568), (
            geometry_200.width,
            geometry_200.height,
        ))

    def test_geometry_never_exceeds_work_area(self):
        geometry = compute_window_geometry(800, 500, 192)

        self.assertLessEqual(geometry.width, 800)
        self.assertLessEqual(geometry.height, 500)
        self.assertEqual(500, geometry.max_height)


if __name__ == "__main__":
    unittest.main()
