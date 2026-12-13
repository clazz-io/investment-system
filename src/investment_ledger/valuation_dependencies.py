"""Per-output contracts and point-in-time applicability. Never recalculate saved numbers."""

from datetime import datetime, timedelta
from decimal import Decimal

from .company_registry import MODEL, listing, mappings, viewpoints
from .financial_facts import BRIDGE, check_proof
from .market_sessions import check_sessions, later_close_due
from .research_store import Book, refs

CASH = ("operating_cash", "capex")
FCFE = (*CASH, "debt_cash_proceeds", "debt_principal_cash_repaid", "adjustments")
FACTS = {
    "cash_after_capex": CASH,
    "gross_margin": ("revenue", "cost"),
    "security_pe_basic": ("ordinary_profit", "weighted_basic_shares"),
    "issuer_blended_pe": ("ordinary_profit",),
    "issuer_market_cap": (),
    "fcfe": FCFE,
    "fcfe_yield": FCFE,
    "market_ev": BRIDGE,
}
GROUP = {"issuer_blended_pe", "issuer_market_cap", "fcfe_yield", "market_ev"}


def required(name, snap):
    fields = FACTS[name]
    if name in ("fcfe", "fcfe_yield") and snap["basis"][-1] == "financing":
        return (*fields, "cash_interest_paid")
    return fields


def missing_reasons(snap, result, sid, has_quote, equal_rights):
    missing = {}
    for name, value in result["metrics"].items():
        if value is not None:
            continue
        problems = [
            f"{k}: {snap['limitations'].get(k, 'missing')}"
            for k in required(name, snap)
            if k not in snap["values"]
        ]
        if name in GROUP:
            problems.extend(result["market_gaps"].values())
        if name == "security_pe_basic" and not has_quote:
            problems.append(result["market_gaps"].get(sid, "missing close"))
        if (name in GROUP or name == "security_pe_basic") and not equal_rights:
            problems.append("unsupported rights")
        profit = snap["values"].get("ordinary_profit")
        if (
            name in ("issuer_blended_pe", "security_pe_basic")
            and profit is not None
            and Decimal(profit) <= 0
        ):
            problems.append("nonpositive ordinary_profit")
        if name == "gross_margin" and snap["values"].get("revenue") == "0":
            problems.append("zero revenue")
        missing[name] = ", ".join(dict.fromkeys(problems)) or "incomparable cash interest policy"
    return missing


def _fact_changes(book, cid, snap):
    """Compare visible field providers, including new IDs and pending restatements."""
    fields, issues = {}, {}
    for item in snap["inputs"]:
        ref = item["fact_ref"]
        keys = book.exact(ref)["data"]["values"]
        for key in keys:
            fields.setdefault(key, []).append(item)
        if item["status"] != "verified":
            continue
        try:
            check_proof(book, item["evidence"])
            for q in item.get("quarters", []):
                check_proof(book, q)
        except ValueError:
            for key in keys:
                issues.setdefault(key, set()).add("evidence_unavailable")
        if not book.current(ref) or book.decision(ref) != ("verified", item["verification_ref"]):
            for key in keys:
                issues.setdefault(key, set()).add("dependency_changed")
    for row in book.rows("facts", cid):
        source = row["data"]
        if (
            source["period_end"] < snap["period_end"]
            or source["period_type"] != snap["period_type"]
            or book.decision(row["ref"])[0] in ("revoked", "rejected")
        ):
            continue
        for key in source["values"]:
            if not any(i["fact_ref"] == row["ref"] for i in fields.get(key, ())):
                issues.setdefault(key, set()).add("new_financial_data")
    return fields, issues


def _quotes(book, market, classes, selected, valuation_at):
    from .valuation_records import conflicting_shares, latest_quote

    changes = {}
    unit_changes = {}
    pe_changes = {}
    allocations = set()
    # A peer missing FX at creation did not contribute to the frozen quote
    # snapshot. Its later count evidence can still contradict the denominator.
    own = market["quotes"].get(selected)
    if own:
        for sid in classes.keys() - {selected}:
            # Include late witnesses for the original measurement even when
            # superseded by a different close since then.
            for cutoff in {valuation_at, book.at}:
                try:
                    peer = latest_quote(book, listing(book, sid, cutoff), cutoff)
                except ValueError as exc:
                    if str(exc) == "conflicting close":
                        allocations.add("conflicting_close")
                    continue
                if conflicting_shares(own["quote"]["class_shares"], peer["data"]["class_shares"]):
                    allocations.add("share_counts_changed")
    for sid, q in market["quotes"].items():
        reasons = changes[sid] = set()
        d = q["quote"]
        try:
            check_sessions(book, d)
        except ValueError:
            reasons.add("calendar_changed")
        try:
            check_proof(book, d["proof"])
        except ValueError:
            reasons.add("market_evidence_unavailable")
        price_only = shares_only = False
        try:
            current = latest_quote(book, d, book.at)
            counts = d["class_shares"]
            observed = current["data"]["class_shares"]
            same_counts = counts.keys() == observed.keys() and not conflicting_shares(counts, observed)
            if sid == selected and not same_counts:
                allocations.add("share_counts_changed")
            if current["ref"] != q["approval"]["subject_ref"]:
                reasons.add("new_market_data")
            if book.approved(current["ref"]) != q["approval"]:
                reasons.add("dependency_changed")
                # Split a verified correction on the same close into its actual
                # inputs. Price drives margin and PE, current shares drive allocation.
                new = current["data"]
                same_basis = all(
                    new.get(k) == d.get(k)
                    for k in (
                        "proof",
                        "mapping_ref",
                        "currency",
                        "fx",
                        "action_locator",
                        "action_coverage",
                        "rights_checked",
                        "dilution",
                        "calendar_evidence",
                        "quote_at",
                        "coverage_until",
                    )
                )
                price_only = (
                    same_basis and new["price"] != d["price"]
                    and same_counts
                    and new["share_locator"] == d["share_locator"]
                )
                shares_only = (
                    same_basis and not same_counts
                    and new["price"] == d["price"]
                    and new["price_locator"] == d["price_locator"]
                )
        except ValueError as exc:
            if str(exc) == "conflicting close":
                reasons.add("conflicting_close")
                allocations.add("conflicting_close")
            else:
                reasons.add("market_evidence_unavailable")
        age = datetime.fromisoformat(book.at) - datetime.fromisoformat(d["quote_at"])
        if age > timedelta(days=MODEL["max_age_days"]) or later_close_due(book, d):
            reasons.add("market_context_stale")
        unchanged = reasons - {"new_market_data", "dependency_changed"}
        unit_changes[sid] = unchanged if price_only else reasons
        pe_changes[sid] = unchanged if shares_only else reasons
    return changes, unit_changes, pe_changes, allocations


def _rights(book, data, market):
    cid = data["company_id"]
    saved = market.get("listings")
    if saved is None:
        old = Book(book.conn, data["as_of"])
        saved = {
            m["security_id"]: m["mapping_ref"]
            for m in mappings(old, data["valuation_at"])
            if m["company_id"] == cid
        }
    live = {
        m["security_id"]: m["mapping_ref"] for m in mappings(book, book.at, True) if m["company_id"] == cid
    }
    issues = set()
    if live != saved:
        issues.add("share_classes_changed")
    for sid in live:
        try:
            if listing(book, sid, book.at)["economic_rights"] != "equal_ordinary":
                issues.add("unsupported_rights")
        except ValueError:
            issues.add("identity_unavailable")
    return saved, issues


def _theses(book, data):
    active = [
        r
        for r in viewpoints(book, data["company_id"])
        if not r["excluded"] and r["data"]["status"] != "draft"
    ]
    pinned = [data["primary_thesis_ref"], *data["related_thesis_refs"]]
    if (
        data["conflicts"]
        or len(active) != len(pinned)
        or any(r["issues"] or r["ref"] not in pinned for r in active)
    ):
        return {"thesis_review_required"}
    return set()


def metric_status(book, data, snapshots, *, review=None):
    """Expose frozen values and their sources separately from today's eligibility."""
    f, market, result = snapshots["financial"], snapshots["market"], data["result"]
    sid, cid = data["security_id"], data["company_id"]
    common = [data["identity"], data["model_ref"], data["metric_definition_ref"]]
    global_issues = set()
    if review and review["data"]["outcome"] != "reviewed":
        global_issues.add(review["data"]["outcome"])
    if data["historical"]:
        global_issues.add("historical")
    if any(not book.current(r) for r in refs(common)):
        global_issues.add("dependency_changed")
    try:
        if listing(book, sid, book.at)["company_id"] != cid:
            global_issues.add("identity_unavailable")
    except ValueError:
        global_issues.add("identity_unavailable")
    fields, changed = _fact_changes(book, cid, f)
    classes, rights = _rights(book, data, market)
    quotes, units, pe_changes, allocations = _quotes(book, market, classes, sid, data["valuation_at"])
    scenarios = result.get("cases")
    thesis = _theses(book, data) if scenarios else set()
    status = {}

    def add(name, value, keys, *, prices=(), forecast=False, missing=None):
        deps = list(common)
        problems = global_issues.copy()
        if missing:
            problems.add(missing)
        for key in keys:
            deps.extend(fields.get(key, ()))
            problems.update(changed.get(key, ()))
        if prices:
            problems.update(rights)
            deps.extend(classes.values())
        if forecast and prices:
            problems.update(allocations)
            deps.extend(q["approval"] for q in market["quotes"].values())
        affected = units if name.endswith((".fair_price", ".sensitivity")) else quotes
        if name == "security_pe_basic":
            affected = pe_changes
        for security in prices:
            problems.update(affected.get(security, ()))
            deps.append(market["quotes"].get(security))
        if forecast:
            problems.update(thesis)
            deps.extend([data["primary_thesis_ref"], *data["related_thesis_refs"]])
            assumption = data.get("snapshots", {}).get("assumptions")
            if assumption and not book.current(assumption):
                problems.add("dependency_changed")
            deps.append(assumption)
        dependencies = {(r["object_type"], r["object_id"], r["version"]): r for r in refs(deps)}
        status[name] = dict(
            value=value,
            usable=value is not None and not problems,
            fields=list(keys),
            limitations=sorted(problems),
            dependencies=[dependencies[k] for k in sorted(dependencies)],
        )

    for key, value in result["metrics"].items():
        prices = list(classes) if key in GROUP else [sid] if key == "security_pe_basic" else []
        add(
            key,
            value,
            required(key, f),
            prices=prices,
            forecast=key == "market_ev",
            missing=result["missing"].get(key),
        )
    for name in ("security_pe_diluted", "ev_ebitda", "fcff_yield"):
        add(name, None, (), missing="unsupported_model")
    for case, values in (scenarios or {}).items():
        for key in (
            "operating_ev",
            "ordinary_equity",
            "fair_price",
            "margin",
            "upside",
            "terminal_share",
            "sensitivity",
        ):
            keys = CASH if key in ("operating_ev", "terminal_share") else (*CASH, *BRIDGE)
            prices = [] if key in ("operating_ev", "ordinary_equity", "terminal_share") else [sid]
            add(
                f"cases.{case}.{key}",
                values[key],
                keys,
                prices=prices,
                forecast=True,
                missing=values["limitation"] if values[key] is None else result.get("blocked"),
            )
    return status
