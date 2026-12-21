"""The look of the app: one quiet style, a masthead and reports laid out as research notes."""

import html

import streamlit as st

INK, MUTED, RULE, NAVY = "#1c2127", "#5f6670", "#e1e3df", "#1b365d"
SERIF = "Georgia, 'Times New Roman', serif"

CSS = f"""<style>
.block-container {{padding-top:2.4rem;max-width:1320px}}
[data-testid="stSidebar"] {{border-right:1px solid {RULE}}}
.masthead {{display:flex;align-items:baseline;justify-content:space-between;
  border-bottom:1.5px solid {INK};padding-bottom:8px;margin-bottom:4px}}
.masthead .brand {{font-family:{SERIF};font-size:25px;color:{INK};letter-spacing:-.01em}}
.masthead .tag {{font-size:12px;color:{MUTED};margin-left:12px}}
.mode {{font-size:11px;letter-spacing:.08em;text-transform:uppercase;border:1px solid #c9ccc6;
  border-radius:3px;padding:3px 8px;color:#3f4650;white-space:nowrap}}
.eyebrow {{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:{MUTED};margin:20px 0 4px}}
.note-title {{font-family:{SERIF};font-size:30px;line-height:1.2;color:{INK};margin:0 0 4px}}
.note-meta {{font-size:13px;color:{MUTED};margin:0 0 18px}}
.lede {{font-family:{SERIF};font-size:17px;line-height:1.7;color:{INK};margin:0 0 10px}}
.finding {{font-family:{SERIF};font-size:15.5px;line-height:1.65;color:{INK};margin:0 0 10px}}
.finding .kind {{font-family:inherit;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:{MUTED}}}
.cite {{color:{NAVY};font-size:11px;vertical-align:super;margin-left:2px}}
.section {{font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:{INK};
  border-top:1px solid {RULE};padding-top:12px;margin:18px 0 10px}}
.changed {{border-left:2px solid {NAVY};padding:2px 0 2px 12px;margin:0 0 8px;font-size:14px;line-height:1.6}}
.figures {{width:100%;border-collapse:collapse;font-size:13.5px}}
table.figures, table.figures tr, table.figures td {{border:none;background:none}}
table.figures td {{padding:6px 0;border-bottom:1px solid {RULE}}}
table.figures td:last-child {{text-align:right;font-variant-numeric:tabular-nums;color:{INK}}}
table.figures td:first-child {{color:{MUTED}}}
ul.sources {{font-size:12.5px;color:{MUTED};line-height:1.6;margin:0;padding-left:0;list-style:none}}
ul.sources li {{margin:0 0 2px;font-size:12.5px}}
.sources a {{color:{NAVY};text-decoration:none}}
[data-testid="stMetric"] {{background:white;border:1px solid {RULE};border-radius:6px;padding:12px 14px}}
[data-testid="stMetricLabel"] {{color:{MUTED}}}
.stTabs [data-baseweb="tab-list"] {{gap:22px;border-bottom:1px solid {RULE}}}
.stTabs [data-baseweb="tab"] {{font-size:13.5px}}
.footer {{border-top:1px solid {RULE};margin-top:36px;padding-top:10px;font-size:12px;color:{MUTED}}}
</style>"""


def esc(text) -> str:
    return html.escape(str(text))


def masthead(demo: bool) -> None:
    mode = "Demo data" if demo else "Live · SEC filings"
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="masthead"><div><span class="brand">FinSight Research</span>'
        '<span class="tag">Long-term equity research</span></div>'
        f'<span class="mode">{mode}</span></div>',
        unsafe_allow_html=True,
    )


def report_header(report) -> None:
    company = report.company
    parts = ["Equity research", company.industry, f"{report.created_at:%d %b %Y}"]
    kind = "Synthetic demo" if report.demo else "Live research"
    st.markdown(
        f'<div class="eyebrow">{" · ".join(esc(p) for p in parts if p)}</div>'
        f'<div class="note-title">{esc(company.name)} <span style="color:{MUTED}">'
        f"({esc(company.ticker)})</span></div>"
        f'<div class="note-meta">{kind} · {report.request.years} annual periods · '
        f"{esc(', '.join(report.request.focus))}</div>",
        unsafe_allow_html=True,
    )


def section(title: str) -> None:
    st.markdown(f'<div class="section">{esc(title)}</div>', unsafe_allow_html=True)


class Citations:
    """Numbers sources in the order findings first cite them, like a research note."""

    def __init__(self, sources):
        self.sources = {source.id: source for source in sources}
        self.order: list[str] = []

    def marks(self, ids) -> str:
        numbers = []
        for source_id in ids:
            if source_id not in self.order:
                self.order.append(source_id)
            numbers.append(str(self.order.index(source_id) + 1))
        return f'<span class="cite">[{", ".join(numbers)}]</span>' if numbers else ""

    def listing(self) -> str:
        items = []
        for n, source_id in enumerate(self.order, 1):
            source = self.sources.get(source_id)
            label = esc(source.label) if source else esc(source_id)
            url = source.url if source and source.url.startswith("http") else None
            text = f'<a href="{esc(url)}" target="_blank">{label}</a>' if url else label
            items.append(f"<li>[{n}] {text}</li>")
        return f'<ul class="sources">{"".join(items)}</ul>'


def finding_html(finding, cites: Citations) -> str:
    kind = finding.kind.replace("_", " ")
    return (
        f'<div class="finding"><span class="kind">{esc(kind)}</span><br>'
        f"{esc(finding.text)}{cites.marks(finding.source_ids)}</div>"
    )


def _pct(value) -> str:
    return "—" if value is None else f"{value:.1%}"


def key_figures(report) -> list[tuple[str, str]]:
    """Latest-year figures for the note's sidebar; every value is calculated in Python."""
    rows = []
    if report.fundamental and report.fundamental.metrics:
        latest = list(report.fundamental.metrics.values())[-1]
        estimated = report.fundamental.estimated_metrics

        def name(text, metric):
            return f"{text} (est.)" if metric in estimated else text

        rows += [
            ("Revenue growth", _pct(latest.get("revenue_growth"))),
            (name("Operating margin", "operating_margin"), _pct(latest.get("operating_margin"))),
            ("Free cash flow margin", _pct(latest.get("fcf_margin"))),
            (name("ROIC", "roic"), _pct(latest.get("roic"))),
        ]
        capital = report.fundamental.capital
        if capital:
            buybacks = next((u for u in capital.uses if u.name == "Buybacks"), None)
            rows += [
                ("Buybacks / operating cash", _pct(buybacks and buybacks.share_of_operating_cash)),
                ("Share count change", _pct(capital.share_change)),
            ]
    if report.market:
        pe = report.market.valuation_metrics.get("pe_fy")
        rows += [
            ("Price / earnings", "—" if pe is None else f"{pe:,.1f}x"),
            ("1-year return", _pct(report.market.return_metrics.get("one_year_return"))),
        ]
    return rows


def figures_table(rows) -> str:
    cells = "".join(f"<tr><td>{esc(a)}</td><td>{esc(b)}</td></tr>" for a, b in rows)
    return f'<table class="figures">{cells}</table>'


def footer() -> None:
    st.markdown(
        '<div class="footer">FinSight Research · For research and education. Figures are '
        "calculated from SEC filings and market data; AI only interprets text. No price "
        "targets, buy or sell ratings, or trade execution.</div>",
        unsafe_allow_html=True,
    )
