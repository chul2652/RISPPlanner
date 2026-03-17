"""Unit tests for ReportGenerator."""

import csv
import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.ri_sp_planner.models import (
    AnalysisResult,
    CommitmentTerm,
    CommitmentType,
    ComparisonTable,
    DataSourceType,
    ExistingCommitment,
    ExpirationTimeline,
    ExpiringCommitment,
    FamilyCoverage,
    MonthlyCoverageProjection,
    PaymentOption,
    PlanCoverageResult,
    PurchaseItem,
    PurchasePlan,
    PurchaseStrategy,
    ServiceCoverage,
    ServiceUtilization,
    UserPreferences,
)
from src.ri_sp_planner.report import ReportGenerator


@pytest.fixture
def sample_commitment():
    """Create a sample commitment for testing."""
    return ExistingCommitment(
        arn="arn:aws:ec2:us-east-1:123456789012:reserved-instances/r-1234567890abcdef0",
        commitment_type=CommitmentType.STANDARD_RI,
        service="AmazonEC2",
        instance_family="m5",
        region="us-east-1",
        start_date=date(2024, 1, 1),
        end_date=date(2025, 1, 1),
        term=CommitmentTerm.ONE_YEAR,
        payment_option=PaymentOption.ALL_UPFRONT,
        hourly_commitment=Decimal("0.5"),
        monthly_cost=Decimal("360.00")
    )


@pytest.fixture
def sample_purchase_plan():
    """Create a sample purchase plan for testing."""
    item = PurchaseItem(
        service="AmazonEC2",
        instance_family="m5",
        commitment_type=CommitmentType.STANDARD_RI,
        term=CommitmentTerm.ONE_YEAR,
        payment_option=PaymentOption.ALL_UPFRONT,
        quantity=10,
        hourly_commitment=Decimal("5.0"),
        monthly_cost=Decimal("3600.00"),
        purchase_month="2025-01",
        region="us-east-1"
    )
    
    coverage_result = PlanCoverageResult(
        service="AmazonEC2",
        current_coverage_pct=Decimal("60.0"),
        projected_coverage_pct=Decimal("80.0"),
        unused_commitment_cost=Decimal("100.00")
    )
    
    return PurchasePlan(
        plan_name="Cost Optimized Plan",
        plan_description="Standard RI focused plan",
        items=[item],
        coverage_results=[coverage_result],
        total_annual_cost=Decimal("43200.00"),
        total_annual_savings=Decimal("8640.00"),
        savings_vs_on_demand_pct=Decimal("20.0"),
        total_unused_commitment_cost=Decimal("100.00"),
        monthly_purchase_timeline={"2025-01": [item]}
    )


@pytest.fixture
def sample_analysis_result(sample_commitment, sample_purchase_plan):
    """Create a sample analysis result for testing."""
    family_coverage = FamilyCoverage(
        instance_family="m5",
        total_cost=Decimal("10000.00"),
        ri_covered_cost=Decimal("6000.00"),
        sp_covered_cost=Decimal("0.00"),
        on_demand_cost=Decimal("4000.00"),
        coverage_pct=Decimal("60.0")
    )
    
    service_coverage = ServiceCoverage(
        service="AmazonEC2",
        total_cost=Decimal("10000.00"),
        ri_covered_cost=Decimal("6000.00"),
        sp_covered_cost=Decimal("0.00"),
        on_demand_cost=Decimal("4000.00"),
        ri_coverage_pct=Decimal("60.0"),
        sp_coverage_pct=Decimal("0.0"),
        total_coverage_pct=Decimal("60.0"),
        breakdown_by_family={"m5": family_coverage}
    )
    
    service_utilization = ServiceUtilization(
        service="AmazonEC2",
        ri_utilization_pct=Decimal("95.0"),
        sp_utilization_pct=Decimal("0.0"),
        ri_unused_cost=Decimal("50.00"),
        sp_unused_cost=Decimal("0.00")
    )
    
    expiring_commitment = ExpiringCommitment(
        commitment=sample_commitment,
        days_until_expiry=30,
        monthly_coverage_impact=Decimal("360.00")
    )
    
    timeline = ExpirationTimeline(
        commitments=[expiring_commitment],
        monthly_expirations={"2025-01": [expiring_commitment]}
    )
    
    projection = MonthlyCoverageProjection(
        month="2025-01",
        projected_coverage_pct=Decimal("55.0"),
        expiring_commitments=[expiring_commitment],
        coverage_delta=Decimal("-5.0")
    )
    
    preferences = UserPreferences(
        strategy=PurchaseStrategy.MIXED,
        target_coverage_pct=Decimal("80.0"),
        term_preference=CommitmentTerm.ONE_YEAR,
        payment_preference=PaymentOption.ALL_UPFRONT,
        target_regions=["us-east-1"]
    )
    
    comparison = ComparisonTable(
        plans=[sample_purchase_plan],
        comparison_metrics=["total_annual_cost", "total_annual_savings"]
    )
    
    return AnalysisResult(
        coverage={"AmazonEC2": service_coverage},
        utilization={"AmazonEC2": service_utilization},
        timeline=timeline,
        coverage_projections={"AmazonEC2": [projection]},
        plans=[sample_purchase_plan],
        comparison=comparison,
        preferences=preferences,
        data_source=DataSourceType.FILE_UPLOAD,
        analysis_date=date(2024, 12, 1),
        supplementary_available=True
    )


class TestReportGenerator:
    """Test suite for ReportGenerator."""

    def test_serialize_to_json_returns_valid_json(self, sample_analysis_result):
        """Test that serialize_to_json returns valid JSON string."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        
        # Should be valid JSON
        parsed = json.loads(json_str)
        assert isinstance(parsed, dict)
        assert "coverage" in parsed
        assert "plans" in parsed

    def test_json_roundtrip_preserves_data(self, sample_analysis_result):
        """Test that JSON serialization and deserialization preserves data."""
        generator = ReportGenerator()
        
        # Serialize and deserialize
        json_str = generator.serialize_to_json(sample_analysis_result)
        restored = generator.deserialize_from_json(json_str)
        
        # Check key fields are preserved
        assert restored.data_source == sample_analysis_result.data_source
        assert restored.analysis_date == sample_analysis_result.analysis_date
        assert restored.supplementary_available == sample_analysis_result.supplementary_available
        
        # Check coverage
        assert len(restored.coverage) == len(sample_analysis_result.coverage)
        ec2_coverage = restored.coverage["AmazonEC2"]
        original_coverage = sample_analysis_result.coverage["AmazonEC2"]
        assert ec2_coverage.service == original_coverage.service
        assert ec2_coverage.total_cost == original_coverage.total_cost
        
        # Check plans
        assert len(restored.plans) == len(sample_analysis_result.plans)
        assert restored.plans[0].plan_name == sample_analysis_result.plans[0].plan_name

    def test_export_to_csv_creates_file(self, sample_purchase_plan):
        """Test that export_to_csv creates a valid CSV file."""
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "plans.csv"
            generator.export_to_csv([sample_purchase_plan], str(output_path))
            
            # File should exist
            assert output_path.exists()
            
            # Read and verify content
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                # Should have header + data rows
                assert len(rows) == 2  # 1 header + 1 data row
                
                # Check header
                assert rows[0][0] == "Plan Name"
                assert rows[0][1] == "Service"
                
                # Check data
                assert rows[1][0] == "Cost Optimized Plan"
                assert rows[1][1] == "AmazonEC2"

    def test_export_to_csv_handles_multiple_plans(self, sample_purchase_plan):
        """Test that export_to_csv handles multiple plans correctly."""
        generator = ReportGenerator()
        
        # Create second plan
        plan2 = PurchasePlan(
            plan_name="Flexibility Plan",
            plan_description="Convertible RI focused",
            items=sample_purchase_plan.items,
            coverage_results=sample_purchase_plan.coverage_results,
            total_annual_cost=Decimal("45000.00"),
            total_annual_savings=Decimal("7000.00"),
            savings_vs_on_demand_pct=Decimal("15.5"),
            total_unused_commitment_cost=Decimal("200.00"),
            monthly_purchase_timeline=sample_purchase_plan.monthly_purchase_timeline
        )
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "plans.csv"
            generator.export_to_csv([sample_purchase_plan, plan2], str(output_path))
            
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                # Should have header + 2 data rows
                assert len(rows) == 3
                assert rows[1][0] == "Cost Optimized Plan"
                assert rows[2][0] == "Flexibility Plan"

    def test_export_to_excel_creates_file(self, sample_purchase_plan):
        """Test that export_to_excel creates a valid Excel file."""
        pytest.importorskip("openpyxl")
        
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "plans.xlsx"
            generator.export_to_excel([sample_purchase_plan], str(output_path))
            
            # File should exist
            assert output_path.exists()
            
            # Verify it's a valid Excel file
            import openpyxl
            wb = openpyxl.load_workbook(output_path)
            ws = wb.active
            
            # Check header
            assert ws.cell(1, 1).value == "Plan Name"
            assert ws.cell(1, 2).value == "Service"
            
            # Check data
            assert ws.cell(2, 1).value == "Cost Optimized Plan"
            assert ws.cell(2, 2).value == "AmazonEC2"

    def test_export_to_excel_without_openpyxl_raises_error(self, sample_purchase_plan, monkeypatch):
        """Test that export_to_excel raises ImportError when openpyxl is not available."""
        generator = ReportGenerator()
        
        # Mock import to fail
        import builtins
        original_import = builtins.__import__
        
        def mock_import(name, *args, **kwargs):
            if name == "openpyxl":
                raise ImportError("No module named 'openpyxl'")
            return original_import(name, *args, **kwargs)
        
        monkeypatch.setattr(builtins, "__import__", mock_import)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "plans.xlsx"
            with pytest.raises(ImportError, match="openpyxl is required"):
                generator.export_to_excel([sample_purchase_plan], str(output_path))

    def test_csv_export_handles_empty_instance_family(self):
        """Test that CSV export handles None instance_family correctly."""
        generator = ReportGenerator()
        
        item = PurchaseItem(
            service="AmazonEC2",
            instance_family=None,  # No instance family
            commitment_type=CommitmentType.COMPUTE_SP,
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.NO_UPFRONT,
            quantity=0,
            hourly_commitment=Decimal("10.0"),
            monthly_cost=Decimal("7200.00"),
            purchase_month="2025-02",
            region="us-west-2"
        )
        
        plan = PurchasePlan(
            plan_name="SP Plan",
            plan_description="Savings Plans only",
            items=[item],
            coverage_results=[],
            total_annual_cost=Decimal("86400.00"),
            total_annual_savings=Decimal("10000.00"),
            savings_vs_on_demand_pct=Decimal("11.6"),
            total_unused_commitment_cost=Decimal("0.00"),
            monthly_purchase_timeline={"2025-02": [item]}
        )
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "plans.csv"
            generator.export_to_csv([plan], str(output_path))
            
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                # Instance family column should be empty string
                assert rows[1][2] == ""

    def test_deserialize_handles_decimal_precision(self):
        """Test that deserialization preserves Decimal precision."""
        generator = ReportGenerator()
        
        # Create data with precise decimals
        json_data = {
            "coverage": {},
            "utilization": {},
            "timeline": {"commitments": [], "monthly_expirations": {}},
            "coverage_projections": {},
            "plans": [{
                "plan_name": "Test",
                "plan_description": "Test plan",
                "items": [],
                "coverage_results": [],
                "total_annual_cost": "12345.67",
                "total_annual_savings": "2345.678",
                "savings_vs_on_demand_pct": "18.9876",
                "total_unused_commitment_cost": "123.45",
                "monthly_purchase_timeline": {}
            }],
            "comparison": {"plans": [], "comparison_metrics": []},
            "preferences": {
                "strategy": "mixed",
                "target_coverage_pct": "80.0",
                "term_preference": None,
                "payment_preference": None,
                "target_regions": []
            },
            "data_source": "file_upload",
            "analysis_date": "2024-12-01",
            "supplementary_available": True
        }
        
        json_str = json.dumps(json_data)
        result = generator.deserialize_from_json(json_str)
        
        # Check Decimal precision is preserved
        assert result.plans[0].total_annual_cost == Decimal("12345.67")
        assert result.plans[0].total_annual_savings == Decimal("2345.678")
        assert result.plans[0].savings_vs_on_demand_pct == Decimal("18.9876")


# Property-Based Tests
from hypothesis import given, strategies as st, settings


@st.composite
def generate_analysis_result(draw) -> AnalysisResult:
    """Generate a valid AnalysisResult for property-based testing."""
    
    # Generate a commitment for reuse
    commitment = ExistingCommitment(
        arn=draw(st.text(min_size=10, max_size=100)),
        commitment_type=draw(st.sampled_from(list(CommitmentType))),
        service=draw(st.sampled_from(["AmazonEC2", "AmazonRDS", "AmazonElastiCache"])),
        instance_family=draw(st.one_of(st.none(), st.sampled_from(["m5", "c5", "r5", "t3"]))),
        region=draw(st.sampled_from(["us-east-1", "us-west-2", "eu-west-1"])),
        start_date=draw(st.dates(min_value=date(2024, 1, 1), max_value=date(2024, 12, 31))),
        end_date=draw(st.dates(min_value=date(2025, 1, 1), max_value=date(2026, 12, 31))),
        term=draw(st.sampled_from(list(CommitmentTerm))),
        payment_option=draw(st.sampled_from(list(PaymentOption))),
        hourly_commitment=draw(st.decimals(min_value="0.1", max_value="100", places=2)),
        monthly_cost=draw(st.decimals(min_value="10", max_value="10000", places=2))
    )
    
    # Generate expiring commitment
    expiring_commitment = ExpiringCommitment(
        commitment=commitment,
        days_until_expiry=draw(st.integers(min_value=1, max_value=365)),
        monthly_coverage_impact=draw(st.decimals(min_value="0", max_value="5000", places=2))
    )
    
    # Generate family coverage
    family_coverage = FamilyCoverage(
        instance_family=draw(st.sampled_from(["m5", "c5", "r5"])),
        total_cost=draw(st.decimals(min_value="1000", max_value="50000", places=2)),
        ri_covered_cost=draw(st.decimals(min_value="0", max_value="30000", places=2)),
        sp_covered_cost=draw(st.decimals(min_value="0", max_value="20000", places=2)),
        on_demand_cost=draw(st.decimals(min_value="0", max_value="20000", places=2)),
        coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2))
    )
    
    # Generate service coverage
    service_name = draw(st.sampled_from(["AmazonEC2", "AmazonRDS"]))
    service_coverage = ServiceCoverage(
        service=service_name,
        total_cost=draw(st.decimals(min_value="1000", max_value="100000", places=2)),
        ri_covered_cost=draw(st.decimals(min_value="0", max_value="60000", places=2)),
        sp_covered_cost=draw(st.decimals(min_value="0", max_value="40000", places=2)),
        on_demand_cost=draw(st.decimals(min_value="0", max_value="50000", places=2)),
        ri_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        sp_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        total_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        breakdown_by_family={family_coverage.instance_family: family_coverage}
    )
    
    # Generate service utilization
    service_utilization = ServiceUtilization(
        service=service_name,
        ri_utilization_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        sp_utilization_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        ri_unused_cost=draw(st.decimals(min_value="0", max_value="1000", places=2)),
        sp_unused_cost=draw(st.decimals(min_value="0", max_value="1000", places=2))
    )
    
    # Generate timeline
    timeline = ExpirationTimeline(
        commitments=[expiring_commitment],
        monthly_expirations={"2025-01": [expiring_commitment]}
    )
    
    # Generate monthly coverage projection
    projection = MonthlyCoverageProjection(
        month="2025-01",
        projected_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        expiring_commitments=[expiring_commitment],
        coverage_delta=draw(st.decimals(min_value="-50", max_value="50", places=2))
    )
    
    # Generate purchase item
    purchase_item = PurchaseItem(
        service=service_name,
        instance_family=draw(st.one_of(st.none(), st.sampled_from(["m5", "c5", "r5"]))),
        commitment_type=draw(st.sampled_from(list(CommitmentType))),
        term=draw(st.sampled_from(list(CommitmentTerm))),
        payment_option=draw(st.sampled_from(list(PaymentOption))),
        quantity=draw(st.integers(min_value=1, max_value=100)),
        hourly_commitment=draw(st.decimals(min_value="0.1", max_value="50", places=2)),
        monthly_cost=draw(st.decimals(min_value="10", max_value="50000", places=2)),
        purchase_month="2025-01",
        region=draw(st.sampled_from(["us-east-1", "us-west-2", "eu-west-1"]))
    )
    
    # Generate plan coverage result
    plan_coverage_result = PlanCoverageResult(
        service=service_name,
        current_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        projected_coverage_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        unused_commitment_cost=draw(st.decimals(min_value="0", max_value="5000", places=2))
    )
    
    # Generate purchase plan
    purchase_plan = PurchasePlan(
        plan_name=draw(st.text(min_size=1, max_size=50, alphabet=st.characters(min_codepoint=32, max_codepoint=126))),
        plan_description=draw(st.text(min_size=1, max_size=100, alphabet=st.characters(min_codepoint=32, max_codepoint=126))),
        items=[purchase_item],
        coverage_results=[plan_coverage_result],
        total_annual_cost=draw(st.decimals(min_value="1000", max_value="1000000", places=2)),
        total_annual_savings=draw(st.decimals(min_value="0", max_value="500000", places=2)),
        savings_vs_on_demand_pct=draw(st.decimals(min_value="0", max_value="100", places=2)),
        total_unused_commitment_cost=draw(st.decimals(min_value="0", max_value="10000", places=2)),
        monthly_purchase_timeline={"2025-01": [purchase_item]}
    )
    
    # Generate comparison table
    comparison = ComparisonTable(
        plans=[purchase_plan],
        comparison_metrics=["total_annual_cost", "total_annual_savings"]
    )
    
    # Generate user preferences
    preferences = UserPreferences(
        strategy=draw(st.sampled_from(list(PurchaseStrategy))),
        target_coverage_pct=draw(st.decimals(min_value="50", max_value="100", places=2)),
        term_preference=draw(st.one_of(st.none(), st.sampled_from(list(CommitmentTerm)))),
        payment_preference=draw(st.one_of(st.none(), st.sampled_from(list(PaymentOption)))),
        target_regions=draw(st.lists(st.sampled_from(["us-east-1", "us-west-2", "eu-west-1"]), min_size=1, max_size=3, unique=True))
    )
    
    # Create AnalysisResult
    return AnalysisResult(
        coverage={service_name: service_coverage},
        utilization={service_name: service_utilization},
        timeline=timeline,
        coverage_projections={service_name: [projection]},
        plans=[purchase_plan],
        comparison=comparison,
        preferences=preferences,
        data_source=draw(st.sampled_from(list(DataSourceType))),
        analysis_date=draw(st.dates(min_value=date(2024, 1, 1), max_value=date(2025, 12, 31))),
        supplementary_available=draw(st.booleans())
    )


class TestReportGeneratorPropertyBased:
    """Property-based tests for ReportGenerator.
    
    **Feature: ri-sp-purchase-planner, Property 19: JSON 직렬화 라운드트립**
    """

    @given(result=generate_analysis_result())
    @settings(max_examples=100)
    def test_property_19_json_serialization_roundtrip(self, result: AnalysisResult):
        """
        Property 19: JSON 직렬화 라운드트립
        
        For any 유효한 AnalysisResult 객체에 대해, serialize_to_json 후 deserialize_from_json을 
        수행하면 원본 객체와 동일한 결과를 반환해야 한다.
        
        **Validates: Requirements 8.1, 8.2**
        """
        generator = ReportGenerator()
        
        # Serialize to JSON
        json_str = generator.serialize_to_json(result)
        
        # Deserialize back to object
        restored = generator.deserialize_from_json(json_str)
        
        # Verify all top-level fields are preserved
        assert restored.data_source == result.data_source
        assert restored.analysis_date == result.analysis_date
        assert restored.supplementary_available == result.supplementary_available
        
        # Verify coverage is preserved
        assert len(restored.coverage) == len(result.coverage)
        for service, original_cov in result.coverage.items():
            restored_cov = restored.coverage[service]
            assert restored_cov.service == original_cov.service
            assert restored_cov.total_cost == original_cov.total_cost
            assert restored_cov.ri_covered_cost == original_cov.ri_covered_cost
            assert restored_cov.sp_covered_cost == original_cov.sp_covered_cost
            assert restored_cov.on_demand_cost == original_cov.on_demand_cost
            assert restored_cov.ri_coverage_pct == original_cov.ri_coverage_pct
            assert restored_cov.sp_coverage_pct == original_cov.sp_coverage_pct
            assert restored_cov.total_coverage_pct == original_cov.total_coverage_pct
            
            # Verify family breakdown
            assert len(restored_cov.breakdown_by_family) == len(original_cov.breakdown_by_family)
            for family, original_fam in original_cov.breakdown_by_family.items():
                restored_fam = restored_cov.breakdown_by_family[family]
                assert restored_fam.instance_family == original_fam.instance_family
                assert restored_fam.total_cost == original_fam.total_cost
                assert restored_fam.coverage_pct == original_fam.coverage_pct
        
        # Verify utilization is preserved
        assert len(restored.utilization) == len(result.utilization)
        for service, original_util in result.utilization.items():
            restored_util = restored.utilization[service]
            assert restored_util.service == original_util.service
            assert restored_util.ri_utilization_pct == original_util.ri_utilization_pct
            assert restored_util.sp_utilization_pct == original_util.sp_utilization_pct
            assert restored_util.ri_unused_cost == original_util.ri_unused_cost
            assert restored_util.sp_unused_cost == original_util.sp_unused_cost
        
        # Verify timeline is preserved
        assert len(restored.timeline.commitments) == len(result.timeline.commitments)
        for i, original_exp in enumerate(result.timeline.commitments):
            restored_exp = restored.timeline.commitments[i]
            assert restored_exp.days_until_expiry == original_exp.days_until_expiry
            assert restored_exp.monthly_coverage_impact == original_exp.monthly_coverage_impact
            
            # Verify commitment details
            assert restored_exp.commitment.arn == original_exp.commitment.arn
            assert restored_exp.commitment.commitment_type == original_exp.commitment.commitment_type
            assert restored_exp.commitment.service == original_exp.commitment.service
            assert restored_exp.commitment.region == original_exp.commitment.region
            assert restored_exp.commitment.start_date == original_exp.commitment.start_date
            assert restored_exp.commitment.end_date == original_exp.commitment.end_date
        
        # Verify coverage projections are preserved
        assert len(restored.coverage_projections) == len(result.coverage_projections)
        for service, original_projs in result.coverage_projections.items():
            restored_projs = restored.coverage_projections[service]
            assert len(restored_projs) == len(original_projs)
            for i, original_proj in enumerate(original_projs):
                restored_proj = restored_projs[i]
                assert restored_proj.month == original_proj.month
                assert restored_proj.projected_coverage_pct == original_proj.projected_coverage_pct
                assert restored_proj.coverage_delta == original_proj.coverage_delta
        
        # Verify plans are preserved
        assert len(restored.plans) == len(result.plans)
        for i, original_plan in enumerate(result.plans):
            restored_plan = restored.plans[i]
            assert restored_plan.plan_name == original_plan.plan_name
            assert restored_plan.plan_description == original_plan.plan_description
            assert restored_plan.total_annual_cost == original_plan.total_annual_cost
            assert restored_plan.total_annual_savings == original_plan.total_annual_savings
            assert restored_plan.savings_vs_on_demand_pct == original_plan.savings_vs_on_demand_pct
            
            # Verify items
            assert len(restored_plan.items) == len(original_plan.items)
            for j, original_item in enumerate(original_plan.items):
                restored_item = restored_plan.items[j]
                assert restored_item.service == original_item.service
                assert restored_item.instance_family == original_item.instance_family
                assert restored_item.commitment_type == original_item.commitment_type
                assert restored_item.quantity == original_item.quantity
                assert restored_item.monthly_cost == original_item.monthly_cost
        
        # Verify preferences are preserved
        assert restored.preferences.strategy == result.preferences.strategy
        assert restored.preferences.target_coverage_pct == result.preferences.target_coverage_pct
        assert restored.preferences.term_preference == result.preferences.term_preference
        assert restored.preferences.payment_preference == result.preferences.payment_preference
        assert restored.preferences.target_regions == result.preferences.target_regions
        
        # Verify comparison is preserved
        assert len(restored.comparison.plans) == len(result.comparison.plans)
        assert restored.comparison.comparison_metrics == result.comparison.comparison_metrics


class TestReportGeneratorOutputValidation:
    """Unit tests for Report Generator output validation.
    
    Tests specific output scenarios for JSON/CSV/Excel exports.
    Validates Requirements 8.1, 8.3, 8.4.
    """

    def test_json_output_contains_all_required_fields(self, sample_analysis_result):
        """Test that JSON output contains all required fields per requirement 8.1."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        json_data = json.loads(json_str)
        
        # Verify top-level required fields
        required_fields = [
            'coverage', 'utilization', 'timeline', 'coverage_projections',
            'plans', 'comparison', 'preferences', 'data_source',
            'analysis_date', 'supplementary_available'
        ]
        for field in required_fields:
            assert field in json_data, f"JSON must contain required field: {field}"
        
        # Verify coverage structure
        assert isinstance(json_data['coverage'], dict)
        for service, cov in json_data['coverage'].items():
            assert 'service' in cov
            assert 'total_cost' in cov
            assert 'ri_coverage_pct' in cov
            assert 'sp_coverage_pct' in cov
            assert 'total_coverage_pct' in cov
            assert 'breakdown_by_family' in cov
        
        # Verify plans structure
        assert isinstance(json_data['plans'], list)
        assert len(json_data['plans']) > 0
        for plan in json_data['plans']:
            assert 'plan_name' in plan
            assert 'items' in plan
            assert 'total_annual_savings' in plan
            assert 'monthly_purchase_timeline' in plan

    def test_csv_output_format_validation(self, sample_purchase_plan):
        """Test that CSV output has correct format per requirement 8.3."""
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "test_output.csv"
            generator.export_to_csv([sample_purchase_plan], str(output_path))
            
            # Verify file exists and is readable
            assert output_path.exists()
            assert output_path.stat().st_size > 0
            
            # Verify CSV structure
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                rows = list(reader)
                
                # Verify header columns
                expected_columns = [
                    'Plan Name', 'Service', 'Instance Family',
                    'Commitment Type', 'Term', 'Payment Option',
                    'Quantity', 'Hourly Commitment', 'Monthly Cost',
                    'Purchase Month', 'Region'
                ]
                assert reader.fieldnames == expected_columns
                
                # Verify data integrity
                assert len(rows) == len(sample_purchase_plan.items)
                for row in rows:
                    assert row['Plan Name'] == sample_purchase_plan.plan_name
                    assert row['Service'] in ['AmazonEC2', 'AmazonRDS', 'AmazonElastiCache']
                    assert row['Commitment Type'] in ['standard_ri', 'convertible_ri', 'compute_sp', 'ec2_instance_sp', 'sagemaker_sp']

    def test_excel_output_format_validation(self, sample_purchase_plan):
        """Test that Excel output has correct format per requirement 8.3."""
        pytest.importorskip("openpyxl")
        
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "test_output.xlsx"
            generator.export_to_excel([sample_purchase_plan], str(output_path))
            
            # Verify file exists
            assert output_path.exists()
            assert output_path.stat().st_size > 0
            
            # Verify Excel structure
            import openpyxl
            wb = openpyxl.load_workbook(output_path)
            ws = wb.active
            
            # Verify header row formatting
            assert ws.cell(1, 1).value == "Plan Name"
            assert ws.cell(1, 1).font.bold is True
            # Color can be FF366092 or 00366092 depending on openpyxl version
            assert ws.cell(1, 1).fill.start_color.rgb in ["FF366092", "00366092"]
            
            # Verify data rows
            assert ws.max_row == len(sample_purchase_plan.items) + 1  # +1 for header
            
            # Verify column widths are set
            for col in range(1, 12):
                col_letter = openpyxl.utils.get_column_letter(col)
                assert ws.column_dimensions[col_letter].width > 0

    def test_report_includes_service_coverage_status(self, sample_analysis_result):
        """Test that report includes service coverage status per requirement 8.4."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        json_data = json.loads(json_str)
        
        # Verify service coverage is present
        assert 'coverage' in json_data
        assert len(json_data['coverage']) > 0
        
        # Verify each service has complete coverage information
        for service, cov in json_data['coverage'].items():
            assert 'total_cost' in cov
            assert 'ri_covered_cost' in cov
            assert 'sp_covered_cost' in cov
            assert 'on_demand_cost' in cov
            assert 'ri_coverage_pct' in cov
            assert 'sp_coverage_pct' in cov
            assert 'total_coverage_pct' in cov
            
            # Verify coverage percentages are valid
            ri_pct = Decimal(str(cov['ri_coverage_pct']))
            sp_pct = Decimal(str(cov['sp_coverage_pct']))
            total_pct = Decimal(str(cov['total_coverage_pct']))
            
            assert 0 <= ri_pct <= 100
            assert 0 <= sp_pct <= 100
            assert 0 <= total_pct <= 100

    def test_report_includes_purchase_plan_details(self, sample_analysis_result):
        """Test that report includes purchase plan details per requirement 8.4."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        json_data = json.loads(json_str)
        
        # Verify plans are present
        assert 'plans' in json_data
        assert len(json_data['plans']) > 0
        
        # Verify each plan has complete details
        for plan in json_data['plans']:
            assert 'plan_name' in plan
            assert 'plan_description' in plan
            assert 'items' in plan
            assert 'coverage_results' in plan
            assert 'total_annual_cost' in plan
            assert 'total_annual_savings' in plan
            assert 'savings_vs_on_demand_pct' in plan
            assert 'total_unused_commitment_cost' in plan
            
            # Verify each item has required fields
            for item in plan['items']:
                assert 'service' in item
                assert 'commitment_type' in item
                assert 'term' in item
                assert 'payment_option' in item
                assert 'monthly_cost' in item
                assert 'purchase_month' in item
                assert 'region' in item

    def test_report_includes_monthly_purchase_timeline(self, sample_analysis_result):
        """Test that report includes monthly purchase timeline per requirement 8.4."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        json_data = json.loads(json_str)
        
        # Verify plans have monthly timeline
        assert 'plans' in json_data
        for plan in json_data['plans']:
            assert 'monthly_purchase_timeline' in plan
            assert isinstance(plan['monthly_purchase_timeline'], dict)
            
            # Verify timeline structure
            for month, items in plan['monthly_purchase_timeline'].items():
                # Verify month format (YYYY-MM)
                assert len(month) == 7
                assert month[4] == '-'
                
                # Verify items in timeline
                assert isinstance(items, list)
                for item in items:
                    assert 'service' in item
                    assert 'purchase_month' in item
                    assert item['purchase_month'] == month

    def test_report_includes_expected_savings(self, sample_analysis_result):
        """Test that report includes expected savings per requirement 8.4."""
        generator = ReportGenerator()
        json_str = generator.serialize_to_json(sample_analysis_result)
        json_data = json.loads(json_str)
        
        # Verify plans have savings information
        assert 'plans' in json_data
        for plan in json_data['plans']:
            assert 'total_annual_savings' in plan
            assert 'savings_vs_on_demand_pct' in plan
            
            # Verify savings values are valid
            savings = Decimal(str(plan['total_annual_savings']))
            savings_pct = Decimal(str(plan['savings_vs_on_demand_pct']))
            
            assert savings >= 0, "Savings must be non-negative"
            assert 0 <= savings_pct <= 100, "Savings percentage must be 0-100"

    def test_csv_export_with_empty_plans(self):
        """Test CSV export handles empty plans list gracefully."""
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "empty.csv"
            generator.export_to_csv([], str(output_path))
            
            # File should exist with header only
            assert output_path.exists()
            
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                # Should have header but no data rows
                assert len(rows) == 1
                assert rows[0][0] == "Plan Name"

    def test_excel_export_with_empty_plans(self):
        """Test Excel export handles empty plans list gracefully."""
        pytest.importorskip("openpyxl")
        
        generator = ReportGenerator()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "empty.xlsx"
            generator.export_to_excel([], str(output_path))
            
            # File should exist with header only
            assert output_path.exists()
            
            import openpyxl
            wb = openpyxl.load_workbook(output_path)
            ws = wb.active
            
            # Should have header row only
            assert ws.max_row == 1
            assert ws.cell(1, 1).value == "Plan Name"

    def test_json_serialization_preserves_decimal_precision(self, sample_analysis_result):
        """Test that JSON serialization preserves Decimal precision per requirement 8.1."""
        generator = ReportGenerator()
        
        # Modify sample to have precise decimals
        sample_analysis_result.plans[0].total_annual_cost = Decimal("12345.678")
        sample_analysis_result.plans[0].total_annual_savings = Decimal("2345.6789")
        sample_analysis_result.plans[0].savings_vs_on_demand_pct = Decimal("18.98765")
        
        # Serialize and deserialize
        json_str = generator.serialize_to_json(sample_analysis_result)
        restored = generator.deserialize_from_json(json_str)
        
        # Verify precision is preserved
        assert restored.plans[0].total_annual_cost == Decimal("12345.678")
        assert restored.plans[0].total_annual_savings == Decimal("2345.6789")
        assert restored.plans[0].savings_vs_on_demand_pct == Decimal("18.98765")

    def test_csv_export_handles_special_characters(self):
        """Test CSV export handles special characters in plan names and descriptions."""
        generator = ReportGenerator()
        
        # Create plan with special characters
        item = PurchaseItem(
            service="AmazonEC2",
            instance_family="m5",
            commitment_type=CommitmentType.STANDARD_RI,
            term=CommitmentTerm.ONE_YEAR,
            payment_option=PaymentOption.ALL_UPFRONT,
            quantity=5,
            hourly_commitment=Decimal("2.5"),
            monthly_cost=Decimal("1800.00"),
            purchase_month="2025-01",
            region="us-east-1"
        )
        
        plan = PurchasePlan(
            plan_name='Plan with "quotes" and, commas',
            plan_description="Description with\nnewlines",
            items=[item],
            coverage_results=[],
            total_annual_cost=Decimal("21600.00"),
            total_annual_savings=Decimal("4320.00"),
            savings_vs_on_demand_pct=Decimal("20.0"),
            total_unused_commitment_cost=Decimal("0.00"),
            monthly_purchase_timeline={"2025-01": [item]}
        )
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "special_chars.csv"
            generator.export_to_csv([plan], str(output_path))
            
            # Verify file can be read back correctly
            with open(output_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                # CSV should handle special characters properly
                assert len(rows) == 2
                assert 'Plan with "quotes" and, commas' in rows[1][0]


class TestReportGeneratorProperty20:
    """Property-based tests for report required sections.
    
    **Feature: ri-sp-purchase-planner, Property 20: 보고서 필수 섹션 포함**
    """

    @given(result=generate_analysis_result())
    @settings(max_examples=100)
    def test_property_20_report_required_sections(self, result: AnalysisResult):
        """
        Property 20: 보고서 필수 섹션 포함
        
        For any 생성된 보고서에 대해, 서비스별 Coverage 현황, 구매 계획 상세, 
        월별 구매 타임라인, 예상 절감액 정보가 모두 포함되어야 한다.
        
        **Validates: Requirements 8.4**
        """
        generator = ReportGenerator()
        
        # Test CSV export contains required sections
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "report.csv"
            generator.export_to_csv(result.plans, str(csv_path))
            
            # Read CSV content
            with open(csv_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                rows = list(reader)
            
            # Verify CSV has header and data
            assert len(rows) >= 1, "CSV must have at least header row"
            header = rows[0]
            
            # Required sections in CSV:
            # 1. 구매 계획 상세 (Purchase plan details)
            assert 'Plan Name' in header, "CSV must include Plan Name (구매 계획 상세)"
            assert 'Service' in header, "CSV must include Service (구매 계획 상세)"
            assert 'Commitment Type' in header, "CSV must include Commitment Type (구매 계획 상세)"
            assert 'Monthly Cost' in header, "CSV must include Monthly Cost (구매 계획 상세)"
            
            # 2. 월별 구매 타임라인 (Monthly purchase timeline)
            assert 'Purchase Month' in header, "CSV must include Purchase Month (월별 구매 타임라인)"
            
            # Verify data rows exist for each plan
            if len(result.plans) > 0 and len(result.plans[0].items) > 0:
                assert len(rows) > 1, "CSV must have data rows when plans exist"
        
        # Test JSON serialization contains required sections
        json_str = generator.serialize_to_json(result)
        json_data = json.loads(json_str)
        
        # Required sections in JSON:
        # 1. 서비스별 Coverage 현황 (Service coverage status)
        assert 'coverage' in json_data, "JSON must include coverage (서비스별 Coverage 현황)"
        assert isinstance(json_data['coverage'], dict), "Coverage must be a dictionary"
        
        # Verify coverage contains service-level information
        for service, cov_data in json_data['coverage'].items():
            assert 'service' in cov_data, f"Coverage for {service} must include service name"
            assert 'total_cost' in cov_data, f"Coverage for {service} must include total_cost"
            assert 'ri_coverage_pct' in cov_data, f"Coverage for {service} must include ri_coverage_pct"
            assert 'sp_coverage_pct' in cov_data, f"Coverage for {service} must include sp_coverage_pct"
            assert 'total_coverage_pct' in cov_data, f"Coverage for {service} must include total_coverage_pct"
        
        # 2. 구매 계획 상세 (Purchase plan details)
        assert 'plans' in json_data, "JSON must include plans (구매 계획 상세)"
        assert isinstance(json_data['plans'], list), "Plans must be a list"
        
        # Verify each plan contains required details
        for plan_data in json_data['plans']:
            assert 'plan_name' in plan_data, "Plan must include plan_name"
            assert 'plan_description' in plan_data, "Plan must include plan_description"
            assert 'items' in plan_data, "Plan must include items"
            assert 'coverage_results' in plan_data, "Plan must include coverage_results"
            
            # 3. 월별 구매 타임라인 (Monthly purchase timeline)
            assert 'monthly_purchase_timeline' in plan_data, "Plan must include monthly_purchase_timeline (월별 구매 타임라인)"
            assert isinstance(plan_data['monthly_purchase_timeline'], dict), "Monthly timeline must be a dictionary"
            
            # 4. 예상 절감액 (Expected savings)
            assert 'total_annual_savings' in plan_data, "Plan must include total_annual_savings (예상 절감액)"
            assert 'savings_vs_on_demand_pct' in plan_data, "Plan must include savings_vs_on_demand_pct (예상 절감액)"
            
            # Verify savings are valid numbers
            savings = Decimal(str(plan_data['total_annual_savings']))
            assert savings >= 0, "Total annual savings must be non-negative"
            
            savings_pct = Decimal(str(plan_data['savings_vs_on_demand_pct']))
            assert 0 <= savings_pct <= 100, "Savings percentage must be between 0 and 100"
        
        # Test Excel export contains required sections (if openpyxl available)
        try:
            import openpyxl
            
            with tempfile.TemporaryDirectory() as tmpdir:
                excel_path = Path(tmpdir) / "report.xlsx"
                generator.export_to_excel(result.plans, str(excel_path))
                
                # Read Excel content
                wb = openpyxl.load_workbook(excel_path)
                ws = wb.active
                
                # Get header row
                header_row = [cell.value for cell in ws[1]]
                
                # Required sections in Excel:
                # 1. 구매 계획 상세 (Purchase plan details)
                assert 'Plan Name' in header_row, "Excel must include Plan Name (구매 계획 상세)"
                assert 'Service' in header_row, "Excel must include Service (구매 계획 상세)"
                assert 'Commitment Type' in header_row, "Excel must include Commitment Type (구매 계획 상세)"
                assert 'Monthly Cost' in header_row, "Excel must include Monthly Cost (구매 계획 상세)"
                
                # 2. 월별 구매 타임라인 (Monthly purchase timeline)
                assert 'Purchase Month' in header_row, "Excel must include Purchase Month (월별 구매 타임라인)"
                
                # Verify data rows exist for each plan
                if len(result.plans) > 0 and len(result.plans[0].items) > 0:
                    assert ws.max_row > 1, "Excel must have data rows when plans exist"
        
        except ImportError:
            # openpyxl not available, skip Excel test
            pass
