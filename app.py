"""Streamlit entry point; business logic lives in finsight modules."""

from finsight.logging_config import configure_logging
from finsight.ui import main

configure_logging()
main()
