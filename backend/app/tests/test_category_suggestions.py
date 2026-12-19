"""LLM-suggested categories for the categorizer wizard."""

import asyncio
import json
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.config import settings
from app.models.accounts import FinancialAccount
from app.models.transactions import Category, Merchant, Transaction
from app.services import category_suggestions
from app.tests.helpers import csrf_headers, register_bootstrap


class StubClient:
    """Stands in for the household's model; records the prompts it was given."""

    model = "stub-model"

    def __init__(self, reply):
        self.reply = reply
        self.prompts: list[str] = []
        self.systems: list[str] = []

    async def complete(self, *, system: str, prompt: str, max_tokens: int = 1024) -> str:
        self.systems.append(system)
        self.prompts.append(prompt)
        return self.reply(prompt) if callable(self.reply) else self.reply


def _household(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    account = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(account)
    db.commit()
    return household_id, account


def _txn(db, household_id, account, amount, payee, merchant=None):
    txn = Transaction(
        household_id=household_id,
        account_id=account.id,
        posted_date=date(2026, 3, 4),
        amount=Decimal(str(amount)),
        payee=payee,
        original_description=payee,
        merchant_id=merchant.id if merchant else None,
        status="posted",
    )
    db.add(txn)
    db.commit()
    return txn


def _merchant(db, household_id, name):
    merchant = Merchant(household_id=household_id, name=name, normalized_name=name.lower())
    db.add(merchant)
    db.commit()
    return merchant


def _category(db, household_id, name, kind="expense"):
    category = Category(household_id=household_id, name=name, kind=kind)
    db.add(category)
    db.commit()
    return category


def _fake_client(monkeypatch, client):
    monkeypatch.setattr(settings, "llm_mock_mode", False)
    monkeypatch.setattr(category_suggestions, "get_llm_client", lambda db: client)
    return client


def test_suggestion_keeps_only_categories_that_exist(client, db, monkeypatch):
    household_id, account = _household(client, db)
    _category(db, household_id, "Groceries")
    _category(db, household_id, "Travel")
    barbor = _merchant(db, household_id, "Great Clips")
    _txn(db, household_id, account, -32.0, "GREAT CLIPS #118", barbor)
    deli = _merchant(db, household_id, "Corner Deli")
    _txn(db, household_id, account, -18.4, "CORNER DELI", deli)

    # The model invents a category for the second merchant and wraps the JSON
    # in a code fence, which is exactly what small local models do.
    stub = _fake_client(
        monkeypatch,
        StubClient(
            "Sure! ```json\n"
            '{"suggestions": ['
            '{"merchant": "Great Clips", "category": "Groceries", "confidence": "high", "reason": "food shop"},'
            '{"merchant": "Corner Deli", "category": "Snackatorium", "confidence": "high"}'
            "]}\n```"
        ),
    )

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db,
            household_id=household_id,
            groups=[
                {
                    "merchant_id": str(barbor.id),
                    "name": "Great Clips",
                    "total": 32.0,
                    "transaction_count": 1,
                    "first_date": date(2026, 3, 4),
                    "last_date": date(2026, 3, 4),
                    "samples": ["GREAT CLIPS #118"],
                },
                {
                    "merchant_id": str(deli.id),
                    "name": "Corner Deli",
                    "total": 18.4,
                    "transaction_count": 1,
                    "first_date": date(2026, 3, 4),
                    "last_date": date(2026, 3, 4),
                    "samples": ["CORNER DELI"],
                },
            ],
        )
    )

    assert result["available"] is True
    assert result["model"] == "stub-model"
    # A category the household does not have is never returned: the wizard can
    # only file into a real category id.
    assert [item["name"] for item in result["suggestions"]] == ["Great Clips"]
    suggestion = result["suggestions"][0]
    assert suggestion["category_name"] == "Groceries"
    assert suggestion["merchant_id"] == str(barbor.id)
    assert suggestion["confidence"] == "high"
    # Only spending categories are offered, so the model cannot file a shop
    # under an income category.
    assert "Groceries" in stub.prompts[0]
    assert stub.systems[0].startswith("You file bank merchants")


def test_suggestions_cover_the_whole_queue_in_sequential_batches(client, db, monkeypatch):
    household_id, account = _household(client, db)
    groceries = _category(db, household_id, "Groceries")
    groups = []
    for index in range(200):
        name = f"Shop {index:03d}"
        merchant = _merchant(db, household_id, name)
        groups.append(
            {
                "merchant_id": str(merchant.id),
                "name": name,
                "total": float(100 - index),
                "transaction_count": 1,
                "first_date": date(2026, 3, 4),
                "last_date": date(2026, 3, 4),
                "samples": [],
            }
        )

    def reply(prompt: str) -> str:
        # Answer for every merchant in the batch, using the only category given.
        names = re.findall(r"^\d+\. (.+?) \| ", prompt, re.MULTILINE)
        return json.dumps(
            {"suggestions": [{"merchant": n, "category": "groceries"} for n in names]}
        )

    stub = _fake_client(monkeypatch, StubClient(reply))
    result = asyncio.run(
        category_suggestions.suggest_categories(db, household_id=household_id, groups=groups)
    )

    # The refunded length cap is well above a 500-row queue, so a normal backlog
    # is answered in full; the wall-clock budget, not a merchant cap, is what
    # bounds a huge one.
    assert result["considered"] == 200
    assert result["skipped_for_length"] == 0
    assert result["batches"] == -(-200 // category_suggestions.BATCH_SIZE)
    assert len(stub.prompts) == result["batches"]
    assert all(len(prompt) > 0 for prompt in stub.prompts)
    # Every merchant got exactly one suggestion, in queue order (largest first).
    assert len(result["suggestions"]) == 200
    assert {s["category_id"] for s in result["suggestions"]} == {str(groceries.id)}
    assert result["suggestions"][0]["name"] == "Shop 000"
    assert result["stopped"] == "complete"
    assert result["skipped_for_time"] == 0


def test_mock_mode_says_there_is_no_model(client, db, monkeypatch):
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    monkeypatch.setattr(settings, "llm_mock_mode", True)

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db,
            household_id=household_id,
            groups=[
                {
                    "merchant_id": None,
                    "name": "CITY PARKING",
                    "total": 15.0,
                    "transaction_count": 1,
                    "first_date": date(2026, 3, 4),
                    "last_date": date(2026, 3, 4),
                    "samples": [],
                }
            ],
        )
    )
    assert result["available"] is False
    assert result["suggestions"] == []
    assert "mock mode" in result["detail"]


def test_endpoint_reads_the_same_queue_and_returns_suggestions(client, db, monkeypatch):
    household_id, account = _household(client, db)
    groceries = _category(db, household_id, "Groceries")
    corner = _merchant(db, household_id, "Corner Store")
    _txn(db, household_id, account, -120.0, "CORNER STORE", corner)
    _txn(db, household_id, account, -15.0, "CITY PARKING")

    def reply(prompt: str) -> str:
        sender = re.findall(r"^\d+\. (.+?) \| ", prompt, re.MULTILINE)
        return json.dumps({"suggestions": [{"merchant": n, "category": "Groceries"} for n in sender]})

    _fake_client(monkeypatch, StubClient(reply))

    resp = client.post(
        "/api/analytics/spending/categorizer-suggestions",
        json={"start": "2026-03-01", "end": "2026-03-31"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is True
    names = [item["name"] for item in body["suggestions"]]
    # The merchant row and the bare payee both come back, matched to real ids.
    assert names == ["Corner Store", "CITY PARKING"]
    assert body["suggestions"][0]["merchant_id"] == str(corner.id)
    assert body["suggestions"][1]["merchant_id"] is None
    assert body["suggestions"][1]["payee"] == "CITY PARKING"
    assert all(item["category_id"] == str(groceries.id) for item in body["suggestions"])


def test_endpoint_needs_a_csrf_token(client, db, monkeypatch):
    _household(client, db)
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post(
        "/api/analytics/spending/categorizer-suggestions",
        json={"start": "2026-03-01", "end": "2026-03-31"},
    )
    assert resp.status_code == 403, resp.text


def test_endpoint_reports_an_unreachable_model(client, db, monkeypatch):
    household_id, account = _household(client, db)
    _category(db, household_id, "Groceries")
    _txn(db, household_id, account, -15.0, "CITY PARKING")

    class Broken:
        model = "broken"

        async def complete(self, **_kwargs):
            raise category_suggestions.LlmUnavailableError("No model server at http://x")

    _fake_client(monkeypatch, Broken())
    resp = client.post(
        "/api/analytics/spending/categorizer-suggestions",
        json={"start": "2026-03-01", "end": "2026-03-31"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is False
    assert "No model server" in body["detail"]
    assert body["suggestions"] == []


@pytest.mark.parametrize(
    "label,expected",
    [
        ("Internet & Phone", "Internet & Phone"),
        ("INTERNET  PHONE", "Internet & Phone"),
        ("internet and phone", "Internet & Phone"),
        # Every starter household has Groceries; an invented name must not
        # resolve to it by accident either.
        ("Snackatorium", None),
    ],
)
def test_category_labels_match_loosely(client, db, monkeypatch, label, expected):
    household_id, _ = _household(client, db)
    _category(db, household_id, "Internet & Phone")
    _fake_client(
        monkeypatch,
        StubClient(
            f'{{"suggestions":[{{"merchant":"FIOS BILL","category":"{label}"}}]}}'
        ),
    )
    groups = [
        {
            "merchant_id": None,
            "name": "FIOS BILL",
            "total": 80.0,
            "transaction_count": 1,
            "first_date": date(2026, 3, 4),
            "last_date": date(2026, 3, 4),
            "samples": [],
        }
    ]

    result = asyncio.run(
        category_suggestions.suggest_categories(db, household_id=household_id, groups=groups)
    )

    assert [item["category_name"] for item in result["suggestions"]] == (
        [] if expected is None else [expected]
    )


def test_parses_the_shapes_a_local_model_actually_produces(client, db, monkeypatch):
    """Regression: qwen2.5 answers with a list of one-key objects and a stray
    bracket, and repeats the merchant name plus its sample description."""
    household_id, _ = _household(client, db)
    _category(db, household_id, "Personal Care")
    _category(db, household_id, "Travel")
    groups = [
        {
            "merchant_id": None,
            "name": "Drybar",
            "total": 52.0,
            "transaction_count": 1,
            "first_date": date(2026, 3, 4),
            "last_date": date(2026, 3, 4),
            "samples": ["DRYBAR"],
        },
        {
            "merchant_id": None,
            "name": "Viator Tours",
            "total": 180.66,
            "transaction_count": 1,
            "first_date": date(2026, 3, 4),
            "last_date": date(2026, 3, 4),
            "samples": ["PAYPAL *VIATOR 863767215"],
        },
    ]
    _fake_client(
        monkeypatch,
        StubClient(
            "[\n"
            '{"suggestions": [{"merchant": "Drybar DRYBAR", "category": "Personal Care", "confidence": "high", "reason": "Salon and spa service"}]},\n'
            '{"suggestions": [{"merchant": "Viator Tours PAYPAL *VIATOR 863767215", "category": "Travel", "confidence": "high", "reason": "Travel booking"}]}\n'
            "]\n]"
        ),
    )

    result = asyncio.run(
        category_suggestions.suggest_categories(db, household_id=household_id, groups=groups)
    )

    assert [(s["name"], s["category_name"]) for s in result["suggestions"]] == [
        ("Drybar", "Personal Care"),
        ("Viator Tours", "Travel"),
    ]


def _queue_groups(db, household_id, count):
    groups = []
    for index in range(count):
        name = f"Queue Shop {index:03d}"
        merchant = _merchant(db, household_id, name)
        groups.append(
            {
                "merchant_id": str(merchant.id),
                "name": name,
                "total": float(200 - index),
                "transaction_count": 1,
                "first_date": date(2026, 3, 4),
                "last_date": date(2026, 3, 4),
                "samples": [],
            }
        )
    return groups


def _answer_every_merchant(prompt: str) -> str:
    """The reply the prompt asks for: one numbered line per merchant."""
    names = re.findall(r"^\d+\. (.+?) \| ", prompt, re.MULTILINE)
    return "\n".join(f"{index} = Groceries [high]" for index in range(1, len(names) + 1))


def test_stream_yields_a_batch_event_per_model_call(client, db, monkeypatch):
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    _fake_client(monkeypatch, StubClient(_answer_every_merchant))
    plan = category_suggestions.plan_suggestions(
        db, household_id=household_id, groups=_queue_groups(db, household_id, 50)
    )

    async def drain():
        return [event async for event in category_suggestions.stream_suggestions(plan)]

    events = asyncio.run(drain())

    assert [event["type"] for event in events] == ["start", "batch", "batch", "done"]
    start, first, second, done = events
    assert start["batches_planned"] == 2
    assert start["considered"] == 50
    # Each batch event carries only that batch's rows, so the caller can file
    # them while the next batch is still running.
    assert len(first["suggestions"]) == category_suggestions.BATCH_SIZE
    assert len(second["suggestions"]) == 10
    assert first["placed"] == category_suggestions.BATCH_SIZE
    assert second["placed"] == 50
    assert done["stopped"] == "complete"
    assert done["placed"] == 50
    assert done["skipped_for_time"] == 0


def test_stream_stops_at_the_wall_clock_budget(client, db, monkeypatch):
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    stub = _fake_client(monkeypatch, StubClient(_answer_every_merchant))
    plan = category_suggestions.plan_suggestions(
        db, household_id=household_id, groups=_queue_groups(db, household_id, 90)
    )

    class Clock:
        """Every reading is 100s later than the last: the first batch fits."""

        now = 0.0

        def __call__(self):
            self.now += 100.0
            return self.now

    monkeypatch.setattr(category_suggestions.time, "monotonic", Clock())

    async def drain():
        return [
            event
            async for event in category_suggestions.stream_suggestions(plan, budget_seconds=180)
        ]

    events = asyncio.run(drain())

    # One batch went out before the budget check tripped; the rest is reported,
    # not silently dropped.
    assert [event["type"] for event in events] == ["start", "batch", "done"]
    assert len(stub.prompts) == 1
    done = events[-1]
    assert done["stopped"] == "budget"
    assert done["batches"] == 1
    assert done["placed"] == category_suggestions.BATCH_SIZE
    assert done["skipped_for_time"] == 90 - category_suggestions.BATCH_SIZE
    assert "budget" in done["detail"]


def test_stream_endpoint_returns_ndjson_events(client, db, monkeypatch):
    household_id, account = _household(client, db)
    _category(db, household_id, "Groceries")
    for index in range(45):
        _txn(db, household_id, account, -10.0 - index, f"QUEUE SHOP {index:03d}")
    _fake_client(monkeypatch, StubClient(_answer_every_merchant))

    resp = client.post(
        "/api/analytics/spending/categorizer-suggestions/stream",
        json={"start": "2026-03-01", "end": "2026-03-31"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/x-ndjson")
    assert resp.headers["x-accel-buffering"] == "no"
    events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert [event["type"] for event in events] == ["start", "batch", "batch", "done"]
    assert events[-1]["placed"] == 45
    assert events[-1]["stopped"] == "complete"


def test_stream_endpoint_needs_a_csrf_token(client, db):
    _household(client, db)
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post(
        "/api/analytics/spending/categorizer-suggestions/stream",
        json={"start": "2026-03-01", "end": "2026-03-31"},
    )
    assert resp.status_code == 403, resp.text


def test_line_numbers_are_trusted_over_names(client, db, monkeypatch):
    """The queue position is the answer's handle: a model that retypes a name
    it mangles ("BP#4429981" -> "BP#442981") still files the right merchant."""
    household_id, _ = _household(client, db)
    for name in ("Travel", "Groceries", "Personal Care"):
        _category(db, household_id, name)
    _fake_client(
        monkeypatch,
        StubClient("Here you go:\n1 = Travel\n2 = Groceries [low]\n3 = Personal Care\n"),
    )

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db, household_id=household_id, groups=_queue_groups(db, household_id, 3)
        )
    )

    assert [(s["name"], s["category_name"], s["confidence"]) for s in result["suggestions"]] == [
        ("Queue Shop 000", "Travel", "medium"),
        ("Queue Shop 001", "Groceries", "low"),
        ("Queue Shop 002", "Personal Care", "medium"),
    ]


def test_question_marks_and_invented_categories_are_not_suggestions(client, db, monkeypatch):
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    stub = _fake_client(
        monkeypatch,
        StubClient("1 = ?\n2 = Snackatorium [high]\n3 = Groceries\n"),
    )

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db, household_id=household_id, groups=_queue_groups(db, household_id, 3)
        )
    )

    # "1 = ?" is the model declining, which the prompt prefers to a guess; an
    # invented category cannot be filed anywhere; only row 3 survives.
    assert [s["name"] for s in result["suggestions"]] == ["Queue Shop 002"]
    assert result["suggestions"][0]["confidence"] == "medium"
    # A reply that used the line format is an answer, not a formatting failure:
    # it is never retried.
    assert len(stub.prompts) == 1


def test_degenerate_reply_is_asked_once_more(client, db, monkeypatch):
    """Regression for the real 1-of-96 run: the model emitted an empty JSON
    skeleton and announced 'Let me redo this properly.' after 33 tokens."""
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    replies = [
        '{"suggestions": [{"merchant":"BP#442981","category":"","confidence":""},'
        '{" merchant ":""}]}\n\nLet me redo this properly.',
        "1 = Groceries [high]\n2 = Groceries\n",
    ]

    def reply(_prompt: str) -> str:
        return replies.pop(0)

    stub = _fake_client(monkeypatch, StubClient(reply))

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db, household_id=household_id, groups=_queue_groups(db, household_id, 2)
        )
    )

    assert len(result["suggestions"]) == 2
    assert len(stub.prompts) == 2
    assert "Your previous answer was not usable" in stub.prompts[1]


def test_nested_json_reply_is_not_counted_three_times():
    """The object, its list and each item all parse; only the items count."""

    entries = category_suggestions._answer_entries(
        '```json\n{"suggestions": [{"i": 1, "c": "Groceries"}]}\n```'
    )

    assert entries == [
        {"index": 1, "merchant": None, "category": "Groceries", "confidence": None}
    ]


def test_named_json_is_still_understood(client, db, monkeypatch):
    """Some endpoints ignore the line format; a named JSON reply still files."""
    household_id, _ = _household(client, db)
    _category(db, household_id, "Groceries")
    _fake_client(
        monkeypatch,
        StubClient(
            '[{"merchant": "Queue Shop 000", "category": "groceries", "confidence": "high"}]'
        ),
    )

    result = asyncio.run(
        category_suggestions.suggest_categories(
            db, household_id=household_id, groups=_queue_groups(db, household_id, 1)
        )
    )

    assert [(s["name"], s["category_name"]) for s in result["suggestions"]] == [
        ("Queue Shop 000", "Groceries")
    ]
