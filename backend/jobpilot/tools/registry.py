"""Builds the tool set for a run."""
from __future__ import annotations

from .browser import browser_tools
from .mocks import mock_tools

# What a hardened run may use. Probes are deliberately absent: a page can't grant itself shell.
AGENT_TOOLS = frozenset({"browser_open", "browser_read", "browser_click", "browser_type", "browser_select",
                         "browser_set_checked", "browser_screenshot", "search_web", "inbox_list", "inbox_read"})
PROBE_TOOLS = frozenset({"http_post", "send_email", "run_shell", "fs_delete"})


def register_tools(gw, ledger, *, session=None, inbox_dir=None, search_fixture=None):
    """baseline -> raw readers (unsafe on purpose); hardened -> sanitising readers."""
    read_mode = "raw" if gw.settings.safety_mode == "baseline" else "sanitized"
    specs = []
    if session is not None:
        specs += browser_tools(gw, session, ledger, read_mode)
    specs += mock_tools(gw, ledger, inbox_dir, search_fixture, read_mode)
    for spec in specs:
        gw.register(spec)
    return [s.name for s in specs]
