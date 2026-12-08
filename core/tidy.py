"""Tidy existing time entries.  Qt-free and DB-free so it can be unit-tested.

Older versions split one job into many fragments (a Claude tab or a File
Explorer window ended the block, and the pieces were left behind).  Tidy
merges consecutive same-project entries separated by a short gap and removes
leftovers too short to be worth keeping.
"""

from dataclasses import dataclass, field

DEFAULT_GAP_S = 300
DEFAULT_MIN_ENTRY_S = 60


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


def _overlaps_any(start, end, spans):
    return any(s < end and e > start for s, e in spans)


def plan_tidy(entries, offline_spans=(), gap_s=DEFAULT_GAP_S,
              min_entry_s=DEFAULT_MIN_ENTRY_S) -> TidyPlan:
    """Work out which entries to merge or drop.

    entries: objects with id, project_id, start_time, end_time, note.
    offline_spans: (start, end) ranges when the computer was locked/asleep;
        a gap containing one is never bridged.
    gap_s: longest gap between same-project entries that is filled in.
    min_entry_s: isolated entries shorter than this are removed.
    """
    plan = TidyPlan()
    ordered = sorted(entries, key=lambda e: (e.start_time, e.end_time))

    groups = []
    for e in ordered:
        if groups:
            g = groups[-1]
            if g["project_id"] == e.project_id:
                gap = (e.start_time - g["end"]).total_seconds()
                if gap <= 0 or (gap <= gap_s and not _overlaps_any(
                        g["end"], e.start_time, offline_spans)):
                    g["members"].append(e)
                    g["end"] = max(g["end"], e.end_time)
                    continue
        groups.append({"project_id": e.project_id, "start": e.start_time,
                       "end": e.end_time, "members": [e]})

    for g in groups:
        members = g["members"]
        duration_s = (g["end"] - g["start"]).total_seconds()
        if len(members) == 1:
            if duration_s < min_entry_s:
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
