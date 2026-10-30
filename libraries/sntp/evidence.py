"""串口与 SNTP 事件的线程安全证据记录。"""

import json
import threading
import time
from pathlib import Path


class EvidenceRecorder:
    def __init__(self, output_directory):
        self.output_root = Path(output_directory)
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.write_lock = threading.RLock()
        self.current_case = None

    def __call__(self, event_data):
        event_data = dict(event_data, case_id=self.current_case)
        event_data.setdefault("utc", time.time())
        file_name = (
            "serial.jsonl" if event_data["kind"] == "console" else "sntp.jsonl"
        )
        with self.write_lock:
            with (self.output_root / file_name).open(
                "a", encoding="utf-8"
            ) as output_file:
                output_file.write(
                    json.dumps(event_data, ensure_ascii=False) + "\n"
                )
