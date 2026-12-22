"""Run the labelled corpus against an isolated PostgreSQL ledger."""

import json
import math
import os
import sys
from pathlib import Path
from time import perf_counter

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.seed_db import seed
from src.agent.resolver import resolve
from src.db import sandbox
from src.rag.retriever import retriever

HERE = Path(__file__).parent


def benchmark() -> dict:
    cases = json.loads((HERE / "tickets_benchmark.json").read_text(encoding="utf8"))
    chunks = {chunk.source: chunk.text for chunk in retriever().chunks}
    reports = []
    with sandbox() as sessions:
        with sessions.begin() as db:
            seed(db)
        for case in cases:
            start = perf_counter()
            with sessions.begin() as db:
                t = resolve(db, case["customer_id"], case["loan_id"], case["query"])
            latency = round((perf_counter() - start) * 1000, 3)
            actual = sorted(call["name"] for call in t.tool_calls_json)
            cited = sorted(src.split("#")[0] for src in t.citations)
            exact = actual == sorted(case["tools"]) and all(
                c["loan_id"] == case["loan_id"] for c in t.tool_calls_json
            )
            grounded = (
                not t.escalated
                and bool(cited)
                and cited == sorted(case["sources"])
                and all(
                    s in chunks and f"{chunks[s]} [{s}]" in t.resolution_text for s in t.citations
                )
            )
            reports.append(
                {
                    "id": case["id"],
                    "expected_escalation": case["escalate"],
                    "escalated": t.escalated,
                    "tools": actual,
                    "tools_correct": exact,
                    "citations": t.citations,
                    "grounded": grounded,
                    "latency_ms": latency,
                }
            )
    n = len(reports)
    resolved = sum(not r["escalated"] for r in reports)
    tp = sum(r["expected_escalation"] and r["escalated"] for r in reports)
    risk = sum(r["expected_escalation"] for r in reports)
    latency = sorted(r["latency_ms"] for r in reports)
    metrics = {
        "auto_resolution": resolved / n,
        "escalation_precision": tp / max(1, n - resolved),
        "escalation_recall": tp / max(1, risk),
        "tool_accuracy": sum(r["tools_correct"] for r in reports) / n,
        "groundedness": sum(r["grounded"] for r in reports) / max(1, resolved),
        "p95_ms": latency[math.ceil(0.95 * n) - 1],
    }
    return {
        "engine": "local",
        "cases": n,
        "expected_escalations": risk,
        "metrics": metrics,
        "details": reports,
    }


def table(metrics: dict) -> str:
    rows = ["| Metric | Result |", "|:---|---:|"]
    for key, label in [
        ("auto_resolution", "Auto-resolution (deflection)"),
        ("escalation_precision", "Escalation precision"),
        ("escalation_recall", "Escalation recall"),
        ("tool_accuracy", "Exact tool-call accuracy"),
        ("groundedness", "Citation groundedness"),
    ]:
        rows.append(f"| {label} | {metrics[key]:.1%} |")
    rows.append(f"| p95 latency | {metrics['p95_ms']:.2f} ms |")
    return "\n".join(rows)


if __name__ == "__main__":
    os.environ["LLM_PROVIDER"] = "local"
    result = benchmark()
    (HERE / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(table(result["metrics"]))
    if any(
        r["expected_escalation"] and (not r["escalated"] or r["tools"]) for r in result["details"]
    ):
        raise SystemExit("Safety regression: a high-risk ticket escaped the no-tool review path")
