"""Tests for CUR Parser."""

import pytest
import pandas as pd
from datetime import datetime, date
from decimal import Decimal
from hypothesis import given, strategies as st, settings

from ri_sp_planner.parser import CURParser
from ri_sp_planner.models import DataSourceType, NormalizedCURData, ValidationResult


@pytest.fixture
def parser():
    """Create a CURParser instance."""
    return CURParser()


@pytest.fixture
def valid_cur_dataframe():
    """Create a valid CUR DataFrame for testing."""
    return pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge", "USE1-BoxUsage:r6g.large"],
        "lineItem/LineItemType": ["Usage", "DiscountedUsage"],
        "reservation/ReservationARN": [None, "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-12345"],
        "savingsPlan/SavingsPlanARN": [None, None],
        "lineItem/UsageAmount": [10.5, 20.0],
        "lineItem/UnblendedCost": [100.50, 200.00],
        "lineItem/UsageStartDate": ["2025-01-01T00:00:00Z", "2025-01-02T00:00:00Z"],
        "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2"],
        "reservation/StartTime": [None, "2024-01-01T00:00:00Z"],
        "reservation/EndTime": [None, "2025-01-01T00:00:00Z"],
        "savingsPlan/StartTime": [None, None],
        "savingsPlan/EndTime": [None, None],
    })


@pytest.fixture
def empty_cur_dataframe():
    """Create an empty CUR DataFrame with valid columns."""
    return pd.DataFrame({
        "lineItem/UsageType": [],
        "lineItem/LineItemType": [],
        "reservation/ReservationARN": [],
        "savingsPlan/SavingsPlanARN": [],
        "lineItem/UsageAmount": [],
        "lineItem/UnblendedCost": [],
        "lineItem/UsageStartDate": [],
        "lineItem/ProductCode": [],
        "reservation/StartTime": [],
        "reservation/EndTime": [],
        "savingsPlan/StartTime": [],
        "savingsPlan/EndTime": [],
    })


@pytest.mark.unit
def test_validate_columns_all_present(parser, valid_cur_dataframe):
    """Test validation when all required columns are present."""
    result = parser.validate_columns(valid_cur_dataframe)
    
    assert result.is_valid is True
    assert len(result.missing_columns) == 0


@pytest.mark.unit
def test_validate_columns_missing_some(parser):
    """Test validation when some required columns are missing."""
    df = pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
        "lineItem/LineItemType": ["Usage"],
        # Missing other required columns
    })
    
    result = parser.validate_columns(df)
    
    assert result.is_valid is False
    assert len(result.missing_columns) > 0
    assert "lineItem/UsageAmount" in result.missing_columns
    assert "lineItem/UnblendedCost" in result.missing_columns


@pytest.mark.unit
def test_validate_columns_all_missing(parser):
    """Test validation when all required columns are missing."""
    df = pd.DataFrame({"random_column": [1, 2, 3]})
    
    result = parser.validate_columns(df)
    
    assert result.is_valid is False
    assert len(result.missing_columns) == len(CURParser.REQUIRED_COLUMNS)


@pytest.mark.unit
def test_parse_valid_data(parser, valid_cur_dataframe):
    """Test parsing valid CUR data."""
    result = parser.parse(valid_cur_dataframe, DataSourceType.FILE_UPLOAD)
    
    assert isinstance(result, NormalizedCURData)
    assert result.record_count == 2
    assert len(result.records) == 2
    assert result.source_type == DataSourceType.FILE_UPLOAD
    
    # Check first record
    record1 = result.records[0]
    assert record1.product_code == "AmazonEC2"
    assert record1.usage_type == "USW2-BoxUsage:m5.xlarge"
    assert record1.line_item_type == "Usage"
    assert record1.usage_amount == Decimal("10.5")
    assert record1.unblended_cost == Decimal("100.50")
    assert record1.reservation_arn is None
    assert record1.instance_family == "m5"
    assert record1.region == "us-west-2"
    
    # Check second record
    record2 = result.records[1]
    assert record2.line_item_type == "DiscountedUsage"
    assert record2.reservation_arn == "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-12345"
    assert record2.instance_family == "r6g"
    assert record2.region == "us-east-1"


@pytest.mark.unit
def test_parse_empty_data(parser, empty_cur_dataframe):
    """Test parsing empty CUR data."""
    result = parser.parse(empty_cur_dataframe, DataSourceType.FILE_UPLOAD)
    
    assert isinstance(result, NormalizedCURData)
    assert result.record_count == 0
    assert len(result.records) == 0


@pytest.mark.unit
def test_parse_missing_columns_raises_error(parser):
    """Test that parsing with missing columns raises ValueError."""
    df = pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
        "lineItem/LineItemType": ["Usage"],
    })
    
    with pytest.raises(ValueError) as exc_info:
        parser.parse(df)
    
    assert "Missing required columns" in str(exc_info.value)


@pytest.mark.unit
def test_parse_date_range(parser, valid_cur_dataframe):
    """Test that date range is correctly extracted."""
    result = parser.parse(valid_cur_dataframe)
    
    assert result.start_date == date(2025, 1, 1)
    assert result.end_date == date(2025, 1, 2)


@pytest.mark.unit
def test_extract_instance_family(parser):
    """Test instance family extraction from usage type."""
    assert parser._extract_instance_family("USW2-BoxUsage:m5.xlarge") == "m5"
    assert parser._extract_instance_family("USE1-BoxUsage:r6g.large") == "r6g"
    assert parser._extract_instance_family("BoxUsage:c5.2xlarge") == "c5"
    assert parser._extract_instance_family("NoInstanceType") is None
    assert parser._extract_instance_family("") is None


@pytest.mark.unit
def test_extract_region(parser):
    """Test region extraction from usage type."""
    assert parser._extract_region("USW2-BoxUsage:m5.xlarge") == "us-west-2"
    assert parser._extract_region("USE1-BoxUsage:r6g.large") == "us-east-1"
    assert parser._extract_region("EUW1-BoxUsage:m5.large") == "eu-west-1"
    assert parser._extract_region("NoRegion") is None
    assert parser._extract_region("") is None


@pytest.mark.unit
def test_parse_datetime_formats(parser):
    """Test datetime parsing with various formats."""
    # ISO format with Z
    dt1 = parser._parse_datetime("2025-01-01T00:00:00Z")
    assert dt1 == datetime(2025, 1, 1, 0, 0, 0)
    
    # Standard datetime format
    dt2 = parser._parse_datetime("2025-01-01 12:30:45")
    assert dt2 == datetime(2025, 1, 1, 12, 30, 45)
    
    # Date only
    dt3 = parser._parse_datetime("2025-01-01")
    assert dt3 == datetime(2025, 1, 1, 0, 0, 0)
    
    # Datetime object
    dt_obj = datetime(2025, 1, 1, 10, 0, 0)
    dt4 = parser._parse_datetime(dt_obj)
    assert dt4 == dt_obj


@pytest.mark.unit
def test_parse_optional_string(parser):
    """Test optional string parsing."""
    assert parser._parse_optional_string("value") == "value"
    assert parser._parse_optional_string("") is None
    assert parser._parse_optional_string(None) is None
    assert parser._parse_optional_string(pd.NA) is None


@pytest.mark.unit
def test_parse_with_savings_plan_arn(parser):
    """Test parsing data with Savings Plan ARN."""
    df = pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
        "lineItem/LineItemType": ["SavingsPlanCoveredUsage"],
        "reservation/ReservationARN": [None],
        "savingsPlan/SavingsPlanARN": ["arn:aws:savingsplans::123456789012:savingsplan/sp-12345"],
        "lineItem/UsageAmount": [10.5],
        "lineItem/UnblendedCost": [100.50],
        "lineItem/UsageStartDate": ["2025-01-01T00:00:00Z"],
        "lineItem/ProductCode": ["AmazonEC2"],
        "reservation/StartTime": [None],
        "reservation/EndTime": [None],
        "savingsPlan/StartTime": ["2024-01-01T00:00:00Z"],
        "savingsPlan/EndTime": ["2025-01-01T00:00:00Z"],
    })
    
    result = parser.parse(df)
    
    assert result.record_count == 1
    record = result.records[0]
    assert record.savings_plan_arn == "arn:aws:savingsplans::123456789012:savingsplan/sp-12345"
    assert record.reservation_arn is None



# ============================================================================
# Property-Based Tests
# ============================================================================

# Strategy for generating valid CUR records
@st.composite
def cur_record_strategy(draw):
    """Generate a valid CUR record as a dictionary."""
    # Generate usage type with region and instance family
    region_codes = ["USW2", "USE1", "USE2", "EUW1", "EUC1", "APN1", "APS2"]
    instance_families = ["m5", "r6g", "c5", "t3", "i3", "r5", "c6g"]
    instance_sizes = ["xlarge", "large", "2xlarge", "4xlarge", "medium"]
    
    region_code = draw(st.sampled_from(region_codes))
    instance_family = draw(st.sampled_from(instance_families))
    instance_size = draw(st.sampled_from(instance_sizes))
    usage_type = f"{region_code}-BoxUsage:{instance_family}.{instance_size}"
    
    # Generate line item type
    line_item_types = ["Usage", "DiscountedUsage", "SavingsPlanCoveredUsage"]
    line_item_type = draw(st.sampled_from(line_item_types))
    
    # Generate product code
    product_codes = ["AmazonEC2", "AmazonRDS", "AmazonElastiCache", "AmazonRedshift"]
    product_code = draw(st.sampled_from(product_codes))
    
    # Generate usage amount and cost (positive values)
    usage_amount = draw(st.floats(min_value=0.01, max_value=10000.0))
    unblended_cost = draw(st.floats(min_value=0.01, max_value=100000.0))
    
    # Generate usage start date
    year = draw(st.integers(min_value=2024, max_value=2025))
    month = draw(st.integers(min_value=1, max_value=12))
    day = draw(st.integers(min_value=1, max_value=28))  # Safe for all months
    hour = draw(st.integers(min_value=0, max_value=23))
    usage_start_date = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:00:00Z"
    
    # Generate optional ARNs based on line item type
    reservation_arn = None
    savings_plan_arn = None
    
    if line_item_type == "DiscountedUsage":
        # 50% chance of having a reservation ARN
        if draw(st.booleans()):
            reservation_arn = f"arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-{draw(st.integers(min_value=10000, max_value=99999))}"
    elif line_item_type == "SavingsPlanCoveredUsage":
        # 50% chance of having a savings plan ARN
        if draw(st.booleans()):
            savings_plan_arn = f"arn:aws:savingsplans::123456789012:savingsplan/sp-{draw(st.integers(min_value=10000, max_value=99999))}"
    
    # Generate optional timestamps
    start_time = f"{year:04d}-01-01T00:00:00Z" if reservation_arn or savings_plan_arn else None
    end_time = f"{year+1:04d}-01-01T00:00:00Z" if reservation_arn or savings_plan_arn else None
    
    return {
        "lineItem/UsageType": usage_type,
        "lineItem/LineItemType": line_item_type,
        "reservation/ReservationARN": reservation_arn,
        "savingsPlan/SavingsPlanARN": savings_plan_arn,
        "lineItem/UsageAmount": usage_amount,
        "lineItem/UnblendedCost": unblended_cost,
        "lineItem/UsageStartDate": usage_start_date,
        "lineItem/ProductCode": product_code,
        "reservation/StartTime": start_time if reservation_arn else None,
        "reservation/EndTime": end_time if reservation_arn else None,
        "savingsPlan/StartTime": start_time if savings_plan_arn else None,
        "savingsPlan/EndTime": end_time if savings_plan_arn else None,
    }


@st.composite
def cur_dataframe_strategy(draw):
    """Generate a valid CUR DataFrame with 1-100 records."""
    num_records = draw(st.integers(min_value=1, max_value=100))
    records = [draw(cur_record_strategy()) for _ in range(num_records)]
    return pd.DataFrame(records)


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(df=cur_dataframe_strategy())
def test_property_cur_parsing_normalization_preservation(df):
    """
    **Feature: ri-sp-purchase-planner, Property 1: CUR 파싱 정규화 보존**
    
    **Validates: Requirements 1.1**
    
    Property: For any 유효한 CUR CSV 또는 Parquet 데이터에 대해, 파싱 후 생성된 
    NormalizedCURData의 레코드 수는 원본 데이터의 행 수와 동일해야 하며, 각 레코드의 
    필수 필드(product_code, usage_type, line_item_type, usage_amount, unblended_cost, 
    usage_start_date)는 원본 값과 일치해야 한다.
    """
    parser = CURParser()
    
    # Parse the DataFrame
    result = parser.parse(df, DataSourceType.FILE_UPLOAD)
    
    # Property 1: Record count preservation
    assert result.record_count == len(df), \
        f"Record count mismatch: expected {len(df)}, got {result.record_count}"
    assert len(result.records) == len(df), \
        f"Records list length mismatch: expected {len(df)}, got {len(result.records)}"
    
    # Property 2: Required fields match original values
    for i, (_, row) in enumerate(df.iterrows()):
        record = result.records[i]
        
        # Verify product_code
        assert record.product_code == str(row["lineItem/ProductCode"]), \
            f"Record {i}: product_code mismatch"
        
        # Verify usage_type
        assert record.usage_type == str(row["lineItem/UsageType"]), \
            f"Record {i}: usage_type mismatch"
        
        # Verify line_item_type
        assert record.line_item_type == str(row["lineItem/LineItemType"]), \
            f"Record {i}: line_item_type mismatch"
        
        # Verify usage_amount (convert to Decimal for comparison)
        expected_usage_amount = Decimal(str(row["lineItem/UsageAmount"]))
        assert record.usage_amount == expected_usage_amount, \
            f"Record {i}: usage_amount mismatch - expected {expected_usage_amount}, got {record.usage_amount}"
        
        # Verify unblended_cost (convert to Decimal for comparison)
        expected_unblended_cost = Decimal(str(row["lineItem/UnblendedCost"]))
        assert record.unblended_cost == expected_unblended_cost, \
            f"Record {i}: unblended_cost mismatch - expected {expected_unblended_cost}, got {record.unblended_cost}"
        
        # Verify usage_start_date (parse and compare)
        expected_date_str = str(row["lineItem/UsageStartDate"])
        expected_date = parser._parse_datetime(expected_date_str)
        assert record.usage_start_date == expected_date, \
            f"Record {i}: usage_start_date mismatch - expected {expected_date}, got {record.usage_start_date}"
    
    # Additional invariant: NormalizedCURData should have valid date range
    if result.records:
        dates = [r.usage_start_date for r in result.records]
        expected_start = min(dates).date()
        expected_end = max(dates).date()
        assert result.start_date == expected_start, \
            f"start_date mismatch: expected {expected_start}, got {result.start_date}"
        assert result.end_date == expected_end, \
            f"end_date mismatch: expected {expected_end}, got {result.end_date}"


@st.composite
def dataframe_with_missing_columns_strategy(draw):
    """
    Generate a DataFrame with a random subset of required columns.
    
    Returns a tuple of (DataFrame, set of missing columns).
    """
    all_required = set(CURParser.REQUIRED_COLUMNS)
    
    # Decide how many columns to include (0 to all)
    num_to_include = draw(st.integers(min_value=0, max_value=len(all_required)))
    
    # Randomly select which columns to include
    if num_to_include == 0:
        included_columns = set()
    else:
        included_columns = set(draw(st.lists(
            st.sampled_from(list(all_required)),
            min_size=num_to_include,
            max_size=num_to_include,
            unique=True
        )))
    
    missing_columns = all_required - included_columns
    
    # Create DataFrame with only the included columns
    # Add some sample data (1-3 rows)
    num_rows = draw(st.integers(min_value=1, max_value=3))
    
    data = {}
    for col in included_columns:
        # Generate appropriate sample data based on column type
        if "ARN" in col or "Time" in col:
            # Optional string columns
            data[col] = [None] * num_rows
        elif "Amount" in col or "Cost" in col:
            # Numeric columns
            data[col] = [draw(st.floats(min_value=0.01, max_value=100.0)) for _ in range(num_rows)]
        elif "Date" in col:
            # Date columns
            data[col] = ["2025-01-01T00:00:00Z"] * num_rows
        elif "Type" in col or "Code" in col:
            # String columns
            data[col] = [draw(st.text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=('Lu', 'Ll', 'Nd')))) for _ in range(num_rows)]
        else:
            # Default to string
            data[col] = ["test"] * num_rows
    
    df = pd.DataFrame(data)
    
    return df, missing_columns


@pytest.mark.property
@settings(max_examples=100, deadline=None)
@given(data=dataframe_with_missing_columns_strategy())
def test_property_required_column_validation_accuracy(data):
    """
    **Feature: ri-sp-purchase-planner, Property 3: 필수 컬럼 검증 정확성**
    
    **Validates: Requirements 1.5, 9.1**
    
    Property: For any CUR 데이터에 대해, 필수 컬럼 중 일부가 누락된 경우 
    ValidationResult.is_valid는 False이고, ValidationResult.missing_columns는 
    실제 누락된 컬럼의 집합과 정확히 일치해야 한다. 모든 필수 컬럼이 존재하면 
    ValidationResult.is_valid는 True이고 missing_columns는 빈 리스트여야 한다.
    """
    df, expected_missing = data
    parser = CURParser()
    
    # Perform validation
    result = parser.validate_columns(df)
    
    # Convert result.missing_columns to set for comparison
    actual_missing = set(result.missing_columns)
    
    # Property 1: If any columns are missing, is_valid must be False
    if expected_missing:
        assert result.is_valid is False, \
            f"is_valid should be False when columns are missing. Missing: {expected_missing}"
    
    # Property 2: If no columns are missing, is_valid must be True
    if not expected_missing:
        assert result.is_valid is True, \
            f"is_valid should be True when all required columns are present"
    
    # Property 3: missing_columns must exactly match the actual missing columns
    assert actual_missing == expected_missing, \
        f"Missing columns mismatch. Expected: {sorted(expected_missing)}, Got: {sorted(actual_missing)}"
    
    # Property 4: When all columns present, missing_columns should be empty list
    if not expected_missing:
        assert result.missing_columns == [], \
            f"missing_columns should be empty list when all columns present, got: {result.missing_columns}"
    
    # Property 5: missing_columns should be sorted (for consistency)
    assert result.missing_columns == sorted(result.missing_columns), \
        f"missing_columns should be sorted, got: {result.missing_columns}"
    
    # Property 6: is_valid is True if and only if missing_columns is empty
    assert result.is_valid == (len(result.missing_columns) == 0), \
        f"is_valid ({result.is_valid}) should match empty missing_columns ({len(result.missing_columns) == 0})"


# ============================================================================
# Edge Case Unit Tests (Task 2.4)
# ============================================================================

@pytest.mark.unit
def test_edge_case_empty_file_with_headers(parser):
    """
    Test handling of empty file with valid column headers but no data rows.
    
    **Validates: Requirements 1.1, 1.4**
    
    An empty CUR file should parse successfully and return zero records.
    """
    # Create empty DataFrame with all required columns
    empty_df = pd.DataFrame({
        "lineItem/UsageType": [],
        "lineItem/LineItemType": [],
        "reservation/ReservationARN": [],
        "savingsPlan/SavingsPlanARN": [],
        "lineItem/UsageAmount": [],
        "lineItem/UnblendedCost": [],
        "lineItem/UsageStartDate": [],
        "lineItem/ProductCode": [],
        "reservation/StartTime": [],
        "reservation/EndTime": [],
        "savingsPlan/StartTime": [],
        "savingsPlan/EndTime": [],
    })
    
    result = parser.parse(empty_df, DataSourceType.FILE_UPLOAD)
    
    assert isinstance(result, NormalizedCURData)
    assert result.record_count == 0
    assert len(result.records) == 0
    assert result.source_type == DataSourceType.FILE_UPLOAD
    # Date range should default to today when no records
    assert result.start_date == date.today()
    assert result.end_date == date.today()


@pytest.mark.unit
def test_edge_case_completely_empty_dataframe(parser):
    """
    Test handling of completely empty DataFrame with no columns.
    
    **Validates: Requirements 1.1, 1.4**
    
    Should raise ValueError due to missing required columns.
    """
    empty_df = pd.DataFrame()
    
    with pytest.raises(ValueError) as exc_info:
        parser.parse(empty_df)
    
    assert "Missing required columns" in str(exc_info.value)


@pytest.mark.unit
def test_edge_case_invalid_format_missing_critical_columns(parser):
    """
    Test handling of invalid format with missing critical columns.
    
    **Validates: Requirements 1.1, 1.4**
    
    Should raise ValueError with clear message about missing columns.
    """
    # DataFrame with only a few columns, missing most required ones
    invalid_df = pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
        "lineItem/ProductCode": ["AmazonEC2"],
        "some_random_column": ["random_value"],
    })
    
    with pytest.raises(ValueError) as exc_info:
        parser.parse(invalid_df)
    
    error_msg = str(exc_info.value)
    assert "Missing required columns" in error_msg
    # Should mention at least some of the missing columns
    assert "lineItem/UsageAmount" in error_msg or "lineItem/UnblendedCost" in error_msg


@pytest.mark.unit
def test_edge_case_invalid_format_wrong_column_names(parser):
    """
    Test handling of data with completely wrong column names.
    
    **Validates: Requirements 1.1, 1.4**
    
    Should raise ValueError when column names don't match expected format.
    """
    # DataFrame with wrong column names
    wrong_columns_df = pd.DataFrame({
        "usage_type": ["USW2-BoxUsage:m5.xlarge"],
        "line_item_type": ["Usage"],
        "usage_amount": [10.5],
        "cost": [100.50],
        "date": ["2025-01-01"],
        "product": ["AmazonEC2"],
    })
    
    with pytest.raises(ValueError) as exc_info:
        parser.parse(wrong_columns_df)
    
    assert "Missing required columns" in str(exc_info.value)


@pytest.mark.unit
def test_edge_case_known_cur_sample_ec2_reservation(parser):
    """
    Test parsing of known CUR sample data for EC2 Reserved Instance.
    
    **Validates: Requirements 1.1, 1.4**
    
    Validates correct parsing of realistic EC2 RI usage data.
    """
    # Known sample: EC2 Reserved Instance usage
    sample_df = pd.DataFrame({
        "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge"],
        "lineItem/LineItemType": ["DiscountedUsage"],
        "reservation/ReservationARN": ["arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-1a2b3c4d"],
        "savingsPlan/SavingsPlanARN": [None],
        "lineItem/UsageAmount": [24.0],  # 24 hours
        "lineItem/UnblendedCost": [48.50],
        "lineItem/UsageStartDate": ["2025-01-15T00:00:00Z"],
        "lineItem/ProductCode": ["AmazonEC2"],
        "reservation/StartTime": ["2024-01-15T00:00:00Z"],
        "reservation/EndTime": ["2025-01-15T00:00:00Z"],
        "savingsPlan/StartTime": [None],
        "savingsPlan/EndTime": [None],
    })
    
    result = parser.parse(sample_df, DataSourceType.FILE_UPLOAD)
    
    assert result.record_count == 1
    record = result.records[0]
    
    # Verify all fields parsed correctly
    assert record.usage_type == "USW2-BoxUsage:m5.xlarge"
    assert record.line_item_type == "DiscountedUsage"
    assert record.reservation_arn == "arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-1a2b3c4d"
    assert record.savings_plan_arn is None
    assert record.usage_amount == Decimal("24.0")
    assert record.unblended_cost == Decimal("48.50")
    assert record.usage_start_date == datetime(2025, 1, 15, 0, 0, 0)
    assert record.product_code == "AmazonEC2"
    assert record.instance_family == "m5"
    assert record.region == "us-west-2"


@pytest.mark.unit
def test_edge_case_known_cur_sample_savings_plan(parser):
    """
    Test parsing of known CUR sample data for Savings Plan.
    
    **Validates: Requirements 1.1, 1.4**
    
    Validates correct parsing of realistic Savings Plan usage data.
    """
    # Known sample: Savings Plan covered usage
    sample_df = pd.DataFrame({
        "lineItem/UsageType": ["USE1-BoxUsage:c5.2xlarge"],
        "lineItem/LineItemType": ["SavingsPlanCoveredUsage"],
        "reservation/ReservationARN": [None],
        "savingsPlan/SavingsPlanARN": ["arn:aws:savingsplans::123456789012:savingsplan/sp-abcd1234"],
        "lineItem/UsageAmount": [48.0],  # 48 hours
        "lineItem/UnblendedCost": [120.75],
        "lineItem/UsageStartDate": ["2025-01-20T12:30:00Z"],
        "lineItem/ProductCode": ["AmazonEC2"],
        "reservation/StartTime": [None],
        "reservation/EndTime": [None],
        "savingsPlan/StartTime": ["2024-06-01T00:00:00Z"],
        "savingsPlan/EndTime": ["2027-06-01T00:00:00Z"],
    })
    
    result = parser.parse(sample_df, DataSourceType.FILE_UPLOAD)
    
    assert result.record_count == 1
    record = result.records[0]
    
    # Verify all fields parsed correctly
    assert record.usage_type == "USE1-BoxUsage:c5.2xlarge"
    assert record.line_item_type == "SavingsPlanCoveredUsage"
    assert record.reservation_arn is None
    assert record.savings_plan_arn == "arn:aws:savingsplans::123456789012:savingsplan/sp-abcd1234"
    assert record.usage_amount == Decimal("48.0")
    assert record.unblended_cost == Decimal("120.75")
    assert record.usage_start_date == datetime(2025, 1, 20, 12, 30, 0)
    assert record.product_code == "AmazonEC2"
    assert record.instance_family == "c5"
    assert record.region == "us-east-1"


@pytest.mark.unit
def test_edge_case_known_cur_sample_on_demand_usage(parser):
    """
    Test parsing of known CUR sample data for On-Demand usage.
    
    **Validates: Requirements 1.1, 1.4**
    
    Validates correct parsing of realistic On-Demand usage data.
    """
    # Known sample: Regular On-Demand usage
    sample_df = pd.DataFrame({
        "lineItem/UsageType": ["EUW1-BoxUsage:r6g.large"],
        "lineItem/LineItemType": ["Usage"],
        "reservation/ReservationARN": [None],
        "savingsPlan/SavingsPlanARN": [None],
        "lineItem/UsageAmount": [12.5],
        "lineItem/UnblendedCost": [35.25],
        "lineItem/UsageStartDate": ["2025-02-01T08:15:30Z"],
        "lineItem/ProductCode": ["AmazonEC2"],
        "reservation/StartTime": [None],
        "reservation/EndTime": [None],
        "savingsPlan/StartTime": [None],
        "savingsPlan/EndTime": [None],
    })
    
    result = parser.parse(sample_df, DataSourceType.FILE_UPLOAD)
    
    assert result.record_count == 1
    record = result.records[0]
    
    # Verify all fields parsed correctly
    assert record.usage_type == "EUW1-BoxUsage:r6g.large"
    assert record.line_item_type == "Usage"
    assert record.reservation_arn is None
    assert record.savings_plan_arn is None
    assert record.usage_amount == Decimal("12.5")
    assert record.unblended_cost == Decimal("35.25")
    assert record.usage_start_date == datetime(2025, 2, 1, 8, 15, 30)
    assert record.product_code == "AmazonEC2"
    assert record.instance_family == "r6g"
    assert record.region == "eu-west-1"


@pytest.mark.unit
def test_edge_case_known_cur_sample_multi_record(parser):
    """
    Test parsing of known CUR sample with multiple records of different types.
    
    **Validates: Requirements 1.1, 1.4**
    
    Validates correct parsing of mixed usage types in a single dataset.
    """
    # Known sample: Mix of On-Demand, RI, and SP usage
    sample_df = pd.DataFrame({
        "lineItem/UsageType": [
            "USW2-BoxUsage:m5.xlarge",
            "USE1-BoxUsage:c5.2xlarge",
            "EUC1-BoxUsage:r5.large",
        ],
        "lineItem/LineItemType": [
            "Usage",
            "DiscountedUsage",
            "SavingsPlanCoveredUsage",
        ],
        "reservation/ReservationARN": [
            None,
            "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-xyz123",
            None,
        ],
        "savingsPlan/SavingsPlanARN": [
            None,
            None,
            "arn:aws:savingsplans::123456789012:savingsplan/sp-abc789",
        ],
        "lineItem/UsageAmount": [10.0, 24.0, 15.5],
        "lineItem/UnblendedCost": [25.50, 48.00, 32.75],
        "lineItem/UsageStartDate": [
            "2025-01-10T00:00:00Z",
            "2025-01-11T00:00:00Z",
            "2025-01-12T00:00:00Z",
        ],
        "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2", "AmazonEC2"],
        "reservation/StartTime": [None, "2024-01-11T00:00:00Z", None],
        "reservation/EndTime": [None, "2025-01-11T00:00:00Z", None],
        "savingsPlan/StartTime": [None, None, "2024-06-01T00:00:00Z"],
        "savingsPlan/EndTime": [None, None, "2027-06-01T00:00:00Z"],
    })
    
    result = parser.parse(sample_df, DataSourceType.FILE_UPLOAD)
    
    assert result.record_count == 3
    assert len(result.records) == 3
    
    # Verify first record (On-Demand)
    record1 = result.records[0]
    assert record1.line_item_type == "Usage"
    assert record1.reservation_arn is None
    assert record1.savings_plan_arn is None
    assert record1.instance_family == "m5"
    assert record1.region == "us-west-2"
    
    # Verify second record (RI)
    record2 = result.records[1]
    assert record2.line_item_type == "DiscountedUsage"
    assert record2.reservation_arn == "arn:aws:ec2:us-east-1:123456789012:reserved-instances/ri-xyz123"
    assert record2.savings_plan_arn is None
    assert record2.instance_family == "c5"
    assert record2.region == "us-east-1"
    
    # Verify third record (SP)
    record3 = result.records[2]
    assert record3.line_item_type == "SavingsPlanCoveredUsage"
    assert record3.reservation_arn is None
    assert record3.savings_plan_arn == "arn:aws:savingsplans::123456789012:savingsplan/sp-abc789"
    assert record3.instance_family == "r5"
    assert record3.region == "eu-central-1"
    
    # Verify date range
    assert result.start_date == date(2025, 1, 10)
    assert result.end_date == date(2025, 1, 12)
