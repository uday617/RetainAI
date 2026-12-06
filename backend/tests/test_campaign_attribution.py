from app.services.campaign_attribution import calculate_offer_attribution


def test_offer_attribution_uses_net_successful_revenue_and_excludes_ambiguity():
    rows = [
        ("succeeded", 5000, 0, 1),
        ("partially_refunded", 8000, 3000, 1),
        ("succeeded", 10000, 0, 2),
        ("failed", 7000, 0, 1),
        ("refunded", 4000, 4000, 1),
    ]

    result = calculate_offer_attribution(rows)

    assert result["offer_attributed_revenue_cents"] == 10000
    assert result["offer_attributed_transaction_count"] == 2
    assert result["ambiguous_transactions_excluded"] == 1
    assert result["incremental_revenue_cents"] is None


def test_offer_attribution_reports_zero_for_no_linked_redemptions():
    result = calculate_offer_attribution([])

    assert result["offer_attributed_revenue_cents"] == 0
    assert result["offer_attributed_transaction_count"] == 0
    assert result["ambiguous_transactions_excluded"] == 0
    assert result["incremental_revenue_cents"] is None
