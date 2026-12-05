from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterable

from .ids import stable_id
from .locks import exclusive_lock


PARSER_VERSION = "2"
_LOCK_TIMEOUT_SECONDS = 10.0
_STAGE_RANK = {"watch": 1, "candidate": 2, "buy_zone": 3, "holding": 4}
_SECTION_STAGES = {
    "股票池漏斗": "watch",
    "候选池审查表": "candidate",
    "买入区": "buy_zone",
}
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^\d+\s*[.、．]\s*")
_SYMBOL_RE = re.compile(r"`(?P<symbol>\d{6}|\d{4,5}\.HK)`")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*:?-{3,}:?\s*$")


@dataclass(frozen=True)
class UniverseMember:
    symbol: str
    name: str
    stage: str
    source: str
    eligible: bool
    classification_status: str
    exclusion_reason: str | None


@dataclass(frozen=True)
class UniverseFreezeResult:
    snapshot_id: str
    week_start: str
    members: tuple[UniverseMember, ...]
    verification_status: str
    duplicate: bool


@dataclass(frozen=True)
class ComparisonConfig:
    version: int
    watchlist_max_age_days: int
    reconciliation_tolerance_cny: Decimal
    commission_rate: Decimal
    minimum_commission: Decimal
    stamp_duty_rate: Decimal
    slippage_bps: Decimal
    financing_daily_rate: Decimal | None
    main_board_limit_pct: Decimal
    growth_board_limit_pct: Decimal
    beijing_limit_pct: Decimal
    attribution_tolerance_cny: Decimal
    evidence_completeness_min: Decimal

    def payload(self) -> dict[str, int | str | None]:
        return {
            "version": self.version,
            "watchlist_max_age_days": self.watchlist_max_age_days,
            "reconciliation_tolerance_cny": str(self.reconciliation_tolerance_cny),
            "commission_rate": str(self.commission_rate),
            "minimum_commission": str(self.minimum_commission),
            "stamp_duty_rate": str(self.stamp_duty_rate),
            "slippage_bps": str(self.slippage_bps),
            "financing_daily_rate": (
                None if self.financing_daily_rate is None else str(self.financing_daily_rate)
            ),
            "main_board_limit_pct": str(self.main_board_limit_pct),
            "growth_board_limit_pct": str(self.growth_board_limit_pct),
            "beijing_limit_pct": str(self.beijing_limit_pct),
            "attribution_tolerance_cny": str(self.attribution_tolerance_cny),
            "evidence_completeness_min": str(self.evidence_completeness_min),
        }

    @property
    def content_sha256(self) -> str:
        return _sha256_json(self.payload())

    @property
    def config_id(self) -> str:
        return f"comparison-v{self.version}-{self.content_sha256[:12]}"


def _sha256_json(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _decimal(value: object, key: str, *, positive: bool) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"comparison config {key} must be decimal") from None
    if not result.is_finite() or (result <= 0 if positive else result < 0):
        qualifier = "positive" if positive else "nonnegative"
        raise ValueError(f"comparison config {key} must be {qualifier}")
    return result


def load_comparison_config(path: Path | str) -> ComparisonConfig:
    expected = {
        "version", "watchlist_max_age_days", "reconciliation_tolerance_cny",
        "commission_rate", "minimum_commission", "stamp_duty_rate", "slippage_bps",
        "financing_daily_rate", "main_board_limit_pct", "growth_board_limit_pct",
        "beijing_limit_pct", "attribution_tolerance_cny", "evidence_completeness_min",
    }
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("invalid comparison config") from None
    if not isinstance(payload, dict):
        raise ValueError("comparison config must be an object")
    unknown = sorted(set(payload) - expected)
    missing = sorted(expected - set(payload))
    if unknown:
        raise ValueError(f"unknown comparison config keys: {', '.join(unknown)}")
    if missing:
        raise ValueError(f"missing comparison config keys: {', '.join(missing)}")
    if isinstance(payload["version"], bool) or payload["version"] != 1:
        raise ValueError("unsupported comparison config version")
    age = payload["watchlist_max_age_days"]
    if isinstance(age, bool) or not isinstance(age, int) or age < 0:
        raise ValueError("comparison config watchlist_max_age_days must be nonnegative integer")
    financing = payload["financing_daily_rate"]
    return ComparisonConfig(
        version=1,
        watchlist_max_age_days=age,
        reconciliation_tolerance_cny=_decimal(payload["reconciliation_tolerance_cny"], "reconciliation_tolerance_cny", positive=True),
        commission_rate=_decimal(payload["commission_rate"], "commission_rate", positive=False),
        minimum_commission=_decimal(payload["minimum_commission"], "minimum_commission", positive=False),
        stamp_duty_rate=_decimal(payload["stamp_duty_rate"], "stamp_duty_rate", positive=False),
        slippage_bps=_decimal(payload["slippage_bps"], "slippage_bps", positive=False),
        financing_daily_rate=(
            None if financing is None else _decimal(financing, "financing_daily_rate", positive=False)
        ),
        main_board_limit_pct=_decimal(payload["main_board_limit_pct"], "main_board_limit_pct", positive=True),
        growth_board_limit_pct=_decimal(payload["growth_board_limit_pct"], "growth_board_limit_pct", positive=True),
        beijing_limit_pct=_decimal(payload["beijing_limit_pct"], "beijing_limit_pct", positive=True),
        attribution_tolerance_cny=_decimal(payload["attribution_tolerance_cny"], "attribution_tolerance_cny", positive=True),
        evidence_completeness_min=_decimal(payload["evidence_completeness_min"], "evidence_completeness_min", positive=True),
    )


def _normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    return "".join(character for character in normalized if character.isalnum())


def _clean_label(cell: str, symbol: str) -> str:
    without_symbol = cell.replace(f"`{symbol}`", "")
    without_markup = re.sub(r"[*_~]", "", without_symbol)
    return " ".join(without_markup.strip().split()) or symbol


def _table_rows(markdown: str) -> Iterable[tuple[str, str]]:
    current_stage: str | None = None
    for line in markdown.splitlines():
        heading = _HEADING_RE.match(line)
        if heading is not None:
            title = _NUMBERED_HEADING_RE.sub("", heading.group(1).strip())
            current_stage = _SECTION_STAGES.get(title)
            continue
        if current_stage is None or not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or all(_TABLE_SEPARATOR_RE.match(cell) for cell in cells):
            continue
        for cell_index, cell in enumerate(cells):
            for match in _SYMBOL_RE.finditer(cell):
                symbol = match.group("symbol")
                label = _clean_label(cell, symbol)
                if label == symbol:
                    for preceding in reversed(cells[:cell_index]):
                        candidate = _clean_label(preceding, symbol)
                        if candidate and candidate not in {"观察", "候选", "买入区"}:
                            label = candidate
                            break
                yield symbol, label, current_stage


def _parse_frontmatter_date(markdown: str) -> date:
    if not markdown.startswith("---"):
        raise ValueError("watchlist missing frontmatter")
    end = markdown.find("\n---", 3)
    if end < 0:
        raise ValueError("watchlist missing frontmatter terminator")
    frontmatter = markdown[3:end].splitlines()
    for line in frontmatter:
        key, separator, value = line.partition(":")
        if key.strip() == "updated" and separator:
            try:
                return date.fromisoformat(value.strip())
            except ValueError:
                raise ValueError("watchlist updated must be ISO date") from None
    raise ValueError("watchlist frontmatter missing updated")


def _watchlist_members(markdown: str) -> dict[str, tuple[str, str]]:
    parsed = list(_table_rows(markdown))
    name_symbols: dict[str, set[str]] = {}
    for symbol, label, _stage in parsed:
        normalized = _normalize_name(label)
        if normalized and normalized != _normalize_name(symbol):
            name_symbols.setdefault(normalized, set()).add(symbol)
    ambiguous = sorted(name for name, symbols in name_symbols.items() if len(symbols) > 1)
    if ambiguous:
        raise ValueError(f"ambiguous name-to-symbol mapping: {ambiguous[0]}")
    members: dict[str, tuple[str, str]] = {}
    for symbol, label, stage in parsed:
        current = members.get(symbol)
        if current is None or _STAGE_RANK[stage] > _STAGE_RANK[current[1]]:
            members[symbol] = (label, stage)
        elif _STAGE_RANK[stage] == _STAGE_RANK[current[1]]:
            members[symbol] = (min(current[0], label), stage)
    return members


def _exchange(symbol: str) -> str:
    if symbol.endswith(".HK"):
        return "HKEX"
    if symbol.startswith(("5", "6", "9")):
        return "SSE"
    if symbol.startswith(("0", "1", "2", "3")):
        return "SZSE"
    if symbol.startswith(("4", "8")):
        return "BSE"
    return "UNKNOWN"


def _supported_exchange(symbol: str) -> bool:
    return symbol.isdigit() and len(symbol) == 6 and _exchange(symbol) != "UNKNOWN"


def _valid_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be ISO date") from None


def _valid_cutoff(value: str) -> date:
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        raise ValueError("cutoff_ts must be ISO timestamp") from None


def _holdings_rows(
    conn: sqlite3.Connection, account_id: str, holdings_as_of: str
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT symbol, name, source_batch_id, quantity, available_quantity, average_cost, "
        "market_price, market_value, financed_quantity, financed_debt, verification_status "
        "FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ? ORDER BY symbol",
        (account_id, holdings_as_of),
    ).fetchall()


def _snapshot_header(
    conn: sqlite3.Connection, account_id: str, holdings_as_of: str
) -> sqlite3.Row:
    snapshot = conn.execute(
        "SELECT * FROM account_snapshots WHERE account_id = ? AND as_of_date = ?",
        (account_id, holdings_as_of),
    ).fetchone()
    if snapshot is None:
        raise ValueError("missing account snapshot")
    return snapshot


def _classification_status(conn: sqlite3.Connection, symbol: str, as_of_date: str) -> str:
    row = conn.execute(
        "SELECT verification_status FROM instrument_classifications "
        "WHERE symbol = ? AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) "
        "ORDER BY valid_from DESC, classification_id DESC LIMIT 1",
        (symbol, as_of_date, as_of_date),
    ).fetchone()
    return "unverified" if row is None else row["verification_status"]


def _database_lock_path(conn: sqlite3.Connection) -> Path:
    rows = conn.execute("PRAGMA database_list").fetchall()
    main = next((row for row in rows if row[1] == "main"), None)
    if main is None or not main[2]:
        raise ValueError("freeze requires a file-backed database for process locking")
    database_path = Path(main[2]).expanduser().resolve()
    return database_path.with_name(f"{database_path.name}.lock")


def _load_result(
    conn: sqlite3.Connection, snapshot_id: str, week_start: str, duplicate: bool
) -> UniverseFreezeResult:
    snapshot = conn.execute(
        "SELECT verification_status FROM universe_snapshots WHERE snapshot_id = ?", (snapshot_id,)
    ).fetchone()
    if snapshot is None:
        raise ValueError("missing stored universe snapshot")
    rows = conn.execute(
        "SELECT member.symbol, member.name, member.stage, member.source, member.eligible, "
        "member.classification_status, member.exclusion_reason "
        "FROM universe_members AS member WHERE member.snapshot_id = ? ORDER BY member.symbol",
        (snapshot_id,),
    ).fetchall()
    members = tuple(
        UniverseMember(
            symbol=row["symbol"],
            name=row["name"],
            stage=row["stage"],
            source=row["source"],
            eligible=bool(row["eligible"]),
            classification_status=row["classification_status"],
            exclusion_reason=row["exclusion_reason"],
        )
        for row in rows
    )
    return UniverseFreezeResult(
        snapshot_id=snapshot_id,
        week_start=week_start,
        members=members,
        verification_status=snapshot["verification_status"],
        duplicate=duplicate,
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def freeze_universe(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    week_start: str,
    cutoff_ts: str,
    holdings_as_of: str,
    watchlist_path: Path,
    max_watchlist_age_days: int,
) -> UniverseFreezeResult:
    source_path = Path(watchlist_path).expanduser().resolve()

    def _read() -> bytes:
        try:
            return source_path.read_bytes()
        except OSError:
            raise ValueError("unable to read UTF-8 watchlist") from None

    return _freeze_universe(
        conn,
        account_id=account_id,
        week_start=week_start,
        cutoff_ts=cutoff_ts,
        holdings_as_of=holdings_as_of,
        watchlist_loader=_read,
        max_watchlist_age_days=max_watchlist_age_days,
    )


def freeze_universe_bytes(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    week_start: str,
    cutoff_ts: str,
    holdings_as_of: str,
    watchlist_bytes: bytes,
    max_watchlist_age_days: int,
) -> UniverseFreezeResult:
    return _freeze_universe(
        conn,
        account_id=account_id,
        week_start=week_start,
        cutoff_ts=cutoff_ts,
        holdings_as_of=holdings_as_of,
        watchlist_loader=lambda: watchlist_bytes,
        max_watchlist_age_days=max_watchlist_age_days,
    )


def _freeze_universe(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    week_start: str,
    cutoff_ts: str,
    holdings_as_of: str,
    watchlist_loader: Callable[[], bytes],
    max_watchlist_age_days: int,
) -> UniverseFreezeResult:
    week_date = _valid_date(week_start, "week_start")
    cutoff_date = _valid_cutoff(cutoff_ts)
    _valid_date(holdings_as_of, "holdings_as_of")
    if isinstance(max_watchlist_age_days, bool) or max_watchlist_age_days < 0:
        raise ValueError("max_watchlist_age_days must be nonnegative")
    with exclusive_lock(_database_lock_path(conn), _LOCK_TIMEOUT_SECONDS):
        try:
            watchlist_bytes = watchlist_loader()
            markdown = watchlist_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("unable to read UTF-8 watchlist") from None
        updated_date = _parse_frontmatter_date(markdown)
        watch_members = _watchlist_members(markdown)
        stale = (week_date - updated_date).days > max_watchlist_age_days
        if (week_date - updated_date).days < 0:
            raise ValueError("watchlist updated after week_start")
        snapshot_header = _snapshot_header(conn, account_id, holdings_as_of)
        holdings = _holdings_rows(conn, account_id, holdings_as_of)
        holdings_by_symbol = {row["symbol"]: row for row in holdings}
        existing = conn.execute(
            "SELECT snapshot_id, content_sha256 FROM universe_snapshots WHERE week_start = ?",
            (week_start,),
        ).fetchone()
        frozen_names = {
            row["symbol"]: row["name"]
            for row in (() if existing is None else conn.execute(
                "SELECT symbol, name FROM universe_members WHERE snapshot_id = ?",
                (existing["snapshot_id"],),
            ).fetchall())
        }
        symbols = tuple(sorted(set(watch_members) | set(holdings_by_symbol)))
        if symbols:
            instrument_rows = conn.execute(
                "SELECT symbol, name FROM instruments WHERE symbol IN ({})".format(
                    ",".join("?" for _ in symbols)
                ),
                symbols,
            ).fetchall()
        else:
            instrument_rows = []
        existing_names = {row["symbol"]: row["name"] for row in instrument_rows}
        normalized: list[UniverseMember] = []
        for symbol in symbols:
            holding = holdings_by_symbol.get(symbol)
            label, stage = watch_members.get(symbol, (symbol, "watch"))
            if holding is not None:
                stage = "holding"
            name = frozen_names.get(symbol) or existing_names.get(symbol) or (
                holding["name"] if holding is not None else label
            )
            classification_status = _classification_status(conn, symbol, cutoff_date.isoformat())
            exclusion_reason: str | None = None
            if not _supported_exchange(symbol):
                exclusion_reason = "unsupported_exchange_v1"
            elif holding is None:
                if stale:
                    exclusion_reason = "stale_watchlist"
                elif classification_status != "verified":
                    exclusion_reason = "classification_unverified"
            normalized.append(UniverseMember(
                symbol=symbol,
                name=name,
                stage=stage,
                source="holdings" if holding is not None else "watchlist",
                eligible=exclusion_reason is None,
                classification_status=classification_status,
                exclusion_reason=exclusion_reason,
            ))
        source_hashes = {
            "holdings_snapshot_sha256": _sha256_json({
                "header": dict(snapshot_header),
                "positions": [dict(row) for row in holdings],
            }),
            "parser_version": PARSER_VERSION,
            "watchlist_sha256": hashlib.sha256(watchlist_bytes).hexdigest(),
        }
        canonical = {
            "account_id": account_id,
            "week_start": week_start,
            "cutoff_ts": cutoff_ts,
            "holdings_as_of": holdings_as_of,
            "source_hashes": source_hashes,
            "members": [asdict(member) for member in normalized],
        }
        content_sha256 = _sha256_json(canonical)
        snapshot_id = stable_id("universe", content_sha256)
        if existing is not None:
            if existing["content_sha256"] != content_sha256:
                raise ValueError("conflicting universe freeze for week_start")
            return _load_result(conn, existing["snapshot_id"], week_start, True)

        verification_status = "verified"
        if stale or snapshot_header["verification_status"] != "verified" or any(
            member.classification_status != "verified" and _supported_exchange(member.symbol)
            for member in normalized
        ):
            verification_status = "unverified"
        try:
            with conn:
                for member in normalized:
                    conn.execute(
                        "INSERT INTO instruments(symbol, exchange, name, asset_type) VALUES(?, ?, ?, 'equity') "
                        "ON CONFLICT(symbol) DO NOTHING",
                        (member.symbol, _exchange(member.symbol), member.name),
                    )
                conn.execute(
                    "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                    "holdings_as_of, source_hashes_json, content_sha256, schema_version, "
                    "verification_status, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, '1', ?, ?)",
                    (
                        snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of,
                        json.dumps(source_hashes, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
                        content_sha256, verification_status, _utc_now(),
                    ),
                )
                for member in normalized:
                    conn.execute(
                        "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                        "classification_status, exclusion_reason) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            snapshot_id, member.symbol, member.name, member.stage, member.source,
                            int(member.eligible), member.classification_status, member.exclusion_reason,
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            concurrent = conn.execute(
                "SELECT snapshot_id, content_sha256 FROM universe_snapshots WHERE week_start = ?",
                (week_start,),
            ).fetchone()
            if concurrent is not None and concurrent["content_sha256"] == content_sha256:
                return _load_result(conn, concurrent["snapshot_id"], week_start, True)
            raise ValueError("conflicting universe freeze for week_start") from exc
        return _load_result(conn, snapshot_id, week_start, False)
