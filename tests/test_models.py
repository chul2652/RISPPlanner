"""Tests for data models."""

import pytest
from datetime import date, datetime
from decimal import Decimal

from ri_sp_planner.models import (
    DataSourceType,
    PurchaseStrategy,
    CommitmentTerm,
    PaymentOption,
    CommitmentType,
    NormalizedCURRecord,
    NormalizedCURData,
    ValidationResult,
)


@pytest.mark.unit
def test_normalized_cur_record_creation():
    """Test creating a NormalizedCURRecord instance."""
    record = NormalizedCURRecord(
        usage_start_date=datetime(2025, 1, 1, 0, 0, 0),
        product_code="AmazonEC2",
        usage_type="USW2-BoxUsage:m5.xlarge",
        line_item_type="Usage",
        usage_amount=Decimal("10.5"),
        unblended_cost=Decimal("100.50"),
        reservation_arn=None,
        savings_plan_arn=None,
        instance_family="m5",
        region="us-west-2",
    )
    
    assert record.product_code == "AmazonEC2"
    assert record.usage_amount == Decimal("10.5")
    assert record.instance_family == "m5"


@pytest.mark.unit
def test_normalized_cur_data_creation():
    """Test creating a NormalizedCURData instance."""
    record = NormalizedCURRecord(
        usage_start_date=datetime(2025, 1, 1, 0, 0, 0),
        product_code="AmazonEC2",
        usage_type="USW2-BoxUsage:m5.xlarge",
        line_item_type="Usage",
        usage_amount=Decimal("10.5"),
        unblended_cost=Decimal("100.50"),
        reservation_arn=None,
        savings_plan_arn=None,
        instance_family="m5",
        region="us-west-2",
    )
    
    cur_data = NormalizedCURData(
        records=[record],
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        source_type=DataSourceType.FILE_UPLOAD,
        record_count=1,
    )
    
    assert len(cur_data.records) == 1
    assert cur_data.record_count == 1
    assert cur_data.source_type == DataSourceType.FILE_UPLOAD


@pytest.mark.unit
def test_validation_result_valid():
    """Test ValidationResult for valid data."""
    result = ValidationResult(
        is_valid=True,
        missing_columns=[],
        warnings=[],
    )
    
    assert result.is_valid is True
    assert len(result.missing_columns) == 0


@pytest.mark.unit
def test_validation_result_invalid():
    """Test ValidationResult for invalid data."""
    result = ValidationResult(
        is_valid=False,
        missing_columns=["lineItem/UsageType", "lineItem/UnblendedCost"],
        warnings=["Data period is less than 30 days"],
    )
    
    assert result.is_valid is False
    assert len(result.missing_columns) == 2
    assert "lineItem/UsageType" in result.missing_columns


@pytest.mark.unit
def test_enums():
    """Test enum values."""
    assert DataSourceType.FILE_UPLOAD.value == "file_upload"
    assert PurchaseStrategy.MIXED.value == "mixed"
    assert CommitmentTerm.ONE_YEAR.value == "1yr"
    assert PaymentOption.ALL_UPFRONT.value == "all_upfront"
    assert CommitmentType.CONVERTIBLE_RI.value == "convertible_ri"
