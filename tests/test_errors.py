from finsight.data.http import DataUnavailable
from finsight.errors import error_message


def test_nested_mcp_errors_remain_understandable():
    error = ExceptionGroup(
        "task group",
        [
            ExceptionGroup(
                "nested",
                [DataUnavailable("Set SEC_USER_AGENT to your application and contact email.")],
            )
        ],
    )
    assert error_message(error) == "Set SEC_USER_AGENT to your application and contact email."
