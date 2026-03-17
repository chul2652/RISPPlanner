"""Tests for Data Ingestion Engine."""

import pytest
import tempfile
from pathlib import Path
from datetime import datetime, date
from decimal import Decimal
import pandas as pd
from unittest.mock import Mock, patch, MagicMock

from ri_sp_planner.ingestion import DataIngestionEngine
from ri_sp_planner.models import DataSourceType, NormalizedCURData


class TestDataIngestionEngine:
    """Test suite for DataIngestionEngine."""
    
    @pytest.fixture
    def engine(self):
        """Create a DataIngestionEngine instance."""
        return DataIngestionEngine()
    
    @pytest.fixture
    def sample_cur_data(self):
        """Create sample CUR data as a DataFrame."""
        return pd.DataFrame({
            "lineItem/UsageType": ["USW2-BoxUsage:m5.xlarge", "USE1-BoxUsage:t3.micro"],
            "lineItem/LineItemType": ["Usage", "Usage"],
            "reservation/ReservationARN": ["", ""],
            "savingsPlan/SavingsPlanARN": ["", ""],
            "lineItem/UsageAmount": [10.5, 24.0],
            "lineItem/UnblendedCost": [15.75, 8.40],
            "lineItem/UsageStartDate": ["2024-01-01T00:00:00Z", "2024-01-01T01:00:00Z"],
            "lineItem/ProductCode": ["AmazonEC2", "AmazonEC2"],
            "reservation/StartTime": ["", ""],
            "reservation/EndTime": ["", ""],
            "savingsPlan/StartTime": ["", ""],
            "savingsPlan/EndTime": ["", ""],
        })
    
    def test_ingest_from_file_csv(self, engine, sample_cur_data):
        """Test ingesting CUR data from CSV file."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            sample_cur_data.to_csv(f.name, index=False)
            temp_path = f.name
        
        try:
            result = engine.ingest_from_file(temp_path, "csv")
            
            assert isinstance(result, NormalizedCURData)
            assert result.source_type == DataSourceType.FILE_UPLOAD
            assert result.record_count == 2
            assert len(result.records) == 2
            assert result.records[0].product_code == "AmazonEC2"
            assert result.records[0].usage_amount == Decimal("10.5")
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    def test_ingest_from_file_parquet(self, engine, sample_cur_data):
        """Test ingesting CUR data from Parquet file."""
        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
            sample_cur_data.to_parquet(f.name, index=False)
            temp_path = f.name
        
        try:
            result = engine.ingest_from_file(temp_path, "parquet")
            
            assert isinstance(result, NormalizedCURData)
            assert result.source_type == DataSourceType.FILE_UPLOAD
            assert result.record_count == 2
            assert len(result.records) == 2
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    def test_ingest_from_file_not_found(self, engine):
        """Test error handling when file does not exist."""
        with pytest.raises(FileNotFoundError) as exc_info:
            engine.ingest_from_file("/nonexistent/path.csv", "csv")
        
        assert "not found" in str(exc_info.value).lower()
        assert "valid file path" in str(exc_info.value).lower()
    
    def test_ingest_from_file_unsupported_format(self, engine, sample_cur_data):
        """Test error handling for unsupported file format."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, "txt")
            
            assert "unsupported file format" in str(exc_info.value).lower()
            assert "csv" in str(exc_info.value).lower()
            assert "parquet" in str(exc_info.value).lower()
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    def test_ingest_from_file_empty(self, engine):
        """Test error handling for empty file."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            # Write only header
            f.write("col1,col2\n")
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, "csv")
            
            assert "empty" in str(exc_info.value).lower()
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    def test_ingest_from_file_invalid_format(self, engine):
        """Test error handling for invalid file content."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write("invalid,csv,content\n")
            f.write("with,wrong,columns\n")
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, "csv")
            
            # Should fail due to missing required columns
            assert "missing required columns" in str(exc_info.value).lower()
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    def test_ingest_from_s3_invalid_uri(self, engine):
        """Test error handling for invalid S3 URI."""
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("invalid-uri")
        
        assert "invalid s3 uri" in str(exc_info.value).lower()
        assert "s3://" in str(exc_info.value)
    
    def test_ingest_from_s3_invalid_format(self, engine):
        """Test error handling for malformed S3 URI."""
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://bucket-only")
        
        assert "invalid s3 uri format" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_s3_no_credentials(self, mock_boto_client, engine):
        """Test error handling when AWS credentials are not configured."""
        from botocore.exceptions import NoCredentialsError
        
        mock_s3 = Mock()
        mock_s3.download_file.side_effect = NoCredentialsError()
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://my-bucket/path/to/file.csv")
        
        assert "credentials not found" in str(exc_info.value).lower()
        assert "aws configure" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_s3_bucket_not_found(self, mock_boto_client, engine):
        """Test error handling when S3 bucket does not exist."""
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "NoSuchBucket"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://nonexistent-bucket/file.csv")
        
        assert "bucket does not exist" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_s3_access_denied(self, mock_boto_client, engine):
        """Test error handling when access to S3 is denied."""
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "AccessDenied"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://my-bucket/file.csv")
        
        assert "access denied" in str(exc_info.value).lower()
        assert "iam policy" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_s3_success(self, mock_boto_client, engine, sample_cur_data):
        """Test successful S3 ingestion."""
        # Create a temporary CSV file
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            sample_cur_data.to_csv(f.name, index=False)
            temp_path = f.name
        
        try:
            # Mock S3 client to copy our temp file
            mock_s3 = Mock()
            def mock_download(bucket, key, filename):
                import shutil
                shutil.copy(temp_path, filename)
            
            mock_s3.download_file = mock_download
            mock_boto_client.return_value = mock_s3
            
            result = engine.ingest_from_s3("s3://my-bucket/path/to/file.csv")
            
            assert isinstance(result, NormalizedCURData)
            assert result.source_type == DataSourceType.S3
            assert result.record_count == 2
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_athena_no_credentials(self, mock_boto_client, engine):
        """Test error handling when AWS credentials are not configured for Athena."""
        from botocore.exceptions import NoCredentialsError
        
        mock_athena = Mock()
        mock_athena.start_query_execution.side_effect = NoCredentialsError()
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("my_database", "my_table")
        
        assert "credentials not found" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_athena_invalid_table(self, mock_boto_client, engine):
        """Test error handling when Athena table does not exist."""
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "InvalidRequestException"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("my_database", "nonexistent_table")
        
        assert "invalid athena query" in str(exc_info.value).lower()
        assert "verify database" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_athena_access_denied(self, mock_boto_client, engine):
        """Test error handling when Athena access is denied."""
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "AccessDeniedException"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("my_database", "my_table")
        
        assert "access denied" in str(exc_info.value).lower()
        assert "iam policy" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_athena_query_failed(self, mock_boto_client, engine):
        """Test error handling when Athena query fails."""
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-123"}
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {
                "Status": {
                    "State": "FAILED",
                    "StateChangeReason": "Table not found"
                }
            }
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("my_database", "my_table")
        
        assert "query failed" in str(exc_info.value).lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_ingest_from_athena_no_data(self, mock_boto_client, engine):
        """Test error handling when Athena query returns no data."""
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-123"}
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {"Status": {"State": "SUCCEEDED"}}
        }
        mock_athena.get_query_results.return_value = {
            "ResultSet": {"Rows": [{"Data": []}]}  # Only header, no data
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("my_database", "my_table")
        
        assert "no data" in str(exc_info.value).lower()
    
    def test_fetch_supplementary_data_api_failure(self, engine, sample_cur_data):
        """Test that supplementary data fetch handles API failures gracefully."""
        # Create a minimal NormalizedCURData
        cur_data = NormalizedCURData(
            records=[],
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
            source_type=DataSourceType.FILE_UPLOAD,
            record_count=0,
        )
        
        # Mock boto3 to raise an error
        with patch("ri_sp_planner.ingestion.boto3.client") as mock_boto:
            from botocore.exceptions import NoCredentialsError
            mock_boto.side_effect = NoCredentialsError()
            
            result = engine.fetch_supplementary_data(cur_data)
            
            # Should return SupplementaryData with api_available=False
            assert result.api_available is False
            assert len(result.limitations) > 0
            assert "cost explorer" in result.limitations[0].lower() or "pricing" in result.limitations[0].lower()

    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_fetch_supplementary_data_success(self, mock_boto_client, engine):
        """Test successful supplementary data fetch."""
        # Create sample CUR data with commitments
        from ri_sp_planner.models import NormalizedCURRecord
        
        records = [
            NormalizedCURRecord(
                usage_start_date=datetime(2024, 1, 1),
                product_code="AmazonEC2",
                usage_type="USW2-BoxUsage:m5.xlarge",
                line_item_type="DiscountedUsage",
                usage_amount=Decimal("10"),
                unblended_cost=Decimal("50"),
                reservation_arn="arn:aws:ec2:us-west-2:123456789012:reserved-instances/ri-123",
                savings_plan_arn=None,
                instance_family="m5",
                region="us-west-2",
            )
        ]
        
        cur_data = NormalizedCURData(
            records=records,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
            source_type=DataSourceType.FILE_UPLOAD,
            record_count=1,
        )
        
        # Mock Cost Explorer and Pricing clients
        mock_ce = Mock()
        mock_ce.get_reservation_coverage.return_value = {
            "CoveragesByTime": []
        }
        mock_ce.get_savings_plans_coverage.return_value = {
            "SavingsPlansCoverages": []
        }
        
        mock_pricing = Mock()
        mock_pricing.get_products.return_value = {
            "PriceList": []
        }
        
        def mock_client(service_name, **kwargs):
            if service_name == "ce":
                return mock_ce
            elif service_name == "pricing":
                return mock_pricing
            return Mock()
        
        mock_boto_client.side_effect = mock_client
        
        result = engine.fetch_supplementary_data(cur_data)
        
        assert result.api_available is True
        assert len(result.limitations) == 0
        assert len(result.existing_commitments) >= 0  # May have commitments from CUR
        assert isinstance(result.pricing_data, dict)
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_fetch_supplementary_data_partial_failure(self, mock_boto_client, engine):
        """Test supplementary data fetch with partial API failures."""
        from botocore.exceptions import ClientError
        
        cur_data = NormalizedCURData(
            records=[],
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
            source_type=DataSourceType.FILE_UPLOAD,
            record_count=0,
        )
        
        # Mock Cost Explorer to fail
        mock_ce = Mock()
        error_response = {"Error": {"Code": "AccessDeniedException"}}
        mock_ce.get_reservation_coverage.side_effect = ClientError(
            error_response, "get_reservation_coverage"
        )
        
        def mock_client(service_name, **kwargs):
            if service_name == "ce":
                return mock_ce
            return Mock()
        
        mock_boto_client.side_effect = mock_client
        
        result = engine.fetch_supplementary_data(cur_data)
        
        # Should handle failure gracefully
        assert result.api_available is False
        assert len(result.limitations) > 0
        assert "cost explorer" in result.limitations[0].lower()
    
    def test_map_service_to_pricing_name(self, engine):
        """Test service code to pricing name mapping."""
        assert engine._map_service_to_pricing_name("AmazonEC2") == "AmazonEC2"
        assert engine._map_service_to_pricing_name("AmazonRDS") == "AmazonRDS"
        assert engine._map_service_to_pricing_name("AmazonElastiCache") == "AmazonElastiCache"
        assert engine._map_service_to_pricing_name("UnknownService") == "UnknownService"


class TestDataIngestionEngineErrorHandling:
    """
    Unit tests for Data Ingestion Engine error handling.
    Tests Requirements 1.4, 2.3: Error handling and validation.
    """
    
    @pytest.fixture
    def engine(self):
        """Create a DataIngestionEngine instance."""
        return DataIngestionEngine()
    
    # S3 Access Failure Scenarios
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_no_credentials_error(self, mock_boto_client, engine):
        """
        Test S3 access when AWS credentials are not configured.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import NoCredentialsError
        
        mock_s3 = Mock()
        mock_s3.download_file.side_effect = NoCredentialsError()
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://test-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "credentials not found" in error_msg.lower()
        assert "aws configure" in error_msg.lower()
        assert "AWS_ACCESS_KEY_ID" in error_msg or "AWS_SECRET_ACCESS_KEY" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_bucket_does_not_exist(self, mock_boto_client, engine):
        """
        Test S3 access when bucket does not exist.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "NoSuchBucket"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://nonexistent-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "bucket does not exist" in error_msg.lower()
        assert "nonexistent-bucket" in error_msg
        assert "verify" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_object_not_found(self, mock_boto_client, engine):
        """
        Test S3 access when object/key does not exist.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "NoSuchKey"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://my-bucket/missing-file.csv")
        
        error_msg = str(exc_info.value)
        assert "object not found" in error_msg.lower() or "not found" in error_msg.lower()
        assert "missing-file.csv" in error_msg
        assert "verify" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_access_denied_insufficient_permissions(self, mock_boto_client, engine):
        """
        Test S3 access when IAM permissions are insufficient.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "AccessDenied"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://restricted-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "access denied" in error_msg.lower()
        assert "iam policy" in error_msg.lower()
        assert "s3:GetObject" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_access_denied_403_error(self, mock_boto_client, engine):
        """
        Test S3 access with 403 Forbidden error.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "403"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://forbidden-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "access denied" in error_msg.lower()
        assert "iam policy" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_s3_network_error(self, mock_boto_client, engine):
        """
        Test S3 access with network/connection errors.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "RequestTimeout"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://my-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "failed to access s3" in error_msg.lower()
        assert "RequestTimeout" in error_msg
    
    # Athena Query Failure Scenarios
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_no_credentials_error(self, mock_boto_client, engine):
        """
        Test Athena query when AWS credentials are not configured.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import NoCredentialsError
        
        mock_athena = Mock()
        mock_athena.start_query_execution.side_effect = NoCredentialsError()
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "credentials not found" in error_msg.lower()
        assert "aws configure" in error_msg.lower()
        assert "AWS_ACCESS_KEY_ID" in error_msg or "AWS_SECRET_ACCESS_KEY" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_database_not_found(self, mock_boto_client, engine):
        """
        Test Athena query when database does not exist.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "InvalidRequestException"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("nonexistent_db", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "invalid athena query" in error_msg.lower()
        assert "verify database" in error_msg.lower()
        assert "nonexistent_db" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_table_not_found(self, mock_boto_client, engine):
        """
        Test Athena query when table does not exist.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "InvalidRequestException"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "nonexistent_table")
        
        error_msg = str(exc_info.value)
        assert "invalid athena query" in error_msg.lower()
        assert "verify" in error_msg.lower()
        assert "nonexistent_table" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_access_denied(self, mock_boto_client, engine):
        """
        Test Athena query when IAM permissions are insufficient.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "AccessDeniedException"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "access denied" in error_msg.lower()
        assert "iam policy" in error_msg.lower()
        assert "athena:StartQueryExecution" in error_msg
        assert "athena:GetQueryExecution" in error_msg
        assert "athena:GetQueryResults" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_query_execution_failed(self, mock_boto_client, engine):
        """
        Test Athena query when execution fails.
        Validates: Requirements 1.4, 2.3
        """
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-123"}
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {
                "Status": {
                    "State": "FAILED",
                    "StateChangeReason": "SYNTAX_ERROR: line 1:8: Table 'cur_database.cur_table' does not exist"
                }
            }
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "query failed" in error_msg.lower()
        assert "SYNTAX_ERROR" in error_msg or "does not exist" in error_msg
        assert "cudos" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_query_cancelled(self, mock_boto_client, engine):
        """
        Test Athena query when execution is cancelled.
        Validates: Requirements 1.4, 2.3
        """
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-456"}
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {
                "Status": {
                    "State": "CANCELLED",
                    "StateChangeReason": "Query cancelled by user"
                }
            }
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "query cancelled" in error_msg.lower()
        assert "cancelled by user" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_query_timeout(self, mock_boto_client, engine):
        """
        Test Athena query timeout scenario.
        Validates: Requirements 1.4, 2.3
        """
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-789"}
        # Always return RUNNING state to trigger timeout
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {
                "Status": {"State": "RUNNING"}
            }
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "timed out" in error_msg.lower()
        assert "60 seconds" in error_msg or "query filter" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_athena_query_returns_no_data(self, mock_boto_client, engine):
        """
        Test Athena query when no data is returned.
        Validates: Requirements 1.4, 2.3
        """
        mock_athena = Mock()
        mock_athena.start_query_execution.return_value = {"QueryExecutionId": "query-empty"}
        mock_athena.get_query_execution.return_value = {
            "QueryExecution": {"Status": {"State": "SUCCEEDED"}}
        }
        # Return only header row, no data
        mock_athena.get_query_results.return_value = {
            "ResultSet": {
                "Rows": [
                    {"Data": [{"VarCharValue": "col1"}, {"VarCharValue": "col2"}]}
                ]
            }
        }
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "no data" in error_msg.lower()
        assert "verify" in error_msg.lower() or "adjust filters" in error_msg.lower()
    
    # AWS Credentials Not Configured Scenarios
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_credentials_missing_for_s3_client_creation(self, mock_boto_client, engine):
        """
        Test S3 client creation when credentials are missing.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import NoCredentialsError
        
        # Simulate credentials error during client creation
        mock_boto_client.side_effect = NoCredentialsError()
        
        # The code catches NoCredentialsError and converts to ValueError
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://test-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "credentials not found" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_credentials_missing_for_athena_client_creation(self, mock_boto_client, engine):
        """
        Test Athena client creation when credentials are missing.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import NoCredentialsError
        
        # Simulate credentials error during client creation
        mock_boto_client.side_effect = NoCredentialsError()
        
        # The code catches NoCredentialsError and converts to ValueError
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "credentials not found" in error_msg.lower()
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_credentials_expired_during_s3_operation(self, mock_boto_client, engine):
        """
        Test S3 operation when credentials expire during execution.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "ExpiredToken"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://test-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "failed to access s3" in error_msg.lower()
        assert "ExpiredToken" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_credentials_expired_during_athena_operation(self, mock_boto_client, engine):
        """
        Test Athena operation when credentials expire during execution.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "ExpiredToken"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "failed to query athena" in error_msg.lower()
        assert "ExpiredToken" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_invalid_credentials_for_s3(self, mock_boto_client, engine):
        """
        Test S3 access with invalid credentials.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_s3 = Mock()
        error_response = {"Error": {"Code": "InvalidAccessKeyId"}}
        mock_s3.download_file.side_effect = ClientError(error_response, "download_file")
        mock_boto_client.return_value = mock_s3
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3("s3://test-bucket/data.csv")
        
        error_msg = str(exc_info.value)
        assert "failed to access s3" in error_msg.lower()
        assert "InvalidAccessKeyId" in error_msg
    
    @patch("ri_sp_planner.ingestion.boto3.client")
    def test_invalid_credentials_for_athena(self, mock_boto_client, engine):
        """
        Test Athena query with invalid credentials.
        Validates: Requirements 1.4, 2.3
        """
        from botocore.exceptions import ClientError
        
        mock_athena = Mock()
        error_response = {"Error": {"Code": "InvalidAccessKeyId"}}
        mock_athena.start_query_execution.side_effect = ClientError(
            error_response, "start_query_execution"
        )
        mock_boto_client.return_value = mock_athena
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_athena("cur_database", "cur_table")
        
        error_msg = str(exc_info.value)
        assert "failed to query athena" in error_msg.lower()
        assert "InvalidAccessKeyId" in error_msg


# Property-Based Tests
from hypothesis import given, strategies as st, settings, HealthCheck
import string


class TestDataIngestionEngineProperties:
    """Property-based tests for DataIngestionEngine."""
    
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        invalid_path=st.one_of(
            # Non-existent file paths
            st.text(
                alphabet=string.ascii_letters + string.digits + "/_-.",
                min_size=5,
                max_size=50
            ).filter(lambda x: not Path(x).exists()),
            # Invalid S3 URIs
            st.text(min_size=1, max_size=100).filter(lambda x: not x.startswith("s3://")),
            # Malformed S3 URIs
            st.just("s3://"),
            st.just("s3://bucket-only"),
        )
    )
    def test_property_invalid_input_raises_error(self, invalid_path):
        """
        **Feature: ri-sp-purchase-planner, Property 2: 잘못된 입력에 대한 오류 반환**
        **Validates: Requirements 1.4**
        
        For any 접근 불가능하거나 형식이 올바르지 않은 데이터 소스에 대해,
        Data_Ingestion_Engine은 예외를 발생시키며,
        해당 예외 메시지에는 구체적인 오류 원인이 포함되어야 한다.
        """
        engine = DataIngestionEngine()
        
        # Test file ingestion with invalid path
        if not invalid_path.startswith("s3://"):
            with pytest.raises((FileNotFoundError, ValueError)) as exc_info:
                engine.ingest_from_file(invalid_path, "csv")
            
            # Verify error message contains specific information
            error_msg = str(exc_info.value).lower()
            assert any(
                keyword in error_msg
                for keyword in ["not found", "invalid", "failed", "error"]
            ), f"Error message should contain specific error cause: {exc_info.value}"
        
        # Test S3 ingestion with invalid URI
        else:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_s3(invalid_path)
            
            # Verify error message contains specific information about S3 URI
            error_msg = str(exc_info.value).lower()
            assert any(
                keyword in error_msg
                for keyword in ["invalid", "s3", "uri", "format", "bucket"]
            ), f"Error message should contain specific S3 error cause: {exc_info.value}"
    
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        unsupported_format=st.sampled_from(["txt", "json", "xml", "pdf", "xlsx", "doc"])
    )
    def test_property_unsupported_format_raises_error(self, unsupported_format):
        """
        **Feature: ri-sp-purchase-planner, Property 2: 잘못된 입력에 대한 오류 반환**
        **Validates: Requirements 1.4**
        
        For any 형식이 올바르지 않은 파일 형식에 대해,
        Data_Ingestion_Engine은 예외를 발생시키며,
        지원되는 형식을 안내해야 한다.
        """
        engine = DataIngestionEngine()
        
        # Create a temporary file with unsupported format
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=f".{unsupported_format}", delete=False
        ) as f:
            f.write("dummy content\n")
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, unsupported_format)
            
            # Verify error message contains format information
            error_msg = str(exc_info.value).lower()
            assert "unsupported" in error_msg or "format" in error_msg
            assert "csv" in error_msg or "parquet" in error_msg
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        invalid_s3_uri=st.one_of(
            # Missing s3:// prefix
            st.text(
                alphabet=string.ascii_lowercase + string.digits + "-/.",
                min_size=10,
                max_size=50
            ).filter(lambda x: not x.startswith("s3://")),
            # Malformed URIs
            st.just("s3://"),
            st.just("s3://bucket-without-key"),
            st.just("http://bucket/key"),
            st.just("ftp://bucket/key"),
        )
    )
    def test_property_invalid_s3_uri_raises_error(self, invalid_s3_uri):
        """
        **Feature: ri-sp-purchase-planner, Property 2: 잘못된 입력에 대한 오류 반환**
        **Validates: Requirements 1.4**
        
        For any 잘못된 S3 URI에 대해,
        Data_Ingestion_Engine은 예외를 발생시키며,
        올바른 S3 URI 형식을 안내해야 한다.
        """
        engine = DataIngestionEngine()
        
        with pytest.raises(ValueError) as exc_info:
            engine.ingest_from_s3(invalid_s3_uri)
        
        # Verify error message contains S3 URI format guidance
        error_msg = str(exc_info.value).lower()
        assert "invalid" in error_msg or "s3" in error_msg
        assert "s3://" in str(exc_info.value)  # Should show correct format
    
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        empty_content=st.just("")
    )
    def test_property_empty_file_raises_error(self, empty_content):
        """
        **Feature: ri-sp-purchase-planner, Property 2: 잘못된 입력에 대한 오류 반환**
        **Validates: Requirements 1.4**
        
        For any 빈 파일에 대해,
        Data_Ingestion_Engine은 예외를 발생시키며,
        파일이 비어있음을 명확히 안내해야 한다.
        """
        engine = DataIngestionEngine()
        
        # Create empty CSV file
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(empty_content)
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, "csv")
            
            # Verify error message mentions empty file or no columns
            error_msg = str(exc_info.value).lower()
            assert "empty" in error_msg or "no columns" in error_msg
        finally:
            Path(temp_path).unlink(missing_ok=True)
    
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        missing_columns=st.lists(
            st.sampled_from([
                "lineItem/UsageType",
                "lineItem/LineItemType",
                "reservation/ReservationARN",
                "savingsPlan/SavingsPlanARN",
                "lineItem/UsageAmount",
                "lineItem/UnblendedCost",
                "lineItem/UsageStartDate",
            ]),
            min_size=1,
            max_size=5,
            unique=True
        )
    )
    def test_property_missing_columns_raises_error(self, missing_columns):
        """
        **Feature: ri-sp-purchase-planner, Property 2: 잘못된 입력에 대한 오류 반환**
        **Validates: Requirements 1.4**
        
        For any 필수 컬럼이 누락된 CUR 데이터에 대해,
        Data_Ingestion_Engine은 예외를 발생시키며,
        누락된 컬럼 정보를 포함해야 한다.
        """
        engine = DataIngestionEngine()
        
        # Create CSV with some columns missing
        all_columns = [
            "lineItem/UsageType",
            "lineItem/LineItemType",
            "reservation/ReservationARN",
            "savingsPlan/SavingsPlanARN",
            "lineItem/UsageAmount",
            "lineItem/UnblendedCost",
            "lineItem/UsageStartDate",
            "lineItem/ProductCode",
            "reservation/StartTime",
            "reservation/EndTime",
            "savingsPlan/StartTime",
            "savingsPlan/EndTime",
        ]
        
        # Remove the specified columns
        available_columns = [col for col in all_columns if col not in missing_columns]
        
        # Create a CSV with only available columns
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(",".join(available_columns) + "\n")
            f.write(",".join(["value"] * len(available_columns)) + "\n")
            temp_path = f.name
        
        try:
            with pytest.raises(ValueError) as exc_info:
                engine.ingest_from_file(temp_path, "csv")
            
            # Verify error message mentions missing columns
            error_msg = str(exc_info.value).lower()
            assert "missing" in error_msg or "required" in error_msg or "column" in error_msg
        finally:
            Path(temp_path).unlink(missing_ok=True)
