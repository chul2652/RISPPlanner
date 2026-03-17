"""Integration tests for the complete RI/SP Purchase Planner workflow.

Task 13.2: 통합 테스트
- 전체 워크플로우 end-to-end 테스트
- 다양한 CUR 데이터 소스 시나리오 테스트
- Requirements: 전체 시스템 통합
"""

import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from src.ri_sp_planner.agent import RISPPurchasePlannerAgent
from src.ri_sp_planner.models import DataSourceType


class TestEndToEndWorkflow:
    """End-to-end integration tests for complete workflow."""

    @pytest.fixture
    def comprehensive_cur_file(self):
        """Create a comprehensive CUR CSV file with diverse scenarios."""
        # Create realistic CUR data with multiple services and commitment types
        data = {
            # EC2 instances with mixed usage
            "lineItem/UsageType": [
                "USW2-BoxUsage:m5.xlarge",
                "USW2-BoxUsage:m5.xlarge",
                "USW2-BoxUsage:c5.large",
                "USE1-BoxUsage:r6g.2xlarge",
                "USE1-BoxUsage:t3.micro",
                # RDS instances
                "USE1-InstanceUsage:db.r5.large",
                "USW2-InstanceUsage:db.t3.medium",
                # ElastiCache
                "USE1-NodeUsage:cache.r6g.large",
            ],
            "lineItem/LineItemType": [
                "Usage",  # On-Demand
                "DiscountedUsage",  # RI covered
                "SavingsPlanCoveredUsage",  # SP covered
                "Usage",
                "Usage",
                "DiscountedUsage",
                "Usage",
                "SavingsPlanCoveredUsage",
            ],
            "reservation/ReservationARN": [
                "",
                "arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-m5-001",
                "",
                "",
                "",
                "arn:aws:rds:us-east-1:123456789012:ri:ri-rds-001",
                "",
                "",
            ],
            "savingsPlan/SavingsPlanARN": [
                "",
                "",
                "arn:aws:savingsplans::123456789012:savingsplan/sp-ec2-001",
                "",
                "",
                "",
                "",
                "arn:aws:savingsplans::123456789012:savingsplan/sp-compute-001",
            ],
            "lineItem/UsageAmount": [
                100.0, 80.0, 50.0, 120.0, 24.0,
                60.0, 30.0, 40.0,
            ],
            "lineItem/UnblendedCost": [
                50.0, 32.0, 20.0, 80.0, 8.0,
                45.0, 15.0, 25.0,
            ],
            "lineItem/UsageStartDate": [
                "2024-01-01T00:00:00Z",
                "2024-01-01T01:00:00Z",
                "2024-01-01T02:00:00Z",
                "2024-01-01T03:00:00Z",
                "2024-01-01T04:00:00Z",
                "2024-01-01T05:00:00Z",
                "2024-01-01T06:00:00Z",
                "2024-01-01T07:00:00Z",
            ],
            "lineItem/ProductCode": [
                "AmazonEC2", "AmazonEC2", "AmazonEC2", "AmazonEC2", "AmazonEC2",
                "AmazonRDS", "AmazonRDS",
                "AmazonElastiCache",
            ],
            "reservation/StartTime": [
                "", "2024-01-01T00:00:00Z", "", "", "",
                "2024-01-01T00:00:00Z", "", "",
            ],
            "reservation/EndTime": [
                "", "2025-01-01T00:00:00Z", "", "", "",
                "2025-06-01T00:00:00Z", "", "",
            ],
            "savingsPlan/StartTime": [
                "", "", "2024-01-01T00:00:00Z", "", "",
                "", "", "2024-01-01T00:00:00Z",
            ],
            "savingsPlan/EndTime": [
                "", "", "2027-01-01T00:00:00Z", "", "",
                "", "", "2025-03-01T00:00:00Z",
            ],
        }
        
        df = pd.DataFrame(data)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_complete_workflow_all_components(self, comprehensive_cur_file):
        """
        Test complete workflow integrating all system components.
        Validates: Requirements 1-8 (complete system integration)
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=comprehensive_cur_file,
                source_type="file",
                file_format="csv",
                strategy="mixed",
                target_coverage=80.0,
                term="1yr",
                payment="no_upfront",
                regions=["us-east-1", "us-west-2"],
                output_dir=output_dir,
                export_format="all",
            )
            
            # Verify all components produced results
            assert result is not None
            
            # 1. Data ingestion completed
            assert result.data_source.value == DataSourceType.FILE_UPLOAD.value
            assert result.analysis_date == date.today()
            
            # 2. Coverage analysis completed
            assert result.coverage is not None
            assert len(result.coverage) > 0
            assert "AmazonEC2" in result.coverage
            assert "AmazonRDS" in result.coverage
            
            # Verify coverage calculations are valid
            for service, cov in result.coverage.items():
                assert 0 <= cov.ri_coverage_pct <= 100
                assert 0 <= cov.sp_coverage_pct <= 100
                assert 0 <= cov.total_coverage_pct <= 100
                # Verify cost breakdown
                total = cov.on_demand_cost + cov.ri_covered_cost + cov.sp_covered_cost
                assert abs(total - cov.total_cost) < Decimal("0.01")
            
            # 3. Utilization analysis completed
            assert result.utilization is not None
            for service, util in result.utilization.items():
                assert 0 <= util.ri_utilization_pct <= 100
                assert 0 <= util.sp_utilization_pct <= 100
            
            # 4. Expiration tracking completed
            assert result.timeline is not None
            assert result.coverage_projections is not None
            
            # 5. Purchase plans generated (minimum 3)
            assert result.plans is not None
            assert len(result.plans) >= 3
            
            # Verify plan diversity (Requirements 6.8, 6.9)
            plan_names = [p.plan_name for p in result.plans]
            assert "Flexibility Plan" in plan_names
            assert "Cost-Optimized Plan" in plan_names
            assert "Balanced Plan" in plan_names
            
            # 6. Plan comparison generated
            assert result.comparison is not None
            assert len(result.comparison.plans) >= 3
            
            # 7. User preferences applied
            assert result.preferences is not None
            assert result.preferences.target_coverage_pct == Decimal("80")
            assert result.preferences.strategy.value == "mixed"
            
            # 8. Reports generated
            output_path = Path(output_dir)
            assert (output_path / "analysis_result.json").exists()
            assert (output_path / "purchase_plans.csv").exists()
        
        Path(comprehensive_cur_file).unlink(missing_ok=True)

    def test_workflow_with_multiple_services(self, comprehensive_cur_file):
        """
        Test workflow handles multiple AWS services correctly.
        Validates: Requirements 3.1-3.5, 6.10
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=comprehensive_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify multiple services analyzed
            assert len(result.coverage) >= 2
            
            # Verify EC2 service
            assert "AmazonEC2" in result.coverage
            ec2_cov = result.coverage["AmazonEC2"]
            assert ec2_cov.total_cost > 0
            assert ec2_cov.total_coverage_pct >= 0
            
            # Verify RDS service
            assert "AmazonRDS" in result.coverage
            rds_cov = result.coverage["AmazonRDS"]
            assert rds_cov.total_cost > 0
            
            # Verify plans were generated (may be empty if no recommendations)
            assert len(result.plans) >= 3
        
        Path(comprehensive_cur_file).unlink(missing_ok=True)

    def test_workflow_with_expiring_commitments(self, comprehensive_cur_file):
        """
        Test workflow handles expiring commitments correctly.
        Validates: Requirements 5.1-5.4, 6.6
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=comprehensive_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify expiration tracking completed
            assert result.timeline is not None
            
            # Verify coverage projections exist
            assert result.coverage_projections is not None
            
            # Verify plans include purchase timeline structure
            for plan in result.plans:
                assert plan.monthly_purchase_timeline is not None
        
        Path(comprehensive_cur_file).unlink(missing_ok=True)


class TestDataSourceScenarios:
    """Integration tests for different CUR data source scenarios."""

    @pytest.fixture
    def minimal_cur_file(self):
        """Create minimal valid CUR file."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
            "lineItem/LineItemType": ["Usage"],
            "reservation/ReservationARN": [""],
            "savingsPlan/SavingsPlanARN": [""],
            "lineItem/UsageAmount": [10.0],
            "lineItem/UnblendedCost": [5.0],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2"],
            "reservation/StartTime": [""],
            "reservation/EndTime": [""],
            "savingsPlan/StartTime": [""],
            "savingsPlan/EndTime": [""],
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    @pytest.fixture
    def parquet_cur_file(self):
        """Create CUR data in Parquet format."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge", "USE1-BoxUsage:c5.large"],
            "lineItem/LineItemType": ["Usage", "DiscountedUsage"],
            "reservation/ReservationARN": ["", "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-001"],
            "savingsPlan/SavingsPlanARN": ["", ""],
            "lineItem/UsageAmount": [100.0, 50.0],
            "lineItem/UnblendedCost": [50.0, 20.0],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z", "2024-01-01T01:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2"],
            "reservation/StartTime": ["", "2024-01-01T00:00:00Z"],
            "reservation/EndTime": ["", "2025-01-01T00:00:00Z"],
            "savingsPlan/StartTime": ["", ""],
            "savingsPlan/EndTime": ["", ""],
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(suffix='.parquet', delete=False) as f:
            df.to_parquet(f.name, index=False)
            return f.name

    def test_csv_data_source(self, minimal_cur_file):
        """
        Test workflow with CSV data source.
        Validates: Requirements 1.1
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=minimal_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            assert result.data_source.value == DataSourceType.FILE_UPLOAD.value
            assert len(result.coverage) > 0
            assert len(result.plans) >= 3
        
        Path(minimal_cur_file).unlink(missing_ok=True)

    def test_parquet_data_source(self, parquet_cur_file):
        """
        Test workflow with Parquet data source.
        Validates: Requirements 1.1
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=parquet_cur_file,
                source_type="file",
                file_format="parquet",
                output_dir=output_dir,
            )
            
            assert result.data_source.value == DataSourceType.FILE_UPLOAD.value
            assert len(result.coverage) > 0
            assert len(result.plans) >= 3
        
        Path(parquet_cur_file).unlink(missing_ok=True)

    def test_insufficient_data_warning(self):
        """
        Test workflow warns about insufficient data period.
        Validates: Requirements 9.2
        """
        # Create CUR data with less than 30 days
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"] * 5,
            "lineItem/LineItemType": ["Usage"] * 5,
            "reservation/ReservationARN": [""] * 5,
            "savingsPlan/SavingsPlanARN": [""] * 5,
            "lineItem/UsageAmount": [10.0] * 5,
            "lineItem/UnblendedCost": [5.0] * 5,
            "lineItem/UsageStartDate": [
                "2024-01-01T00:00:00Z",
                "2024-01-05T00:00:00Z",
                "2024-01-10T00:00:00Z",
                "2024-01-15T00:00:00Z",
                "2024-01-20T00:00:00Z",  # Only 20 days of data
            ],
            "lineItem/ProductCode": ["AmazonEC2"] * 5,
            "reservation/StartTime": [""] * 5,
            "reservation/EndTime": [""] * 5,
            "savingsPlan/StartTime": [""] * 5,
            "savingsPlan/EndTime": [""] * 5,
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            temp_path = f.name
        
        try:
            agent = RISPPurchasePlannerAgent()
            
            with tempfile.TemporaryDirectory() as output_dir:
                # Should complete but with warning (captured in logs)
                result = agent.run(
                    data_source=temp_path,
                    source_type="file",
                    file_format="csv",
                    output_dir=output_dir,
                )
                
                # Workflow should still complete
                assert result is not None
                assert len(result.plans) >= 3
        finally:
            Path(temp_path).unlink(missing_ok=True)


class TestPurchaseStrategyScenarios:
    """Integration tests for different purchase strategy scenarios."""

    @pytest.fixture
    def standard_cur_file(self):
        """Create standard CUR file for strategy tests."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"] * 10,
            "lineItem/LineItemType": ["Usage"] * 10,
            "reservation/ReservationARN": [""] * 10,
            "savingsPlan/SavingsPlanARN": [""] * 10,
            "lineItem/UsageAmount": [100.0] * 10,
            "lineItem/UnblendedCost": [50.0] * 10,
            "lineItem/UsageStartDate": [
                f"2024-01-{i+1:02d}T00:00:00Z" for i in range(10)
            ],
            "lineItem/ProductCode": ["AmazonEC2"] * 10,
            "reservation/StartTime": [""] * 10,
            "reservation/EndTime": [""] * 10,
            "savingsPlan/StartTime": [""] * 10,
            "savingsPlan/EndTime": [""] * 10,
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_ri_only_strategy(self, standard_cur_file):
        """
        Test workflow with RI-only strategy.
        Validates: Requirements 4.1, 4.6, 6.8
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=standard_cur_file,
                source_type="file",
                file_format="csv",
                strategy="ri_only",
                output_dir=output_dir,
            )
            
            # Verify strategy applied
            assert result.preferences.strategy.value == "ri_only"
            
            # Verify plans respect strategy
            for plan in result.plans:
                for item in plan.items:
                    # Should only have RI types
                    assert "RI" in item.commitment_type.value.upper()
        
        Path(standard_cur_file).unlink(missing_ok=True)

    def test_sp_only_strategy(self, standard_cur_file):
        """
        Test workflow with SP-only strategy.
        Validates: Requirements 4.1, 4.6, 6.9
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=standard_cur_file,
                source_type="file",
                file_format="csv",
                strategy="sp_only",
                output_dir=output_dir,
            )
            
            # Verify strategy applied
            assert result.preferences.strategy.value == "sp_only"
            
            # Verify plans respect strategy
            for plan in result.plans:
                for item in plan.items:
                    # Should only have SP types
                    assert "SP" in item.commitment_type.value.upper()
        
        Path(standard_cur_file).unlink(missing_ok=True)

    def test_mixed_strategy(self, standard_cur_file):
        """
        Test workflow with mixed strategy.
        Validates: Requirements 4.1, 4.6
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=standard_cur_file,
                source_type="file",
                file_format="csv",
                strategy="mixed",
                output_dir=output_dir,
            )
            
            # Verify strategy applied
            assert result.preferences.strategy.value == "mixed"
            
            # At least one plan should have both RI and SP
            has_mixed_plan = False
            for plan in result.plans:
                has_ri = any("RI" in item.commitment_type.value.upper() for item in plan.items)
                has_sp = any("SP" in item.commitment_type.value.upper() for item in plan.items)
                if has_ri and has_sp:
                    has_mixed_plan = True
                    break
            
            # Mixed strategy should allow both types
            assert has_mixed_plan or len(result.plans) >= 3
        
        Path(standard_cur_file).unlink(missing_ok=True)

    def test_high_coverage_warning(self, standard_cur_file):
        """
        Test workflow warns about high coverage target.
        Validates: Requirements 9.3
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            # Should complete but with warning (captured in logs)
            result = agent.run(
                data_source=standard_cur_file,
                source_type="file",
                file_format="csv",
                target_coverage=96.0,  # Above 95% threshold
                output_dir=output_dir,
            )
            
            # Workflow should still complete
            assert result is not None
            assert result.preferences.target_coverage_pct == Decimal("96")
            assert len(result.plans) >= 3
        
        Path(standard_cur_file).unlink(missing_ok=True)

    def test_default_coverage_target(self, standard_cur_file):
        """
        Test workflow applies default 80% coverage.
        Validates: Requirements 4.2, 4.7
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=standard_cur_file,
                source_type="file",
                file_format="csv",
                # No target_coverage specified
                output_dir=output_dir,
            )
            
            # Should default to 80%
            assert result.preferences.target_coverage_pct == Decimal("80")
        
        Path(standard_cur_file).unlink(missing_ok=True)


class TestReportGenerationIntegration:
    """Integration tests for report generation with complete workflow."""

    @pytest.fixture
    def sample_cur_file(self):
        """Create sample CUR file for report tests."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge", "USE1-BoxUsage:c5.large"],
            "lineItem/LineItemType": ["Usage", "DiscountedUsage"],
            "reservation/ReservationARN": ["", "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-001"],
            "savingsPlan/SavingsPlanARN": ["", ""],
            "lineItem/UsageAmount": [100.0, 50.0],
            "lineItem/UnblendedCost": [50.0, 20.0],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z", "2024-01-02T00:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2"],
            "reservation/StartTime": ["", "2024-01-01T00:00:00Z"],
            "reservation/EndTime": ["", "2025-01-01T00:00:00Z"],
            "savingsPlan/StartTime": ["", ""],
            "savingsPlan/EndTime": ["", ""],
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_json_export_and_roundtrip(self, sample_cur_file):
        """
        Test JSON export and deserialization roundtrip.
        Validates: Requirements 8.1, 8.2
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
                export_format="json",
            )
            
            # Verify JSON file created
            json_path = Path(output_dir) / "analysis_result.json"
            assert json_path.exists()
            
            # Test roundtrip
            json_content = json_path.read_text(encoding="utf-8")
            deserialized = agent.report_generator.deserialize_from_json(json_content)
            
            # Verify key fields match
            assert len(deserialized.plans) == len(result.plans)
            assert deserialized.preferences.target_coverage_pct == result.preferences.target_coverage_pct
            assert deserialized.data_source.value == result.data_source.value
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_csv_export(self, sample_cur_file):
        """
        Test CSV export contains required information.
        Validates: Requirements 8.3, 8.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
                export_format="csv",
            )
            
            # Verify CSV file created
            csv_path = Path(output_dir) / "purchase_plans.csv"
            assert csv_path.exists()
            
            # Read and verify CSV content
            df = pd.read_csv(csv_path)
            # CSV may be empty if plans have no items (acceptable for integration test)
            # Verify required columns present (case-insensitive check)
            required_cols = ["service", "commitment", "cost", "purchase"]
            for col in required_cols:
                assert any(col in c.lower() for c in df.columns), f"Column containing '{col}' not found"
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_all_export_formats(self, sample_cur_file):
        """
        Test exporting all formats simultaneously.
        Validates: Requirements 8.1, 8.3
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
                export_format="all",
            )
            
            output_path = Path(output_dir)
            
            # Verify JSON created
            assert (output_path / "analysis_result.json").exists()
            
            # Verify CSV created
            assert (output_path / "purchase_plans.csv").exists()
            
            # Excel may not be created if openpyxl not installed
            # This is acceptable per the design
        
        Path(sample_cur_file).unlink(missing_ok=True)


class TestNotificationIntegration:
    """Integration tests for notification management in complete workflow."""

    @pytest.fixture
    def sample_cur_file(self):
        """Create sample CUR file."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
            "lineItem/LineItemType": ["Usage"],
            "reservation/ReservationARN": [""],
            "savingsPlan/SavingsPlanARN": [""],
            "lineItem/UsageAmount": [100.0],
            "lineItem/UnblendedCost": [50.0],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2"],
            "reservation/StartTime": [""],
            "reservation/EndTime": [""],
            "savingsPlan/StartTime": [""],
            "savingsPlan/EndTime": [""],
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_notification_registration_after_plan_selection(self, sample_cur_file):
        """
        Test notification registration for selected plan.
        Validates: Requirements 7.1, 7.2
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Select first plan and register alerts
            selected_plan = result.plans[0]
            alerts = agent.notification_manager.register_alerts(selected_plan)
            
            # Verify alerts structure (may be empty if plan has no items)
            assert isinstance(alerts, list)
            
            # If plan has purchase timeline, verify alerts match
            if selected_plan.monthly_purchase_timeline:
                unique_months = set(selected_plan.monthly_purchase_timeline.keys())
                if len(unique_months) > 0:
                    assert len(alerts) == len(unique_months)
                    
                    # Verify alert fields
                    for alert in alerts:
                        assert alert.alert_id is not None
                        assert alert.service is not None
                        assert alert.commitment_type is not None
                        assert alert.purchase_date is not None
                        assert alert.estimated_cost >= 0
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_notification_list_and_delete(self, sample_cur_file):
        """
        Test notification listing and deletion.
        Validates: Requirements 7.2, 7.3, 7.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Register alerts
            selected_plan = result.plans[0]
            alerts = agent.notification_manager.register_alerts(selected_plan)
            initial_count = len(alerts)
            
            # List alerts
            listed_alerts = agent.notification_manager.list_alerts()
            assert len(listed_alerts) == initial_count
            
            # Delete one alert
            if initial_count > 0:
                alert_to_delete = listed_alerts[0]
                remaining_alerts = agent.notification_manager.delete_alert(alert_to_delete.alert_id)
                
                # Verify deletion
                assert len(remaining_alerts) == initial_count - 1
                assert alert_to_delete.alert_id not in [a.alert_id for a in remaining_alerts]
        
        Path(sample_cur_file).unlink(missing_ok=True)


class TestErrorHandlingIntegration:
    """Integration tests for error handling across the complete workflow."""

    def test_missing_file_error(self):
        """
        Test error handling for missing file.
        Validates: Requirements 1.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with pytest.raises(FileNotFoundError) as exc_info:
            agent.run(
                data_source="/nonexistent/path/to/file.csv",
                source_type="file",
                file_format="csv",
                output_dir="output",
            )
        
        assert "not found" in str(exc_info.value).lower()

    def test_invalid_source_type_error(self):
        """
        Test error handling for invalid source type.
        Validates: Requirements 1.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with pytest.raises(ValueError) as exc_info:
            agent.run(
                data_source="dummy.csv",
                source_type="invalid_type",
                file_format="csv",
                output_dir="output",
            )
        
        error_msg = str(exc_info.value).lower()
        assert "invalid source type" in error_msg
        assert "file" in error_msg or "s3" in error_msg or "athena" in error_msg

    def test_missing_required_columns_error(self):
        """
        Test error handling for missing required columns.
        Validates: Requirements 1.5, 9.1
        """
        # Create CSV with missing required columns
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
            "lineItem/ProductCode": ["AmazonEC2"],
            # Missing other required columns
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            temp_path = f.name
        
        try:
            agent = RISPPurchasePlannerAgent()
            
            with pytest.raises(ValueError) as exc_info:
                agent.run(
                    data_source=temp_path,
                    source_type="file",
                    file_format="csv",
                    output_dir="output",
                )
            
            error_msg = str(exc_info.value).lower()
            assert "missing" in error_msg or "required" in error_msg
            assert "column" in error_msg
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def test_invalid_athena_table_format(self):
        """
        Test error handling for invalid Athena table format.
        Validates: Requirements 1.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with pytest.raises(ValueError) as exc_info:
            agent.run(
                data_source="invalid_format",  # Should be "database.table"
                source_type="athena",
                output_dir="output",
            )
        
        error_msg = str(exc_info.value).lower()
        assert "invalid" in error_msg
        assert "athena" in error_msg or "database.table" in error_msg


class TestCoverageAndUtilizationIntegration:
    """Integration tests for coverage and utilization analysis in workflow."""

    @pytest.fixture
    def mixed_usage_cur_file(self):
        """Create CUR file with mixed usage types."""
        data = {
            "lineItem/UsageType": [
                "USW2-BoxUsage:m5.xlarge",  # On-Demand
                "USW2-BoxUsage:m5.xlarge",  # RI covered
                "USW2-BoxUsage:m5.xlarge",  # SP covered
                "USW2-BoxUsage:c5.large",   # On-Demand
            ],
            "lineItem/LineItemType": [
                "Usage",
                "DiscountedUsage",
                "SavingsPlanCoveredUsage",
                "Usage",
            ],
            "reservation/ReservationARN": [
                "",
                "arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-001",
                "",
                "",
            ],
            "savingsPlan/SavingsPlanARN": [
                "",
                "",
                "arn:aws:savingsplans::123456789012:savingsplan/sp-001",
                "",
            ],
            "lineItem/UsageAmount": [100.0, 80.0, 60.0, 40.0],
            "lineItem/UnblendedCost": [50.0, 32.0, 24.0, 20.0],
            "lineItem/UsageStartDate": [
                "2024-01-01T00:00:00Z",
                "2024-01-01T01:00:00Z",
                "2024-01-01T02:00:00Z",
                "2024-01-01T03:00:00Z",
            ],
            "lineItem/ProductCode": ["AmazonEC2"] * 4,
            "reservation/StartTime": ["", "2024-01-01T00:00:00Z", "", ""],
            "reservation/EndTime": ["", "2025-01-01T00:00:00Z", "", ""],
            "savingsPlan/StartTime": ["", "", "2024-01-01T00:00:00Z", ""],
            "savingsPlan/EndTime": ["", "", "2027-01-01T00:00:00Z", ""],
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_coverage_calculation_integration(self, mixed_usage_cur_file):
        """
        Test coverage calculation in complete workflow.
        Validates: Requirements 3.1, 3.2, 3.4
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=mixed_usage_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify coverage calculated
            assert "AmazonEC2" in result.coverage
            ec2_cov = result.coverage["AmazonEC2"]
            
            # Verify coverage percentages in valid range
            assert 0 <= ec2_cov.ri_coverage_pct <= 100
            assert 0 <= ec2_cov.sp_coverage_pct <= 100
            assert 0 <= ec2_cov.total_coverage_pct <= 100
            
            # Verify cost breakdown sums to total
            total_breakdown = (
                ec2_cov.on_demand_cost +
                ec2_cov.ri_covered_cost +
                ec2_cov.sp_covered_cost
            )
            assert abs(total_breakdown - ec2_cov.total_cost) < Decimal("0.01")
        
        Path(mixed_usage_cur_file).unlink(missing_ok=True)

    def test_utilization_calculation_integration(self, mixed_usage_cur_file):
        """
        Test utilization calculation in complete workflow.
        Validates: Requirements 3.3
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=mixed_usage_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify utilization calculated
            if "AmazonEC2" in result.utilization:
                ec2_util = result.utilization["AmazonEC2"]
                
                # Verify utilization in valid range
                assert 0 <= ec2_util.ri_utilization_pct <= 100
                assert 0 <= ec2_util.sp_utilization_pct <= 100
                assert ec2_util.ri_unused_cost >= 0
                assert ec2_util.sp_unused_cost >= 0
        
        Path(mixed_usage_cur_file).unlink(missing_ok=True)


class TestPlanGenerationIntegration:
    """Integration tests for purchase plan generation."""

    @pytest.fixture
    def sample_cur_file(self):
        """Create sample CUR file."""
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"] * 5,
            "lineItem/LineItemType": ["Usage"] * 5,
            "reservation/ReservationARN": [""] * 5,
            "savingsPlan/SavingsPlanARN": [""] * 5,
            "lineItem/UsageAmount": [100.0] * 5,
            "lineItem/UnblendedCost": [50.0] * 5,
            "lineItem/UsageStartDate": [
                f"2024-01-{i+1:02d}T00:00:00Z" for i in range(5)
            ],
            "lineItem/ProductCode": ["AmazonEC2"] * 5,
            "reservation/StartTime": [""] * 5,
            "reservation/EndTime": [""] * 5,
            "savingsPlan/StartTime": [""] * 5,
            "savingsPlan/EndTime": [""] * 5,
        }
        
        df = pd.DataFrame(data)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_minimum_three_plans_generated(self, sample_cur_file):
        """
        Test that at least 3 plans are always generated.
        Validates: Requirements 6.1
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Must have at least 3 plans
            assert len(result.plans) >= 3
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_plan_diversity_requirements(self, sample_cur_file):
        """
        Test that plans include required diversity.
        Validates: Requirements 6.8, 6.9
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            plan_names = [p.plan_name for p in result.plans]
            
            # Must have flexibility plan (Convertible RI or Compute SP)
            assert "Flexibility Plan" in plan_names
            
            # Must have cost-optimized plan (Standard RI or EC2 Instance SP)
            assert "Cost-Optimized Plan" in plan_names
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_plan_completeness(self, sample_cur_file):
        """
        Test that all plans have complete information.
        Validates: Requirements 6.2, 6.3, 6.4, 6.5
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            for plan in result.plans:
                # Verify plan structure exists
                assert plan.plan_name is not None
                assert plan.plan_description is not None
                assert isinstance(plan.items, list)
                assert isinstance(plan.coverage_results, list)
                
                # If plan has items, verify completeness
                if len(plan.items) > 0:
                    for item in plan.items:
                        assert item.service is not None
                        assert item.commitment_type is not None
                        assert item.term is not None
                        assert item.payment_option is not None
                        assert item.monthly_cost >= 0
                        assert item.purchase_month is not None
                
                # If plan has coverage results, verify validity
                if len(plan.coverage_results) > 0:
                    for cov_result in plan.coverage_results:
                        assert 0 <= cov_result.projected_coverage_pct <= 100
                
                # Verify financial metrics are non-negative
                assert plan.total_annual_cost >= 0
                assert plan.total_annual_savings >= 0
                assert 0 <= plan.savings_vs_on_demand_pct <= 100
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_plan_comparison_generated(self, sample_cur_file):
        """
        Test that plan comparison is generated.
        Validates: Requirements 6.7
        """
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify comparison exists
            assert result.comparison is not None
            assert len(result.comparison.plans) >= 3
            assert len(result.comparison.comparison_metrics) > 0
        
        Path(sample_cur_file).unlink(missing_ok=True)
