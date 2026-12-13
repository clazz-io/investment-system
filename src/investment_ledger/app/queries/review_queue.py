"""Recorded-state counts by review item, not by issuer, evidence or decision version."""

from datetime import date, datetime

from ...company_registry import mappings
from ...research_cycle import reviews
from ..calendar import now_shanghai


# Keep the underlying decisions intact. Only needs_followup leaves a decided
# item open. An exclusion closes the item without affirming a thesis.
_STATUS = {
    "pending": "pending",
    "needs_followup": "needs_followup",
    "acknowledged": "completed",
    "confirmed_support": "completed",
    "confirmed_challenge": "completed",
    "insufficient_evidence": "completed",
    "correction": "completed",
    "dismissed": "closed",
    "irrelevant": "closed",
}


def manual_reviews(book):
    """The existing manual list, including only the latest visible decision."""
    items = book.rows("item")
    if not items:
        return []
    security = {}
    for mapping in mappings(book, book.at):
        security.setdefault(mapping["company_id"], mapping["security_id"])
    decisions = {r["ref"]["object_id"]: r for r in book.rows("feedback")}
    return [
        dict(
            row,
            decision=decisions.get(row["ref"]["object_id"]),
            security_id=security.get(row["data"]["company_id"]),
        )
        for row in items
    ]


def _project(row, outcome, day, review_due=None):
    status = _STATUS[outcome]
    is_open = status in ("pending", "needs_followup")
    due_status = None
    if is_open and review_due:
        deadline = date.fromisoformat(review_due)
        if deadline <= day:
            due_status = "due" if deadline == day else "overdue"
    return dict(row, status=status, open=is_open, review_due=review_due, due_status=due_status)


def _counts(rows):
    counts = dict(total=0, open=0, pending=0, needs_followup=0, completed=0, closed=0, due=0, overdue=0)
    for row in rows:
        counts["total"] += 1
        counts[row["status"]] += 1
        counts["open"] += row["open"]
        if row["due_status"]:
            counts[row["due_status"]] += 1
    return counts


def review_queue(book, queue="all", status="all", *, summary_only=False):
    """Return two distinct card lists and counts over exactly the filtered cards."""
    if queue not in ("all", "manual", "event") or status not in (
        "all",
        "open",
        "pending",
        "needs_followup",
        "completed",
        "closed",
        "due",
        "overdue",
    ):
        raise ValueError("invalid review filter")

    def matches(row):
        return status in ("all", row["status"], row["due_status"]) or (status == "open" and row["open"])

    day = now_shanghai(datetime.fromisoformat(book.at)).date()
    manual, events, pending = [], [], []
    if queue != "event":
        for item in manual_reviews(book):
            decision = item["decision"]
            outcome = decision["data"]["outcome"] if decision else "pending"
            # A decision may explicitly rebase the item. A later thesis edit
            # alone must never move the deadline of the referenced version.
            base = (decision or item)["data"]["base"]
            due = book.exact(base)["data"].get("review_due")
            row = _project(item, outcome, day, due)
            if matches(row):
                manual.append(row)
                if row["open"]:
                    pending.append(item)
    if queue != "manual":
        for item in reviews(book.conn, book.at):
            row = _project(item, item["outcome"], day)
            if matches(row):
                events.append(row)

    # A manual item can cite a legacy event. Each has its own decision and
    # remains one card in its own queue, even when the original is shared.
    counts = dict(manual=_counts(manual), event=_counts(events))
    counts["all"] = {k: v + counts["event"][k] for k, v in counts["manual"].items()}
    if summary_only:
        # Existing CLI and cockpit clients expect the original manual rows in pending.
        return dict(pending=pending, review_counts=counts, review_queue=queue, review_status=status)

    events.sort(key=lambda r: (not r["open"], not r["evidence"].get("hypothesis_hits")))
    return dict(as_of=book.at, queue=queue, status=status, counts=counts, manual=manual, events=events)
