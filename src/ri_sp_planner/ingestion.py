"""Data Ingestion Engine for CUR data collection."""

import logging
from pathlib import Path
from typing import Optional
from datetime import date, datetime
from decimal import Decimal

import pandas as pd
import boto3
from botocore.exceptions import ClientError, NoCredentialsError

from ri_sp_planner.models import (
    NormalizedCURData,
    SupplementaryData,
    ExistingCommitment,
    ServicePricing,
    DataSourceType,
    CommitmentType,
    CommitmentTerm,
    PaymentOption,
)
from ri_sp_planner.parser import CURParser


logger = logging.getLogger(__name__)


class DataIngestionEngine:
    """Engine for ingesting CUR data from various sources."""
    
    def __init__(self):
        """Initialize the data ingestion engine."""
        self.parser = CURParser()
    
    def ingest_from_file(self, file_path: str, file_format: str = "csv") -> NormalizedCURData:
        """
        Load CUR data from a CSV or Parquet file.
        
        Args:
            file_path: Path to the CUR file
            file_format: Format of the file ("csv" or "parquet")
            
        Returns:
            NormalizedCURData with parsed records
            
        Raises:
            FileNotFoundError: If file does not exist
            ValueError: If file format is not supported or data is invalid
        """
        path = Path(file_path)
        
        if not path.exists():
            raise FileNotFoundError(
                f"CUR file not found: {file_path}. "
                f"Please provide a valid file path."
            )
        
        try:
            if file_format.lower() == "csv":
                df = pd.read_csv(file_path)
            elif file_format.lower() in ("csv.gz", "gz"):
                df = pd.read_csv(file_path, compression="gzip")
            elif file_format.lower() == "parquet":
                df = pd.read_parquet(file_path)
            else:
                raise ValueError(
                    f"Unsupported file format: {file_format}. "
                    f"Supported formats are: csv, csv.gz, parquet"
                )
        except Exception as e:
            raise ValueError(
                f"Failed to read CUR file: {str(e)}. "
                f"Please ensure the file is in valid {file_format.upper()} format."
            )
        
        if df.empty:
            raise ValueError(
                "CUR file is empty. Please provide a file with valid CUR data."
            )
        
        return self.parser.parse(df, source_type=DataSourceType.FILE_UPLOAD)
    
    def ingest_from_s3(self, s3_uri: str) -> NormalizedCURData:
        """
        Load CUR data from an Amazon S3 path.
        
        Args:
            s3_uri: S3 URI (e.g., "s3://bucket-name/path/to/cur.csv")
            
        Returns:
            NormalizedCURData with parsed records
            
        Raises:
            ValueError: If S3 URI is invalid or access fails
        """
        # Parse S3 URI
        if not s3_uri.startswith("s3://"):
            raise ValueError(
                f"Invalid S3 URI: {s3_uri}. "
                f"S3 URI must start with 's3://'. "
                f"Example: s3://my-bucket/path/to/cur.csv"
            )
        
        parts = s3_uri[5:].split("/", 1)
        if len(parts) != 2:
            raise ValueError(
                f"Invalid S3 URI format: {s3_uri}. "
                f"Expected format: s3://bucket-name/path/to/file"
            )
        
        bucket_name = parts[0]
        key = parts[1]
        
        # Determine file format from extension
        file_format = "csv"
        if key.endswith(".parquet"):
            file_format = "parquet"
        elif key.endswith(".csv"):
            file_format = "csv"
        
        try:
            s3_client = boto3.client("s3")
            
            # Download file to temporary location
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=f".{file_format}", delete=False) as tmp_file:
                tmp_path = tmp_file.name
                s3_client.download_file(bucket_name, key, tmp_path)
            
            # Parse the downloaded file
            try:
                cur_data = self.ingest_from_file(tmp_path, file_format)
                # Update source type to S3
                cur_data.source_type = DataSourceType.S3
                return cur_data
            finally:
                # Clean up temporary file
                Path(tmp_path).unlink(missing_ok=True)
                
        except NoCredentialsError:
            raise ValueError(
                "AWS credentials not found. "
                "Please configure AWS credentials using 'aws configure' or set "
                "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY environment variables."
            )
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            if error_code == "NoSuchBucket":
                raise ValueError(
                    f"S3 bucket does not exist: {bucket_name}. "
                    f"Please verify the bucket name."
                )
            elif error_code == "NoSuchKey":
                raise ValueError(
                    f"S3 object not found: {key} in bucket {bucket_name}. "
                    f"Please verify the object path."
                )
            elif error_code in ["AccessDenied", "403"]:
                raise ValueError(
                    f"Access denied to S3 object: s3://{bucket_name}/{key}. "
                    f"Please ensure your IAM policy includes s3:GetObject permission for this resource."
                )
            else:
                raise ValueError(
                    f"Failed to access S3: {str(e)}. "
                    f"Error code: {error_code}"
                )
    
    def ingest_from_athena(
        self,
        database: str,
        table: str,
        workgroup: str = "primary",
        query_filter: Optional[str] = None,
    ) -> NormalizedCURData:
        """
        Load CUR data from a CUDOS Athena table.
        
        Args:
            database: Athena database name
            table: Athena table name
            workgroup: Athena workgroup (default: "primary")
            query_filter: Optional WHERE clause filter (e.g., "year='2024' AND month='01'")
            
        Returns:
            NormalizedCURData with parsed records
            
        Raises:
            ValueError: If Athena query fails or credentials are missing
        """
        try:
            athena_client = boto3.client("athena")
            
            # Build query
            query = f"SELECT * FROM {database}.{table}"
            if query_filter:
                query += f" WHERE {query_filter}"
            query += " LIMIT 100000"  # Safety limit
            
            # Execute query
            try:
                response = athena_client.start_query_execution(
                    QueryString=query,
                    QueryExecutionContext={"Database": database},
                    WorkGroup=workgroup,
                )
                query_execution_id = response["QueryExecutionId"]
            except ClientError as e:
                error_code = e.response.get("Error", {}).get("Code", "Unknown")
                if error_code == "InvalidRequestException":
                    raise ValueError(
                        f"Invalid Athena query request. "
                        f"Please verify database '{database}' and table '{table}' exist. "
                        f"Error: {str(e)}"
                    )
                raise
            
            # Wait for query to complete
            import time
            max_wait = 60  # seconds
            elapsed = 0
            while elapsed < max_wait:
                status_response = athena_client.get_query_execution(
                    QueryExecutionId=query_execution_id
                )
                status = status_response["QueryExecution"]["Status"]["State"]
                
                if status == "SUCCEEDED":
                    break
                elif status in ["FAILED", "CANCELLED"]:
                    reason = status_response["QueryExecution"]["Status"].get(
                        "StateChangeReason", "Unknown"
                    )
                    raise ValueError(
                        f"Athena query {status.lower()}: {reason}. "
                        f"Please verify your CUDOS setup and table permissions."
                    )
                
                time.sleep(2)
                elapsed += 2
            
            if elapsed >= max_wait:
                raise ValueError(
                    f"Athena query timed out after {max_wait} seconds. "
                    f"Please try with a more specific query filter."
                )
            
            # Get query results
            result_response = athena_client.get_query_results(
                QueryExecutionId=query_execution_id
            )
            
            # Convert results to DataFrame
            rows = result_response["ResultSet"]["Rows"]
            if len(rows) < 2:  # Header + at least one data row
                raise ValueError(
                    "Athena query returned no data. "
                    "Please verify the table contains CUR data and adjust filters if needed."
                )
            
            # Extract column names from first row
            columns = [col["VarCharValue"] for col in rows[0]["Data"]]
            
            # Extract data rows
            data = []
            for row in rows[1:]:
                data.append([col.get("VarCharValue", "") for col in row["Data"]])
            
            df = pd.DataFrame(data, columns=columns)
            
            # Parse the DataFrame
            return self.parser.parse(df, source_type=DataSourceType.ATHENA)
            
        except NoCredentialsError:
            raise ValueError(
                "AWS credentials not found. "
                "Please configure AWS credentials using 'aws configure' or set "
                "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY environment variables."
            )
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            if error_code == "AccessDeniedException":
                raise ValueError(
                    f"Access denied to Athena. "
                    f"Please ensure your IAM policy includes athena:StartQueryExecution, "
                    f"athena:GetQueryExecution, and athena:GetQueryResults permissions."
                )
            else:
                raise ValueError(
                    f"Failed to query Athena: {str(e)}. "
                    f"Error code: {error_code}"
                )
    
    def fetch_supplementary_data(
        self,
        cur_data: NormalizedCURData,
    ) -> SupplementaryData:
        """
        Fetch supplementary data from AWS Cost Explorer and Pricing APIs.
        
        Args:
            cur_data: Normalized CUR data to supplement
            
        Returns:
            SupplementaryData with API information or fallback data
        """
        limitations = []
        existing_commitments = []
        pricing_data = {}
        api_available = True
        
        # Try to fetch existing commitments from Cost Explorer
        try:
            existing_commitments = self._fetch_existing_commitments(cur_data)
        except Exception as e:
            logger.warning(f"Failed to fetch existing commitments: {str(e)}")
            limitations.append(
                "Cost Explorer API unavailable - existing commitment data limited to CUR records"
            )
            api_available = False
        
        # Try to fetch pricing data
        try:
            pricing_data = self._fetch_pricing_data(cur_data)
        except Exception as e:
            logger.warning(f"Failed to fetch pricing data: {str(e)}")
            limitations.append(
                "Pricing API unavailable - using CUR-based price estimates"
            )
            api_available = False
        
        return SupplementaryData(
            existing_commitments=existing_commitments,
            pricing_data=pricing_data,
            api_available=api_available,
            limitations=limitations,
        )
    
    def _fetch_existing_commitments(
        self,
        cur_data: NormalizedCURData,
    ) -> list[ExistingCommitment]:
        """
        CUR 데이터에서 기존 RI/SP 약정 정보를 추출한다.

        CE API 응답을 실제로 활용하지 않으므로 CUR 기반으로만 동작한다.
        향후 DescribeReservedInstances / DescribeSavingsPlans API로 만료일 등
        상세 정보를 보완할 수 있다.
        """
        commitments = []

        # CUR 데이터에서 ARN별로 약정 정보 추출
        ri_arns: set[str] = set()
        sp_arns: set[str] = set()

        for record in cur_data.records:
            if record.reservation_arn:
                ri_arns.add(record.reservation_arn)
            if record.savings_plan_arn:
                sp_arns.add(record.savings_plan_arn)

        for arn in ri_arns:
            commitment = self._create_commitment_from_arn(
                arn, CommitmentType.STANDARD_RI, cur_data
            )
            if commitment:
                commitments.append(commitment)

        for arn in sp_arns:
            commitment = self._create_commitment_from_arn(
                arn, CommitmentType.COMPUTE_SP, cur_data
            )
            if commitment:
                commitments.append(commitment)

        return commitments
    
    def _create_commitment_from_arn(
        self,
        arn: str,
        commitment_type: CommitmentType,
        cur_data: NormalizedCURData,
    ) -> Optional[ExistingCommitment]:
        """
        Create an ExistingCommitment from ARN and CUR data.
        
        This is a simplified implementation. In production, this would call
        AWS APIs to get detailed commitment information.
        
        Args:
            arn: Commitment ARN
            commitment_type: Type of commitment
            cur_data: CUR data to extract information from
            
        Returns:
            ExistingCommitment or None if data is insufficient
        """
        # Find records with this ARN
        matching_records = [
            r for r in cur_data.records
            if r.reservation_arn == arn or r.savings_plan_arn == arn
        ]
        
        if not matching_records:
            return None
        
        # Extract information from records
        first_record = matching_records[0]
        
        # Calculate monthly cost (EffectiveCost 기반 — All Upfront 포함 공정한 비용)
        total_cost = Decimal("0")
        for r in matching_records:
            if r.line_item_type == "DiscountedUsage":
                total_cost += (r.ri_effective_cost or r.unblended_cost)
            elif r.line_item_type == "SavingsPlanCoveredUsage":
                total_cost += (r.sp_effective_cost or r.unblended_cost)
            elif r.line_item_type in ("RIFee", "SavingsPlanRecurringFee"):
                # fee 행은 제외 (약정 비용이지 사용 비용이 아님)
                pass
            else:
                total_cost += r.unblended_cost
        days_in_period = (cur_data.end_date - cur_data.start_date).days or 1
        monthly_cost = total_cost * Decimal("30") / Decimal(str(days_in_period))
        
        # Estimate hourly commitment for Savings Plans
        hourly_commitment = monthly_cost / Decimal("730")  # ~730 hours per month
        
        return ExistingCommitment(
            arn=arn,
            commitment_type=commitment_type,
            service=first_record.product_code,
            instance_family=first_record.instance_family,
            region=first_record.region or "us-east-1",
            start_date=cur_data.start_date,
            end_date=cur_data.end_date,
            term=CommitmentTerm.ONE_YEAR,  # Default assumption
            payment_option=PaymentOption.NO_UPFRONT,  # Default assumption
            hourly_commitment=hourly_commitment,
            monthly_cost=monthly_cost,
        )
    
    def _fetch_pricing_data(
        self,
        cur_data: NormalizedCURData,
    ) -> dict[str, ServicePricing]:
        """
        Fetch pricing data from AWS Pricing API.
        
        Args:
            cur_data: Normalized CUR data
            
        Returns:
            Dictionary mapping service names to pricing information
        """
        pricing_data = {}
        
        try:
            pricing_client = boto3.client("pricing", region_name="us-east-1")
            
            # Get unique services from CUR data
            services = set(record.product_code for record in cur_data.records)
            
            for service in services:
                # Map service code to pricing service name
                service_name = self._map_service_to_pricing_name(service)
                
                # Fetch pricing for each service
                # Note: This is simplified. Real implementation would need to:
                # 1. Query specific product attributes (instance type, region, OS, etc.)
                # 2. Handle pagination for large result sets
                # 3. Parse complex pricing structures
                
                try:
                    # Get products for the service
                    response = pricing_client.get_products(
                        ServiceCode=service_name,
                        MaxResults=100,
                    )
                    
                    # Parse pricing information (simplified)
                    on_demand_rates = {}
                    ri_rates = {}
                    sp_rates = {}
                    
                    # In real implementation, we would parse the PriceList
                    # and extract on-demand, RI, and SP rates
                    
                    pricing_data[service] = ServicePricing(
                        service=service,
                        on_demand_rates=on_demand_rates,
                        ri_rates=ri_rates,
                        sp_rates=sp_rates,
                    )
                except ClientError as e:
                    logger.warning(f"Failed to fetch pricing for {service}: {str(e)}")
                    # Continue with other services
                    pricing_data[service] = ServicePricing(
                        service=service,
                        on_demand_rates={},
                        ri_rates={},
                        sp_rates={},
                    )
                
        except (NoCredentialsError, ClientError) as e:
            logger.warning(f"Pricing API call failed: {str(e)}")
            raise
        
        return pricing_data
    
    def _map_service_to_pricing_name(self, service_code: str) -> str:
        """
        Map CUR product code to Pricing API service name.
        
        Args:
            service_code: Product code from CUR (e.g., "AmazonEC2")
            
        Returns:
            Service name for Pricing API
        """
        # Common mappings
        mapping = {
            "AmazonEC2": "AmazonEC2",
            "AmazonRDS": "AmazonRDS",
            "AmazonElastiCache": "AmazonElastiCache",
            "AmazonRedshift": "AmazonRedshift",
            "AmazonES": "AmazonES",  # OpenSearch
            "AmazonSageMaker": "AmazonSageMaker",
        }
        
        return mapping.get(service_code, service_code)
