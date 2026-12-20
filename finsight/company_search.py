import streamlit as st

from finsight.data.directory import company_labels, label_for, ticker_from


def ranked(labels: list[str]) -> list[str]:
    """Pad labels with spaces so the search box lists the best match first.

    Streamlit scores equally good matches by length, shortest first. Without this,
    typing KO suggests Koss before Coca-Cola. Shorter tickers get shorter labels, so an
    exact ticker wins; after that, larger companies (earlier in the list) come first.
    """
    return [
        text.ljust(50 + 10 * min(len(ticker_from(text)), 5) + 10 * i // len(labels))
        for i, text in enumerate(labels)
    ]


@st.cache_data(ttl=600, show_spinner="Loading company names…")
def _labels(data_dir: str, mode: str, _settings):
    # Kept for ten minutes, so an unreachable SEC does not slow down every click.
    labels, complete = company_labels(_settings)
    return ranked(labels), complete


def company_search(settings, title: str, default: str, key: str) -> str:
    """Search box that suggests companies while typing; returns the ticker."""
    labels, complete = _labels(str(settings.data_dir), settings.mode, settings)
    start = label_for(default, labels)
    options = labels if start in labels else [start, *labels]
    choice = st.selectbox(
        title,
        options,
        index=options.index(start),
        key=key,
        accept_new_options=True,
        help="Type a company name or a ticker, then pick a suggestion.",
    )
    if settings.mode == "demo":
        st.caption("Demo has sample data for these companies only. Use live mode for all others.")
    elif not complete:
        st.caption("Company names could not be loaded. You can still type any ticker.")
    return ticker_from(choice)
