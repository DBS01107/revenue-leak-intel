from app.main import demo_result

def test_demo_finds_only_discount_policy_discrepancy():
    result = demo_result()
    assert result["summary"]["sales_lines_processed"] == 3
    assert result["summary"]["findings_count"] == 1
    finding = result["findings"][0]
    assert finding["finding_id"] == "DISC-L-1001"
    assert finding["potential_difference"] == "5000.00"
    assert finding["expected_net_revenue"] == "45000.00"
    assert finding["recorded_net_revenue"] == "40000.00"
    assert len(finding["evidence"]) == 2
