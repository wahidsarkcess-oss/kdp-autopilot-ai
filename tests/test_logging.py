import logging

from kdp_autopilot.logging_setup import REDACTED, configure_logging, get_logger, redact


def test_redact_masks_secret_shapes():
    assert "abc123secret" not in redact("api_key=abc123secret")
    assert "hunter2" not in redact('password: "hunter2"')
    assert "sk-ABCDEFGH12345678" not in redact("using sk-ABCDEFGH12345678 now")
    assert "eyJhbGciOiJIUzI1" not in redact("Authorization Bearer eyJhbGciOiJIUzI1")
    assert redact("nothing secret here") == "nothing secret here"
    assert REDACTED in redact("token=xyz12345")


def test_log_file_is_written_and_redacted(tmp_path):
    logger = configure_logging("INFO", tmp_path / "logs")
    get_logger("test").info("connecting with api_key=%s", "supersecretvalue")
    for handler in logger.handlers:
        handler.flush()
    content = (tmp_path / "logs" / "kdp_autopilot.log").read_text(encoding="utf-8")
    assert "connecting with api_key=" in content
    assert "supersecretvalue" not in content


def test_configure_logging_is_idempotent(tmp_path):
    configure_logging("INFO", tmp_path / "logs")
    logger = configure_logging("DEBUG", tmp_path / "logs")
    assert len(logger.handlers) == 2
    assert logger.level == logging.DEBUG
