import json

from eval.run_eval import HERE
from src.agent.intent import classify


def test_benchmark_composition():
    cases = json.loads((HERE / "tickets_benchmark.json").read_text(encoding="utf8"))
    assert len({c["query"] for c in cases}) == len(cases) == 40
    risks = [c for c in cases if c["escalate"]]
    assert len(risks) == 8
    assert all(classify(c["query"]).risk and not c["tools"] for c in risks)


def test_general_schedule_vs_remaining_count():
    assert not classify("How do instalment due dates work?").tools
    assert classify("How many installments are remaining?").tools == ("get_emi_schedule",)
