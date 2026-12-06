import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole, Organization
from app.models.business import (
    Campaign,
    CampaignDeliveryAttempt,
    CampaignExperiment,
    CampaignExperimentAssignment,
    CampaignRecipient,
    Customer,
    CustomerChannelSubscription,
    Segment,
    SegmentMembership,
)
from app.schemas.campaign import (
    CampaignCreate,
    CampaignExperimentAssignmentRead,
    CampaignExperimentCreate,
    CampaignExperimentRead,
    CampaignExperimentReport,
    CampaignOutcomeCoverage,
    CampaignRead,
    CampaignUpdate,
)
from app.services.campaign_delivery import (
    CampaignDeliveryDisabled,
    deliver_campaign_batch,
    mailpit_campaign_delivery_enabled,
)
from app.services.customer_consent import as_utc, marketing_email_suppression_reason
from app.services.notification_delivery import add_member_notifications, send_notification_emails
from app.services.campaign_attribution import campaign_offer_attribution
from app.services.campaign_experiments import (
    deterministic_assignment_bucket,
    experiment_report,
    new_randomization_seed,
)

router = APIRouter(prefix="/organizations/{organization_id}/campaigns", tags=["campaigns"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))


def _get_campaign(db, organization_id, campaign_id):
    campaign = db.scalar(select(Campaign).where(Campaign.organization_id == organization_id, Campaign.id == campaign_id))
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    return campaign


def _get_experiment(db, organization_id, campaign_id):
    experiment = db.scalar(select(CampaignExperiment).where(
        CampaignExperiment.organization_id == organization_id,
        CampaignExperiment.campaign_id == campaign_id,
    ))
    if experiment is None:
        raise HTTPException(404, "Campaign experiment not found")
    return experiment


def _read(campaign):
    value = CampaignRead.model_validate(campaign)
    if value.status == "running":
        value.status = "active"
    value.delivery_enabled = (
        campaign.channel == "email"
        and campaign.status == "running"
        and mailpit_campaign_delivery_enabled()
    )
    return value


@router.get("", response_model=list[CampaignRead])
def list_campaigns(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, campaign_status: str | None = Query(default=None, alias="status", pattern="^(draft|scheduled|active|completed|cancelled)$"), limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    del membership
    query = select(Campaign).where(Campaign.organization_id == organization_id)
    if campaign_status:
        query = query.where(Campaign.status == ("running" if campaign_status == "active" else campaign_status))
    return [_read(campaign) for campaign in db.scalars(query.order_by(Campaign.created_at.desc()).limit(limit).offset(offset)).all()]


@router.post("", response_model=CampaignRead, status_code=status.HTTP_201_CREATED)
def create_campaign(organization_id: uuid.UUID, body: CampaignCreate, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    segment = db.scalar(select(Segment).where(Segment.organization_id == organization_id, Segment.id == body.segment_id))
    if segment is None:
        raise HTTPException(404, "Segment not found")
    campaign = Campaign(organization_id=organization_id, segment_id=segment.id, name=body.name.strip(), objective=body.objective.strip(), channel=body.channel, status="scheduled" if body.starts_at and body.starts_at > datetime.now(UTC) else "draft", starts_at=body.starts_at, ends_at=body.ends_at, created_by_id=user.id)
    db.add(campaign)
    db.flush()
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="campaign.created", target_type="campaign", target_id=str(campaign.id), safe_metadata={"channel": body.channel, "segment_id": str(segment.id)}))
    db.commit()
    db.refresh(campaign)
    return _read(campaign)


@router.get("/{campaign_id}", response_model=CampaignRead)
def get_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    return _read(_get_campaign(db, organization_id, campaign_id))


@router.patch("/{campaign_id}", response_model=CampaignRead)
def update_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, body: CampaignUpdate, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    if campaign.status not in {"draft", "scheduled"}:
        raise HTTPException(409, "Only draft or scheduled campaigns can be edited")
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(campaign, key, value.strip() if key in {"name", "objective"} and value is not None else value)
    if campaign.starts_at and campaign.ends_at and campaign.ends_at <= campaign.starts_at:
        raise HTTPException(422, "ends_at must be after starts_at")
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="campaign.updated", target_type="campaign", target_id=str(campaign.id), safe_metadata={"fields": sorted(body.model_fields_set)}))
    db.commit()
    db.refresh(campaign)
    return _read(campaign)


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    if campaign.status not in {"draft", "cancelled"}:
        raise HTTPException(409, "Only draft or cancelled campaigns can be deleted")
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="campaign.deleted", target_type="campaign", target_id=str(campaign.id), safe_metadata={}))
    db.delete(campaign)
    db.commit()


@router.post("/{campaign_id}/launch")
def launch_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = db.scalar(select(Campaign).where(
        Campaign.organization_id == organization_id,
        Campaign.id == campaign_id,
    ).with_for_update())
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    if campaign.status not in {"draft", "scheduled"}:
        raise HTTPException(409, "Campaign is not launchable")
    if campaign.starts_at and campaign.starts_at > datetime.now(UTC):
        raise HTTPException(409, "Campaign is scheduled for a future time")
    if campaign.ends_at and campaign.ends_at <= datetime.now(UTC):
        raise HTTPException(409, "Campaign end time has passed")
    segment = db.scalar(select(Segment.id).where(
        Segment.organization_id == organization_id,
        Segment.id == campaign.segment_id,
    ))
    if segment is None:
        raise HTTPException(409, "The campaign audience is unavailable in this organization")
    experiment = db.scalar(select(CampaignExperiment).where(
        CampaignExperiment.organization_id == organization_id,
        CampaignExperiment.campaign_id == campaign.id,
    ))
    if experiment is not None and campaign.channel != "email":
        raise HTTPException(409, "Randomized campaign experiments require an email campaign")
    customers = db.scalars(
        select(SegmentMembership.customer_id)
        .join(
            Customer,
            and_(
                Customer.organization_id == SegmentMembership.organization_id,
                Customer.id == SegmentMembership.customer_id,
            ),
        )
        .where(
            SegmentMembership.organization_id == organization_id,
            SegmentMembership.segment_id == campaign.segment_id,
            SegmentMembership.exited_at.is_(None),
        )
        .distinct()
    ).all()
    if not customers:
        raise HTTPException(409, "Refresh the selected segment and ensure it has members before launch")
    existing = set(db.scalars(select(CampaignRecipient.customer_id).where(CampaignRecipient.organization_id == organization_id, CampaignRecipient.campaign_id == campaign.id)).all())
    new_customer_ids = [customer_id for customer_id in customers if customer_id not in existing]
    existing_assignments = set(db.scalars(select(CampaignExperimentAssignment.customer_id).where(
        CampaignExperimentAssignment.organization_id == organization_id,
        CampaignExperimentAssignment.campaign_id == campaign.id,
    )).all()) if experiment is not None else ()
    if experiment is not None:
        new_customer_ids = [customer_id for customer_id in new_customer_ids if customer_id not in existing_assignments]
    customer_rows = db.execute(
        select(Customer, CustomerChannelSubscription)
        .outerjoin(
            CustomerChannelSubscription,
            and_(
                CustomerChannelSubscription.organization_id == Customer.organization_id,
                CustomerChannelSubscription.customer_id == Customer.id,
                CustomerChannelSubscription.channel == "email",
                CustomerChannelSubscription.purpose == "marketing",
            ),
        )
        .where(
            Customer.organization_id == organization_id,
            Customer.id.in_(new_customer_ids),
        )
    ).all() if new_customer_ids else []
    customer_subscriptions = {
        customer.id: (customer, subscription)
        for customer, subscription in customer_rows
    }

    recipients = []
    assignments = []
    excluded = 0
    assigned_at = datetime.now(UTC)
    for customer_id in new_customer_ids:
        pair = customer_subscriptions.get(customer_id)
        if pair is None:
            if experiment is not None:
                excluded += 1
            continue
        customer, subscription = pair
        suppression_reason = (
            marketing_email_suppression_reason(customer, subscription)
            if campaign.channel == "email"
            else None
        )
        if experiment is not None:
            if suppression_reason:
                excluded += 1
                continue
            bucket = deterministic_assignment_bucket(experiment.randomization_seed, customer_id)
            variant = (
                "control"
                if bucket < experiment.control_percentage * 100
                else "treatment"
            )
            assignments.append(CampaignExperimentAssignment(
                organization_id=organization_id,
                campaign_id=campaign.id,
                customer_id=customer_id,
                variant=variant,
                assignment_bucket=bucket,
                assigned_at=assigned_at,
            ))
            if variant == "treatment":
                recipients.append(CampaignRecipient(
                    organization_id=organization_id,
                    campaign_id=campaign.id,
                    customer_id=customer_id,
                    status="queued",
                    idempotency_key=f"{campaign.id}:{customer_id}",
                ))
            continue
        recipients.append(CampaignRecipient(
            organization_id=organization_id,
            campaign_id=campaign.id,
            customer_id=customer_id,
            status="suppressed" if suppression_reason else "queued",
            suppression_reason=suppression_reason,
            idempotency_key=f"{campaign.id}:{customer_id}",
        ))
    db.add_all(recipients)
    db.add_all(assignments)
    campaign.status = "running"
    queued = sum(recipient.status == "queued" for recipient in recipients)
    excluded += sum(recipient.status == "suppressed" for recipient in recipients)
    audit_metadata = {"queued": queued, "excluded": excluded, "delivery": "manual_queue"}
    if experiment is not None:
        audit_metadata.update({
            "treatment_assigned": sum(row.variant == "treatment" for row in assignments),
            "control_assigned": sum(row.variant == "control" for row in assignments),
        })
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="campaign.launched", target_type="campaign", target_id=str(campaign.id), safe_metadata=audit_metadata))
    db.commit()
    emails = add_member_notifications(
        db,
        organization_id,
        "system_events",
        "Campaign launched",
        f"{campaign.name} was launched with {queued} eligible recipients queued.",
    )
    db.commit()
    send_notification_emails(emails)
    result = {
        "campaign_id": str(campaign.id),
        "status": "active",
        "queued": queued,
        "eligible": queued,
        "excluded": excluded,
        "delivery_confirmed": False,
    }
    if experiment is not None:
        result["treatment_assigned"] = sum(row.variant == "treatment" for row in assignments)
        result["control_assigned"] = sum(row.variant == "control" for row in assignments)
    return result


@router.post("/{campaign_id}/complete")
def complete_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    if campaign.status != "running":
        raise HTTPException(409, "Only running campaigns can be completed")
    campaign.status = "completed"
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="campaign.completed",
        target_type="campaign",
        target_id=str(campaign.id),
        safe_metadata={"campaign_name": campaign.name},
    ))
    db.commit()
    emails = add_member_notifications(
        db,
        organization_id,
        "campaign_completed",
        "Campaign completed",
        f"{campaign.name} has been marked complete.",
    )
    db.commit()
    send_notification_emails(emails)
    db.refresh(campaign)
    return _read(campaign)


@router.post("/{campaign_id}/deliver")
def deliver_campaign(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
    max_recipients: int = Query(default=5, ge=1, le=10),
):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    if campaign.channel != "email":
        raise HTTPException(409, "Only email campaigns can be delivered")
    if campaign.status != "running":
        raise HTTPException(409, "Only running campaigns can be delivered")
    try:
        result = deliver_campaign_batch(
            db,
            organization_id,
            campaign_id,
            max_recipients=max_recipients,
        )
    except CampaignDeliveryDisabled:
        raise HTTPException(503, "Campaign email delivery is disabled or not configured for local Mailpit") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="campaign.delivery_batch_processed",
        target_type="campaign",
        target_id=str(campaign_id),
        safe_metadata={
            "attempted": result["attempted"],
            "accepted_by_smtp": result["accepted_by_smtp"],
            "suppressed": result["suppressed"],
            "failed": result["failed"],
            "retry_scheduled": result["retry_scheduled"],
        },
    ))
    db.commit()
    return {"campaign_id": str(campaign_id), **result}


@router.post("/{campaign_id}/cancel")
def cancel_campaign(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    if campaign.status not in {"draft", "scheduled", "running"}:
        raise HTTPException(409, "Only draft, scheduled, or running campaigns can be cancelled")
    campaign.status = "cancelled"
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="campaign.cancelled",
        target_type="campaign",
        target_id=str(campaign.id),
        safe_metadata={"campaign_name": campaign.name},
    ))
    db.commit()
    emails = add_member_notifications(
        db,
        organization_id,
        "system_events",
        "Campaign cancelled",
        f"{campaign.name} was cancelled.",
    )
    db.commit()
    send_notification_emails(emails)
    db.refresh(campaign)
    return _read(campaign)


@router.get("/{campaign_id}/analytics")
def campaign_analytics(organization_id: uuid.UUID, campaign_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    counts = dict(db.execute(select(CampaignRecipient.status, func.count(CampaignRecipient.id)).where(CampaignRecipient.organization_id == organization_id, CampaignRecipient.campaign_id == campaign.id).group_by(CampaignRecipient.status)).all())
    target = sum(counts.values())
    excluded = counts.get("suppressed", 0)
    suppression_counts = dict(db.execute(
        select(CampaignRecipient.suppression_reason, func.count(CampaignRecipient.id))
        .where(
            CampaignRecipient.organization_id == organization_id,
            CampaignRecipient.campaign_id == campaign.id,
            CampaignRecipient.status == "suppressed",
            CampaignRecipient.suppression_reason.is_not(None),
        )
        .group_by(CampaignRecipient.suppression_reason)
    ).all())
    attempt_counts = dict(db.execute(
        select(CampaignDeliveryAttempt.outcome, func.count(CampaignDeliveryAttempt.id))
        .join(
            CampaignRecipient,
            and_(
                CampaignRecipient.organization_id == CampaignDeliveryAttempt.organization_id,
                CampaignRecipient.id == CampaignDeliveryAttempt.campaign_recipient_id,
            ),
        )
        .where(
            CampaignDeliveryAttempt.organization_id == organization_id,
            CampaignRecipient.organization_id == organization_id,
            CampaignRecipient.campaign_id == campaign.id,
        )
        .group_by(CampaignDeliveryAttempt.outcome)
    ).all())
    delivery_enabled = campaign.channel == "email" and campaign.status == "running" and mailpit_campaign_delivery_enabled()
    conversions = counts.get("responded", 0) + counts.get("redeemed", 0)
    attribution = campaign_offer_attribution(db, organization_id, campaign.id)
    experiment = db.scalar(select(CampaignExperiment).where(
        CampaignExperiment.organization_id == organization_id,
        CampaignExperiment.campaign_id == campaign.id,
    ))
    experiment_metrics = (
        experiment_report(db, experiment, campaign.status)
        if experiment is not None
        else None
    )
    revenue_currency = db.scalar(
        select(Organization.default_currency).where(Organization.id == organization_id)
    )
    return {
        "campaign_id": str(campaign.id),
        "targeted": target,
        "eligible": target - excluded,
        "excluded": excluded,
        "suppressed_by_reason": suppression_counts,
        "delivery_enabled": delivery_enabled,
        "delivery_mode": "mailpit" if delivery_enabled else "disabled",
        "delivery_attempts": sum(attempt_counts.values()),
        "delivery_attempts_by_outcome": attempt_counts,
        "queued": counts.get("queued", 0),
        "sending": counts.get("sending", 0),
        "accepted": counts.get("accepted", 0),
        "sent": counts.get("sent", 0),
        "delivered": counts.get("delivered", 0),
        "bounced": counts.get("bounced", 0),
        "failed": counts.get("failed", 0),
        "responded": counts.get("responded", 0),
        "redeemed": counts.get("redeemed", 0),
        "conversion_rate": conversions / target if target else None,
        **attribution,
        "experiment": experiment_metrics,
        "experiment_incremental_retention_lift_percentage_points": (
            experiment_metrics["incremental_retention_lift_percentage_points"]
            if experiment_metrics is not None
            else None
        ),
        "experiment_incremental_revenue_cents": (
            experiment_metrics["incremental_revenue_cents"]
            if experiment_metrics is not None
            else None
        ),
        "revenue_currency": revenue_currency,
    }


@router.post(
    "/{campaign_id}/experiment",
    response_model=CampaignExperimentRead,
    status_code=status.HTTP_201_CREATED,
)
def create_campaign_experiment(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    body: CampaignExperimentCreate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> CampaignExperiment:
    del membership
    campaign = db.scalar(select(Campaign).where(
        Campaign.organization_id == organization_id,
        Campaign.id == campaign_id,
    ).with_for_update())
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    if campaign.status not in {"draft", "scheduled"}:
        raise HTTPException(409, "Experiments can only be configured before campaign launch")
    if campaign.channel != "email":
        raise HTTPException(409, "Randomized campaign experiments require an email campaign")
    if db.scalar(select(CampaignExperiment.id).where(
        CampaignExperiment.organization_id == organization_id,
        CampaignExperiment.campaign_id == campaign_id,
    )) is not None:
        raise HTTPException(409, "A campaign experiment already exists")

    experiment = CampaignExperiment(
        organization_id=organization_id,
        campaign_id=campaign.id,
        control_percentage=body.control_percentage,
        outcome_window_days=body.outcome_window_days,
        randomization_seed=new_randomization_seed(),
    )
    db.add(experiment)
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="campaign.experiment_created",
        target_type="campaign",
        target_id=str(campaign.id),
        safe_metadata={
            "control_percentage": body.control_percentage,
            "outcome_window_days": body.outcome_window_days,
        },
    ))
    db.commit()
    db.refresh(experiment)
    return experiment


@router.get(
    "/{campaign_id}/experiment",
    response_model=CampaignExperimentRead,
)
def get_campaign_experiment(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
) -> CampaignExperiment:
    del membership
    _get_campaign(db, organization_id, campaign_id)
    return _get_experiment(db, organization_id, campaign_id)


@router.get(
    "/{campaign_id}/experiment/assignments",
    response_model=list[CampaignExperimentAssignmentRead],
)
def list_campaign_experiment_assignments(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    variant: str | None = Query(default=None, pattern="^(treatment|control)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[CampaignExperimentAssignment]:
    del membership
    _get_campaign(db, organization_id, campaign_id)
    _get_experiment(db, organization_id, campaign_id)
    query = select(CampaignExperimentAssignment).where(
        CampaignExperimentAssignment.organization_id == organization_id,
        CampaignExperimentAssignment.campaign_id == campaign_id,
    )
    if variant:
        query = query.where(CampaignExperimentAssignment.variant == variant)
    return db.scalars(
        query.order_by(CampaignExperimentAssignment.assigned_at, CampaignExperimentAssignment.id)
        .limit(limit)
        .offset(offset)
    ).all()


@router.get(
    "/{campaign_id}/experiment/report",
    response_model=CampaignExperimentReport,
)
def get_campaign_experiment_report(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    assumed_control_retention_rate: float | None = Query(default=None, ge=0.01, le=0.99),
    minimum_detectable_effect_percentage_points: float = Query(default=10.0, gt=0, le=50),
) -> dict:
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    return experiment_report(
        db,
        _get_experiment(db, organization_id, campaign_id),
        campaign.status,
        assumed_control_retention_rate=assumed_control_retention_rate,
        minimum_detectable_effect_percentage_points=minimum_detectable_effect_percentage_points,
    )


@router.post(
    "/{campaign_id}/experiment/outcome-coverage",
    response_model=CampaignExperimentRead,
)
def attest_campaign_experiment_outcome_coverage(
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    body: CampaignOutcomeCoverage,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> CampaignExperiment:
    del membership
    campaign = _get_campaign(db, organization_id, campaign_id)
    experiment = _get_experiment(db, organization_id, campaign_id)
    if campaign.status != "completed":
        raise HTTPException(409, "Complete the campaign before attesting outcome coverage")
    assignments = db.scalars(select(CampaignExperimentAssignment).where(
        CampaignExperimentAssignment.organization_id == organization_id,
        CampaignExperimentAssignment.campaign_id == campaign_id,
    )).all()
    if not assignments:
        raise HTTPException(409, "The experiment has no customer assignments")
    complete_through = body.complete_through.astimezone(UTC)
    now = datetime.now(UTC)
    if complete_through > now:
        raise HTTPException(422, "complete_through cannot be in the future")
    required_through = max(
        (
            as_utc(assignment.assigned_at)
            + timedelta(days=experiment.outcome_window_days)
            for assignment in assignments
        ),
    )
    if required_through > now or complete_through < required_through:
        raise HTTPException(
            409,
            "Outcome coverage must extend through the completed outcome window for every assignment",
        )
    if db.scalar(select(CampaignRecipient.id).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status.in_(("queued", "sending")),
    ).limit(1)) is not None:
        raise HTTPException(409, "Campaign treatment delivery still has unresolved recipients")
    previous_coverage = (
        as_utc(experiment.transaction_data_complete_through)
        if experiment.transaction_data_complete_through
        else None
    )
    if previous_coverage and complete_through < previous_coverage:
        raise HTTPException(409, "Outcome data coverage cannot be moved backwards")

    experiment.transaction_data_complete_through = complete_through
    experiment.transaction_data_source = body.source.strip()
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="campaign.experiment_outcome_coverage_attested",
        target_type="campaign",
        target_id=str(campaign_id),
        safe_metadata={
            "complete_through": complete_through.isoformat(),
            "source": experiment.transaction_data_source,
        },
    ))
    db.commit()
    db.refresh(experiment)
    return experiment
