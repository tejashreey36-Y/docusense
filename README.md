# DocuSense

**Read a contract before you sign it.** Upload a PDF, Word file, photo or pasted text and get a plain-English
report: risk-rated clauses with the exact words highlighted, a before-you-sign checklist, evidence-based answers
to your questions, a version comparison, and references to Indian law.

> Not legal advice. DocuSense is an orientation tool. Have a qualified lawyer review anything important.

![DocuSense interface showing a risk report for a freelance services agreement](docs/screenshot-overview.png)

*Screenshots use the sample contract in demo mode, so the wording is canned but the interface is the real one.*

---

## What it does

| | |
|---|---|
| **Risk-rated clauses** | Every flagged clause quotes the document word for word. A "Show in document" button jumps to that line, and a clause-by-clause view highlights high / medium / low risks in the original text. |
| **Before you sign** | Pulls out automatic renewals, hidden obligations, penalties and exit restrictions, then gives a pre-signing checklist tailored to the document type. |
| **Risk score and fairness meter** | A 0–100 score built from clause severity and missing protections, plus a meter showing which side the terms favour. |
| **Ask the document** | Answers only from the text, with the quote, the clause it sits in and the PDF page. If the document does not cover something, it says so instead of guessing. |
| **Compare versions** | Paste or upload two drafts; it diffs them, explains what each change means for you and flags who it favours. |
| **Negotiation help** | Drafts a polite negotiation email, safer wording for a single clause, or a full redline of the agreement. |
| **Indian-law grounding** | 32 built-in references (Indian Contract Act, Transfer of Property Act, MSMED, DPDP, RBI directions, key Supreme Court positions) with links to the official sources. |
| **Made for Indian users** | Eight languages, state-level context for rent, stamp duty and registration, and rupee-aware extraction of amounts and dates. |
| **Works with real files** | PDF, DOCX and TXT, including scanned PDFs and phone photos read by the model's vision. |
| **Nothing stored on the server** | History is optional and kept only in your browser. Exports: Markdown, Word, and an `.ics` calendar of deadlines. |

![Clause-by-clause review with quoted text and negotiation guidance](docs/screenshot-clauses.png)

![Version comparison between an original and a revised draft](docs/screenshot-compare.png)

---

## Quick start

You need **Python 3.9+**. No Node, no build step, no npm install.

### 1. Run it offline in 30 seconds (no API key)

```bash
cd docusense
python server.py --mock
```

Open <http://127.0.0.1:3000>. Every reply is a canned example, clearly labelled with a banner, so you can click
through the whole product without spending a token. Useful for demos and for checking the UI.

On Windows you can double-click **`run-mock.bat`** for this demo mode, or **`run.bat`** for real analysis.

### 2. Run it for real

```bash
cp .env.example .env      # on Windows PowerShell: Copy-Item .env.example .env
python server.py
```

`.env`:

```ini
GEMINI_API_KEY=your_key_here
MODEL=gemini-3.5-flash-lite      # optional
RATE_LIMIT_PER_HOUR=30          # optional
```

Get a free key at <https://aistudio.google.com/apikey>. The key stays on your machine: the browser only ever
talks to `http://127.0.0.1:3000/api/ai`.

Prefer npm? `npm run dev` and `npm run dev:mock` just call the same Python script.

### 3. Deploy to Vercel

1. Push this repo to GitHub.
2. On [vercel.com](https://vercel.com) → **Add New → Project** → import the repo.
3. **Settings → Environment Variables** → add `GEMINI_API_KEY`.
4. Deploy. `public/index.html` is served as the site and `api/ai.js` runs as a serverless function.

Vercel needs no configuration beyond that; `vercel.json` only raises the function timeout to 60 seconds.

### 4. Single-file mode (no server at all)

`public/index.html` is a complete app. Open it straight from disk (double-click), click **Gemini API key**, paste
a key, and analyse. The key is stored in `localStorage` and calls go from the browser directly to Google.

This mode exists for a laptop demo. Do **not** use it for a public site: anyone visiting would be using a key they
can read. Use the server or Vercel for anything shared.

---

## Demo files

`demo/` contains contracts written for testing and for the walkthrough. All parties, amounts and addresses are
fictional.

| File | What it exercises |
|---|---|
| `01-freelance-services-agreement.txt` | The main demo: 5 high risks (withholding, non-compete, one-sided termination, unlimited liability, forfeiture). |
| `02-residential-rental-agreement.txt` | Lease checklist, 10-month deposit, 15% escalation, structural repairs on the tenant. |
| `03-nda-one-sided.txt` | One-way NDA, perpetual duty, no public-domain exception, fixed penalty. |
| `04-employment-offer-letter.txt` | Service bond, 12-month probation, 24-month non-compete, IP overreach. |
| `05-saas-terms-of-service.txt` | Consumer terms: unilateral change, auto-renewal, arbitration appointed by the company. |
| `06-version-a-original.txt` + `07-version-b-revised.txt` | The pair for **Compare versions**: payment, renewal, termination, IP, non-compete and liability all change. |
| `08-freelance-services-agreement.pdf` | Two-page PDF, tests the PDF reader and page markers. |
| `09-residential-rental-agreement.docx` | Word file, tests the DOCX reader. |

Regenerate the PDF and DOCX from the text versions at any time:

```bash
python demo/make_binary_demos.py
```

**Suggested demo flow:** open `01`, click *Analyse document*, read the score, click *Show in document* on the first
risk, ask "Can I terminate early?", then go to *Compare versions* and load `06` and `07`.

---

## How it works

```
public/index.html      single-page frontend: UI, document parsing, retrieval, diffing, rendering
api/ai.js              Vercel function: holds the API key, validates input, rate limits, calls Gemini
server.py              same job locally, in Python, plus --mock mode
demo/                  sample contracts and the binary demo generator
```

1. **Parse.** TXT is read directly, DOCX with mammoth, PDF with pdf.js (page markers are kept so answers can cite
   a page). A PDF with almost no text is treated as scanned: pages are rendered to images and read by the model.
2. **Retrieve.** The frontend picks the right review checklist for the document type, then scores a small local
   knowledge base against the text to select the legal references that actually apply. Only those references are
   sent to the model, and only their ids can be cited.
3. **Analyse.** One request returns strict JSON: summary, parties, key terms, obligations, governing law,
   before-you-sign groups, risks with severity and negotiation advice, and what the document is missing.
4. **Verify.** Every quoted clause is checked against the document text in the browser. Quotes that do not match
   exactly are marked "not matched word-for-word", so a hallucinated clause is visible rather than hidden.

The same verification runs on answers and on the compare view, which is why the UI can honestly say an answer is
not supported by the text.

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | – | Required for real analysis. |
| `MODEL` | `gemini-3.5-flash-lite` | Any Gemini model that supports `generateContent`. |
| `RATE_LIMIT_PER_HOUR` | `30` | Per-IP limit in the serverless function (best effort, per instance). |
| `PORT` | `3000` | Local server only. |

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `GEMINI_API_KEY is not set` | Add it to `.env` next to `server.py`, or export it. Or use `--mock`. |
| "That API key was rejected" | The key is wrong or has no access to the model. Check `aistudio.google.com/apikey`. |
| "The PDF reader did not load" | pdf.js and mammoth load from a CDN, so the first load needs internet. Paste the text as a fallback. |
| Analysis fails with a 429 | You hit the per-IP rate limit. Raise `RATE_LIMIT_PER_HOUR` or wait an hour. |
| Scanned PDF returns little text | It is being read with vision, which needs a key and works up to 8 pages. |
| Port already in use | `python server.py --port 8080`. |

---

## Limits

- The knowledge base is a set of plain-English summaries written for this project. It is a starting point, not a
  statute book, and it has not been reviewed by a lawyer.
- Models misread documents. The quote check catches invented wording, not a wrong reading of real wording.
- The in-memory rate limiter resets when a serverless instance restarts. Put a real limiter or Vercel Firewall in
  front of any public deployment.
- Translations are produced by the model and may contain errors. Legal terms often do not translate cleanly.

## Privacy

Documents are sent to Google Gemini for analysis, through the local server or the Vercel function. The app stores
nothing on the server. Analysis history is kept in your browser only, is off-switchable, and expires after 7, 30 or
90 days. Use the *History & privacy* tab to delete it at any time. Do not analyse documents you are not allowed to
share.
