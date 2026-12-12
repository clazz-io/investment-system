"""Explicit refresh of public series. No downloads from dashboard reads or issuer filings."""
from calendar import monthrange
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from urllib.parse import urljoin
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from .app.commands.research import VintageConflict, import_release, record_failure
from .app.errors import AppError
from .app.ports import Actor
from .app.uow import write_unit
from .ids import sha256_bytes
from .macro_data import ingest_observations
from .research_sources import MAX_BYTES, SOURCES, NoRedirect, ReleaseHTML, fetch, single, validate_url
from urllib.request import build_opener

SHANGHAI = ZoneInfo("Asia/Shanghai")
NBS = "https://www.stats.gov.cn/sj/zxfb/"
NEA = "https://www.nea.gov.cn/"
SAFE = "https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do"
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
            "?data=daily_treasury_real_yield_curve&field_tdr_date_value_month=")
A00 = "CN_NBS_AL_A00"
GRID = "CN_NEA_GRID_YTD"
ALUMINA = "CN_JYG_ALUMINA_BULLETIN"
FX = "CN_CNY_USD"
REAL = "US_10Y_REAL_YIELD"
MONTHLY = {
    "CN_CPI_CORE": ("居民消费价格", "其中:不包括食品和能源"),
    "CN_PPI": ("工业生产者出厂价格", "一、工业生产者出厂价格"),
    "CN_FIXED_ASSET_INVESTMENT": ("全国固定资产投资", "固定资产投资(不含农户)"),
    "CN_RETAIL_SALES": ("社会消费品零售总额", "社会消费品零售总额"),
    "CN_INDUSTRIAL_PRODUCTION": ("规模以上工业增加值", "规模以上工业增加值"),
}
SERIES = (*SOURCES, *MONTHLY, FX, REAL)


def _index(url):
    if url not in (NBS, NEA, SAFE) and not re.fullmatch(re.escape(TREASURY) + r"\d{6}", url):
        raise ValueError("unknown statistics endpoint")
    with build_opener(NoRedirect()).open(url, timeout=15) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("oversized statistics page")
    return data


def discover(sid, today, cache, bulletin=None):
    if sid == ALUMINA:
        if not bulletin:
            return None
        validate_url(SOURCES[sid], bulletin)
        return bulletin
    if sid == "CN_SHFE_AL_STOCK":
        friday = today - timedelta(days=(today.weekday() - 4) % 7)
        return f"https://www.shfe.com.cn/data/tradedata/future/stockdata/weeklystock_{friday:%Y%m%d}/ZH/all.html"
    if sid == "CN_WITS_HS850421_EXPORT":
        return (f"https://wits.worldbank.org/trade/comtrade/en/country/CHN/year/{today.year-1}"
                "/tradeflow/Exports/partner/ALL/product/850421")
    if sid == REAL:
        return TREASURY + today.strftime("%Y%m")
    if sid == FX:
        return SAFE
    home = NEA if sid == GRID else NBS
    if home not in cache:
        cache[home] = _index(home).decode("utf-8")
    title = ("全国电力统计数据" if sid == GRID else "流通领域重要生产资料市场价格"
             if sid == A00 else MONTHLY[sid][0])
    matches = set()
    for link, label in re.findall(r"""<a\b[^>]*?href=["']([^"']+)["'][^>]*>([^<]+)</a>""", cache[home], re.I):
        if title not in label:
            continue
        url = urljoin(home, link)
        validate_url(SOURCES[GRID if sid == GRID else A00], url)
        matches.add(url)
    if not matches:
        raise ValueError("release absent from official index")
    return max(matches)


def _monthly(sid, data):
    page = ReleaseHTML()
    page.feed(data.decode("utf-8"))
    title, label = MONTHLY[sid]
    match = re.match(r"(\d{4})年(1[—-])?(\d{1,2})月份" + title, page.meta.get("ArticleTitle", ""))
    if not match:
        raise ValueError("unexpected statistical release")
    year, month = int(match[1]), int(match[3])
    end = date(year, month, monthrange(year, month)[1])
    published = datetime.strptime(page.meta.get("PubDate", ""), "%Y/%m/%d %H:%M").replace(tzinfo=SHANGHAI)
    if published.date() < end:
        raise ValueError("invalid publication date")
    start = end.replace(day=1)
    values = []
    for table in page.tables:
        if len(table) < 2:
            continue
        if sid in ("CN_CPI_CORE", "CN_PPI"):
            if match[2] or table[0][1:3] != ["环比涨跌幅(%)", "同比涨跌幅(%)"]:
                continue
            index = 2
        elif sid == "CN_FIXED_ASSET_INVESTMENT":
            if not match[2] or table[0] != ["指标", "同比增长(%)"]:
                continue
            start, index = start.replace(month=1), 1
        else:
            if table[0][:2] != ["指标", f"{month}月"] or table[1][1:2] != ["同比增长(%)"]:
                continue
            index = 2
        values.extend(row[index] for row in table if len(row) > index and row[0] == label)
    return start, end, single(values, "monthly column"), published


def _market(sid, data):
    if sid == FX:
        page = ReleaseHTML()
        page.feed(data.decode("utf-8"))
        rows = [(date.fromisoformat(row[0]), row[1], None) for table in page.tables
                if table and table[0][:2] == ["日期", "美元"] for row in table[1:]
                if len(row) > 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[0])]
    else:
        try:
            root = ElementTree.fromstring(data)
        except ElementTree.ParseError as exc:
            raise ValueError("invalid Treasury feed") from exc
        rows = []
        for entry in root.findall("{*}entry"):
            day = datetime.fromisoformat(entry.findtext(".//{*}NEW_DATE", "")).date()
            stamp = datetime.fromisoformat(entry.findtext("{*}updated", ""))
            if stamp.tzinfo is None or stamp.date() < day:
                raise ValueError("missing Treasury update instant")
            rows.append((day, entry.findtext(".//{*}TC_10YEAR", ""), stamp))
    if not rows:
        raise ValueError("no daily observation")
    day = max(r[0] for r in rows)
    value, stamp = single([(v, t) for d, v, t in rows if d == day], "daily value")
    return day, day, value, stamp


def register_context(conn, clock, sid, url, data, dry_run=False):
    """Keep the original URL and digest. Never silently update a previously recorded period."""
    now = clock.now()
    if sid in MONTHLY:
        validate_url(SOURCES[A00], url)
        start, end, value, stamp = _monthly(sid, data)
    elif (sid == FX and url == SAFE) or (sid == REAL and re.fullmatch(re.escape(TREASURY) + r"\d{6}", url)):
        start, end, value, stamp = _market(sid, data)
    else:
        raise ValueError("unsupported macro source")
    if end > now.astimezone(SHANGHAI).date() or (stamp and stamp > now) or not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        raise ValueError("invalid or future observation")
    if sid == FX:
        if Decimal(value) <= 0:
            raise ValueError("invalid exchange rate")
        value = str(Decimal(value) / 100)
    record = dict(period_start=str(start), period_end=str(end), value=value, known_at=now.isoformat(),
                  source_record_id=url + "#sha256=" + sha256_bytes(data), published_at=(stamp or now).isoformat(),
                  verification_status="verified" if stamp else "unverified")
    with nullcontext() if dry_run else write_unit(conn):
        previous = conn.execute(
            "SELECT value, verification_status FROM analysis_observations WHERE series_id=? AND period_end=? "
            "ORDER BY revision DESC, known_at DESC LIMIT 1", (sid, str(end))).fetchone()
        if previous and (Decimal(previous["value"]) != Decimal(value)
                         or previous["verification_status"] != record["verification_status"]):
            raise VintageConflict("review revised macro release")
        inserted = 0
        if not previous and not dry_run:
            inserted = ingest_observations(conn, clock, Actor("research-refresh"), sid, [record],
                                           manage_transaction=False).inserted
    return dict(record, inserted=inserted, duplicate=bool(previous))


def refresh(conn, clock, archive, *, series=SERIES, bulletin=None, dry_run=False):
    """Try each source independently. Source changes, images and revisions go back to review."""
    from .research_cli import archive_original

    cache, results = {}, {}
    for sid in dict.fromkeys(series):
        url, raw = None, None
        try:
            url = discover(sid, clock.now().astimezone(SHANGHAI).date(), cache, bulletin)
            if not url:
                results[sid] = dict(status="manual", reason="supply the dated local price bulletin")
                continue
            raw = _index(url) if sid in (FX, REAL) else fetch(SOURCES.get(sid, SOURCES[A00]), url)
            if not dry_run:
                archive_original(archive, raw, ".xml" if sid == REAL else ".html")
            if sid in SOURCES:
                row = import_release(conn, clock, sid, url, raw, verified=True, network=True, dry_run=dry_run)
            else:
                row = register_context(conn, clock, sid, url, raw, dry_run)
            results[sid] = dict(status="duplicate" if row["duplicate"] else "preview" if dry_run else "inserted",
                                period_end=row["period_end"], value=row["value"], url=url)
        except (OSError, ValueError, AppError) as exc:
            if not dry_run and url and sid in SOURCES:
                record_failure(conn, clock, sid, url, exc, sha256_bytes(raw) if raw else None)
            results[sid] = dict(status="conflict" if isinstance(exc, VintageConflict) else "failed",
                                reason=str(exc), url=url)
    return dict(dry_run=dry_run, results=results)
