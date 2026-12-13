"""Resolve only explicitly requested listings from a pinned read-only research book."""

from .app.queries.cockpit import company
from .app.queries.research_view import read_view
from .company_registry import mappings
from .research_store import Book, digest


class BrokerResearch:
    def __init__(self, conn, at):
        self.book = read_view(Book(conn, at))
        seq = conn.execute(
            "SELECT coalesce(max(seq),0) FROM research_versions WHERE recorded_at<=?", (self.book.at,)
        ).fetchone()[0]
        self.version = digest([self.book.store, str(seq)])
        self.listings = {}
        for mapping in mappings(self.book, at):
            key = mapping["exchange"], mapping["code"]
            if key in self.listings:
                raise ValueError("ambiguous research mapping")
            self.listings[key] = mapping
        self.issuers = {}
        self.companies = {}

    def enrich(self, item, model_gap):
        mapping = self.listings.get((item["exchange"], item["symbol"]))
        if mapping is None:
            return
        sid = mapping["security_id"]
        cid = mapping["company_id"]
        if (item["shareClass"], item["currency"]) != (mapping["share_class"], mapping["quote_ccy"]):
            raise ValueError("listing terms conflict with research identity")
        if (
            self.issuers.setdefault(item["issuerId"], cid) != cid
            or self.companies.setdefault(cid, item["issuerId"]) != item["issuerId"]
        ):
            raise ValueError("conflicting issuer mapping")
        profile = company(self.book, sid)
        if profile["identity_status"] != "verified":
            item["review"] = "研究身份依据已失效，请复核"
            return
        judgments, reasons = [], set()
        for row in profile["theses"]:
            data = row["data"]
            if row["excluded"] or data["status"] == "draft":
                continue
            reasons.update(row["issues"])
            if not data.get("proofs"):
                reasons.add("missing-evidence")
            for proof in data.get("proofs", []):
                ref = proof["subject_ref"]
                source = self.book.exact(ref)["data"]
                judgments.append(
                    dict(
                        headline=data["headline"][:512],
                        status=data["status"],
                        version=str(row["ref"]["version"]),
                        source=f"{source['source'][:160]} · {source['locator'][:160]}",
                        evidenceId=ref["object_id"],
                        evidenceVersion=str(ref["version"]),
                    )
                )
        if not judgments:
            reasons.add("missing-thesis")
        if any(
            x["data"]["review_due"] < self.book.at[:10]
            for x in profile["theses"]
            if not x["excluded"] and x["data"].get("review_due")
        ):
            reasons.add("overdue")
        if not model_gap:
            value = profile["review"]["valuation"]
            if not value or not value["usable"] or value["approval"] != "reviewed":
                reasons.add("valuation-review")
                item["valuation"] = "缺有效核准估值"
            else:
                item["valuation"] = (
                    value["level"]
                    + " · "
                    + value["valuation_at"]
                    + " · "
                    + value["currency"]
                    + " "
                    + " ".join(f"{k} {v}" for k, v in value["prices"].items())
                ).strip()
                item["valuationRef"] = value["run_ref"]["object_id"]
        item.update(
            researchSecurityId=sid,
            researchCompanyId=cid,
            judgments=judgments,
            researchAt=self.book.at,
            review="需复核 · " + "、".join(sorted(reasons)) if reasons else "研究依据未触发复核条件",
        )
