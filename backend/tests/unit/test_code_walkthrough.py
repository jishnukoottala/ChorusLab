"""The code walkthrough page must stay true to the code (docs/code_walkthrough).

The build already knows how to check itself, so this test runs it: every function and class explained, no explanation
left over for something that was renamed, every code link in the prose resolving, diagram text fitting its boxes, and
the committed HTML equal to what the build would produce now (the page embeds line numbers, so a stale page points at
the wrong lines). If this fails, run `python docs/code_walkthrough/build.py` and commit the result.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BUILD = Path(__file__).resolve().parents[3] / "docs" / "code_walkthrough" / "build.py"


def test_the_walkthrough_page_is_complete_and_up_to_date() -> None:
    result = subprocess.run(
        [sys.executable, str(BUILD), "--check"], capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, f"{result.stderr or result.stdout}\nFix: python docs/code_walkthrough/build.py"
