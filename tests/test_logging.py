from __future__ import annotations

import io
import json
import logging

import pytest

from ibkr_trader.monitoring.logging_setup import (
    REDACTED,
    JsonFormatter,
    RedactionFilter,
    configure_logging,
)

SECRET = "DU1234567"  # fabricated test value


@pytest.fixture
def capture() -> io.StringIO:
    configure_logging("DEBUG", "json")
    stream = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(stream)
    return stream


def test_registered_secret_is_masked_in_message_and_args(capture: io.StringIO) -> None:
    RedactionFilter.register_secret(SECRET)
    logging.getLogger("t").info("account %s connected", SECRET)
    out = capture.getvalue()
    assert SECRET not in out
    assert REDACTED in out


def test_sensitive_extra_keys_are_masked(capture: io.StringIO) -> None:
    logging.getLogger("t").info("x", extra={"account_id": "anything", "api_key": "k",
                                            "symbol": "SPY"})
    record = json.loads(capture.getvalue())
    assert record["account_id"] == REDACTED
    assert record["api_key"] == REDACTED
    assert record["symbol"] == "SPY"


def test_secret_inside_nested_extra_is_masked(capture: io.StringIO) -> None:
    RedactionFilter.register_secret(SECRET)
    logging.getLogger("t").info("x", extra={"details": {"note": f"acct={SECRET}"},
                                            "items": [SECRET]})
    assert SECRET not in capture.getvalue()


def test_secret_in_exception_text_is_masked(capture: io.StringIO) -> None:
    RedactionFilter.register_secret(SECRET)
    try:
        raise RuntimeError(f"failure for {SECRET}")
    except RuntimeError:
        logging.getLogger("t").exception("boom")
    assert SECRET not in capture.getvalue()


def test_too_short_secret_refused() -> None:
    with pytest.raises(ValueError):
        RedactionFilter.register_secret("ab")


def test_json_formatter_output_is_valid_json(capture: io.StringIO) -> None:
    logging.getLogger("t").warning("hello")
    assert json.loads(capture.getvalue())["msg"] == "hello"
    assert isinstance(logging.getLogger().handlers[0].formatter, JsonFormatter)
