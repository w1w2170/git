"""轻量本地测试菜单。仅主线程操作窗口，工作线程负责执行和恢复。"""

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from libraries.device.settings import PROJECT_ROOT
from libraries.execution.catalog import discover_tests
from libraries.execution.runner import run_selected

STATUS_LABELS = dict(PASS="通过", FAIL="失败", SKIP="跳过")


class TestLauncher:
    def __init__(self, window, entries=None):
        self.window = window
        self.entries = list(
            entries if entries is not None else discover_tests()
        )
        self.selected_ids = {entry.test_id for entry in self.entries}
        self.node_tests = {}
        self.test_nodes = {}
        self.node_titles = {}
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.running = False
        self.output_root = None
        self.completion = None
        self.worker_thread = None
        self.window.title("中科交换机自动化测试")
        if os.name == "nt":
            self.window.iconbitmap(
                default=str(PROJECT_ROOT / "resources/app.ico")
            )
        self.window.geometry("1060x780")
        self.window.minsize(820, 620)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.selection_text = tk.StringVar()
        self.stage_text = tk.StringVar(
            value="选择需要执行的测试用例，然后点击“开始测试”。"
        )
        self.counts_text = tk.StringVar(value="")
        self.cleanup_text = tk.StringVar(value="恢复状态：尚未开始测试。")
        self.build_window()
        self.build_tree()
        self.refresh_selection()
        self.window.after(100, self.process_events)

    def build_window(self):
        body = ttk.Frame(self.window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body, text="测试用例", font=("Microsoft YaHei UI", 16, "bold")
        ).pack(anchor="w")
        ttk.Label(body, textvariable=self.selection_text).pack(
            anchor="w", pady=(4, 8)
        )
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 8))
        self.select_all_button = ttk.Button(
            toolbar, text="全选", command=lambda: self.select_all(True)
        )
        self.select_all_button.pack(side="left")
        self.clear_button = ttk.Button(
            toolbar, text="全部取消", command=lambda: self.select_all(False)
        )
        self.clear_button.pack(side="left", padx=8)
        ttk.Label(
            toolbar,
            text="点击名称或按空格切换选择；点击箭头展开或收起。",
        ).pack(side="left", padx=8)

        tree_frame = ttk.Frame(body)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            tree_frame, columns=("status",), selectmode="browse"
        )
        self.tree.heading("#0", text="测试领域 / 用例组 / 测试用例")
        self.tree.heading("status", text="本轮状态")
        self.tree.column("#0", width=720, minwidth=420)
        self.tree.column("status", width=130, minwidth=100, stretch=False)
        scroll_bar = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scroll_bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll_bar.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.click_node)
        self.tree.bind("<space>", self.toggle_focused)
        self.tree.tag_configure("PASS", foreground="#18763b")
        self.tree.tag_configure("FAIL", foreground="#b42318")
        self.tree.tag_configure("SKIP", foreground="#8a5700")
        self.tree.tag_configure("notSelected", foreground="#777777")

        ttk.Label(
            body,
            text="开始前，请确认设备连接、串口及测试网络参数已配置。",
            wraplength=960,
        ).pack(anchor="w", pady=(10, 4))
        ttk.Label(body, textvariable=self.stage_text, wraplength=960).pack(
            anchor="w"
        )
        ttk.Label(body, textvariable=self.counts_text).pack(anchor="w", pady=4)
        self.cleanup_label = ttk.Label(
            body, textvariable=self.cleanup_text, wraplength=960
        )
        self.cleanup_label.pack(anchor="w", pady=(0, 4))
        self.progress_bar = ttk.Progressbar(body, mode="determinate")
        self.progress_bar.pack(fill="x", pady=(0, 8))
        self.console = ScrolledText(
            body,
            height=7,
            wrap="word",
            state="disabled",
            font=("Consolas", 10),
        )
        self.console.pack(fill="x")

        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(12, 0))
        self.start_button = ttk.Button(
            actions, text="开始测试", command=self.start
        )
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            actions,
            text="停止并恢复",
            command=self.request_stop,
            state="disabled",
        )
        self.stop_button.pack(side="left", padx=8)
        self.report_button = ttk.Button(
            actions,
            text="打开报告",
            command=self.open_report,
            state="disabled",
        )
        self.report_button.pack(side="left")
        self.folder_button = ttk.Button(
            actions,
            text="打开结果目录",
            command=self.open_folder,
            state="disabled",
        )
        self.folder_button.pack(side="left", padx=8)
        self.exit_button = ttk.Button(actions, text="退出", command=self.close)
        self.exit_button.pack(side="right")

    def build_tree(self):
        group_nodes = {}
        for entry in self.entries:
            parent_node = ""
            for group_id, group_title in entry.groups:
                if group_id not in group_nodes:
                    group_node = self.tree.insert(
                        parent_node, "end", open=parent_node == ""
                    )
                    group_nodes[group_id] = group_node
                    self.node_titles[group_node] = group_title
                    self.node_tests[group_node] = set()
                parent_node = group_nodes[group_id]
                self.node_tests[parent_node].add(entry.test_id)
            test_node = self.tree.insert(
                parent_node, "end", values=("待执行",)
            )
            self.test_nodes[entry.test_id] = test_node
            self.node_titles[test_node] = entry.name
            self.node_tests[test_node] = {entry.test_id}

    def refresh_selection(self):
        for node_id, test_ids in self.node_tests.items():
            selected_count = len(test_ids & self.selected_ids)
            check_mark = (
                "☑"
                if selected_count == len(test_ids)
                else "☐"
                if not selected_count
                else "◩"
            )
            count_label = (
                f"  ({selected_count}/{len(test_ids)})"
                if len(test_ids) > 1
                else ""
            )
            self.tree.item(
                node_id,
                text=check_mark
                + "  "
                + self.node_titles[node_id]
                + count_label,
            )
        self.selection_text.set(
            f"已选择 {len(self.selected_ids)} / {len(self.entries)} "
            "条测试用例；"
            "默认全选，可按需取消。"
        )
        self.start_button.configure(
            state="normal"
            if self.selected_ids and not self.running
            else "disabled"
        )
        if not self.running:
            for test_id, node_id in self.test_nodes.items():
                if test_id not in self.selected_ids:
                    self.tree.item(
                        node_id, values=("未选择",), tags=("notSelected",)
                    )
                elif self.tree.set(node_id, "status") == "未选择":
                    self.tree.item(node_id, values=("待执行",), tags=())

    def select_all(self, selected):
        if not self.running:
            self.selected_ids = (
                {entry.test_id for entry in self.entries}
                if selected
                else set()
            )
            self.refresh_selection()

    def toggle_node(self, node_id):
        if self.running or node_id not in self.node_tests:
            return
        test_ids = self.node_tests[node_id]
        if test_ids <= self.selected_ids:
            self.selected_ids.difference_update(test_ids)
        else:
            self.selected_ids.update(test_ids)
        self.refresh_selection()

    def click_node(self, event):
        node_id = self.tree.identify_row(event.y)
        element_name = self.tree.identify_element(event.x, event.y)
        if (
            self.tree.identify_column(event.x) == "#0"
            and "indicator" not in element_name
        ):
            self.toggle_node(node_id)

    def toggle_focused(self, event):
        self.toggle_node(self.tree.focus())
        return "break"

    def append_console(self, text):
        self.console.configure(state="normal")
        self.console.insert("end", text)
        # 限制窗口中的日志量；完整记录保留在本地 console.txt。
        if int(self.console.index("end-1c").split(".")[0]) > 1500:
            self.console.delete("1.0", "301.0")
        self.console.see("end")
        self.console.configure(state="disabled")

    def start(self):
        if self.running or not self.selected_ids:
            return
        self.running = True
        self.output_root = None
        self.completion = None
        self.stop_event = threading.Event()
        self.counts_text.set("")
        self.stage_text.set("正在检查环境…")
        self.cleanup_text.set("恢复状态：等待本轮收尾结果。")
        self.cleanup_label.configure(foreground="#777777")
        self.progress_bar.configure(maximum=len(self.selected_ids), value=0)
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")
        for test_id, node_id in self.test_nodes.items():
            self.tree.item(
                node_id,
                values=(
                    "待执行" if test_id in self.selected_ids else "未选择",
                ),
                tags=() if test_id in self.selected_ids else ("notSelected",),
            )
        self.select_all_button.configure(state="disabled")
        self.clear_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.report_button.configure(state="disabled")
        self.folder_button.configure(state="disabled")
        self.refresh_selection()
        selected_ids = frozenset(self.selected_ids)

        def execute():
            try:
                self.completion = run_selected(
                    self.entries,
                    selected_ids,
                    self.events.put,
                    self.stop_event,
                )
            except Exception as error:
                self.completion = dict(
                    kind="runEnded",
                    exit_code=255,
                    outcome="launcherFailure",
                    message=str(error),
                )
                self.events.put(self.completion)

        self.worker_thread = threading.Thread(
            target=execute, name="HardwareTests", daemon=False
        )
        self.worker_thread.start()

    def request_stop(self):
        if not self.running:
            return
        self.stop_event.set()
        if self.output_root is not None:
            (self.output_root / "cancel.request").touch()
        self.stop_button.configure(state="disabled")
        self.stage_text.set(
            "已请求停止，正在恢复设备并释放资源，请等待收尾完成。"
        )
        self.cleanup_text.set("恢复状态：已请求停止，等待收尾结果。")

    def handle_event(self, event):
        kind = event["kind"]
        if kind == "runStarted":
            self.output_root = Path(event["output_directory"])
            if self.stop_event.is_set():
                (self.output_root / "cancel.request").touch()
            self.append_console(f"结果目录：{self.output_root}\n")
        elif kind == "console":
            self.append_console(event["text"])
        elif kind == "stage":
            self.stage_text.set(event["message"])
            self.append_console(event["message"] + "\n")
        elif kind == "testStarted":
            node_id = self.test_nodes.get(event["test_id"])
            if node_id:
                self.tree.item(node_id, values=("执行中",), tags=())
                self.tree.see(node_id)
            self.stage_text.set("执行中：" + event["name"])
        elif kind == "testEnded":
            node_id = self.test_nodes.get(event["test_id"])
            if node_id:
                self.tree.item(
                    node_id,
                    values=(
                        STATUS_LABELS.get(event["status"], event["status"]),
                    ),
                    tags=(event["status"],),
                )
            counts = event["counts"]
            finished_count = sum(counts.values())
            self.progress_bar.configure(value=finished_count)
            self.counts_text.set(
                f"已完成 {finished_count} / {len(self.selected_ids)}；"
                f"通过 {counts['PASS']}，"
                f"失败 {counts['FAIL']}，跳过 {counts['SKIP']}"
            )
            if event["message"]:
                self.append_console(
                    self.node_titles.get(node_id, event["test_id"])
                    + "："
                    + event["message"]
                    + "\n"
                )
        elif kind == "runEnded":
            if event.get("counts_final"):
                for test in event["tests"]:
                    node_id = self.test_nodes.get(test["test_id"])
                    if node_id:
                        self.tree.item(
                            node_id,
                            values=(STATUS_LABELS[test["status"]],),
                            tags=(test["status"],),
                        )
                counts = event["counts"]
                finished_count = sum(counts.values())
                self.progress_bar.configure(value=finished_count)
                self.counts_text.set(
                    f"已完成 {finished_count} / {len(self.selected_ids)}；"
                    f"通过 {counts['PASS']}，失败 {counts['FAIL']}，"
                    f"跳过 {counts['SKIP']}"
                )
            self.running = False
            self.select_all_button.configure(state="normal")
            self.clear_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            outcome = event["outcome"]
            if outcome == "cancelled":
                message = "测试执行已停止。"
            elif outcome == "completed":
                message = (
                    "测试执行已结束。"
                    if event["exit_code"] == 0
                    else "测试执行已结束，存在失败或异常，请查看报告。"
                )
            else:
                message = "测试运行异常：" + event.get(
                    "message", "请查看本地结果目录。"
                )
            cleanup = event.get("cleanup", {})
            self.show_cleanup_result(cleanup)
            if cleanup.get("status") == "failed":
                message += " 恢复失败，请人工确认设备和系统服务状态。"
            self.stage_text.set(message)
            self.append_console(message + "\n")
            for test_id, node_id in self.test_nodes.items():
                if (
                    test_id in self.selected_ids
                    and self.tree.set(node_id, "status") == "待执行"
                ):
                    self.tree.item(node_id, values=("未执行",))
            if self.output_root is not None:
                self.folder_button.configure(state="normal")
                if (self.output_root / "report.html").is_file():
                    self.report_button.configure(state="normal")
            self.refresh_selection()

    def show_cleanup_result(self, cleanup):
        status = cleanup.get("status", "unknown")
        message, color = {
            "passed": (
                "恢复状态：恢复及资源清理已完成。",
                "#18763b",
            ),
            "failed": (
                "恢复状态：本轮存在恢复或清理失败，请人工确认。",
                "#b42318",
            ),
            "notRequired": (
                "恢复状态：未进入硬件执行，无需恢复。",
                "#777777",
            ),
        }.get(
            status,
            (
                "恢复状态：未取得完整恢复结果，请查看报告并确认设备状态。",
                "#8a5700",
            ),
        )
        self.cleanup_text.set(message)
        self.cleanup_label.configure(foreground=color)
        self.append_console(message + "\n")
        for error in cleanup.get("errors", []):
            self.append_console("[恢复结果] " + error + "\n")

    def process_events(self):
        # 单次只处理一批消息，让点击、重绘和停止按钮保持响应。
        for event_index in range(100):
            try:
                self.handle_event(self.events.get_nowait())
            except queue.Empty:
                break
        self.window.after(100, self.process_events)

    def open_report(self):
        if (
            self.output_root is not None
            and (self.output_root / "report.html").is_file()
        ):
            os.startfile(self.output_root / "report.html")

    def open_folder(self):
        if self.output_root is not None:
            os.startfile(self.output_root)

    def close(self):
        if self.running:
            self.request_stop()
            messagebox.showinfo(
                "正在恢复",
                "已请求停止。收尾完成后可关闭窗口，避免中断恢复。",
                parent=self.window,
            )
            return
        self.window.destroy()


def open_launcher():
    window = tk.Tk()
    launcher = None
    try:
        launcher = TestLauncher(window)
        window.mainloop()
    finally:
        try:
            window.destroy()
        except tk.TclError:
            pass
    return None if launcher is None else launcher.completion
