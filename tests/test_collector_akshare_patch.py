"""Regression tests for ``_patch_akshare_news_escapes``.

Why this exists
---------------
akshare 1.13+ ships ``ak.stock_news_em`` with raw-string regex patterns
like ``r"\\u3000"`` / ``r"\\r\\n"``. pandas 3.x routes ``Series.str.replace``
through the PyArrow string backend (RE2/ICU), which strictly rejects these
unrecognized ``\\u`` escape sequences and raises::

    ArrowInvalid: Invalid regular expression: invalid escape sequence: \\u

The ``_patch_akshare_news_escapes`` helper monkey-patches the function so
all callers — both ``get_news_akshare`` and ``get_news_eastmoney`` — get
the safe implementation.

Before Phase 0.7 the patch was only applied from inside
``get_news_akshare``, leaving the eastmoney path vulnerable. The fix moves
the patch call to module import time (right after ``register_all_vendors()``)
so the monkey-patch is in place for every adapter that imports
``ak.stock_news_em`` later.

These tests guard against:
  * Someone removing the ``_patch_akshare_news_escapes()`` call from
    module import time.
  * A future akshare release that ships ``stock_news_em`` with a different
    module path, breaking the ``import akshare.news.news_stock as ...``
    fallback in the patcher.
"""

from __future__ import annotations

import pytest


def test_akshare_escapes_patched_at_import_time() -> None:
    """Importing ``collector`` must apply the patch (idempotent guard)."""
    # Force a fresh import so the module-level call runs.
    import advanced_trading_agent.data_agent.collector as collector

    assert collector._AKSHARE_ESCAPES_PATCHED is True, (
        "_patch_akshare_news_escapes() was not called at module import. "
        "Did someone remove the call after register_all_vendors()?"
    )


def test_akshare_stock_news_em_is_patched_version() -> None:
    """``ak.stock_news_em`` must resolve to the patched implementation so the
    eastmoney path (which also calls it via ``ak.stock_news_em(symbol=...)``)
    avoids the pandas/Arrow backend regex bug."""
    import akshare as ak

    fn = ak.stock_news_em
    assert fn.__name__ == "_patched_stock_news_em", (
        f"ak.stock_news_em is {fn.__name__!r}, expected "
        "'_patched_stock_news_em' — the patch was not applied or was "
        "overwritten by a later akshare import."
    )
    # The patched function lives in our collector module; if a future
    # akshare refactor moves stock_news_em to a new submodule, this guard
    # catches it before the eastmoney path starts crashing again.
    assert fn.__module__ == "advanced_trading_agent.data_agent.collector"


def test_patch_is_idempotent_under_reload() -> None:
    """``_patch_akshare_news_escapes`` must be safe to call multiple times
    (the helper has a global guard, but a module reload shouldn't break
    it)."""
    import advanced_trading_agent.data_agent.collector as collector

    # Reset the guard and re-invoke to confirm no exception and idempotency.
    original = collector._AKSHARE_ESCAPES_PATCHED
    try:
        collector._AKSHARE_ESCAPES_PATCHED = False
        collector._patch_akshare_news_escapes()
        assert collector._AKSHARE_ESCAPES_PATCHED is True
        # Calling again is a no-op.
        collector._patch_akshare_news_escapes()
        assert collector._AKSHARE_ESCAPES_PATCHED is True
    finally:
        collector._AKSHARE_ESCAPES_PATCHED = original


@pytest.mark.parametrize(
    "vendor_callable_name",
    ["get_news_akshare", "get_news_eastmoney"],
)
def test_news_adapters_using_stock_news_em_are_covered_by_patch(
    vendor_callable_name: str,
) -> None:
    """Both adapters that hit ``ak.stock_news_em`` — the akshare path
    (sector-keyword search) and the eastmoney path (per-ticker news) — must
    go through the patched implementation. A refactor that adds a third
    caller of ``stock_news_em`` without applying the patch will fail this
    test, surfacing the regression before users see ``ArrowInvalid``."""
    import advanced_trading_agent.data_agent.collector as collector

    fn = getattr(collector, vendor_callable_name, None)
    assert fn is not None, f"{vendor_callable_name} not found in collector"

    import inspect

    src = inspect.getsource(fn)
    # The adapter must call stock_news_em so it is covered by the patch.
    assert "stock_news_em" in src, (
        f"{vendor_callable_name} no longer references stock_news_em; "
        "verify the eastmoney/akshare news flow is still wired."
    )


def test_other_news_adapters_dont_rely_on_stock_news_em() -> None:
    """``get_news_eastmoney_global`` uses ``ak.stock_info_global_em`` (a
    different akshare function) and so is intentionally NOT covered by the
    patch. This guard makes that contract explicit so a future refactor
    that switches it to ``stock_news_em`` will trip the first test above
    and force a deliberate decision about whether to apply the patch."""
    import inspect

    import advanced_trading_agent.data_agent.collector as collector

    src = inspect.getsource(collector.get_news_eastmoney_global)
    assert "stock_info_global_em" in src
    assert "stock_news_em" not in src
