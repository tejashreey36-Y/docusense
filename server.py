#!/usr/bin/env python3
"""
DocuSense local server.

Serves public/ and forwards POST /api/ai to the Google Gemini API, so the app
runs exactly as it does on Vercel but without Node, npm or the Vercel CLI.

    python server.py                 # real analysis (needs GEMINI_API_KEY)
    python server.py --mock          # offline demo mode, no API key needed
    python server.py --port 8080     # pick a port

The API key is read from the GEMINI_API_KEY environment variable or from a
.env file next to this script. It never reaches the browser.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MAX_PROMPT_CHARS = 200_000
MAX_IMAGES = 12
DEFAULT_MODEL = "gemini-3.5-flash-lite"
MODEL = os.environ.get("MODEL") or DEFAULT_MODEL

MOCK = False


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
def load_dotenv() -> None:
    """Minimal .env reader: KEY=value lines, # comments, optional quotes."""
    for name in (".env.local", ".env"):
        path = ROOT / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = value


# --------------------------------------------------------------------------
# mock engine: canned, deterministic replies so the UI can be demoed offline
# --------------------------------------------------------------------------
RISK_RULES = [
    (
        r"sole discretion|dissatisfied",
        "Withholding payment at the other side's sole discretion",
        "high",
        "The client can keep money back simply by saying it is dissatisfied, with no objective test and no time limit. In practice that makes payment optional.",
        "Replace sole discretion with written reasons, a right to withhold only disputed amounts, and a deadline to raise a dispute.",
        "Only disputed amounts may be withheld, with written reasons within 15 days",
        "A 10% retention released after sign-off",
        "I am happy to accept a retention against sign-off, but payment for accepted work needs a fixed date.",
        ["payment-practice", "ica-s73-74"],
    ),
    (
        r"non[- ]compete|shall not work for|24 months after|restraint of trade",
        "Post-termination non-compete",
        "high",
        "A ban on working in the same industry after the contract ends is a restraint of trade. Indian courts generally do not enforce these against employees or freelancers, so you would be promising something the other side probably cannot enforce, while your own income is at risk.",
        "Delete the post-termination restriction and keep confidentiality plus a narrow non-solicit of named clients for six months.",
        "Remove the non-compete entirely",
        "Non-solicit of named clients for 6 months",
        "Confidentiality already protects your information, so I would rather keep that and drop the industry-wide ban.",
        ["ica-s27"],
    ),
    (
        r"terminate[^.]{0,100}without notice|may terminate at any time",
        "One-sided termination without notice",
        "high",
        "One side can end the contract instantly while the other has to give long notice and may lose unpaid fees. That is a serious imbalance and leaves you with no wind-down time.",
        "Make notice mutual, add a cure period for breach, and require payment for work already done.",
        "30 days notice for both sides, and payment for completed work",
        "15 days notice plus payment of undisputed invoices",
        "I can accept termination for convenience, but it needs to apply to both of us and cover work already delivered.",
        ["termination-practice", "ica-s16-19"],
    ),
    (
        r"without limit|unlimited|all losses",
        "Unlimited liability on one side only",
        "high",
        "Your liability has no cap while theirs is limited to one month of fees. A single dispute could cost far more than the whole contract is worth.",
        "Cap both sides at fees paid in the previous 12 months, exclude indirect loss, and carve out fraud and wilful misconduct.",
        "A mutual cap of 12 months of fees",
        "A cap equal to the total contract value",
        "A mutual cap tied to fees paid is standard, and I am happy to keep the carve-outs for fraud and wilful misconduct.",
        ["liability-practice", "ica-s124-125"],
    ),
    (
        r"forfeit|penalty|fixed penalty|liquidated",
        "Forfeiture and fixed penalties",
        "high",
        "Losing all unpaid fees, or paying a large fixed sum per breach, is a penalty rather than compensation for real loss. Courts can reduce these, but only after a dispute you would have to fund.",
        "Limit recovery to actual loss proven by the other side, and remove automatic forfeiture of earned fees.",
        "Remove forfeiture; damages limited to proven loss",
        "A reasonable pre-estimate tied to actual loss",
        "I would rather we agree that damages reflect actual loss than a fixed figure.",
        ["ica-s73-74"],
    ),
    (
        r"90 days|ninety days",
        "Long payment period",
        "medium",
        "Waiting 90 days for payment strains cash flow. Where the supplier is a registered micro or small enterprise, the statutory outer limit is 45 days.",
        "Ask for 30 days, or 45 days at most, with interest on late payment.",
        "Payment within 30 days of a valid invoice",
        "45 days with 1% monthly interest on late payment",
        "Thirty days is what my other clients work to, and I can invoice monthly to keep amounts small.",
        ["msmed-s15-16", "payment-practice"],
    ),
    (
        r"renews automatically|renew automatically|auto[- ]renew|automatically renew",
        "Automatic renewal with a long notice window",
        "medium",
        "The contract renews itself unless you remember to give 90 days notice. That is easy to miss and locks you in for another full term.",
        "Shorten the notice window to 30 days and add a renewal reminder email.",
        "A 30-day notice window and a reminder 45 days before renewal",
        "A 45-day window with a reminder",
        "Could we shorten the notice window and have you email a reminder before it renews?",
        ["renewal-practice"],
    ),
    (
        r"pre-existing|background ip|existing materials",
        "Assignment of pre-existing materials",
        "medium",
        "The clause takes ownership of tools and material you made before this contract, for no extra payment. That goes beyond the deliverables you are being paid for.",
        "Keep ownership of pre-existing material and grant a licence for its use inside the deliverables.",
        "A licence for pre-existing material, not an assignment",
        "Assignment limited to material created for this project",
        "I am glad to assign the new work; my existing templates stay mine and you get a licence to use them here.",
        ["copyright-s17-19", "ip-background"],
    ),
    (
        r"governing law|governed by|courts of|jurisdiction",
        "Governing law and forum",
        "low",
        "The chosen courts decide where any dispute is fought. That is workable here, but check the travel and cost if you are not based there.",
        "Keep the governing law, but confirm the forum is practical for you.",
        "Add a mediation step before litigation",
        "Arbitration seated in your city",
        "The governing law is fine; I would just like a short mediation step before anyone files a case.",
        ["governing-law", "dispute-practice"],
    ),
]

CHECKLISTS = {
    "employment": [
        "Role, place of work, probation and confirmation terms",
        "Salary breakup, variable pay and bonus clawback conditions",
        "Notice period: equal for both sides, and buy-out terms",
        "Non-compete and non-solicit: during employment vs after exit",
        "Confidentiality and IP assignment limited to work done in employment",
        "Service bond or training-cost recovery: reasonableness",
        "Termination grounds and definition of cause",
        "Gratuity, provident fund, leave and working hours under applicable laws",
        "Dispute resolution and governing law",
    ],
    "lease": [
        "Parties, property description and proof of ownership",
        "Term, lock-in period and who can exit",
        "Rent, escalation, due date and late charges",
        "Security deposit amount, refund timeline and permitted deductions",
        "Maintenance and repairs: who pays for what",
        "Subletting and use restrictions",
        "Notice and termination rights of each party",
        "Stamp duty and registration (11-month vs longer term)",
        "Landlord entry, inspection and eviction conditions",
        "Utilities, society charges and police verification",
    ],
    "nda": [
        "Definition and scope of confidential information",
        "Standard exclusions (public, already known, independently developed, legally required)",
        "Mutual or one-way obligations",
        "Term of confidentiality and treatment of trade secrets",
        "Permitted use and permitted recipients",
        "Return or destruction of information",
        "Remedies, injunction and liability",
        "Governing law and dispute resolution",
    ],
    "service": [
        "Scope of work and acceptance criteria",
        "Fees, payment timeline, late interest and withholding rights",
        "Term, renewal and termination for convenience and for cause with cure period",
        "IP ownership: deliverables vs pre-existing materials",
        "Liability cap, indemnity scope and insurance",
        "Confidentiality and data protection",
        "Subcontracting and assignment",
        "Force majeure",
        "Non-compete and exclusivity",
        "Governing law, seat and dispute resolution",
    ],
    "tos": [
        "Who can accept the terms and how acceptance works",
        "Fees, refunds and cancellation",
        "Unilateral changes to terms and notice of changes",
        "Data use, privacy and consent",
        "Limitation of liability and disclaimers",
        "Termination or suspension of account by either side",
        "Governing law, jurisdiction and arbitration",
        "Auto-renewal and subscription terms",
    ],
    "loan": [
        "Principal, interest rate and annualised cost in a Key Fact Statement",
        "Fees: processing, documentation, insurance",
        "Prepayment and foreclosure charges",
        "Default, penal charges and recovery process",
        "Security, collateral and guarantee obligations",
        "Repayment schedule and moratorium",
        "Rights to change rate or terms",
        "Dispute resolution and grievance redressal",
    ],
    "general": [
        "Parties correctly named with authority to sign",
        "Clear scope, price and timelines",
        "Term, renewal and termination for each side",
        "Payment and late-payment terms",
        "Intellectual property and confidentiality",
        "Liability cap and indemnity",
        "Dispute resolution, governing law and jurisdiction",
        "Assignment and force majeure",
        "Stamp duty and signing formalities",
    ],
}

TYPE_HINTS = [
    ("lease", r"landlord|tenant|tenancy|rent|premises|lessor|lessee"),
    ("employment", r"employee|employer|salary|appointment|probation|gratuity"),
    ("nda", r"confidential information|non-disclosure|nda"),
    ("service", r"contractor|freelance|services|deliverables|vendor"),
    ("tos", r"terms of service|users|subscription|account"),
    ("loan", r"loan|borrower|lender|emi|interest"),
]


def detect_type(text: str) -> str:
    low = text.lower()
    best, score = "general", 0
    for name, pattern in TYPE_HINTS:
        n = len(re.findall(pattern, low))
        if n > score:
            best, score = name, n
    return best


def sentences(text: str) -> list[str]:
    out = []
    for line in re.split(r"\n+", text):
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) < 25:
            continue
        if line.isupper() and not line.endswith(".") and len(line.split()) <= 10:
            continue  # section heading, not a clause
        for part in re.split(r"(?<=[.;])\s+(?=[A-Z(])", line):
            part = part.strip()
            if len(part) >= 25:
                out.append(part)
    return out


def short(text: str, limit: int = 26) -> str:
    words = text.split()
    return " ".join(words[:limit])


def find_clause(text: str, pattern: str) -> str:
    for s in sentences(text):
        if re.search(pattern, s, re.I):
            return short(s)
    return ""


def mock_analyse(prompt: str) -> dict:
    doc = prompt.split("\n\nDOCUMENT:\n", 1)[-1]
    kind = detect_type(doc)
    lines = [s for s in sentences(doc)]
    low = doc.lower()

    risks = []
    for pattern, title, sev, why, suggestion, ask, fallback, script, refs in RISK_RULES:
        clause = find_clause(doc, pattern)
        if not clause:
            continue
        risks.append(
            {
                "title": title,
                "severity": sev,
                "clause": clause,
                "why": why,
                "suggestion": suggestion,
                "questionsForLawyer": [
                    "Is this clause enforceable in India as drafted?",
                    "What is a realistic compromise the other side usually accepts?",
                ],
                "referenceIds": refs,
                "confidence": "high" if sev == "high" else "medium",
                "negotiation": {"ask": ask, "fallback": fallback, "script": script},
            }
        )

    order = {"high": 0, "medium": 1, "low": 2}
    risks.sort(key=lambda r: order.get(r["severity"], 3))

    groups = {"autoRenewal": r"renew", "hiddenObligations": r"withhold|sole discretion|pre-existing",
              "penalties": r"penalt|forfeit|liquidated", "terminationRestrictions": r"terminat|notice"}
    by = {"autoRenewal": [], "hiddenObligations": [], "penalties": [], "terminationRestrictions": []}
    for key, pattern in groups.items():
        for s in lines:
            if re.search(pattern, s, re.I):
                by[key].append({"detail": short(s, 22), "clause": short(s)})
                break

    checklist = CHECKLISTS.get(kind, CHECKLISTS["general"])
    missing = []
    for item, needle in [
        ("A liability cap", r"liabilit|cap"),
        ("A confidentiality clause", r"confidential"),
        ("Force majeure", r"force majeure|act of god"),
        ("A dispute resolution clause", r"arbitrat|jurisdiction|courts"),
        ("Assignment and subcontracting rules", r"assign|subcontract"),
    ]:
        if not re.search(needle, low):
            missing.append(
                {"item": item, "whyItMatters": "Without it the default legal position applies, which may not suit you."}
            )

    money = re.findall(r"(?:INR|Rs\.?|₹)\s?[\d,]+(?:\.\d+)?", doc)
    dates = []
    for label, pattern in [
        ("Notice period", r"(\d+)\s*(?:days|months)"),
        ("Renewal notice", r"renew[a-z]*[^.]{0,80}?(\d+)\s*days"),
    ]:
        m = re.search(pattern, doc, re.I)
        if m:
            dates.append(
                {"label": label, "when": m.group(0).strip(), "isoDate": None, "note": "Counted from the date in the clause."}
            )

    high = sum(1 for r in risks if r["severity"] == "high")
    med = sum(1 for r in risks if r["severity"] == "medium")
    low_count = sum(1 for r in risks if r["severity"] == "low")
    score = min(100, high * 22 + med * 10 + low_count * 4 + min(10, len(missing) * 2))
    fairness = max(5, 50 - high * 12 - med * 4)

    return {
        "docType": {
            "lease": "Residential rental agreement",
            "employment": "Employment agreement",
            "nda": "Non-disclosure agreement",
            "service": "Service or vendor contract",
            "tos": "Terms of service",
            "loan": "Loan or finance agreement",
            "general": "Contract",
        }[kind],
        "summary": (
            "This is a "
            + {"lease": "rental", "employment": "employment", "nda": "confidentiality",
               "service": "services", "tos": "online terms", "loan": "loan",
               "general": "commercial"}[kind]
            + " agreement between two parties. "
            f"{high} high-risk and {med} medium-risk clauses were found, mainly around "
            + (risks[0]["title"].lower() if risks else "standard commercial terms")
            + ". The terms lean towards the other party, so several points are worth negotiating before signing."
        ),
        "parties": [
            "Party A — the individual or smaller party (being advised)",
            "Party B — the company or larger party",
        ],
        "keyTerms": [
            {"label": "Type", "value": "Commercial agreement governed by Indian law"},
            {"label": "Money mentioned", "value": ", ".join(money[:3]) if money else "Not stated in figures"},
            {"label": "Risk score", "value": f"{score}/100"},
        ],
        "obligations": [
            "Deliver the work or service described in the agreement on time.",
            "Keep the other party's information confidential.",
            "Comply with the notice and payment process set out in the clauses below.",
        ],
        "governingLaw": {
            "law": "Laws of India (state named in the document)",
            "jurisdiction": "Courts named in the document",
            "disputeResolution": "Litigation in the named courts; no arbitration clause found"
            if "arbitrat" not in low
            else "Arbitration clause present",
            "note": "Confirm the forum is practical for you before signing.",
        },
        "beforeYouSign": {
            "autoRenewal": by["autoRenewal"],
            "hiddenObligations": by["hiddenObligations"],
            "penalties": by["penalties"],
            "terminationRestrictions": by["terminationRestrictions"],
            "checklist": checklist[:8],
        },
        "risks": risks,
        "missing": missing,
        "fairness": {
            "partyA": "You",
            "partyB": "The other party",
            "favoursPartyAPercent": fairness,
            "explanation": "Scored from the number and severity of one-sided clauses found.",
        },
        "dates": dates,
        "glossary": [
            {"term": "Indemnity", "meaning": "A promise to cover someone else's loss or legal costs."},
            {"term": "Liquidated damages", "meaning": "A sum fixed in advance as the price of a breach."},
            {"term": "Force majeure", "meaning": "An unexpected event that excuses performance."},
            {"term": "Non-solicit", "meaning": "A promise not to poach the other side's clients or staff."},
            {"term": "Assignment", "meaning": "Transferring the contract to someone else."},
            {"term": "Cure period", "meaning": "Time allowed to fix a breach before termination."},
        ],
        "scoreReason": f"{high} high-risk and {med} medium-risk clauses, plus {len(missing)} missing standard protections.",
    }


def mock_ask(prompt: str) -> dict:
    doc = prompt.split("\n\nDOCUMENT:\n", 1)[-1]
    question = prompt.rsplit("NEW QUESTION:", 1)[-1].strip()
    doc = doc.split("\n\nNEW QUESTION:", 1)[0]
    words = [w for w in re.findall(r"[a-z]{4,}", question.lower())]
    best, score = "", 0
    for s in sentences(doc):
        n = sum(1 for w in words if w in s.lower())
        if n > score:
            best, score = s, n
    if not best or score == 0:
        return {
            "found": False,
            "answer": "The document does not appear to deal with this point.",
            "evidence": [],
            "missingInfo": "Nothing in the text covers it. Ask the other party to add a clause, and check with a lawyer.",
            "lawIds": [],
        }
    return {
        "found": True,
        "answer": "The document addresses this in the clause quoted below. Read it together with the termination and payment clauses, because they interact.",
        "evidence": [{"quote": short(best, 34), "reference": "Clause quoted from the document"}],
        "missingInfo": None,
        "lawIds": ["termination-practice"] if "terminat" in best.lower() else [],
    }


TOPIC_RULES = [
    (r"compete|solicit|restraint of trade", "Non-compete"),
    (r"intellectual property|copyright|work product|pre-existing|\bIP\b", "IP ownership"),
    (r"liabilit|indemn|hold harmless", "Liability"),
    (r"terminat|notice period|without notice", "Termination"),
    (r"pay|invoice|fee|withhold|deposit", "Payment"),
    (r"renew|auto-renew|term of", "Term and renewal"),
    (r"confidential|non-disclosure", "Confidentiality"),
    (r"governing law|jurisdiction|arbitrat", "Governing law"),
    (r"rent|landlord|tenant", "Rent and deposit"),
]

TOPIC_IMPACT = {
    "Payment": "Payment timing and withholding rights decide how quickly you get paid and how much can be held back.",
    "Non-compete": "A longer or wider restriction limits what you can do after the contract ends.",
    "Liability": "This changes who pays when something goes wrong, and how much.",
    "Termination": "This changes how easily either side can walk away and what happens to work already done.",
    "IP ownership": "This decides who owns the work and any material you brought to the project.",
    "Term and renewal": "This decides how long you are committed and whether the contract renews on its own.",
    "Confidentiality": "This sets how long you must keep information secret and what is excluded.",
    "Governing law": "This decides where a dispute is heard and which law applies.",
    "Rent and deposit": "This affects the money you have at stake and how it is returned.",
    "Other": "Check the revised wording against the original before you accept it.",
}


def topic_of(text: str) -> str:
    for pattern, name in TOPIC_RULES:
        if re.search(pattern, text, re.I):
            return name
    return "Other"


def mock_compare(prompt: str) -> dict:
    blocks = re.findall(r"BLOCK \d+ \((\w+)\)\nBEFORE: (.*?)\nAFTER: (.*?)(?=\n\nBLOCK |\n\nREVISED)", prompt, re.S)
    changes = []
    for kind, before, after in blocks:
        before = before.replace("\n", " ").strip()
        after = after.replace("\n", " ").strip()
        topic = topic_of(after if after and after != "(nothing)" else before)
        worse = re.search(r"unlimited|without notice|24 months|90 days|forfeit|sole discretion", before, re.I)
        better = re.search(r"only|shall not exceed|limited to|mutual|cure|good faith", after, re.I)
        if worse and better:
            favours, severity = "revised", "high"
        elif worse:
            favours, severity = "original", "high"
        elif better:
            favours, severity = "revised", "medium"
        else:
            favours, severity = "neutral", "low"
        changes.append(
            {
                "type": kind if kind in ("added", "removed", "modified") else "modified",
                "topic": topic,
                "before": short(before, 40),
                "after": short(after, 40),
                "impact": TOPIC_IMPACT.get(topic, TOPIC_IMPACT["Other"]),
                "favours": favours,
                "severity": severity,
            }
        )
    changes.sort(key=lambda c: {"high": 0, "medium": 1, "low": 2}[c["severity"]])
    high = sum(1 for c in changes if c["severity"] == "high")
    return {
        "summary": f"{len(changes)} substantive change(s) were found between the two versions, "
        f"{high} of them significant.",
        "overallImpact": "The revised draft moves in your favour on the points flagged below, "
        "but each change should be read in full before you agree to it.",
        "changes": changes,
        "newObligations": [{"party": "You", "obligation": "Comply with the newly added confidentiality clause."}]
        if re.search(r"confidential", prompt, re.I)
        else [],
    }


def mock_text(prompt: str) -> str:
    if "Rewrite this contract clause" in prompt:
        return (
            "The Client shall pay each undisputed invoice within thirty (30) days of receipt. The Client may "
            "withhold only amounts it disputes in good faith, and shall give written reasons within ten (10) days. "
            "Interest at 1% per month applies to late payment.\n\n"
            "This sets a fixed payment date and limits withholding to genuinely disputed amounts."
        )
    if "Write a polite but firm email" in prompt:
        return (
            "Subject: Proposed changes to our agreement\n\n"
            "Dear [Name],\n\n"
            "Thank you for sending the agreement. I am keen to proceed and have three suggested changes:\n\n"
            "1. Payment within 30 days of a valid invoice, with withholding limited to disputed amounts.\n"
            "2. A mutual 30-day notice period, with payment for work already delivered.\n"
            "3. A liability cap of 12 months' fees, applied to both sides.\n\n"
            "These are standard for work of this kind. Could you confirm by [date]?\n\n"
            "Best regards,\n[Your name]"
        )
    if "Rewrite the ENTIRE agreement" in prompt:
        body = prompt.split("\n\nAGREEMENT:\n", 1)[-1]
        return re.sub(r"in its sole discretion", "with written reasons", body, flags=re.I)
    if "Draft a balanced, plain-English" in prompt:
        return (
            "RESIDENTIAL RENTAL AGREEMENT\n\n"
            "This agreement is made on ________ between ________ (Landlord) and ________ (Tenant) for the "
            "premises at ________.\n\n"
            "1. Term. Eleven (11) months from ________, renewable by written agreement.\n"
            "2. Rent. INR ________ per month, payable on or before the 5th, with 5% annual escalation.\n"
            "3. Deposit. INR ________, refundable within 30 days of handover, less itemised deductions.\n"
            "4. Maintenance. Structural repairs by the Landlord; day-to-day upkeep by the Tenant.\n"
            "5. Notice. Either party may end this agreement with 30 days' written notice.\n"
            "6. Use. Residential use only; no subletting without written consent.\n"
            "7. Governing law. Laws of India; courts at ________.\n\n"
            "Signed: ________ (Landlord)    ________ (Tenant)"
        )
    return "Mock mode: no real model was called."


def mock_reply(prompt: str) -> str:
    if "legal document analysis assistant" in prompt:
        return json.dumps(mock_analyse(prompt))
    if "evidence-based legal Q&A" in prompt:
        return json.dumps(mock_ask(prompt))
    if "You compare two versions" in prompt:
        return json.dumps(mock_compare(prompt))
    if "Transcribe all the text" in prompt:
        return "[Mock transcription] This is a placeholder for OCR in demo mode. Run without --mock to read the image."
    return mock_text(prompt)


# --------------------------------------------------------------------------
# Gemini call
# --------------------------------------------------------------------------
def call_gemini(prompt: str, images: list[str]) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add it to .env, or run with --mock for an offline demo."
        )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + urllib.parse.quote(MODEL, safe="")
        + ":generateContent?key="
        + urllib.parse.quote(key, safe="")
    )
    parts: list[dict] = [{"text": prompt}]
    for img in images[:MAX_IMAGES]:
        if not isinstance(img, str) or not img:
            continue
        mime, data = "image/jpeg", img
        if "base64," in img:
            head, data = img.split("base64,", 1)
            mime = head.split("data:", 1)[-1].split(";", 1)[0] or "image/jpeg"
        parts.append({"inlineData": {"mimeType": mime, "data": data}})

    payload = json.dumps(
        {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
        }
    ).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            message = json.loads(detail)["error"]["message"]
        except Exception:
            message = detail[:300]
        raise RuntimeError(f"Gemini API error {e.code}: {message}") from e

    candidate = (data.get("candidates") or [{}])[0]
    chunks = [p.get("text", "") for p in (candidate.get("content", {}).get("parts") or [])]
    return "".join(chunks).strip() or "No response text generated."


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "DocuSenseLocal/1.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("  %s %s\n" % (self.command, self.path))

    def _json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._serve(PUBLIC / "index.html")
        rel = path.lstrip("/")
        target = (PUBLIC / rel).resolve()
        if PUBLIC.resolve() not in target.parents and target != PUBLIC.resolve():
            return self._json(403, {"error": "Forbidden"})
        if not target.is_file():
            return self._json(404, {"error": "Not found"})
        return self._serve(target)

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/api/ai":
            return self._json(404, {"error": "Not found"})

        length = int(self.headers.get("Content-Length") or 0)
        if length > 40 * 1024 * 1024:
            return self._json(413, {"error": "Request too large."})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._json(400, {"error": "Invalid JSON body."})

        prompt = body.get("prompt")
        images = body.get("images") or []
        if not prompt or not isinstance(prompt, str):
            return self._json(400, {"error": "Missing 'prompt' in request body."})
        if len(prompt) > MAX_PROMPT_CHARS:
            return self._json(400, {"error": f"Prompt exceeds {MAX_PROMPT_CHARS} characters."})
        if not isinstance(images, list) or len(images) > MAX_IMAGES:
            return self._json(400, {"error": f"Too many images. Max allowed is {MAX_IMAGES}."})

        try:
            text = mock_reply(prompt) if MOCK else call_gemini(prompt, images)
            return self._json(200, {"text": text})
        except RuntimeError as e:
            return self._json(500, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            return self._json(500, {"error": "Internal error", "details": str(e)})

    def _serve(self, target: Path) -> None:
        ext = target.suffix.lower()
        types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".ico": "image/x-icon",
            ".txt": "text/plain; charset=utf-8",
            ".pdf": "application/pdf",
        }
        data = target.read_bytes()
        if ext == ".html" and MOCK:
            data = data.replace(
                b"<body>",
                b'<body><div style="background:#e3a853;color:#1a1200;font:700 13px system-ui;'
                b'padding:8px 16px;text-align:center">DEMO MODE \xe2\x80\x94 replies are canned examples, '
                b"no AI model is being called. Run <code>python server.py</code> with a GEMINI_API_KEY "
                b"for real analysis.</div>",
                1,
            )
        self.send_response(200)
        self.send_header("Content-Type", types.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    global MOCK, MODEL
    parser = argparse.ArgumentParser(description="Run DocuSense locally.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 3000)))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--mock", action="store_true", help="offline demo mode, no API key needed")
    parser.add_argument("--no-open", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    load_dotenv()
    # .env is read after import, so re-read MODEL here; otherwise a MODEL set in
    # .env is silently ignored and the built-in default is used instead.
    MODEL = os.environ.get("MODEL") or DEFAULT_MODEL
    MOCK = args.mock or os.environ.get("DOCUSENSE_MOCK") == "1"

    url = f"http://{args.host}:{args.port}/"
    print("DocuSense local server")
    print(f"  url    {url}")
    if MOCK:
        print("  mode   MOCK (canned replies, no API key used)")
    elif os.environ.get("GEMINI_API_KEY"):
        print(f"  mode   live Gemini ({MODEL})")
    else:
        print("  mode   no key found -> analysis will fail")
        print("         set GEMINI_API_KEY in .env, or run: python server.py --mock")
    print("  stop   Ctrl+C\n")

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
