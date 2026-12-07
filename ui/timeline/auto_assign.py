"""Auto-assign and tidy logic for the timeline.  Qt-free and DB-free so it can
be unit-tested; the widget just feeds it data and applies the result.

Design rules (all tunable through settings):

* Idle time on a window that matches a project is *reading/thinking time*
  and is credited to that project, up to ``idle_credit_max_s`` per idle
  stretch.  Beyond that we assume the user left the desk.
* A run of unmatched windows (Claude, File Explorer, another tab...) shorter
  than ``interruption_max_s`` does not end a block when the same project is
  on both sides.  Locked/asleep time (offline) always ends a block.
* Fragments under ``MIN_ENTRY_S`` are never created.
* Re-running never overlaps existing entries.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from database.keywords import find_best_project

DEFAULT_IDLE_CREDIT_MAX_S = 1800     # 30 min of reading per idle stretch
DEFAULT_INTERRUPTION_MAX_S = 600     # 10 min away from the project's windows
MIN_ENTRY_S = 60


# ── helpers ─────────────────────────────────────────────────────────

def _subtract(start, end, entries):
    """Pieces of [start, end) not covered by any entry (objects with
    .start_time / .end_time)."""
    pieces = [(start, end)]
    for entry in entries:
        remaining = []
        for s, e in pieces:
            if entry.end_time <= s or entry.start_time >= e:
                remaining.append((s, e))
                continue
            if s < entry.start_time:
                remaining.append((s, entry.start_time))
            if entry.end_time < e:
                remaining.append((entry.end_time, e))
        pieces = remaining
    return pieces


def _overlaps_any(start, end, spans):
    return any(s < end and e > start for s, e in spans)


def _label(seg) -> str:
    text = (seg.title or "").strip() or seg.process.replace(".exe", "")
    return text if len(text) <= 70 else text[:67] + "..."


# ── auto-assign ─────────────────────────────────────────────────────

@dataclass
class AutoAssignPlan:
    entries: list = field(default_factory=list)       # (project, start, end)
    unmatched_s: dict = field(default_factory=dict)   # window label -> seconds
    idle_credited_s: float = 0.0                      # reading time included

    def top_unmatched(self, n=5):
        return sorted(self.unmatched_s.items(), key=lambda kv: -kv[1])[:n]


def plan_auto_assign(segments, projects, existing_entries,
                     idle_credit_max_s=DEFAULT_IDLE_CREDIT_MAX_S,
                     interruption_max_s=DEFAULT_INTERRUPTION_MAX_S) -> AutoAssignPlan:
    """Work out which time entries auto-assign should create.

    segments: objects with start, end, process, title, idle, offline.
    projects: Project objects (keyword_list()).
    existing_entries: objects with start_time, end_time.
    """
    plan = AutoAssignPlan()
    existing = list(existing_entries)

    matched = []        # (start, end, project) chronological
    offline_spans = []  # (start, end)

    for seg in sorted(segments, key=lambda s: s.start):
        if seg.end <= seg.start:
            continue
        if seg.offline:
            offline_spans.append((seg.start, seg.end))
            continue

        project = find_best_project(projects, f"{seg.process} {seg.title}")

        if seg.idle:
            # Reading / thinking: credit it if the window in front is a
            # project window, but only up to the cap.
            if project and idle_credit_max_s > 0:
                end = min(seg.end, seg.start + timedelta(seconds=idle_credit_max_s))
                matched.append((seg.start, end, project))
                plan.idle_credited_s += (end - seg.start).total_seconds()
            continue

        if project:
            matched.append((seg.start, seg.end, project))
        else:
            # Report only time that isn't already covered by an entry
            for s, e in _subtract(seg.start, seg.end, existing):
                plan.unmatched_s[_label(seg)] = (
                    plan.unmatched_s.get(_label(seg), 0.0) + (e - s).total_seconds()
                )

    # Merge same-project intervals across short interruptions
    blocks = []  # [start, end, project]
    for start, end, project in matched:
        if blocks and blocks[-1][2].id == project.id:
            gap_start = blocks[-1][1]
            gap_s = (start - gap_start).total_seconds()
            if gap_s <= 0 or (gap_s <= interruption_max_s
                              and not _overlaps_any(gap_start, start, offline_spans)):
                blocks[-1][1] = max(blocks[-1][1], end)
                continue
        blocks.append([start, end, project])

    for start, end, project in blocks:
        for s, e in _subtract(start, end, existing):
            if (e - s).total_seconds() >= MIN_ENTRY_S:
                plan.entries.append((project, s, e))
    return plan


# ── tidy existing entries ───────────────────────────────────────────

@dataclass
class TidyPlan:
    # (keep_id, new_start, new_end, new_note)
    updates: list = field(default_factory=list)
    delete_ids: list = field(default_factory=list)
    merged_groups: int = 0
    dropped_tiny: int = 0

    @property
    def is_empty(self):
        return not self.updates and not self.delete_ids


def plan_tidy(entries, offline_spans=(),
              interruption_max_s=DEFAULT_INTERRUPTION_MAX_S) -> TidyPlan:
    """Merge consecutive same-project entries separated by short gaps and
    drop leftover fragments under a minute (e.g. from older versions).

    entries: objects with id, project_id, start_time, end_time, note.
    """
    plan = TidyPlan()
    ordered = sorted(entries, key=lambda e: (e.start_time, e.end_time))

    groups = []
    for e in ordered:
        if groups:
            g = groups[-1]
            if g["project_id"] == e.project_id:
                gap_s = (e.start_time - g["end"]).total_seconds()
                if gap_s <= 0 or (gap_s <= interruption_max_s
                                  and not _overlaps_any(g["end"], e.start_time,
                                                        offline_spans)):
                    g["members"].append(e)
                    g["end"] = max(g["end"], e.end_time)
                    continue
        groups.append({"project_id": e.project_id, "start": e.start_time,
                       "end": e.end_time, "members": [e]})

    for g in groups:
        members = g["members"]
        duration_s = (g["end"] - g["start"]).total_seconds()
        if len(members) == 1:
            if duration_s < MIN_ENTRY_S:
                plan.delete_ids.append(members[0].id)
                plan.dropped_tiny += 1
            continue

        keep = members[0]
        notes = []
        for m in members:
            n = (m.note or "").strip()
            if n and n not in notes:
                notes.append(n)
        plan.updates.append((keep.id, g["start"], g["end"], "; ".join(notes)))
        plan.delete_ids.extend(m.id for m in members[1:])
        plan.merged_groups += 1
    return plan
