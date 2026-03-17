"""Unit tests for NotificationManager."""

from datetime import date
from decimal import Decimal

import pytest

from src.ri_sp_planner.models import (
    CommitmentTerm,
    CommitmentType,
    PaymentOption,
    PlanCoverageResult,
    PurchaseItem,
    PurchasePlan,
)
from src.ri_sp_planner.notification import NotificationManager


@pytest.fixture
def sample_purchase_plan():
    """Create a sample purchase plan for testing."""
    items = [
        PurchaseItem(
            service="AmazonEC2",
            instance_family="m5",
            commitment_type=CommitmentType.STANDARD_RI,
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.PARTIAL_UPFRONT,
            quantity=10,
            hourly_commitment=Decimal("0"),
            monthly_cost=Decimal("5000.00"),
            purchase_month="2025-07",
            region="us-east-1",
        ),
        PurchaseItem(
            service="AmazonRDS",
            instance_family="db.r5",
            commitment_type=CommitmentType.CONVERTIBLE_RI,
            term=CommitmentTerm.THREE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            quantity=5,
            hourly_commitment=Decimal("0"),
            monthly_cost=Decimal("3000.00"),
            purchase_month="2025-08",
            region="us-west-2",
        ),
        PurchaseItem(
            service="AmazonEC2",
            instance_family=None,
            commitment_type=CommitmentType.COMPUTE_SP,
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.NO_UPFRONT,
            quantity=0,
            hourly_commitment=Decimal("2.50"),
            monthly_cost=Decimal("1800.00"),
            purchase_month="2025-07",
            region="us-east-1",
        ),
    ]
    
    coverage_results = [
        PlanCoverageResult(
            service="AmazonEC2",
            current_coverage_pct=Decimal("65.0"),
            projected_coverage_pct=Decimal("85.0"),
            unused_commitment_cost=Decimal("200.00"),
        )
    ]
    
    monthly_timeline = {
        "2025-07": [items[0], items[2]],
        "2025-08": [items[1]],
    }
    
    return PurchasePlan(
        plan_name="Balanced Plan",
        plan_description="Mix of RI and SP",
        items=items,
        coverage_results=coverage_results,
        total_annual_cost=Decimal("117600.00"),
        total_annual_savings=Decimal("35000.00"),
        savings_vs_on_demand_pct=Decimal("22.9"),
        total_unused_commitment_cost=Decimal("200.00"),
        monthly_purchase_timeline=monthly_timeline,
    )


class TestNotificationManager:
    """Test suite for NotificationManager."""

    def test_register_alerts_creates_correct_number(self, sample_purchase_plan):
        """Test that register_alerts creates one alert per unique purchase month."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        # Should create 2 alerts (one for each unique purchase month: 2025-07 and 2025-08)
        assert len(alerts) == 2

    def test_register_alerts_sets_correct_fields(self, sample_purchase_plan):
        """Test that alerts have all required fields set correctly."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        for alert in alerts:
            assert alert.alert_id is not None
            assert len(alert.alert_id) > 0
            assert alert.service in ["AmazonEC2", "AmazonRDS"]
            assert alert.commitment_type in [
                CommitmentType.STANDARD_RI,
                CommitmentType.CONVERTIBLE_RI,
                CommitmentType.COMPUTE_SP,
            ]
            assert isinstance(alert.purchase_date, date)
            assert alert.estimated_cost > Decimal("0")
            assert alert.plan_name == "Balanced Plan"

    def test_register_alerts_correct_purchase_dates(self, sample_purchase_plan):
        """Test that purchase dates are correctly parsed from purchase_month."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        # Find alerts by purchase date
        july_alerts = [a for a in alerts if a.purchase_date == date(2025, 7, 1)]
        august_alerts = [a for a in alerts if a.purchase_date == date(2025, 8, 1)]
        
        # Should have one alert for July (2025-07) and one for August (2025-08)
        assert len(july_alerts) == 1
        assert len(august_alerts) == 1

    def test_list_alerts_returns_all_registered(self, sample_purchase_plan):
        """Test that list_alerts returns all registered alerts."""
        manager = NotificationManager()
        registered = manager.register_alerts(sample_purchase_plan)
        listed = manager.list_alerts()
        
        assert len(listed) == len(registered)
        assert set(a.alert_id for a in listed) == set(a.alert_id for a in registered)

    def test_list_alerts_returns_copy(self, sample_purchase_plan):
        """Test that list_alerts returns a copy, not the internal list."""
        manager = NotificationManager()
        manager.register_alerts(sample_purchase_plan)
        
        listed1 = manager.list_alerts()
        listed2 = manager.list_alerts()
        
        # Should be different list objects
        assert listed1 is not listed2
        # But with same content
        assert len(listed1) == len(listed2)

    def test_delete_alert_removes_correct_alert(self, sample_purchase_plan):
        """Test that delete_alert removes the specified alert."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        # Delete the first alert
        alert_to_delete = alerts[0]
        remaining = manager.delete_alert(alert_to_delete.alert_id)
        
        # Should have one less alert
        assert len(remaining) == len(alerts) - 1
        # Deleted alert should not be in the list
        assert alert_to_delete.alert_id not in [a.alert_id for a in remaining]

    def test_delete_alert_returns_updated_list(self, sample_purchase_plan):
        """Test that delete_alert returns the updated list."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        alert_to_delete = alerts[1]
        remaining = manager.delete_alert(alert_to_delete.alert_id)
        
        # Returned list should match list_alerts
        listed = manager.list_alerts()
        assert len(remaining) == len(listed)
        assert set(a.alert_id for a in remaining) == set(a.alert_id for a in listed)

    def test_delete_nonexistent_alert(self, sample_purchase_plan):
        """Test that deleting a non-existent alert doesn't cause errors."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        # Try to delete an alert that doesn't exist
        remaining = manager.delete_alert("nonexistent-id")
        
        # Should still have all original alerts
        assert len(remaining) == len(alerts)

    def test_multiple_plans_registration(self, sample_purchase_plan):
        """Test registering alerts from multiple plans."""
        manager = NotificationManager()
        
        # Register from first plan (2 unique months)
        alerts1 = manager.register_alerts(sample_purchase_plan)
        
        # Create and register from second plan
        plan2_items = [
            PurchaseItem(
                service="AmazonEC2",
                instance_family="c5",
                commitment_type=CommitmentType.STANDARD_RI,
                term=CommitmentTerm.THREE_YEAR,
                payment_option=PaymentOption.ALL_UPFRONT,
                quantity=20,
                hourly_commitment=Decimal("0"),
                monthly_cost=Decimal("8000.00"),
                purchase_month="2025-09",
                region="eu-west-1",
            )
        ]
        
        plan2 = PurchasePlan(
            plan_name="Cost Optimized",
            plan_description="Standard RI focus",
            items=plan2_items,
            coverage_results=[],
            total_annual_cost=Decimal("96000.00"),
            total_annual_savings=Decimal("40000.00"),
            savings_vs_on_demand_pct=Decimal("29.4"),
            total_unused_commitment_cost=Decimal("100.00"),
            monthly_purchase_timeline={"2025-09": plan2_items},
        )
        
        alerts2 = manager.register_alerts(plan2)
        
        # Should have alerts from both plans (2 from plan1 + 1 from plan2)
        all_alerts = manager.list_alerts()
        assert len(all_alerts) == len(alerts1) + len(alerts2)
        assert len(all_alerts) == 3

    def test_empty_plan_registration(self):
        """Test registering alerts from a plan with no items."""
        manager = NotificationManager()
        
        empty_plan = PurchasePlan(
            plan_name="Empty Plan",
            plan_description="No items",
            items=[],
            coverage_results=[],
            total_annual_cost=Decimal("0"),
            total_annual_savings=Decimal("0"),
            savings_vs_on_demand_pct=Decimal("0"),
            total_unused_commitment_cost=Decimal("0"),
            monthly_purchase_timeline={},
        )
        
        alerts = manager.register_alerts(empty_plan)
        
        # Should create no alerts
        assert len(alerts) == 0
        assert len(manager.list_alerts()) == 0

    def test_alert_id_uniqueness(self, sample_purchase_plan):
        """Test that each alert gets a unique ID."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        alert_ids = [a.alert_id for a in alerts]
        # All IDs should be unique
        assert len(alert_ids) == len(set(alert_ids))

    def test_estimated_cost_matches_item_cost(self, sample_purchase_plan):
        """Test that alert estimated_cost is the sum of all items in that purchase month."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        
        # Check that each alert's cost matches the sum of items in that month
        for alert in alerts:
            # Find the purchase month for this alert
            purchase_month = f"{alert.purchase_date.year}-{alert.purchase_date.month:02d}"
            
            # Get items for this month from the plan
            items_in_month = sample_purchase_plan.monthly_purchase_timeline.get(purchase_month, [])
            
            # Calculate expected total cost
            expected_cost = sum(item.monthly_cost for item in items_in_month)
            
            # Alert cost should match the sum of all items in that month
            assert alert.estimated_cost == expected_cost

    def test_register_alerts_maintains_state_across_calls(self):
        """Test that registering alerts from multiple plans accumulates alerts."""
        manager = NotificationManager()
        
        # Create first plan
        item1 = PurchaseItem(
            service="AmazonEC2",
            instance_family="m5",
            commitment_type=CommitmentType.STANDARD_RI,
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            quantity=5,
            hourly_commitment=Decimal("0"),
            monthly_cost=Decimal("2000.00"),
            purchase_month="2025-06",
            region="us-east-1",
        )
        
        plan1 = PurchasePlan(
            plan_name="Plan 1",
            plan_description="First plan",
            items=[item1],
            coverage_results=[],
            total_annual_cost=Decimal("24000.00"),
            total_annual_savings=Decimal("5000.00"),
            savings_vs_on_demand_pct=Decimal("17.2"),
            total_unused_commitment_cost=Decimal("0"),
            monthly_purchase_timeline={"2025-06": [item1]},
        )
        
        # Register first plan
        alerts1 = manager.register_alerts(plan1)
        assert len(alerts1) == 1
        assert len(manager.list_alerts()) == 1
        
        # Create second plan
        item2 = PurchaseItem(
            service="AmazonRDS",
            instance_family="db.r5",
            commitment_type=CommitmentType.CONVERTIBLE_RI,
            term=CommitmentTerm.THREE_YEAR,
            payment_option=PaymentOption.PARTIAL_UPFRONT,
            quantity=3,
            hourly_commitment=Decimal("0"),
            monthly_cost=Decimal("1500.00"),
            purchase_month="2025-07",
            region="us-west-2",
        )
        
        plan2 = PurchasePlan(
            plan_name="Plan 2",
            plan_description="Second plan",
            items=[item2],
            coverage_results=[],
            total_annual_cost=Decimal("18000.00"),
            total_annual_savings=Decimal("3000.00"),
            savings_vs_on_demand_pct=Decimal("14.3"),
            total_unused_commitment_cost=Decimal("0"),
            monthly_purchase_timeline={"2025-07": [item2]},
        )
        
        # Register second plan
        alerts2 = manager.register_alerts(plan2)
        assert len(alerts2) == 1
        
        # Total alerts should be 2 (accumulated)
        all_alerts = manager.list_alerts()
        assert len(all_alerts) == 2
        
        # Verify both plans are represented
        plan_names = {alert.plan_name for alert in all_alerts}
        assert plan_names == {"Plan 1", "Plan 2"}

    def test_delete_multiple_alerts_sequentially(self, sample_purchase_plan):
        """Test deleting multiple alerts one by one."""
        manager = NotificationManager()
        alerts = manager.register_alerts(sample_purchase_plan)
        initial_count = len(alerts)
        
        # Delete alerts one by one
        for i, alert in enumerate(alerts):
            remaining = manager.delete_alert(alert.alert_id)
            expected_count = initial_count - (i + 1)
            assert len(remaining) == expected_count
            
            # Verify the deleted alert is not in the list
            remaining_ids = {a.alert_id for a in remaining}
            assert alert.alert_id not in remaining_ids
        
        # After deleting all, list should be empty
        assert len(manager.list_alerts()) == 0

    def test_list_alerts_empty_initially(self):
        """Test that a new NotificationManager has no alerts initially."""
        manager = NotificationManager()
        alerts = manager.list_alerts()
        
        assert alerts == []
        assert len(alerts) == 0

    def test_delete_alert_from_empty_list(self):
        """Test that deleting from an empty list returns empty list."""
        manager = NotificationManager()
        
        # Try to delete from empty list
        remaining = manager.delete_alert("any-id")
        
        assert remaining == []
        assert len(remaining) == 0

    def test_register_alerts_with_same_month_different_items(self):
        """Test that multiple items in the same month create one alert with combined cost."""
        manager = NotificationManager()
        
        # Create plan with multiple items in the same month
        items = [
            PurchaseItem(
                service="AmazonEC2",
                instance_family="m5",
                commitment_type=CommitmentType.STANDARD_RI,
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.ALL_UPFRONT,
                quantity=10,
                hourly_commitment=Decimal("0"),
                monthly_cost=Decimal("3000.00"),
                purchase_month="2025-06",
                region="us-east-1",
            ),
            PurchaseItem(
                service="AmazonEC2",
                instance_family="c5",
                commitment_type=CommitmentType.CONVERTIBLE_RI,
                term=CommitmentTerm.THREE_YEAR,
                payment_option=PaymentOption.PARTIAL_UPFRONT,
                quantity=5,
                hourly_commitment=Decimal("0"),
                monthly_cost=Decimal("2000.00"),
                purchase_month="2025-06",
                region="us-east-1",
            ),
            PurchaseItem(
                service="AmazonRDS",
                instance_family="db.r5",
                commitment_type=CommitmentType.STANDARD_RI,
                term=CommitmentTerm.ONE_YEAR,
                payment_option=PaymentOption.NO_UPFRONT,
                quantity=3,
                hourly_commitment=Decimal("0"),
                monthly_cost=Decimal("1500.00"),
                purchase_month="2025-06",
                region="us-west-2",
            ),
        ]
        
        plan = PurchasePlan(
            plan_name="Multi-Item Plan",
            plan_description="Multiple items same month",
            items=items,
            coverage_results=[],
            total_annual_cost=Decimal("78000.00"),
            total_annual_savings=Decimal("15000.00"),
            savings_vs_on_demand_pct=Decimal("16.1"),
            total_unused_commitment_cost=Decimal("0"),
            monthly_purchase_timeline={"2025-06": items},
        )
        
        alerts = manager.register_alerts(plan)
        
        # Should create only 1 alert for the single month
        assert len(alerts) == 1
        
        # Alert cost should be sum of all items
        expected_cost = Decimal("3000.00") + Decimal("2000.00") + Decimal("1500.00")
        assert alerts[0].estimated_cost == expected_cost
        assert alerts[0].purchase_date == date(2025, 6, 1)


# Property-Based Tests

from hypothesis import given, strategies as st
from hypothesis import settings


def generate_purchase_item(purchase_month: str) -> st.SearchStrategy[PurchaseItem]:
    """Generate a random PurchaseItem with the given purchase_month."""
    return st.builds(
        PurchaseItem,
        service=st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonRedshift"]),
        instance_family=st.one_of(st.none(), st.sampled_from(["m5", "r5", "c5", "db.r5"])),
        commitment_type=st.sampled_from(list(CommitmentType)),
        term=st.sampled_from(list(CommitmentTerm)),
        payment_option=st.sampled_from(list(PaymentOption)),
        quantity=st.integers(min_value=0, max_value=100),
        hourly_commitment=st.decimals(min_value=0, max_value=100, places=2),
        monthly_cost=st.decimals(min_value=100, max_value=10000, places=2),
        purchase_month=st.just(purchase_month),
        region=st.sampled_from(["us-east-1", "us-west-2", "eu-west-1"]),
    )


@st.composite
def generate_purchase_plan(draw) -> PurchasePlan:
    """Generate a random PurchasePlan with random purchase months and items."""
    # Generate 1-6 unique purchase months
    num_months = draw(st.integers(min_value=1, max_value=6))
    year = draw(st.integers(min_value=2025, max_value=2027))
    months = draw(st.lists(
        st.integers(min_value=1, max_value=12),
        min_size=num_months,
        max_size=num_months,
        unique=True
    ))
    
    purchase_months = [f"{year}-{month:02d}" for month in sorted(months)]
    
    # Generate 1-3 items per month
    all_items = []
    monthly_timeline = {}
    
    for month in purchase_months:
        num_items = draw(st.integers(min_value=1, max_value=3))
        items = [draw(generate_purchase_item(month)) for _ in range(num_items)]
        all_items.extend(items)
        monthly_timeline[month] = items
    
    # Generate coverage results
    coverage_results = draw(st.lists(
        st.builds(
            PlanCoverageResult,
            service=st.sampled_from(["AmazonEC2", "AmazonRDS"]),
            current_coverage_pct=st.decimals(min_value=0, max_value=100, places=2),
            projected_coverage_pct=st.decimals(min_value=0, max_value=100, places=2),
            unused_commitment_cost=st.decimals(min_value=0, max_value=1000, places=2),
        ),
        min_size=0,
        max_size=3
    ))
    
    return PurchasePlan(
        plan_name=draw(st.text(min_size=1, max_size=50)),
        plan_description=draw(st.text(min_size=1, max_size=100)),
        items=all_items,
        coverage_results=coverage_results,
        total_annual_cost=draw(st.decimals(min_value=1000, max_value=1000000, places=2)),
        total_annual_savings=draw(st.decimals(min_value=0, max_value=100000, places=2)),
        savings_vs_on_demand_pct=draw(st.decimals(min_value=0, max_value=100, places=2)),
        total_unused_commitment_cost=draw(st.decimals(min_value=0, max_value=10000, places=2)),
        monthly_purchase_timeline=monthly_timeline,
    )


class TestNotificationPropertyBased:
    """Property-based tests for NotificationManager.
    
    **Feature: ri-sp-purchase-planner, Property 16: 알림 등록 수량 일치**
    **Feature: ri-sp-purchase-planner, Property 17: 알림 등록-조회 라운드트립**
    **Feature: ri-sp-purchase-planner, Property 18: 알림 삭제 후 목록 감소**
    """

    @given(plan=generate_purchase_plan())
    @settings(max_examples=100)
    def test_property_16_alert_count_matches_unique_purchase_months(self, plan: PurchasePlan):
        """
        Property 16: 알림 등록 수량 일치
        
        For any 확정된 PurchasePlan에 대해, register_alerts 호출 후 반환된 알림 수는 
        해당 플랜의 고유 구매 시점(월별) 수와 일치해야 한다.
        
        **Validates: Requirements 7.1**
        """
        manager = NotificationManager()
        alerts = manager.register_alerts(plan)
        
        # Count unique purchase months from the plan
        unique_purchase_months = len(plan.monthly_purchase_timeline)
        
        # The number of alerts should match the number of unique purchase months
        assert len(alerts) == unique_purchase_months, (
            f"Expected {unique_purchase_months} alerts (one per unique purchase month), "
            f"but got {len(alerts)} alerts. "
            f"Purchase months: {list(plan.monthly_purchase_timeline.keys())}"
        )

    @given(plan=generate_purchase_plan())
    @settings(max_examples=100)
    def test_property_17_alert_registration_retrieval_roundtrip(self, plan: PurchasePlan):
        """
        Property 17: 알림 등록-조회 라운드트립
        
        For any 등록된 알림에 대해, list_alerts 호출 시 해당 알림이 목록에 포함되어야 하며, 
        각 알림은 service, commitment_type, purchase_date, estimated_cost 필드가 설정되어야 한다.
        
        **Validates: Requirements 7.2, 7.3**
        """
        manager = NotificationManager()
        registered_alerts = manager.register_alerts(plan)
        
        # Retrieve alerts via list_alerts
        listed_alerts = manager.list_alerts()
        
        # All registered alerts should be in the listed alerts
        registered_ids = {alert.alert_id for alert in registered_alerts}
        listed_ids = {alert.alert_id for alert in listed_alerts}
        
        assert registered_ids.issubset(listed_ids), (
            f"Not all registered alerts found in list_alerts. "
            f"Registered IDs: {registered_ids}, Listed IDs: {listed_ids}"
        )
        
        # Verify each alert has all required fields set
        for alert in listed_alerts:
            # Check service field is set
            assert alert.service is not None, (
                f"Alert {alert.alert_id} has no service field set"
            )
            assert len(alert.service) > 0, (
                f"Alert {alert.alert_id} has empty service field"
            )
            
            # Check commitment_type field is set
            assert alert.commitment_type is not None, (
                f"Alert {alert.alert_id} has no commitment_type field set"
            )
            assert isinstance(alert.commitment_type, CommitmentType), (
                f"Alert {alert.alert_id} commitment_type is not a CommitmentType enum"
            )
            
            # Check purchase_date field is set
            assert alert.purchase_date is not None, (
                f"Alert {alert.alert_id} has no purchase_date field set"
            )
            assert isinstance(alert.purchase_date, date), (
                f"Alert {alert.alert_id} purchase_date is not a date object"
            )
            
            # Check estimated_cost field is set
            assert alert.estimated_cost is not None, (
                f"Alert {alert.alert_id} has no estimated_cost field set"
            )
            assert isinstance(alert.estimated_cost, Decimal), (
                f"Alert {alert.alert_id} estimated_cost is not a Decimal"
            )
            assert alert.estimated_cost > Decimal("0"), (
                f"Alert {alert.alert_id} has non-positive estimated_cost: {alert.estimated_cost}"
            )

    @given(plan=generate_purchase_plan())
    @settings(max_examples=100)
    def test_property_18_alert_deletion_decreases_list_size(self, plan: PurchasePlan):
        """
        Property 18: 알림 삭제 후 목록 감소
        
        For any 알림 목록에서 하나의 알림을 삭제하면, 삭제 후 목록의 크기는 삭제 전보다 정확히 1 작아야 하며, 
        삭제된 alert_id는 목록에 존재하지 않아야 한다.
        
        **Validates: Requirements 7.4**
        """
        manager = NotificationManager()
        alerts = manager.register_alerts(plan)
        
        # Skip test if no alerts were created (empty plan)
        if len(alerts) == 0:
            return
        
        # Get the list before deletion
        before_deletion = manager.list_alerts()
        before_count = len(before_deletion)
        
        # Select an alert to delete (use the first one)
        alert_to_delete = alerts[0]
        deleted_id = alert_to_delete.alert_id
        
        # Delete the alert
        after_deletion = manager.delete_alert(deleted_id)
        after_count = len(after_deletion)
        
        # Property 1: List size should decrease by exactly 1
        assert after_count == before_count - 1, (
            f"Expected list size to decrease by 1 after deletion. "
            f"Before: {before_count}, After: {after_count}"
        )
        
        # Property 2: Deleted alert_id should not exist in the list
        remaining_ids = {alert.alert_id for alert in after_deletion}
        assert deleted_id not in remaining_ids, (
            f"Deleted alert_id {deleted_id} still exists in the list after deletion. "
            f"Remaining IDs: {remaining_ids}"
        )
        
        # Additional verification: list_alerts should return the same result
        listed_after = manager.list_alerts()
        assert len(listed_after) == after_count, (
            f"list_alerts() returned different count than delete_alert(). "
            f"delete_alert returned {after_count}, list_alerts returned {len(listed_after)}"
        )
        assert deleted_id not in {alert.alert_id for alert in listed_after}, (
            f"Deleted alert_id {deleted_id} found in list_alerts() after deletion"
        )
