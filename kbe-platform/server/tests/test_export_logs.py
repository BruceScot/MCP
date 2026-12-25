"""Exports carry the run.log of a program that is still running (12-25: task 76 exported during its run)."""

from types import SimpleNamespace as NS

from kbe_platform.workflow.export import live_run_logs


class Conn:
    hostname = "pc-designer"

    def __init__(self, holder, files):
        self.holder, self.files = holder, files

    async def get_file(self, path):
        return self.files.get(path)


async def test_the_running_program_log_is_read_from_the_node():
    log = "\ufeffSTART\r\nSTEP 输入\r\nERROR step=[后盖曲面截断] KbeException: …\r\nRETRY\r\n".encode()
    running = Conn({"task_id": 7, "log_path": "kbe_runs/task7/run.log", "label": "测试"}, {"kbe_runs/task7/run.log": log})
    other = Conn({"task_id": 8, "log_path": "kbe_runs/task8/run.log"}, {})
    idle = Conn(None, {})
    found = await live_run_logs(NS(conns={1: running, 2: other, 3: idle}), 7)
    assert len(found) == 1 and found[0]["node"] == "pc-designer" and found[0]["path"] == "kbe_runs/task7/run.log"
    assert found[0]["log"].startswith("START") and "RETRY" in found[0]["log"]
    assert await live_run_logs(NS(conns={1: running}), 9) == []
