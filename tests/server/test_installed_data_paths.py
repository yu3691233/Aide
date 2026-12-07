"""安装版把运行状态写进用户数据目录，源码目录行为保持不变。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import task_runtime  # noqa: E402
from task_runtime import TaskRuntime  # noqa: E402


RUNTIME_SCRIPT = r"""
import json
from pathlib import Path

import paths
from task_runtime import TaskRuntime

bridge = Path(r"{bridge}")
data = Path(r"{data}")
other = Path(r"{other}")

default_runtime = TaskRuntime(str(bridge))
data_runtime = TaskRuntime(str(data))
other_runtime = TaskRuntime(str(other))

print(json.dumps({{
    "data_dir": str(paths.DATA_DIR),
    "default_base_dir": str(default_runtime.base_dir),
    "default_state_dir": str(default_runtime.state_dir),
    "default_queues_dir": str(default_runtime.queues_dir),
    "default_results_dir": str(default_runtime.results_dir),
    "default_worktrees_dir": str(default_runtime.worktrees_dir),
    "data_base_dir": str(data_runtime.base_dir),
    "other_base_dir": str(other_runtime.base_dir),
    "other_state_dir": str(other_runtime.state_dir),
    "shared_lock": default_runtime._lock is data_runtime._lock,
    "other_shared_lock": default_runtime._lock is other_runtime._lock,
}}))
"""


FRP_SCRIPT = r"""
import json
from pathlib import Path

import frp_service

bridge = Path(r"{bridge}")
data = Path(r"{data}")

frp_service._write_frp_configs(
    [{{
        "name": "test-proxy",
        "type": "http",
        "local_ip": "127.0.0.1",
        "local_port": 5000,
        "custom_domains": "example.test",
        "remote_port": 5000,
    }}],
    "frp.example.test",
    7000,
    "token",
)

print(json.dumps({{
    "data_dir": str(frp_service.DATA_DIR),
    "bridge_dir": str(frp_service.BRIDGE_DIR),
    "data_toml": (data / "frpc_run.toml").exists(),
    "data_ini": (data / "frpc_run.ini").exists(),
    "bridge_toml": (bridge / "frpc_run.toml").exists(),
    "bridge_ini": (bridge / "frpc_run.ini").exists(),
}}))
"""


def _run_isolated(script, bridge_dir, data_dir, other_dir):
    """在带 BRIDGE_DIR/AIDELINK_DATA_DIR 的子进程里运行脚本。"""
    env = dict(os.environ)
    env.pop("AIDELINK_LOG_DIR", None)
    env["BRIDGE_DIR"] = str(bridge_dir)
    env["AIDELINK_DATA_DIR"] = str(data_dir)
    env["PYTHONPATH"] = os.pathsep.join([str(SERVER_DIR), env.get("PYTHONPATH", "")]).strip(os.pathsep)
    completed = subprocess.run(
        [sys.executable, "-c", script.format(bridge=bridge_dir, data=data_dir, other=other_dir)],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(SERVER_DIR),
        timeout=180,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "isolated runtime failed (exit={})\nstdout:\n{}\nstderr:\n{}".format(
                completed.returncode, completed.stdout, completed.stderr
            )
        )
    return json.loads(completed.stdout.strip().splitlines()[-1])


class InstalledDataPathTests(unittest.TestCase):
    def test_default_bridge_dir_runtime_is_redirected_to_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Path(tmp) / "bridge"
            data = Path(tmp) / "data"
            other = Path(tmp) / "other"
            bridge.mkdir()

            result = _run_isolated(RUNTIME_SCRIPT, bridge, data, other)

            self.assertEqual(result["data_dir"], str(data))
            self.assertEqual(result["default_base_dir"], str(data))
            self.assertEqual(result["default_state_dir"], str(data / "state"))
            self.assertEqual(result["default_queues_dir"], str(data / "queues"))
            self.assertEqual(result["default_results_dir"], str(data / "results"))
            self.assertEqual(result["default_worktrees_dir"], str(data / "worktrees"))
            self.assertTrue((data / "state").is_dir())
            self.assertTrue((data / "queues").is_dir())
            self.assertTrue((data / "results").is_dir())
            # 程序目录不应被写入运行状态。
            self.assertFalse((bridge / "state").exists())
            self.assertFalse((bridge / "queues").exists())
            # 同一数据目录的运行时实例共用一把锁。
            self.assertTrue(result["shared_lock"])

    def test_explicit_tmp_base_dir_is_never_redirected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Path(tmp) / "bridge"
            data = Path(tmp) / "data"
            other = Path(tmp) / "other"
            bridge.mkdir()

            result = _run_isolated(RUNTIME_SCRIPT, bridge, data, other)

            self.assertEqual(result["other_base_dir"], str(other))
            self.assertEqual(result["other_state_dir"], str(other / "state"))
            self.assertTrue((other / "state").is_dir())
            self.assertFalse(result["other_shared_lock"])

    def test_resolve_base_dir_keeps_isolated_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Path(tmp) / "bridge"
            data = Path(tmp) / "data"
            bridge.mkdir()
            with patch.object(task_runtime, "BRIDGE_DIR", bridge), patch.object(
                task_runtime, "DATA_DIR", data
            ):
                self.assertEqual(TaskRuntime._resolve_base_dir(str(bridge)), str(data))
                self.assertEqual(TaskRuntime._resolve_base_dir(str(data)), str(data))
                self.assertEqual(
                    TaskRuntime._resolve_base_dir(str(Path(tmp) / "isolated")),
                    str(Path(tmp) / "isolated"),
                )

    def test_frp_generated_configs_go_to_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = Path(tmp) / "bridge"
            data = Path(tmp) / "data"
            bridge.mkdir()

            result = _run_isolated(FRP_SCRIPT, bridge, data, Path(tmp) / "other")

            self.assertEqual(result["data_dir"], str(data))
            self.assertEqual(result["bridge_dir"], str(bridge))
            self.assertTrue(result["data_toml"])
            self.assertTrue(result["data_ini"])
            self.assertFalse(result["bridge_toml"])
            self.assertFalse(result["bridge_ini"])


if __name__ == "__main__":
    unittest.main()
