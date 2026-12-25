from pathlib import Path

import pytest

import xdclint


@pytest.fixture
def lint(tmp_path):
    """Write the sources to files, check them, and return the report."""

    def run(xdc, hdl=None, suffix=".sv", **options):
        texts = [xdc] if isinstance(xdc, str) else xdc
        xdc_files = []
        for number, text in enumerate(texts):
            path = tmp_path / f"pins{number}.xdc"
            path.write_text(text, encoding="utf-8")
            xdc_files.append(path)
        hdl_files = []
        if hdl is not None:
            path = tmp_path / f"top{suffix}"
            path.write_text(hdl, encoding="utf-8")
            hdl_files.append(path)
        return xdclint.check(xdc_files, hdl_files, **options)

    return run


@pytest.fixture
def examples() -> Path:
    return Path(__file__).parent.parent / "examples"


def rules(report):
    return [f.rule for f in report.findings]
