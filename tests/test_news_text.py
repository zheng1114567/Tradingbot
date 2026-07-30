import pytest

from advanced_trading_agent.data_agent.news_text import fetch_news_full_text


def test_fetch_news_full_text_rejects_non_http_url(monkeypatch):
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.news_text.requests.get",
        lambda *args, **kwargs: pytest.fail("request should not be sent"),
    )

    with pytest.raises(ValueError, match="absolute http"):
        fetch_news_full_text("file:///etc/passwd")


def test_fetch_news_full_text_rejects_private_ip(monkeypatch):
    monkeypatch.setattr(
        "advanced_trading_agent.data_agent.news_text.requests.get",
        lambda *args, **kwargs: pytest.fail("request should not be sent"),
    )

    with pytest.raises(ValueError, match="not public"):
        fetch_news_full_text("http://127.0.0.1/admin")
