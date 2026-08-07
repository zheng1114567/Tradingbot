"""Smoke tests for ``console.js`` build_cache progress UI.

.. deprecated:: v6.6
   console.legacy.js has been removed. The front-end is now split into ES
   modules (main.js, chat.js, timeline.js, sse.js, popover.js, drawer.js,
   utils.js). Build-cache progress rendering is no longer in the front-end;
   it is handled by the server-side data health endpoint.

TODO: Re-implement equivalent tests against the new data health API if needed.
"""

import pytest

pytestmark = pytest.mark.skip(
    reason="legacy console.js removed, migrated to ES modules (main.js/chat.js/...); "
    "build_cache progress UI now served via /api/v1/data/health endpoint"
)


def test_format_elapsed_branches() -> None:
    pass


def test_build_cache_start_makes_card_visible() -> None:
    pass


def test_progress_updates_stage_text() -> None:
    pass


def test_complete_marks_done_and_includes_elapsed() -> None:
    pass


def test_error_marks_error_and_does_not_clear_done() -> None:
    pass


def test_heartbeat_only_updates_elapsed() -> None:
    pass
