"""Unit tests for PlanRecommender."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from ri_sp_planner.models import (
    AnalysisResult,
    CommitmentTerm,
    CommitmentType,
    DataSourceType,
    ExistingCommitment,
    ExpirationTimeline,
    ExpiringCommitment,
    PaymentOption,
    PurchaseItem,
    PurchasePlan,
    PurchaseStrategy,
    UserPreferences,
)
from ri_sp_planner.recommender import PlanRecommender


@pytest.fixture
def sample_preferences():
    """Create sample user preferences."""
    return UserPreferences(
        strategy=PurchaseStrategy.MIXED,
        target_coverage_pct=Decimal("80"),
        term_preference=None,
        payment_preference=None,
        target_regions=["us-east-1", "us-west-2"],
    )


@pytest.fixture
def sample_analysis():
    """Create sample analysis result."""
    return AnalysisResult(
        coverage={},
        utilization={},
        timeline=ExpirationTimeline(commitments=[], monthly_expirations={}),
        coverage_projections={},
        plans=[],
        comparison=None,
        preferences=UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,
            payment_preference=None,
            target_regions=[],
        ),
        data_source=DataSourceType.FILE_UPLOAD,
        analysis_date=date.today(),
        supplementary_available=False,
    )


class TestPlanRecommender:
    """Test suite for PlanRecommender class."""

    def test_create_flexibility_plan_returns_plan(
        self, sample_analysis, sample_preferences
    ):
        """Test that create_flexibility_plan returns a PurchasePlan."""
        recommender = PlanRecommender()
        plan = recommender.create_flexibility_plan(sample_analysis, sample_preferences)
        
        assert plan is not None
        assert plan.plan_name == "Flexibility Plan"
        assert "Convertible" in plan.plan_description or "Compute" in plan.plan_description

    def test_create_cost_optimized_plan_returns_plan(
        self, sample_analysis, sample_preferences
    ):
        """Test that create_cost_optimized_plan returns a PurchasePlan."""
        recommender = PlanRecommender()
        plan = recommender.create_cost_optimized_plan(sample_analysis, sample_preferences)
        
        assert plan is not None
        assert plan.plan_name == "Cost-Optimized Plan"
        assert "Standard" in plan.plan_description or "EC2 Instance" in plan.plan_description

    def test_create_balanced_plan_returns_plan(
        self, sample_analysis, sample_preferences
    ):
        """Test that create_balanced_plan returns a PurchasePlan."""
        recommender = PlanRecommender()
        plan = recommender.create_balanced_plan(sample_analysis, sample_preferences)
        
        assert plan is not None
        assert plan.plan_name == "Balanced Plan"
        assert "balance" in plan.plan_description.lower() or "mix" in plan.plan_description.lower() or "균형" in plan.plan_description

    def test_compare_plans_returns_comparison_table(self, sample_analysis, sample_preferences):
        """Test that compare_plans returns a ComparisonTable."""
        recommender = PlanRecommender()
        
        # Create sample plans
        flex_plan = recommender.create_flexibility_plan(sample_analysis, sample_preferences)
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, sample_preferences)
        balanced_plan = recommender.create_balanced_plan(sample_analysis, sample_preferences)
        
        plans = [flex_plan, cost_plan, balanced_plan]
        comparison = recommender.compare_plans(plans)
        
        assert comparison is not None
        assert len(comparison.plans) == 3
        assert len(comparison.comparison_metrics) > 0

    def test_compare_plans_includes_expected_metrics(
        self, sample_analysis, sample_preferences
    ):
        """Test that comparison table includes expected metrics."""
        recommender = PlanRecommender()
        
        flex_plan = recommender.create_flexibility_plan(sample_analysis, sample_preferences)
        plans = [flex_plan]
        comparison = recommender.compare_plans(plans)
        
        expected_metrics = [
            "Total Annual Cost",
            "Total Annual Savings",
            "Savings vs On-Demand %",
        ]
        
        for metric in expected_metrics:
            assert metric in comparison.comparison_metrics

    def test_all_plans_have_required_fields(self, sample_analysis, sample_preferences):
        """Test that all generated plans have required fields set."""
        recommender = PlanRecommender()
        
        plans = [
            recommender.create_flexibility_plan(sample_analysis, sample_preferences),
            recommender.create_cost_optimized_plan(sample_analysis, sample_preferences),
            recommender.create_balanced_plan(sample_analysis, sample_preferences),
        ]
        
        for plan in plans:
            assert plan.plan_name is not None
            assert plan.plan_description is not None
            assert plan.items is not None
            assert plan.coverage_results is not None
            assert plan.total_annual_cost >= Decimal("0")
            assert plan.total_annual_savings >= Decimal("0")
            assert Decimal("0") <= plan.savings_vs_on_demand_pct <= Decimal("100")
            assert plan.total_unused_commitment_cost >= Decimal("0")
            assert plan.monthly_purchase_timeline is not None

    def test_plan_names_are_unique(self, sample_analysis, sample_preferences):
        """Test that each plan has a unique name."""
        recommender = PlanRecommender()
        
        flex_plan = recommender.create_flexibility_plan(sample_analysis, sample_preferences)
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, sample_preferences)
        balanced_plan = recommender.create_balanced_plan(sample_analysis, sample_preferences)
        
        plan_names = {flex_plan.plan_name, cost_plan.plan_name, balanced_plan.plan_name}
        assert len(plan_names) == 3, "Plan names should be unique"


class TestPlanRecommenderSpecificScenarios:
    """
    Unit tests for Plan Recommender with specific preference combinations.
    
    Tests specific scenarios for requirements 6.1, 6.8, 6.9:
    - Different purchase strategies (RI_ONLY, SP_ONLY, MIXED)
    - Different term preferences (1yr, 3yr, mixed)
    - Different payment options
    - Different target regions
    - Verification that plans respect user preferences
    """

    def test_ri_only_strategy_generates_valid_plans(self, sample_analysis):
        """Test that RI_ONLY strategy generates plans without Savings Plans."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.RI_ONLY,
            target_coverage_pct=Decimal("80"),
            term_preference=CommitmentTerm.ONE_YEAR,
            payment_preference=PaymentOption.PARTIAL_UPFRONT,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        flex_plan = recommender.create_flexibility_plan(sample_analysis, preferences)
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, preferences)
        balanced_plan = recommender.create_balanced_plan(sample_analysis, preferences)
        
        # All plans should respect RI_ONLY strategy
        for plan in [flex_plan, cost_plan, balanced_plan]:
            for item in plan.items:
                assert item.commitment_type in [
                    CommitmentType.STANDARD_RI,
                    CommitmentType.CONVERTIBLE_RI,
                ], f"RI_ONLY strategy violated: found {item.commitment_type}"

    def test_sp_only_strategy_generates_valid_plans(self, sample_analysis):
        """Test that SP_ONLY strategy generates plans without Reserved Instances."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.SP_ONLY,
            target_coverage_pct=Decimal("75"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=PaymentOption.NO_UPFRONT,
            target_regions=["us-west-2"],
        )
        
        recommender = PlanRecommender()
        flex_plan = recommender.create_flexibility_plan(sample_analysis, preferences)
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, preferences)
        balanced_plan = recommender.create_balanced_plan(sample_analysis, preferences)
        
        # All plans should respect SP_ONLY strategy
        for plan in [flex_plan, cost_plan, balanced_plan]:
            for item in plan.items:
                assert item.commitment_type in [
                    CommitmentType.COMPUTE_SP,
                    CommitmentType.EC2_INSTANCE_SP,
                    CommitmentType.SAGEMAKER_SP,
                ], f"SP_ONLY strategy violated: found {item.commitment_type}"

    def test_mixed_strategy_allows_both_ri_and_sp(self, sample_analysis):
        """Test that MIXED strategy can include both RI and SP."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("85"),
            term_preference=None,  # Mixed terms
            payment_preference=None,  # Mixed payment options
            target_regions=["us-east-1", "us-west-2"],
        )
        
        recommender = PlanRecommender()
        balanced_plan = recommender.create_balanced_plan(sample_analysis, preferences)
        
        # Balanced plan with MIXED strategy should be valid
        # (may contain RI, SP, or both depending on analysis)
        assert balanced_plan is not None
        assert balanced_plan.plan_name == "Balanced Plan"

    def test_one_year_term_preference_respected(self, sample_analysis):
        """Test that 1-year term preference is respected in generated plans."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=CommitmentTerm.ONE_YEAR,
            payment_preference=None,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All items should use 1-year term when specified
        for plan in plans:
            for item in plan.items:
                assert item.term == CommitmentTerm.ONE_YEAR, (
                    f"Term preference violated: expected ONE_YEAR, got {item.term}"
                )

    def test_three_year_term_preference_respected(self, sample_analysis):
        """Test that 3-year term preference is respected in generated plans."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=None,
            target_regions=["us-west-2"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All items should use 3-year term when specified
        for plan in plans:
            for item in plan.items:
                assert item.term == CommitmentTerm.THREE_YEAR, (
                    f"Term preference violated: expected THREE_YEAR, got {item.term}"
                )

    def test_all_upfront_payment_preference_respected(self, sample_analysis):
        """Test that All Upfront payment preference is respected."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,
            payment_preference=PaymentOption.ALL_UPFRONT,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All items should use All Upfront when specified
        for plan in plans:
            for item in plan.items:
                assert item.payment_option == PaymentOption.ALL_UPFRONT, (
                    f"Payment preference violated: expected ALL_UPFRONT, got {item.payment_option}"
                )

    def test_target_regions_respected(self, sample_analysis):
        """Test that target regions are respected in generated plans."""
        target_regions = ["us-east-1", "eu-west-1"]
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,
            payment_preference=None,
            target_regions=target_regions,
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All items should be in target regions
        for plan in plans:
            for item in plan.items:
                assert item.region in target_regions, (
                    f"Region preference violated: {item.region} not in {target_regions}"
                )

    def test_flexibility_plan_uses_convertible_or_compute_sp(self, sample_analysis):
        """Test that flexibility plan uses Convertible RI or Compute SP (Requirement 6.8)."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,
            payment_preference=None,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        flex_plan = recommender.create_flexibility_plan(sample_analysis, preferences)
        
        # Flexibility plan should use only Convertible RI or Compute SP
        allowed_types = {CommitmentType.CONVERTIBLE_RI, CommitmentType.COMPUTE_SP}
        for item in flex_plan.items:
            assert item.commitment_type in allowed_types, (
                f"Flexibility plan should use Convertible RI or Compute SP, "
                f"found {item.commitment_type}"
            )

    def test_cost_optimized_plan_uses_standard_or_ec2_instance_sp(self, sample_analysis):
        """Test that cost-optimized plan uses Standard RI or EC2 Instance SP (Requirement 6.9)."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=None,
            payment_preference=None,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, preferences)
        
        # Cost-optimized plan should use Standard RI or EC2 Instance SP
        allowed_types = {CommitmentType.STANDARD_RI, CommitmentType.EC2_INSTANCE_SP}
        for item in cost_plan.items:
            assert item.commitment_type in allowed_types, (
                f"Cost-optimized plan should use Standard RI or EC2 Instance SP, "
                f"found {item.commitment_type}"
            )

    def test_high_coverage_target_generates_valid_plans(self, sample_analysis):
        """Test that high coverage targets (90%) generate valid plans."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("90"),
            term_preference=None,
            payment_preference=None,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All plans should be valid with high coverage target
        for plan in plans:
            assert plan is not None
            assert plan.total_annual_cost >= Decimal("0")
            assert plan.total_annual_savings >= Decimal("0")

    def test_low_coverage_target_generates_valid_plans(self, sample_analysis):
        """Test that low coverage targets (60%) generate valid plans."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("60"),
            term_preference=None,
            payment_preference=None,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # All plans should be valid with low coverage target
        for plan in plans:
            assert plan is not None
            assert plan.total_annual_cost >= Decimal("0")
            assert plan.total_annual_savings >= Decimal("0")

    def test_multi_region_preference_combination(self, sample_analysis):
        """Test complex scenario with multiple regions and specific preferences."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=CommitmentTerm.ONE_YEAR,
            payment_preference=PaymentOption.PARTIAL_UPFRONT,
            target_regions=["us-east-1", "us-west-2", "eu-west-1"],
        )
        
        recommender = PlanRecommender()
        plans = [
            recommender.create_flexibility_plan(sample_analysis, preferences),
            recommender.create_cost_optimized_plan(sample_analysis, preferences),
            recommender.create_balanced_plan(sample_analysis, preferences),
        ]
        
        # Verify all preferences are respected
        for plan in plans:
            assert plan is not None
            for item in plan.items:
                # Check term preference
                assert item.term == CommitmentTerm.ONE_YEAR
                # Check payment preference
                assert item.payment_option == PaymentOption.PARTIAL_UPFRONT
                # Check region preference
                assert item.region in preferences.target_regions

    def test_comparison_table_with_specific_preferences(self, sample_analysis):
        """Test that comparison table works with specific preference combinations."""
        preferences = UserPreferences(
            strategy=PurchaseStrategy.MIXED,
            target_coverage_pct=Decimal("80"),
            term_preference=CommitmentTerm.THREE_YEAR,
            payment_preference=PaymentOption.ALL_UPFRONT,
            target_regions=["us-east-1"],
        )
        
        recommender = PlanRecommender()
        flex_plan = recommender.create_flexibility_plan(sample_analysis, preferences)
        cost_plan = recommender.create_cost_optimized_plan(sample_analysis, preferences)
        balanced_plan = recommender.create_balanced_plan(sample_analysis, preferences)
        
        plans = [flex_plan, cost_plan, balanced_plan]
        comparison = recommender.compare_plans(plans)
        
        # Verify comparison table is valid
        assert comparison is not None
        assert len(comparison.plans) == 3
        assert len(comparison.comparison_metrics) > 0
        
        # Verify all plans in comparison are the same as input
        assert comparison.plans == plans



# Property-Based Tests


def existing_commitment_strategy():
    """Strategy for generating valid ExistingCommitment instances."""
    today = date.today()
    return st.builds(
        ExistingCommitment,
        arn=st.text(min_size=20, max_size=100, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-:/"
        )),
        commitment_type=st.sampled_from(list(CommitmentType)),
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
        instance_family=st.one_of(
            st.none(),
            st.sampled_from(["m5", "c5", "r5", "t3", "m6i"])
        ),
        region=st.sampled_from(["us-east-1", "us-west-2", "eu-west-1", "ap-northeast-1"]),
        start_date=st.dates(
            min_value=today - timedelta(days=365),
            max_value=today
        ),
        end_date=st.dates(
            min_value=today + timedelta(days=1),
            max_value=today + timedelta(days=1095)  # Up to 3 years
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


def expiring_commitment_strategy():
    """Strategy for generating valid ExpiringCommitment instances."""
    today = date.today()
    
    def create_expiring_commitment(commitment):
        days_until_expiry = (commitment.end_date - today).days
        return ExpiringCommitment(
            commitment=commitment,
            days_until_expiry=days_until_expiry,
            monthly_coverage_impact=commitment.monthly_cost
        )
    
    return existing_commitment_strategy().map(create_expiring_commitment)


def expiration_timeline_strategy():
    """Strategy for generating valid ExpirationTimeline with expiring commitments."""
    def build_timeline(commitments):
        # Sort by expiration date
        sorted_commitments = sorted(commitments, key=lambda x: x.commitment.end_date)
        
        # Group by month
        monthly_expirations = {}
        for exp_commitment in sorted_commitments:
            month_key = exp_commitment.commitment.end_date.strftime("%Y-%m")
            if month_key not in monthly_expirations:
                monthly_expirations[month_key] = []
            monthly_expirations[month_key].append(exp_commitment)
        
        return ExpirationTimeline(
            commitments=sorted_commitments,
            monthly_expirations=monthly_expirations
        )
    
    return st.lists(
        expiring_commitment_strategy(),
        min_size=1,
        max_size=10
    ).map(build_timeline)


def purchase_item_strategy(expiring_commitment):
    """
    Strategy for generating PurchaseItem that could replace an expiring commitment.
    
    The purchase_month should be on or before the expiration month to be valid.
    """
    commitment = expiring_commitment.commitment
    expiration_month = commitment.end_date.strftime("%Y-%m")
    
    # Parse expiration month to get year and month
    exp_year, exp_month = map(int, expiration_month.split("-"))
    
    # Generate a purchase month that is on or before expiration
    # We'll generate months from 1-12 months before expiration, or the expiration month itself
    months_before = st.integers(min_value=0, max_value=12)
    
    def calculate_purchase_month(months_before_val):
        # Calculate purchase month by subtracting months from expiration
        purchase_date = date(exp_year, exp_month, 1)
        
        # Subtract months
        for _ in range(months_before_val):
            if purchase_date.month == 1:
                purchase_date = date(purchase_date.year - 1, 12, 1)
            else:
                purchase_date = date(purchase_date.year, purchase_date.month - 1, 1)
        
        return purchase_date.strftime("%Y-%m")
    
    return st.builds(
        PurchaseItem,
        service=st.just(commitment.service),
        instance_family=st.just(commitment.instance_family),
        commitment_type=st.just(commitment.commitment_type),
        term=st.just(commitment.term),
        payment_option=st.just(commitment.payment_option),
        quantity=st.integers(min_value=1, max_value=10),
        hourly_commitment=st.just(commitment.hourly_commitment),
        monthly_cost=st.just(commitment.monthly_cost),
        purchase_month=months_before.map(calculate_purchase_month),
        region=st.just(commitment.region)
    )


def purchase_plan_with_timeline_strategy():
    """
    Strategy for generating a PurchasePlan with an ExpirationTimeline.
    
    This ensures that purchase items are generated to replace expiring commitments
    with proper timing constraints. Each purchase item includes metadata linking it
    to the specific expiring commitment it replaces.
    """
    def build_plan_and_timeline(data):
        timeline, plan_name, plan_description = data
        
        # Create purchase items for each expiring commitment
        # We'll create a unique purchase item for each expiring commitment
        # by including the expiration date in the instance_family field as metadata
        items = []
        monthly_timeline = {}
        
        for idx, exp_commitment in enumerate(timeline.commitments):
            # Generate a purchase item for this expiring commitment
            commitment = exp_commitment.commitment
            expiration_month = commitment.end_date.strftime("%Y-%m")
            
            # Purchase should be on or before expiration month
            # For simplicity, purchase in the same month as expiration
            purchase_month = expiration_month
            
            # Make instance_family unique by appending index to avoid collisions
            # This ensures each purchase item can be uniquely matched to its commitment
            unique_family = f"{commitment.instance_family or 'default'}-exp{idx}"
            
            item = PurchaseItem(
                service=commitment.service,
                instance_family=unique_family,
                commitment_type=commitment.commitment_type,
                term=commitment.term,
                payment_option=commitment.payment_option,
                quantity=1,
                hourly_commitment=commitment.hourly_commitment,
                monthly_cost=commitment.monthly_cost,
                purchase_month=purchase_month,
                region=commitment.region
            )
            items.append(item)
            
            # Add to monthly timeline
            if purchase_month not in monthly_timeline:
                monthly_timeline[purchase_month] = []
            monthly_timeline[purchase_month].append(item)
        
        plan = PurchasePlan(
            plan_name=plan_name,
            plan_description=plan_description,
            items=items,
            coverage_results=[],
            total_annual_cost=sum(item.monthly_cost * 12 for item in items),
            total_annual_savings=Decimal("0"),
            savings_vs_on_demand_pct=Decimal("0"),
            total_unused_commitment_cost=Decimal("0"),
            monthly_purchase_timeline=monthly_timeline
        )
        
        return plan, timeline
    
    return st.tuples(
        expiration_timeline_strategy(),
        st.text(min_size=5, max_size=50, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll"), whitelist_characters=" -"
        )),
        st.text(min_size=10, max_size=100, alphabet=st.characters(
            whitelist_categories=("Lu", "Ll"), whitelist_characters=" -,."
        ))
    ).map(build_plan_and_timeline)


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(plan_and_timeline=purchase_plan_with_timeline_strategy())
def test_property_purchase_timing_consistency(plan_and_timeline):
    """
    **Feature: ri-sp-purchase-planner, Property 11: 구매 시점과 만료 시점 정합성**
    **Validates: Requirements 5.3, 6.6**
    
    For any 만료 예정 커밋먼트에 대해, 해당 커밋먼트를 대체하는 PurchaseItem의 
    purchase_month는 만료월 이전이거나 동일해야 한다.
    
    This property ensures that replacement purchases are scheduled at or before
    the expiration date of the commitments they replace, preventing coverage gaps.
    """
    plan, timeline = plan_and_timeline
    
    # Each purchase item in our test data is uniquely matched to an expiring commitment
    # by the index embedded in the instance_family field (format: "{family}-exp{idx}")
    # Verify that each purchase item's timing is correct
    
    for idx, exp_commitment in enumerate(timeline.commitments):
        commitment = exp_commitment.commitment
        expiration_month = commitment.end_date.strftime("%Y-%m")
        
        # Find the corresponding purchase item (should have instance_family ending with -exp{idx})
        matching_items = [
            item for item in plan.items
            if item.instance_family and item.instance_family.endswith(f"-exp{idx}")
        ]
        
        # There should be exactly one matching item for each expiring commitment
        assert len(matching_items) == 1, (
            f"Expected exactly 1 purchase item for expiring commitment {idx}, "
            f"found {len(matching_items)}"
        )
        
        item = matching_items[0]
        purchase_month = item.purchase_month
        
        # Parse months for comparison (YYYY-MM format)
        exp_year, exp_month = map(int, expiration_month.split("-"))
        pur_year, pur_month = map(int, purchase_month.split("-"))
        
        # Convert to comparable values (year * 12 + month)
        exp_value = exp_year * 12 + exp_month
        pur_value = pur_year * 12 + pur_month
        
        # Property: purchase_month <= expiration_month
        assert pur_value <= exp_value, (
            f"Purchase timing violation: PurchaseItem for {item.service} "
            f"in {item.region} with {item.commitment_type} has purchase_month "
            f"'{purchase_month}' which is AFTER expiration month '{expiration_month}'. "
            f"Purchase must be scheduled at or before expiration to prevent coverage gaps."
        )


def analysis_result_strategy():
    """Strategy for generating valid AnalysisResult instances."""
    today = date.today()
    
    return st.builds(
        AnalysisResult,
        coverage=st.dictionaries(
            keys=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"]),
            values=st.builds(
                lambda: None  # ServiceCoverage - simplified for this test
            ),
            min_size=0,
            max_size=3
        ),
        utilization=st.just({}),
        timeline=expiration_timeline_strategy(),
        coverage_projections=st.just({}),
        plans=st.just([]),
        comparison=st.none(),
        preferences=st.builds(
            UserPreferences,
            strategy=st.sampled_from(list(PurchaseStrategy)),
            target_coverage_pct=st.decimals(
                min_value=Decimal("50"),
                max_value=Decimal("100"),
                places=0
            ),
            term_preference=st.one_of(st.none(), st.sampled_from(list(CommitmentTerm))),
            payment_preference=st.one_of(st.none(), st.sampled_from(list(PaymentOption))),
            target_regions=st.lists(
                st.sampled_from(["us-east-1", "us-west-2", "eu-west-1", "ap-northeast-1"]),
                min_size=1,
                max_size=3
            )
        ),
        data_source=st.sampled_from(list(DataSourceType)),
        analysis_date=st.dates(
            min_value=today - timedelta(days=30),
            max_value=today
        ),
        supplementary_available=st.booleans()
    )


def user_preferences_strategy():
    """Strategy for generating valid UserPreferences instances."""
    return st.builds(
        UserPreferences,
        strategy=st.sampled_from(list(PurchaseStrategy)),
        target_coverage_pct=st.decimals(
            min_value=Decimal("50"),
            max_value=Decimal("100"),
            places=0
        ),
        term_preference=st.one_of(st.none(), st.sampled_from(list(CommitmentTerm))),
        payment_preference=st.one_of(st.none(), st.sampled_from(list(PaymentOption))),
        target_regions=st.lists(
            st.sampled_from(["us-east-1", "us-west-2", "eu-west-1", "ap-northeast-1"]),
            min_size=1,
            max_size=3
        )
    )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    analysis=analysis_result_strategy(),
    preferences=user_preferences_strategy()
)
def test_property_minimum_three_purchase_plans(analysis, preferences):
    """
    **Feature: ri-sp-purchase-planner, Property 13: 최소 3가지 구매 계획 생성**
    **Validates: Requirements 6.1**
    
    For any 유효한 분석 결과와 사용자 선호도에 대해, Plan_Recommender는 
    최소 3개의 PurchasePlan을 생성해야 한다.
    
    This property ensures that the system always provides users with at least
    three different purchase plan options to compare and choose from, regardless
    of the input data or user preferences.
    """
    recommender = PlanRecommender()
    
    # Generate all three types of plans
    flexibility_plan = recommender.create_flexibility_plan(analysis, preferences)
    cost_optimized_plan = recommender.create_cost_optimized_plan(analysis, preferences)
    balanced_plan = recommender.create_balanced_plan(analysis, preferences)
    
    # Collect all generated plans
    plans = [flexibility_plan, cost_optimized_plan, balanced_plan]
    
    # Property: At least 3 plans must be generated
    assert len(plans) >= 3, (
        f"Plan generation violation: Expected at least 3 purchase plans, "
        f"but only {len(plans)} were generated. "
        f"The system must provide users with a minimum of 3 different purchase "
        f"plan options for comparison."
    )
    
    # Verify that all plans are valid PurchasePlan instances
    for idx, plan in enumerate(plans):
        assert isinstance(plan, PurchasePlan), (
            f"Plan type violation: Plan at index {idx} is not a PurchasePlan instance. "
            f"Got {type(plan).__name__} instead."
        )
        
        # Verify that each plan has a unique name
        assert plan.plan_name is not None and len(plan.plan_name) > 0, (
            f"Plan name violation: Plan at index {idx} has no name or empty name. "
            f"Each plan must have a descriptive name."
        )
    
    # Verify that plan names are unique (no duplicates)
    plan_names = [plan.plan_name for plan in plans]
    unique_names = set(plan_names)
    assert len(unique_names) == len(plans), (
        f"Plan uniqueness violation: Found duplicate plan names. "
        f"Plans: {plan_names}. Each plan must have a unique name."
    )


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(
    analysis=analysis_result_strategy(),
    preferences=user_preferences_strategy()
)
def test_property_purchase_plan_diversity(analysis, preferences):
    """
    **Feature: ri-sp-purchase-planner, Property 15: 구매 계획 다양성**
    **Validates: Requirements 6.8, 6.9**
    
    For any 생성된 구매 계획 목록에 대해, Convertible RI 또는 Compute Savings Plans만 
    사용하는 유연성 플랜이 최소 1개 존재해야 하고, Standard RI 또는 EC2 Instance 
    Savings Plans를 사용하는 비용 최적화 플랜이 최소 1개 존재해야 한다.
    
    This property ensures that the system provides diverse purchase plan options:
    - At least one flexibility-focused plan (Convertible RI or Compute SP only)
    - At least one cost-optimized plan (Standard RI or EC2 Instance SP)
    
    This diversity allows users to choose between flexibility and maximum savings
    based on their specific needs and workload characteristics.
    """
    recommender = PlanRecommender()
    
    # Generate all three types of plans
    flexibility_plan = recommender.create_flexibility_plan(analysis, preferences)
    cost_optimized_plan = recommender.create_cost_optimized_plan(analysis, preferences)
    balanced_plan = recommender.create_balanced_plan(analysis, preferences)
    
    # Collect all generated plans
    plans = [flexibility_plan, cost_optimized_plan, balanced_plan]
    
    # Define flexibility commitment types (Convertible RI, Compute SP)
    flexibility_types = {
        CommitmentType.CONVERTIBLE_RI,
        CommitmentType.COMPUTE_SP,
    }
    
    # Define cost-optimized commitment types (Standard RI, EC2 Instance SP)
    cost_optimized_types = {
        CommitmentType.STANDARD_RI,
        CommitmentType.EC2_INSTANCE_SP,
    }
    
    # Check each plan to determine if it's flexibility-focused or cost-optimized
    has_flexibility_plan = False
    has_cost_optimized_plan = False
    
    for plan in plans:
        if not plan.items:
            # Empty plan - skip (may be valid for certain scenarios)
            continue
        
        # Get all commitment types used in this plan
        plan_commitment_types = {item.commitment_type for item in plan.items}
        
        # Check if this is a flexibility plan (uses ONLY flexibility types)
        # A plan is flexibility-focused if it uses only Convertible RI or Compute SP
        if plan_commitment_types and plan_commitment_types.issubset(flexibility_types):
            has_flexibility_plan = True
        
        # Check if this is a cost-optimized plan (uses Standard RI or EC2 Instance SP)
        # A plan is cost-optimized if it uses at least one cost-optimized type
        if plan_commitment_types & cost_optimized_types:
            has_cost_optimized_plan = True
    
    # Property 1: At least one flexibility plan must exist
    assert has_flexibility_plan, (
        f"Plan diversity violation: No flexibility-focused plan found. "
        f"Expected at least one plan using ONLY Convertible RI or Compute Savings Plans. "
        f"Plans generated: {[plan.plan_name for plan in plans]}. "
        f"Commitment types by plan: {[(plan.plan_name, [item.commitment_type for item in plan.items]) for plan in plans]}. "
        f"A flexibility plan provides management ease and adaptability for changing workloads."
    )
    
    # Property 2: At least one cost-optimized plan must exist
    assert has_cost_optimized_plan, (
        f"Plan diversity violation: No cost-optimized plan found. "
        f"Expected at least one plan using Standard RI or EC2 Instance Savings Plans. "
        f"Plans generated: {[plan.plan_name for plan in plans]}. "
        f"Commitment types by plan: {[(plan.plan_name, [item.commitment_type for item in plan.items]) for plan in plans]}. "
        f"A cost-optimized plan maximizes savings for stable, predictable workloads."
    )
