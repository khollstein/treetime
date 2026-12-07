"""Keyword helpers, FieldFlow keyword merging, day summary, daily backup."""

import os
import sqlite3
from datetime import datetime, timedelta

from database.keywords import find_best_project, keyword_in_text, number_variants
from database.models import Project
from integrations.fieldflow import _merge_keywords
from ui.timeline.timeline_model import ActivitySegment, ProjectSegment, TimelineModel


def proj(pid, keywords):
    return Project(id=pid, name=f"P{pid}", client="", color="#fff", keywords=keywords,
                   billable=True, archived=False, created_at=datetime(2026, 1, 1))


def test_number_variants():
    assert number_variants("P-2607") == ["2607"]
    assert number_variants("E-002514") == ["002514"]
    assert number_variants("DOE-2704") == ["2704"]
    assert number_variants("ARB-01") == []          # too short to be specific
    assert number_variants("2607") == []            # nothing to derive
    assert number_variants("") == []


def test_keyword_in_text():
    assert keyword_in_text("2607", "2607 arboricultural")
    assert not keyword_in_text("2607", "12607 arboricultural")
    assert keyword_in_text("qgis", "project - qgis 3.34")      # plain substring
    assert not keyword_in_text("", "anything")


def test_longest_keyword_wins_everywhere():
    a, b = proj(1, "2607"), proj(2, "2607 arboricultural impact")
    assert find_best_project([a, b], "2607 Arboricultural Impact Assessment").id == 2


def test_sync_keywords_merge_without_duplicates_and_keep_user_keywords():
    once = _merge_keywords("custom", "P-2607", "2607")
    assert once == "custom, P-2607, 2607"
    assert _merge_keywords(once, "P-2607", "2607") == once
    assert _merge_keywords("p-2607", "P-2607") == "p-2607"


T = datetime(2026, 7, 30, 9, 0)


def mm(n):
    return T + timedelta(minutes=n)


def seg(a, b, idle=False, offline=False):
    return ActivitySegment(start=mm(a), end=mm(b), process="chrome.exe", title="t",
                           idle=idle, offline=offline)


def test_day_summary_reports_unassigned_idle_separately():
    m = TimelineModel(None)
    m._activity_segments = [seg(0, 30), seg(30, 90, idle=True), seg(90, 100, offline=True),
                            seg(100, 120)]
    m._project_segments = [ProjectSegment(entry_id=1, start=mm(20), end=mm(60),
                                          project=proj(1, ""), note="")]
    s = m.day_summary()
    assert s["active_s"] == 50 * 60
    assert s["assigned_s"] == 40 * 60
    assert s["unassigned_s"] == (50 - 10) * 60        # only 20-30 of active is covered
    assert s["idle_s"] == (60 - 30) * 60              # idle 30-90, entry covers 30-60


def test_daily_backup_is_created_once_and_valid(tmp_path, monkeypatch):
    import config
    import database.connection as dbc

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(dbc, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(dbc, "DB_PATH", str(tmp_path / "data.db"))

    conn = dbc.get_connection()
    conn.execute("INSERT INTO projects (name, created_at) VALUES ('x', '2026-01-01')")
    conn.commit()
    conn2 = dbc.get_connection()
    backups = os.listdir(tmp_path / "backups")
    assert len(backups) == 1

    b = sqlite3.connect(tmp_path / "backups" / backups[0])
    tables = {r[0] for r in b.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"activities", "projects", "time_entries"} <= tables
    b.close()
    conn.close()
    conn2.close()
