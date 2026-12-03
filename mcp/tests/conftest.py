"""Shared fixtures for the agent tests.

`agent_server.WORKSPACE` is read once at import time, so the workspace path is
set here *before* importing the module. Each test gets the same directory,
emptied between tests.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import sys
import tempfile

import pytest

WORKSPACE = pathlib.Path(tempfile.mkdtemp(prefix="agent-workspace-"))
os.environ["AGENT_WORKSPACE"] = str(WORKSPACE)
# Audit records live outside the workspace so workspace-listing tests stay clean.
AUDIT_DIR = pathlib.Path(tempfile.mkdtemp(prefix="agent-audit-"))
os.environ["AGENT_AUDIT_DIR"] = str(AUDIT_DIR)
# The Learn stage (Phase 7) keeps its outcomes and profiles in their own
# directory; it is emptied between tests (see the fixture below).
LEARN_DIR = pathlib.Path(tempfile.mkdtemp(prefix="agent-learn-"))
os.environ["AGENT_LEARN_DIR"] = str(LEARN_DIR)
# The HTTP tests exercise routing, not auth; production sets AGENT_API_TOKEN.
# But for live tests we need auth enabled, so only set default when not running live tests.
if os.environ.get("AUTON_LIVE_TESTS", "0") != "1":
    os.environ.setdefault("AGENT_AUTH_DISABLED", "1")
os.environ.setdefault("AGENT_K8S_ENABLED", "1")
os.environ.setdefault("AGENT_K8S_WRITE", "1")

# Make `import agent_server` work when pytest is run from mcp/.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


# ---------------------------------------------------------------------------
# Pytest markers for test categorization
# ---------------------------------------------------------------------------
# live:     requires a running cluster with port-forwards, auth token
# e2e:      creates/updates real workloads in auton-apps (destructive)
# install:  requires helm, kubectl, cluster access
# ui:       requires headless Chrome, serves UI, checks JS console
# destructive: modifies cluster state beyond repair path (creates deployments)
# gpu:      requires AMD GPU and Ollama with loaded model
# kind:     kind CI E2E test (no GPU, no LLM, tests repair path only)
# ---------------------------------------------------------------------------

def pytest_configure(config):
    config.addinivalue_line("markers", "live: requires live cluster with port-forwards and auth")
    config.addinivalue_line("markers", "e2e: creates real workloads in auton-apps (destructive)")
    config.addinivalue_line("markers", "install: requires helm, kubectl, cluster access")
    config.addinivalue_line("markers", "ui: requires headless Chrome, serves UI, checks JS")
    config.addinivalue_line("markers", "destructive: modifies cluster state beyond repair path")
    config.addinivalue_line("markers", "gpu: requires AMD GPU and Ollama with loaded model")
    config.addinivalue_line("markers", "agent: requires agent to process tasks (slow, uses LLM)")
    config.addinivalue_line("markers", "kind: kind CI E2E test (no GPU, no LLM, tests repair path)")


def _live_tests_enabled() -> bool:
    """Check if live tests should run via environment variable."""
    return os.environ.get("AUTON_LIVE_TESTS", "0") == "1"


def pytest_collection_modifyitems(config, items):
    """Skip live/e2e/install/ui/gpu/agent tests unless explicitly enabled."""
    if _live_tests_enabled():
        return  # Run all tests when explicitly enabled

    skip_live = pytest.mark.skip(reason="live tests require AUTON_LIVE_TESTS=1")
    skip_e2e = pytest.mark.skip(reason="e2e tests require AUTON_LIVE_TESTS=1")
    skip_install = pytest.mark.skip(reason="install tests require AUTON_LIVE_TESTS=1")
    skip_ui = pytest.mark.skip(reason="ui tests require AUTON_LIVE_TESTS=1")
    skip_gpu = pytest.mark.skip(reason="gpu tests require AUTON_LIVE_TESTS=1")
    skip_agent = pytest.mark.skip(reason="agent tests require AUTON_LIVE_TESTS=1")

    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
        elif "e2e" in item.keywords:
            item.add_marker(skip_e2e)
        elif "install" in item.keywords:
            item.add_marker(skip_install)
        elif "ui" in item.keywords:
            item.add_marker(skip_ui)
        elif "gpu" in item.keywords:
            item.add_marker(skip_gpu)
        elif "agent" in item.keywords:
            item.add_marker(skip_agent)


def _empty(directory: pathlib.Path) -> None:
    for child in directory.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


@pytest.fixture()
def ws():
    """An empty workspace for the current test."""
    _empty(WORKSPACE)
    yield WORKSPACE


@pytest.fixture(autouse=True)
def isolated_learning():
    """Every test starts with an empty learning store.

    The Learn stage writes outcomes and profiles to disk; without this the
    state of one test would leak into the next (a learned OOM step, a
    quarantined resource, ...).
    """
    import learning
    import ops_controller

    _empty(LEARN_DIR)
    service = learning.LearningService(learning.LearningStore(str(LEARN_DIR)))
    previous = ops_controller.LEARNING
    ops_controller.LEARNING = service
    yield service
    ops_controller.LEARNING = previous


@pytest.fixture()
def audit_dir():
    """An empty audit directory for the current test."""
    _empty(AUDIT_DIR)
    yield AUDIT_DIR


@pytest.fixture()
def srv():
    import agent_server

    return agent_server
