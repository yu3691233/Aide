import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes import devspace_mcp_routes
from routes.devspace_mcp_routes import _netstat_pids_for_port


class DevspaceProcessUtilsTests(unittest.TestCase):
    def test_netstat_parser_returns_only_listening_port_pids(self):
        lines = [
            "  TCP    127.0.0.1:7676    0.0.0.0:0    LISTENING    1234",
            "  TCP    127.0.0.1:7676    0.0.0.0:0    ESTABLISHED  5678",
            "  TCP    127.0.0.1:5000    0.0.0.0:0    LISTENING    9999",
        ]
        with patch("routes.devspace_mcp_routes._netstat_lines", return_value=lines):
            self.assertEqual(["1234"], _netstat_pids_for_port(7676))

    def test_adopts_external_devspace_listener_from_official_package(self):
        process = Mock()
        process.cmdline.return_value = ["node", "@waishnav/devspace", "serve"]
        process.name.return_value = "node.exe"
        process.is_running.return_value = True
        process.status.return_value = "running"
        with patch.object(devspace_mcp_routes, "_devspace_proc", None), patch.object(
            devspace_mcp_routes, "_netstat_pids_for_port", return_value=["1234"]
        ), patch.object(devspace_mcp_routes.psutil, "Process", return_value=process):
            self.assertIs(process, devspace_mcp_routes._find_running_devspace_proc())

    def test_adopts_external_devspace_frpc_by_project_config(self):
        process = Mock()
        process.info = {
            "pid": 4321,
            "name": "frpc.exe",
            "cmdline": [
                r"F:\aide\server\frpc.exe",
                "-c",
                r"F:\aide\server\frpc_sg.toml",
            ],
        }
        process.is_running.return_value = True
        process.status.return_value = "running"
        with patch.object(devspace_mcp_routes, "_frpc_sg_proc", None), patch.object(
            devspace_mcp_routes, "BRIDGE_DIR", r"F:\aide\server"
        ), patch.object(
            devspace_mcp_routes.psutil, "process_iter", return_value=[process]
        ):
            self.assertIs(process, devspace_mcp_routes._find_running_frpc_sg_proc())


if __name__ == "__main__":
    unittest.main()
