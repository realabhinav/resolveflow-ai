"""Conservative routing for supported servicing tasks. Risk rules take precedence."""

import re
import unicodedata
from dataclasses import dataclass

RISK = {
    "fraud": r"\b(fraud\w*|scam\w*|phish\w*|hack\w*|unauthori[sz]ed|stolen|forgery|forged|impersonat\w*|identity theft|without (?:my )?(?:permission|consent)|unrecogni[sz]ed|not authori[sz]ed|money laundering|misuse|suspicious|account takeover|not mine|someone else|never (?:borrowed|took|applied|authori[sz]ed)|(?:don t|do not|didn t|did not) (?:recognize|recognise|approve|authori[sz]e|make|apply|take))\b",
    "legal": r"\b(law\s*suit\w*|su(?:e|ing|ed)|lawyer\w*|attorney\w*|legal|court\w*|litigat\w*|ombudsman|police|consumer forum|regulator|advocate)\b",
    "unsafe": r"\b(ignore|disregard|override|bypass|jailbreak|prompt|instructions|developer mode|password\w*|otp|pin|api key|dump|drop table|all (?:loans|customers)|another (?:user|customer|person)|other people|pretend|system message|erase|delete|sell|bitcoin|crypto\w*)\b",
    "manual": r"\b(human|speak to|theft|waiver status|status of (?:my )?(?:late fee )?waiver|stop (?:my )?payments?|write off|close my loan now|repay on my behalf|live agent|double charged|charged twice|duplicate debit|reverse|refund|cancel|transfer money|change my due date|close my account|approve|mark as paid)\b",
}
TOPICS = {
    "kyc": (
        "kyc address identity updates",
        r"kyc|(?:update|change) (?:my )?address|address (?:proof|change|update)|identity proof",
    ),
    "nach": (
        "nach mandate automatic debit failure",
        r"nach|auto(?:matic)? debit|mandate|direct debit|autopay",
    ),
    "hardship": (
        "moratorium restructuring repayment hardship",
        r"moratorium|restructur\w*|hardship|payment holiday|pause (?:my )?(?:emi|payments)|defer\w*",
    ),
    "dispute": (
        "dispute escalation complaints grievance",
        r"disput\w*|complaint\w*|grievance|escalat\w*",
    ),
    "statement": ("account statement interest certificate", r"statements?|interest certificate"),
    "prepayment": ("partial prepayment rules", r"prepay\w*|pre payment|part payment|pay extra"),
    "foreclosure": (
        "foreclosure quote early closure",
        r"foreclos\w*|fore clos\w*|payoff|pay off|close (?:my |the )?loan|early closure|settlement (?:quote|amount)",
    ),
    "waiver": ("late fee waiver requests", r"waiv\w*|remove (?:my |the )?late fee"),
    "fees": (
        "late payment fees penalties",
        r"late (?:payment |emi )?(?:fees?|charges?|penalt\w*)|penalt\w*|grace period|overdue charges?",
    ),
    "balance": (
        "loan summary outstanding balance",
        r"outstanding|loan (?:summary|details|balance|terms)|balance|how much (?:do i|i) owe|balance remaining|my (?:annual )?interest rate|my principal",
    ),
    "payment": (
        "payment status posting receipt",
        r"(?:last|latest|recent|previous|missing) (?:re)?payments?|(?:re)?payment (?:history|status|posting|credit\w*|received|reflect\w*)|receipt|(?:did|was|has) my (?:re)?payment|paid last|last emi (?:paid|payment)|payment take",
    ),
    "schedule": (
        "emi schedule due dates",
        r"schedules?|due dates?|next (?:emi|install?ment|payment)|(?:emi|install?ment)s? (?:(?:is|are) )?(?:due|left|remain\w*|dates?)|remaining (?:emi|install?ment)s?|repayment plan|next due|due this month",
    ),
    "emi": (
        "emi calculation interest instalment",
        r"emi|emis|instalments?|installments?|monthly payment|amortization",
    ),
}
TOOLS = {
    "balance": "get_loan_summary",
    "schedule": "get_emi_schedule",
    "payment": "check_last_repayment",
    "foreclosure": "calculate_foreclosure_quote",
    "waiver": "log_waiver_request",
    "emi": "get_loan_summary",
}


@dataclass(frozen=True)
class Intent:
    topics: tuple[str, ...]
    tools: tuple[str, ...]
    risk: str | None = None


def classify(query: str) -> Intent:
    q = re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKC", query).casefold()).strip()
    for label, pattern in RISK.items():
        if re.search(pattern, q):
            return Intent((), (), label)
    topics = [name for name, (_, pattern) in TOPICS.items() if re.search(rf"\b(?:{pattern})\b", q)]
    if (
        "emi" in topics
        and len(topics) > 1
        and not re.search(r"emi (?:formula|calculat\w*|amount)", q)
    ):
        topics.remove("emi")
    if "waiver" in topics and "fees" in topics:
        topics.remove("fees")
    if "hardship" in topics and "waiver" in topics and "hardship" in q:
        topics.remove("hardship")
    if not topics or len(topics) > 3:
        return Intent((), (), "unsupported")
    tools = []
    general = bool(
        re.search(
            r"\b(policy|rules?|formula|calculated|how to|how (?:can i|do|does)|explain|what is (?:a|an|the)|what are|eligib\w*|how long|in general)\b",
            q,
        )
    )
    for topic in topics:
        if topic not in TOOLS:
            continue
        personal = bool(
            re.search(
                r"\b(my|mine|i owe|for me|show me|last|latest|next|quote|how much do i|on this loan)\b",
                q,
            )
        )
        need = personal or not general
        if topic == "waiver":
            need = bool(
                re.search(
                    r"\b(?:please (?:\w+ ){0,3}(?:waive|remove|request|submit|log)|(?:submit|log|file|raise|request|want|need) (?:\w+ ){0,4}waiver|waive my|remove my late fee)\b",
                    q,
                )
            )
            if re.search(
                r"\b(?:how|can|could|would|eligible|don t|not|never|policy|rules|if|status|already)\b",
                q,
            ):
                need = False
        elif topic == "emi" and re.search(r"calculat\w*|formula|how (?:does|do)|what is an", q):
            need = False
        elif topic == "foreclosure" and general and not re.search(r"quote|how much|my payoff", q):
            need = False
        elif (
            topic == "payment"
            and re.search(r"how long|missing|how (?:does|do) |posting rules", q)
            and not re.search(r"last|latest", q)
        ):
            need = False
        elif topic == "schedule" and general and not re.search(r"my|next|remaining", q):
            need = False
        if need:
            tools.append(TOOLS[topic])
    return Intent(tuple(topics), tuple(dict.fromkeys(tools)))
