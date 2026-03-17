"""Unit tests for ExpirationTracker."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from ri_sp_planner.expiration import ExpirationTracker
from ri_sp_planner.models import (
    CommitmentTerm,
    CommitmentType,
    DataSourceType,
    ExistingCommitment,
    FamilyCoverage,
    NormalizedCURData,
    PaymentOption,
    ServiceCoverage,
    SupplementaryData,
)


@pytest.fixture
def sample_commitments() -> list[ExistingCommitment]:
    """Create sample commitments for testing."""
    today = date.today()
    return [
        ExistingCommitment(
            arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-1",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonEC2",
            instance_family="m5",
            region="us-east-1",
            start_date=today - timedelta(days=300),
            end_date=today + timedelta(days=65),  # ~2 months
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            hourly_commitment=Decimal("0.5"),
            monthly_cost=Decimal("360"),
        ),
        ExistingCommitment(
            arn="arn:aws:savingsplans::123456789012:savingsplan/sp-1",
            commitment_type=CommitmentType.COMPUTE_SP,
            service="AmazonEC2",
            instance_family=None,
            region="us-east-1",
            start_date=today - timedelta(days=200),
            end_date=today + timedelta(days=165),  # ~5.5 months
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.NO_UPFRONT,
            hourly_commitment=Decimal("1.0"),
            monthly_cost=Decimal("720"),
        ),
        ExistingCommitment(
            arn="arn:aws:rds:us-west-2:123456789012:reserved-db-instance:rds-1",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonRDS",
            instance_family="db.r5",
            region="us-west-2",
            start_date=today - timedelta(days=900),
            end_date=today + timedelta(days=195),  # ~6.5 months
            term=CommitmentTerm.THREE_YEAR,
            payment_option=PaymentOption.PARTIAL_UPFRONT,
            hourly_commitment=Decimal("0.8"),
            monthly_cost=Decimal("576"),
        ),
    ]


@pytest.fixture
def supplementary_data(sample_commitments) -> SupplementaryData:
    """Create supplementary data with commitments."""
    return SupplementaryData(
        existing_commitments=sample_commitments,
        pricing_data={},
        api_available=True,
        limitations=[],
    )


@pytest.fixture
def empty_cur_data() -> NormalizedCURData:
    """Create empty CUR data for testing."""
    return NormalizedCURData(
        records=[],
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=0,
    )


@pytest.fixture
def sample_coverage() -> dict[str, ServiceCoverage]:
    """Create sample coverage data."""
    return {
        "AmazonEC2": ServiceCoverage(
            service="AmazonEC2",
            total_cost=Decimal("10000"),
            ri_covered_cost=Decimal("3000"),
            sp_covered_cost=Decimal("2000"),
            on_demand_cost=Decimal("5000"),
            ri_coverage_pct=Decimal("30"),
            sp_coverage_pct=Decimal("20"),
            total_coverage_pct=Decimal("50"),
            breakdown_by_family={},
        ),
        "AmazonRDS": ServiceCoverage(
            service="AmazonRDS",
            total_cost=Decimal("5000"),
            ri_covered_cost=Decimal("2000"),
            sp_covered_cost=Decimal("0"),
            on_demand_cost=Decimal("3000"),
            ri_coverage_pct=Decimal("40"),
            sp_coverage_pct=Decimal("0"),
            total_coverage_pct=Decimal("40"),
            breakdown_by_family={},
        ),
    }


class TestExpirationTracker:
    """Test suite for ExpirationTracker."""

    def test_build_timeline_with_supplementary_data(
        self, empty_cur_data, supplementary_data
    ):
        """Test building timeline with supplementary data."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        # Should have all commitments
        assert len(timeline.commitments) == 3

        # Should be sorted by expiration date
        for i in range(len(timeline.commitments) - 1):
            assert (
                timeline.commitments[i].commitment.end_date
                <= timeline.commitments[i + 1].commitment.end_date
            )

        # Should have monthly groupings
        assert len(timeline.monthly_expirations) > 0

    def test_build_timeline_without_supplementary_data(self, empty_cur_data):
        """Test building timeline without supplementary data."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, None)

        # Should have empty timeline
        assert len(timeline.commitments) == 0
        assert len(timeline.monthly_expirations) == 0

    def test_build_timeline_calculates_days_until_expiry(
        self, empty_cur_data, supplementary_data
    ):
        """Test that days_until_expiry is calculated correctly."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        today = date.today()
        for exp_commitment in timeline.commitments:
            expected_days = (exp_commitment.commitment.end_date - today).days
            assert exp_commitment.days_until_expiry == expected_days

    def test_build_timeline_groups_by_month(
        self, empty_cur_data, supplementary_data
    ):
        """Test that commitments are grouped by month correctly."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        # Verify all commitments are in monthly_expirations
        total_in_months = sum(
            len(commitments) for commitments in timeline.monthly_expirations.values()
        )
        assert total_in_months == len(timeline.commitments)

        # Verify month format is YYYY-MM
        for month_key in timeline.monthly_expirations.keys():
            assert len(month_key) == 7
            assert month_key[4] == "-"

    def test_get_expiring_within_12_months(
        self, empty_cur_data, supplementary_data
    ):
        """Test filtering commitments expiring within 12 months."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        expiring = tracker.get_expiring_within(timeline, months=12)

        # All sample commitments expire within 12 months
        assert len(expiring) == 3

        # Verify all are within 365 days
        for commitment in expiring:
            assert 0 <= commitment.days_until_expiry <= 365

    def test_get_expiring_within_3_months(
        self, empty_cur_data, supplementary_data
    ):
        """Test filtering commitments expiring within 3 months."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        expiring = tracker.get_expiring_within(timeline, months=3)

        # Only the first commitment expires within 3 months (~2 months)
        assert len(expiring) == 1
        assert expiring[0].commitment.service == "AmazonEC2"
        assert expiring[0].days_until_expiry <= 90

    def test_get_expiring_within_excludes_past_expirations(
        self, empty_cur_data, sample_commitments
    ):
        """Test that past expirations are excluded."""
        # Add a commitment that already expired
        today = date.today()
        expired_commitment = ExistingCommitment(
            arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-expired",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonEC2",
            instance_family="t3",
            region="us-east-1",
            start_date=today - timedelta(days=400),
            end_date=today - timedelta(days=5),  # Already expired
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            hourly_commitment=Decimal("0.2"),
            monthly_cost=Decimal("144"),
        )

        commitments_with_expired = sample_commitments + [expired_commitment]
        supplementary = SupplementaryData(
            existing_commitments=commitments_with_expired,
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)
        expiring = tracker.get_expiring_within(timeline, months=12)

        # Should not include expired commitment
        assert len(expiring) == 3
        assert all(c.days_until_expiry >= 0 for c in expiring)

    def test_predict_coverage_changes(
        self, empty_cur_data, supplementary_data, sample_coverage
    ):
        """Test predicting coverage changes due to expirations."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        projections = tracker.predict_coverage_changes(timeline, sample_coverage)

        # Should have projections for services with expiring commitments
        assert "AmazonEC2" in projections
        assert "AmazonRDS" in projections

        # EC2 has 2 expiring commitments
        ec2_projections = projections["AmazonEC2"]
        assert len(ec2_projections) >= 1

        # RDS has 1 expiring commitment
        rds_projections = projections["AmazonRDS"]
        assert len(rds_projections) >= 1

    def test_predict_coverage_changes_decreases_coverage(
        self, empty_cur_data, supplementary_data, sample_coverage
    ):
        """Test that coverage decreases when commitments expire."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        projections = tracker.predict_coverage_changes(timeline, sample_coverage)

        # Coverage should decrease (negative delta) when commitments expire
        for service, service_projections in projections.items():
            for projection in service_projections:
                # Coverage delta should be <= 0 (no new purchases)
                assert projection.coverage_delta <= Decimal("0")

                # Projected coverage should be >= 0
                assert projection.projected_coverage_pct >= Decimal("0")

    def test_predict_coverage_changes_with_no_current_coverage(
        self, empty_cur_data, supplementary_data
    ):
        """Test prediction when service has no current coverage."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        # Empty coverage dict
        projections = tracker.predict_coverage_changes(timeline, {})

        # Should return empty projections
        assert len(projections) == 0

    def test_predict_coverage_changes_month_format(
        self, empty_cur_data, supplementary_data, sample_coverage
    ):
        """Test that projection months are in correct format."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary_data)

        projections = tracker.predict_coverage_changes(timeline, sample_coverage)

        for service_projections in projections.values():
            for projection in service_projections:
                # Month should be in YYYY-MM format
                assert len(projection.month) == 7
                assert projection.month[4] == "-"

    def test_empty_timeline_operations(self, empty_cur_data):
        """Test operations on empty timeline."""
        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, None)

        # get_expiring_within should return empty list
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 0

        # predict_coverage_changes should return empty dict
        projections = tracker.predict_coverage_changes(timeline, {})
        assert len(projections) == 0

    def test_no_expiring_items_empty_commitments(self, empty_cur_data):
        """Test handling when there are no commitments at all."""
        # Create supplementary data with empty commitments list
        supplementary = SupplementaryData(
            existing_commitments=[],
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Timeline should be empty
        assert len(timeline.commitments) == 0
        assert len(timeline.monthly_expirations) == 0

        # get_expiring_within should return empty list
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 0
        assert isinstance(expiring, list)

        # predict_coverage_changes should return empty dict
        projections = tracker.predict_coverage_changes(timeline, {})
        assert len(projections) == 0
        assert isinstance(projections, dict)

    def test_all_commitments_already_expired(self, empty_cur_data):
        """Test handling when all commitments have already expired."""
        today = date.today()
        expired_commitments = [
            ExistingCommitment(
                arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-expired-1",
                commitment_type=CommitmentType.STANDARD_RI,
                service="AmazonEC2",
                instance_family="m5",
                region="us-east-1",
                start_date=today - timedelta(days=400),
                end_date=today - timedelta(days=35),  # Expired 35 days ago
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.ALL_UPFRONT,
                hourly_commitment=Decimal("0.5"),
                monthly_cost=Decimal("360"),
            ),
            ExistingCommitment(
                arn="arn:aws:savingsplans::123456789012:savingsplan/sp-expired-1",
                commitment_type=CommitmentType.COMPUTE_SP,
                service="AmazonEC2",
                instance_family=None,
                region="us-east-1",
                start_date=today - timedelta(days=500),
                end_date=today - timedelta(days=100),  # Expired 100 days ago
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.NO_UPFRONT,
                hourly_commitment=Decimal("1.0"),
                monthly_cost=Decimal("720"),
            ),
        ]

        supplementary = SupplementaryData(
            existing_commitments=expired_commitments,
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Timeline should contain all commitments (even expired ones)
        assert len(timeline.commitments) == 2

        # All should have negative days_until_expiry
        for commitment in timeline.commitments:
            assert commitment.days_until_expiry < 0

        # get_expiring_within should return empty list (no future expirations)
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 0

    def test_commitment_expiring_today(self, empty_cur_data):
        """Test handling commitment expiring exactly today."""
        today = date.today()
        commitment_today = ExistingCommitment(
            arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-today",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonEC2",
            instance_family="c5",
            region="us-east-1",
            start_date=today - timedelta(days=365),
            end_date=today,  # Expires today
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            hourly_commitment=Decimal("0.3"),
            monthly_cost=Decimal("216"),
        )

        supplementary = SupplementaryData(
            existing_commitments=[commitment_today],
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Should have 1 commitment
        assert len(timeline.commitments) == 1

        # days_until_expiry should be 0
        assert timeline.commitments[0].days_until_expiry == 0

        # Should be included in get_expiring_within (0 is within range)
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 1
        assert expiring[0].commitment.arn == commitment_today.arn

    def test_commitment_expiring_exactly_365_days(self, empty_cur_data):
        """Test handling commitment expiring exactly 365 days from today."""
        today = date.today()
        commitment_365 = ExistingCommitment(
            arn="arn:aws:rds:us-west-2:123456789012:reserved-db-instance:rds-365",
            commitment_type=CommitmentType.STANDARD_RI,
            service="AmazonRDS",
            instance_family="db.r5",
            region="us-west-2",
            start_date=today - timedelta(days=730),
            end_date=today + timedelta(days=365),  # Exactly 365 days
            term=CommitmentTerm.THREE_YEAR,
            payment_option=PaymentOption.PARTIAL_UPFRONT,
            hourly_commitment=Decimal("0.8"),
            monthly_cost=Decimal("576"),
        )

        supplementary = SupplementaryData(
            existing_commitments=[commitment_365],
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Should have 1 commitment
        assert len(timeline.commitments) == 1

        # days_until_expiry should be 365
        assert timeline.commitments[0].days_until_expiry == 365

        # Should be included in get_expiring_within(12) (365 is the boundary)
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 1
        assert expiring[0].commitment.arn == commitment_365.arn

    def test_commitment_expiring_366_days(self, empty_cur_data):
        """Test handling commitment expiring 366 days from today (just outside 12 months)."""
        today = date.today()
        commitment_366 = ExistingCommitment(
            arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-366",
            commitment_type=CommitmentType.CONVERTIBLE_RI,
            service="AmazonEC2",
            instance_family="r5",
            region="us-east-1",
            start_date=today - timedelta(days=365),
            end_date=today + timedelta(days=366),  # 366 days (outside 12 months)
            term=CommitmentTerm.THREE_YEAR,
            payment_option=PaymentOption.NO_UPFRONT,
            hourly_commitment=Decimal("1.2"),
            monthly_cost=Decimal("864"),
        )

        supplementary = SupplementaryData(
            existing_commitments=[commitment_366],
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Should have 1 commitment
        assert len(timeline.commitments) == 1

        # days_until_expiry should be 366
        assert timeline.commitments[0].days_until_expiry == 366

        # Should NOT be included in get_expiring_within(12) (366 > 365)
        expiring = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring) == 0

    def test_mixed_expiration_dates_boundary_cases(self, empty_cur_data):
        """Test handling mix of commitments at various boundary dates."""
        today = date.today()
        commitments = [
            # Already expired
            ExistingCommitment(
                arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-expired",
                commitment_type=CommitmentType.STANDARD_RI,
                service="AmazonEC2",
                instance_family="t3",
                region="us-east-1",
                start_date=today - timedelta(days=400),
                end_date=today - timedelta(days=10),
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.ALL_UPFRONT,
                hourly_commitment=Decimal("0.1"),
                monthly_cost=Decimal("72"),
            ),
            # Expires today
            ExistingCommitment(
                arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-today",
                commitment_type=CommitmentType.STANDARD_RI,
                service="AmazonEC2",
                instance_family="m5",
                region="us-east-1",
                start_date=today - timedelta(days=365),
                end_date=today,
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.ALL_UPFRONT,
                hourly_commitment=Decimal("0.5"),
                monthly_cost=Decimal("360"),
            ),
            # Expires in 90 days (3 months)
            ExistingCommitment(
                arn="arn:aws:savingsplans::123456789012:savingsplan/sp-90",
                commitment_type=CommitmentType.COMPUTE_SP,
                service="AmazonEC2",
                instance_family=None,
                region="us-east-1",
                start_date=today - timedelta(days=275),
                end_date=today + timedelta(days=90),
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.NO_UPFRONT,
                hourly_commitment=Decimal("1.0"),
                monthly_cost=Decimal("720"),
            ),
            # Expires in exactly 365 days
            ExistingCommitment(
                arn="arn:aws:rds:us-west-2:123456789012:reserved-db-instance:rds-365",
                commitment_type=CommitmentType.STANDARD_RI,
                service="AmazonRDS",
                instance_family="db.r5",
                region="us-west-2",
                start_date=today - timedelta(days=730),
                end_date=today + timedelta(days=365),
                term=CommitmentTerm.THREE_YEAR,
                payment_option=PaymentOption.PARTIAL_UPFRONT,
                hourly_commitment=Decimal("0.8"),
                monthly_cost=Decimal("576"),
            ),
            # Expires in 366 days (outside 12 months)
            ExistingCommitment(
                arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-366",
                commitment_type=CommitmentType.CONVERTIBLE_RI,
                service="AmazonEC2",
                instance_family="r5",
                region="us-east-1",
                start_date=today - timedelta(days=365),
                end_date=today + timedelta(days=366),
                term=CommitmentTerm.THREE_YEAR,
                payment_option=PaymentOption.NO_UPFRONT,
                hourly_commitment=Decimal("1.2"),
                monthly_cost=Decimal("864"),
            ),
        ]

        supplementary = SupplementaryData(
            existing_commitments=commitments,
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Timeline should contain all 5 commitments
        assert len(timeline.commitments) == 5

        # get_expiring_within(12) should return only 3 commitments
        # (today, 90 days, 365 days - excluding expired and 366 days)
        expiring_12 = tracker.get_expiring_within(timeline, months=12)
        assert len(expiring_12) == 3

        # Verify correct commitments are included
        expiring_arns = {c.commitment.arn for c in expiring_12}
        expected_arns = {
            "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-today",
            "arn:aws:savingsplans::123456789012:savingsplan/sp-90",
            "arn:aws:rds:us-west-2:123456789012:reserved-db-instance:rds-365",
        }
        assert expiring_arns == expected_arns

        # get_expiring_within(3) should return only 2 commitments
        # (today and 90 days)
        expiring_3 = tracker.get_expiring_within(timeline, months=3)
        assert len(expiring_3) == 2

        expiring_3_arns = {c.commitment.arn for c in expiring_3}
        expected_3_arns = {
            "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-today",
            "arn:aws:savingsplans::123456789012:savingsplan/sp-90",
        }
        assert expiring_3_arns == expected_3_arns

    def test_predict_coverage_changes_with_no_expiring_items(
        self, empty_cur_data, sample_coverage
    ):
        """Test coverage prediction when there are no expiring commitments."""
        # Create supplementary data with no commitments
        supplementary = SupplementaryData(
            existing_commitments=[],
            pricing_data={},
            api_available=True,
            limitations=[],
        )

        tracker = ExpirationTracker()
        timeline = tracker.build_timeline(empty_cur_data, supplementary)

        # Predict coverage changes with current coverage
        projections = tracker.predict_coverage_changes(timeline, sample_coverage)

        # Should return empty projections (no expirations to predict)
        assert len(projections) == 0
        assert isinstance(projections, dict)



# Property-Based Tests
from hypothesis import given, strategies as st, settings


def existing_commitment_strategy():
    """Strategy for generating valid ExistingCommitment instances."""
    today = date.today()
    
    return st.builds(
        ExistingCommitment,
        arn=st.text(
            min_size=20,
            max_size=100,
            alphabet=st.characters(
                whitelist_categories=("Lu", "Ll", "Nd"),
                whitelist_characters="-:/"
            )
        ),
        commitment_type=st.sampled_from(list(CommitmentType)),
        service=st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache",
            "AmazonRedshift", "AmazonOpenSearch", "AmazonSageMaker"
        ]),
        instance_family=st.one_of(
            st.none(),
            st.sampled_from(["m5", "c5", "r5", "t3", "r6g", "m6i", "db.r5", "db.m5"])
        ),
        region=st.sampled_from([
            "us-west-2", "us-east-1", "eu-west-1", "ap-northeast-1"
        ]),
        start_date=st.dates(
            min_value=today - timedelta(days=1095),  # Up to 3 years ago
            max_value=today - timedelta(days=1)
        ),
        end_date=st.dates(
            min_value=today - timedelta(days=365),  # Can be past or future
            max_value=today + timedelta(days=1095)  # Up to 3 years in future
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
    ).filter(lambda c: c.start_date < c.end_date)  # Ensure start < end


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(commitments=st.lists(existing_commitment_strategy(), min_size=1, max_size=20))
def test_property_expiration_timeline_completeness_and_sorting(commitments):
    """
    **Feature: ri-sp-purchase-planner, Property 9: 만료 타임라인 완전성 및 정렬**
    **Validates: Requirements 5.1**
    
    For any ExistingCommitment 목록에 대해, 생성된 ExpirationTimeline은 
    모든 커밋먼트를 포함해야 하며, 만료일자 기준 오름차순으로 정렬되어야 한다.
    """
    # Create supplementary data with the generated commitments
    supplementary = SupplementaryData(
        existing_commitments=commitments,
        pricing_data={},
        api_available=True,
        limitations=[],
    )
    
    # Create empty CUR data (not needed for this test)
    cur_data = NormalizedCURData(
        records=[],
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=0,
    )
    
    # Build timeline
    tracker = ExpirationTracker()
    timeline = tracker.build_timeline(cur_data, supplementary)
    
    # Property 1: Completeness - All commitments must be in the timeline
    assert len(timeline.commitments) == len(commitments), (
        f"Timeline should contain all {len(commitments)} commitments, "
        f"but contains {len(timeline.commitments)}"
    )
    
    # Verify each commitment is present
    timeline_arns = {ec.commitment.arn for ec in timeline.commitments}
    original_arns = {c.arn for c in commitments}
    assert timeline_arns == original_arns, (
        f"Timeline commitments don't match original commitments. "
        f"Missing: {original_arns - timeline_arns}, "
        f"Extra: {timeline_arns - original_arns}"
    )
    
    # Property 2: Sorting - Timeline must be sorted by end_date (ascending)
    for i in range(len(timeline.commitments) - 1):
        current_end_date = timeline.commitments[i].commitment.end_date
        next_end_date = timeline.commitments[i + 1].commitment.end_date
        
        assert current_end_date <= next_end_date, (
            f"Timeline not sorted: commitment at index {i} has end_date "
            f"{current_end_date}, but commitment at index {i+1} has end_date "
            f"{next_end_date}"
        )
    
    # Property 3: Monthly groupings completeness
    # All commitments in monthly_expirations should sum to total commitments
    total_in_monthly = sum(
        len(month_commitments)
        for month_commitments in timeline.monthly_expirations.values()
    )
    assert total_in_monthly == len(commitments), (
        f"Monthly expirations should contain all {len(commitments)} commitments, "
        f"but contains {total_in_monthly}"
    )
    
    # Property 4: Monthly groupings correctness
    # Each commitment should be in the correct month bucket
    for month_key, month_commitments in timeline.monthly_expirations.items():
        for exp_commitment in month_commitments:
            expected_month = exp_commitment.commitment.end_date.strftime("%Y-%m")
            assert month_key == expected_month, (
                f"Commitment with end_date {exp_commitment.commitment.end_date} "
                f"is in month bucket {month_key}, but should be in {expected_month}"
            )
    
    # Property 5: Days until expiry calculation
    # Verify days_until_expiry is calculated correctly for all commitments
    today = date.today()
    for exp_commitment in timeline.commitments:
        expected_days = (exp_commitment.commitment.end_date - today).days
        assert exp_commitment.days_until_expiry == expected_days, (
            f"Commitment {exp_commitment.commitment.arn} has incorrect "
            f"days_until_expiry: expected {expected_days}, got "
            f"{exp_commitment.days_until_expiry}"
        )
    
    # Property 6: Monthly coverage impact is set
    # All expiring commitments should have monthly_coverage_impact set
    for exp_commitment in timeline.commitments:
        assert exp_commitment.monthly_coverage_impact > Decimal("0"), (
            f"Commitment {exp_commitment.commitment.arn} has invalid "
            f"monthly_coverage_impact: {exp_commitment.monthly_coverage_impact}"
        )
        # Should equal monthly_cost
        assert exp_commitment.monthly_coverage_impact == exp_commitment.commitment.monthly_cost, (
            f"Commitment {exp_commitment.commitment.arn} has monthly_coverage_impact "
            f"{exp_commitment.monthly_coverage_impact} but monthly_cost is "
            f"{exp_commitment.commitment.monthly_cost}"
        )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(commitments=st.lists(existing_commitment_strategy(), min_size=1, max_size=20))
def test_property_12_month_expiration_filter_accuracy(commitments):
    """
    **Feature: ri-sp-purchase-planner, Property 10: 12개월 만료 필터 정확성**
    **Validates: Requirements 5.2**
    
    For any ExpirationTimeline에 대해, get_expiring_within(12) 결과의 모든 항목은 
    현재 날짜로부터 365일 이내에 만료되어야 하며, 타임라인에서 365일 이내에 
    만료되는 모든 항목이 결과에 포함되어야 한다.
    """
    # Create supplementary data with the generated commitments
    supplementary = SupplementaryData(
        existing_commitments=commitments,
        pricing_data={},
        api_available=True,
        limitations=[],
    )
    
    # Create empty CUR data
    cur_data = NormalizedCURData(
        records=[],
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=0,
    )
    
    # Build timeline
    tracker = ExpirationTracker()
    timeline = tracker.build_timeline(cur_data, supplementary)
    
    # Get commitments expiring within 12 months
    expiring_within_12 = tracker.get_expiring_within(timeline, months=12)
    
    # Property 1: All returned commitments must expire within 365 days
    for exp_commitment in expiring_within_12:
        assert 0 <= exp_commitment.days_until_expiry <= 365, (
            f"Commitment {exp_commitment.commitment.arn} in get_expiring_within(12) "
            f"has days_until_expiry={exp_commitment.days_until_expiry}, "
            f"which is outside the range [0, 365]"
        )
    
    # Property 2: All commitments in timeline expiring within 365 days must be included
    # Find all commitments in timeline that should be included
    expected_commitments = [
        c for c in timeline.commitments
        if 0 <= c.days_until_expiry <= 365
    ]
    
    # Verify count matches
    assert len(expiring_within_12) == len(expected_commitments), (
        f"get_expiring_within(12) returned {len(expiring_within_12)} commitments, "
        f"but timeline has {len(expected_commitments)} commitments expiring within 365 days"
    )
    
    # Verify exact set of commitments matches
    expiring_arns = {c.commitment.arn for c in expiring_within_12}
    expected_arns = {c.commitment.arn for c in expected_commitments}
    
    assert expiring_arns == expected_arns, (
        f"get_expiring_within(12) returned different commitments than expected. "
        f"Missing: {expected_arns - expiring_arns}, "
        f"Extra: {expiring_arns - expected_arns}"
    )
    
    # Property 3: Commitments expiring after 365 days must NOT be included
    commitments_after_365 = [
        c for c in timeline.commitments
        if c.days_until_expiry > 365
    ]
    
    for exp_commitment in commitments_after_365:
        assert exp_commitment not in expiring_within_12, (
            f"Commitment {exp_commitment.commitment.arn} expires in "
            f"{exp_commitment.days_until_expiry} days (>365) but was included "
            f"in get_expiring_within(12) results"
        )
    
    # Property 4: Commitments that already expired (negative days) must NOT be included
    expired_commitments = [
        c for c in timeline.commitments
        if c.days_until_expiry < 0
    ]
    
    for exp_commitment in expired_commitments:
        assert exp_commitment not in expiring_within_12, (
            f"Commitment {exp_commitment.commitment.arn} already expired "
            f"({exp_commitment.days_until_expiry} days) but was included "
            f"in get_expiring_within(12) results"
        )


def service_coverage_strategy():
    """Strategy for generating valid ServiceCoverage instances."""
    # Generate total cost first
    total_cost = st.decimals(
        min_value=Decimal("1000"),
        max_value=Decimal("100000"),
        places=2
    )
    
    # Then generate covered costs that sum to <= total_cost
    @st.composite
    def coverage_with_valid_costs(draw):
        total = draw(total_cost)
        
        # Generate RI and SP covered costs that together don't exceed total
        # Use a ratio to ensure they sum to <= total
        ri_ratio = draw(st.decimals(min_value=Decimal("0"), max_value=Decimal("1"), places=4))
        sp_ratio = draw(st.decimals(min_value=Decimal("0"), max_value=Decimal("1") - ri_ratio, places=4))
        
        ri_covered = (total * ri_ratio).quantize(Decimal("0.01"))
        sp_covered = (total * sp_ratio).quantize(Decimal("0.01"))
        on_demand = total - ri_covered - sp_covered
        
        # Calculate coverage percentages
        if total > Decimal("0"):
            ri_coverage_pct = (ri_covered / total * Decimal("100")).quantize(Decimal("0.01"))
            sp_coverage_pct = (sp_covered / total * Decimal("100")).quantize(Decimal("0.01"))
            total_coverage_pct = (ri_coverage_pct + sp_coverage_pct).quantize(Decimal("0.01"))
        else:
            ri_coverage_pct = Decimal("0")
            sp_coverage_pct = Decimal("0")
            total_coverage_pct = Decimal("0")
        
        service = draw(st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache",
            "AmazonRedshift", "AmazonOpenSearch", "AmazonSageMaker"
        ]))
        
        return ServiceCoverage(
            service=service,
            total_cost=total,
            ri_covered_cost=ri_covered,
            sp_covered_cost=sp_covered,
            on_demand_cost=on_demand,
            ri_coverage_pct=ri_coverage_pct,
            sp_coverage_pct=sp_coverage_pct,
            total_coverage_pct=total_coverage_pct,
            breakdown_by_family={}
        )
    
    return coverage_with_valid_costs()


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    commitments=st.lists(
        existing_commitment_strategy().filter(
            # Only include commitments expiring in the future
            lambda c: c.end_date > date.today()
        ),
        min_size=1,
        max_size=15
    ),
    coverage_dict=st.dictionaries(
        keys=st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache",
            "AmazonRedshift", "AmazonOpenSearch", "AmazonSageMaker"
        ]),
        values=service_coverage_strategy(),
        min_size=1,
        max_size=6
    )
)
def test_property_expiration_coverage_decrease_prediction(commitments, coverage_dict):
    """
    **Feature: ri-sp-purchase-planner, Property 12: 만료 시 Coverage 감소 예측**
    **Validates: Requirements 5.4**
    
    For any 만료 예정 커밋먼트가 있는 월에 대해, 해당 월의 
    MonthlyCoverageProjection.coverage_delta는 0 이하여야 한다 (신규 구매가 없는 경우).
    """
    # Create supplementary data with the generated commitments
    supplementary = SupplementaryData(
        existing_commitments=commitments,
        pricing_data={},
        api_available=True,
        limitations=[],
    )
    
    # Create empty CUR data
    cur_data = NormalizedCURData(
        records=[],
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=0,
    )
    
    # Build timeline
    tracker = ExpirationTracker()
    timeline = tracker.build_timeline(cur_data, supplementary)
    
    # Predict coverage changes
    projections = tracker.predict_coverage_changes(timeline, coverage_dict)
    
    # Property: For any month with expiring commitments, coverage_delta must be <= 0
    # (assuming no new purchases)
    for service, service_projections in projections.items():
        for projection in service_projections:
            # Verify that coverage_delta is non-positive
            assert projection.coverage_delta <= Decimal("0"), (
                f"Service {service}, Month {projection.month}: "
                f"coverage_delta is {projection.coverage_delta}, which is positive. "
                f"When commitments expire without new purchases, coverage should decrease or stay the same. "
                f"Projected coverage: {projection.projected_coverage_pct}%, "
                f"Expiring commitments: {len(projection.expiring_commitments)}"
            )
            
            # Verify that projected coverage is within valid range [0, 100]
            assert Decimal("0") <= projection.projected_coverage_pct <= Decimal("100"), (
                f"Service {service}, Month {projection.month}: "
                f"projected_coverage_pct is {projection.projected_coverage_pct}, "
                f"which is outside the valid range [0, 100]"
            )
            
            # Verify that expiring_commitments list is not empty
            assert len(projection.expiring_commitments) > 0, (
                f"Service {service}, Month {projection.month}: "
                f"projection exists but expiring_commitments list is empty"
            )
            
            # Verify that all expiring commitments in this projection belong to this service
            for exp_commitment in projection.expiring_commitments:
                assert exp_commitment.commitment.service == service, (
                    f"Service {service}, Month {projection.month}: "
                    f"expiring commitment {exp_commitment.commitment.arn} "
                    f"belongs to service {exp_commitment.commitment.service}, not {service}"
                )
            
            # Verify that month format is correct (YYYY-MM)
            assert len(projection.month) == 7 and projection.month[4] == "-", (
                f"Service {service}: Month format is incorrect: {projection.month}. "
                f"Expected format: YYYY-MM"
            )
    
    # Additional property: Verify that only services with expiring commitments have projections
    services_with_expirations = {c.commitment.service for c in timeline.commitments}
    services_with_projections = set(projections.keys())
    
    # All services with projections should have expiring commitments
    assert services_with_projections.issubset(services_with_expirations), (
        f"Services with projections {services_with_projections} "
        f"should be a subset of services with expirations {services_with_expirations}"
    )
    
    # Services with projections should also be in the coverage dict
    assert services_with_projections.issubset(set(coverage_dict.keys())), (
        f"Services with projections {services_with_projections} "
        f"should be a subset of services in coverage dict {set(coverage_dict.keys())}"
    )
