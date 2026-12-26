"""Hermetic checks on the inline JavaScript in the bundled UI.

The UI is a single HTML file with an inline script. The UI smoke tests only
check static structure, so a JavaScript syntax error can still ship and make
the whole page inert ("checking..." forever). Validate the script parses with
Node when it is available (it is on GitHub-hosted runners).
"""
from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
UI = ROOT / "mcp" / "ui" / "index.html"


def _inline_scripts() -> list[str]:
    html = UI.read_text(encoding="utf-8")
    return re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)


def test_ui_has_inline_script():
    scripts = _inline_scripts()
    assert scripts, "index.html has no inline <script>"
    assert any(s.strip() for s in scripts), "index.html inline script is empty"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_inline_javascript_parses():
    node = shutil.which("node")
    scripts = _inline_scripts()
    assert scripts, "index.html has no inline <script>"
    for index, script in enumerate(scripts):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(script)
            path = pathlib.Path(fh.name)
        try:
            result = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                text=True,
            )
        finally:
            path.unlink(missing_ok=True)
        assert result.returncode == 0, (
            f"inline script #{index} has a JavaScript syntax error:\n"
            f"{result.stderr}"
        )


def test_ui_uses_custom_accessible_comboboxes():
    """The UI keeps its ID-based select API with custom comboboxes, not native selects."""
    html = UI.read_text(encoding="utf-8")
    assert "<select" not in html
    assert 'role="combobox"' in html
    assert 'role="listbox"' in html
    assert 'role="option"' in html
    for combo_id in (
        "incident-filter", "incident-cause-filter", "task-queue", "task-status",
        "m-kind", "m-cause", "approval-filter", "policy-mode",
        "p-provider", "p-policy",
    ):
        assert f'id="{combo_id}" data-combo' in html, combo_id


def test_ui_dialogs_trap_focus_and_document_has_no_dashes():
    visible = UI.read_text(encoding="utf-8")
    assert "\u2014" not in visible and "\u2013" not in visible
    assert "trapFocusTab" in visible
    assert 'id="auth-modal" role="dialog" aria-modal="true"' in visible
    assert 'id="palette-modal" role="dialog" aria-modal="true"' in visible
