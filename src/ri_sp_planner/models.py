"""Data models for Reserved Instances & Savings Plans Purchase Planner."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any


class DataSourceType(Enum):
    """Type of data source for CUR data."""
    FILE_UPLOAD = "file_upload"
    S3 = "s3"
    ATHENA = "athena"


class PurchaseStrategy(Enum):
    """Purchase strategy preference."""
    RI_ONLY = "ri_only"
    SP_ONLY = "sp_only"
    MIXED = "mixed"


class CommitmentTerm(Enum):
    """Commitment term length."""
    ONE_YEAR = "1yr"
    THREE_YEAR = "3yr"


class PaymentOption(Enum):
    """Payment option for commitments."""
    ALL_UPFRONT = "all_upfront"
    PARTIAL_UPFRONT = "partial_upfront"
    NO_UPFRONT = "no_upfront"


class CommitmentType(Enum):
    """Type of commitment."""
    STANDARD_RI = "standard_ri"
    CONVERTIBLE_RI = "convertible_ri"
    COMPUTE_SP = "compute_sp"
    EC2_INSTANCE_SP = "ec2_instance_sp"
    SAGEMAKER_SP = "sagemaker_sp"
    DATABASE_SP = "database_sp"
    REDSHIFT_SERVERLESS_RESERVATION = "redshift_serverless_reservation"  # RPU 기반, 1yr only


# -----------------------------------------------------------------------
# RI/SP 지원 서비스 목록 (AWS 공식 문서 기준)
# Sources:
#   RI  - https://docs.aws.amazon.com/cost-management/latest/userguide/ri-recommendations.html
#   SP  - https://docs.aws.amazon.com/savingsplans/latest/userguide/plan-types.html
# -----------------------------------------------------------------------

# Reserved Instances 지원 서비스 (CUR product_code -> 표시명)
# Standard RI & Convertible RI: EC2만 해당
# Standard RI only (no Convertible): RDS, ElastiCache, Redshift, OpenSearch, MemoryDB, DynamoDB
RI_SUPPORTED_SERVICES: dict[str, str] = {
    "AmazonEC2":        "Amazon EC2",
    "AmazonRDS":        "Amazon RDS",
    "AmazonElastiCache":"Amazon ElastiCache",
    "AmazonRedshift":   "Amazon Redshift",
    "AmazonES":         "Amazon OpenSearch Service",   # OpenSearch (구 Elasticsearch)
    "AmazonMemoryDB":   "Amazon MemoryDB",
    "AmazonDynamoDB":   "Amazon DynamoDB",
    "AmazonMediaLive":  "AWS Elemental MediaLive",
}

# Convertible RI 지원 서비스 (EC2만 해당)
CONVERTIBLE_RI_SERVICES: set[str] = {"AmazonEC2"}

# Standard RI 지원 서비스 (모든 RI 지원 서비스)
STANDARD_RI_SERVICES: set[str] = set(RI_SUPPORTED_SERVICES.keys())

# Compute Savings Plans 지원 서비스: EC2 + Fargate(ECS/EKS) + Lambda
COMPUTE_SP_SERVICES: set[str] = {"AmazonEC2", "AmazonECS", "AmazonEKS", "AWSLambda"}

# EC2 Instance Savings Plans 지원 서비스: EC2만
EC2_INSTANCE_SP_SERVICES: set[str] = {"AmazonEC2"}

# Database Savings Plans 지원 서비스
DATABASE_SP_SERVICES: set[str] = {
    "AmazonAurora",
    "AmazonRDS",
    "AmazonDynamoDB",
    "AmazonElastiCache",
    "AmazonDocDB",
    "AmazonTimestream",
    "AmazonNeptune",
    "AmazonKeyspaces",
    "AWSDatabaseMigrationSvc",
}

# SageMaker Savings Plans 지원 서비스: SageMaker만
SAGEMAKER_SP_SERVICES: set[str] = {"AmazonSageMaker"}

# Redshift Serverless Reservation 지원 서비스
# RPU 단위, 1년 term, No Upfront(20%) 또는 All Upfront(24%)
REDSHIFT_SERVERLESS_RESERVATION_SERVICES: set[str] = {"AmazonRedshift"}

# Savings Plans 지원 서비스 전체 (CUR product_code -> 표시명)
SP_SUPPORTED_SERVICES: dict[str, str] = {
    "AmazonEC2":            "Amazon EC2",
    "AWSLambda":            "AWS Lambda",
    "AmazonECS":            "AWS Fargate (ECS)",
    "AmazonEKS":            "AWS Fargate (EKS)",
    "AmazonSageMaker":      "Amazon SageMaker AI",
    "AmazonAurora":         "Amazon Aurora",
    "AmazonRDS":            "Amazon RDS",
    "AmazonDynamoDB":       "Amazon DynamoDB",
    "AmazonElastiCache":    "Amazon ElastiCache",
    "AmazonDocDB":          "Amazon DocumentDB",
    "AmazonTimestream":     "Amazon Timestream",
    "AmazonNeptune":        "Amazon Neptune",
    "AmazonKeyspaces":      "Amazon Keyspaces",
    "AWSDatabaseMigrationSvc": "AWS DMS",
    "ComputeSavingsPlans":  "Compute Savings Plans",
}

# RI 또는 SP 중 하나라도 지원하는 전체 서비스 집합
RI_OR_SP_SUPPORTED_SERVICES: set[str] = (
    set(RI_SUPPORTED_SERVICES.keys())
    | set(SP_SUPPORTED_SERVICES.keys())
    | REDSHIFT_SERVERLESS_RESERVATION_SERVICES
)


def get_applicable_commitment_types(
    service: str, strategy: "PurchaseStrategy"
) -> list["CommitmentType"]:
    """서비스와 전략에 따라 적용 가능한 CommitmentType 목록을 반환한다."""
    result = []

    if strategy in (PurchaseStrategy.RI_ONLY, PurchaseStrategy.MIXED):
        if service in CONVERTIBLE_RI_SERVICES:
            result.append(CommitmentType.CONVERTIBLE_RI)
        if service in STANDARD_RI_SERVICES:
            result.append(CommitmentType.STANDARD_RI)
        if service in REDSHIFT_SERVERLESS_RESERVATION_SERVICES:
            result.append(CommitmentType.REDSHIFT_SERVERLESS_RESERVATION)

    if strategy in (PurchaseStrategy.SP_ONLY, PurchaseStrategy.MIXED):
        if service in COMPUTE_SP_SERVICES:
            result.append(CommitmentType.COMPUTE_SP)
        if service in EC2_INSTANCE_SP_SERVICES:
            result.append(CommitmentType.EC2_INSTANCE_SP)
        if service in DATABASE_SP_SERVICES:
            result.append(CommitmentType.DATABASE_SP)
        if service in SAGEMAKER_SP_SERVICES:
            result.append(CommitmentType.SAGEMAKER_SP)

    return result


@dataclass
class NormalizedCURRecord:
    """Normalized CUR record."""
    usage_start_date: datetime
    product_code: str
    usage_type: str
    line_item_type: str
    usage_amount: Decimal
    unblended_cost: Decimal
    reservation_arn: str | None
    savings_plan_arn: str | None
    instance_family: str | None
    region: str | None
    # 할인율 계산에 필요한 추가 필드
    instance_type: str | None = None
    operating_system: str | None = None
    tenancy: str | None = None
    on_demand_rate: Decimal | None = None
    is_serverless: bool = False
    # EffectiveCost: 선불 상각 포함 비용 (All Upfront RI/SP에서도 공정한 비교 가능)
    ri_effective_cost: Decimal | None = None   # reservation/EffectiveCost (DiscountedUsage)
    sp_effective_cost: Decimal | None = None   # savingsPlan/SavingsPlanEffectiveCost (SavingsPlanCoveredUsage)
    # Unused 비용 필드 (RIFee / SavingsPlanRecurringFee 행에서 추출)
    ri_unused_recurring_fee: Decimal | None = None          # reservation/UnusedRecurringFee
    ri_unused_amortized_upfront_fee: Decimal | None = None  # reservation/UnusedAmortizedUpfrontFeeForBillingPeriod
    sp_total_commitment_to_date: Decimal | None = None      # savingsPlan/TotalCommitmentToDate
    sp_used_commitment: Decimal | None = None               # savingsPlan/UsedCommitment


@dataclass
class NormalizedCURData:
    """Normalized CUR data collection."""
    records: list[NormalizedCURRecord]
    start_date: date
    end_date: date
    source_type: DataSourceType
    record_count: int


@dataclass
class ExistingCommitment:
    """Existing Reserved Instance or Savings Plan commitment."""
    arn: str
    commitment_type: CommitmentType
    service: str
    instance_family: str | None
    region: str
    start_date: date
    end_date: date
    term: CommitmentTerm
    payment_option: PaymentOption
    hourly_commitment: Decimal
    monthly_cost: Decimal


@dataclass
class SupplementaryData:
    """Supplementary data from AWS APIs."""
    existing_commitments: list[ExistingCommitment]
    pricing_data: dict[str, "ServicePricing"]
    api_available: bool
    limitations: list[str]


@dataclass
class ServicePricing:
    """Pricing information for a service."""
    service: str
    on_demand_rates: dict[str, Decimal]
    ri_rates: dict[str, dict[str, Decimal]]
    sp_rates: dict[str, Decimal]


@dataclass
class FamilyCoverage:
    """Coverage breakdown by instance family."""
    instance_family: str
    total_cost: Decimal
    ri_covered_cost: Decimal
    sp_covered_cost: Decimal
    on_demand_cost: Decimal
    coverage_pct: Decimal
    # 대표 instance type / OS / tenancy (할인율 계산용)
    representative_instance_type: str | None = None
    representative_os: str | None = None
    representative_tenancy: str | None = None


@dataclass
class ServiceCoverage:
    """Coverage analysis for a service."""
    service: str
    total_cost: Decimal
    ri_covered_cost: Decimal
    sp_covered_cost: Decimal
    on_demand_cost: Decimal
    ri_coverage_pct: Decimal
    sp_coverage_pct: Decimal
    total_coverage_pct: Decimal
    breakdown_by_family: dict[str, FamilyCoverage]


@dataclass
class ServiceUtilization:
    """Utilization analysis for a service."""
    service: str
    ri_utilization_pct: Decimal
    sp_utilization_pct: Decimal
    ri_unused_cost: Decimal
    sp_unused_cost: Decimal


@dataclass
class ExpiringCommitment:
    """Commitment that is expiring."""
    commitment: ExistingCommitment
    days_until_expiry: int
    monthly_coverage_impact: Decimal


@dataclass
class ExpirationTimeline:
    """Timeline of expiring commitments."""
    commitments: list[ExpiringCommitment]
    monthly_expirations: dict[str, list[ExpiringCommitment]]


@dataclass
class MonthlyCoverageProjection:
    """Monthly coverage projection."""
    month: str
    projected_coverage_pct: Decimal
    expiring_commitments: list[ExpiringCommitment]
    coverage_delta: Decimal


@dataclass
class UserPreferences:
    """User preferences for purchase planning."""
    strategy: PurchaseStrategy
    target_coverage_pct: Decimal
    term_preference: CommitmentTerm | None
    payment_preference: PaymentOption | None
    target_regions: list[str]


@dataclass
class PurchaseItem:
    """Individual purchase item in a plan."""
    service: str
    instance_family: str | None
    commitment_type: CommitmentType
    term: CommitmentTerm
    payment_option: PaymentOption
    quantity: int
    hourly_commitment: Decimal
    monthly_cost: Decimal
    purchase_month: str
    region: str
    # 상세 조건 (RI는 필수, SP는 선택)
    instance_type: str | None = None      # e.g. "t2.small" (size flexibility 기준 최소 size)
    operating_system: str | None = None   # e.g. "Linux", "Windows", "RHEL"
    tenancy: str | None = None            # e.g. "Shared", "Dedicated"
    size_flexible: bool = False           # Regional RI size flexibility 적용 여부
    normalized_units: Decimal | None = None  # 구매하는 normalized unit 수
    discount_rate: Decimal | None = None  # 적용된 할인율
    monthly_savings: Decimal = Decimal("0")  # 월 절감액 (On-Demand 대비)


@dataclass
class PlanCoverageResult:
    """Coverage result for a purchase plan."""
    service: str
    current_coverage_pct: Decimal
    projected_coverage_pct: Decimal
    unused_commitment_cost: Decimal


@dataclass
class PurchasePlan:
    """Complete purchase plan."""
    plan_name: str
    plan_description: str
    items: list[PurchaseItem]
    coverage_results: list[PlanCoverageResult]
    total_annual_cost: Decimal
    total_annual_savings: Decimal
    savings_vs_on_demand_pct: Decimal
    total_unused_commitment_cost: Decimal
    monthly_purchase_timeline: dict[str, list[PurchaseItem]]


@dataclass
class ComparisonTable:
    """Comparison table for multiple plans."""
    plans: list[PurchasePlan]
    comparison_metrics: list[str]


@dataclass
class PurchaseAlert:
    """Alert for upcoming purchase."""
    alert_id: str
    service: str
    commitment_type: CommitmentType
    purchase_date: date
    estimated_cost: Decimal
    plan_name: str


@dataclass
class AnalysisResult:
    """Complete analysis result."""
    coverage: dict[str, ServiceCoverage]
    utilization: dict[str, ServiceUtilization]
    timeline: ExpirationTimeline
    coverage_projections: dict[str, list[MonthlyCoverageProjection]]
    plans: list[PurchasePlan]
    comparison: ComparisonTable
    preferences: UserPreferences
    data_source: DataSourceType
    analysis_date: date
    supplementary_available: bool


@dataclass
class ValidationResult:
    """Result of data validation."""
    is_valid: bool
    missing_columns: list[str]
    warnings: list[str]


# ── EC2 Instance Size Normalization Factor ──────────────────────────────
# Source: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/apply_ri.html
EC2_NORMALIZATION_FACTOR: dict[str, Decimal] = {
    "nano":    Decimal("0.25"),
    "micro":   Decimal("0.5"),
    "small":   Decimal("1"),
    "medium":  Decimal("2"),
    "large":   Decimal("4"),
    "xlarge":  Decimal("8"),
    "2xlarge": Decimal("16"),
    "3xlarge": Decimal("24"),
    "4xlarge": Decimal("32"),
    "6xlarge": Decimal("48"),
    "8xlarge": Decimal("64"),
    "9xlarge": Decimal("72"),
    "10xlarge":Decimal("80"),
    "12xlarge":Decimal("96"),
    "16xlarge":Decimal("128"),
    "18xlarge":Decimal("144"),
    "24xlarge":Decimal("192"),
    "32xlarge":Decimal("256"),
    "48xlarge":Decimal("384"),
    "56xlarge":Decimal("448"),
    "112xlarge":Decimal("896"),
}

# Size flexibility 미지원 GPU/특수 instance family
_NO_SIZE_FLEX_FAMILIES = {
    "g4ad", "g4dn", "g5", "g5g", "g6", "g6e", "g6f", "gr6", "gr6f",
    "hpc7a", "p5", "inf1", "inf2", "u7i",
}

# Size flexibility 미지원 OS
_NO_SIZE_FLEX_OS = {
    "Windows", "RHEL", "Red Hat Enterprise Linux",
    "SUSE Linux Enterprise Server", "SUSE",
    "Windows with SQL Standard", "Windows with SQL Server Enterprise",
    "Windows with SQL Server Web",
}


def is_size_flexible(
    commitment_type: "CommitmentType",
    instance_family: str | None,
    operating_system: str | None,
    tenancy: str | None,
    pricing_engine: "Any | None" = None,
) -> bool:
    """
    각 commitment type별 size flexibility 적용 가능 여부를 반환한다.

    AWS 공식 문서 기준:
    - Compute SP: family/size/region/OS/tenancy 모두 무관 → True
    - EC2 Instance SP: 특정 family+region 내 size/OS/tenancy 무관 → True
    - Database SP: engine/family/size/AZ/region 무관 → True
    - SageMaker SP: family/size/region/component 무관 → True
    - Standard RI / Convertible RI: pricing_engine이 있으면 실시간 API 조회,
      없으면 정적 규칙(Linux/Shared/non-GPU) 적용
    - 그 외 (Redshift Reservation 등): False

    Args:
        pricing_engine: PricingEngine 인스턴스 (있으면 RI size flex를 API로 동적 조회 후 캐싱)
    """
    # Savings Plans: 모두 size flexible (각 타입의 적용 범위 내에서)
    if commitment_type in (
        CommitmentType.COMPUTE_SP,
        CommitmentType.EC2_INSTANCE_SP,
        CommitmentType.DATABASE_SP,
        CommitmentType.SAGEMAKER_SP,
    ):
        return True

    # RI: Standard/Convertible만 size flexibility 지원 (EC2 Regional 조건)
    if commitment_type not in (CommitmentType.STANDARD_RI, CommitmentType.CONVERTIBLE_RI):
        return False

    # pricing_engine이 있으면 실시간 API 조회 (결과 캐싱됨)
    if pricing_engine is not None and instance_family:
        offering_class = "standard" if commitment_type == CommitmentType.STANDARD_RI else "convertible"
        os_val = operating_system or "Linux"
        tenancy_val = tenancy or "default"
        result = pricing_engine.check_ri_size_flexible(
            instance_family=instance_family,
            operating_system=os_val,
            tenancy=tenancy_val,
            offering_class=offering_class,
        )
        if result is not None:
            return result
        # API 실패 시 정적 규칙으로 fallback

    # 정적 규칙 (API 미사용 또는 실패 시 fallback)
    if tenancy and tenancy.lower() in ("dedicated", "host"):
        return False
    if operating_system and operating_system in _NO_SIZE_FLEX_OS:
        return False
    if instance_family:
        family_base = instance_family.rstrip("0123456789").lower()
        if family_base in _NO_SIZE_FLEX_FAMILIES:
            return False
    return True


def get_smallest_instance_in_family(instance_family: str) -> str:
    """
    Size flexibility 기준으로 구매해야 하는 가장 작은 instance type을 반환한다.
    e.g. "t2" -> "t2.small", "c5" -> "c5.large" (nano/micro 없는 경우)
    실제로는 small이 normalization factor 1로 기준점이 됨.
    """
    # t-family는 nano/micro부터 시작
    t_families = {"t1", "t2", "t3", "t3a", "t4g"}
    if instance_family in t_families:
        return f"{instance_family}.nano"
    # 대부분의 family는 small 또는 large가 최소
    # small이 있는 family (m, c, r 등 일부)
    small_families = {"m1", "m3", "c1", "c3"}
    if instance_family in small_families:
        return f"{instance_family}.small"
    # 기본: large가 최소 (m5, c5, r5 등)
    return f"{instance_family}.large"


def get_normalization_factor(instance_type: str) -> Decimal:
    """instance type에서 normalization factor를 반환한다.
    parser에서 이미 prefix/suffix가 제거된 정규화된 형태를 받는다.
    e.g. "t2.small" -> 1, "m5.xlarge" -> 8, "r6g.large" -> 4
    """
    if not instance_type or "." not in instance_type:
        return Decimal("1")
    size = instance_type.split(".")[-1]
    return EC2_NORMALIZATION_FACTOR.get(size, Decimal("4"))  # 기본값 large=4
