"""Read dated, private research notes without registering evidence or freezing a universe."""
from collections import Counter
from datetime import date, datetime
from pathlib import Path
import re

from ...universe import _SYMBOL_RE, _exchange, _parse_frontmatter_date, _watchlist_members
from ..calendar import now_shanghai

_FILENAME = re.compile(r"([a-z0-9][a-z0-9-]*)-watchlist-(\d{4}-\d{2}-\d{2})\.md")
_SUFFIX = {"SZSE": "SZ", "SSE": "SH", "BSE": "BJ"}


def _sections(body: str) -> dict:
    """The journal format uses one simple pipe table per level-two section."""
    result = {}
    for block in re.split(r"^## ", body, flags=re.MULTILINE)[1:]:
        heading, _, content = block.partition("\n")
        rows, before, after = [], [], []
        for line in content.splitlines():
            line = line.strip()
            if line.startswith("|") and line.endswith("|"):
                cells = [cell.strip() for cell in line[1:-1].split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                    rows.append(cells)
            elif line:
                (after if rows else before).append(line.removeprefix("- "))
        result[heading.strip()] = dict(
            before=before, after=after, headers=rows[0] if rows else [], rows=rows[1:]
        )
    return result


def _read_topic(text: str, updated: date, title: str) -> dict:
    sections = _sections(text)
    funnel = sections.pop("股票池漏斗")
    names = _watchlist_members(text)
    groups = {}
    for group, labels in sections.get("产业链观察分组", {}).get("rows", []):
        for label in labels.split("、"):
            groups[label.strip()] = group
    companies = {}
    for priority, label, category, evidence, question, status, due in funnel["rows"]:
        match = _SYMBOL_RE.search(label)
        if match is None:
            raise ValueError("missing symbol")
        symbol = match["symbol"]
        name, stage = names[symbol]
        if stage != "watch" or status != "观察" or symbol in companies:
            raise ValueError("expected unique observation rows")
        exchange = _exchange(symbol)
        code = symbol.zfill(8) if exchange == "HKEX" else f"{symbol}.{_SUFFIX[exchange]}"
        companies[symbol] = dict(
            priority=priority, name=name, code=code, group=groups.get(name),
            category=category, evidence=evidence, question=question, due=date.fromisoformat(due),
        )
    if not companies or companies.keys() != names.keys():
        raise ValueError("incomplete watchlist")
    return dict(
        title=title, updated=updated, companies=list(companies.values()),
        tiers=Counter(c["priority"].split("-")[0] for c in companies.values()),
        due=min(c["due"] for c in companies.values()), sections=sections,
    )


def visible_topics(db_path: Path, cutoff: datetime) -> dict:
    """Select the latest visible edition of each topic in this ledger's journal."""
    folder = db_path.parent / "journal" / "watchlists"
    if folder.parent.is_symlink() or folder.is_symlink():
        return {}
    topics = {}
    for path in sorted(folder.glob("*-watchlist-*.md")):
        match = _FILENAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            continue
        slug, edition = match.groups()
        try:
            from ...boundaries import bounded
            from ...research_store import digest

            raw = bounded(path, 5 << 20)
            text = raw.decode("utf-8-sig")
            header = text.split("\n---", 1)[0]
            fields = dict(line.split(": ", 1) for line in header.splitlines() if ": " in line)
            updated = _parse_frontmatter_date(text)
            available = datetime.fromisoformat(fields["available_at"])
            if not available.tzinfo or available > cutoff or updated.isoformat() != edition:
                continue
            if updated > now_shanghai(cutoff).date():
                continue
            topics[slug] = dict(
                _read_topic(text, updated, fields["title"]), source="markdown:" + digest(raw)
            )
        except (OSError, ValueError, KeyError):
            # A damaged local note must not disable the account dashboard.
            continue
    return topics
