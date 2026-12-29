import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import deploy.process_utils as process_utils
from deploy.config import DeployConfig
from module.webui import updater as updater_module


class TestHiddenProcess(unittest.TestCase):
    def test_hidden_process_kwargs_only_adds_window_flag_on_windows(self):
        with patch.object(process_utils.os, "name", "nt"), patch.object(
            process_utils.subprocess,
            "CREATE_NO_WINDOW",
            0x08000000,
            create=True,
        ):
            self.assertEqual(
                process_utils.hidden_process_kwargs(),
                {"creationflags": 0x08000000},
            )

        with patch.object(process_utils.os, "name", "posix"):
            self.assertEqual(process_utils.hidden_process_kwargs(), {})

    def test_updater_output_command_hides_console(self):
        calls = []

        def fake_run(*args, **kwargs):
            calls.append((args, kwargs))
            return SimpleNamespace(stdout="commit")

        updater = object.__new__(updater_module.Updater)
        with patch.object(
            updater_module.subprocess,
            "run",
            side_effect=fake_run,
        ), patch.object(
            updater_module,
            "hidden_process_kwargs",
            return_value={"creationflags": 123},
        ):
            result = updater.execute_output("git log", timeout=5)

        self.assertEqual(result, "commit")
        self.assertEqual(calls[0][1]["creationflags"], 123)
        self.assertEqual(calls[0][1]["timeout"], 5)

    def test_background_command_hides_console(self):
        calls = []

        class FakeProcess:
            pid = 42

            def wait(self, timeout=None):
                return 0

        def fake_popen(*args, **kwargs):
            calls.append((args, kwargs))
            return FakeProcess()

        with patch.object(
            subprocess,
            "Popen",
            side_effect=fake_popen,
        ), patch(
            "deploy.config.hidden_process_kwargs",
            return_value={"creationflags": 456},
        ):
            result = DeployConfig.run_command(
                "git fetch origin master",
                timeout=5,
            )

        self.assertEqual(result, 0)
        self.assertEqual(calls[0][1]["creationflags"], 456)
        self.assertTrue(calls[0][1]["shell"])

    @unittest.skipUnless(os.name == "nt", "taskkill is Windows-only")
    def test_timeout_cleanup_is_windowless_and_does_not_use_shell(self):
        process = SimpleNamespace(pid=42)
        calls = []

        def fake_run(*args, **kwargs):
            calls.append((args, kwargs))
            return SimpleNamespace(returncode=0)

        with patch.object(
            subprocess,
            "run",
            side_effect=fake_run,
        ), patch(
            "deploy.config.hidden_process_kwargs",
            return_value={"creationflags": 789},
        ):
            DeployConfig.kill_process_tree(process)

        self.assertEqual(
            calls[0][0][0],
            ["taskkill", "/F", "/T", "/PID", "42"],
        )
        self.assertEqual(calls[0][1]["creationflags"], 789)
        self.assertNotIn("shell", calls[0][1])


if __name__ == "__main__":
    unittest.main()
