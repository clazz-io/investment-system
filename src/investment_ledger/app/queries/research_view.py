"""Read models scoped to one cutoff and one database snapshot, never across requests."""

from ...research_store import Book, unpack


class ResearchView(Book):
    """Reuse immutable records for listings of the same issuer and overlapping pools."""

    def __init__(self, book):
        super().__init__(book.conn, book.at)
        self._records = {}
        self._sets = {}
        self._versions = {}
        self.issuer_runs = {}

    def get(self, kind, oid, required=True):
        key = (kind, oid)
        if key not in self._records:
            self._records[key] = super().get(kind, oid, False)
        if required and self._records[key] is None:
            raise ValueError(f"missing {kind} at cutoff")
        return self._records[key]

    def rows(self, kind, company=None, history=False):
        key = (kind, company, history)
        if key not in self._sets:
            self._sets[key] = super().rows(*key)
        return self._sets[key]

    def exact(self, ref):
        key = tuple(sorted(ref.items()))
        if key not in self._versions:
            self._versions[key] = super().exact(ref)
        return self._versions[key]

    def add(self, *args, **kwargs):
        raise RuntimeError("cannot write through a read projection")

    def latest_runs(self, cid):
        # Pick the newest non-historical run per level BEFORE evaluating it.
        # Withdrawing that run cannot make an older result current again.
        rows = self.conn.execute(
            """WITH visible AS (
                SELECT seq, row_number() OVER (
                     PARTITION BY security_id, json_extract(body,'$.analysis_level')
                     ORDER BY recorded_at DESC, seq DESC) AS n
                FROM research_versions WHERE kind='run' AND company_id=? AND recorded_at<=?
                AND json_extract(body,'$.historical')=0)
               SELECT r.* FROM visible v JOIN research_versions r USING(seq)
               WHERE v.n=1 ORDER BY recorded_at,seq""",
            (cid, self.at),
        )
        return [unpack(row, self.store) for row in rows]


def read_view(book):
    return book if isinstance(book, ResearchView) else ResearchView(book)


def portfolio_history(book, selected, page):
    if page is not None and not 1 <= page <= 10000:
        raise ValueError("invalid history page")
    if not selected:
        return [], 0, []
    where = """FROM research_versions WHERE kind='portfolio' AND recorded_at<=?
               AND json_extract(body,'$.account_ref')=? AND json_extract(body,'$.ledger_store')=?"""
    keys = (book.at, selected["account_ref"], selected["ledger_store"])

    def chunk(limit, offset):
        rows = book.conn.execute(
            "SELECT * " + where + " ORDER BY recorded_at DESC,seq DESC LIMIT ? OFFSET ?",
            (*keys, limit, offset),
        )
        return [unpack(r, book.store) for r in rows][::-1]

    if page is None:
        rows = chunk(-1, 0)
        return rows, len(rows), rows
    total = book.conn.execute("SELECT count(*) " + where, keys).fetchone()[0]
    rows = chunk(5, (page - 1) * 5)
    # The baseline for change detection never moves with pagination.
    return rows, total, rows if page == 1 else chunk(1, 0)


def _keep(data, keys):
    return {k: data[k] for k in keys.split() if k in data}


def today_summary(view):
    """Create display-only rows. Never replace the records used for a frozen export."""
    result = _keep(
        view,
        "accounts as_of health history_page history_total monitoring_status "
        "review_counts review_queue review_status",
    )
    result["changes"] = [dict(data=_keep(r["data"], "headline reason status")) for r in view["changes"]]
    result["opportunities"] = [
        _keep(r, "name code security_id pe limitations") for r in view["opportunities"]
    ]
    result["history"] = [
        dict(
            recorded_at=r["recorded_at"],
            ref=r["ref"],
            data=dict(
                research_cutoff=r["data"]["research_cutoff"],
                limitations=r["data"]["limitations"],
                positions=[_keep(p, "symbol quantity limitations") for p in r["data"]["positions"]],
            ),
        )
        for r in view["history"]
    ]
    selected = view["portfolio"]
    result["portfolio"] = None
    if selected:
        summary = _keep(
            selected,
            "account_ref coverage snapshot_date nav risk_status limitations "
            "reconstructed ledger_cutoff execution_authorized status",
        )
        summary["positions"] = []
        for row in selected["positions"]:
            position = _keep(
                row, "symbol quantity weight security_id company_id primary_thesis_ref limitations"
            )
            position["applicable_theses"] = [
                dict(ref=v["ref"], data=_keep(v["data"], "headline status risks"))
                for v in row["applicable_theses"]
            ]
            position["valuations"] = [
                dict(
                    valuation_review_required=v["valuation_review_required"],
                    data=_keep(v["data"], "analysis_level valuation_at"),
                )
                for v in row.get("valuations", [])
            ]
            summary["positions"].append(position)
        result["portfolio"] = summary
    return result
