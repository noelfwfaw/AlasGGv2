import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import deploy.process_utils as process_utils
from deploy.config import DeployConfig
from deploy.git import GitManager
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

        class FakeProcess:
            def communicate(self, timeout=None):
                return b"commit\n", b""

        def fake_popen(*args, **kwargs):
            calls.append((args, kwargs))
            return FakeProcess()

        updater = object.__new__(updater_module.Updater)
        with patch.object(
            updater_module.subprocess,
            "Popen",
            side_effect=fake_popen,
        ), patch.object(
            updater_module,
            "hidden_process_kwargs",
            return_value={"creationflags": 123},
        ):
            result = updater.execute_output(["git", "log"], timeout=5)

        self.assertEqual(result, "commit\n")
        self.assertEqual(calls[0][0][0], ["git", "log"])
        self.assertEqual(calls[0][1]["creationflags"], 123)
        self.assertFalse(calls[0][1]["shell"])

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
            config = object.__new__(DeployConfig)
            result = config.execute(
                ["git", "fetch", "origin", "master"],
                timeout=5,
            )

        self.assertTrue(result)
        self.assertEqual(
            calls[0][0][0],
            ["git", "fetch", "origin", "master"],
        )
        self.assertEqual(calls[0][1]["creationflags"], 456)
        self.assertFalse(calls[0][1]["shell"])

    @unittest.skipUnless(os.name == "nt", "taskkill is Windows-only")
    def test_timeout_cleanup_runs_for_full_command(self):
        popen_calls = []
        taskkill_calls = []

        class TimeoutProcess:
            pid = 42

            def wait(self, timeout=None):
                raise subprocess.TimeoutExpired("git", timeout)

        def fake_popen(*args, **kwargs):
            popen_calls.append((args, kwargs))
            return TimeoutProcess()

        def fake_run(*args, **kwargs):
            taskkill_calls.append((args, kwargs))
            return SimpleNamespace(returncode=0)

        with patch.object(
            subprocess,
            "Popen",
            side_effect=fake_popen,
        ), patch.object(
            subprocess,
            "run",
            side_effect=fake_run,
        ), patch(
            "deploy.config.hidden_process_kwargs",
            return_value={"creationflags": 789},
        ):
            result = DeployConfig.run_command(
                ["git", "fetch", "origin", "master"],
                timeout=5,
            )

        self.assertEqual(result, -1)
        self.assertFalse(popen_calls[0][1]["shell"])
        self.assertEqual(
            taskkill_calls[0][0][0],
            ["taskkill", "/F", "/T", "/PID", "42"],
        )
        self.assertEqual(taskkill_calls[0][1]["creationflags"], 789)
        self.assertNotIn("shell", taskkill_calls[0][1])

    @unittest.skipUnless(os.name == "nt", "taskkill is Windows-only")
    def test_updater_output_timeout_kills_the_process_tree(self):
        taskkill_calls = []

        class TimeoutProcess:
            pid = 73

            def communicate(self, timeout=None):
                raise subprocess.TimeoutExpired("git", timeout)

            def wait(self, timeout=None):
                return None

        def fake_run(*args, **kwargs):
            taskkill_calls.append((args, kwargs))
            return SimpleNamespace(returncode=0)

        updater = object.__new__(updater_module.Updater)
        with patch.object(
            updater_module.subprocess,
            "Popen",
            return_value=TimeoutProcess(),
        ), patch.object(
            subprocess,
            "run",
            side_effect=fake_run,
        ):
            result = updater.execute_output(["git", "log"], timeout=1)

        self.assertEqual(result, "")
        self.assertEqual(
            taskkill_calls[0][0][0],
            ["taskkill", "/F", "/T", "/PID", "73"],
        )

    def test_set_git_remote_uses_direct_argv(self):
        calls = []

        class FakeGitManager:
            Repository = "https://example.invalid/repo.git"
            git = "git"

            @staticmethod
            def execute(command, **kwargs):
                calls.append((command, kwargs))
                return True

        manager = FakeGitManager()
        self.assertTrue(
            GitManager.set_git_remote(manager, source="origin", timeout=5)
        )
        self.assertEqual(
            calls[0][0],
            [
                "git",
                "remote",
                "set-url",
                "origin",
                "https://example.invalid/repo.git",
            ],
        )


if __name__ == "__main__":
    unittest.main()
