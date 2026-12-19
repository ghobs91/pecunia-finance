"""Ask the household's own model for a category per unfiled merchant.

The categorizer wizard's queue is deterministic: it only reports what the
household's merchant defaults and rules already resolve. This service fills the
gap those leave by sending the unfiled merchants to the configured local model
and returning one suggestion per merchant.

Nothing is written here. The wizard sends the rows the user accepted back
through ``POST /merchants/bulk-categorize``, so a suggestion has no effect until
a person approves it.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.llm.client import LlmUnavailableError, get_llm_client
from app.llm.prompts import CATEGORIZER_PROMPT_TEMPLATE, CATEGORIZER_SYSTEM_PROMPT
from app.logging_conf import get_logger
from app.models.transactions import Category
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.category_suggestions")

# One batch is bounded by the model's output budget, and by how much of the
# queue the user has to wait for before the first row appears. With the numbered
# line format a merchant costs about 6 output tokens, so 40 merchants (~220
# tokens) leaves room for a chatty model without ever approaching the ceiling;
# a 96-merchant queue in one call was measured at ~520 tokens and 95 of 96
# placed, so this is well inside what the format can carry. Batches run one
# after another, never in parallel: a single GPU gains nothing from concurrent
# requests, and the wizard wants the first 40 answers now rather than all of
# them late.
#
# The wall-clock budget is what bounds a big backlog, not a merchant cap: the
# stream stops asking at BUDGET_SECONDS, keeps everything it resolved, and
# says how many merchants were left for the next run.
BATCH_SIZE = 40
MAX_MERCHANTS = 600
MAX_OUTPUT_TOKENS = 1024
BUDGET_SECONDS = 180
CONFIDENCE_LABELS = {"high", "medium", "low"}

# A reply that ignored the line format entirely — a stub of a JSON skeleton, a
# model that decided to start over ('...{" merchant ":""}]}\n\nLet me redo this
# properly.') — is worth exactly one retry with a blunter instruction: it is
# what turned a 30-merchant batch into 0 usable rows in a real run. A reply that
# used the lines but answered '?' is an answer, not a formatting failure, and is
# never retried.
_RETRY_NUDGE = (
    "\n\nYour previous answer was not usable. Answer every merchant now: one "
    "line each, <number> = <category> [confidence], starting at 1, no other text."
)

# "1 = Groceries [high]", "1. Groceries", "1: Groceries (low)", "- 1 = Groceries".
# The category body is matched loosely afterwards, so a model that answers with
# lowercase or drops the ampersand still lands on a real row.
_ANSWER_LINE = re.compile(r"^[\s\-*•]*(\d{1,4})\s*[=:.)\-]\s*(?P<body>\S.*?)\s*$")
_CONFIDENCE_TAG = re.compile(r"[\[(]\s*(high|medium|low)\s*[\])]", re.IGNORECASE)

# A model that ignores the schema still usually names a category somewhere in
# its prose. Matching is on letters and digits only, so "Internet & Phone",
# "internet and phone" and "INTERNET  PHONE" all land on the same row.
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _norm(text: str | None) -> str:
    # "Internet & Phone" comes back from a model as "internet and phone" often
    # enough that the filler word is cheaper to drop than to special-case.
    words = _NON_ALNUM.sub(" ", (text or "").lower()).split()
    return " ".join(word for word in words if word != "and")


def _category_rows(db: Session, household_id) -> list[dict[str, Any]]:
    """The categories a suggestion may point at, expense first."""
    rows = [
        {"id": str(row.id), "name": row.name, "kind": row.kind}
        for row in db.execute(
            select(Category.id, Category.name, Category.kind).where(
                Category.household_id == household_id,
                Category.exclude_from_reports.is_(False),
                Category.kind != "uncategorized",
            )
        ).all()
    ]
    # Spending is what sits in the queue, so spending categories are the useful
    # list; income/transfer categories stay available as a fallback for a
    # household that has renamed everything.
    expense = [row for row in rows if row["kind"] == "expense"]
    return expense or rows


def _batch_prompt(groups: list[dict], categories: list[dict], max_entries: int) -> str:
    category_lines = "\n".join(f"- {row['name']}" for row in categories)
    merchant_lines = []
    for index, group in enumerate(groups, start=1):
        sample = group["samples"][0][:70] if group.get("samples") else ""
        merchant_lines.append(
            f"{index}. {group['name']} | ${group['total']:.2f} x {group['transaction_count']}"
            + (f" | desc: {sample}" if sample else "")
        )
    return CATEGORIZER_PROMPT_TEMPLATE.format(
        categories=category_lines,
        merchants="\n".join(merchant_lines),
        max_entries=max_entries,
    )


def _json_spans(text: str) -> list[Any]:
    """Every top-level JSON value in a reply, in order.

    A local model does not reliably answer with one object: it wraps the answer
    in prose, in code fences, or leaves a stray bracket at the end. Rather than
    regex-guessing at the edges, walk the text and keep every balanced span that
    parses — and skip span that opens inside one already kept, so a single
    ``{"suggestions": [...]}`` reply is not counted as the object, the list and
    every item (that reported three suggestions per merchant in the logs).
    """
    body = (text or "").strip()
    values: list[Any] = []
    consumed_to = 0
    for start, opener in enumerate(body):
        if opener not in "{[" or start < consumed_to:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(body)):
            char = body[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "{[":
                depth += 1
            elif char in "}]":
                depth -= 1
                if depth == 0:
                    consumed_to = index + 1
                    with contextlib.suppress(json.JSONDecodeError):
                        values.append(json.loads(body[start : index + 1]))
                    break
    return values


def _json_entries(value: Any) -> list[dict[str, Any]]:
    """Suggestion dicts in a JSON value, whatever wrapper it came in."""
    entries: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("suggestions", "results", "merchants", "categories", "transactions"):
                if key in node:
                    walk(node[key])
            category = node.get("category") or node.get("category_name") or node.get("c")
            if not category:
                return
            raw_index = (
                node.get("i")
                or node.get("index")
                or node.get("n")
                or node.get("number")
                or node.get("merchant_number")
            )
            try:
                index = int(str(raw_index).strip()) if raw_index is not None else None
            except ValueError:
                index = None
            merchant = node.get("merchant") or node.get("merchant_name") or node.get("name")
            entries.append(
                {
                    "index": index,
                    "merchant": str(merchant) if merchant else None,
                    "category": str(category),
                    "confidence": str(node.get("confidence") or "") or None,
                }
            )
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return entries


def _line_entries(text: str) -> list[dict[str, Any]]:
    """``<number> = <category> [confidence]`` lines, the format we now ask for."""
    entries: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        match = _ANSWER_LINE.match(line)
        if match is None:
            continue
        body = match.group("body").strip()
        confidence = None
        tag = _CONFIDENCE_TAG.search(body)
        if tag is not None:
            confidence = tag.group(1).lower()
            body = _CONFIDENCE_TAG.sub("", body)
        category = body.strip(" \t.,;:!?\"'`*_-")
        # "1 = ?" is the model saying it does not know: no suggestion at all,
        # which is the outcome the prompt asks for over a guess.
        if _norm(category) in {"", "unknown", "unclear", "unsure", "na"}:
            continue
        entries.append(
            {
                "index": int(match.group(1)),
                "merchant": None,
                "category": category,
                "confidence": confidence,
            }
        )
    return entries


def _answer_entries(text: str) -> list[dict[str, Any]]:
    """Normalize a reply into suggestion entries.

    JSON first — the prompt asks for short lines now, but models volunteer JSON
    and older prompts asked for it, so both are read. Line numbers are the
    preferred handle: they cannot be mismatched the way a retyped merchant name
    can.
    """
    entries: list[dict[str, Any]] = []
    for value in _json_spans(text):
        entries.extend(_json_entries(value))
    if not entries:
        entries.extend(_line_entries(text))
    return entries


def _needs_retry(reply: str, entries: list[dict[str, Any]]) -> bool:
    """Whether a reply is worth one blunter second ask.

    Only when it produced nothing AND never used the line format at all — a
    truncated JSON skeleton or a model announcing it will "redo this". A reply
    that used the lines but answered "?" is an answer, and gets no retry.
    """
    if entries:
        return False
    return not any(_ANSWER_LINE.match(line) for line in (reply or "").splitlines())


def _match_answer(
    entries: list[dict[str, Any]], groups: list[dict], categories: list[dict]
) -> list[dict]:
    """Map the model's answers back onto real merchants and categories.

    A number indexes the batch the model was shown; a name is only a fallback
    for a reply that ignored the numbering.
    """
    by_merchant = {_norm(group["name"]): group for group in groups}
    by_category = {_norm(row["name"]): row for row in categories}

    def find_merchant(label: str) -> dict | None:
        key = _norm(label)
        if not key:
            return None
        if key in by_merchant:
            return by_merchant[key]
        # Models abbreviate and truncate names; accept a unique containment.
        partial = [g for k, g in by_merchant.items() if key and (key in k or k in key)]
        return partial[0] if len(partial) == 1 else None

    def find_category(label: str) -> dict | None:
        key = _norm(label)
        if not key:
            return None
        if key in by_category:
            return by_category[key]
        partial = [c for k, c in by_category.items() if key and (key in k or k in key)]
        return partial[0] if len(partial) == 1 else None

    resolved: dict[str, dict] = {}
    for entry in entries:
        group: dict | None = None
        index = entry.get("index")
        if isinstance(index, int) and 1 <= index <= len(groups):
            group = groups[index - 1]
        if group is None and entry.get("merchant"):
            group = find_merchant(str(entry["merchant"]))
        category = find_category(str(entry.get("category") or ""))
        if group is None or category is None:
            continue
        key = group.get("merchant_id") or f"payee:{group['name']}"
        if key in resolved:
            continue
        confidence = _norm(str(entry.get("confidence") or "")) or "medium"
        resolved[key] = {
            "merchant_id": group.get("merchant_id"),
            "payee": None if group.get("merchant_id") else group["name"],
            "name": group["name"],
            "category_id": category["id"],
            "category_name": category["name"],
            "confidence": confidence if confidence in CONFIDENCE_LABELS else "medium",
        }
    return list(resolved.values())


@dataclass
class SuggestionPlan:
    """What the model calls need, resolved while the request's session is open.

    The streaming endpoint hands this to a generator that runs after the route
    returns, so nothing in the stream touches the database.
    """

    client: Any
    model: str | None
    mock: bool
    categories: list[dict]
    considered: list[dict]
    skipped_for_length: int


def plan_suggestions(db: Session, *, household_id, groups: list[dict]) -> SuggestionPlan:
    """Resolve the category list, the merchants to ask about, and the client."""
    categories = _category_rows(db, household_id)
    considered = groups[:MAX_MERCHANTS]
    skipped_for_length = max(0, len(groups) - len(considered))
    if not considered or not categories:
        # Nothing to ask: do not resolve a client for a request that will not
        # use it (a household with no model configured must still get a plain
        # "nothing to suggest" answer).
        return SuggestionPlan(
            client=None,
            model=None,
            mock=bool(settings.llm_mock_mode),
            categories=categories,
            considered=considered,
            skipped_for_length=skipped_for_length,
        )
    client = get_llm_client(db)
    return SuggestionPlan(
        client=client,
        model=getattr(client, "model", None),
        mock=bool(settings.llm_mock_mode),
        categories=categories,
        considered=considered,
        skipped_for_length=skipped_for_length,
    )


async def stream_suggestions(
    plan: SuggestionPlan,
    *,
    is_cancelled: Callable[[], Awaitable[bool]] | None = None,
    budget_seconds: float = BUDGET_SECONDS,
) -> AsyncIterator[dict[str, Any]]:
    """Yield one event per finished batch, largest merchants first.

    ``start`` describes the run, each ``batch`` carries that batch's resolved
    suggestions so the caller can file them before the rest arrive, and ``done``
    reports how the run ended. Batches are strictly sequential — the next prompt
    is only built after the previous reply came back.
    """
    considered = plan.considered
    planned = (len(considered) + BATCH_SIZE - 1) // BATCH_SIZE
    started = time.monotonic()
    base: dict[str, Any] = {
        "model": plan.model,
        "mock": plan.mock,
        "considered": len(considered),
        "skipped_for_length": plan.skipped_for_length,
        "batches_planned": planned,
        "budget_seconds": budget_seconds,
    }
    yield {"type": "start", "available": True, **base}

    if not considered or not plan.categories:
        yield {
            "type": "done",
            "available": True,
            "placed": 0,
            "batches": 0,
            "stopped": "empty",
            "skipped_for_time": 0,
            "elapsed_ms": 0,
            "detail": "Nothing to suggest: no unfiled merchants or no categories.",
            **base,
        }
        return

    if plan.mock:
        # Mock mode has no model behind it. Saying "0 suggestions" would look
        # like the model found nothing, so the caller is told why instead.
        yield {
            "type": "error",
            "available": False,
            "placed": 0,
            "batches": 0,
            "detail": "The LLM is in mock mode, so there is no model to ask. Configure one in Settings → AI.",
            **base,
        }
        return

    placed = 0
    batches = 0
    stopped = "complete"
    skipped_for_time = 0
    failure: str | None = None

    for batch_index, offset in enumerate(range(0, len(considered), BATCH_SIZE), start=1):
        # Checking between batches keeps a closed tab and an exhausted budget
        # from paying for one more model call.
        if is_cancelled is not None and await is_cancelled():
            stopped = "client"
            skipped_for_time = len(considered) - offset
            break
        if time.monotonic() - started >= budget_seconds:
            stopped = "budget"
            skipped_for_time = len(considered) - offset
            break

        batch = considered[offset : offset + BATCH_SIZE]
        prompt = _batch_prompt(batch, plan.categories, len(batch))
        try:
            reply = await plan.client.complete(
                system=CATEGORIZER_SYSTEM_PROMPT,
                prompt=prompt,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
            entries = _answer_entries(reply)
            if _needs_retry(reply, entries):
                # A model that answered with an empty skeleton and restarted
                # ('..."}]}\n\nLet me redo this properly.') is worth one blunter
                # ask; without it a whole batch of 40 is lost to 33 tokens.
                log.info(
                    "category_suggestions_retry",
                    batch=batch_index,
                    reply_chars=len(reply),
                )
                retry = await plan.client.complete(
                    system=CATEGORIZER_SYSTEM_PROMPT,
                    prompt=prompt + _RETRY_NUDGE,
                    max_tokens=MAX_OUTPUT_TOKENS,
                )
                entries = _answer_entries(retry) or entries
        except LlmUnavailableError as exc:
            log.warning(
                "category_suggestions_unavailable",
                error=str(exc),
                batch=batch_index,
            )
            yield {
                "type": "error",
                "available": False,
                "placed": placed,
                "batches": batches,
                "batch": batch_index,
                "detail": str(exc),
                **base,
            }
            stopped = "unavailable"
            failure = str(exc)
            break

        batches = batch_index
        resolved = _match_answer(entries, batch, plan.categories)
        placed += len(resolved)
        log.info(
            "category_suggestions_batch",
            batch=batch_index,
            merchants=len(batch),
            asked=len(entries),
            suggested=len(resolved),
            resolved=placed,
        )
        yield {
            "type": "batch",
            "batch": batch_index,
            "asked": len(batch),
            "suggestions": resolved,
            "placed": placed,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            **base,
        }

    detail = None
    if stopped == "complete" and placed == 0:
        detail = "The model returned no usable suggestions for these merchants."
    elif stopped == "budget":
        detail = (
            f"Stopped at the {int(budget_seconds)}s budget after {batches} of {planned} batches; "
            f"{skipped_for_time} merchant{'s' if skipped_for_time != 1 else ''} not asked."
        )
    elif stopped == "client":
        detail = (
            f"Stopped after {batches} of {planned} batches; "
            f"{skipped_for_time} merchant{'s' if skipped_for_time != 1 else ''} not asked."
        )
    yield {
        "type": "done",
        "available": stopped != "unavailable",
        "placed": placed,
        "batches": batches,
        "stopped": stopped,
        "skipped_for_time": skipped_for_time,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "detail": failure or detail,
        **base,
    }


async def suggest_categories(
    db: Session,
    *,
    household_id,
    groups: list[dict],
) -> dict:
    """One suggestion per merchant, batched so each call stays small.

    ``groups`` is the categorizer queue's already-computed merchant list, so the
    model sees exactly what the wizard shows: the same names, counts, totals and
    sample descriptions, largest first.
    """
    plan = plan_suggestions(db, household_id=household_id, groups=groups)
    result: dict[str, Any] = {
        "available": True,
        "model": plan.model,
        "mock": plan.mock,
        "suggestions": [],
        "considered": len(plan.considered),
        "skipped_for_length": plan.skipped_for_length,
        "skipped_for_time": 0,
        "batches": 0,
        "batches_planned": (len(plan.considered) + BATCH_SIZE - 1) // BATCH_SIZE,
        "stopped": "complete",
        "detail": None,
    }
    collected: list[dict] = []
    async for event in stream_suggestions(plan):
        kind = event["type"]
        if kind == "batch":
            collected.extend(event["suggestions"])
            result["batches"] = event["batch"]
        elif kind == "error":
            result.update(available=False, detail=event["detail"])
        elif kind == "done":
            result.update(
                available=event["available"],
                batches=event["batches"],
                stopped=event["stopped"],
                skipped_for_time=event["skipped_for_time"],
                detail=event["detail"],
            )
    result["suggestions"] = collected
    return result
