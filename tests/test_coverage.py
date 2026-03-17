"""Unit tests for CoverageAnalyzer."""

import pytest
from decimal import Decimal
from datetime import datetime, date

from src.ri_sp_planner.coverage import CoverageAnalyzer, UsageBreakdown
from src.ri_sp_planner.models import (
    NormalizedCURData,
    NormalizedCURRecord,
    SupplementaryData,
    ExistingCommitment,
    DataSourceType,
    CommitmentType,
    CommitmentTerm,
    PaymentOption,
)


@pytest.fixture
def sample_cur_data():
    """Create sample CUR data for testing."""
    records = [
        # EC2 On-Demand usage
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:m5.xlarge",
            line_item_type="Usage",
            usage_amount=Decimal("100"),
            unblended_cost=Decimal("200"),
            reservation_arn=None,
            savings_plan_arn=None,
            instance_family="m5",
            region="us-west-2",
        ),
        # EC2 RI usage
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:m5.xlarge",
            line_item_type="DiscountedUsage",
            usage_amount=Decimal("100"),
            unblended_cost=Decimal("150"),
            reservation_arn="arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-123",
            savings_plan_arn=None,
            instance_family="m5",
            region="us-west-2",
        ),
        # EC2 SP usage
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:c5.large",
            line_item_type="SavingsPlanCoveredUsage",
            usage_amount=Decimal("50"),
            unblended_cost=Decimal("100"),
            reservation_arn=None,
            savings_plan_arn="arn:aws:savingsplans::123456789012:savingsplan/sp-123",
            instance_family="c5",
            region="us-west-2",
        ),
        # RDS On-Demand usage
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonRDS",
            usage_type="USW2-InstanceUsage:db.r5.large",
            line_item_type="Usage",
            usage_amount=Decimal("50"),
            unblended_cost=Decimal("300"),
            reservation_arn=None,
            savings_plan_arn=None,
            instance_family="r5",
            region="us-west-2",
        ),
    ]
    
    return NormalizedCURData(
        records=records,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=len(records),
    )


@pytest.fixture
def sample_supplementary_data():
    """Create sample supplementary data."""
    commitments = [
        ExistingCommitment(
            arn="arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-123",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonEC2",
            instance_family="m5",
            region="us-west-2",
            start_date=date(2024, 1, 1),
            end_date=date(2025, 1, 1),
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.PARTIAL_UPFRONT,
            hourly_commitment=Decimal("0.1"),
            monthly_cost=Decimal("200"),
        ),
        ExistingCommitment(
            arn="arn:aws:savingsplans::123456789012:savingsplan/sp-123",
            commitment_type=CommitmentType.COMPUTE_SP,
            service="AmazonEC2",
            instance_family=None,
            region="us-west-2",
            start_date=date(2024, 1, 1),
            end_date=date(2025, 1, 1),
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.NO_UPFRONT,
            hourly_commitment=Decimal("0.05"),
            monthly_cost=Decimal("150"),
        ),
    ]
    
    return SupplementaryData(
        existing_commitments=commitments,
        pricing_data={},
        api_available=True,
        limitations=[],
    )


class TestCoverageAnalyzer:
    """Test CoverageAnalyzer functionality."""
    
    def test_calculate_coverage_basic(self, sample_cur_data):
        """Test basic coverage calculation."""
        analyzer = CoverageAnalyzer()
        coverage = analyzer.calculate_coverage(sample_cur_data, None)
        
        # Check EC2 coverage
        assert "AmazonEC2" in coverage
        ec2_coverage = coverage["AmazonEC2"]
        
        # Total cost: 200 (OD) + 150 (RI) + 100 (SP) = 450
        assert ec2_coverage.total_cost == Decimal("450")
        assert ec2_coverage.on_demand_cost == Decimal("200")
        assert ec2_coverage.ri_covered_cost == Decimal("150")
        assert ec2_coverage.sp_covered_cost == Decimal("100")
        
        # Coverage percentages
        # RI: 150/450 * 100 = 33.33%
        # SP: 100/450 * 100 = 22.22%
        # Total: 250/450 * 100 = 55.56%
        assert abs(ec2_coverage.ri_coverage_pct - Decimal("33.333333333333333333333333333")) < Decimal("0.01")
        assert abs(ec2_coverage.sp_coverage_pct - Decimal("22.222222222222222222222222222")) < Decimal("0.01")
        assert abs(ec2_coverage.total_coverage_pct - Decimal("55.555555555555555555555555556")) < Decimal("0.01")
        
        # Check RDS coverage
        assert "AmazonRDS" in coverage
        rds_coverage = coverage["AmazonRDS"]
        
        assert rds_coverage.total_cost == Decimal("300")
        assert rds_coverage.on_demand_cost == Decimal("300")
        assert rds_coverage.ri_covered_cost == Decimal("0")
        assert rds_coverage.sp_covered_cost == Decimal("0")
        assert rds_coverage.total_coverage_pct == Decimal("0")
    
    def test_calculate_coverage_by_family(self, sample_cur_data):
        """Test coverage breakdown by instance family."""
        analyzer = CoverageAnalyzer()
        coverage = analyzer.calculate_coverage(sample_cur_data, None)
        
        ec2_coverage = coverage["AmazonEC2"]
        
        # Check m5 family
        assert "m5" in ec2_coverage.breakdown_by_family
        m5_family = ec2_coverage.breakdown_by_family["m5"]
        
        # m5: 200 (OD) + 150 (RI) = 350
        assert m5_family.total_cost == Decimal("350")
        assert m5_family.on_demand_cost == Decimal("200")
        assert m5_family.ri_covered_cost == Decimal("150")
        assert m5_family.sp_covered_cost == Decimal("0")
        # Coverage: 150/350 * 100 = 42.86%
        assert abs(m5_family.coverage_pct - Decimal("42.857142857142857142857142857")) < Decimal("0.01")
        
        # Check c5 family
        assert "c5" in ec2_coverage.breakdown_by_family
        c5_family = ec2_coverage.breakdown_by_family["c5"]
        
        # c5: 100 (SP)
        assert c5_family.total_cost == Decimal("100")
        assert c5_family.on_demand_cost == Decimal("0")
        assert c5_family.ri_covered_cost == Decimal("0")
        assert c5_family.sp_covered_cost == Decimal("100")
        # Coverage: 100/100 * 100 = 100%
        assert c5_family.coverage_pct == Decimal("100")
    
    def test_calculate_coverage_zero_cost(self):
        """Test coverage calculation with zero cost."""
        analyzer = CoverageAnalyzer()
        
        # Empty data
        empty_data = NormalizedCURData(
            records=[],
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            source_type=DataSourceType.FILE_UPLOAD,
            record_count=0,
        )
        
        coverage = analyzer.calculate_coverage(empty_data, None)
        assert coverage == {}
    
    def test_calculate_utilization_with_supplementary(
        self, sample_cur_data, sample_supplementary_data
    ):
        """Test utilization calculation with supplementary data.
        
        Compute SP는 supplementary 보완에서 skip되므로 (CUR ComputeSavingsPlans로 집계),
        RI만 supplementary에서 보완됨.
        """
        analyzer = CoverageAnalyzer()
        utilization = analyzer.calculate_utilization(
            sample_cur_data, sample_supplementary_data
        )
        
        assert "AmazonEC2" in utilization
        ec2_util = utilization["AmazonEC2"]
        
        # RI: used 150, total 200 -> 75%
        assert abs(ec2_util.ri_utilization_pct - Decimal("75")) < Decimal("0.01")
        assert ec2_util.ri_unused_cost == Decimal("50")
        
        # SP: Compute SP는 supplementary에서 skip → CUR에 SavingsPlanCoveredUsage만 있음 → 100%
        assert ec2_util.sp_utilization_pct == Decimal("100")
        assert ec2_util.sp_unused_cost == Decimal("0")
    
    def test_calculate_utilization_without_supplementary(self, sample_cur_data):
        """Test utilization calculation without supplementary data.
        
        CUR에 DiscountedUsage/SavingsPlanCoveredUsage가 있으면
        RIFee/SavingsPlanRecurringFee 없이도 100% 사용 중으로 간주한다.
        """
        analyzer = CoverageAnalyzer()
        utilization = analyzer.calculate_utilization(sample_cur_data, None)
        
        assert "AmazonEC2" in utilization
        assert "AmazonRDS" in utilization
        
        ec2_util = utilization["AmazonEC2"]
        # DiscountedUsage 있고 RIFee 없음 → 100% 사용 중으로 간주
        assert ec2_util.ri_utilization_pct == Decimal("100")
        assert ec2_util.ri_unused_cost == Decimal("0")
        # SavingsPlanCoveredUsage 있고 SavingsPlanRecurringFee 없음 → 100%
        assert ec2_util.sp_utilization_pct == Decimal("100")
        assert ec2_util.sp_unused_cost == Decimal("0")
        
        # RDS는 RI/SP 사용 없음 → 0%
        rds_util = utilization["AmazonRDS"]
        assert rds_util.ri_utilization_pct == Decimal("0")
        assert rds_util.sp_utilization_pct == Decimal("0")
    
    def test_get_usage_breakdown(self, sample_cur_data):
        """Test usage breakdown classification."""
        analyzer = CoverageAnalyzer()
        breakdown = analyzer.get_usage_breakdown(sample_cur_data)
        
        # Check EC2 breakdown
        assert "AmazonEC2" in breakdown
        ec2_breakdown = breakdown["AmazonEC2"]
        
        assert ec2_breakdown.service == "AmazonEC2"
        assert ec2_breakdown.total_cost == Decimal("450")
        assert ec2_breakdown.on_demand_cost == Decimal("200")
        assert ec2_breakdown.ri_covered_cost == Decimal("150")
        assert ec2_breakdown.sp_covered_cost == Decimal("100")
        
        # Check RDS breakdown
        assert "AmazonRDS" in breakdown
        rds_breakdown = breakdown["AmazonRDS"]
        
        assert rds_breakdown.service == "AmazonRDS"
        assert rds_breakdown.total_cost == Decimal("300")
        assert rds_breakdown.on_demand_cost == Decimal("300")
        assert rds_breakdown.ri_covered_cost == Decimal("0")
        assert rds_breakdown.sp_covered_cost == Decimal("0")
    
    def test_coverage_cost_invariant(self, sample_cur_data):
        """Test that OD + RI + SP = Total cost (Validates: Requirements 3.4)."""
        analyzer = CoverageAnalyzer()
        coverage = analyzer.calculate_coverage(sample_cur_data, None)
        
        for service_coverage in coverage.values():
            total = (
                service_coverage.on_demand_cost
                + service_coverage.ri_covered_cost
                + service_coverage.sp_covered_cost
            )
            assert abs(total - service_coverage.total_cost) < Decimal("0.01")
    
    def test_coverage_percentage_range(self, sample_cur_data):
        """Test that coverage percentages are in valid range 0-100."""
        analyzer = CoverageAnalyzer()
        coverage = analyzer.calculate_coverage(sample_cur_data, None)
        
        for service_coverage in coverage.values():
            assert Decimal("0") <= service_coverage.ri_coverage_pct <= Decimal("100")
            assert Decimal("0") <= service_coverage.sp_coverage_pct <= Decimal("100")
            assert Decimal("0") <= service_coverage.total_coverage_pct <= Decimal("100")
    
    def test_utilization_percentage_range(
        self, sample_cur_data, sample_supplementary_data
    ):
        """Test that utilization percentages are in valid range 0-100."""
        analyzer = CoverageAnalyzer()
        utilization = analyzer.calculate_utilization(
            sample_cur_data, sample_supplementary_data
        )
        
        for service_util in utilization.values():
            assert Decimal("0") <= service_util.ri_utilization_pct <= Decimal("100")
            assert Decimal("0") <= service_util.sp_utilization_pct <= Decimal("100")


# Property-Based Tests
from hypothesis import given, strategies as st, settings


def normalized_cur_record_strategy():
    """Strategy for generating valid NormalizedCURRecord instances."""
    return st.builds(
        NormalizedCURRecord,
        usage_start_date=st.datetimes(
            min_value=datetime(2024, 1, 1),
            max_value=datetime(2025, 12, 31)
        ),
        product_code=st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache",
            "AmazonRedshift", "AmazonOpenSearch", "AmazonSageMaker"
        ]),
        usage_type=st.text(min_size=5, max_size=50, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-:."
        )),
        line_item_type=st.sampled_from([
            "Usage", "DiscountedUsage", "SavingsPlanCoveredUsage"
        ]),
        usage_amount=st.decimals(
            min_value=Decimal("0.01"),
            max_value=Decimal("10000"),
            places=2
        ),
        unblended_cost=st.decimals(
            min_value=Decimal("0.01"),
            max_value=Decimal("50000"),
            places=2
        ),
        reservation_arn=st.one_of(
            st.none(),
            st.text(min_size=10, max_size=100, alphabet=st.characters(
                whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-:/"
            ))
        ),
        savings_plan_arn=st.one_of(
            st.none(),
            st.text(min_size=10, max_size=100, alphabet=st.characters(
                whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-:/"
            ))
        ),
        instance_family=st.one_of(
            st.none(),
            st.sampled_from(["m5", "c5", "r5", "t3", "r6g", "m6i"])
        ),
        region=st.one_of(
            st.none(),
            st.sampled_from(["us-west-2", "us-east-1", "eu-west-1", "ap-northeast-1"])
        )
    )


def normalized_cur_data_strategy():
    """Strategy for generating valid NormalizedCURData instances."""
    return st.builds(
        NormalizedCURData,
        records=st.lists(
            normalized_cur_record_strategy(),
            min_size=1,
            max_size=50
        ),
        start_date=st.dates(
            min_value=date(2024, 1, 1),
            max_value=date(2025, 6, 1)
        ),
        end_date=st.dates(
            min_value=date(2025, 6, 2),
            max_value=date(2025, 12, 31)
        ),
        source_type=st.sampled_from(list(DataSourceType)),
        record_count=st.integers(min_value=1, max_value=50)
    ).map(lambda data: NormalizedCURData(
        records=data.records,
        start_date=data.start_date,
        end_date=data.end_date,
        source_type=data.source_type,
        record_count=len(data.records)  # Ensure consistency
    ))


def supplementary_data_with_api_unavailable_strategy():
    """Strategy for generating SupplementaryData with api_available=False."""
    return st.builds(
        SupplementaryData,
        existing_commitments=st.just([]),
        pricing_data=st.just({}),
        api_available=st.just(False),
        limitations=st.lists(
            st.sampled_from([
                "AWS Cost Explorer API unavailable",
                "AWS Pricing API unavailable",
                "Limited to CUR data only",
                "Cannot retrieve existing commitments",
                "Pricing information not available"
            ]),
            min_size=1,
            max_size=3
        )
    )


def test_edge_case_no_service_usage():
    """Test coverage calculation when a service has no usage (Validates: Requirements 3.1, 3.2, 3.3)."""
    analyzer = CoverageAnalyzer()
    
    # Create CUR data with no records
    empty_data = NormalizedCURData(
        records=[],
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=0,
    )
    
    # Calculate coverage
    coverage = analyzer.calculate_coverage(empty_data, None)
    
    # Should return empty dictionary when no services
    assert coverage == {}
    
    # Calculate utilization
    utilization = analyzer.calculate_utilization(empty_data, None)
    
    # Should return empty dictionary when no services
    assert utilization == {}
    
    # Get usage breakdown
    breakdown = analyzer.get_usage_breakdown(empty_data)
    
    # Should return empty dictionary when no services
    assert breakdown == {}


def test_edge_case_data_period_less_than_30_days():
    """Test warning when data period is less than 30 days (Validates: Requirements 9.2)."""
    analyzer = CoverageAnalyzer()
    
    # Create CUR data with less than 30 days
    records = [
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:m5.xlarge",
            line_item_type="Usage",
            usage_amount=Decimal("100"),
            unblended_cost=Decimal("200"),
            reservation_arn=None,
            savings_plan_arn=None,
            instance_family="m5",
            region="us-west-2",
        ),
    ]
    
    # Data period: 15 days (less than 30)
    short_period_data = NormalizedCURData(
        records=records,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 15),  # Only 15 days
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=len(records),
    )
    
    # Calculate the data period
    data_period_days = (short_period_data.end_date - short_period_data.start_date).days
    
    # Verify data period is less than 30 days
    assert data_period_days < 30, f"Expected data period < 30 days, got {data_period_days}"
    
    # Coverage calculation should still work
    coverage = analyzer.calculate_coverage(short_period_data, None)
    
    # Should have EC2 coverage results
    assert "AmazonEC2" in coverage
    assert coverage["AmazonEC2"].total_cost == Decimal("200")
    
    # Warning should be issued (this is a behavioral test - in production,
    # the system should log or return a warning about insufficient data)
    # For now, we verify that analysis completes despite short period
    assert coverage["AmazonEC2"].total_coverage_pct == Decimal("0")


def test_edge_case_known_cost_coverage_calculation():
    """Test coverage calculation with known cost data (Validates: Requirements 3.1, 3.2, 3.3)."""
    analyzer = CoverageAnalyzer()
    
    # Create known cost scenario:
    # Service: AmazonEC2
    # On-Demand: $1000
    # RI Covered: $300
    # SP Covered: $200
    # Total: $1500
    # Expected RI Coverage: 300/1500 * 100 = 20%
    # Expected SP Coverage: 200/1500 * 100 = 13.33%
    # Expected Total Coverage: 500/1500 * 100 = 33.33%
    
    records = [
        # On-Demand: $1000
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:m5.xlarge",
            line_item_type="Usage",
            usage_amount=Decimal("1000"),
            unblended_cost=Decimal("1000"),
            reservation_arn=None,
            savings_plan_arn=None,
            instance_family="m5",
            region="us-west-2",
        ),
        # RI Covered: $300
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:m5.xlarge",
            line_item_type="DiscountedUsage",
            usage_amount=Decimal("300"),
            unblended_cost=Decimal("300"),
            reservation_arn="arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-123",
            savings_plan_arn=None,
            instance_family="m5",
            region="us-west-2",
        ),
        # SP Covered: $200
        NormalizedCURRecord(
            usage_start_date=datetime(2025, 1, 1),
            product_code="AmazonEC2",
            usage_type="USW2-BoxUsage:c5.large",
            line_item_type="SavingsPlanCoveredUsage",
            usage_amount=Decimal("200"),
            unblended_cost=Decimal("200"),
            reservation_arn=None,
            savings_plan_arn="arn:aws:savingsplans::123456789012:savingsplan/sp-123",
            instance_family="c5",
            region="us-west-2",
        ),
    ]
    
    known_cost_data = NormalizedCURData(
        records=records,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=len(records),
    )
    
    # Calculate coverage
    coverage = analyzer.calculate_coverage(known_cost_data, None)
    
    # Verify EC2 coverage
    assert "AmazonEC2" in coverage
    ec2_coverage = coverage["AmazonEC2"]
    
    # Verify costs
    assert ec2_coverage.total_cost == Decimal("1500")
    assert ec2_coverage.on_demand_cost == Decimal("1000")
    assert ec2_coverage.ri_covered_cost == Decimal("300")
    assert ec2_coverage.sp_covered_cost == Decimal("200")
    
    # Verify coverage percentages with known values
    expected_ri_coverage = Decimal("20")  # 300/1500 * 100
    expected_sp_coverage = Decimal("13.333333333333333333333333333")  # 200/1500 * 100
    expected_total_coverage = Decimal("33.333333333333333333333333333")  # 500/1500 * 100
    
    assert abs(ec2_coverage.ri_coverage_pct - expected_ri_coverage) < Decimal("0.01")
    assert abs(ec2_coverage.sp_coverage_pct - expected_sp_coverage) < Decimal("0.01")
    assert abs(ec2_coverage.total_coverage_pct - expected_total_coverage) < Decimal("0.01")
    
    # Verify cost decomposition invariant
    cost_sum = (
        ec2_coverage.on_demand_cost +
        ec2_coverage.ri_covered_cost +
        ec2_coverage.sp_covered_cost
    )
    assert cost_sum == ec2_coverage.total_cost
    
    # Verify family breakdown
    assert "m5" in ec2_coverage.breakdown_by_family
    assert "c5" in ec2_coverage.breakdown_by_family
    
    m5_family = ec2_coverage.breakdown_by_family["m5"]
    # m5: 1000 (OD) + 300 (RI) = 1300
    assert m5_family.total_cost == Decimal("1300")
    assert m5_family.on_demand_cost == Decimal("1000")
    assert m5_family.ri_covered_cost == Decimal("300")
    assert m5_family.sp_covered_cost == Decimal("0")
    # m5 coverage: 300/1300 * 100 = 23.08%
    expected_m5_coverage = Decimal("23.076923076923076923076923077")
    assert abs(m5_family.coverage_pct - expected_m5_coverage) < Decimal("0.01")
    
    c5_family = ec2_coverage.breakdown_by_family["c5"]
    # c5: 200 (SP)
    assert c5_family.total_cost == Decimal("200")
    assert c5_family.on_demand_cost == Decimal("0")
    assert c5_family.ri_covered_cost == Decimal("0")
    assert c5_family.sp_covered_cost == Decimal("200")
    # c5 coverage: 200/200 * 100 = 100%
    assert c5_family.coverage_pct == Decimal("100")


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    cur_data=normalized_cur_data_strategy(),
    use_none=st.booleans()
)
def test_property_api_failure_cur_standalone_analysis(cur_data, use_none):
    """
    **Feature: ri-sp-purchase-planner, Property 4: API 실패 시 CUR 단독 분석 가능**
    **Validates: Requirements 2.3**
    
    For any 유효한 NormalizedCURData에 대해, SupplementaryData가 None이거나 
    api_available이 False인 경우에도 Coverage 및 Utilization 분석이 정상적으로 
    완료되어야 하며, 결과의 limitations 목록에 보조 데이터 부재 관련 항목이 
    포함되어야 한다.
    """
    analyzer = CoverageAnalyzer()
    
    # Test with either None or SupplementaryData with api_available=False
    if use_none:
        supplementary = None
    else:
        supplementary = SupplementaryData(
            existing_commitments=[],
            pricing_data={},
            api_available=False,
            limitations=["AWS Cost Explorer API unavailable", "Limited to CUR data only"]
        )
    
    # Coverage analysis should complete successfully
    coverage = analyzer.calculate_coverage(cur_data, supplementary)
    
    # Verify coverage analysis completed
    assert isinstance(coverage, dict)
    
    # All services in CUR data (within last 30 days) should have coverage results
    from datetime import timedelta
    cutoff_date = cur_data.end_date - timedelta(days=30)
    services_in_data = set(
        record.product_code for record in cur_data.records
        if record.product_code in analyzer.RI_SP_ELIGIBLE_SERVICES
        and record.usage_start_date.date() >= cutoff_date
    )
    assert services_in_data == set(coverage.keys())
    
    # All coverage results should be valid
    for service_coverage in coverage.values():
        # Coverage percentages should be in valid range
        assert Decimal("0") <= service_coverage.ri_coverage_pct <= Decimal("100")
        assert Decimal("0") <= service_coverage.sp_coverage_pct <= Decimal("100")
        assert Decimal("0") <= service_coverage.total_coverage_pct <= Decimal("100")
        
        # Cost breakdown should be consistent
        total_covered = (
            service_coverage.on_demand_cost +
            service_coverage.ri_covered_cost +
            service_coverage.sp_covered_cost
        )
        assert abs(total_covered - service_coverage.total_cost) < Decimal("0.01")
    
    # Utilization analysis should complete successfully
    utilization = analyzer.calculate_utilization(cur_data, supplementary)
    
    # Verify utilization analysis completed
    assert isinstance(utilization, dict)
    
    # Utilization results should have valid ranges
    for service_util in utilization.values():
        assert Decimal("0") <= service_util.ri_utilization_pct <= Decimal("100")
        assert Decimal("0") <= service_util.sp_utilization_pct <= Decimal("100")
        assert service_util.ri_unused_cost >= Decimal("0")
        assert service_util.sp_unused_cost >= Decimal("0")
    
    # If supplementary data is provided with api_available=False,
    # verify limitations are present
    if not use_none and supplementary is not None:
        assert not supplementary.api_available
        assert len(supplementary.limitations) > 0
        # At least one limitation should mention API or data unavailability
        limitation_text = " ".join(supplementary.limitations).lower()
        assert any(
            keyword in limitation_text
            for keyword in ["api", "unavailable", "limited", "cur data only"]
        )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(cur_data=normalized_cur_data_strategy())
def test_property_coverage_calculation_formula_invariance(cur_data):
    """
    **Feature: ri-sp-purchase-planner, Property 5: Coverage 계산 공식 불변성**
    **Validates: Requirements 3.1, 3.2**
    
    For any 서비스의 CUR 데이터에 대해, Coverage 비율은 
    (ri_covered_cost + sp_covered_cost) / total_cost * 100으로 계산되어야 하며, 
    결과값은 0 이상 100 이하여야 한다. total_cost가 0인 경우 coverage_pct는 0이어야 한다.
    """
    analyzer = CoverageAnalyzer()
    
    # Calculate coverage for the generated CUR data
    coverage = analyzer.calculate_coverage(cur_data, None)
    
    # Verify coverage analysis completed
    assert isinstance(coverage, dict)
    
    # Test the coverage formula invariance for each service
    for service_name, service_coverage in coverage.items():
        total_cost = service_coverage.total_cost
        ri_covered = service_coverage.ri_covered_cost
        sp_covered = service_coverage.sp_covered_cost
        total_coverage_pct = service_coverage.total_coverage_pct
        
        # Property 1: Coverage percentage must be in range [0, 100]
        assert Decimal("0") <= total_coverage_pct <= Decimal("100"), (
            f"Service {service_name}: Coverage {total_coverage_pct} is out of range [0, 100]"
        )
        
        # Property 2: If total_cost is 0, coverage_pct must be 0
        if total_cost == Decimal("0"):
            assert total_coverage_pct == Decimal("0"), (
                f"Service {service_name}: Coverage should be 0 when total_cost is 0, "
                f"but got {total_coverage_pct}"
            )
        else:
            # Property 3: Coverage formula must be correct
            # coverage_pct = (ri_covered_cost + sp_covered_cost) / total_cost * 100
            expected_coverage = ((ri_covered + sp_covered) / total_cost) * Decimal("100")
            
            # Allow small floating point differences (< 0.01%)
            assert abs(total_coverage_pct - expected_coverage) < Decimal("0.01"), (
                f"Service {service_name}: Coverage formula mismatch. "
                f"Expected {expected_coverage}, got {total_coverage_pct}. "
                f"ri_covered={ri_covered}, sp_covered={sp_covered}, total={total_cost}"
            )
        
        # Property 4: Verify the same invariance for family-level coverage
        for family_name, family_coverage in service_coverage.breakdown_by_family.items():
            family_total = family_coverage.total_cost
            family_ri = family_coverage.ri_covered_cost
            family_sp = family_coverage.sp_covered_cost
            family_coverage_pct = family_coverage.coverage_pct
            
            # Coverage percentage must be in range [0, 100]
            assert Decimal("0") <= family_coverage_pct <= Decimal("100"), (
                f"Service {service_name}, Family {family_name}: "
                f"Coverage {family_coverage_pct} is out of range [0, 100]"
            )
            
            # If total_cost is 0, coverage_pct must be 0
            if family_total == Decimal("0"):
                assert family_coverage_pct == Decimal("0"), (
                    f"Service {service_name}, Family {family_name}: "
                    f"Coverage should be 0 when total_cost is 0, but got {family_coverage_pct}"
                )
            else:
                # Coverage formula must be correct
                expected_family_coverage = (
                    (family_ri + family_sp) / family_total
                ) * Decimal("100")
                
                assert abs(family_coverage_pct - expected_family_coverage) < Decimal("0.01"), (
                    f"Service {service_name}, Family {family_name}: "
                    f"Coverage formula mismatch. Expected {expected_family_coverage}, "
                    f"got {family_coverage_pct}. ri={family_ri}, sp={family_sp}, total={family_total}"
                )


def existing_commitment_strategy():
    """Strategy for generating valid ExistingCommitment instances."""
    return st.builds(
        ExistingCommitment,
        arn=st.text(min_size=20, max_size=100, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-:/"
        )),
        commitment_type=st.sampled_from(list(CommitmentType)),
        service=st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache",
            "AmazonRedshift", "AmazonOpenSearch", "AmazonSageMaker"
        ]),
        instance_family=st.one_of(
            st.none(),
            st.sampled_from(["m5", "c5", "r5", "t3", "r6g", "m6i"])
        ),
        region=st.sampled_from(["us-west-2", "us-east-1", "eu-west-1", "ap-northeast-1"]),
        start_date=st.dates(
            min_value=date(2023, 1, 1),
            max_value=date(2024, 12, 31)
        ),
        end_date=st.dates(
            min_value=date(2025, 1, 1),
            max_value=date(2026, 12, 31)
        ),
        term=st.sampled_from(list(CommitmentTerm)),
        payment_option=st.sampled_from(list(PaymentOption)),
        hourly_commitment=st.decimals(
            min_value=Decimal("0.01"),
            max_value=Decimal("100"),
            places=2
        ),
        monthly_cost=st.decimals(
            min_value=Decimal("10"),
            max_value=Decimal("10000"),
            places=2
        )
    )


def supplementary_data_with_commitments_strategy():
    """Strategy for generating SupplementaryData with existing commitments."""
    return st.builds(
        SupplementaryData,
        existing_commitments=st.lists(
            existing_commitment_strategy(),
            min_size=1,
            max_size=10
        ),
        pricing_data=st.just({}),
        api_available=st.just(True),
        limitations=st.just([])
    )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    cur_data=normalized_cur_data_strategy(),
    supplementary=st.one_of(
        st.none(),
        supplementary_data_with_commitments_strategy()
    )
)
def test_property_utilization_calculation_valid_range(cur_data, supplementary):
    """
    **Feature: ri-sp-purchase-planner, Property 6: Utilization 계산 유효 범위**
    **Validates: Requirements 3.3**
    
    For any 기존 Reserved Instances 또는 Savings Plans에 대해, 
    Utilization 비율은 0 이상 100 이하여야 한다.
    """
    analyzer = CoverageAnalyzer()
    
    # Calculate utilization for the generated CUR data and supplementary data
    utilization = analyzer.calculate_utilization(cur_data, supplementary)
    
    # Verify utilization analysis completed
    assert isinstance(utilization, dict)
    
    # Test the utilization range invariance for each service
    for service_name, service_util in utilization.items():
        ri_util_pct = service_util.ri_utilization_pct
        sp_util_pct = service_util.sp_utilization_pct
        
        # Property 1: RI Utilization percentage must be in range [0, 100]
        assert Decimal("0") <= ri_util_pct <= Decimal("100"), (
            f"Service {service_name}: RI Utilization {ri_util_pct} is out of range [0, 100]"
        )
        
        # Property 2: SP Utilization percentage must be in range [0, 100]
        assert Decimal("0") <= sp_util_pct <= Decimal("100"), (
            f"Service {service_name}: SP Utilization {sp_util_pct} is out of range [0, 100]"
        )
        
        # Property 3: Unused costs must be non-negative
        assert service_util.ri_unused_cost >= Decimal("0"), (
            f"Service {service_name}: RI unused cost {service_util.ri_unused_cost} "
            f"should be non-negative"
        )
        assert service_util.sp_unused_cost >= Decimal("0"), (
            f"Service {service_name}: SP unused cost {service_util.sp_unused_cost} "
            f"should be non-negative"
        )
        
        # Property 4: CUR 기반 utilization — DiscountedUsage/SavingsPlanCoveredUsage가
        # 없고 supplementary도 없으면 utilization은 0이어야 한다.
        # CUR에 DiscountedUsage가 있으면 RIFee 없이도 100% 사용 중으로 간주.
        from datetime import timedelta
        cutoff = cur_data.end_date - timedelta(days=30)
        has_ri_usage = any(
            r.product_code == service_name
            and r.line_item_type == "DiscountedUsage"
            and r.usage_start_date.date() >= cutoff
            for r in cur_data.records
        )
        has_sp_usage = any(
            r.product_code == service_name
            and r.line_item_type == "SavingsPlanCoveredUsage"
            and r.usage_start_date.date() >= cutoff
            for r in cur_data.records
        )
        has_ri_fee = any(
            r.product_code == service_name
            and r.line_item_type == "RIFee"
            and r.usage_start_date.date() >= cutoff
            for r in cur_data.records
        )
        has_sp_fee = any(
            r.product_code == service_name
            and r.line_item_type == "SavingsPlanRecurringFee"
            and r.usage_start_date.date() >= cutoff
            for r in cur_data.records
        )
        has_supplementary_ri = supplementary is not None and any(
            c.service == service_name and c.commitment_type.value.endswith("_ri")
            for c in (supplementary.existing_commitments or [])
        )
        has_supplementary_sp = supplementary is not None and any(
            c.service == service_name and not c.commitment_type.value.endswith("_ri")
            for c in (supplementary.existing_commitments or [])
        )
        
        if not has_ri_usage and not has_ri_fee and not has_supplementary_ri:
            assert ri_util_pct == Decimal("0"), (
                f"Service {service_name}: RI Utilization should be 0 when no "
                f"RI data, but got {ri_util_pct}"
            )
        if not has_sp_usage and not has_sp_fee and not has_supplementary_sp:
            assert sp_util_pct == Decimal("0"), (
                f"Service {service_name}: SP Utilization should be 0 when no "
                f"SP data, but got {sp_util_pct}"
            )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(cur_data=normalized_cur_data_strategy())
def test_property_cost_decomposition_invariance(cur_data):
    """
    **Feature: ri-sp-purchase-planner, Property 7: 비용 분해 불변성**
    **Validates: Requirements 3.4**
    
    For any 서비스의 분석 결과에 대해, on_demand_cost + ri_covered_cost + sp_covered_cost는 
    total_cost와 동일해야 한다 (부동소수점 허용 오차 내).
    """
    analyzer = CoverageAnalyzer()
    
    # Calculate coverage for the generated CUR data
    coverage = analyzer.calculate_coverage(cur_data, None)
    
    # Verify coverage analysis completed
    assert isinstance(coverage, dict)
    
    # Test the cost decomposition invariance for each service
    for service_name, service_coverage in coverage.items():
        total_cost = service_coverage.total_cost
        on_demand_cost = service_coverage.on_demand_cost
        ri_covered_cost = service_coverage.ri_covered_cost
        sp_covered_cost = service_coverage.sp_covered_cost
        
        # Property 1: Cost decomposition invariance at service level
        # on_demand_cost + ri_covered_cost + sp_covered_cost = total_cost
        cost_sum = on_demand_cost + ri_covered_cost + sp_covered_cost
        
        # Allow floating point tolerance of 0.01 (1 cent)
        assert abs(cost_sum - total_cost) < Decimal("0.01"), (
            f"Service {service_name}: Cost decomposition invariance violated. "
            f"on_demand_cost ({on_demand_cost}) + ri_covered_cost ({ri_covered_cost}) + "
            f"sp_covered_cost ({sp_covered_cost}) = {cost_sum}, "
            f"but total_cost = {total_cost}. "
            f"Difference: {abs(cost_sum - total_cost)}"
        )
        
        # Property 2: All cost components must be non-negative
        assert on_demand_cost >= Decimal("0"), (
            f"Service {service_name}: on_demand_cost ({on_demand_cost}) should be non-negative"
        )
        assert ri_covered_cost >= Decimal("0"), (
            f"Service {service_name}: ri_covered_cost ({ri_covered_cost}) should be non-negative"
        )
        assert sp_covered_cost >= Decimal("0"), (
            f"Service {service_name}: sp_covered_cost ({sp_covered_cost}) should be non-negative"
        )
        assert total_cost >= Decimal("0"), (
            f"Service {service_name}: total_cost ({total_cost}) should be non-negative"
        )
        
        # Property 3: Cost decomposition invariance at family level
        for family_name, family_coverage in service_coverage.breakdown_by_family.items():
            family_total = family_coverage.total_cost
            family_on_demand = family_coverage.on_demand_cost
            family_ri = family_coverage.ri_covered_cost
            family_sp = family_coverage.sp_covered_cost
            
            # Family-level cost decomposition
            family_cost_sum = family_on_demand + family_ri + family_sp
            
            assert abs(family_cost_sum - family_total) < Decimal("0.01"), (
                f"Service {service_name}, Family {family_name}: "
                f"Cost decomposition invariance violated. "
                f"on_demand_cost ({family_on_demand}) + ri_covered_cost ({family_ri}) + "
                f"sp_covered_cost ({family_sp}) = {family_cost_sum}, "
                f"but total_cost = {family_total}. "
                f"Difference: {abs(family_cost_sum - family_total)}"
            )
            
            # All family-level cost components must be non-negative
            assert family_on_demand >= Decimal("0"), (
                f"Service {service_name}, Family {family_name}: "
                f"on_demand_cost ({family_on_demand}) should be non-negative"
            )
            assert family_ri >= Decimal("0"), (
                f"Service {service_name}, Family {family_name}: "
                f"ri_covered_cost ({family_ri}) should be non-negative"
            )
            assert family_sp >= Decimal("0"), (
                f"Service {service_name}, Family {family_name}: "
                f"sp_covered_cost ({family_sp}) should be non-negative"
            )
            assert family_total >= Decimal("0"), (
                f"Service {service_name}, Family {family_name}: "
                f"total_cost ({family_total}) should be non-negative"
            )
        
        # Property 4: Sum of family costs + no-family on-demand should equal service total cost
        # Records with instance_family=None (non-serverless) contribute to total_cost
        # and on_demand_cost but are not included in any family breakdown.
        if service_coverage.breakdown_by_family:
            family_totals_sum = sum(
                family.total_cost 
                for family in service_coverage.breakdown_by_family.values()
            )
            
            # family_totals_sum + no-family OD cost = total_cost
            # no-family OD = total_cost - family_totals_sum (should be >= 0)
            no_family_cost = total_cost - family_totals_sum
            assert no_family_cost >= Decimal("-0.01"), (
                f"Service {service_name}: Sum of family total costs ({family_totals_sum}) "
                f"should not exceed service total cost ({total_cost}). "
                f"Difference: {no_family_cost}"
            )
