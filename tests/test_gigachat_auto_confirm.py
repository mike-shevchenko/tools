"""Tests for gigachat-auto-confirm.py. Run from the repository root as "python -m unittest"."""
# Written with the help of Kimi.

import contextlib
import ctypes
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SPEC = importlib.util.spec_from_file_location(
    "gigachat_auto_confirm", os.path.join(ROOT, "gigachat-auto-confirm.py"))
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)


class PromptTest(unittest.TestCase):
    def test_captured_two_item_prompt(self):
        text = "   \u203a 1. Yes, allow once\n     2. Always allow  "
        self.assertEqual(tool.permission_prompt(text), text)

    def test_longer_prompt_needs_only_selected_first_and_second_items(self):
        text = ("Allow this command?\n\n   \u203a 1. Yes, allow once\n"
            "     2. Always allow in this project\n     3. Always allow for this user\n"
            "     4. No, suggest changes")
        self.assertEqual(tool.permission_prompt(text), "\n".join(text.splitlines()[2:]))

    def test_unselected_or_missing_items_do_not_match(self):
        self.assertIsNone(tool.permission_prompt("  1. Yes\n  2. Always"))
        self.assertIsNone(tool.permission_prompt("  \u203a 1. Yes"))
        self.assertIsNone(tool.permission_prompt("  \u203a 2. Always\n  3. No"))

    def test_latch_waits_for_prompt_to_clear(self):
        latch = tool.PromptLatch()
        prompt = "\u203a 1. Yes\n2. Always"
        self.assertIsNotNone(latch.check(prompt))
        self.assertIsNone(latch.check(prompt))
        self.assertIsNone(latch.check("working"))
        self.assertIsNotNone(latch.check(prompt))

    def test_latch_distinguishes_different_menus(self):
        latch = tool.PromptLatch()
        first = "\u203a 1. Yes\n2. Always in project"
        second = "\u203a 1. Yes\n2. Always for user"
        self.assertIsNotNone(latch.check(first))
        self.assertIsNotNone(latch.check(second))


class ApprovalChoiceTest(unittest.TestCase):
    def test_default_is_allow_once(self):
        args = tool.argument_parser().parse_args(["project"])
        self.assertEqual(tool.approval_option(args), 1)

    def test_project_flags_select_option_two(self):
        for flag in ("-p", "--allow-for-project"):
            with self.subTest(flag=flag):
                args = tool.argument_parser().parse_args([flag, "project"])
                self.assertEqual(tool.approval_option(args), 2)

    def test_user_flags_select_option_three(self):
        for flag in ("-u", "--allow-for-user"):
            with self.subTest(flag=flag):
                args = tool.argument_parser().parse_args([flag, "project"])
                self.assertEqual(tool.approval_option(args), 3)

    def test_choice_flags_are_mutually_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                tool.argument_parser().parse_args(["-p", "-u", "project"])

    def test_user_choice_requires_third_item(self):
        two_items = "\u203a 1. Yes\n2. Always in project"
        three_items = two_items + "\n3. Always for user"
        self.assertFalse(tool.option_available(two_items, 3))
        self.assertTrue(tool.option_available(three_items, 3))
        self.assertTrue(tool.option_available(two_items, 1))
        self.assertTrue(tool.option_available(two_items, 2))


class KeySequenceTest(unittest.TestCase):
    def test_input_record_has_windows_layout(self):
        self.assertEqual(ctypes.sizeof(tool.KeyEventRecord), 16)
        self.assertEqual(ctypes.sizeof(tool.InputRecord), 24)

    def test_default_choice_presses_only_enter(self):
        attachment = object.__new__(tool.ConsoleAttachment)
        attachment.press = mock.Mock()
        with mock.patch.object(tool.time, "sleep") as sleep:
            attachment.approve()
        attachment.press.assert_called_once_with((tool.VK_RETURN,))
        sleep.assert_not_called()

    def test_project_choice_presses_down_then_enter(self):
        attachment = object.__new__(tool.ConsoleAttachment)
        attachment.press = mock.Mock()
        with mock.patch.object(tool.time, "sleep") as sleep:
            attachment.approve(2)
        self.assertEqual(attachment.press.call_args_list, [
            mock.call((tool.VK_DOWN,)), mock.call((tool.VK_RETURN,))])
        sleep.assert_called_once_with(0.5)

    def test_user_choice_presses_down_twice_then_enter(self):
        attachment = object.__new__(tool.ConsoleAttachment)
        attachment.press = mock.Mock()
        with mock.patch.object(tool.time, "sleep") as sleep:
            attachment.approve(3)
        self.assertEqual(attachment.press.call_args_list, [
            mock.call((tool.VK_DOWN,)), mock.call((tool.VK_DOWN,)),
            mock.call((tool.VK_RETURN,))])
        self.assertEqual(sleep.call_count, 2)


class ConsoleAttachmentTest(unittest.TestCase):
    def test_close_restores_calling_console(self):
        attachment = object.__new__(tool.ConsoleAttachment)
        attachment.api = mock.Mock()
        attachment.api.GetCurrentProcessId.return_value = 999
        attachment.api.AttachConsole.return_value = True
        attachment.return_pids = (100, 999)
        attachment.close()
        attachment.api.FreeConsole.assert_called_once_with()
        attachment.api.AttachConsole.assert_called_once_with(100)

    def test_failed_attachment_restores_calling_console(self):
        api = mock.Mock()
        api.GetCurrentProcessId.return_value = 999
        api.AttachConsole.return_value = False
        with mock.patch.object(tool, "attached_process_ids", return_value=(100, 999)):
            with self.assertRaises(OSError):
                tool.ConsoleAttachment(api, 42)
        self.assertEqual(api.FreeConsole.call_count, 2)
        api.AttachConsole.assert_any_call(100)


class SessionSelectionTest(unittest.TestCase):
    def setUp(self):
        self.sessions = [
            tool.ConsoleSession("GigaCode - project", (10, 11)),
            tool.ConsoleSession("project", (20,)),
            tool.ConsoleSession("other", (30,)),
        ]

    def test_exact_match_is_preferred_case_insensitively(self):
        selected = tool.select_session(self.sessions, "PROJECT")
        self.assertEqual(selected.pids, (20,))

    def test_unique_substring_match(self):
        selected = tool.select_session(self.sessions, "gigacode")
        self.assertEqual(selected.pids, (10, 11))

    def test_ambiguous_substring_is_an_error(self):
        with self.assertRaisesRegex(tool.Error, "ambiguous"):
            tool.select_session(self.sessions, "pro")

    def test_missing_and_empty_names_are_errors(self):
        with self.assertRaisesRegex(tool.Error, "no console session"):
            tool.select_session(self.sessions, "missing")
        with self.assertRaisesRegex(tool.Error, "must not be empty"):
            tool.select_session(self.sessions, "  ")


class SessionLogTest(unittest.TestCase):
    def test_runtime_pid_selects_latest_matching_jsonl(self):
        with tempfile.TemporaryDirectory() as home:
            chats = Path(home) / ".gigacode" / "projects" / "project" / "chats"
            chats.mkdir(parents=True)
            for session_id, started in (("older", 10), ("newer", 20)):
                runtime = {"pid": 10, "session_id": session_id, "started_at": started}
                (chats / f"{session_id}.runtime.json").write_text(
                    json.dumps(runtime), encoding="utf-8")
                (chats / f"{session_id}.jsonl").write_text("{}\n", encoding="utf-8")
            session = tool.ConsoleSession("GigaCode - project", (10, 11))
            self.assertEqual(tool.session_log_path(session, home), chats / "newer.jsonl")

    def test_missing_runtime_is_an_error(self):
        with tempfile.TemporaryDirectory() as home:
            session = tool.ConsoleSession("GigaCode - project", (10,))
            with self.assertRaisesRegex(tool.Error, "no GigaCode runtime"):
                tool.session_log_path(session, home)

    def test_line_count_handles_final_newline_and_empty_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.jsonl"
            path.write_bytes(b"{}\n{}\n")
            self.assertEqual(tool.jsonl_line_count(path), 2)
            path.write_bytes(b"{}\n{}")
            self.assertEqual(tool.jsonl_line_count(path), 2)
            path.write_bytes(b"")
            self.assertEqual(tool.jsonl_line_count(path), 0)


class MonitorTest(unittest.TestCase):
    def test_approval_prints_time_and_last_jsonl_line(self):
        session = tool.ConsoleSession("GigaCode - project", (10,))
        events = []

        def with_session(_session, operation):
            events.append("read" if not events else "approve")
            return "\u203a 1. Yes\n2. Always" if len(events) == 1 else None

        def count_lines(path):
            events.append("count")
            self.assertEqual(path, Path("session.jsonl"))
            return 523

        args = SimpleNamespace(session="project", dry_run=False, interval=0,
            allow_for_project=False, allow_for_user=False)
        output = io.StringIO()
        with mock.patch.object(tool, "kernel32"), \
                mock.patch.object(tool, "console_sessions", return_value=[session]), \
                mock.patch.object(tool, "session_log_path", return_value=Path("session.jsonl")), \
                mock.patch.object(tool, "with_session", side_effect=with_session), \
                mock.patch.object(tool, "jsonl_line_count", side_effect=count_lines), \
                mock.patch.object(tool, "datetime") as datetime, \
                mock.patch.object(tool.time, "sleep", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(output):
            datetime.now.return_value.strftime.return_value = "2026-12-13 03:00:00"
            with self.assertRaises(KeyboardInterrupt):
                tool.monitor(args)
        self.assertEqual(events, ["read", "count", "approve"])
        self.assertEqual(output.getvalue().splitlines(), [
            "Watching 'GigaCode - project' (PIDs: 10)",
            "Log: session.jsonl",
            "2026-12-13 03:00:00 Log line 523",
        ])


class InstallerTest(unittest.TestCase):
    def run_tool(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                status = tool.main(list(args))
            except SystemExit as error:
                status = error.code
        return status, " ".join(output.getvalue().split())

    def test_installer_writes_wrappers(self):
        with tempfile.TemporaryDirectory() as directory:
            status, output = self.run_tool("install", directory)
            self.assertEqual(status, 0, output)
            for name in ("gigachat-auto-confirm", "gigachat-auto-confirm.cmd"):
                path = os.path.join(directory, name)
                self.assertTrue(os.path.isfile(path), name)
                with open(path, encoding="utf-8") as handle:
                    content = handle.read()
                    self.assertIn("gigachat-auto-confirm.py", content)
                    self.assertIn(sys.executable, content)

    def test_installer_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            status, output = self.run_tool("install", directory, "--dry-run")
            self.assertEqual(status, 0, output)
            self.assertIn("Dry run", output)
            self.assertEqual(os.listdir(directory), [])


if __name__ == "__main__":
    unittest.main()
