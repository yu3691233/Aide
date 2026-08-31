import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import cdp_browser


class CdpBrowserScanTests(unittest.TestCase):
    def test_scan_all_open_tabs_keeps_pages_and_skips_unreachable_ports(self):
        def fake_get(url, timeout):
            self.assertEqual(0.2, timeout)
            if url.endswith(":9223/json"):
                raise OSError("offline")
            port = int(url.split(":")[-1].split("/")[0])
            return SimpleNamespace(
                status_code=200,
                json=lambda: [
                    {
                        "type": "page",
                        "id": f"page-{port}",
                        "url": f"https://example.com/{port}",
                        "title": str(port),
                        "webSocketDebuggerUrl": f"ws://127.0.0.1/{port}",
                    },
                    {"type": "service_worker", "id": "ignored"},
                ],
            )

        with patch.object(cdp_browser.requests, "get", side_effect=fake_get):
            tabs = cdp_browser.scan_all_open_tabs([9222, 9223, 9224], timeout=0.2)

        self.assertEqual([9222, 9224], [tab["port"] for tab in tabs])
        self.assertTrue(all(tab["webSocketDebuggerUrl"] for tab in tabs))

    def test_scan_all_open_tabs_handles_an_empty_port_list(self):
        self.assertEqual([], cdp_browser.scan_all_open_tabs([]))


if __name__ == "__main__":
    unittest.main()
