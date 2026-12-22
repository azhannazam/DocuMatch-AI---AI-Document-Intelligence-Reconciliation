"""The matching and review settings of specification 6.4, stored as JSON per key."""

import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines.types import EngineConfig
from app.errors import invalid_field
from app.models import Setting
from app.schemas.settings import MatchingSettings, SettingsUpdate
from app.services import audit
from app.services.audit import Action, Actor, EntityType
from app.timeutil import utc_now

# What else has to happen in the transaction that changes the settings.
SettingsListener = Callable[[Session, MatchingSettings], None]


def load(session: Session) -> MatchingSettings:
    """The stored settings. Keys that are missing or unreadable keep their default."""
    stored: dict[str, Any] = {}
    for row in session.scalars(select(Setting)):
        if row.key in MatchingSettings.model_fields:
            try:
                stored[row.key] = json.loads(row.value_json)
            except ValueError:
                continue
    values = MatchingSettings().model_dump()
    for key, value in stored.items():
        try:
            values = MatchingSettings.model_validate(values | {key: value}).model_dump()
        except ValueError:
            continue
    return MatchingSettings.model_validate(values)


def engine_config(settings: MatchingSettings) -> EngineConfig:
    return EngineConfig(
        amount_tolerance_minor=settings.amount_tolerance_minor,
        payment_window_days_before=settings.payment_window_days_before,
        payment_window_days_after=settings.payment_window_days_after,
        auto_match_min_score=settings.auto_match_min_score,
        auto_match_min_margin=settings.auto_match_min_margin,
        supplier_similarity_min=settings.supplier_similarity_min,
        expect_receipts=settings.expect_receipts,
        round_amount_threshold_minor=settings.round_amount_threshold_minor,
        duplicate_payment_window_days=settings.duplicate_payment_window_days,
        enabled_suspicious_rules=frozenset(settings.suspicious_rules),
    )


class SettingsService:
    def __init__(self, db: Database, on_change: SettingsListener) -> None:
        self._db = db
        self._on_change = on_change

    def get(self) -> MatchingSettings:
        with self._db.read() as session:
            return load(session)

    def update(self, actor: Actor, request: SettingsUpdate) -> MatchingSettings:
        changes = {name: getattr(request, name) for name in request.model_fields_set}
        for name, value in changes.items():
            if value is None:
                raise invalid_field(name, "must not be null")
        with self._db.write() as session:
            current = load(session)
            before = current.model_dump()
            # Checked as a whole as well, so that a stored value cannot sneak past a rule.
            updated = MatchingSettings.model_validate(before | changes)
            after = updated.model_dump()
            changed = {key for key in after if after[key] != before[key]}
            if not changed:
                return updated
            now = utc_now()
            rows = {row.key: row for row in session.scalars(select(Setting))}
            for key in sorted(changed):
                row = rows.get(key) or Setting(key=key)
                row.value_json = json.dumps(after[key])
                row.updated_by = actor.user_id
                row.updated_at = now
                session.add(row)
            session.flush()
            audit.record(
                session,
                actor,
                Action.SETTINGS_CHANGED,
                EntityType.SETTINGS,
                None,
                before={key: before[key] for key in sorted(changed)},
                after={key: after[key] for key in sorted(changed)},
            )
            self._on_change(session, updated)
            return updated
