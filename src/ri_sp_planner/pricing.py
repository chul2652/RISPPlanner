"""
AWS Pricing API integration for real-time RI and Savings Plans discount rates.

Fetches actual discount rates per instance type / OS / tenancy / term / payment option
directly from the AWS Pricing API so recommendations always reflect current prices.
"""

import json
import logging
from decimal import Decimal
from functools import lru_cache
from typing import Any

import boto3
from botocore.exceptions import ClientError, NoCredentialsError

logger = logging.getLogger(__name__)

# ── 할인율 fallback 테이블 (API 실패 시 사용, 대략적인 값) ──────────────
# Source: https://aws.amazon.com/ec2/pricing/reserved-instances/pricing/
_FALLBACK_DISCOUNT: dict[tuple, Decimal] = {
    # (commitment_type, term, payment_option) -> discount_rate
    ("standard_ri",    "1yr", "all_upfront"):     Decimal("0.40"),
    ("standard_ri",    "1yr", "partial_upfront"):  Decimal("0.38"),
    ("standard_ri",    "1yr", "no_upfront"):       Decimal("0.36"),
    ("standard_ri",    "3yr", "all_upfront"):     Decimal("0.60"),
    ("standard_ri",    "3yr", "partial_upfront"):  Decimal("0.58"),
    ("standard_ri",    "3yr", "no_upfront"):       Decimal("0.56"),
    ("convertible_ri", "1yr", "all_upfront"):     Decimal("0.31"),
    ("convertible_ri", "1yr", "partial_upfront"):  Decimal("0.30"),
    ("convertible_ri", "1yr", "no_upfront"):       Decimal("0.28"),
    ("convertible_ri", "3yr", "all_upfront"):     Decimal("0.54"),
    ("convertible_ri", "3yr", "partial_upfront"):  Decimal("0.52"),
    ("convertible_ri", "3yr", "no_upfront"):       Decimal("0.50"),
    ("compute_sp",     "1yr", "all_upfront"):     Decimal("0.42"),
    ("compute_sp",     "1yr", "partial_upfront"):  Decimal("0.40"),
    ("compute_sp",     "1yr", "no_upfront"):       Decimal("0.38"),
    ("compute_sp",     "3yr", "all_upfront"):     Decimal("0.58"),
    ("compute_sp",     "3yr", "partial_upfront"):  Decimal("0.56"),
    ("compute_sp",     "3yr", "no_upfront"):       Decimal("0.54"),
    ("ec2_instance_sp","1yr", "all_upfront"):     Decimal("0.50"),
    ("ec2_instance_sp","1yr", "partial_upfront"):  Decimal("0.48"),
    ("ec2_instance_sp","1yr", "no_upfront"):       Decimal("0.46"),
    ("ec2_instance_sp","3yr", "all_upfront"):     Decimal("0.64"),
    ("ec2_instance_sp","3yr", "partial_upfront"):  Decimal("0.62"),
    ("ec2_instance_sp","3yr", "no_upfront"):       Decimal("0.60"),
    ("database_sp",    "1yr", "all_upfront"):     Decimal("0.25"),
    ("database_sp",    "1yr", "partial_upfront"):  Decimal("0.23"),
    ("database_sp",    "1yr", "no_upfront"):       Decimal("0.21"),
    ("database_sp",    "3yr", "all_upfront"):     Decimal("0.35"),
    ("database_sp",    "3yr", "partial_upfront"):  Decimal("0.33"),
    ("database_sp",    "3yr", "no_upfront"):       Decimal("0.31"),
    ("sagemaker_sp",   "1yr", "all_upfront"):     Decimal("0.42"),
    ("sagemaker_sp",   "1yr", "partial_upfront"):  Decimal("0.40"),
    ("sagemaker_sp",   "1yr", "no_upfront"):       Decimal("0.38"),
    ("sagemaker_sp",   "3yr", "all_upfront"):     Decimal("0.58"),
    ("sagemaker_sp",   "3yr", "partial_upfront"):  Decimal("0.56"),
    ("sagemaker_sp",   "3yr", "no_upfront"):       Decimal("0.54"),
    # Redshift Serverless Reservation: 1yr only
    ("redshift_serverless_reservation", "1yr", "all_upfront"):  Decimal("0.24"),
    ("redshift_serverless_reservation", "1yr", "no_upfront"):   Decimal("0.20"),
}

# Pricing API term / offering class 매핑
_TERM_MAP = {"1yr": "1yr", "3yr": "3yr"}
_PAYMENT_MAP = {
    "all_upfront":     "All Upfront",
    "partial_upfront": "Partial Upfront",
    "no_upfront":      "No Upfront",
}
_OFFERING_CLASS_MAP = {
    "standard_ri":    "standard",
    "convertible_ri": "convertible",
}


class PricingEngine:
    """
    Fetches real-time RI and Savings Plans pricing from AWS Pricing API.

    Usage pattern:
        engine = PricingEngine()
        rate = engine.get_discount_rate(
            service="AmazonEC2",
            commitment_type="standard_ri",
            term="1yr",
            payment_option="all_upfront",
            instance_type="m5.xlarge",
            os="Linux",
            tenancy="Shared",
            region="us-east-1",
        )
        # rate is a Decimal like Decimal("0.40") meaning 40% discount
    """

    def __init__(self, region: str = "us-east-1"):
        self._region = region
        self._pricing_client = None
        self._ce_client = None
        self._ec2_client = None
        self._api_available = False
        self._cache: dict[str, Decimal] = {}
        # size flexibility 캐시: (instance_family, os, tenancy, offering_class) -> bool
        self._size_flex_cache: dict[tuple, bool] = {}
        # fallback 사용 추적
        self._used_fallback = False

        try:
            self._pricing_client = boto3.client("pricing", region_name="us-east-1")
            self._ce_client = boto3.client("ce", region_name="us-east-1")
            self._ec2_client = boto3.client("ec2", region_name=region)
            self._api_available = True
        except Exception as e:
            logger.warning(f"Could not initialise AWS clients: {e}")
            self._used_fallback = True

    # ── Public API ──────────────────────────────────────────────────────

    def get_discount_rate(
        self,
        service: str,
        commitment_type: str,
        term: str,
        payment_option: str,
        instance_type: str | None = None,
        os: str | None = None,
        tenancy: str | None = None,
        region: str | None = None,
    ) -> Decimal:
        """
        Return the discount rate (0-1) for the given commitment configuration.

        Tries AWS Pricing API first; falls back to built-in table on failure.
        Result is cached per unique parameter combination.
        """
        cache_key = f"{service}|{commitment_type}|{term}|{payment_option}|{instance_type}|{os}|{tenancy}|{region}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        rate = None

        if self._api_available:
            try:
                if commitment_type in ("standard_ri", "convertible_ri"):
                    rate = self._fetch_ri_discount(
                        service, commitment_type, term, payment_option,
                        instance_type, os, tenancy, region or self._region,
                    )
                elif commitment_type in ("compute_sp", "ec2_instance_sp", "sagemaker_sp", "database_sp"):
                    rate = self._fetch_sp_discount(
                        service, commitment_type, term, payment_option,
                        instance_type, region or self._region,
                    )
            except Exception as e:
                logger.warning(f"Pricing API failed for {cache_key}: {e}")

        if rate is None:
            rate = self._fallback_rate(commitment_type, term, payment_option)
            self._used_fallback = True
            logger.warning(
                f"Using fallback discount rate for {cache_key}: {rate} "
                f"(API returned None)"
            )

        self._cache[cache_key] = rate
        return rate

    @property
    def used_fallback(self) -> bool:
        """Pricing API 대신 정적 fallback 테이블을 사용했는지 여부."""
        return self._used_fallback

    def get_on_demand_hourly_rate(
        self,
        service: str,
        instance_type: str,
        os: str = "Linux",
        tenancy: str = "Shared",
        region: str = "us-east-1",
    ) -> Decimal | None:
        """
        Return the On-Demand hourly rate for a specific instance configuration.
        Returns None if unavailable.
        """
        cache_key = f"od|{service}|{instance_type}|{os}|{tenancy}|{region}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        rate = None
        if self._api_available and service == "AmazonEC2":
            try:
                rate = self._fetch_ec2_od_rate(instance_type, os, tenancy, region)
            except Exception as e:
                logger.warning(f"OD rate fetch failed for {instance_type}: {e}")

        if rate is not None:
            self._cache[cache_key] = rate
        return rate

    @property
    def api_available(self) -> bool:
        return self._api_available

    def check_ri_size_flexible(
        self,
        instance_family: str,
        operating_system: str,
        tenancy: str,
        offering_class: str = "standard",
        region: str | None = None,
    ) -> bool | None:
        """
        EC2 describe_reserved_instances_offerings API로 Regional RI의
        size flexibility 지원 여부를 실시간 조회한다.

        결과는 세션 내 캐싱되어 동일 조건 재조회 시 API 호출 없음.

        Returns:
            True  - size flexibility 지원
            False - 미지원
            None  - API 조회 실패 (fallback 로직 사용 권장)
        """
        if not self._api_available or not self._ec2_client:
            return None

        cache_key = (instance_family, operating_system, tenancy, offering_class, region or self._region)
        if cache_key in self._size_flex_cache:
            return self._size_flex_cache[cache_key]

        try:
            # 해당 family의 가장 작은 instance type으로 조회 (nano 또는 small)
            t_families = {"t1", "t2", "t3", "t3a", "t4g"}
            if instance_family in t_families:
                probe_type = f"{instance_family}.nano"
            else:
                probe_type = f"{instance_family}.small"

            resp = self._ec2_client.describe_reserved_instances_offerings(
                InstanceType=probe_type,
                ProductDescription=operating_system,
                OfferingClass=offering_class,
                OfferingType="Partial Upfront",
                InstanceTenancy=tenancy.lower() if tenancy else "default",
                Filters=[{"Name": "scope", "Values": ["Region"]}],
                MaxResults=5,
            )

            offerings = resp.get("ReservedInstancesOfferings", [])
            if not offerings:
                # small이 없으면 large로 재시도
                probe_type = f"{instance_family}.large"
                resp = self._ec2_client.describe_reserved_instances_offerings(
                    InstanceType=probe_type,
                    ProductDescription=operating_system,
                    OfferingClass=offering_class,
                    OfferingType="Partial Upfront",
                    InstanceTenancy=tenancy.lower() if tenancy else "default",
                    Filters=[{"Name": "scope", "Values": ["Region"]}],
                    MaxResults=5,
                )
                offerings = resp.get("ReservedInstancesOfferings", [])

            if not offerings:
                self._size_flex_cache[cache_key] = False
                return False

            # ScopeDetails에 size flexibility 정보가 있음
            # 없으면 scope=Region 자체가 size flexibility를 의미
            result = True  # Regional RI는 기본적으로 size flexible
            for offering in offerings:
                scope_details = offering.get("ScopeDetails", [])
                if scope_details:
                    # ScopeDetails가 있으면 명시적으로 확인
                    result = any(
                        d.get("Attribute") == "instanceType" for d in scope_details
                    )
                    break

            self._size_flex_cache[cache_key] = result
            logger.debug(
                f"Size flex check: {instance_family}/{operating_system}/{tenancy} "
                f"({offering_class}) -> {result}"
            )
            return result

        except ClientError as e:
            logger.debug(f"describe_reserved_instances_offerings failed: {e}")
            self._size_flex_cache[cache_key] = None
            return None
        except Exception as e:
            logger.debug(f"Size flex check error: {e}")
            return None

    # ── RI pricing ──────────────────────────────────────────────────────

    def _fetch_ri_discount(
        self,
        service: str,
        commitment_type: str,
        term: str,
        payment_option: str,
        instance_type: str | None,
        os: str | None,
        tenancy: str | None,
        region: str,
    ) -> Decimal | None:
        """
        Fetch RI discount rate via AWS Pricing API.

        Strategy:
        1. Get On-Demand hourly rate for the instance
        2. Get RI effective hourly rate (amortised) for the same instance
        3. discount = 1 - (ri_rate / od_rate)
        """
        if not instance_type:
            return None

        # Normalise inputs
        os_val = os or "Linux"
        tenancy_val = tenancy or "Shared"
        offering_class = _OFFERING_CLASS_MAP.get(commitment_type, "standard")
        payment_label = _PAYMENT_MAP.get(payment_option, "Partial Upfront")
        lease_term = "1yr" if term == "1yr" else "3yr"

        # Map region name to Pricing API location name
        location = self._region_to_location(region)

        filters = [
            {"Type": "TERM_MATCH", "Field": "instanceType",    "Value": instance_type},
            {"Type": "TERM_MATCH", "Field": "operatingSystem",  "Value": os_val},
            {"Type": "TERM_MATCH", "Field": "tenancy",          "Value": tenancy_val},
            {"Type": "TERM_MATCH", "Field": "location",         "Value": location},
            {"Type": "TERM_MATCH", "Field": "preInstalledSw",   "Value": "NA"},
            {"Type": "TERM_MATCH", "Field": "capacitystatus",   "Value": "Used"},
        ]

        resp = self._pricing_client.get_products(
            ServiceCode="AmazonEC2",
            Filters=filters,
            MaxResults=1,
        )

        if not resp.get("PriceList"):
            return None

        product = json.loads(resp["PriceList"][0])
        od_rate = self._extract_od_rate(product)
        ri_rate = self._extract_ri_rate(product, lease_term, offering_class, payment_label)

        if od_rate and ri_rate and od_rate > 0:
            discount = Decimal("1") - (ri_rate / od_rate)
            return max(Decimal("0"), min(discount, Decimal("1")))

        return None

    def _fetch_ec2_od_rate(
        self,
        instance_type: str,
        os: str,
        tenancy: str,
        region: str,
    ) -> Decimal | None:
        location = self._region_to_location(region)
        filters = [
            {"Type": "TERM_MATCH", "Field": "instanceType",   "Value": instance_type},
            {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": os},
            {"Type": "TERM_MATCH", "Field": "tenancy",         "Value": tenancy},
            {"Type": "TERM_MATCH", "Field": "location",        "Value": location},
            {"Type": "TERM_MATCH", "Field": "preInstalledSw",  "Value": "NA"},
            {"Type": "TERM_MATCH", "Field": "capacitystatus",  "Value": "Used"},
        ]
        resp = self._pricing_client.get_products(
            ServiceCode="AmazonEC2",
            Filters=filters,
            MaxResults=1,
        )
        if not resp.get("PriceList"):
            return None
        product = json.loads(resp["PriceList"][0])
        return self._extract_od_rate(product)

    # ── SP pricing ──────────────────────────────────────────────────────

    def _fetch_sp_discount(
        self,
        service: str,
        commitment_type: str,
        term: str,
        payment_option: str,
        instance_type: str | None,
        region: str,
    ) -> Decimal | None:
        """
        Fetch Savings Plans discount via Cost Explorer GetSavingsPlansPurchaseRecommendation.

        CE returns estimated savings % directly.
        """
        sp_type_map = {
            "compute_sp":     "COMPUTE_SP",
            "ec2_instance_sp":"EC2_INSTANCE_SP",
            "sagemaker_sp":   "SAGEMAKER_SP",
            "database_sp":    "DATABASE_SP",
        }
        sp_type = sp_type_map.get(commitment_type)
        if not sp_type:
            return None

        payment_map = {
            "all_upfront":     "All Upfront",
            "partial_upfront": "Partial Upfront",
            "no_upfront":      "No Upfront",
        }
        payment = payment_map.get(payment_option, "No Upfront")
        term_years = "ONE_YEAR" if term == "1yr" else "THREE_YEARS"

        try:
            resp = self._ce_client.get_savings_plans_purchase_recommendation(
                SavingsPlansType=sp_type,
                TermInYears=term_years,
                PaymentOption=payment,
                LookbackPeriodInDays="THIRTY_DAYS",
            )
            summary = resp.get("SavingsPlansPurchaseRecommendationSummary", {})
            savings_pct_str = summary.get("EstimatedSavingsPercentage", "")
            if savings_pct_str:
                return Decimal(savings_pct_str) / Decimal("100")
        except ClientError as e:
            # ValidationException (e.g. no usage data) → fall through to fallback
            logger.debug(f"CE SP recommendation failed: {e}")

        return None

    # ── Helpers ─────────────────────────────────────────────────────────

    def _extract_od_rate(self, product: dict) -> Decimal | None:
        try:
            od_terms = product.get("terms", {}).get("OnDemand", {})
            for term_val in od_terms.values():
                for pd_val in term_val.get("priceDimensions", {}).values():
                    price_str = pd_val.get("pricePerUnit", {}).get("USD", "")
                    if price_str:
                        return Decimal(price_str)
        except Exception:
            pass
        return None

    def _extract_ri_rate(
        self,
        product: dict,
        lease_term: str,
        offering_class: str,
        payment_option: str,
    ) -> Decimal | None:
        """
        Extract amortised effective hourly rate from RI pricing terms.
        Handles All Upfront (no recurring), Partial Upfront, No Upfront.
        """
        try:
            ri_terms = product.get("terms", {}).get("Reserved", {})
            for term_val in ri_terms.values():
                attrs = term_val.get("termAttributes", {})
                if (
                    attrs.get("LeaseContractLength") == lease_term
                    and attrs.get("OfferingClass", "").lower() == offering_class
                    and attrs.get("PurchaseOption") == payment_option
                ):
                    upfront = Decimal("0")
                    recurring = Decimal("0")
                    hours = Decimal("8760") if lease_term == "1yr" else Decimal("26280")

                    for pd_val in term_val.get("priceDimensions", {}).values():
                        desc = pd_val.get("description", "").lower()
                        price = Decimal(pd_val.get("pricePerUnit", {}).get("USD", "0") or "0")
                        if "upfront" in desc or "quantity" in desc:
                            upfront = price
                        else:
                            recurring = price

                    # Amortised hourly = (upfront / hours) + recurring_hourly
                    return (upfront / hours) + recurring
        except Exception:
            pass
        return None

    def _fallback_rate(
        self,
        commitment_type: str,
        term: str,
        payment_option: str,
    ) -> Decimal:
        key = (commitment_type, term, payment_option)
        return _FALLBACK_DISCOUNT.get(key, Decimal("0.30"))

    @staticmethod
    @lru_cache(maxsize=256)
    def _region_to_location(region: str) -> str:
        """Map AWS region code to Pricing API location name."""
        mapping = {
            "us-east-1":      "US East (N. Virginia)",
            "us-east-2":      "US East (Ohio)",
            "us-west-1":      "US West (N. California)",
            "us-west-2":      "US West (Oregon)",
            "eu-west-1":      "Europe (Ireland)",
            "eu-west-2":      "Europe (London)",
            "eu-west-3":      "Europe (Paris)",
            "eu-central-1":   "Europe (Frankfurt)",
            "eu-north-1":     "Europe (Stockholm)",
            "ap-northeast-1": "Asia Pacific (Tokyo)",
            "ap-northeast-2": "Asia Pacific (Seoul)",
            "ap-northeast-3": "Asia Pacific (Osaka)",
            "ap-southeast-1": "Asia Pacific (Singapore)",
            "ap-southeast-2": "Asia Pacific (Sydney)",
            "ap-south-1":     "Asia Pacific (Mumbai)",
            "sa-east-1":      "South America (Sao Paulo)",
            "ca-central-1":   "Canada (Central)",
            "me-south-1":     "Middle East (Bahrain)",
            "af-south-1":     "Africa (Cape Town)",
        }
        return mapping.get(region, "US East (N. Virginia)")
