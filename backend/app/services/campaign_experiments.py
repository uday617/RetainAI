import hashlib
import hmac
import secrets
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from math import ceil, sqrt
from statistics import NormalDist

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import Organization
from app.models.business import (
    CampaignExperiment,
    CampaignExperimentAssignment,
    CampaignRecipient,
    Transaction,
)
from app.services.customer_consent import as_utc

SUCCESSFUL_TRANSACTION_STATUSES = {"succeeded", "partially_refunded", "refunded"}
_Z_95 = NormalDist().inv_cdf(0.975)
_Z_80_POWER = NormalDist().inv_cdf(0.80)


def _wilson_interval(successes: int, total: int, z_value: float) -> tuple[float, float]:
    proportion = successes / total
    denominator = 1 + z_value**2 / total
    center = (proportion + z_value**2 / (2 * total)) / denominator
    margin = z_value * sqrt(
        proportion * (1 - proportion) / total + z_value**2 / (4 * total**2)
    ) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def retention_statistics(
    treatment_successes: int,
    treatment_total: int,
    control_successes: int,
    control_total: int,
) -> dict:
    """Newcombe-Wilson interval and a pooled score test when expected cells permit it."""
    treatment_rate = treatment_successes / treatment_total
    control_rate = control_successes / control_total
    difference = treatment_rate - control_rate
    treatment_low, treatment_high = _wilson_interval(treatment_successes, treatment_total, _Z_95)
    control_low, control_high = _wilson_interval(control_successes, control_total, _Z_95)
    lower = difference - sqrt((treatment_rate - treatment_low) ** 2 + (control_high - control_rate) ** 2)
    upper = difference + sqrt((treatment_high - treatment_rate) ** 2 + (control_rate - control_low) ** 2)

    pooled_rate = (treatment_successes + control_successes) / (treatment_total + control_total)
    expected_cells = (
        treatment_total * pooled_rate,
        treatment_total * (1 - pooled_rate),
        control_total * pooled_rate,
        control_total * (1 - pooled_rate),
    )
    minimum_expected = min(expected_cells)
    p_value = None
    significance_status = "insufficient_expected_counts"
    if minimum_expected >= 5:
        standard_error = sqrt(pooled_rate * (1 - pooled_rate) * (1 / treatment_total + 1 / control_total))
        z_score = difference / standard_error
        p_value = min(1.0, 2 * (1 - NormalDist().cdf(abs(z_score))))
        significance_status = "significant" if p_value < 0.05 else "not_significant"

    return {
        "method": "Newcombe-Wilson 95% CI; pooled two-proportion score test",
        "confidence_level": 0.95,
        "difference_percentage_points": round(difference * 100, 2),
        "confidence_interval_lower_percentage_points": round(max(-1.0, lower) * 100, 2),
        "confidence_interval_upper_percentage_points": round(max(-1.0, min(1.0, upper)) * 100, 2),
        "significance_alpha": 0.05,
        "p_value": p_value,
        "significance_status": significance_status,
        "minimum_expected_cell_count": round(minimum_expected, 2),
        "note": (
            "The interval is an approximate score interval for the randomized intention-to-treat "
            "retention difference. The p-value is withheld unless all pooled expected cell counts "
            "are at least 5. This is not proof of causality or a substitute for a pre-registered "
            "analysis; revenue is not significance-tested."
        ),
    }


def retention_sample_size_plan(
    baseline_rate: float | None,
    minimum_detectable_effect_percentage_points: float,
    control_percentage: int,
    treatment_assigned: int,
    control_assigned: int,
) -> dict:
    plan = {
        "assumed_control_retention_rate": baseline_rate,
        "minimum_detectable_effect_percentage_points": minimum_detectable_effect_percentage_points,
        "significance_alpha": 0.05,
        "target_power": 0.80,
        "recommended_treatment": None,
        "recommended_control": None,
        "current_treatment": treatment_assigned,
        "current_control": control_assigned,
        "status": "assumption_required" if baseline_rate is None else "assumption_invalid",
        "note": "Approximate normal-theory planning target for a two-sided retention-proportion test; not a guarantee of power.",
    }
    if baseline_rate is None:
        return plan
    effect = minimum_detectable_effect_percentage_points / 100
    treatment_rate = baseline_rate + effect
    if not 0 < baseline_rate < 1 or not 0 < treatment_rate < 1 or not 0 < effect < 1:
        return plan

    treatment_to_control = (100 - control_percentage) / control_percentage
    pooled_rate = (baseline_rate + treatment_rate) / 2
    numerator = (
        _Z_95 * sqrt(pooled_rate * (1 - pooled_rate) * (1 + 1 / treatment_to_control))
        + _Z_80_POWER * sqrt(
            baseline_rate * (1 - baseline_rate)
            + treatment_rate * (1 - treatment_rate) / treatment_to_control
        )
    )
    recommended_control = ceil(numerator**2 / effect**2)
    recommended_treatment = ceil(recommended_control * treatment_to_control)
    plan.update({
        "recommended_treatment": recommended_treatment,
        "recommended_control": recommended_control,
        "status": (
            "target_reached"
            if treatment_assigned >= recommended_treatment and control_assigned >= recommended_control
            else "below_target"
        ),
    })
    return plan


def new_randomization_seed() -> str:
    return secrets.token_hex(32)


def deterministic_assignment_bucket(seed: str, customer_id: uuid.UUID) -> int:
    digest = hmac.new(
        bytes.fromhex(seed),
        str(customer_id).encode("ascii"),
        hashlib.sha256,
    ).digest()
    return int.from_bytes(digest[:8], "big") % 10_000


def experiment_report(
    db: Session,
    experiment: CampaignExperiment,
    campaign_status: str,
    *,
    assumed_control_retention_rate: float | None = None,
    minimum_detectable_effect_percentage_points: float = 10.0,
) -> dict:
    assignments = db.scalars(
        select(CampaignExperimentAssignment).where(
            CampaignExperimentAssignment.organization_id == experiment.organization_id,
            CampaignExperimentAssignment.campaign_id == experiment.campaign_id,
        ).order_by(CampaignExperimentAssignment.assigned_at, CampaignExperimentAssignment.id)
    ).all()
    assignment_groups = {
        "treatment": [row for row in assignments if row.variant == "treatment"],
        "control": [row for row in assignments if row.variant == "control"],
    }

    unavailable_reason = None
    coverage_through = (
        as_utc(experiment.transaction_data_complete_through)
        if experiment.transaction_data_complete_through
        else None
    )
    if not assignments:
        unavailable_reason = "No customers have been assigned to this experiment."
    elif campaign_status != "completed":
        unavailable_reason = "Complete the campaign before reporting experiment outcomes."
    elif coverage_through is None:
        unavailable_reason = "Complete transaction and refund data coverage has not been attested."
    else:
        max_outcome_end = max(
            as_utc(row.assigned_at) + timedelta(days=experiment.outcome_window_days)
            for row in assignments
        )
        if max_outcome_end > datetime.now(UTC):
            unavailable_reason = "The full outcome window has not elapsed for every assignment."
        elif coverage_through < max_outcome_end:
            unavailable_reason = "Attested transaction data does not cover every assignment outcome window."
        elif db.scalar(
            select(CampaignRecipient.id).where(
                CampaignRecipient.organization_id == experiment.organization_id,
                CampaignRecipient.campaign_id == experiment.campaign_id,
                CampaignRecipient.status.in_(("queued", "sending")),
            ).limit(1)
        ) is not None:
            unavailable_reason = "Campaign treatment delivery still has unresolved recipients."
        elif not assignment_groups["treatment"] or not assignment_groups["control"]:
            unavailable_reason = "Both treatment and control assignments are required."

    outcome_rows: dict[str, dict] = {
        variant: {
            "assigned": len(rows),
            "retained": None,
            "retention_rate": None,
            "net_revenue_cents": None,
            "average_net_revenue_cents": None,
        }
        for variant, rows in assignment_groups.items()
    }
    retention_lift = None
    statistics = None
    incremental_revenue = None
    revenue_currency = None
    revenue_unavailable_reason = None

    if unavailable_reason is None:
        customer_ids = [row.customer_id for row in assignments]
        start = min(as_utc(row.assigned_at) for row in assignments)
        end = max(
            as_utc(row.assigned_at) + timedelta(days=experiment.outcome_window_days)
            for row in assignments
        )
        transactions = db.scalars(
            select(Transaction).where(
                Transaction.organization_id == experiment.organization_id,
                Transaction.customer_id.in_(customer_ids),
                Transaction.status.in_(SUCCESSFUL_TRANSACTION_STATUSES),
                Transaction.purchase_at >= start,
                Transaction.purchase_at < end,
            )
        ).all()
        transactions_by_customer: dict[uuid.UUID, list[Transaction]] = defaultdict(list)
        for transaction in transactions:
            transactions_by_customer[transaction.customer_id].append(transaction)

        net_revenue_by_customer: dict[uuid.UUID, int] = {}
        currency_set: set[str] = set()
        for assignment in assignments:
            window_start = as_utc(assignment.assigned_at)
            window_end = window_start + timedelta(days=experiment.outcome_window_days)
            net_revenue = 0
            for transaction in transactions_by_customer[assignment.customer_id]:
                purchase_at = as_utc(transaction.purchase_at)
                if window_start <= purchase_at < window_end:
                    net_amount = max(transaction.amount_cents - transaction.refunded_cents, 0)
                    if net_amount:
                        net_revenue += net_amount
                        currency_set.add(transaction.currency)
            net_revenue_by_customer[assignment.customer_id] = net_revenue

        for variant, rows in assignment_groups.items():
            retained = sum(net_revenue_by_customer[row.customer_id] > 0 for row in rows)
            net_revenue = sum(net_revenue_by_customer[row.customer_id] for row in rows)
            outcome_rows[variant] = {
                "assigned": len(rows),
                "retained": retained,
                "retention_rate": round(retained / len(rows), 4),
                "net_revenue_cents": net_revenue,
                "average_net_revenue_cents": round(net_revenue / len(rows), 2),
            }

        treatment = outcome_rows["treatment"]
        control = outcome_rows["control"]
        retention_lift = round(
            (treatment["retained"] / treatment["assigned"]
             - control["retained"] / control["assigned"]) * 100,
            2,
        )
        statistics = retention_statistics(
            treatment["retained"], treatment["assigned"],
            control["retained"], control["assigned"],
        )

        if len(currency_set) > 1:
            revenue_unavailable_reason = (
                "Transactions in the outcome windows use multiple currencies; no conversion is applied."
            )
            for variant in outcome_rows:
                outcome_rows[variant]["net_revenue_cents"] = None
                outcome_rows[variant]["average_net_revenue_cents"] = None
        else:
            revenue_currency = next(iter(currency_set), None)
            if revenue_currency is None:
                revenue_currency = db.scalar(
                    select(Organization.default_currency).where(
                        Organization.id == experiment.organization_id,
                    )
                )
            treatment_average = Decimal(treatment["net_revenue_cents"]) / treatment["assigned"]
            control_average = Decimal(control["net_revenue_cents"]) / control["assigned"]
            incremental_revenue = int(
                ((treatment_average - control_average) * treatment["assigned"]).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

    return {
        "campaign_id": experiment.campaign_id,
        "experiment_id": experiment.id,
        "control_percentage": experiment.control_percentage,
        "outcome_window_days": experiment.outcome_window_days,
        "outcome_data_available": unavailable_reason is None,
        "outcome_unavailable_reason": unavailable_reason,
        "revenue_currency": revenue_currency,
        "revenue_lift_unavailable_reason": revenue_unavailable_reason,
        "treatment": outcome_rows["treatment"],
        "control": outcome_rows["control"],
        "retention_statistics": statistics,
        "retention_sample_size_plan": retention_sample_size_plan(
            assumed_control_retention_rate,
            minimum_detectable_effect_percentage_points,
            experiment.control_percentage,
            len(assignment_groups["treatment"]),
            len(assignment_groups["control"]),
        ),
        "incremental_retention_lift_percentage_points": retention_lift,
        "incremental_revenue_cents": incremental_revenue,
        "incremental_revenue_note": (
            "Intention-to-treat difference in mean successful net transaction revenue within the "
            "fixed post-assignment outcome window, multiplied by treatment assignments. It is separate "
            "from offer-attributed revenue and is reported only after complete transaction/refund "
            "coverage is attested and both randomized arms have completed follow-up."
        ),
    }
