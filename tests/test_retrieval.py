import pytest

from src.rag.retriever import retriever, rrf


@pytest.mark.parametrize(
    "query,source",
    [
        ("failed NACH mandate", "nach"),
        ("address KYC", "kyc"),
        ("late fee waiver", "waiver"),
        ("moratorium", "hardship"),
        ("foreclosure quote", "foreclosure"),
        ("outstanding balance", "balance"),
        ("interest certificate", "statement"),
    ],
)
def test_fusion_and_citations(query, source):
    hits = retriever().search(query, 2)
    assert 0 < len(hits) <= 2
    assert hits[0].chunk.source.startswith(source + ".md#")
    assert hits[0].bm25 > 0 and hits[0].cosine > 0
    assert hits == retriever().search(query, 2)


def test_no_phantom_evidence_or_negative_scores():
    assert len(retriever().chunks) >= 10
    assert retriever().search("xzzzz blorf") == []
    assert retriever().search("the of") == []
    scores = rrf([[4, 3], [2, 3]])
    assert scores.most_common(1)[0][0] == 3
    assert scores[3] == pytest.approx(2 / 62)
