"""CUR Parser for AWS Cost and Usage Report data."""

from datetime import datetime, date
from decimal import Decimal
from typing import Any
import pandas as pd

from ri_sp_planner.models import (
    NormalizedCURRecord,
    NormalizedCURData,
    DataSourceType,
    ValidationResult,
    RI_OR_SP_SUPPORTED_SERVICES,
)


class CURParser:
    """Parser for AWS Cost and Usage Report data."""
    
    # CUR 2.0 format (slash-separated)
    REQUIRED_COLUMNS_V2 = [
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
    
    # CUR Legacy format (underscore-separated)
    REQUIRED_COLUMNS_LEGACY = [
        "line_item_usage_type",
        "line_item_line_item_type",
        "reservation_reservation_a_r_n",
        "savings_plan_savings_plan_a_r_n",
        "line_item_usage_amount",
        "line_item_unblended_cost",
        "line_item_usage_start_date",
        "line_item_product_code",
        "reservation_start_time",
        "reservation_end_time",
        "savings_plan_start_time",
        "savings_plan_end_time",
    ]
    
    # Column mapping: CUR 2.0 -> Legacy
    COLUMN_MAPPING = {
        "lineItem/UsageType": "line_item_usage_type",
        "lineItem/LineItemType": "line_item_line_item_type",
        "reservation/ReservationARN": "reservation_reservation_a_r_n",
        "savingsPlan/SavingsPlanARN": "savings_plan_savings_plan_a_r_n",
        "lineItem/UsageAmount": "line_item_usage_amount",
        "lineItem/UnblendedCost": "line_item_unblended_cost",
        "lineItem/UsageStartDate": "line_item_usage_start_date",
        "lineItem/ProductCode": "line_item_product_code",
        "reservation/StartTime": "reservation_start_time",
        "reservation/EndTime": "reservation_end_time",
        "savingsPlan/StartTime": "savings_plan_start_time",
        "savingsPlan/EndTime": "savings_plan_end_time",
        # 추가 필드 (할인율 계산용)
        "product/instanceType":    "product_instance_type",
        "product/operatingSystem": "product_operating_system",
        "product/tenancy":         "product_tenancy",
        "pricing/publicOnDemandRate": "pricing_public_on_demand_rate",
    }
    
    # For backward compatibility
    REQUIRED_COLUMNS = REQUIRED_COLUMNS_V2
    
    def validate_columns(self, df: pd.DataFrame) -> ValidationResult:
        """
        Validate that all required columns exist in the DataFrame.
        Supports both CUR 2.0 (slash-separated) and Legacy (underscore-separated) formats.
        
        Args:
            df: DataFrame containing CUR data
            
        Returns:
            ValidationResult with validation status and missing columns
        """
        existing_columns = set(df.columns)
        
        # Check if this is CUR 2.0 format (has slash-separated columns)
        has_v2_columns = any(col in existing_columns for col in self.REQUIRED_COLUMNS_V2)
        
        # Check if this is Legacy format (has underscore-separated columns)
        has_legacy_columns = any(col in existing_columns for col in self.REQUIRED_COLUMNS_LEGACY)
        
        # Determine which format to validate against
        if has_v2_columns:
            required_columns = set(self.REQUIRED_COLUMNS_V2)
            format_type = "CUR 2.0"
        elif has_legacy_columns:
            required_columns = set(self.REQUIRED_COLUMNS_LEGACY)
            format_type = "CUR Legacy"
        else:
            # Can't determine format, check both
            missing_v2 = set(self.REQUIRED_COLUMNS_V2) - existing_columns
            missing_legacy = set(self.REQUIRED_COLUMNS_LEGACY) - existing_columns
            
            return ValidationResult(
                is_valid=False,
                missing_columns=sorted(missing_v2),
                warnings=[
                    f"Could not determine CUR format. Missing columns for CUR 2.0: {len(missing_v2)}, "
                    f"Missing columns for Legacy: {len(missing_legacy)}"
                ],
            )
        
        missing_columns = list(required_columns - existing_columns)
        is_valid = len(missing_columns) == 0
        warnings = []
        
        if is_valid:
            warnings.append(f"Detected {format_type} format")
        
        return ValidationResult(
            is_valid=is_valid,
            missing_columns=sorted(missing_columns),
            warnings=warnings,
        )
    
    def parse(
        self,
        df: pd.DataFrame,
        source_type: DataSourceType = DataSourceType.FILE_UPLOAD,
    ) -> NormalizedCURData:
        """
        Parse CUR data from DataFrame and convert to normalized structure.
        Supports both CUR 2.0 (slash-separated) and Legacy (underscore-separated) formats.
        
        Args:
            df: DataFrame containing CUR data
            source_type: Type of data source
            
        Returns:
            NormalizedCURData with parsed records
            
        Raises:
            ValueError: If required columns are missing or data is invalid
        """
        # Validate columns first
        validation = self.validate_columns(df)
        if not validation.is_valid:
            raise ValueError(
                f"Missing required columns: {', '.join(validation.missing_columns)}. "
                f"Please ensure your CUR data includes all required fields."
            )
        
        # Detect format and normalize column names to CUR 2.0 format
        df_normalized = self._normalize_column_names(df)
        
        # Filter to RI/SP supported services only
        product_col = "lineItem/ProductCode"
        if product_col in df_normalized.columns:
            before = len(df_normalized)
            df_normalized = df_normalized[
                df_normalized[product_col].isin(RI_OR_SP_SUPPORTED_SERVICES)
            ]
            filtered = before - len(df_normalized)
            if filtered > 0:
                import logging
                logging.getLogger(__name__).info(
                    f"Filtered out {filtered} rows for services without RI/SP support. "
                    f"Remaining: {len(df_normalized)} rows."
                )

        # RI/SP Coverage 분석에 필요한 LineItemType만 유지
        # Credit, Tax, Refund, Fee, EdpDiscount, BundledDiscount 등은
        # total_cost/on_demand_cost를 왜곡시키므로 제외
        line_item_col = "lineItem/LineItemType"
        RELEVANT_LINE_ITEM_TYPES = {
            "Usage",                    # On-Demand 사용량
            "DiscountedUsage",          # RI 적용 사용량
            "SavingsPlanCoveredUsage",  # SP 적용 사용량
            "RIFee",                    # RI 약정 비용 (utilization 계산용)
            "SavingsPlanRecurringFee",  # SP 약정 비용 (utilization 계산용)
            # SavingsPlanNegation 제외: On-Demand 비용 상쇄용 음수 행인데,
            # EffectiveCost 기반 계산에서는 불필요. coverage.py에서도 pass 처리.
        }
        if line_item_col in df_normalized.columns:
            before = len(df_normalized)
            df_normalized = df_normalized[
                df_normalized[line_item_col].isin(RELEVANT_LINE_ITEM_TYPES)
            ]
            excluded = before - len(df_normalized)
            if excluded > 0:
                import logging
                logging.getLogger(__name__).info(
                    f"Filtered out {excluded} non-usage rows "
                    f"(Credit, Tax, Refund, Fee, etc.). "
                    f"Remaining: {len(df_normalized)} rows."
                )
        
        # Parse records
        records = []
        for _, row in df_normalized.iterrows():
            record = self._parse_record(row)
            records.append(record)
        
        # Determine date range
        if records:
            dates = [r.usage_start_date for r in records]
            start_date = min(dates).date()
            end_date = max(dates).date()
        else:
            start_date = date.today()
            end_date = date.today()
        
        return NormalizedCURData(
            records=records,
            start_date=start_date,
            end_date=end_date,
            source_type=source_type,
            record_count=len(records),
        )
    
    def _normalize_column_names(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalize column names from Legacy format to CUR 2.0 format.
        
        Args:
            df: DataFrame with either CUR 2.0 or Legacy column names
            
        Returns:
            DataFrame with CUR 2.0 column names
        """
        existing_columns = set(df.columns)
        
        # Check if this is Legacy format
        has_legacy = any(col in existing_columns for col in self.REQUIRED_COLUMNS_LEGACY)
        
        if has_legacy:
            # Create reverse mapping (Legacy -> CUR 2.0)
            reverse_mapping = {v: k for k, v in self.COLUMN_MAPPING.items()}
            
            # Rename columns
            df = df.rename(columns=reverse_mapping)
        
        return df
    
    def _parse_record(self, row: pd.Series) -> NormalizedCURRecord:
        """Parse a single CUR record from a DataFrame row."""
        usage_start_date = self._parse_datetime(row["lineItem/UsageStartDate"])
        region = self._extract_region(row["lineItem/UsageType"])
        reservation_arn = self._parse_optional_string(row.get("reservation/ReservationARN"))
        savings_plan_arn = self._parse_optional_string(row.get("savingsPlan/SavingsPlanARN"))

        # product_instance_type 우선 사용 (usage_type 파싱보다 정확)
        raw_instance_type = self._parse_optional_string(
            row.get("product/instanceType") or row.get("product_instance_type")
        )
        # 서비스별 prefix/suffix 정규화
        product_code = str(row["lineItem/ProductCode"])
        instance_type = self._normalize_instance_type(raw_instance_type, product_code)

        # instance_family 추출
        if instance_type and "." in instance_type:
            instance_family = instance_type.split(".")[0]
        else:
            instance_family = self._extract_instance_family(row["lineItem/UsageType"])

        operating_system = self._parse_optional_string(
            row.get("product/operatingSystem") or row.get("product_operating_system")
        )
        tenancy = self._parse_optional_string(
            row.get("product/tenancy") or row.get("product_tenancy")
        )
        od_rate_raw = row.get("pricing/publicOnDemandRate") or row.get("pricing_public_on_demand_rate")
        try:
            on_demand_rate = Decimal(str(od_rate_raw)) if od_rate_raw not in (None, "", "0", 0) else None
        except Exception:
            on_demand_rate = None

        # Serverless 사용량 감지 (Redshift Serverless: RMS:Serverless 패턴)
        usage_type_str = str(row["lineItem/UsageType"])
        is_serverless = "Serverless" in usage_type_str or "serverless" in usage_type_str

        return NormalizedCURRecord(
            usage_start_date=usage_start_date,
            product_code=product_code,
            usage_type=usage_type_str,
            line_item_type=str(row["lineItem/LineItemType"]),
            usage_amount=Decimal(str(row["lineItem/UsageAmount"])),
            unblended_cost=Decimal(str(row["lineItem/UnblendedCost"])),
            reservation_arn=reservation_arn,
            savings_plan_arn=savings_plan_arn,
            instance_family=instance_family,
            region=region,
            instance_type=instance_type,
            operating_system=operating_system,
            tenancy=tenancy,
            on_demand_rate=on_demand_rate,
            is_serverless=is_serverless,
            ri_effective_cost=self._safe_decimal(row, "reservation/EffectiveCost"),
            sp_effective_cost=self._safe_decimal(row, "savingsPlan/SavingsPlanEffectiveCost"),
            ri_unused_recurring_fee=self._safe_decimal(row, "reservation/UnusedRecurringFee"),
            ri_unused_amortized_upfront_fee=self._safe_decimal(row, "reservation/UnusedAmortizedUpfrontFeeForBillingPeriod"),
            sp_total_commitment_to_date=self._safe_decimal(row, "savingsPlan/TotalCommitmentToDate"),
            sp_used_commitment=self._safe_decimal(row, "savingsPlan/UsedCommitment"),
        )

    @staticmethod
    def _safe_decimal(row, col_name: str) -> "Decimal | None":
        """CUR 컬럼에서 Decimal 값을 안전하게 추출. 없거나 빈 값이면 None."""
        if col_name not in row:
            return None
        val = row[col_name]
        if pd.isna(val) or val == "" or val is None:
            return None
        try:
            return Decimal(str(val))
        except Exception:
            return None

    def _normalize_instance_type(self, raw: str | None, product_code: str) -> str | None:
        """
        서비스별 instance type prefix/suffix를 제거하고 정규화된 형태로 반환한다.

        패턴:
          RDS:         db.r6g.large       -> r6g.large
          ElastiCache: cache.t2.small     -> t2.small
          OpenSearch:  i3.large.search    -> i3.large  (suffix 제거)
          SageMaker:   ml.t3.medium-Notebook -> t3.medium (prefix/suffix 제거)
          EC2:         t2.small           -> t2.small  (그대로)
          Redshift:    (없음 - Serverless) -> None
        """
        if not raw:
            return None

        # RDS: db.* prefix 제거
        if product_code == "AmazonRDS" and raw.startswith("db."):
            return raw[3:]

        # ElastiCache: cache.* prefix 제거
        if product_code == "AmazonElastiCache" and raw.startswith("cache."):
            return raw[6:]

        # OpenSearch: *.search suffix 제거
        if product_code == "AmazonES" and raw.endswith(".search"):
            return raw[:-7]

        # SageMaker: ml.* prefix 제거 + -Component suffix 제거
        # e.g. ml.t3.medium-Notebook -> t3.medium
        if product_code == "AmazonSageMaker" and raw.startswith("ml."):
            stripped = raw[3:]  # ml. 제거
            if "-" in stripped:
                stripped = stripped.split("-")[0]  # -Notebook 등 제거
            return stripped

        # MemoryDB: cluster.* prefix 제거 (있을 경우)
        if product_code == "AmazonMemoryDB" and raw.startswith("db."):
            return raw[3:]

        return raw
    
    def _parse_datetime(self, value: Any) -> datetime:
        """Parse datetime from various formats."""
        if isinstance(value, datetime):
            return value
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        if isinstance(value, str):
            # Try common datetime formats
            for fmt in ["%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]:
                try:
                    return datetime.strptime(value, fmt)
                except ValueError:
                    continue
            # Try pandas parser as fallback
            return pd.to_datetime(value).to_pydatetime()
        raise ValueError(f"Cannot parse datetime from: {value}")
    
    def _parse_optional_string(self, value: Any) -> str | None:
        """Parse optional string field, returning None for empty/null values."""
        if pd.isna(value) or value == "" or value is None or str(value) == "0":
            return None
        return str(value)
    
    def _extract_instance_family(self, usage_type: str) -> str | None:
        """
        Extract instance family from usage type.
        
        Only matches actual EC2 instance types like "USW2-BoxUsage:m5.xlarge" -> "m5"
        Ignores EBS, DataTransfer, NatGateway, etc.
        """
        if not usage_type or pd.isna(usage_type):
            return None
        
        # Must contain a colon with an instance type pattern after it
        # Valid: "BoxUsage:m5.xlarge", "InstanceUsage:r6g.large"
        # Invalid: "EBS:VolumeUsage.gp2", "NatGateway-Hours"
        parts = usage_type.split(":")
        if len(parts) < 2:
            return None
        
        instance_part = parts[-1]
        
        # Must match pattern: <family>.<size> where size is a known EC2 size
        if "." not in instance_part:
            return None
        
        family, size = instance_part.split(".", 1)
        
        # Validate: family must look like an EC2 instance family (letters + digits)
        # e.g. "m5", "c5n", "r6g", "t3a" — NOT "VolumeUsage", "NatGateway"
        import re
        if not re.match(r'^[a-z][a-z0-9]*$', family):
            return None
        
        # Validate: size must be a known EC2 size suffix
        known_sizes = {
            "nano", "micro", "small", "medium", "large",
            "xlarge", "2xlarge", "3xlarge", "4xlarge", "6xlarge",
            "8xlarge", "9xlarge", "10xlarge", "12xlarge", "16xlarge",
            "18xlarge", "24xlarge", "32xlarge", "48xlarge", "56xlarge", "112xlarge",
            "metal",
        }
        if size not in known_sizes:
            return None
        
        return family
    
    def _extract_region(self, usage_type: str) -> str | None:
        """
        Extract region from usage type.
        
        Example: "USW2-BoxUsage:m5.xlarge" -> "us-west-2"
        """
        if not usage_type or pd.isna(usage_type):
            return None
        
        # Common region code mappings
        region_map = {
            "USE1": "us-east-1",
            "USE2": "us-east-2",
            "USW1": "us-west-1",
            "USW2": "us-west-2",
            "EUW1": "eu-west-1",
            "EUW2": "eu-west-2",
            "EUW3": "eu-west-3",
            "EUC1": "eu-central-1",
            "APS1": "ap-south-1",
            "APN1": "ap-northeast-1",
            "APN2": "ap-northeast-2",
            "APS2": "ap-southeast-2",
        }
        
        # Extract region code from usage type
        for code, region in region_map.items():
            if usage_type.startswith(code):
                return region
        
        return None
