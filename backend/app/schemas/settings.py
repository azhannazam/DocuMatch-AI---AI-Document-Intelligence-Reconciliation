from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StrictInt

from app.engines.types import SUSPICIOUS_RULES
from app.schemas.common import RequestModel

# Strict, so that "85" or true are not taken for numbers. Floats also accept whole numbers.
Score = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]
Days = Annotated[StrictInt, Field(ge=0, le=3650)]
Minor = Annotated[StrictInt, Field(ge=0, le=10**12)]


def _known_rules(rules: list[str]) -> list[str]:
    unknown = [rule for rule in rules if rule not in SUSPICIOUS_RULES]
    if unknown:
        raise ValueError(f"unknown rules: {', '.join(unknown)}; use {', '.join(SUSPICIOUS_RULES)}")
    if len(set(rules)) != len(rules):
        raise ValueError("a rule is given twice")
    return sorted(rules)


SuspiciousRules = Annotated[list[str], AfterValidator(_known_rules)]


class MatchingSettings(BaseModel):
    """Specification 6.4 and ``suspicious_rules``. The ranges keep the gates meaningful: a
    similarity below 70 or a huge tolerance would let nearly anything pass them.
    """

    model_config = ConfigDict(extra="forbid")

    review_confidence_threshold: Annotated[
        float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    ] = 0.8
    amount_tolerance_minor: Annotated[StrictInt, Field(ge=0, le=10_000)] = 0
    payment_window_days_before: Days = 0
    payment_window_days_after: Days = 90
    auto_match_min_score: Annotated[float, Field(strict=True, ge=50, le=100)] = 85
    auto_match_min_margin: Score = 10
    supplier_similarity_min: Annotated[float, Field(strict=True, ge=70, le=100)] = 85
    require_approval_for_auto_matches: StrictBool = False
    expect_receipts: StrictBool = False
    round_amount_threshold_minor: Minor = 100_000
    duplicate_payment_window_days: Annotated[StrictInt, Field(ge=0, le=365)] = 7
    suspicious_rules: SuspiciousRules = Field(default_factory=lambda: list(SUSPICIOUS_RULES))


class SettingsUpdate(RequestModel):
    """Any subset of the settings. Null is refused."""

    review_confidence_threshold: (
        Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)] | None
    ) = None
    amount_tolerance_minor: Annotated[StrictInt, Field(ge=0, le=10_000)] | None = None
    payment_window_days_before: Days | None = None
    payment_window_days_after: Days | None = None
    auto_match_min_score: Annotated[float, Field(strict=True, ge=50, le=100)] | None = None
    auto_match_min_margin: Score | None = None
    supplier_similarity_min: Annotated[float, Field(strict=True, ge=70, le=100)] | None = None
    require_approval_for_auto_matches: StrictBool | None = None
    expect_receipts: StrictBool | None = None
    round_amount_threshold_minor: Minor | None = None
    duplicate_payment_window_days: Annotated[StrictInt, Field(ge=0, le=365)] | None = None
    suspicious_rules: SuspiciousRules | None = None
