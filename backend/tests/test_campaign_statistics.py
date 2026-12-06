from app.services.campaign_experiments import retention_sample_size_plan, retention_statistics


def test_retention_statistics_reports_interval_and_valid_score_test():
    result = retention_statistics(50, 100, 30, 100)

    assert result["difference_percentage_points"] == 20
    assert result["confidence_interval_lower_percentage_points"] > 0
    assert result["confidence_interval_upper_percentage_points"] < 40
    assert result["significance_status"] == "significant"
    assert result["p_value"] is not None and result["p_value"] < 0.05
    assert result["minimum_expected_cell_count"] >= 5


def test_retention_statistics_withholds_significance_for_small_expected_cells():
    result = retention_statistics(1, 10, 2, 10)

    assert result["confidence_interval_lower_percentage_points"] < result["difference_percentage_points"]
    assert result["confidence_interval_upper_percentage_points"] > result["difference_percentage_points"]
    assert result["significance_status"] == "insufficient_expected_counts"
    assert result["p_value"] is None


def test_sample_size_plan_requires_baseline_assumption_and_respects_allocation():
    pending = retention_sample_size_plan(None, 10, 20, 40, 10)
    assert pending["status"] == "assumption_required"
    assert pending["recommended_treatment"] is None
    assert pending["recommended_control"] is None

    plan = retention_sample_size_plan(0.4, 10, 20, 40, 10)
    assert plan["status"] == "below_target"
    assert plan["recommended_treatment"] > plan["recommended_control"]
    assert plan["recommended_control"] > 0


def test_sample_size_plan_rejects_impossible_effect_assumption():
    plan = retention_sample_size_plan(0.95, 10, 20, 100, 25)
    assert plan["status"] == "assumption_invalid"
    assert plan["recommended_treatment"] is None
