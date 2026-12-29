"""Panel of the assistant."""

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from inventory.assistant import engine
from inventory.assistant.providers import Message
from inventory.assistant.tools import Result
from inventory.models import AssistantTurn
from inventory.web.common import AppRequest, page

EXAMPLES = (
    "What will run out in Fès in the next two weeks?",
    "What should I order today?",
    "Which purchase orders are late?",
    "What are the best sellers this month?",
)
REMEMBERED_TURNS = 3
REMEMBERED_MINUTES = 20
SHOWN_ROWS = 8
WORDS = {"on hand": "on the shelf"}  # The word that the other screens use.


def _history(request: AppRequest) -> list[Message]:
    """Last questions of the same person, so that "and in Casablanca?" makes sense."""
    since = timezone.now() - timedelta(minutes=REMEMBERED_MINUTES)
    turns = AssistantTurn.objects.filter(user=request.user, created_at__gte=since)
    messages: list[Message] = []
    for turn in reversed(turns[:REMEMBERED_TURNS]):
        messages.append({"role": "user", "content": turn.question})
        messages.append({"role": "assistant", "content": turn.answer})
    return messages


def _table(result: Result) -> dict[str, Any]:
    """Rows for the narrow panel, without the columns that say nothing new."""
    rows = result.rows[:SHOWN_ROWS]
    hidden = {"sku"} if "product" in result.columns else set()
    if len(rows) > 1 and len({row.get("warehouse") for row in rows}) == 1:
        hidden.add("warehouse")
    columns = [column for column in result.columns if column not in hidden]
    links = [*result.links, *[""] * len(rows)]
    return {
        "result": result,
        "columns": [(WORDS.get(column, column), column) for column in columns],
        "rows": [
            {
                "cells": [
                    (WORDS.get(column, column), column, row.get(column)) for column in columns
                ],
                "link": link,
            }
            for row, link in zip(rows, links, strict=False)
        ],
        "more": max((result.total or len(result.rows)) - SHOWN_ROWS, 0),
    }


@page()
def panel(request: AppRequest) -> HttpResponse:
    """GET shows the empty panel, POST answers one question."""
    if request.method != "POST":
        name = settings.ASSISTANT_MODEL if settings.ASSISTANT_PROVIDER != "builtin" else ""
        return render(request, "assistant/_panel.html", {"examples": EXAMPLES, "model": name})
    question = request.POST.get("question", "").strip()[: engine.MAX_QUESTION]
    if not question:
        return HttpResponse(status=204)
    # One question at a time per person: a language model can keep a web process busy for a while.
    busy = f"assistant:{request.user.pk}"
    if not cache.add(busy, 1, settings.ASSISTANT_TIMEOUT * 2):
        answer = engine.Answer("I am still working on your last question. Ask again in a moment.")
    else:
        try:
            answer = engine.ask(question, history=_history(request))
        finally:
            cache.delete(busy)
    AssistantTurn.objects.create(
        user=request.user,
        question=question,
        answer=answer.text,
        trace=[step.as_json() for step in answer.steps],
        model=answer.model,
        seconds=answer.seconds,
    )
    tables = [_table(result) for result in answer.results if result.rows]
    context = {"question": question, "answer": answer, "tables": tables}
    return render(request, "assistant/_answer.html", context)
