import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    objective: str = Field(min_length=1, max_length=500)
    segment_id: uuid.UUID
    channel: Literal["manual", "email", "in_app"] = "manual"
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    objective: str | None = Field(default=None, min_length=1, max_length=500)
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class CampaignRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    segment_id: uuid.UUID | None
    name: str
    objective: str
    channel: str
    status: str
    delivery_enabled: bool = False
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime


class CampaignExperimentCreate(BaseModel):
    control_percentage: int = Field(default=10, ge=1, le=50)
    outcome_window_days: int = Field(default=30, ge=1, le=365)


class CampaignExperimentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    campaign_id: uuid.UUID
    control_percentage: int
    outcome_window_days: int
    transaction_data_complete_through: datetime | None
    transaction_data_source: str | None
    created_at: datetime


class CampaignExperimentAssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    campaign_id: uuid.UUID
    customer_id: uuid.UUID
    variant: Literal["treatment", "control"]
    assignment_bucket: int
    assigned_at: datetime


class CampaignOutcomeCoverage(BaseModel):
    complete_through: datetime
    source: str = Field(min_length=3, max_length=120)

    @model_validator(mode="after")
    def require_timezone(self):
        if self.complete_through.tzinfo is None or self.complete_through.utcoffset() is None:
            raise ValueError("complete_through must include a timezone")
        if len(self.source.strip()) < 3:
            raise ValueError("source must contain at least three non-whitespace characters")
        return self


class CampaignExperimentArmReport(BaseModel):
    assigned: int
    retained: int | None
    retention_rate: float | None
    net_revenue_cents: int | None
    average_net_revenue_cents: float | None


class CampaignRetentionStatistics(BaseModel):
    method: str
    confidence_level: float
    difference_percentage_points: float
    confidence_interval_lower_percentage_points: float
    confidence_interval_upper_percentage_points: float
    significance_alpha: float
    p_value: float | None
    significance_status: Literal["significant", "not_significant", "insufficient_expected_counts"]
    minimum_expected_cell_count: float
    note: str


class CampaignRetentionSampleSizePlan(BaseModel):
    assumed_control_retention_rate: float | None
    minimum_detectable_effect_percentage_points: float
    significance_alpha: float
    target_power: float
    recommended_treatment: int | None
    recommended_control: int | None
    current_treatment: int
    current_control: int
    status: Literal["assumption_required", "assumption_invalid", "below_target", "target_reached"]
    note: str


class CampaignExperimentReport(BaseModel):
    campaign_id: uuid.UUID
    experiment_id: uuid.UUID
    control_percentage: int
    outcome_window_days: int
    outcome_data_available: bool
    outcome_unavailable_reason: str | None
    revenue_currency: str | None
    revenue_lift_unavailable_reason: str | None
    treatment: CampaignExperimentArmReport
    control: CampaignExperimentArmReport
    retention_statistics: CampaignRetentionStatistics | None
    retention_sample_size_plan: CampaignRetentionSampleSizePlan
    incremental_retention_lift_percentage_points: float | None
    incremental_revenue_cents: int | None
    incremental_revenue_note: str

