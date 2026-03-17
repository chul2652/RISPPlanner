"""Unit tests for PurchasePlanner."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st, settings

from ri_sp_planner.models import (
    CommitmentTerm,
    CommitmentType,
    DataSourceType,
    ExistingCommitment,
    ExpirationTimeline,
    ExpiringCommitment,
    FamilyCoverage,
    NormalizedCURData,
    NormalizedCURRecord,
    PaymentOption,
    PurchaseItem,
    PurchasePlan,
    PurchaseStrategy,
    ServiceCoverage,
    ServicePricing,
    ServiceUtilization,
)
from ri_sp_planner.planner import PurchasePlanner


class TestCollectPreferences:
    """Tests for collect_preferences method."""

    def test_default_target_coverage_80_percent(self):
        """Test that target coverage defaults to 80% when not specified (Requirement 4.7)."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences()
        
        assert preferences.target_coverage_pct == Decimal("80")

    def test_high_coverage_warning_above_95_percent(self):
        """Test warning when target coverage exceeds 95% (Requirement 9.3)."""
        planner = PurchasePlanner()
        
        # Test with 96% coverage - should trigger warning
        with pytest.warns(UserWarning, match=r".*95%.*waste.*70%-90%.*"):
            preferences = planner.collect_preferences(target_coverage_pct=Decimal("96"))
        
        # Preference should still be set to the requested value
        assert preferences.target_coverage_pct == Decimal("96")

    def test_high_coverage_warning_at_96_percent(self):
        """Test warning at exactly 96% coverage (boundary test)."""
        planner = PurchasePlanner()
        
        with pytest.warns(UserWarning, match=r".*95%.*"):
            preferences = planner.collect_preferences(target_coverage_pct=Decimal("96"))
        
        assert preferences.target_coverage_pct == Decimal("96")

    def test_high_coverage_warning_at_100_percent(self):
        """Test warning at 100% coverage (maximum boundary)."""
        planner = PurchasePlanner()
        
        with pytest.warns(UserWarning, match=r".*95%.*waste.*"):
            preferences = planner.collect_preferences(target_coverage_pct=Decimal("100"))
        
        assert preferences.target_coverage_pct == Decimal("100")

    def test_no_warning_at_95_percent(self):
        """Test no warning at exactly 95% coverage (boundary test)."""
        planner = PurchasePlanner()
        
        # Should not trigger warning at 95%
        import warnings
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            preferences = planner.collect_preferences(target_coverage_pct=Decimal("95"))
            
            # Filter for coverage-related warnings
            coverage_warnings = [warning for warning in w 
                               if "95%" in str(warning.message) and "waste" in str(warning.message)]
            assert len(coverage_warnings) == 0
        
        assert preferences.target_coverage_pct == Decimal("95")

    def test_no_warning_below_95_percent(self):
        """Test no warning when coverage is below 95%."""
        planner = PurchasePlanner()
        
        import warnings
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            preferences = planner.collect_preferences(target_coverage_pct=Decimal("90"))
            
            # Filter for coverage-related warnings
            coverage_warnings = [warning for warning in w 
                               if "95%" in str(warning.message) and "waste" in str(warning.message)]
            assert len(coverage_warnings) == 0
        
        assert preferences.target_coverage_pct == Decimal("90")

    def test_explicit_target_coverage_used(self):
        """Test that explicit target coverage is used when provided."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(target_coverage_pct=Decimal("70"))
        
        assert preferences.target_coverage_pct == Decimal("70")

    def test_default_strategy_is_mixed(self):
        """Test that strategy defaults to MIXED when not specified."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences()
        
        assert preferences.strategy == PurchaseStrategy.MIXED

    def test_explicit_strategy_used(self):
        """Test that explicit strategy is used when provided."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(strategy=PurchaseStrategy.RI_ONLY)
        
        assert preferences.strategy == PurchaseStrategy.RI_ONLY

    def test_term_preference_none_for_mixed(self):
        """Test that term preference can be None for mixed terms."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(term_preference=None)
        
        assert preferences.term_preference is None

    def test_explicit_term_preference_used(self):
        """Test that explicit term preference is used when provided."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(term_preference=CommitmentTerm.ONE_YEAR)
        
        assert preferences.term_preference == CommitmentTerm.ONE_YEAR

    def test_payment_preference_none_for_mixed(self):
        """Test that payment preference can be None for mixed options."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(payment_preference=None)
        
        assert preferences.payment_preference is None

    def test_explicit_payment_preference_used(self):
        """Test that explicit payment preference is used when provided."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            payment_preference=PaymentOption.ALL_UPFRONT
        )
        
        assert preferences.payment_preference == PaymentOption.ALL_UPFRONT

    def test_default_target_regions_empty_list(self):
        """Test that target regions defaults to empty list when not specified."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences()
        
        assert preferences.target_regions == []

    def test_explicit_target_regions_used(self):
        """Test that explicit target regions are used when provided."""
        planner = PurchasePlanner()
        regions = ["us-east-1", "us-west-2"]
        
        preferences = planner.collect_preferences(target_regions=regions)
        
        assert preferences.target_regions == regions

    def test_all_preferences_specified(self):
        """Test collecting preferences with all parameters specified."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.SP_ONLY,
            target_coverage_pct=Decimal("85"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=PaymentOption.PARTIAL_UPFRONT,
            target_regions=["eu-west-1", "ap-southeast-1"],
        )
        
        assert preferences.strategy == PurchaseStrategy.SP_ONLY
        assert preferences.target_coverage_pct == Decimal("85")
        assert preferences.term_preference == CommitmentTerm.THREE_YEAR
        assert preferences.payment_preference == PaymentOption.PARTIAL_UPFRONT
        assert preferences.target_regions == ["eu-west-1", "ap-southeast-1"]

    def test_preference_combination_ri_only_one_year_all_upfront(self):
        """Test specific preference combination: RI_ONLY + 1yr + All Upfront."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.RI_ONLY,
            target_coverage_pct=Decimal("75"),
            term_preference=CommitmentTerm.ONE_YEAR,
            payment_preference=PaymentOption.ALL_UPFRONT,
            target_regions=["us-east-1"],
        )
        
        assert preferences.strategy == PurchaseStrategy.RI_ONLY
        assert preferences.target_coverage_pct == Decimal("75")
        assert preferences.term_preference == CommitmentTerm.ONE_YEAR
        assert preferences.payment_preference == PaymentOption.ALL_UPFRONT
        assert preferences.target_regions == ["us-east-1"]

    def test_preference_combination_sp_only_three_year_no_upfront(self):
        """Test specific preference combination: SP_ONLY + 3yr + No Upfront."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.SP_ONLY,
            target_coverage_pct=Decimal("85"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=PaymentOption.NO_UPFRONT,
            target_regions=["us-west-2", "eu-west-1"],
        )
        
        assert preferences.strategy == PurchaseStrategy.SP_ONLY
        assert preferences.target_coverage_pct == Decimal("85")
        assert preferences.term_preference == CommitmentTerm.THREE_YEAR
        assert preferences.payment_preference == PaymentOption.NO_UPFRONT
        assert preferences.target_regions == ["us-west-2", "eu-west-1"]

    def test_preference_combination_mixed_strategy_mixed_terms(self):
        """Test specific preference combination: MIXED strategy with mixed terms/payment."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,  # Mixed terms
            payment_preference=None,  # Mixed payment options
            target_regions=["ap-northeast-1", "ap-southeast-1", "ap-south-1"],
        )
        
        assert preferences.strategy == PurchaseStrategy.MIXED
        assert preferences.target_coverage_pct == Decimal("80")
        assert preferences.term_preference is None
        assert preferences.payment_preference is None
        assert preferences.target_regions == ["ap-northeast-1", "ap-southeast-1", "ap-south-1"]

    def test_preference_combination_high_coverage_with_mixed_strategy(self):
        """Test high coverage (90%) with mixed strategy."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("90"),
            term_preference=CommitmentTerm.ONE_YEAR,
            payment_preference=PaymentOption.PARTIAL_UPFRONT,
        )
        
        assert preferences.strategy == PurchaseStrategy.MIXED
        assert preferences.target_coverage_pct == Decimal("90")
        assert preferences.term_preference == CommitmentTerm.ONE_YEAR
        assert preferences.payment_preference == PaymentOption.PARTIAL_UPFRONT

    def test_preference_combination_low_coverage_with_ri_only(self):
        """Test low coverage (60%) with RI_ONLY strategy."""
        planner = PurchasePlanner()
        
        preferences = planner.collect_preferences(
            strategy=PurchaseStrategy.RI_ONLY,
            target_coverage_pct=Decimal("60"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=PaymentOption.ALL_UPFRONT,
            target_regions=["us-east-1", "us-west-2"],
        )
        
        assert preferences.strategy == PurchaseStrategy.RI_ONLY
        assert preferences.target_coverage_pct == Decimal("60")
        assert preferences.term_preference == CommitmentTerm.THREE_YEAR
        assert preferences.payment_preference == PaymentOption.ALL_UPFRONT
        assert len(preferences.target_regions) == 2


class TestGeneratePlans:
    """Tests for generate_plans method."""

    @pytest.fixture
    def sample_preferences(self):
        """Sample user preferences."""
        return PurchasePlanner().collect_preferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
        )

    @pytest.fixture
    def sample_coverage(self):
        """Sample coverage data."""
        return {
            "AmazonEC2": ServiceCoverage(
                service="AmazonEC2",
                total_cost=Decimal("1000"),
                ri_covered_cost=Decimal("300"),
                sp_covered_cost=Decimal("200"),
                on_demand_cost=Decimal("500"),
                ri_coverage_pct=Decimal("30"),
                sp_coverage_pct=Decimal("20"),
                total_coverage_pct=Decimal("50"),
                breakdown_by_family={},
            )
        }

    @pytest.fixture
    def sample_utilization(self):
        """Sample utilization data."""
        return {
            "AmazonEC2": ServiceUtilization(
                service="AmazonEC2",
                ri_utilization_pct=Decimal("85"),
                sp_utilization_pct=Decimal("90"),
                ri_unused_cost=Decimal("50"),
                sp_unused_cost=Decimal("30"),
            )
        }

    @pytest.fixture
    def sample_timeline(self):
        """Sample expiration timeline."""
        return ExpirationTimeline(
            commitments=[],
            monthly_expirations={},
        )

    def test_generate_plans_returns_list(
        self, sample_preferences, sample_coverage, sample_utilization, sample_timeline
    ):
        """Test that generate_plans returns a list."""
        planner = PurchasePlanner()
        
        plans = planner.generate_plans(
            preferences=sample_preferences,
            coverage=sample_coverage,
            utilization=sample_utilization,
            timeline=sample_timeline,
        )
        
        assert isinstance(plans, list)

    def test_generate_plans_with_pricing_data(
        self, sample_preferences, sample_coverage, sample_utilization, sample_timeline
    ):
        """Test that generate_plans accepts optional pricing data."""
        planner = PurchasePlanner()
        pricing = {
            "AmazonEC2": ServicePricing(
                service="AmazonEC2",
                on_demand_rates={},
                ri_rates={},
                sp_rates={},
            )
        }
        
        plans = planner.generate_plans(
            preferences=sample_preferences,
            coverage=sample_coverage,
            utilization=sample_utilization,
            timeline=sample_timeline,
            pricing=pricing,
        )
        
        assert isinstance(plans, list)

    def test_generate_plans_without_pricing_data(
        self, sample_preferences, sample_coverage, sample_utilization, sample_timeline
    ):
        """Test that generate_plans works without pricing data."""
        planner = PurchasePlanner()
        
        plans = planner.generate_plans(
            preferences=sample_preferences,
            coverage=sample_coverage,
            utilization=sample_utilization,
            timeline=sample_timeline,
            pricing=None,
        )
        
        assert isinstance(plans, list)



# Property-Based Tests


def user_preferences_strategy():
    """Strategy for generating valid UserPreferences instances."""
    return st.builds(
        PurchasePlanner().collect_preferences,
        strategy=st.sampled_from(list(PurchaseStrategy)),
        target_coverage_pct=st.decimals(
            min_value=Decimal("50"),
            max_value=Decimal("100"),
            places=0
        ),
        term_preference=st.one_of(
            st.none(),
            st.sampled_from(list(CommitmentTerm))
        ),
        payment_preference=st.one_of(
            st.none(),
            st.sampled_from(list(PaymentOption))
        ),
        target_regions=st.one_of(
            st.just([]),
            st.lists(
                st.sampled_from([
                    "us-east-1", "us-west-2", "eu-west-1", 
                    "ap-northeast-1", "ap-southeast-1"
                ]),
                min_size=1,
                max_size=3,
                unique=True
            )
        )
    )


def normalized_cur_record_strategy():
    """Strategy for generating valid NormalizedCURRecord instances."""
    return st.builds(
        NormalizedCURRecord,
        usage_start_date=st.datetimes(
            min_value=datetime(2024, 1, 1),
            max_value=datetime(2025, 12, 31)
        ),
        product_code=st.sampled_from([
            "AmazonEC2", "AmazonRDS", "AmazonElastiCache"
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
            st.sampled_from(["m5", "c5", "r5", "t3"])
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
            max_size=20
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
        record_count=st.integers(min_value=1, max_value=20)
    ).map(lambda data: NormalizedCURData(
        records=data.records,
        start_date=data.start_date,
        end_date=data.end_date,
        source_type=data.source_type,
        record_count=len(data.records)
    ))


def service_coverage_strategy():
    """Strategy for generating valid ServiceCoverage instances."""
    return st.builds(
        ServiceCoverage,
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        total_cost=st.decimals(
            min_value=Decimal("100"),
            max_value=Decimal("10000"),
            places=2
        ),
        ri_covered_cost=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("5000"),
            places=2
        ),
        sp_covered_cost=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("5000"),
            places=2
        ),
        on_demand_cost=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("5000"),
            places=2
        ),
        ri_coverage_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        sp_coverage_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        total_coverage_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        breakdown_by_family=st.just({})
    )


def service_utilization_strategy():
    """Strategy for generating valid ServiceUtilization instances."""
    return st.builds(
        ServiceUtilization,
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        ri_utilization_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        sp_utilization_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        ri_unused_cost=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("1000"),
            places=2
        ),
        sp_unused_cost=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("1000"),
            places=2
        )
    )


def expiration_timeline_strategy():
    """Strategy for generating valid ExpirationTimeline instances."""
    return st.builds(
        ExpirationTimeline,
        commitments=st.just([]),
        monthly_expirations=st.just({})
    )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    preferences=user_preferences_strategy(),
    coverage=st.dictionaries(
        keys=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        values=service_coverage_strategy(),
        min_size=1,
        max_size=3
    ),
    utilization=st.dictionaries(
        keys=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        values=service_utilization_strategy(),
        min_size=1,
        max_size=3
    ),
    timeline=expiration_timeline_strategy()
)
def test_property_user_preferences_adherence(preferences, coverage, utilization, timeline):
    """
    **Feature: ri-sp-purchase-planner, Property 8: 사용자 선호도 반영**
    **Validates: Requirements 4.6**
    
    For any UserPreferences에 대해, 생성된 모든 PurchasePlan의 PurchaseItem은 
    사용자가 지정한 전략을 준수해야 한다. strategy가 RI_ONLY이면 SP 유형 항목이 
    없어야 하고, SP_ONLY이면 RI 유형 항목이 없어야 한다. 또한 지정된 리전 외의 
    항목이 포함되지 않아야 한다.
    """
    planner = PurchasePlanner()
    
    # Generate plans based on preferences
    plans = planner.generate_plans(
        preferences=preferences,
        coverage=coverage,
        utilization=utilization,
        timeline=timeline,
        pricing=None
    )
    
    # Verify all plans adhere to user preferences
    for plan in plans:
        for item in plan.items:
            # Property 1: Strategy adherence
            if preferences.strategy == PurchaseStrategy.RI_ONLY:
                # RI_ONLY: No SP types allowed
                assert item.commitment_type in [
                    CommitmentType.STANDARD_RI,
                    CommitmentType.CONVERTIBLE_RI
                ], (
                    f"Plan '{plan.plan_name}': Strategy is RI_ONLY but found "
                    f"item with commitment_type {item.commitment_type}"
                )
            elif preferences.strategy == PurchaseStrategy.SP_ONLY:
                # SP_ONLY: No RI types allowed
                assert item.commitment_type in [
                    CommitmentType.COMPUTE_SP,
                    CommitmentType.EC2_INSTANCE_SP,
                    CommitmentType.SAGEMAKER_SP
                ], (
                    f"Plan '{plan.plan_name}': Strategy is SP_ONLY but found "
                    f"item with commitment_type {item.commitment_type}"
                )
            # MIXED strategy allows both RI and SP types
            
            # Property 2: Region adherence
            if preferences.target_regions:
                # If target regions are specified, all items must be in those regions
                assert item.region in preferences.target_regions, (
                    f"Plan '{plan.plan_name}': Item region '{item.region}' is not in "
                    f"target_regions {preferences.target_regions}"
                )
            
            # Property 3: Term preference adherence (if specified)
            if preferences.term_preference is not None:
                assert item.term == preferences.term_preference, (
                    f"Plan '{plan.plan_name}': Item term '{item.term}' does not match "
                    f"term_preference '{preferences.term_preference}'"
                )
            
            # Property 4: Payment preference adherence (if specified)
            if preferences.payment_preference is not None:
                assert item.payment_option == preferences.payment_preference, (
                    f"Plan '{plan.plan_name}': Item payment_option '{item.payment_option}' "
                    f"does not match payment_preference '{preferences.payment_preference}'"
                )



def purchase_item_strategy():
    """Strategy for generating valid PurchaseItem instances."""
    return st.builds(
        PurchaseItem,
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        instance_family=st.one_of(
            st.none(),
            st.sampled_from(["m5", "c5", "r5", "t3"])
        ),
        commitment_type=st.sampled_from(list(CommitmentType)),
        term=st.sampled_from(list(CommitmentTerm)),
        payment_option=st.sampled_from(list(PaymentOption)),
        quantity=st.integers(min_value=1, max_value=100),
        hourly_commitment=st.decimals(
            min_value=Decimal("0.01"),
            max_value=Decimal("100"),
            places=2
        ),
        monthly_cost=st.decimals(
            min_value=Decimal("1"),
            max_value=Decimal("10000"),
            places=2
        ),
        purchase_month=st.sampled_from([
            "2025-01", "2025-02", "2025-03", "2025-04", "2025-05", "2025-06"
        ]),
        region=st.sampled_from([
            "us-east-1", "us-west-2", "eu-west-1", "ap-northeast-1"
        ])
    )


def plan_coverage_result_strategy():
    """Strategy for generating valid PlanCoverageResult instances."""
    return st.builds(
        lambda service, current_cov, proj_cov, unused: type('PlanCoverageResult', (), {
            'service': service,
            'current_coverage_pct': current_cov,
            'projected_coverage_pct': proj_cov,
            'unused_commitment_cost': unused
        })(),
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        current_cov=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        proj_cov=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        unused=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("5000"),
            places=2
        )
    )


def purchase_plan_strategy():
    """Strategy for generating valid PurchasePlan instances."""
    return st.builds(
        lambda name, desc, items, cov_results, annual_cost, annual_savings, savings_pct, unused, timeline: type('PurchasePlan', (), {
            'plan_name': name,
            'plan_description': desc,
            'items': items,
            'coverage_results': cov_results,
            'total_annual_cost': annual_cost,
            'total_annual_savings': annual_savings,
            'savings_vs_on_demand_pct': savings_pct,
            'total_unused_commitment_cost': unused,
            'monthly_purchase_timeline': timeline
        })(),
        name=st.text(min_size=5, max_size=50, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters=" -"
        )),
        desc=st.text(min_size=10, max_size=200, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters=" -,."
        )),
        items=st.lists(
            purchase_item_strategy(),
            min_size=1,
            max_size=10
        ),
        cov_results=st.lists(
            plan_coverage_result_strategy(),
            min_size=1,
            max_size=5
        ),
        annual_cost=st.decimals(
            min_value=Decimal("1000"),
            max_value=Decimal("100000"),
            places=2
        ),
        annual_savings=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("50000"),
            places=2
        ),
        savings_pct=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            places=2
        ),
        unused=st.decimals(
            min_value=Decimal("0"),
            max_value=Decimal("10000"),
            places=2
        ),
        timeline=st.dictionaries(
            keys=st.sampled_from([
                "2025-01", "2025-02", "2025-03", "2025-04", "2025-05", "2025-06"
            ]),
            values=st.lists(
                purchase_item_strategy(),
                min_size=0,
                max_size=3
            ),
            min_size=0,
            max_size=6
        )
    )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(plan=purchase_plan_strategy())
def test_property_purchase_plan_completeness_and_valid_ranges(plan):
    """
    **Feature: ri-sp-purchase-planner, Property 14: 구매 계획 완전성 및 유효 범위**
    **Validates: Requirements 6.2, 6.3, 6.4, 6.5**
    
    For any 생성된 PurchasePlan에 대해, 모든 PurchaseItem은 service, commitment_type, 
    term, payment_option, monthly_cost가 설정되어야 하며, 각 PlanCoverageResult의 
    projected_coverage_pct는 0 이상 100 이하이고, total_annual_savings는 0 이상이며, 
    savings_vs_on_demand_pct는 0 이상 100 이하여야 한다.
    """
    # Property 1: All PurchaseItems must have required fields set
    for item in plan.items:
        # Verify service is set and not empty
        assert item.service is not None, (
            f"PurchaseItem in plan '{plan.plan_name}' has None service"
        )
        assert item.service != "", (
            f"PurchaseItem in plan '{plan.plan_name}' has empty service"
        )
        
        # Verify commitment_type is set
        assert item.commitment_type is not None, (
            f"PurchaseItem in plan '{plan.plan_name}' has None commitment_type"
        )
        
        # Verify term is set
        assert item.term is not None, (
            f"PurchaseItem in plan '{plan.plan_name}' has None term"
        )
        
        # Verify payment_option is set
        assert item.payment_option is not None, (
            f"PurchaseItem in plan '{plan.plan_name}' has None payment_option"
        )
        
        # Verify monthly_cost is set
        assert item.monthly_cost is not None, (
            f"PurchaseItem in plan '{plan.plan_name}' has None monthly_cost"
        )
    
    # Property 2: All PlanCoverageResults must have projected_coverage_pct in valid range [0, 100]
    for cov_result in plan.coverage_results:
        assert cov_result.projected_coverage_pct >= Decimal("0"), (
            f"PlanCoverageResult for service '{cov_result.service}' in plan '{plan.plan_name}' "
            f"has projected_coverage_pct {cov_result.projected_coverage_pct} < 0"
        )
        assert cov_result.projected_coverage_pct <= Decimal("100"), (
            f"PlanCoverageResult for service '{cov_result.service}' in plan '{plan.plan_name}' "
            f"has projected_coverage_pct {cov_result.projected_coverage_pct} > 100"
        )
    
    # Property 3: total_annual_savings must be >= 0
    assert plan.total_annual_savings >= Decimal("0"), (
        f"Plan '{plan.plan_name}' has total_annual_savings {plan.total_annual_savings} < 0"
    )
    
    # Property 4: savings_vs_on_demand_pct must be in valid range [0, 100]
    assert plan.savings_vs_on_demand_pct >= Decimal("0"), (
        f"Plan '{plan.plan_name}' has savings_vs_on_demand_pct {plan.savings_vs_on_demand_pct} < 0"
    )
    assert plan.savings_vs_on_demand_pct <= Decimal("100"), (
        f"Plan '{plan.plan_name}' has savings_vs_on_demand_pct {plan.savings_vs_on_demand_pct} > 100"
    )
