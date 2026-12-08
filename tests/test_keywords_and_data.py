"""FieldFlow keyword merging, day summary, daily backup."""

import os
import sqlite3
from datetime import datetime, timedelta

from database.models import Project
from integrations.fieldflow import _merge_keywords
from ui.timeline.timeline_model import ActivitySegment, ProjectSegment, TimelineModel


def proj(pid, keywords):
    return Project(id=pid, name=f"P{pid}", client="", color="#fff", keywords=keywords,
                   billable=True, archived=False, created_at=datetime(2026, 1, 1))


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
