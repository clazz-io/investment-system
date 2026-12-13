"""Account-scoped research coverage and changes since the last frozen review."""

from collections import defaultdict

from ...financial_facts import financial_snapshot
from ...opportunities import CASES

_LEVELS = ("l1", "l2")
_SCENARIOS = tuple(f"cases.{case}.{metric}" for case in CASES for metric in ("fair_price", "margin"))
_COMPANY_FLAGS = ("pending_verification", "assumption_changed", "material_counterexample")


def _financial_status(book, cid):
    """Use the latest period of each series, including pending restatements."""
    periods = {}
    for row in book.rows("facts", cid):
        data = row["data"]
        kind = data["period_type"]
        periods[kind] = max(periods.get(kind, ""), data["period_end"])
    verified = pending = False
    for kind, period in periods.items():
        try:
            snapshot = financial_snapshot(book, cid, period, kind)
        except ValueError as exc:
            if str(exc) != "incomparable reporting bases":
                raise
            pending = True
            continue
        verified |= bool(snapshot["values"])
        pending |= bool(snapshot["limitations"]) or not snapshot["values"]
    return verified, pending


def _levels(position):
    """Use only saved output states, even when reading an old freeze."""
    levels = dict(l1="missing", l2="missing", reasons=[])
    for run in position.get("valuations", ()):
        data = run["data"]
        if data.get("historical"):
            continue
        level = data["analysis_level"].lower()
        states = run.get("metric_status")
        if not states:  # An older freeze may not have per-output applicability.
            levels[level] = "unknown"
            continue
        if level == "l1":
            usable = any(states.get(key, {}).get("usable") for key in data["result"]["metrics"])
        else:
            usable = all(states.get(key, {}).get("usable") for key in _SCENARIOS)
            if not usable:
                levels["range_usable"] = all(
                    states.get(f"cases.{case}.fair_price", {}).get("usable") for case in CASES
                )
                levels["reasons"] = sorted(
                    {reason for key in _SCENARIOS for reason in states.get(key, {}).get("limitations", ())}
                )
        levels[level] = "usable" if usable else "review"
    return levels


def _theses(book, cid, current, previous):
    """Company-level reasons. Never count A/H copies or superseded judgments twice."""
    before = {v["ref"]["object_id"]: v for v in previous["applicable_theses"]} if previous else {}
    feedback = {
        (r["data"]["base"]["object_id"], r["data"]["result_version"]): r["data"]["note"]
        for r in book.rows("feedback", cid)
        if "result_version" in r["data"]
    }
    issues, changes = [], []
    for row in current["applicable_theses"]:
        ref, data = row["ref"], row["data"]
        old = before.get(ref["object_id"])
        if previous and (not old or old["ref"] != ref):
            changes.append(
                dict(
                    kind="thesis",
                    headline=data["headline"],
                    reason=data["reason"],
                    before=old["data"]["status"] if old else None,
                    after=data["status"],
                    previous_version=old["ref"]["version"] if old else None,
                    version=ref["version"],
                )
            )
        if row["excluded"]:
            continue
        if row["issues"] or data["status"] in ("draft", "active_unverified"):
            issues.append(
                dict(
                    headline=data["headline"],
                    reason=data["reason"],
                    status=data["status"],
                    version=ref["version"],
                    issues=row["issues"],
                    note=feedback.get((ref["object_id"], ref["version"])),
                )
            )
    return issues, changes


def _l2(position):
    return next(
        (
            r
            for r in position.get("valuations", ())
            if r["data"]["analysis_level"] == "L2" and not r["data"]["historical"]
        ),
        None,
    )


def _thesis_mismatch(position, run):
    """Keep a pending L2 mismatch visible even after another review is frozen."""
    data = run["data"]
    active = [
        v["ref"]
        for v in position["applicable_theses"]
        if not v["excluded"] and v["data"]["status"] != "draft"
    ]
    pinned = [data["primary_thesis_ref"], *data["related_thesis_refs"]]
    return len(active) != len(pinned) or any(ref not in active for ref in pinned)


def _security_actions(rows, previous, levels, actions, changes):
    transitions = defaultdict(list)
    for position in rows:
        symbol = position["symbol"]
        old = previous.get(position["security_id"])
        current = levels[symbol]
        run = _l2(position)
        prior = _l2(old) if old else None
        revised = (
            run
            and prior
            and run.get("assumptions")
            and prior.get("assumptions")
            and run["assumptions"]["cases"] != prior["assumptions"]["cases"]
        )
        if revised:
            transitions["assumptions", None, None].append(symbol)
        if revised or (run and _thesis_mismatch(position, run)):
            actions.setdefault("assumptions", []).append(symbol)
        frozen = _levels(old) if old else None
        for level in _LEVELS:
            if current[level] == "missing":
                actions.setdefault("missing_" + level, []).append(symbol)
            elif current[level] == "review":
                action = "revalue" if level == "l2" else "refresh_l1"
                if level == "l2":
                    reasons = set(current["reasons"])
                    if reasons & {"share_counts_changed", "share_classes_changed", "conflicting_close"}:
                        actions.setdefault("check_classes", []).append(symbol)
                    if current["range_usable"]:
                        action = "refresh_margin"
                    elif reasons and reasons <= {
                        "market_context_stale",
                        "calendar_changed",
                        "new_market_data",
                    }:
                        action = "refresh_market"
                actions.setdefault(action, []).append(symbol)
            if (
                frozen
                and frozen[level] != current[level]
                and "unknown" not in (frozen[level], current[level])
            ):
                transitions[level, frozen[level], current[level]].append(symbol)
    for (kind, before, after), affected in transitions.items():
        changes.append(dict(kind=kind, before=before, after=after, symbols=affected))


def _priority(book, cid, rows, previous, levels):
    first = rows[0]
    symbols = [p["symbol"] for p in rows]
    prior = next(iter(previous.values()), None)
    financial, pending = _financial_status(book, cid)
    for symbol in symbols:
        levels[symbol]["financial_verified"] = financial
    issues, changes = _theses(book, cid, first, prior)
    manual_reasons = list(dict.fromkeys(book.exact(ref)["data"]["reason"] for ref in first["open_reviews"]))
    actions = {}
    if any("material_counterexample" in v["issues"] for v in issues):
        actions["counterexample"] = symbols
    if first["open_reviews"]:
        actions["manual"] = symbols
    if any(
        v["status"] in ("active_unverified", "draft") or "evidence_unverified" in v["issues"]
        for v in issues
    ):
        actions["verify"] = symbols
    if any("overdue" in v["issues"] for v in issues):
        actions["overdue"] = symbols
    if pending:
        actions["verify_financial"] = symbols
    elif not financial:
        actions["missing_financial"] = symbols
    if not any(not v["excluded"] for v in first["applicable_theses"]):
        actions["missing_thesis"] = symbols
    if prior and first["open_reviews"] != prior.get("open_reviews", []):
        changes.append(
            dict(kind="manual", before=len(prior.get("open_reviews", [])), after=len(first["open_reviews"]))
        )
    _security_actions(rows, previous, levels, actions, changes)
    return dict(
        company_id=cid,
        name=first["identity"]["company"]["name"],
        securities=[dict(symbol=p["symbol"], security_id=p["security_id"]) for p in rows],
        issues=issues,
        manual_reasons=manual_reasons,
        actions=actions,
        changes=changes,
        pending_verification=any(key in actions for key in ("manual", "verify", "verify_financial")),
        material_counterexample="counterexample" in actions,
        assumption_changed="assumptions" in actions or any(c["kind"] == "thesis" for c in changes),
    )


def holding_health(book, selected, history) -> dict:
    """Count securities and distinct issuers independently of review queue filters."""
    rows = selected["positions"] if selected else []
    if rows:
        state = "partial" if selected["limitations"] else "known"
    elif (
        selected
        and selected["coverage"]["known_positions"] == 0
        and selected["snapshot_ref"]
        and not selected["limitations"]
    ):
        state = "empty"
    else:
        state = "unknown"

    baseline = None
    previous = defaultdict(dict)
    for record in reversed(history):
        data = record["data"]
        if (
            selected
            and record["recorded_at"] <= book.at
            and data["account_ref"] == selected["account_ref"]
            and data["ledger_store"] == selected["ledger_store"]
        ):
            baseline = dict(recorded_at=record["recorded_at"], research_cutoff=data["research_cutoff"])
            for p in data["positions"]:
                if p.get("company_id") and p.get("security_id"):
                    previous[p["company_id"]][p["security_id"]] = p
            break

    groups = defaultdict(list)
    levels = {}
    unidentified = []
    for row in rows:
        if row.get("company_id") and row.get("security_id"):
            groups[row["company_id"]].append(row)
            levels[row["symbol"]] = _levels(row)
        else:
            unidentified.append(row["symbol"])
    companies = [_priority(book, cid, group, previous[cid], levels) for cid, group in groups.items()]
    priorities = [c for c in companies if c["actions"] or c["changes"]]
    priorities.sort(
        key=lambda c: (
            not c["material_counterexample"],
            "revalue" not in c["actions"],
            not c["pending_verification"],
            not c["changes"],
            c["name"],
        )
    )
    coverage = dict(
        known_positions=len(rows),
        identity_verified=len(levels),
        financial_verified=sum(x["financial_verified"] for x in levels.values()),
        l1_usable=sum(x["l1"] == "usable" for x in levels.values()),
        l2_usable=sum(x["l2"] == "usable" for x in levels.values()),
        revaluation_required=sum(x["l2"] == "review" and not x["range_usable"] for x in levels.values()),
        margin_refresh=sum(x["l2"] == "review" and x["range_usable"] for x in levels.values()),
    )
    counts = dict(total=len(companies))
    for flag in _COMPANY_FLAGS:
        counts[flag] = sum(c[flag] for c in companies)
    if state == "unknown":
        coverage = dict.fromkeys(coverage)
        counts = dict.fromkeys(counts)
    return dict(
        state=state,
        coverage=coverage,
        company_counts=counts,
        levels=levels,
        unidentified=unidentified,
        priorities=priorities,
        baseline=baseline,
    )
