"""菜单集成检查：选择、停止请求及收尾期间的界面状态。"""

import tempfile
import unittest
from pathlib import Path


class MenuTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from libraries.execution.menu import TestLauncher

        try:
            self.window = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"当前环境不支持 Tk 窗口：{error}")
        self.window.withdraw()
        self.addCleanup(self.window.destroy)
        self.launcher = TestLauncher(self.window)

    def test_default_selection_and_group_toggle(
        self,
    ):
        all_ids = {entry.test_id for entry in self.launcher.entries}
        self.assertTrue(all_ids)
        self.assertEqual(self.launcher.selected_ids, all_ids)
        test_id = next(iter(all_ids))
        test_node = self.launcher.test_nodes[test_id]
        self.launcher.toggle_node(test_node)
        self.assertEqual(self.launcher.selected_ids, all_ids - {test_id})
        self.assertEqual(self.launcher.tree.set(test_node, "status"), "未选择")
        protocol_node = self.launcher.tree.get_children()[0]
        self.launcher.toggle_node(protocol_node)
        self.assertEqual(self.launcher.selected_ids, all_ids)
        self.launcher.toggle_node(protocol_node)
        self.assertEqual(len(self.launcher.selected_ids), 0)
        self.assertEqual(str(self.launcher.start_button["state"]), "disabled")
        self.assertEqual(
            self.launcher.tree.set(
                next(iter(self.launcher.test_nodes.values())), "status"
            ),
            "未选择",
        )
        self.launcher.toggle_node(protocol_node)
        self.assertEqual(self.launcher.selected_ids, all_ids)
        self.assertEqual(str(self.launcher.start_button["state"]), "normal")

    def test_stop_writes_request_and_locks_selection_until_cleanup_ends(self):
        with tempfile.TemporaryDirectory() as directory_name:
            original_selection = set(self.launcher.selected_ids)
            self.launcher.running = True
            self.launcher.output_root = Path(directory_name)
            self.launcher.request_stop()
            self.assertTrue((Path(directory_name) / "cancel.request").exists())
            self.assertTrue(self.launcher.stop_event.is_set())
            self.launcher.select_all(False)
            self.assertEqual(self.launcher.selected_ids, original_selection)
            self.launcher.handle_event(
                dict(kind="runEnded", outcome="cancelled", exit_code=1)
            )
            self.assertFalse(self.launcher.running)

    def test_cleanup_failure_is_visible_even_after_all_tests_pass(self):
        total = len(self.launcher.selected_ids)
        self.launcher.progress_bar.configure(maximum=total)
        self.launcher.handle_event(
            dict(
                kind="testEnded",
                test_id=next(iter(self.launcher.selected_ids)),
                status="PASS",
                message="",
                counts=dict(PASS=total, FAIL=0, SKIP=0),
            )
        )
        self.launcher.handle_event(
            dict(
                kind="runEnded",
                outcome="completed",
                exit_code=1,
                cleanup=dict(status="failed", errors=["模拟恢复失败"]),
            )
        )
        self.assertIn("恢复失败", self.launcher.stage_text.get())
        self.assertEqual(
            str(self.launcher.cleanup_label["foreground"]), "#b42318"
        )

    def test_zero_exit_code_without_cleanup_record_requires_confirmation(self):
        self.launcher.handle_event(
            dict(kind="runEnded", outcome="completed", exit_code=0)
        )
        self.assertIn("未取得完整恢复结果", self.launcher.cleanup_text.get())
        self.assertEqual(
            str(self.launcher.cleanup_label["foreground"]), "#8a5700"
        )

    def test_final_teardown_failure_replaces_live_pass(self):
        """实时通过可被套件收尾推翻，最终界面须与报告一致。"""
        test_id = next(iter(self.launcher.selected_ids))
        self.launcher.handle_event(
            dict(
                kind="testEnded",
                test_id=test_id,
                status="PASS",
                message="",
                counts=dict(PASS=1, FAIL=0, SKIP=0),
            )
        )
        self.launcher.handle_event(
            dict(
                kind="runEnded",
                outcome="completed",
                exit_code=1,
                counts_final=True,
                counts=dict(PASS=0, FAIL=1, SKIP=0),
                tests=[
                    dict(test_id=test_id, status="FAIL", message="收尾失败")
                ],
                cleanup=dict(status="failed", errors=["收尾失败"]),
            )
        )
        self.assertEqual(
            self.launcher.tree.set(
                self.launcher.test_nodes[test_id], "status"
            ),
            "失败",
        )
        self.assertIn("通过 0，失败 1", self.launcher.counts_text.get())


class LauncherReturnTests(unittest.TestCase):
    """保护菜单把收尾结论交回入口，供 runTests.cmd 判断退出码。"""

    def test_open_launcher_returns_last_completion(self):
        from unittest.mock import Mock, patch

        completion = {"exit_code": 1, "success": False}
        launcher = Mock(completion=completion)
        with patch("libraries.execution.menu.tk.Tk") as tk_type:
            tk_type.return_value = Mock()
            with patch(
                "libraries.execution.menu.TestLauncher", return_value=launcher
            ):
                from libraries.execution.menu import open_launcher

                self.assertIs(open_launcher(), completion)
