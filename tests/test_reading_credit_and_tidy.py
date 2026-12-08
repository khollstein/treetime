"""Reading-time credit, unmatched-window report, bare-number keywords and Tidy.

Scenarios come from a real day where blocks kept breaking: an hour reading a
report (flagged idle), Claude/Inventree/Explorer visits, and documents titled
'2607 ...' for a project numbered P-2607.
"""

import unittest
from dataclasses import dataclass
from datetime import datetime

from tests._helpers import FakeProject, at, seg
from core.blocks import BlockOptions, build_blocks, summarize_unmatched
from core.matching import ProjectMatcher, number_variants
from core.tidy import plan_tidy

SYD = FakeProject(1, "E-002514 — Sydney", project_number="E-002514")
DOC = "2026-03_E-002514_TZ_Sydney_MP - Google Docs - Google Chrome"
OTHER = "Claude - Google Chrome"
MATCHER = ProjectMatcher([SYD])
READING = BlockOptions(gap_s=300, short_switch_s=60, min_block_s=60, idle_credit_s=1800)


def spans(result):
    return [(b.project.id, b.start, b.end) for b in result.blocks]


class ReadingTimeTest(unittest.TestCase):

    def test_reading_time_is_credited_up_to_the_cap(self):
        # 10 min typing, 60 min reading (idle), 10 min typing
        segs = [seg(0, 10, DOC), seg(10, 60, DOC, idle=True), seg(70, 10, DOC)]
        result = build_blocks(segs, MATCHER, READING)
        # first 30 min of the idle stretch counted; the remaining 30 min is a
        # gap far longer than gap_s, so it ends the block
        self.assertEqual(spans(result), [(1, at(0), at(40)), (1, at(70), at(80))])
        self.assertEqual(result.idle_credited_s, 1800)

    def test_short_reading_stretch_joins_the_block(self):
        segs = [seg(0, 10, DOC), seg(10, 15, DOC, idle=True), seg(25, 5, DOC)]
        result = build_blocks(segs, MATCHER, READING)
        self.assertEqual(spans(result), [(1, at(0), at(30))])
        self.assertEqual(result.idle_credited_s, 900)

    def test_credit_is_off_by_default(self):
        """Library default keeps idle a plain gap, so existing behaviour holds."""
        segs = [seg(0, 10, DOC), seg(10, 30, DOC, idle=True)]
        result = build_blocks(segs, MATCHER, BlockOptions())
        self.assertEqual(spans(result), [(1, at(0), at(10))])
        self.assertEqual(result.idle_credited_s, 0)

    def test_idle_on_an_unmatched_window_is_not_credited(self):
        segs = [seg(0, 10, DOC), seg(10, 30, "YouTube", idle=True)]
        result = build_blocks(segs, MATCHER, READING)
        self.assertEqual(spans(result), [(1, at(0), at(10))])
        self.assertEqual(result.idle_credited_s, 0)

    def test_locked_or_asleep_time_is_never_credited_or_bridged(self):
        segs = [seg(0, 9, DOC),
                seg(9, 3, "Computer was locked", "(offline)", offline=True),
                seg(12, 8, DOC)]
        result = build_blocks(segs, MATCHER, READING)
        self.assertEqual(spans(result), [(1, at(0), at(9)), (1, at(12), at(20))])

    def test_setting_feeds_block_options(self):
        class Conn:  # get_setting() only needs execute().fetchone()
            pass

        from unittest import mock
        with mock.patch("database.queries.get_setting",
                        side_effect=lambda c, k, d="": {"idle_credit_max_s": "900"}.get(k, d)):
            self.assertEqual(BlockOptions.from_settings(Conn()).idle_credit_s, 900)
        with mock.patch("database.queries.get_setting",
                        side_effect=lambda c, k, d="": d):
            self.assertEqual(BlockOptions.from_settings(Conn()).idle_credit_s, 1800)


class BareNumberKeywordTest(unittest.TestCase):
    TITLE = "2607 Arboricultural Impact Assessment Report - Google Docs - Google Chrome"

    def test_number_variants(self):
        self.assertEqual(number_variants("P-2607"), ["2607"])
        self.assertEqual(number_variants("E-002514"), ["002514"])
        self.assertEqual(number_variants("DOE-2704"), ["2704"])
        self.assertEqual(number_variants("ARB-01"), [])   # too short to be specific
        self.assertEqual(number_variants("2607"), [])     # nothing to derive
        self.assertEqual(number_variants(""), [])

    def test_prefixed_number_alone_misses_an_unprefixed_title(self):
        p = FakeProject(2, "P-2607", project_number="P-2607")
        self.assertIsNone(ProjectMatcher([p]).match("chrome.exe", self.TITLE))

    def test_seeded_bare_number_matches_and_respects_boundaries(self):
        p = FakeProject(2, "P-2607", keywords="2607", project_number="P-2607")
        m = ProjectMatcher([p])
        self.assertIs(m.match("chrome.exe", self.TITLE), p)
        for title in ("Report 12607", "Report 26071"):
            self.assertIsNone(m.match("chrome.exe", title), title)


class UnmatchedReportTest(unittest.TestCase):

    def test_reported_by_window_with_totals(self):
        segs = [seg(0, 10, DOC), seg(10, 8, "Inventree - Google Chrome"),
                seg(18, 3, OTHER), seg(21, 9, DOC),
                seg(30, 5, "Claude", idle=True)]     # idle is not "unmatched"
        totals = summarize_unmatched(segs, MATCHER)
        self.assertEqual(totals, {"Inventree - Google Chrome": 480.0, OTHER: 180.0})

    def test_time_already_covered_by_an_entry_is_ignored(self):
        segs = [seg(0, 10, OTHER)]
        self.assertEqual(summarize_unmatched(segs, MATCHER, [(at(0), at(10))]), {})
        self.assertEqual(summarize_unmatched(segs, MATCHER, [(at(0), at(4))]),
                         {OTHER: 360.0})

    def test_no_title_falls_back_to_process_name(self):
        totals = summarize_unmatched([seg(0, 5, "", "explorer.exe")], MATCHER)
        self.assertEqual(totals, {"explorer": 300.0})


@dataclass
class Entry:
    id: int
    project_id: int
    start_time: datetime
    end_time: datetime
    note: str = ""


class TidyTest(unittest.TestCase):

    def test_merges_the_fragments_left_by_older_versions(self):
        # 1, 1, 9, 16, 2 minute entries for one project with small gaps
        e = [Entry(1, 1, at(0), at(1)), Entry(2, 1, at(1.33), at(2.33)),
             Entry(3, 1, at(2.5), at(11.5)), Entry(4, 1, at(14), at(30)),
             Entry(5, 1, at(30), at(32))]
        plan = plan_tidy(e)
        self.assertEqual(plan.updates, [(1, at(0), at(32), "")])
        self.assertEqual(sorted(plan.delete_ids), [2, 3, 4, 5])
        self.assertEqual((plan.merged_groups, plan.dropped_tiny), (1, 0))

    def test_never_merges_across_another_project_a_long_gap_or_offline(self):
        e = [Entry(1, 1, at(0), at(10)), Entry(2, 2, at(10), at(20)), Entry(3, 1, at(20), at(30))]
        self.assertTrue(plan_tidy(e).is_empty)
        e = [Entry(1, 1, at(0), at(10)), Entry(2, 1, at(40), at(50))]   # 30 min gap
        self.assertTrue(plan_tidy(e).is_empty)
        e = [Entry(1, 1, at(0), at(10)), Entry(2, 1, at(12), at(20))]
        self.assertTrue(plan_tidy(e, offline_spans=[(at(10), at(12))]).is_empty)

    def test_gap_limit_is_a_parameter(self):
        e = [Entry(1, 1, at(0), at(10)), Entry(2, 1, at(14), at(20))]   # 4 min gap
        self.assertEqual(plan_tidy(e, gap_s=300).merged_groups, 1)
        self.assertTrue(plan_tidy(e, gap_s=120).is_empty)

    def test_drops_isolated_sub_minute_entries_only(self):
        e = [Entry(1, 1, at(0), at(10)), Entry(2, 2, at(10), at(10.5)), Entry(3, 3, at(11), at(20))]
        plan = plan_tidy(e)
        self.assertEqual((plan.delete_ids, plan.updates, plan.dropped_tiny), ([2], [], 1))

    def test_merges_overlapping_duplicates_and_joins_notes(self):
        e = [Entry(1, 1, at(0), at(20), "site visit"), Entry(2, 1, at(5), at(15), "site visit"),
             Entry(3, 1, at(18), at(25), "report")]
        plan = plan_tidy(e)
        self.assertEqual(plan.updates, [(1, at(0), at(25), "site visit; report")])
        self.assertEqual(sorted(plan.delete_ids), [2, 3])


if __name__ == "__main__":
    unittest.main()
