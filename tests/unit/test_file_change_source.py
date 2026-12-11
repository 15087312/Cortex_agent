"""文件变化源：扫描发布 created/modified/deleted + 集成描述格式化"""
from pathlib import Path

from modules.perception.difference.sources.file_source import FileChangeSource
from modules.perception.integration import PerceptionIntegrator


def test_file_source_publishes_all_change_types(tmp_path):
    src = FileChangeSource(dirs=[str(tmp_path)], interval=0.5)
    seen = []
    src._publish = lambda path, change: seen.append(change)

    src._scan_once(publish=False)  # baseline
    f = tmp_path / "a.py"
    f.write_text("v1")
    src._scan_once(publish=True)
    assert "created" in seen

    f.write_text("v2")
    src._scan_once(publish=True)
    assert "modified" in seen

    f.unlink()
    src._scan_once(publish=True)
    assert "deleted" in seen


def test_file_change_description_integrator():
    desc = PerceptionIntegrator._format_description(
        "file.change", {"description": "文件修改: main.py"}
    )
    assert desc == "文件修改: main.py"
