#!/usr/bin/env python3
"""
UI Smoke Tests - Requires live cluster with AUTON_LIVE_TESTS=1.
Verifies the UI served by the agent pod meets structural and accessibility requirements.
Uses curl + HTML parsing instead of Selenium for reliability in CI.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import urllib.request

import pytest

# Only run with AUTON_LIVE_TESTS=1
pytestmark = pytest.mark.live

# Base URL from environment (port-forwarded agent service)
BASE_URL = os.environ.get("AUTON_BASE_URL", "http://localhost:8080")


def _fetch(path: str) -> str:
    """Fetch a page from the UI server."""
    req = urllib.request.Request(BASE_URL + path)
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
        ct = resp.headers.get("Content-Type", "")
        assert "text/html" in ct
        return resp.read().decode("utf-8")


def test_ui_serves_index():
    """UI index.html serves successfully with key structural elements."""
    html = _fetch("/")

    # Key structural elements
    assert 'class="app"' in html
    assert 'id="sidebar"' in html
    assert 'id="main"' in html
    assert "<title>Auton" in html


def test_ui_serves_health():
    """UI /health endpoint still returns JSON (not HTML)."""
    req = urllib.request.Request(BASE_URL + "/health")
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
        ct = resp.headers.get("Content-Type", "")
        assert "application/json" in ct


def test_ui_no_external_assets():
    """UI contains no external CDN, web fonts, or tracking assets."""
    html = _fetch("/")

    forbidden = [
        "fonts.googleapis.com",
        "fonts.gstatic.com",
        "cdnjs.cloudflare.com",
        "unpkg.com",
        "cdn.jsdelivr.net",
        "google-analytics.com",
        "googletagmanager.com",
        "bootstrapcdn.com",
        "maxcdn.bootstrapcdn.com",
        "ajax.googleapis.com",
    ]
    for f in forbidden:
        assert f not in html, f"found external asset reference: {f}"

    # No external stylesheets or scripts (only inline or data:)
    # Check link[rel=stylesheet]
    stylesheet_matches = re.findall(r'<link[^>]+rel=["\']stylesheet["\'][^>]*href=["\']([^"\']+)["\']', html)
    for href in stylesheet_matches:
        assert href.startswith("data:") or "localhost" in href or "127.0.0.1" in href or href == "", f"external stylesheet: {href}"

    # Check script[src]
    script_matches = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html)
    for src in script_matches:
        assert src.startswith("data:") or "localhost" in src or "127.0.0.1" in src or src == "", f"external script: {src}"


def test_ui_dark_theme_default():
    """UI defaults to dark theme (data-theme=dark on html or body)."""
    html = _fetch("/")
    # Check for dark theme indicator
    assert 'data-theme="dark"' in html or "dark" in html.lower()


def test_ui_tabs_exist():
    """All 8 tabs are present in sidebar."""
    html = _fetch("/")

    expected_tabs = {
        "overview", "chat", "incidents", "approvals",
        "tasks", "learning", "audit", "provider"
    }

    # Check for tab buttons with data-tab attribute
    tab_matches = re.findall(r'data-tab=["\']([^"\']+)["\']', html)
    found = {t for t in tab_matches if t in expected_tabs}
    assert found == expected_tabs, f"missing tabs: {expected_tabs - found}"


def test_ui_responsive_viewport():
    """UI has responsive viewport meta tag."""
    html = _fetch("/")
    assert 'name="viewport"' in html
    assert "width=device-width" in html


def test_ui_auth_flow_elements():
    """Auth modal, token test, and 401 handling elements exist."""
    html = _fetch("/")

    # Check for auth-related elements
    assert "localStorage" in html or "auton.token" in html
    assert "auth" in html.lower()
    # Check for token button and auth banner
    assert 'id="token-btn"' in html or 'id="banner-token"' in html
    assert 'id="auth-banner"' in html


def test_ui_aria_and_focus():
    """Basic accessibility: ARIA roles, focusable elements."""
    html = _fetch("/")

    # Sidebar should have role="navigation" or similar
    assert 'id="sidebar"' in html
    # Check for role on sidebar or nav
    assert 'role="navigation"' in html or 'role="tablist"' in html

    # Tabs should have role="tab"
    assert 'role="tab"' in html
    # At least 8 tabs
    tab_count = html.count('role="tab"')
    assert tab_count >= 8, f"expected at least 8 tabs, found {tab_count}"

    # Main content area
    assert 'id="main"' in html


def test_ui_theme_toggle():
    """Theme toggle button exists."""
    html = _fetch("/")
    # Find theme toggle button
    assert 'id="theme-toggle"' in html or 'class="theme-toggle"' in html or 'aria-label="Switch theme"' in html


def test_ui_command_palette():
    """Command palette (Ctrl+K) elements exist."""
    html = _fetch("/")
    # Check for command palette trigger in HTML/JS
    assert "Command" in html or "Palette" in html or "ctrl+k" in html.lower() or "meta+k" in html.lower()


def test_ui_key_structural_ids():
    """Key structural element IDs are present."""
    html = _fetch("/")

    required_ids = [
        "sidebar", "main", "tabs", "page-title", "health-chip",
        "health-text", "provider-chip", "provider-name", "model-name",
        "theme-toggle", "token-btn", "auth-banner", "kbd-palette",
        "menu-btn", "nav-count-incidents", "nav-count-approvals",
        "nav-count-tasks", "ov-tiles", "ov-queue", "ov-workers",
        "ov-watchers", "ov-recent",
    ]

    for elem_id in required_ids:
        assert f'id="{elem_id}"' in html, f"missing element id: {elem_id}"


def test_ui_svg_icons():
    """Inline SVG sprite is present (no icon font)."""
    html = _fetch("/")
    assert '<svg class="sprite"' in html
    assert '<symbol id="i-' in html
    assert '<use href="#i-' in html


def test_ui_javascript_boots_without_errors():
    """The inline JS parses, runs, and updates the UI (no inert 'checking...')."""
    chrome = next(
        (path for name in ("google-chrome", "google-chrome-stable", "chromium",
                           "chromium-browser", "chrome")
         if (path := shutil.which(name))),
        None,
    )
    if not chrome:
        pytest.skip("Chrome is not installed")
    with tempfile.TemporaryDirectory() as profile:
        result = subprocess.run(
            [
                chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
                f"--user-data-dir={profile}", "--enable-logging=stderr", "--v=0",
                "--virtual-time-budget=6000", "--dump-dom", BASE_URL + "/",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    assert result.returncode == 0, result.stderr[-1000:]
    assert 'id="health-text">API ok' in result.stdout, (
        "UI JavaScript did not boot — health chip never updated from 'checking…'"
    )
    assert "Uncaught" not in result.stderr, (
        "UI JavaScript threw an uncaught error:\n" + result.stderr[-1000:]
    )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
