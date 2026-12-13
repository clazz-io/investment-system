"""Synthetic recorded-state checks for the manual and research event queues."""

import json
import re
import unittest
from contextlib import closing
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

from investment_ledger.app.commands.cockpit import command
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.cockpit import cockpit
from investment_ledger.db import connect, initialize
from investment_ledger.research_cycle import collect, decide, reviews
from investment_ledger.research_pools import preview, save
from investment_ledger.research_store import Book, digest, stamp
from scripts.cockpit_demo import cli
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE


FIXTURES = Path(__file__).resolve().parents[1] / "examples/synthetic/research"
PAGE = "/research/reviews"
COCKPIT = "/api/v1/research/cockpit"
QUEUE = "/api/v1/research/review-queue"
MANUAL = "/api/v1/research/reviews"


def at(hour):
    return datetime(2025, 1, 3, hour, tzinfo=timezone.utc)


class ReviewFixture(AppFixture):
    def setUp(self):
        super().setUp()
        pool = json.loads((FIXTURES / "pool.json").read_text())
        pool["members"] = pool["members"][:1]
        save(self.conn, *preview(json.dumps(pool)), at(1))
        self.announcement = (FIXTURES / "announcement.json").read_text()
        self.thesis = Book(self.conn, at(1)).rows("thesis")[0]
        self.evidence = self.submit(
            2,
            "evidence-import",
            dict(source="fixture", locator="p1", published_on="2025-01-02", known_at=at(1).isoformat()),
            raw=self.announcement.encode(),
        )["object_id"]
        self.submit(
            2,
            "verify",
            dict(kind="evidence", id=self.evidence, version=1, reason="fixture", outcome="verified"),
        )

    def submit(self, hour, name, payload, **kwargs):
        clock = FixedClock(at(hour))
        key = command(self.conn, name, payload, clock=clock, **kwargs)["confirmation_digest"]
        return command(self.conn, name, payload, clock=clock, confirm=key, key=key, **kwargs)["ref"]

    def event(self, hour=3):
        collect(self.conn, self.announcement, FixedClock(at(hour)))
        return reviews(self.conn, at(hour).isoformat())[0]["id"]

    def open_manual(self, hour=4, **fields):
        payload = dict(
            thesis_id=self.thesis["ref"]["object_id"],
            evidence_id=self.evidence,
            locator="p1",
            reason="Synthetic manual review",
            **fields,
        )
        return self.submit(hour, "review-open", payload)

    def feedback(self, hour, item, outcome, **fields):
        payload = dict(
            item_id=item["object_id"],
            item_version=item["version"],
            outcome=outcome,
            note=f"Decision at {hour}",
            **fields,
        )
        return self.submit(hour, "feedback", payload)

    def revision(self, hour=3, version=1, due="2025-01-04", status="draft"):
        stance = "challenge" if status == "challenged" else "support"
        return dict(
            company_id=self.thesis["data"]["company_id"],
            thesis_id=self.thesis["ref"]["object_id"],
            base_version=version,
            status=status,
            headline="Synthetic growth",
            horizon_months=12,
            formed_at=at(hour).isoformat(),
            review_due=due,
            reason="fixture",
            scope="consolidated",
            risks="competition",
            drivers="volume",
            hypotheses=[dict(key="volume", claim="grows", falsifier="declines", materiality="high")],
            sources=[dict(id=self.evidence, key="volume", stance=stance)],
        )


class ReviewCounts(ReviewFixture):
    def test_manual_decision_versions_and_rebased_thesis_deadline(self):
        self.submit(3, "thesis-import", self.revision())
        item = self.open_manual()
        newer = self.submit(5, "thesis-import", self.revision(5, 2, due="2025-01-06"))
        rebase = dict(rebase_ref=newer, rebase_reason="new evidence")
        follow = self.feedback(17, item, "needs_followup", **rebase)
        done = self.feedback(18, item, "insufficient_evidence", previous_decision=follow, **rebase)
        self.feedback(19, item, "irrelevant", previous_decision=done, **rebase)
        before = self.conn.total_changes
        for hour, state, due, pending in (
            (16, "pending", 1, 1),
            (17, "needs_followup", 0, 1),
            (18, "completed", 0, 0),
            (19, "closed", 0, 0),
        ):
            with self.subTest(hour=hour):
                result = cockpit(Book(self.conn, at(hour)), self.conn)
                counts = result["review_counts"]["manual"]
                self.assertEqual(1, counts["total"])
                self.assertEqual(1, counts[state])
                self.assertEqual(due, counts["due"])
                self.assertEqual(pending, len(result["pending"]))
        self.assertEqual(before, self.conn.total_changes)

    def test_confirmations_and_correction_are_completed_once(self):
        mapping = Book(self.conn, at(1)).rows("security_mapping")[0]
        listing = dict(
            mapping["data"],
            mapping_id=mapping["ref"]["object_id"],
            status="verified",
            economic_rights="equal",
            share_class="A",
        )
        identity = dict(
            company_id=self.thesis["data"]["company_id"],
            evidence_id=self.evidence,
            name="Synthetic",
            industry="fixture",
            business="fixture",
            reason="fixture",
            mappings=[listing],
        )
        self.submit(3, "identity-review", identity)
        item = self.open_manual()
        previous = {}
        for hour, version, outcome, status in (
            (5, 1, "confirmed_support", "supported"),
            (6, 2, "confirmed_challenge", "challenged"),
            (7, 3, "correction", "supported"),
        ):
            revision = self.revision(hour, version, status=status)
            decision = self.feedback(hour, item, outcome, revision=revision, **previous)
            previous = dict(
                previous_decision=decision,
                rebase_reason="explicit revision",
                rebase_ref=Book(self.conn, at(hour)).rows("thesis")[0]["ref"],
            )
        for hour in (5, 6, 7):
            with self.subTest(hour=hour):
                result = cockpit(Book(self.conn, at(hour)), self.conn)
                self.assertEqual([], result["pending"])
                counts = result["review_counts"]["all"]
                self.assertEqual((1, 1, 0), (counts["total"], counts["completed"], counts["closed"]))


@unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
class ReviewPages(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.ledger = self.root / "separate-ledger.sqlite3"
        with closing(connect(self.ledger)) as ledger:
            initialize(ledger)
        self.client = self.login()

    def login(self, **mode):
        from fastapi.testclient import TestClient

        from investment_ledger.web.app import create_app

        app = create_app(db_path=self.ledger, research_db=self.db_path, bootstrap_token="fixture", **mode)
        client = TestClient(app, base_url="https://127.0.0.1:8787")
        self.addCleanup(client.close)
        client.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        return client

    def test_review_open_counts_the_visible_manual_card(self):
        self.open_manual()
        self.assertEqual(1, len(self.client.get(COCKPIT).json()["pending"]))
        self.assertEqual(1, len(self.client.get(MANUAL).json()))
        page = self.client.get(PAGE).text
        self.assertEqual(1, page.count("<article"))
        self.assertIn("待人工复核", page)
        self.assertEqual(["待复核 1 / 1 项"], re.findall(r"待复核 \d+ / \d+ 项", page))
        self.assert_view(at(4).isoformat(), manual=["pending"])

    def test_legacy_manual_list_and_cockpit_pending_keep_the_same_fields(self):
        item = self.open_manual()
        self.feedback(5, item, "needs_followup")
        self.event(6)
        manual = self.client.get(MANUAL).json()
        self.assertEqual(1, len(manual))
        self.assertEqual({"ref", "data", "recorded_at", "decision", "security_id"}, set(manual[0]))
        self.assertEqual(manual, self.client.get(COCKPIT).json()["pending"])

    def test_legacy_event_without_metric_hits_remains_visible(self):
        # The v6 migration fixture stores only the original hash in evidence_json.
        checksum = digest(b"{}")
        with self.conn:
            self.conn.execute(
                "INSERT INTO research_inbox VALUES('fixture','old',?,'{}',?,?)",
                (checksum, stamp(at(2)), stamp(at(3))),
            )
            self.conn.execute(
                "INSERT INTO research_review_items VALUES('legacy','fixture','old','{}',?,?)",
                (json.dumps(dict(original_sha256=checksum)), stamp(at(3))),
            )
        page, _ = self.assert_view(at(3).isoformat(), events=["pending"])
        self.assertIn(checksum, page)

    def assert_view(self, cutoff, *, manual=(), events=(), due=0, overdue=0, **filters):
        params = dict(as_of=cutoff, **filters)
        page = self.client.get(PAGE, params=params)
        home = self.client.get("/", params=params)
        summary = self.client.get(COCKPIT, params=params)
        for response in (page, home, summary):
            response.raise_for_status()
        states = [*manual, *events]
        num_open = states.count("pending") + states.count("needs_followup")
        title = f"待复核 {num_open} / {len(states)} 项"
        self.assertEqual(len(states), page.text.count("<article"))
        self.assertEqual([title], re.findall(r"待复核 \d+ / \d+ 项", page.text))
        self.assertIn(title, home.text)
        queue = self.client.get(QUEUE, params=params)
        queue.raise_for_status()
        data = queue.json()
        focus = summary.json()
        self.assertEqual(data["as_of"], focus["as_of"])
        self.assertEqual(data["counts"], focus["review_counts"])
        self.assertCountEqual(manual, [r["status"] for r in data["manual"]])
        self.assertCountEqual(events, [r["status"] for r in data["events"]])
        labels = dict(
            pending="待处理",
            needs_followup="继续跟进",
            completed="已完成",
            closed="已关闭",
            due="当日到期",
            overdue="已逾期",
        )
        for group, rows in (("all", states), ("manual", manual), ("event", events)):
            counts = data["counts"][group]
            opened = rows.count("pending") + rows.count("needs_followup")
            self.assertEqual((len(rows), opened), (counts["total"], counts["open"]))
            for name in ("pending", "needs_followup", "completed", "closed"):
                self.assertEqual(rows.count(name), counts[name])
            self.assertEqual(0 if group == "event" else due, counts["due"])
            self.assertEqual(0 if group == "event" else overdue, counts["overdue"])
        self.assertEqual(data["counts"]["manual"]["open"], len(focus["pending"]))
        for html in (home.text, page.text):
            for field, label in labels.items():
                self.assertIn(f"{label} {data['counts']['all'][field]}", html)
            for field, label in (("manual", "人工复核"), ("event", "研究事件")):
                group = data["counts"][field]
                self.assertIn(f"{label} {group['open']} / {group['total']}", html)
        return page.text, data

    def test_empty_events_manual_and_linked_items_at_historical_cutoffs(self):
        event = self.event()
        item = self.open_manual(legacy_item=event)
        first = self.feedback(5, item, "needs_followup")
        decide(self.conn, event, "acknowledged", "Synthetic event decision", FixedClock(at(6)))
        self.feedback(7, item, "irrelevant", previous_decision=first)
        self.assert_view(at(2).isoformat())
        self.assert_view(at(3).isoformat(), events=["pending"])
        page, data = self.assert_view(at(4).isoformat(), manual=["pending"], events=["pending"])
        self.assertIn("分别计数", page)
        self.assertEqual(event, data["manual"][0]["data"]["legacy_item"])
        self.assertIsNone(data["manual"][0]["decision"])
        self.assertIsNone(data["events"][0]["note"])
        self.assertNotIn("Decision at", page)
        self.assertNotIn("Synthetic event decision", page)
        self.assert_view(at(5).isoformat(), manual=["needs_followup"], events=["pending"])
        page, data = self.assert_view(at(6).isoformat(), manual=["needs_followup"], events=["completed"])
        self.assertIn("Decision at 5", page)
        self.assertNotIn("Decision at 7", page)
        self.assertIn("Synthetic event decision", page)
        self.assertEqual("acknowledged", data["events"][0]["outcome"])
        self.assert_view(at(7).isoformat(), manual=["closed"], events=["completed"])
        result = cli(
            "cockpit", "--db", self.ledger, "--research-db", self.db_path, "--as-of", at(6).isoformat()
        )
        self.assertEqual(data["counts"], result["review_counts"])

    def test_filters_preserve_recorded_state_for_both_queues(self):
        event = self.event()
        item = self.open_manual()
        self.feedback(5, item, "needs_followup")
        decide(self.conn, event, "dismissed", "Synthetic dismissal", FixedClock(at(6)))
        for hour, filters, manual, events in (
            (5, dict(queue="manual"), ["needs_followup"], []),
            (5, dict(queue="event"), [], ["pending"]),
            (5, dict(status="open"), ["needs_followup"], ["pending"]),
            (5, dict(status="pending"), [], ["pending"]),
            (5, dict(status="needs_followup"), ["needs_followup"], []),
            (6, dict(status="closed"), [], ["closed"]),
            (6, dict(status="completed"), [], []),
            (6, dict(status="closed", queue="manual"), [], []),
        ):
            with self.subTest(hour=hour, filters=filters):
                page, data = self.assert_view(at(hour).isoformat(), manual=manual, events=events, **filters)
                self.assertEqual(bool(manual), "Synthetic manual review" in page)
                self.assertEqual(bool(events), "Fixture Component A" in page)
                self.assertEqual(filters.get("queue", "all"), data["queue"])
                self.assertEqual(filters.get("status", "all"), data["status"])
        for path in (PAGE, QUEUE, COCKPIT, "/"):
            for params in (dict(queue="bad"), dict(status="bad"), dict(as_of="2099-01-01")):
                self.assertEqual(400, self.client.get(path, params=params).status_code)

    def test_home_links_open_the_advertised_number_of_cards_at_the_same_cutoff(self):
        self.event()
        item = self.open_manual()
        self.feedback(5, item, "needs_followup")
        for filters in ({}, dict(queue="manual"), dict(status="pending"), dict(status="closed")):
            home = self.client.get("/", params=dict(as_of=at(4).isoformat(), **filters)).text
            section = home.split('aria-label="研究复核">')[1].split("</section>")[0]
            links = re.findall(r'<a href="(/research/reviews[^"]*)">([^<]*)</a>', section)
            self.assertTrue(links)
            for href, label in links:
                with self.subTest(filters=filters, label=label):
                    page = self.client.get(unescape(href))
                    page.raise_for_status()
                    self.assertIn(stamp(at(4)), page.text)
                    self.assertEqual(int(re.findall(r"\d+", label)[-1]), page.text.count("<article"))

    def test_deadlines_are_open_subsets_on_the_shanghai_cutoff_day(self):
        self.submit(3, "thesis-import", self.revision())
        item = self.open_manual()
        self.feedback(17, item, "needs_followup")
        self.assert_view("2025-01-03", manual=["pending"])
        self.assert_view("2025-01-03T16:00:00Z", manual=["pending"], due=1)
        page, data = self.assert_view("2025-01-04", manual=["needs_followup"], due=1, status="due")
        self.assertIn("2025-01-04", page)
        self.assertEqual("2025-01-04", data["manual"][0]["review_due"])
        self.assert_view("2025-01-05", manual=["needs_followup"], overdue=1, status="overdue")
        self.assert_view("2025-01-05", status="due")

    def test_finished_items_drop_out_of_deadline_filters(self):
        self.submit(3, "thesis-import", self.revision())
        first = self.open_manual()
        second = self.open_manual(5)
        self.feedback(6, first, "insufficient_evidence")
        self.feedback(7, second, "irrelevant")
        self.assert_view("2025-01-04", manual=["completed", "closed"])
        self.assert_view("2025-01-05", manual=["completed"], status="completed")
        self.assert_view("2025-01-05", status="overdue")

    def test_queue_access_stays_local_and_authenticated(self):
        self.event()
        self.open_manual()
        self.client.cookies.clear()
        for path in (PAGE, MANUAL, QUEUE, COCKPIT, "/"):
            self.assertEqual(401, self.client.get(path).status_code)
        for mode in (dict(allow_remote=True), dict(demo=True), dict(disable_cockpit=True)):
            client = self.login(**mode)
            for path in (PAGE, MANUAL, QUEUE, COCKPIT):
                response = client.get(path, params=dict(queue="all", status="pending"))
                self.assertEqual(404, response.status_code)
                self.assertEqual("no-store", response.headers["Cache-Control"])
            home = client.get("/").text
            self.assertNotIn("review_counts", home)
            self.assertNotIn("人工复核", home)

    def test_manual_badge_in_portfolio_panel_opens_manual_work_only(self):
        import html

        self.event()
        self.open_manual()
        home = self.client.get("/", params={"as_of": at(4).isoformat()}).text
        target = re.search(r'<a href="([^"]*)">手工待办 1</a>', home)
        self.assertIsNotNone(target)
        page = self.client.get(html.unescape(target[1]))
        self.assertEqual(1, page.text.count("<article"))
        self.assertIn("Synthetic manual review", page.text)
