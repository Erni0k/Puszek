"""Pure onboarding logic: welcome templates, quarantine and survey answers."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from bot.config import SurveyQuestion
from bot.core.errors import UserFacingError
from bot.utils.embeds import escape_user_text

_INDEX_RE = re.compile(r"^[0-9]{1,2}$")


def render_welcome(
    template: str, *, member_mention: str, name: str, server: str, rules_channel_id: int | None
) -> str:
    """Fill the welcome template.

    Only these placeholders are replaced: ``{member}`` (mention), ``{name}`` (display
    name, escaped), ``{server}`` and ``{rules}`` (rules channel mention). Plain
    replacement is used instead of ``str.format`` so a template cannot reach object
    attributes.
    """
    values = {
        "{member}": member_mention,
        "{name}": escape_user_text(name),
        "{server}": escape_user_text(server),
        "{rules}": f"<#{rules_channel_id}>" if rules_channel_id else "the rules channel",
    }
    pattern = re.compile("|".join(re.escape(key) for key in values))
    return pattern.sub(lambda match: values[match.group(0)], template)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def quarantine_end(created_at: datetime, now: datetime, days: int) -> datetime | None:
    """When an account created at ``created_at`` leaves quarantine, or ``None`` if it is
    old enough already (or quarantine is off)."""
    if days <= 0:
        return None
    end = as_utc(created_at) + timedelta(days=days)
    return end if end > now else None


def is_quarantined(until: datetime | None, now: datetime) -> bool:
    return until is not None and as_utc(until) > now


def parse_answer(values: Sequence[str], question: SurveyQuestion) -> int | None:
    """The chosen option index of one select, checked against the current config.

    Option values are indices into ``question.options``; role IDs never come from the
    client. ``None`` when an optional question was left empty.
    """
    if not values:
        if question.required:
            raise UserFacingError("Please answer every required question.")
        return None
    if len(values) != 1 or not _INDEX_RE.fullmatch(values[0]):
        raise UserFacingError("The form is out of date. Please open it again.")
    index = int(values[0])
    if index >= len(question.options):
        raise UserFacingError("The form is out of date. Please open it again.")
    return index


def survey_changes(
    questions: Sequence[SurveyQuestion],
    answers: Sequence[int | None],
    current: Iterable[int],
) -> tuple[list[int], list[int]]:
    """Roles to add and remove for the answers: the chosen option's role is added and
    the roles of the question's other options are removed. Unanswered questions change
    nothing."""
    if len(answers) != len(questions):
        raise UserFacingError("The form is out of date. Please open it again.")
    have = set(current)
    add: list[int] = []
    remove: list[int] = []
    for question, answer in zip(questions, answers, strict=True):
        if answer is None:
            continue
        chosen = question.options[answer].role
        if chosen not in have and chosen not in add:
            add.append(chosen)
        for option in question.options:
            if option.role != chosen and option.role in have and option.role not in remove:
                remove.append(option.role)
    remove = [role_id for role_id in remove if role_id not in add]
    return add, remove
