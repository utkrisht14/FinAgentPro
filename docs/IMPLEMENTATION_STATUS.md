# Implementation status

This table tracks the local research workflow and its verification.

| Capability | State | Evidence |
|---|---|---|
| uv environment and reproducible lock | Implemented | pyproject.toml, uv.lock, start.ps1 |
| Configuration / models / logging | Implemented | finsight/config.py, models/, logging_config.py |
| SEC, market and optional FRED adapters | Implemented, mocked/offline verification | data/ |
| Filing sections and search passages | Implemented, unit tested | data/filing_text.py |
| 10-K search in chat (Pinecone or offline keywords) | Implemented, tested offline | search/, agents/chat.py, evals/ |
| Latest 10-Q in chat search, labelled with its quarter | Implemented, tested offline | search/library.py, search/index.py |
| Management letters from annual reports (ARS PDFs) in chat search | Implemented, tested offline and on 7 real reports | data/annual_report.py, search/library.py |
| Deterministic financial analytics | Implemented, unit tested | tools/calculations.py |
| One Finance MCP server | Implemented, real stdio integration tested | mcp/ |
| Main Deep Agent and static specialists | Implemented, scripted model integration tested | agents/ |
| Skills and structured outputs | Implemented | skills/, specialist response schemas |
| State / Store / Filesystem / Composite backends | Implemented | backends/, memory projection tests |
| Offloading | Implemented | artifact tools and compact manager context |
| Summarization | Implemented in live conversations, scripted middleware test | agents/chat.py |
| SQLite checkpoint recovery | Implemented and tested | runtime.py, test_checkpointing.py |
| HITL pause, approve, reject, resume | Implemented and tested | workflows/approvals.py |
| Watchlist, preferences, saved research | Implemented | memory/manager.py |
| Business quality scorecard, up to 10 years | Implemented, unit tested | tools/scorecard.py, scorecard_ui.py |
| Thesis tracker and decision journal | Implemented and tested | tools/thesis.py, models/thesis.py, thesis_ui.py |
| Watchlist digest | Implemented and tested; run manually or daily | tools/digest.py, workflows/digest.py, digest_ui.py |
| Email alerts and daily schedule (Windows) | Implemented; tested without sending real email | workflows/alerts.py, mailer.py, schedule.ps1 |
| Streamlit dashboard and follow-up chat | Implemented; UI flow tested | ui.py, style.py, .streamlit/config.toml, test_ui.py; reports shown as research notes |
| Markdown, JSON, CSV export | Implemented | reports/, ui.py |
| Docker | Supplied, local daemon unavailable for verification | Dockerfile, compose.yaml |
| Hosted GitHub repository | Source and setup instructions | [FinAgentPro on GitHub](https://github.com/utkrisht14/FinAgentPro) |
| Live model research quality evaluation | Requires user's model/provider configuration | No bundled credentials |
| Fiscal-year valuation / peer comparison | Implemented and tested | Guarded deterministic ratios, fiscal-calendar alignment, UI/CLI/chat workflows |
| Diluted EPS | Implemented with per-share units | SEC normalization |
| What changed since last year's 10-K | Implemented and tested | Python paragraph comparison of Risk Factors and MD&A, cited AI summary |
| My companies page | Implemented and tested | Home page with a card per followed company: status badge, ratings, conditions, changes and key figures, no AI |
| ROIC and capital allocation | Implemented and tested | Python only: ROIC, return on new capital, uses of cash, stock-based pay, net buybacks, share change |
| Historical point-in-time valuation | Optional extension | Requires additional reliable inputs |
| GCP | Deferred per spec | No cloud deployment |

No paid service, external account, brokerage integration or cloud resource was created.
