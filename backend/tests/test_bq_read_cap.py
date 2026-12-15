"""SCA-001 (10 Dec 2026): the read cap is a setting, and a read that gets close to it is logged."""

import logging

from app import config
from app.planning import bigquery_source as bq


def test_warns_only_past_the_share(monkeypatch, caplog):
    monkeypatch.setattr(config, "BQ_APP_MAX_BYTES", 100 * 1024**2)
    monkeypatch.setattr(config, "BQ_APP_WARN_SHARE", 0.5)
    sql = "SELECT a FROM `p.mart.v_order_lines`"
    with caplog.at_level(logging.WARNING, logger="bigquery"):
        assert bq.warn_if_near_cap(sql, 7 * 1024**2) is False  # today's size: quiet
        assert bq.warn_if_near_cap(sql, 60 * 1024**2) is True
    assert "bigquery_read_near_cap" in caplog.text and "v_order_lines" in caplog.text and "share=60%" in caplog.text
    assert bq.warn_if_near_cap(sql, None) is False


def test_the_cap_and_share_come_from_the_environment(monkeypatch):
    import importlib
    monkeypatch.setenv("BQ_APP_MAX_BYTES", str(300 * 1024**2))
    monkeypatch.setenv("BQ_APP_WARN_SHARE", "0.7")
    reloaded = importlib.reload(config)
    try:
        assert reloaded.BQ_APP_MAX_BYTES == 300 * 1024**2 and reloaded.BQ_APP_WARN_SHARE == 0.7
    finally:
        monkeypatch.delenv("BQ_APP_MAX_BYTES")
        monkeypatch.delenv("BQ_APP_WARN_SHARE")
        importlib.reload(config)
