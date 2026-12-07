"""Auto-assign / tidy behaviour.  Scenarios come from a real day where blocks
kept breaking: Claude/Inventree/Explorer visits, an hour of reading flagged
idle, and documents titled '2607 ...' for a project numbered P-2607."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from database.models import Project
from ui.timeline.auto_assign import plan_auto_assign, plan_tidy, MIN_ENTRY_S

T0 = datetime(2026, 7, 27, 15, 45)


def M(minutes, seconds=0):
    return T0 + timedelta(minutes=minutes, seconds=seconds)


@dataclass
class Seg:
    start: datetime
    end: datetime
    title: str
    process: str = "chrome.exe"
    idle: bool = False
    offline: bool = False


@dataclass
class Entry:
    id: int
    project_id: int
    start_time: datetime
    end_time: datetime
    note: str = ""


def proj(pid, keywords, name="P"):
    return Project(id=pid, name=name, client="", color="#fff", keywords=keywords,
                   billable=True, archived=False, created_at=datetime(2026, 1, 1))


SYD = proj(1, "e-002514", "E-002514 Sydney")
DOC = "2026-03_E-002514_TZ_Sydney_MP - Google Docs - Google Chrome"
OTHER = "Claude - Google Chrome"


def spans(plan):
    return [(p.id, s, e) for p, s, e in plan.entries]


# ── interruptions ───────────────────────────────────────────────────

def test_short_interruption_does_not_split_block():
    segs = [Seg(M(0), M(9), DOC), Seg(M(9), M(11), OTHER), Seg(M(11), M(20), DOC)]
    plan = plan_auto_assign(segs, [SYD], [])
    assert spans(plan) == [(1, M(0), M(20))]


def test_interruption_just_under_limit_is_bridged_over_limit_splits():
    for visit_s, expected_blocks in ((599, 1), (601, 2)):
        segs = [Seg(M(0), M(9), DOC),
                Seg(M(9), M(9, visit_s), OTHER),
                Seg(M(9, visit_s), M(18, visit_s), DOC)]
        plan = plan_auto_assign(segs, [SYD], [], interruption_max_s=600)
        assert len(plan.entries) == expected_blocks, visit_s


def test_offline_gap_is_never_bridged():
    segs = [Seg(M(0), M(9), DOC),
            Seg(M(9), M(12), "Computer was locked", process="(offline)", offline=True),
            Seg(M(12), M(20), DOC)]
    plan = plan_auto_assign(segs, [SYD], [])
    assert spans(plan) == [(1, M(0), M(9)), (1, M(12), M(20))]


def test_other_project_in_between_splits():
    other = proj(2, "p-9999")
    segs = [Seg(M(0), M(9), DOC), Seg(M(9), M(12), "P-9999 thing"), Seg(M(12), M(20), DOC)]
    plan = plan_auto_assign(segs, [SYD, other], [])
    assert [pid for pid, _, _ in spans(plan)] == [1, 2, 1]


# ── idle / reading time ─────────────────────────────────────────────

def test_reading_time_is_credited_up_to_cap():
    segs = [Seg(M(0), M(10), DOC),
            Seg(M(10), M(70), DOC, idle=True),   # 60 min no input, doc in front
            Seg(M(70), M(80), DOC)]
    plan = plan_auto_assign(segs, [SYD], [], idle_credit_max_s=1800)
    # first 30 min of the idle stretch counted; remaining 30 min is a gap > 10 min
    assert spans(plan) == [(1, M(0), M(40)), (1, M(70), M(80))]
    assert plan.idle_credited_s == 1800


def test_short_reading_stretch_fully_credited_and_joins_block():
    segs = [Seg(M(0), M(10), DOC), Seg(M(10), M(25), DOC, idle=True), Seg(M(25), M(30), DOC)]
    plan = plan_auto_assign(segs, [SYD], [], idle_credit_max_s=1800)
    assert spans(plan) == [(1, M(0), M(30))]


def test_idle_credit_can_be_disabled():
    segs = [Seg(M(0), M(10), DOC), Seg(M(10), M(40), DOC, idle=True)]
    plan = plan_auto_assign(segs, [SYD], [], idle_credit_max_s=0)
    assert spans(plan) == [(1, M(0), M(10))]


def test_idle_on_unmatched_window_is_not_credited_or_reported():
    segs = [Seg(M(0), M(10), DOC), Seg(M(10), M(40), "YouTube", idle=True)]
    plan = plan_auto_assign(segs, [SYD], [])
    assert spans(plan) == [(1, M(0), M(10))]
    assert plan.unmatched_s == {}


# ── matching ────────────────────────────────────────────────────────

def test_bare_number_keyword_matches_title_without_prefix():
    title = "2607 Arboricultural Impact Assessment Report - Google Docs - Google Chrome"
    assert plan_auto_assign([Seg(M(0), M(30), title)], [proj(2, "p-2607")], []).entries == []
    plan = plan_auto_assign([Seg(M(0), M(30), title)], [proj(2, "p-2607, 2607")], [])
    assert spans(plan) == [(2, M(0), M(30))]


def test_numeric_keyword_is_not_part_of_longer_number():
    p = proj(2, "2607")
    for title in ("Report 12607", "Report 26071", "Invoice 3262607"):
        assert plan_auto_assign([Seg(M(0), M(5), title)], [p], []).entries == [], title


def test_unmatched_windows_are_reported_largest_first():
    segs = [Seg(M(0), M(10), DOC),
            Seg(M(10), M(18), "Inventree - Google Chrome"),
            Seg(M(18), M(21), OTHER),
            Seg(M(21), M(30), DOC)]
    plan = plan_auto_assign(segs, [SYD], [])
    assert plan.top_unmatched() == [("Inventree - Google Chrome", 480.0), (OTHER, 180.0)]


def test_unmatched_time_already_covered_by_an_entry_is_not_reported():
    segs = [Seg(M(0), M(10), OTHER)]
    existing = [Entry(1, 1, M(0), M(10))]
    assert plan_auto_assign(segs, [SYD], existing).unmatched_s == {}


# ── no duplicates / no fragments ────────────────────────────────────

def test_rerun_only_fills_uncovered_time():
    segs = [Seg(M(0), M(27), DOC)]
    plan = plan_auto_assign(segs, [SYD], [Entry(1, 1, M(0), M(20))])
    assert spans(plan) == [(1, M(20), M(27))]


def test_fully_covered_creates_nothing():
    plan = plan_auto_assign([Seg(M(5), M(15), DOC)], [SYD], [Entry(1, 1, M(0), M(20))])
    assert plan.entries == []


def test_sub_minute_fragments_are_dropped():
    plan = plan_auto_assign([Seg(M(0), M(0, MIN_ENTRY_S - 1), DOC)], [SYD], [])
    assert plan.entries == []


# ── tidy ────────────────────────────────────────────────────────────

def test_tidy_merges_the_fragments_from_the_screenshot():
    # 1, 1, 9, 16, 2 minute entries for one project with small gaps between
    e = [Entry(1, 1, M(0), M(1)), Entry(2, 1, M(1, 20), M(2, 20)),
         Entry(3, 1, M(2, 30), M(11, 30)), Entry(4, 1, M(14), M(30)),
         Entry(5, 1, M(30), M(32))]
    plan = plan_tidy(e)
    assert plan.updates == [(1, M(0), M(32), "")]
    assert sorted(plan.delete_ids) == [2, 3, 4, 5]
    assert plan.merged_groups == 1 and plan.dropped_tiny == 0


def test_tidy_does_not_merge_across_other_project_or_long_gap_or_offline():
    e = [Entry(1, 1, M(0), M(10)), Entry(2, 2, M(10), M(20)), Entry(3, 1, M(20), M(30))]
    assert plan_tidy(e).is_empty
    e = [Entry(1, 1, M(0), M(10)), Entry(2, 1, M(40), M(50))]  # 30 min gap
    assert plan_tidy(e).is_empty
    e = [Entry(1, 1, M(0), M(10)), Entry(2, 1, M(12), M(20))]
    assert plan_tidy(e, offline_spans=[(M(10), M(12))]).is_empty


def test_tidy_drops_isolated_sub_minute_entries_only():
    e = [Entry(1, 1, M(0), M(10)), Entry(2, 2, M(10), M(10, 30)), Entry(3, 3, M(11), M(20))]
    plan = plan_tidy(e)
    assert plan.delete_ids == [2] and plan.updates == [] and plan.dropped_tiny == 1


def test_tidy_merges_overlapping_duplicates_and_joins_notes():
    e = [Entry(1, 1, M(0), M(20), "site visit"), Entry(2, 1, M(5), M(15), "site visit"),
         Entry(3, 1, M(18), M(25), "report")]
    plan = plan_tidy(e)
    assert plan.updates == [(1, M(0), M(25), "site visit; report")]
    assert sorted(plan.delete_ids) == [2, 3]
