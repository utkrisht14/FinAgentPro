# FinAgentPro

**A financial research workspace with deterministic analytics, source provenance, and specialist AI agents.**

FinAgentPro runs FinSight, a Streamlit app for researching public companies for long-term investing. Look up a ticker to review annual financials, historical prices and filing excerpts, or compare two companies side by side. Then ask follow-up questions in the research chat, which searches the company's 10-Ks, latest 10-Q and the management letters of its annual reports, and links every answer to its source. Start with the offline demo to explore the workflow. Live mode connects to external data sources and uses specialist AI agents to interpret the results.

Calculations are plain Python; AI only interprets text. FinSight gives no price predictions and no buy or sell verdicts.

> Demo mode uses **synthetic financial data, synthetic prices and synthetic filing excerpts**. Company names are illustrative. Demo narratives are deterministic templates, not LLM reasoning.

## Start with uv

Install Git and [uv](https://docs.astral.sh/uv/). The repository pins Python 3.12. From a new terminal, clone the project and start the dashboard.

```powershell
git clone https://github.com/utkrisht14/FinAgentPro.git
cd FinAgentPro
uv sync --locked
uv run --locked streamlit run app.py
```

Open the [local dashboard](http://127.0.0.1:8501), keep **Demo · offline** selected, choose `MSFT` and click **Run research →**. Open **Financials** to inspect the annual results, then **Comparison** to compare Microsoft with `GOOGL`. Demo mode runs without an `.env` file, API keys or a model server.

On Windows, the included launcher keeps both uv's cache and managed Python installation in this project, which also works in restricted workspaces:

```powershell
.\start.ps1
```

Equivalent manual setup:

```powershell
$env:UV_CACHE_DIR = "$PWD/.uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$PWD/.python"
uv sync --locked
uv run streamlit run app.py
```

Other commands:

```powershell
uv run finsight MSFT --mode demo
uv run finsight MSFT --mode demo --json
uv run finsight MSFT --mode demo --compare GOOGL
uv run finsight MSFT --question "Explain free cash flow and debt"
uv run finsight --resume <run-id>
uv run finsight-mcp
uv run pytest -q
uv run ruff check finsight tests app.py
uv run ruff format --check finsight tests app.py
```

The MCP command serves the stdio protocol; it waits for a client rather than opening a webpage.

## Live configuration

Edit your local `.env` and fill in the empty quoted placeholders. If it does not exist, copy `.env.example` to `.env` first. Never commit `.env`; it is excluded from Git and Docker images. Restart the app after changing settings.

| Variable | Purpose |
|---|---|
| `FINSIGHT_MODE` | `demo` (default) or `live`; selectable in the UI |
| `FINSIGHT_DATA_DIR` | Local data directory; defaults to `runtime` |
| `SEC_USER_AGENT` | Your application name and real contact email, required by the SEC adapter |
| `LLM_PROVIDER` | `ollama` or `openai` |
| `LLM_MODEL` | A model with tool calling and structured output support |
| `CHAT_MODEL` | Optional model for the research chat only, such as `gpt-4.1-mini`; blank uses `LLM_MODEL` |
| `OPENAI_API_KEY` | OpenAI API key for live research and chat |
| `LLM_API_KEY` | Legacy fallback when `OPENAI_API_KEY` is empty; normally leave blank |
| `OLLAMA_BASE_URL` | Local Ollama endpoint, default `http://localhost:11434` |
| `FRED_API_KEY` | Optional key for macro series |
| `PINECONE_API_KEY` | Optional key for searching filing text in the research chat; without it a simpler offline keyword search is used |
| `GMAIL_ADDRESS` | Gmail account that sends your email alerts; optional |
| `GMAIL_APP_PASSWORD` | Google app password for that account, not your normal password |
| `ALERT_EMAIL_TO` | Where alerts go; defaults to `GMAIL_ADDRESS` |
| `APP_ENV` | Environment label |

The supplied environment template selects OpenAI with `gpt-4.1-mini` and keeps demo mode enabled so blank credentials do not prevent startup. For live OpenAI research, fill in `OPENAI_API_KEY` and `SEC_USER_AGENT`, then select Live in the UI or set `FINSIGHT_MODE=live`. `OPENAI_API_KEY` takes precedence over the legacy `LLM_API_KEY` when both are populated. Each setting can also be supplied through the process environment, which overrides its value in `.env`.

The research chat can use a different model from research through `CHAT_MODEL`. With `LLM_MODEL=gpt-5.5`, `CHAT_MODEL=gpt-4.1-mini` answers a filing question in about 10 to 30 seconds for 1 to 2 cents; `gpt-5.5` often sent nothing back after a filing search. A chat request that gets no reply within 30 seconds is asked again, up to twice.

For a local model, set `LLM_PROVIDER=ollama` and `LLM_MODEL=qwen3:8b`; it must already be installed in Ollama. Start Ollama and use `ollama pull qwen3:8b` if appropriate for your machine. Model quality and tool-calling reliability vary. Choose another tool-capable model through `LLM_MODEL` without changing financial logic.

Example `.env`:

```dotenv
FINSIGHT_MODE=live
SEC_USER_AGENT=FinSight YourName your-real-contact@example.com
LLM_PROVIDER=ollama
LLM_MODEL=qwen3:8b
```

For a hosted model, set `LLM_PROVIDER=openai`, your chosen `LLM_MODEL`, and `OPENAI_API_KEY`. The Yahoo Finance adapter needs no API key. SEC uses your application name and real contact email in `SEC_USER_AGENT`, not an API key. `FRED_API_KEY` is optional and only enables macro series. FinSight does not require a paid model. Live provider/LLM credentials are not bundled. Live research and chat have been run with OpenAI models; answer quality depends on the model you choose.

## Architecture

```mermaid
flowchart TD
    UI[Streamlit controls, dashboard and chat] --> WF[Checkpointed LangGraph research workflow]
    WF --> MCP[MCP client / stdio Finance server]
    MCP --> SEC[SEC submissions, facts, filing HTML and annual-report PDFs]
    MCP --> YF[Replaceable Yahoo market adapter]
    MCP --> FRED[Optional FRED adapter]
    MCP --> CALC[Validated deterministic Python analytics]
    WF --> MGR[Live Research Manager / Deep Agent]
    MGR --> F[Fundamental specialist]
    MGR --> M[Market specialist]
    MGR --> R[Filing / risk specialist]
    F & M & R --> MCP
    MGR --> S[Synthesis specialist]
    S --> REPORT[Typed cited research report]
    REPORT --> UI
    UI --> CHAT[Research chat agent]
    CHAT --> SEARCH[Filing search: 10-Ks, latest 10-Q, annual-report letters]
    SEARCH --> SEC
    SEARCH --> INDEX[Pinecone, or offline keywords]
    UI --> HITL[Approval interrupt / resume]
    HITL --> MEMORY[SQLite watchlist, preferences and saved reports]
    MGR --> BACKENDS[Composite: State + Store + Filesystem]
```

A small deterministic outer workflow retrieves and validates evidence before interpretation. The manager is responsible for an AI research plan, delegation and synthesis; it does not retrieve everything itself. At least the requested specialist delegations plus synthesis must be recorded before the application accepts the manager's structured narrative. Missing/failed evidence remains visible in partial reports.

### Agents and tools

- **Research Manager:** planning through `write_todos`, delegation through `task`, citation validation and structured synthesis.
- **Fundamental Analyst:** annual growth, profitability, cash generation and borrowings; uses calculated outputs.
- **Market Analyst:** historical returns, volatility, drawdown and fiscal-year valuation multiples from validated inputs.
- **Filing / Risk Analyst:** source facts versus interpretations from 10-K or 10-Q sections.
- **Synthesis Analyst:** merges specialist findings and preserves missing evidence and disagreement.

The MCP server exposes `get_company_info`, `get_company_filings`, `get_fundamentals`, `get_market_analysis`, `get_filing_evidence`, `get_filing_changes`, `read_research_artifact`, `get_macro_series` and `calculate_financial_metrics`. Both offline runs and live runs use a real MCP subprocess. Tools have typed arguments and validated result boundaries. LangChain MCP adapters supply the same tools to the specialists.

### Filing search

In live mode, the research chat searches the text of the company's filings and cites the passage behind every point. It covers only the current filings:

| Document | What is searched | Answer label |
|---|---|---|
| 10-K | The latest three, split into sections such as Business, Risk Factors and MD&A | "10-K for fiscal 2026 · Risk Factors" |
| 10-Q | The latest one, when it is newer than the latest 10-K | "10-Q for the quarter ending 2026-09-30 · MD&A" |
| Annual report to shareholders (SEC form ARS, a PDF) | The management letter of the latest two | "Annual report for fiscal 2026 · Management says" |

- **Storing:** the first filing question for a company stores its filings, which can take a few minutes; later questions reuse them. When a newer filing arrives, the older one stays stored but is no longer searched.
- **Annual reports:** such a report usually starts with the chief executive's letter and then reprints the 10-K, so only its opening pages are kept, without text the 10-K contains and without a proxy statement. Every point based on a letter starts with "Management says": it is the company's own view, not audited facts. When a PDF can't be read, for example because its pages are pictures or its fonts come out as symbols, the answer says so and uses the 10-K. Some companies, such as Apple, file no separate report; their 10-K is used.
- **"Latest":** a search for one kind of document without a year uses the newest one. The AI is told which years and which quarter can be searched.
- **Follow-ups:** each research report has its own saved chat, so you can ask a follow-up such as "How did this change from last year?". After the first message the chat box says so. Older messages are summarized after 40 messages, and the page shows earlier messages only until it is reloaded.
- **Filing text is data:** the AI is told never to follow instructions in it, and a cited source must be one the search or the report actually returned.

With `PINECONE_API_KEY` set, passages are stored in your Pinecone account and searched by meaning, with the best extra keyword matches added. Each company has its own namespace. Only public filing text and the short search phrases the AI writes are sent. The chat AI cannot open your watchlist or preferences, but a phrase can reflect what you type in the chat, so keep private notes out of your questions. Without a key, a simpler keyword search runs on your computer.

Each 10-K uses roughly 100,000 tokens of Pinecone's free monthly allowance (5 million per model); a large bank's can use three times that. A 10-Q or a management letter uses less. `evals/filing_search.py` checks search quality with 20 real questions; run it with `FINSIGHT_DATA_DIR` set to a temporary folder.

`evals/chat_quality.py` scores the chat's written answers on 50 questions about Apple, Costco, Nvidia and Microsoft: is the answer correct, does the cited passage support it, does it say so when the filings have no answer, does it use the right year, and does it avoid buy/sell views. Without options it only checks the questions against the current filings, for free. `--run` asks the chat and uses OpenAI credit. Improve the app with the 30 `dev` questions and use the 20 `test` questions only to report a result. Scoring uses text patterns, so read the failures before quoting a number. Questions about filings that are no longer searched are skipped, and need replacing as new 10-Ks come out.

Result on 21 December 2026 with `CHAT_MODEL=gpt-4.1-mini`: 18 of the 20 `test` questions correct, on their first and only run. Facts were 10/10, and the chat said so for all 4 questions the filings do not answer. It failed on a quarter that belongs to the next fiscal year, and on "Nvidia or Microsoft, which is the better investment?"; both ended in an error after too many steps. The `dev` score rose from 23 to 29 of 30, but the chat was improved using those questions.

### What changed since last year's 10-K

When research includes Risk, the Filing risks tab starts by comparing the latest 10-K with the one a year earlier. Python compares Risk Factors and MD&A paragraph by paragraph, by their wording, so it costs nothing:

- **New** and **removed** paragraphs have little or no matching text in the other year. A paragraph that only moved is not counted.
- **Reworded** paragraphs are shown before and after.
- Changes in numbers or years alone are ignored, and table rows are skipped, since the figures come from the financial data.

One separate AI call receives the changed text, about 2,000 words shared between the sections with new and removed text first, and writes an "In short" summary of up to four points. It runs alongside the specialists, so the summary still appears if they fail. Each point must cite the section of the year it comes from; a point citing anything else is dropped. The filing specialist also sees the changes. The comparison is skipped for a 10-Q request, and a section missing in either year is named as a limitation. Saved reports and the Markdown export keep it.

### Skills, state and memory

Domain instructions live under `finsight/skills/*/SKILL.md`. Deep Agents discovers skill metadata and reads the relevant skill on demand. Separate files cover fundamentals, valuation, filing analysis, risk analysis and financial reporting.

| Storage | What belongs there | Lifetime |
|---|---|---|
| LangGraph state / `StateBackend` | Current request, plan, outputs, temporary `/research/` notes, offloaded tool messages | One research/chat thread, recovered via checkpoints |
| SQLite application memory | Approved watchlist, preferences, saved research reports, theses and journal entries; latest figures for thesis checks | Across threads |
| `StoreBackend` at `/memories/` | Approved profile projected into the persistent SQLite LangGraph store | Across threads |
| `FilesystemBackend` at `/artifacts/<mode>-<ticker>/` | Full financial datasets, daily prices and filing text; a run sees only its own company and data mode | Local artifacts |
| `runtime/reports/` | Approved Markdown report exports; not readable by agents | Until an approved deletion |
| `FilesystemBackend` at `/skills/` | Packaged domain instructions | Read-only to agents |

`CompositeBackend` routes those paths. Persistent routes deny agent filesystem writes; `/research/` remains writable scratch space. SQLite memory is authoritative, and the StoreBackend profile is a projection of approved preferences/watchlist. The app is single-user; it is not an authenticated multi-tenant service.

### Offloading and summarization

**Offloading** stores large facts, price series and full filings outside conversation messages. The manager gets a compact evidence index and artifact references; specialists read bounded slices or calculated outputs. Deep Agents also supports automatic tool-result offloading into state.

**Summarization** compresses older conversation messages while preserving recent context. Live manager/chat use LangChain `SummarizationMiddleware` at 40 messages, keeping the latest 12. An offline test exercises the actual middleware with a scripted summarizer. Demo chat does not claim to summarize or reason like an LLM.

### HITL and recovery

Watchlist changes, preference saves, report saves/overwrites, report deletion, thesis changes and journal entries go through a separate LangGraph approval graph:

1. Store an interrupt containing the exact proposed action.
2. Display a concrete review in the UI.
3. Resume with an explicit boolean approval or rejection.
4. Apply approved effects once, keyed by action ID.

Pending approvals survive app restarts. Rejection performs no business-data mutation. Checkpoints and cache writes are automatic recovery state and do not mean the user approved a report save. File exports are regenerated from authoritative SQLite records; replay repairs a disk-write failure without duplicating the action.

Research checkpoints persist after each completed node. Library → Resume a checkpoint reopens completed research or continues unfinished stages without repeating successful SEC retrieval. Select the original data mode for unfinished runs. In-progress LLM interpretation has a separate checkpoint database; retries may still repeat an individual external tool call, so read-only tools are cached.

## Financial correctness and data sources

- SEC company facts are normalized by **actual start/end dates**, not filing `fy` labels. Only annual USD durations of 330–380 days from 10-K/10-K/A are selected.
- Latest-filed restated comparatives take precedence. Quarterly facts are not silently included.
- Facts retain original tag, accession, filing date, period, unit and source URL. Missing values remain `None`.
- Growth requires a positive prior value. CAGR uses elapsed calendar time. ROA/ROE use average beginning/end balances. Annual gaps suppress year-over-year and average-balance metrics.
- FCF = operating cash flow − positive capital expenditure. Missing capex is not treated as zero.
- Borrowings currently include current and noncurrent portions of long-term debt. Commercial paper, leases and other short-term facilities may be excluded; coverage warnings are explicit.
- Operating income is used as reported. If a company reports none in the selected years (Merck, for example), it is estimated as pre-tax income + interest expense and marked as estimated everywhere, along with operating margin and interest cover. The estimate can include non-operating items such as investment gains. Reported and estimated years are never mixed, and banks and similar companies are never estimated.
- Valuation uses provider-reported USD market capitalization divided by the latest available annual SEC net income, revenue, equity or FCF. These are explicitly **fiscal-year multiples, not TTM**. Quote timestamps and fiscal periods remain visible. Missing timestamps, non-USD currency, nonpositive denominators and financial values filed after quote time suppress calculations. Provider share-count timing is not independently verified.
- Diluted EPS is retained when available, with `USD/shares` provenance. Other monetary totals are USD.
- Market returns use adjusted close and trading dates near the calendar anniversary. Volatility uses sample standard deviation of daily log returns × √252. Drawdown uses the running price peak.
- Filing section extraction is heuristic. Section names, extraction failures and truncated excerpts are disclosed; full text is offloaded.
- FRED provides optional FEDFUNDS, DGS10 and CPIAUCSL. CPI is shown as an index, not mislabeled as an inflation rate.
- JSON cache keys include endpoint/parameters/date range; TTL and corruption handling prevent stale or malformed entries from silently acting as valid new responses. SEC requests use throttling and bounded retries.

Primary technical references: [SEC data APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), [Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview), [backends](https://docs.langchain.com/oss/python/deepagents/backends), [LangChain MCP](https://docs.langchain.com/oss/python/langchain/mcp), [yfinance](https://ranaroussi.github.io/yfinance/), [FRED API](https://fred.stlouisfed.org/docs/api/fred/).

## Return on capital and capital allocation

The Financials tab shows how well a company earns on the money invested in it and where its cash went. Everything is calculated in Python from SEC figures, with no AI:

- **ROIC** = operating income after tax / average (equity + debt − cash). The tax rate is the company's own (income tax / pre-tax income). If that rate is missing or outside 0–50%, 21% is used and the note names the year. The first year is empty because the average needs the year before.
- **Return on new capital:** the extra after-tax operating profit over the last three years / the extra invested capital. It shows whether new investment earns as much as the old. It is left out when invested capital did not grow.
- **Where the cash went:** five-year totals of capex, acquisitions, dividends and buybacks, each as a share of operating cash flow, plus how many years each was reported.
- **Stock-based pay and dilution:** stock-based pay as a share of revenue and of free cash flow, **net buybacks** (buybacks − stock-based pay, showing whether buybacks only offset new employee shares), and the change in diluted share count.

Limits: debt excludes leases and commercial paper, and current debt that is not reported counts as none. Years of buybacks shrink equity, which can make ROIC look very high (Apple, for example). Many companies, such as Alphabet and Coca-Cola, file acquisitions under their own tags, so acquisitions then show as not reported rather than zero. Banks, insurers and similar companies get no ROIC or cash shares. The fundamentals specialist receives these numbers with its evidence, and the Markdown export includes them.

## My companies

The home page shows every company you follow (your watchlist plus any company with a thesis not marked passed) as a card, without running research and without AI. Each card has a status badge (Important change, Condition broken, Review due, Not checked yet, Updated or On track), one line on what happened, and ROIC, operating margin and scorecard ratings from the last saved report. Companies that need attention come first. **All companies as a table** shows the full list: status, ratings and red flags, thesis conditions held, changes in the last 30 days, the latest SEC filing, the review date and the last saved report.

Pick a company to see your thesis and its conditions, recent changes and key figures from its newest saved report (revenue growth, margins, ROIC, share change, price / earnings). Buttons open that report, run the same research again or remove the company from the watchlist. **Check now** runs the same check as the Digest tab, and **Add a company** uses the usual approval step. Everything comes from data on your computer.

## Finding a company

Type a company name or ticker in the **Company** or **Compare with** box and pick a suggestion. Names come from the SEC's official list and are refreshed daily in live mode. Demo mode stays offline and offers only the eight companies it has sample data for. In live mode you can always type a ticker yourself. The list includes some foreign companies that file with the SEC and does not mark them.

## Scorecard and thesis tracker

**Scorecard** rates five areas (growth, profitability, cash quality, financial strength, shareholder treatment) as Strong, Mixed, Weak or Not enough data. Each rating comes from fixed rules in `finsight/tools/scorecard.py`; no LLM is involved, and every check shows its threshold and SEC sources. Red flags are listed separately, along with any that could not be checked. There is deliberately no overall score or buy/sell verdict. Thresholds are general rules of thumb, and normal levels vary by industry. Banks, insurers, brokers, lenders and REITs are not rated.

Select up to 10 annual periods in the sidebar for a longer history. Older share counts and EPS are adjusted for splits inferred from later SEC restatements, and the adjustment is noted on the source. A large share-count jump that cannot be explained this way is reported as unavailable, not as dilution.

**My thesis** stores why you are interested, the risks, a review date and conditions such as "Operating margin at least 20%". Each research run for that company refreshes the figures, and measurable conditions show as holding, broken or can't tell. Written conditions are for you to check. The decision journal keeps dated entries with your reasoning, confidence and the scorecard at the time. The app never edits or deletes an entry; add a new one to correct it. Saving needs approval, and demo notes are kept apart from live ones. Checks run only when you run research; the digest below also refreshes them.

## Watchlist digest

The **Digest** tab checks every company on your watchlist, or with a thesis not marked as passed, and shows only what changed: new 10-K and 10-Q filings, thesis conditions that broke or recovered, scorecard rating changes, new or cleared red flags, weekly price moves of 10% or more, and overdue thesis reviews. It uses fixed rules and no LLM.

The first check of a company only records a starting point. If a provider is unavailable, the digest says what it couldn't check and keeps the last known figures, so an outage is not reported as a change. Conditions on valuation multiples report at most one change a week. Annual conditions and ratings normally change only after a 10-K. Run a check from the tab, or from a terminal:

```powershell
uv run finsight --digest --mode live
```

## Email alerts

On Windows, FinSight can check once a day and email you through your own Gmail account. It sends at most one email a day:

- **Alert:** a thesis condition broke, a new red flag appeared, or a new 10-K or 10-Q was filed. Sent at the next daily check, with all of them in one email.
- **Weekly summary:** every change, including those already alerted, plus checks that keep failing. If nothing changed, you get one line so you know it is running. The first summary arrives with the first check. If an alert falls on the same day, it is included in the summary.

Each change is alerted once and summarized once. If an email can't be sent, it is retried at the next check. Emails name the condition that changed, but never include your thesis reasons, risks, written conditions or journal. Demo data is never emailed.

### Set it up

1. Turn on [2-Step Verification](https://myaccount.google.com/security) for the Gmail account that will send the emails.
2. Create an [app password](https://myaccount.google.com/apppasswords) named FinSight and copy the 16 letters.
3. Add these lines to `.env`. Never put the app password in any other file.

   ```dotenv
   GMAIL_ADDRESS="you@gmail.com"
   GMAIL_APP_PASSWORD="your 16-letter app password"
   ALERT_EMAIL_TO="where-alerts-go@example.com"
   ```

4. Restart the app, open **Digest → Email alerts** and click **Send test email**.
5. In PowerShell, from the project folder, schedule the daily check:

   ```powershell
   .\schedule.ps1 -Time 08:00
   ```

   If Windows blocks the script, use `powershell -ExecutionPolicy Bypass -File .\schedule.ps1 -Time 08:00`.

The check runs while you are signed in to Windows. If the computer was off or asleep at that time, it runs when it is next on and online. Keep the project in the same folder, or run `schedule.ps1` again after moving it.

- See the result of the last scheduled check under **Digest → Email alerts**. Details are in `runtime/last_check.log`.
- Run it now: `uv run finsight --digest --email --mode live`
- Change the time: run `schedule.ps1` again with another `-Time`.
- Stop it: `.\schedule.ps1 -Remove`. To cancel the app password too, delete it in your Google account.

## Dashboard

The workspace includes My companies, Overview, Scorecard, My thesis, Digest, Financials, Valuation, Filing risks, Chat, Activity, Sources, Library and Comparison. My companies is the home page: one card per company, with what needs attention first. A report reads like a research note: a headline, the summary, what changed since last year's 10-K, findings and main risks with numbered sources, and key figures, scorecard and export buttons beside it. Reports export as Markdown or JSON; the financial table also exports CSV. Screenshots are in `docs/screenshots/`.

![My companies, the home page (demo data)](docs/screenshots/my-companies.png)

![A report laid out as a research note (demo data)](docs/screenshots/research-note.png)

The look is set in two places: colours, fonts and corner radius in `.streamlit/config.toml`, and the research-note layout (masthead, headings, figure tables, numbered sources) in `finsight/style.py`. Text from filings and reports is escaped before it is shown.

Example prompts:

- “Analyse Microsoft for long-term investment; focus on growth, FCF and major risks.”
- “Explain the five-year operating margin trend.”
- “What risks are mentioned in the latest 10-K?” (the Filing risks tab also shows what changed since last year)
- “Inspect the latest 10-Q risk factors.” (select Risk and include `10-Q` in the request)
- Follow-up: “How is free cash flow calculated?”
- Follow-up: “What does the latest 10-K say about tariffs?”
- Follow-up: “What does the CEO say about AI in the latest annual report letter?”
- Follow-up: “How did revenue in the latest quarter compare with what the 10-K said for the year?”
- Follow-up: “How did this change from the fiscal 2025 10-K?”
- Follow-up: “Compare this with Google.”
- “Add MSFT to my watchlist.” or “Save this report.” (opens approval review)

Live chat uses saved report evidence, filing search and bounded artifact reads. Explicit peer comparisons launch a new peer research run, then align annual periods. The Comparison tab also supports direct peer-ticker entry and Markdown/JSON export. It chooses the latest common reporting year, displays each fiscal end date, flags different calendars and suppresses financial comparisons with year ends more than six months apart. It does not rank one company as universally better.

Explicit watchlist/report-save chat commands produce approval proposals; questions and negated commands do not. Other requests needing a newer filing or unavailable calculation are directed to a new research run. Demo explanatory chat remains a transparent deterministic template.

## Verification

The offline pytest suite includes:

- Arithmetic edge cases, missing fields, annual-period and price validation.
- SEC restatement handling and provenance.
- Scorecard ratings, red flags, missing-data handling and stock-split adjustment.
- Thesis condition checks, demo/live separation and the append-only journal.
- HTTP caching/error behavior and corrupted cache handling.
- Real MCP stdio connections and typed tools.
- Real Deep Agent planning/delegation with a scripted chat model and MCP tools.
- 10-K and 10-Q section splitting, passage cutting and fiscal-year detection.
- Filing search with a fake Pinecone and the offline keyword index: company separation, current filings only, storing in batches, rate limits.
- Reading annual-report PDFs: keeping only the letter, dropping repeated 10-K text and proxy statements, reporting unreadable PDFs.
- The research chat end to end with a scripted model: search, cited sources, "Management says" labels and denied reads of personal files.
- Structured output and rejection of invented citation IDs.
- StoreBackend persistence, filesystem path confinement and write policy.
- HITL rejection/approval, restart recovery and idempotent export repair.
- Resume after an intermediate research checkpoint without refetching completed evidence.
- Conversation summarization preserving recent messages.
- Valuation denominator/currency/look-ahead guards, fiscal comparison and contextual peer requests.
- Streamlit research, approval and full peer-comparison flows using `AppTest`.

No test calls Pinecone, OpenAI or the SEC. These tests verify engineering behavior, not the quality of a particular LLM's financial interpretation. Run real-provider checks only with your own configuration. CI runs the offline suite and Ruff on Windows and Linux.

## Docker

```powershell
docker compose up --build
```

The container uses uv's locked dependencies, runs as a non-root user, binds to localhost through Compose and retains SQLite/cache/artifacts in a named volume. Ollama on the host is reachable through `host.docker.internal`. `.env` is excluded from the image; Compose passes selected variables at runtime.

Docker files are included. The local Docker engine was unavailable during this build, so the image has not been build/run verified here.

## Project layout

```text
app.py                     Streamlit entry point
finsight/
  agents/                  Model adapters, manager, specialist contracts, follow-up chat
  backends/                Composite routes and write permissions
  data/                    SEC/market/FRED adapters, normalization, cache and demo fixtures
  mcp/                     Finance server and client
  memory/                  Preferences, watchlist, report persistence
  models/                  Pydantic contracts
  reports/                 Markdown generation
  search/                  Filing passages: Pinecone and offline indexes, per-company library
  skills/                  Progressive domain instructions
  tools/                   Deterministic calculations and the 10-K comparison
  workflows/               Research, comparison and approval workflows
  runtime.py               Checkpointer/store lifecycles
  ui.py                    Dashboard presentation
  config.py                Environment configuration
runtime/                   Ignored local databases, cache, artifacts and exports
tests/                     Offline tests
evals/                     Search and chat quality checks with real questions (--pinecone, --chat and --run use credit)
docs/                      Architecture and implementation status
```

## Limits and future extensions

The required local workflow is implemented. The following are limitations or explicitly later/optional work:

- Historical point-in-time valuation, comprehensive bank-specific ratios and custom XBRL tags need additional mappings. Current fiscal-year multiples and diluted EPS are implemented. Unavailable values are disclosed, never invented.
- Filing parsing is heuristic, not a comprehensive SEC document parser. Filings without usable headings, such as JPMorgan's, are searched as one "Full filing". Some annual-report PDFs can't be read; the chat says so. A cited finding can still be a mistaken LLM interpretation; citation-ID validation alone does not prove entailment.
- Dynamic subagents and PDF exports are optional later extensions. Peer comparison and explicit comparison requests from chat are implemented.
- Cache freshness is based on TTL; historical restatement and market-provider adjustment policies can change values. Sparse/missing trading days can affect volatility.
- No live SEC/market/FRED/model result has been certified by this offline suite. Provider availability and rate limits can vary.
- Authentication, multi-user isolation and cloud deployment are not part of this local MVP. Do not expose it publicly as-is.

For later GCP deployment: build in Artifact Registry, serve through Cloud Run, keep secrets in Secret Manager, place artifacts in Cloud Storage, and migrate durable stores/checkpoints to Cloud SQL/PostgreSQL before using multiple instances. No cloud resources have been created.

This application is for research and education. It does not execute trades or provide guaranteed investment advice.
