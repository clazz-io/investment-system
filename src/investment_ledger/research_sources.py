"""Adapters for individual public statistical releases. Reads never fetch."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import urljoin, urlsplit
from .ids import sha256_bytes
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Source:
    host: str
    path: str
    method: str
    currency: str | None
    max_age_days: int
    cadence: str
    basis: str


SOURCES = {
    "CN_WITS_HS850421_EXPORT": Source(
        "wits.worldbank.org",
        r"/trade/comtrade/en/country/CHN/year/\d{4}/tradeflow/Exports/partner/ALL/product/850421",
        "wits",
        "USD",
        550,
        "年度海关统计",
        "中国对世界出口，HS 850421，原表千美元转美元；缺数量不算单价",
    ),
    "CN_JYG_ALUMINA_BULLETIN": Source(
        "www.jyg.gov.cn",
        r"/gxj/ztzl/gyyxyfz/art/\d{4}/art_[0-9a-f]{32}\.html",
        "alumina",
        "CNY",
        35,
        "地方工业价格旬报",
        "嘉峪关含税月均价，日期是公告日，经济所属月待核，禁止直接配对旬均铝价",
    ),
    "CN_NBS_AL_A00": Source(
        "www.stats.gov.cn",
        r"/(?:sj/(?:zxfb|zxfbhjd)|xxgk/sjfb/zxfb2020)/\d{6}/t\d{8}_\d+\.html",
        "a00",
        "CNY",
        17,
        "每旬，节假日可能停报",
        "全国流通领域批发和销售均价；税基未核证",
    ),
    "CN_NEA_GRID_YTD": Source(
        "www.nea.gov.cn",
        r"/\d{8}/[a-f0-9]{32}/c\.html",
        "grid",
        "CNY",
        65,
        "按公开月报，可能停列",
        "年初至报告月累计实际完成额，亿元",
    ),
    "CN_SHFE_AL_STOCK": Source(
        "www.shfe.com.cn",
        r"/data/tradedata/future/stockdata/weeklystock_\d{8}/ZH/all\.html",
        "stock",
        None,
        14,
        "交易所周报",
        "铝交割仓库符合交割品质库存小计，含已制仓单",
    ),
}


def validate_url(source, url):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.netloc != source.host
        or parts.query
        or parts.fragment
        or not re.fullmatch(source.path, parts.path)
    ):
        raise ValueError("expected the official release URL for this series")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirected release; verify the canonical official URL")


def fetch(source, url):
    validate_url(source, url)
    request = Request(url, headers={"User-Agent": "investment-ledger/1.0 (public statistics reader)"})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("release exceeds size limit")
    return data


class ReleaseHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.images = []
        self.tables = []
        self.stack = []
        self.table = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("name") in ("ArticleTitle", "PubDate"):
            self.meta[attrs["name"]] = attrs.get("content", "")
        elif tag == "img" and attrs.get("src"):
            self.images.append(attrs["src"])
        elif tag == "table":
            self.stack.append((self.table, self.row, self.cell))
            self.table = []
            self.tables.append(self.table)
            self.row = self.cell = None
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(unicodedata.normalize("NFKC", "".join("".join(self.cell).split())))
            self.cell = None
        elif tag == "tr" and self.row is not None and self.table is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.stack:
            self.table, self.row, self.cell = self.stack.pop()


def single(values, field):
    if len(set(values)) != 1:
        raise ValueError(f"missing or conflicting {field}")
    return values[0]


def parse_release(sid, url, data, *, reviewed_table=None):
    source = SOURCES[sid]
    validate_url(source, url)
    if len(data) > MAX_BYTES:
        raise ValueError("release exceeds size limit")
    page = ReleaseHTML()
    page.feed(data.decode("utf-8-sig"))
    page.close()
    title = page.meta.get("ArticleTitle", "").strip()
    rows = [row for table in page.tables for row in table]
    published = page.meta.get("PubDate")
    metadata = {}
    if reviewed_table and source.method != "grid":
        raise ValueError("manual image transcription applies only to NEA investment tables")
    if source.method == "wits":
        year = int(re.search(r"/year/(\d{4})/", url)[1])
        start, end = date(year, 1, 1), date(year, 12, 31)
        title = f"WITS: China exports of HS 850421 to World, {year}"
        header = [
            "Reporter",
            "TradeFlow",
            "ProductCode",
            "ProductDescription",
            "Year",
            "Partner",
            "TradeValue1000USD",
            "Quantity",
            "QuantityUnit",
        ]
        world = [
            r
            for table in page.tables
            if header in table
            for r in table
            if len(r) == 9 and r[:3] == ["China", "Export", "850421"] and r[4:6] == [str(year), "World"]
        ]
        amount = single([r[6] for r in world], "world export amount")
        if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", amount):
            raise ValueError("invalid WITS amount")
        values = [str(Decimal(amount.replace(",", "")) * 1000)]
        quantity, qty_unit = single([(r[7], r[8]) for r in world], "world export quantity")
        metadata = dict(
            hs="850421",
            quantity=quantity.replace(",", "") or None,
            quantity_unit=qty_unit or None,
            original_value=amount,
            original_unit="1000 USD",
        )
    elif source.method == "stock":
        stamp = re.search(r"weeklystock_(\d{8})", url)[1]
        end = datetime.strptime(stamp, "%Y%m%d").date()
        if not any(row and row[0].startswith(end.isoformat()) for row in rows):
            raise ValueError("weekly stock report date mismatch")
        start = end
        values = []
        for table in page.tables:
            if ["铝", "单位:吨"] not in table:
                continue
            if ["地区", "仓库", "上周库存", "本周库存", "库存增减", "可用库容量"] not in table or [
                "小计",
                "期货",
                "小计",
                "期货",
                "小计",
                "期货",
                "上周",
                "本周",
                "增减",
            ] not in table:
                raise ValueError("unexpected inventory columns")
            values.extend(r[3] for r in table if len(r) == 10 and r[0] == "总计")
        title = f"上海期货交易所库存周报 {end}"
    elif source.method == "alumina":
        if not re.fullmatch(r"重点工业产品价格旬报[（(]\d{1,2}月[上中下]旬[）)]", title) or not published:
            raise ValueError("unexpected industrial price bulletin")
        start = end = datetime.fromisoformat(published).date()
        values = [
            r[2]
            for t in page.tables
            if ["产品名称", "价格(含税)"] in t and any(h[:2] == ["单位", "当旬(月)均价"] for h in t)
            for r in t
            if len(r) == 7 and r[:2] == ["氧化铝", "元/吨"] and r[-1] == "此价格为月均价"
        ]
    elif source.method == "a00":
        m = re.fullmatch(r"(\d{4})年(\d{1,2})月([上中下])旬流通领域重要生产资料市场价格变动情况", title)
        if not m:
            raise ValueError("unexpected NBS release title")
        year, month = int(m[1]), int(m[2])
        first, last = {"上": (1, 10), "中": (11, 20), "下": (21, calendar.monthrange(year, month)[1])}[m[3]]
        start, end = date(year, month, first), date(year, month, last)
        values = [
            r[2]
            for t in page.tables
            if any(h[:3] == ["产品名称", "单位", "本期价格(元)"] for h in t)
            for r in t
            if len(r) == 5 and r[:2] == ["铝锭(A00)", "吨"]
        ]
    else:
        m = re.fullmatch(r"国家能源局发布(\d{4})年1[-—至](\d{1,2})月份全国电力(?:工业)?统计数据", title)
        if not m:
            raise ValueError("unexpected NEA release title")
        year, month = int(m[1]), int(m[2])
        start, end = date(year, 1, 1), date(year, month, calendar.monthrange(year, month)[1])
        values = [
            r[2]
            for t in page.tables
            if any(h[:3] == ["指标名称", "单位", f"1-{month}月累计"] for h in t)
            for r in t
            if len(r) == 4 and r[:2] == ["电网工程投资完成", "亿元"]
        ]
        if reviewed_table:
            name, original, amount = reviewed_table
            if not re.fullmatch(r"[a-zA-Z0-9_-]+\.(?:jpg|png)", name) or name not in page.images:
                raise ValueError("table image is not linked by the official release")
            if len(original) > MAX_BYTES or not original.startswith(
                (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")
            ):
                raise ValueError("invalid table image")
            values.append(amount)
            metadata.update(
                image_url=urljoin(url, name),
                image_sha256=sha256_bytes(original),
                extraction="reviewed_transcription",
                locator=f"电网工程投资完成 / 亿元 / 1-{month}月累计",
            )
    value = single(values, "official value or unit")
    if not re.fullmatch(r"\d+(?:\.\d+)?", value) or Decimal(value) < 0:
        raise ValueError("invalid official value")
    published_at = None
    if published:
        instant = datetime.fromisoformat(published.replace("/", "-"))
        if instant.tzinfo or " " not in published or instant.date() < end:
            raise ValueError("invalid official publication timestamp")
        published_at = instant.replace(tzinfo=ZoneInfo("Asia/Shanghai")).isoformat()
    elif source.method not in ("stock", "wits"):
        raise ValueError("missing publication timestamp")
    return dict(
        period_start=str(start),
        period_end=str(end),
        value=value,
        title=title,
        published_at=published_at,
        **metadata,
    )
