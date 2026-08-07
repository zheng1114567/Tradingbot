"""Regression tests for ``.data-gate-step`` click binding (Phase 0.7).

.. deprecated:: v6.6
   console.legacy.js has been removed. The front-end is now split into ES
   modules (main.js, chat.js, timeline.js, sse.js, popover.js, drawer.js,
   utils.js). The 5-step data-gate click binding no longer exists in the
   new architecture. Tests are preserved as skipped placeholders so the
   migration is traceable.

TODO: Re-implement equivalent tests against the new ES modules if the
      data-gate-step UX is reintroduced.
"""

import pytest

pytestmark = pytest.mark.skip(
    reason="legacy console.js removed, migrated to ES modules (main.js/chat.js/...); "
    "data-gate-step click binding no longer exists in v6.6 chat-first UI"
)


def test_binding_marker_still_present() -> None:
    pass


@pytest.mark.parametrize("step_name", ("start", "scan", "shared", "per-ticker", "end"))
def test_each_step_gets_a11y_attributes(step_name: str) -> None:
    pass


@pytest.mark.parametrize("step_name", ("start", "scan", "shared", "per-ticker", "end"))
def test_clicking_any_step_invokes_start_data_gate_fetch(step_name: str) -> None:
    pass


def test_enter_key_triggers_fetch() -> None:
    pass


def test_space_key_triggers_fetch() -> None:
    pass


def test_other_keys_do_not_trigger_fetch() -> None:
    pass
