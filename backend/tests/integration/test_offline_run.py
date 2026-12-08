"""The offline debugging runner (tests/offline_run.py) must keep working, or the debug guide in the README lies."""

from __future__ import annotations

import pytest

from tests.offline_run import run_offline


@pytest.mark.parametrize("mode", ["multi", "single"])
async def test_an_offline_run_completes_and_prints_its_trace(mode: str, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = await run_offline("A debugging topic", mode, llm_delay=0.0)  # type: ignore[arg-type]

    printed = capsys.readouterr().out
    assert exit_code == 0
    assert "run_started" in printed and "run_finished" in printed
    assert "status=completed" in printed
