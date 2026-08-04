"""LLM 客户端测试"""

from advanced_trading_agent.llm.client import (
    LLMClient,
    create_llm,
    resolve_openai_compatible_settings,
)
from advanced_trading_agent.agents.schemas import MarketReport


class TestLLMClient:
    """测试 LLM 客户端工厂和初始化"""

    def test_create_default(self):
        # NOTE: provider/model 实际值由 .env 决定 (Config 单例), 这里只断"非空 + 温度对"。
        # 真正的 provider / model 契约由 scripts/preflight_check.py 覆盖。
        client = create_llm()
        assert client.provider != ""
        assert client.model != ""
        assert client.temperature == 0.1

    def test_create_custom(self):
        client = create_llm(provider="openai", model="gpt-4o", temperature=0.5)
        assert client.provider == "openai"
        assert client.model == "gpt-4o"
        assert client.temperature == 0.5

    def test_deepseek_client(self, monkeypatch):
        """DeepSeek 客户端应返回 OpenAI 实例"""
        monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
        client = create_llm(provider="deepseek")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)
        assert c.base_url.host == "api.deepseek.com"

    def test_openai_client(self, monkeypatch):
        """OpenAI 客户端应返回 OpenAI 实例"""
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        client = create_llm(provider="openai")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)

    def test_qwen_client_uses_dashscope_compatible_endpoint(self, monkeypatch):
        """Qwen ??? DashScope OpenAI-compatible endpoint"""
        monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
        client = create_llm(provider="qwen", model="qwen-flash")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)
        assert c.base_url.host == "dashscope.aliyuncs.com"

    def test_kimi_client_uses_moonshot_openai_compatible_endpoint(self, monkeypatch):
        monkeypatch.setenv("KIMI_API_KEY", "test-key")
        client = create_llm(provider="kimi")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)
        assert c.base_url.host == "api.moonshot.cn"
        assert client.model == "moonshot-v1-8k"

    def test_glm_client_uses_bigmodel_openai_compatible_endpoint(self, monkeypatch):
        monkeypatch.setenv("GLM_API_KEY", "test-key")
        client = create_llm(provider="glm")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)
        assert c.base_url.host == "open.bigmodel.cn"
        assert client.model == "glm-4-flash"

    def test_provider_key_aliases(self, monkeypatch):
        monkeypatch.setenv("MOONSHOT_API_KEY", "moonshot-key")
        settings = resolve_openai_compatible_settings("kimi")
        assert settings.api_key == "moonshot-key"
        assert settings.api_key_env == "MOONSHOT_API_KEY"

    def test_anthropic_import_error_when_not_installed(self, monkeypatch):
        """Anthropic provider 应在缺少 SDK 时给出明确提示"""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        client = create_llm(provider="anthropic")
        try:
            client.client
        except ImportError as e:
            assert "anthropic" in str(e).lower()
        except Exception:
            pass  # 如果 SDK 已安装则不会抛 ImportError

    def test_custom_provider(self, monkeypatch):
        """自定义 OpenAI 兼容端点"""
        monkeypatch.setenv("CUSTOM_API_KEY", "test-key")
        monkeypatch.setenv("CUSTOM_BASE_URL", "https://custom.api.com/v1")
        client = create_llm(provider="custom", model="custom-model")
        c = client.client
        from openai import OpenAI

        assert isinstance(c, OpenAI)
        assert "custom.api.com" in str(c.base_url)

    def test_missing_api_key_doesnt_crash_init(self, monkeypatch):
        """缺失 API key 不应在初始化时崩溃"""
        # 确保环境变量不存在
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
        monkeypatch.delenv("QWEN_API_KEY", raising=False)
        client = create_llm(provider="deepseek")
        # 初始化应成功; 调用时才会失败
        assert client.client is not None

    def test_parse_structured_accepts_markdown_json_block(self):
        payload = """```json
{"market_state":"正常","position_cap":0.6,"capital_confirmation":"资金确认","sector_preference":[],"risk_warning":null,"reasoning":"ok"}
```"""

        parsed = LLMClient._parse_structured(payload, MarketReport)

        assert parsed.market_state == "正常"

    def test_openai_structured_fallback_uses_json_prompt(self):
        captured = {}

        class Message:
            content = (
                '{"market_state":"正常","position_cap":0.6,'
                '"capital_confirmation":"资金确认","sector_preference":[],'
                '"risk_warning":null,"reasoning":"fallback"}'
            )

        class Choice:
            message = Message()

        class Response:
            choices = [Choice()]

        class Completions:
            def create(self, **kwargs):
                captured.update(kwargs)
                return Response()

        class Chat:
            completions = Completions()

        class FakeClient:
            chat = Chat()

        client = create_llm(provider="openai")
        client._client = FakeClient()

        result = client._call_openai(
            {
                "model": "fake",
                "messages": [{"role": "user", "content": "x"}],
                "temperature": 0.1,
                "max_tokens": 100,
            },
            response_format=MarketReport,
            use_native_response_format=False,
        )

        assert result.reasoning == "fallback"
        assert "response_format" not in captured
        assert "valid JSON only" in captured["messages"][-1]["content"]


def test_openai_usage_recorded_to_cost_tracker():
    class Message:
        content = "ok"

    class Choice:
        message = Message()

    class Usage:
        prompt_tokens = 100
        completion_tokens = 20

    class Response:
        choices = [Choice()]
        usage = Usage()

    class Completions:
        def create(self, **kwargs):
            return Response()

    class Chat:
        completions = Completions()

    class FakeClient:
        chat = Chat()

    from advanced_trading_agent.llm.cost_tracker import COST_TRACKER

    before = COST_TRACKER.total_tokens
    client = create_llm(provider="openai")
    client._client = FakeClient()
    result = client._call_openai(
        {
            "model": "fake",
            "messages": [{"role": "user", "content": "x"}],
            "temperature": 0.1,
            "max_tokens": 100,
        }
    )
    assert result == "ok"
    assert COST_TRACKER.total_tokens - before == 120  # 100 in + 20 out
