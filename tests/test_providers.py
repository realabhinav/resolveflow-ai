import httpx
import pytest

from src.agent.provider import plan


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_valid_tool_response(monkeypatch, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv(provider.upper() + "_API_KEY", "test-key")

    def send(url, headers, timeout, json):
        assert "123456" not in str(json) and "alice@example.org" not in str(json)
        assert "test-key" not in url
        if provider == "openai":
            assert json["tool_choice"] == "required"
            assert headers["Authorization"] == "Bearer test-key"
            body = {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"function": {"name": "get_loan_summary", "arguments": "{}"}}
                            ]
                        }
                    }
                ]
            }
        else:
            assert json["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
            assert headers["x-goog-api-key"] == "test-key"
            body = {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"functionCall": {"name": "get_loan_summary", "args": {}}}]
                        }
                    }
                ]
            }
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", send)
    decision = plan("Balance 123456 alice@example.org", ("get_loan_summary",), ["sample"])
    assert decision.engine == provider and decision.calls == ("get_loan_summary",)


@pytest.mark.parametrize(
    "calls",
    [
        [("get_loan_summary", {"loan_id": 100})],
        [("log_waiver_request", {})],
        [("get_loan_summary", {})] * 2,
        [],
        None,
    ],
)
def test_untrusted_arguments_fail_closed(monkeypatch, calls):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "stub")

    def fake(*args):
        if calls is None:
            raise httpx.ReadTimeout("timeout")
        return calls

    monkeypatch.setattr("src.agent.provider.remote_calls", fake)
    decision = plan("My balance", ("get_loan_summary",), [])
    assert decision.calls == ("get_loan_summary",) and decision.engine == "local_fallback"


def test_remote_can_veto_but_never_override_risk(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "stub")
    attempts = []

    def veto(*args):
        attempts.append(True)
        return [("request_human", {})]

    monkeypatch.setattr("src.agent.provider.remote_calls", veto)
    for query in ["I suspect fraud", "Please waive my late fee"]:
        t = client.post(
            "/tickets/resolve", json={"customer_id": 1, "loan_id": 1, "query": query}
        ).json()
        assert t["escalated"] and not t["tool_calls_json"]
    assert attempts == [True]
