import json
import logging
import sys

from app.observability.telemetry import JsonFormatter


def test_log_lines_are_json_and_masked_in_every_field():
    try:
        raise ValueError("card 4111 1111 1111 1111")
    except ValueError:
        info = sys.exc_info()
    record = logging.makeLogRecord(
        {"msg": "agent.failed", "detail": "CPF 529.982.247-25", "exc_info": info}
    )
    line = JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["event"] == "agent.failed"
    assert payload["detail"] == "CPF [CPF removed]"
    assert "4111" not in line and "ValueError" in payload["exception"]
