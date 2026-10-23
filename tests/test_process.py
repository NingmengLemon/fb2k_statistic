from __future__ import annotations

import os
import subprocess
import sys

from fb2k_statistic.utils.process import is_process_alive


def test_current_process_is_alive() -> None:
    assert is_process_alive(os.getpid()) is True


def test_invalid_pids_are_unknown() -> None:
    assert is_process_alive(0) is None
    assert is_process_alive(-1) is None


def test_finished_process_is_not_alive() -> None:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    pid = process.pid
    process.wait()

    assert is_process_alive(pid) is False
