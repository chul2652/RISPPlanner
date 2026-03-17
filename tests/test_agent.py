"""Integration tests for the main agent workflow."""

import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from src.ri_sp_planner.agent import RISPPurchasePlannerAgent
from src.ri_sp_planner.models import DataSourceType


class TestAgentWorkflow:
    """Test the complete agent workflow integration."""

    @pytest.fixture
    def sample_cur_file(self):
        """Create a sample CUR CSV file for testing."""
        # Create sample CUR data
        data = {
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge", "USE1-BoxUsage:c5.large"],
            "lineItem/LineItemType": ["Usage", "DiscountedUsage"],
            "reservation/ReservationARN": ["", "arn:aws:ec2:us-east-1:123456789012:reserved-instances/r-1234"],
            "savingsPlan/SavingsPlanARN": ["", ""],
            "lineItem/UsageAmount": [100.0, 50.0],
            "lineItem/UnblendedCost": [50.0, 20.0],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2"],
            "reservation/StartTime": ["", "2024-01-01T00:00:00Z"],
            "reservation/EndTime": ["", "2025-01-01T00:00:00Z"],
            "savingsPlan/StartTime": ["", ""],
            "savingsPlan/EndTime": ["", ""],
        }
        
        df = pd.DataFrame(data)
        
        # Write to temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            df.to_csv(f.name, index=False)
            return f.name

    def test_agent_initialization(self):
        """Test that agent initializes with all components."""
        agent = RISPPurchasePlannerAgent()
        
        assert agent.ingestion_engine is not None
        assert agent.coverage_analyzer is not None
        assert agent.expiration_tracker is not None
        assert agent.purchase_planner is not None
        assert agent.plan_recommender is not None
        assert agent.report_generator is not None
        assert agent.notification_manager is not None

    def test_complete_workflow_with_file(self, sample_cur_file):
        """Test complete workflow from file input to report generation."""
        agent = RISPPurchasePlannerAgent()
        
        # Create temporary output directory
        with tempfile.TemporaryDirectory() as output_dir:
            # Run the complete workflow
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                strategy="mixed",
                target_coverage=80.0,
                term="1yr",
                payment="no_upfront",
                regions=["us-east-1", "us-west-2"],
                output_dir=output_dir,
                export_format="json",
            )
            
            # Verify result structure
            assert result is not None
            assert result.coverage is not None
            assert result.utilization is not None
            assert result.timeline is not None
            assert result.plans is not None
            assert len(result.plans) >= 3  # At least 3 plans (Requirement 6.1)
            assert result.comparison is not None
            assert result.preferences is not None
            
            # Verify preferences were applied
            assert result.preferences.target_coverage_pct == Decimal("80")
            assert result.preferences.strategy.value == "mixed"
            
            # Verify data source
            assert result.data_source.value == DataSourceType.FILE_UPLOAD.value
            assert result.analysis_date == date.today()
            
            # Verify output files were created
            output_path = Path(output_dir)
            assert (output_path / "analysis_result.json").exists()
        
        # Cleanup
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_workflow_with_default_preferences(self, sample_cur_file):
        """Test workflow with default preferences (80% coverage)."""
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
                export_format="json",
            )
            
            # Verify default target coverage of 80% (Requirement 4.7)
            assert result.preferences.target_coverage_pct == Decimal("80")
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_workflow_with_all_export_formats(self, sample_cur_file):
        """Test workflow with all export formats."""
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
                export_format="all",
            )
            
            # Verify all output files were created
            output_path = Path(output_dir)
            assert (output_path / "analysis_result.json").exists()
            assert (output_path / "purchase_plans.csv").exists()
            # Excel might not be created if openpyxl is not installed
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_error_handling_missing_file(self):
        """Test error handling for missing file."""
        agent = RISPPurchasePlannerAgent()
        
        with pytest.raises(FileNotFoundError) as exc_info:
            agent.run(
                data_source="nonexistent_file.csv",
                source_type="file",
                file_format="csv",
                output_dir="output",
            )
        
        assert "not found" in str(exc_info.value).lower()

    def test_error_handling_invalid_source_type(self, sample_cur_file):
        """Test error handling for invalid source type."""
        agent = RISPPurchasePlannerAgent()
        
        with pytest.raises(ValueError) as exc_info:
            agent.run(
                data_source=sample_cur_file,
                source_type="invalid_type",
                file_format="csv",
                output_dir="output",
            )
        
        assert "invalid source type" in str(exc_info.value).lower()
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_coverage_analysis_in_workflow(self, sample_cur_file):
        """Test that coverage analysis is performed correctly in workflow."""
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify coverage was calculated
            assert len(result.coverage) > 0
            
            # Verify coverage for AmazonEC2 service
            assert "AmazonEC2" in result.coverage
            ec2_coverage = result.coverage["AmazonEC2"]
            
            # Verify coverage percentages are in valid range (0-100)
            assert 0 <= ec2_coverage.ri_coverage_pct <= 100
            assert 0 <= ec2_coverage.sp_coverage_pct <= 100
            assert 0 <= ec2_coverage.total_coverage_pct <= 100
        
        Path(sample_cur_file).unlink(missing_ok=True)

    def test_plan_generation_in_workflow(self, sample_cur_file):
        """Test that at least 3 plans are generated in workflow."""
        agent = RISPPurchasePlannerAgent()
        
        with tempfile.TemporaryDirectory() as output_dir:
            result = agent.run(
                data_source=sample_cur_file,
                source_type="file",
                file_format="csv",
                output_dir=output_dir,
            )
            
            # Verify at least 3 plans were generated (Requirement 6.1)
            assert len(result.plans) >= 3
            
            # Verify plan names
            plan_names = [plan.plan_name for plan in result.plans]
            assert "Flexibility Plan" in plan_names
            assert "Cost-Optimized Plan" in plan_names
            assert "Balanced Plan" in plan_names
        
        Path(sample_cur_file).unlink(missing_ok=True)
