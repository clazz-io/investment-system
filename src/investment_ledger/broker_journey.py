"""A two-account, three-market synthetic history. Prices and FX are fictional."""

from __future__ import annotations

import base64
import csv
import io
import tempfile
from contextlib import closing
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from . import db
from .app.uow import connect_readonly
from .broker_projection import COLUMNS, exchange_zone
from .broker_scalars import rounded, utc
from .broker_store import fetch, import_statement
from .research_store import dec, encode

START = date(2025, 12, 31)
DEPOSIT_DAY = date(2026, 1, 6)
MARKETS = {"SSE": "cn", "HKEX": "hk", "NYSE": "us", "NYSEARCA": "us"}
# Closing cents for completed sessions only. US marks begin one calendar day earlier.
HOLDINGS = (
    (
        "broker",
        "SSE",
        "600001",
        "合成制造",
        "A",
        "CNY",
        "1000",
        (3480, 3650, 3510, 3755, 3910, 3830, 4040, 4250),
    ),
    (
        "broker",
        "SSE",
        "510300",
        "合成宽基 ETF",
        "ETF",
        "CNY",
        "1500",
        (430, 439, 435, 449, 466, 459, 491, 506),
    ),
    (
        "broker",
        "HKEX",
        "00700.HK",
        "合成港股科技",
        "ORDINARY",
        "HKD",
        "100",
        (18300, 18000, 18700, 18200, 18500, 18600, 17800, 17500, 17750),
    ),
    (
        "second",
        "NYSEARCA",
        "SPY",
        "合成美股 ETF",
        "ETF",
        "USD",
        "12.5",
        (12200, 12500, 12300, 12600, 13100, 12900, 13400, 13200, 13700),
    ),
    (
        "second",
        "NYSE",
        "BRK.B",
        "合成美股普通股",
        "ORDINARY",
        "USD",
        "2.5",
        (38000, 38500, 38900, 38200, 38700, 38800, 39100, 39400, 39500),
    ),
)
USD = (7010, 7010, 7021, 7021, 7021, 7009, 6998, 7005, 6983, 6970, 6970, 6970, 6955, 6960)
HKD = (905, 905, 908, 908, 908, 904, 907, 906, 903, 900, 900, 900, 898, 896)


def sessions(cutoff):
    """Explicit local closures/early close for this fixture only; no holiday extrapolation."""
    calendar, quotes = [], {}
    for exchange, market in MARKETS.items():
        day = START - timedelta(days=int(market == "us"))
        zone = exchange_zone(exchange)
        finished = []
        while day <= cutoff.astimezone(zone).date():
            closed = (
                day.weekday() >= 5 or day == date(2026, 1, 1) or market == "cn" and day == date(2026, 1, 2)
            )
            close = None
            if not closed:
                hour = 15 if market == "cn" else 12 if market == "hk" and day == START else 16
                close = datetime.combine(day, time(hour), tzinfo=zone)
                if close <= cutoff:
                    finished.append(close)
            calendar.append(
                dict(
                    exchange=exchange,
                    date=day.isoformat(),
                    close=utc(close) if close else None,
                    source="synthetic-calendar",
                )
            )
            day += timedelta(days=1)
        quotes[exchange] = len(finished) - 1, utc(finished[-1])
    return calendar, quotes


def balances(day, account):
    if account == "broker":
        return [("CNY", 150000 + (200000 if day >= DEPOSIT_DAY else 0), 0), ("HKD", 13000, 0)]
    return [("USD", 12300, 8000), ("CNY", 50000, 0)]


def statements():
    prior = {}
    for day_index in range(14):
        version = str(day_index + 1)
        day = START + timedelta(days=day_index)
        cutoff = datetime.combine(day, time(23), tzinfo=exchange_zone("SSE"))
        calendar, marks = sessions(cutoff)
        rates = {
            "HKD": Decimal(HKD[day_index]) / 1000,
            "USD": Decimal(USD[day_index]) / 1000,
            "CNY": Decimal(1),
        }
        fx = [
            {
                "from": ccy,
                "to": "CNY",
                "at": utc(cutoff),
                "rate": dec(rates[ccy]),
                "version": version,
                "source": "synthetic-fx",
            }
            for ccy in ("USD", "HKD")
        ]
        accounts = []
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for account, name in (("broker", "合成沪港账户"), ("second", "合成海外账户")):
            witness = dict(account=account, evidence="synthetic-statement-" + day.isoformat())
            native = {}
            for ccy, cash, debt in balances(day, account):
                writer.writerow(
                    dict(
                        witness,
                        kind="cash",
                        currency=ccy,
                        cashMinor=str(cash),
                        debtMinor=str(debt),
                        financing="separate",
                    )
                )
                native[("cash", ccy)] = (ccy, cash, None)
                native[("debt", ccy)] = (ccy, -debt, None)
            for owner, exchange, raw, label, share, ccy, quantity, prices in HOLDINGS:
                if owner != account:
                    continue
                index, stamp = marks[exchange]
                writer.writerow(
                    dict(
                        witness,
                        kind="position",
                        currency=ccy,
                        exchange=exchange,
                        symbol=raw,
                        issuerId="issuer-" + raw,
                        name=label,
                        shareClass=share,
                        quantity=quantity,
                        price=dec(Decimal(prices[index]) / 100),
                        costMinor=str(rounded(Decimal(quantity) * prices[0])),
                        valuedAt=stamp,
                    )
                )
                native[(exchange, raw)] = (ccy, rounded(Decimal(quantity) * prices[index]), MARKETS[exchange])

            # Value each prior line again with today's FX. Assign the interaction term to
            # price movement and respect per-line rounding in the signed balance itself.
            nav = sum(rounded(amount * rates[ccy]) for ccy, amount, _ in native.values())
            summary = dict(id=account, name=name, navFen=str(nav))
            if account in prior:
                previous, old_rates = prior[account]
                pnl = dict(cn=0, hk=0, us=0)
                fx_effect = 0
                for key, (ccy, amount, market) in native.items():
                    old = previous[key][1]
                    translated = rounded(old * rates[ccy])
                    fx_effect += translated - rounded(old * old_rates[ccy])
                    if market:
                        pnl[market] += rounded(amount * rates[ccy]) - translated
                summary.update(
                    flowFen="200000" if day == DEPOSIT_DAY and account == "broker" else "0",
                    fxEffectFen=str(fx_effect),
                    marketPnlFen={k: str(v) for k, v in pnl.items()},
                )
            prior[account] = (native, rates)
            accounts.append(summary)
        metadata = dict(
            producer="fixture",
            scope="family",
            demo=True,
            revision=version,
            snapshotId="journey-" + day.isoformat(),
            fxVersion=version,
            statementDate=day.isoformat(),
            asOf=utc(cutoff),
            knownAt=utc(cutoff + timedelta(minutes=5)),
            calendar=calendar,
            evidence="synthetic-journey-" + day.isoformat(),
            fx=fx,
            accounts=accounts,
        )
        yield metadata, stream.getvalue().encode()


def generate(directory, envelope, output):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory.mkdir(mode=0o700, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "series"
        with closing(db.connect(path)) as c:
            db.initialize(c)
            for meta, data in statements():
                raw = encode(meta).encode()
                with closing(connect_readonly(path)) as reader:
                    reader.execute("BEGIN")
                    _, receipt, _ = import_statement(reader, raw, data)
                body, _, _ = import_statement(c, raw, data, confirm=receipt)
                if body["status"] != "verified":
                    raise ValueError("journey contains incomplete marks")
        output(directory / "public.txt", base64.b64encode(key.public_key().public_bytes_raw()))
        with closing(connect_readonly(path)) as c:
            c.execute("BEGIN")
            for revision in range(1, 15):
                body = fetch(c, "fixture", "family", revision)
                output(directory / f"{revision:02}.json", encode(envelope(body, key)).encode())
