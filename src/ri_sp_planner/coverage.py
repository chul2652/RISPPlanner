"""Coverage analysis for Reserved Instances and Savings Plans."""

from decimal import Decimal
from collections import defaultdict

from .models import (
    NormalizedCURData,
    SupplementaryData,
    ServiceCoverage,
    ServiceUtilization,
    FamilyCoverage,
    CommitmentType,
)


class UsageBreakdown:
    """Usage breakdown by service."""
    
    def __init__(self, service: str):
        self.service = service
        self.on_demand_cost = Decimal("0")
        self.ri_covered_cost = Decimal("0")
        self.sp_covered_cost = Decimal("0")
        self.total_cost = Decimal("0")


class CoverageAnalyzer:
    """Analyzes service-level coverage and utilization."""

    # Services that support Reserved Instances or Savings Plans (Requirements 3.1, 6.10)
    RI_SP_ELIGIBLE_SERVICES = {
        "AmazonEC2",
        "AmazonRDS",
        "AmazonElastiCache",
        "AmazonRedshift",
        "AmazonES",          # OpenSearch Service (formerly Elasticsearch)
        "AmazonOpenSearch",
        "AmazonSageMaker",
        "AWSLambda",         # Covered by Compute Savings Plans
        "AmazonECS",         # Fargate covered by Compute Savings Plans
        "AmazonEKS",
        "AmazonMemoryDB",
        "AmazonDynamoDB",
        "ComputeSavingsPlans",  # SP RecurringFee가 이 product_code로 기록됨
    }

    def compute_usage_statistics(
        self,
        cur_data: NormalizedCURData,
        target_coverage_pct: Decimal = Decimal("80"),
    ) -> list[dict]:
        """
        CUR 데이터에서 서비스/리전/instance_type별 사용량 통계를 계산한다.

        가이드 기반:
        - stability_score = 1 - (stddev / mean), 높을수록 RI 적합
        - daily_p10: 보수적 RI 커밋 기준
        - daily_p50: 평균 사용량
        - daily_p90: 피크 파악
        - coverage_gap: target - current coverage

        Returns:
            usage_statistics JSON 구조에 맞는 dict 리스트
        """
        import numpy as np
        from datetime import timedelta

        # 마지막 한달 기준 필터링
        cutoff_date = cur_data.end_date - timedelta(days=30)

        # 서비스/리전/instance_type/platform/tenancy별 일별 사용시간 집계
        # key: (service, region, instance_type, platform, tenancy)
        daily_usage: dict[tuple, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        daily_coverage: dict[tuple, dict[str, dict[str, float]]] = defaultdict(
            lambda: defaultdict(lambda: {"ri": 0.0, "sp": 0.0, "od": 0.0})
        )

        for record in cur_data.records:
            if record.product_code not in self.RI_SP_ELIGIBLE_SERVICES:
                continue
            if record.usage_start_date.date() < cutoff_date:
                continue
            # 비-인스턴스 레코드(EBS, DataTransfer 등) 제외 — RI/SP 대상 아님
            # Serverless는 포함
            if not record.is_serverless:
                family = record.instance_family
                if not family or family == "unknown":
                    continue

            key = (
                record.product_code,
                record.region or "unknown",
                record.instance_type or record.instance_family or "unknown",
                record.operating_system or "Linux",
                record.tenancy or "Shared",
            )
            day_str = record.usage_start_date.strftime("%Y-%m-%d")
            hours = float(record.usage_amount)
            daily_usage[key][day_str] += hours

            # Coverage 분류
            if record.line_item_type == "DiscountedUsage":
                daily_coverage[key][day_str]["ri"] += hours
            elif record.line_item_type == "SavingsPlanCoveredUsage":
                daily_coverage[key][day_str]["sp"] += hours
            else:
                daily_coverage[key][day_str]["od"] += hours

        results = []
        target_rate = float(target_coverage_pct) / 100.0

        for key, day_hours in daily_usage.items():
            service, region, instance_type, platform, tenancy = key
            hours_list = list(day_hours.values())

            if not hours_list:
                continue

            arr = np.array(hours_list)
            mean_val = float(np.mean(arr))
            stddev_val = float(np.std(arr))

            if mean_val < 1:
                stability_score = 0.0
            else:
                stability_score = max(0.0, 1.0 - (stddev_val / mean_val))

            total_hours = float(np.sum(arr))

            # Coverage 집계
            cov_data = daily_coverage[key]
            ri_hours = sum(d["ri"] for d in cov_data.values())
            sp_hours = sum(d["sp"] for d in cov_data.values())
            od_hours = sum(d["od"] for d in cov_data.values())
            coverage_rate = (ri_hours + sp_hours) / total_hours if total_hours > 0 else 0.0
            coverage_gap = max(0.0, target_rate - coverage_rate)

            results.append({
                "service": service,
                "region": region,
                "instance_type": instance_type,
                "platform": platform,
                "tenancy": tenancy,
                "usage_summary": {
                    "total_ondemand_hours": round(total_hours, 1),
                    "daily_avg_hours": round(mean_val, 2),
                    "daily_p10_hours": round(float(np.percentile(arr, 10)), 2),
                    "daily_p50_hours": round(float(np.percentile(arr, 50)), 2),
                    "daily_p90_hours": round(float(np.percentile(arr, 90)), 2),
                    "stability_score": round(stability_score, 4),
                    "zero_usage_days": int(np.sum(arr == 0)),
                },
                "current_coverage": {
                    "ri_covered_hours": round(ri_hours, 1),
                    "sp_covered_hours": round(sp_hours, 1),
                    "ondemand_hours": round(od_hours, 1),
                    "coverage_rate": round(coverage_rate, 4),
                },
                "coverage_gap": round(coverage_gap, 4),
            })

        # 총 사용시간 기준 내림차순 정렬
        results.sort(key=lambda x: -x["usage_summary"]["total_ondemand_hours"])
        return results

    def calculate_coverage(
        self,
        cur_data: NormalizedCURData,
        supplementary: SupplementaryData | None
    ) -> dict[str, ServiceCoverage]:
        """Calculate Reserved Instance and Savings Plans coverage by service.
        
        마지막 한달(end_date 기준 30일) 데이터만 사용하여 Coverage를 계산한다.
        """
        from datetime import timedelta

        # 마지막 한달 기준 필터링 (end_date 기준 30일 이내)
        cutoff_date = cur_data.end_date - timedelta(days=30)

        # Group records by service, filtering to RI/SP eligible services only
        service_data: dict[str, list] = defaultdict(list)
        for record in cur_data.records:
            if record.product_code in self.RI_SP_ELIGIBLE_SERVICES:
                # 마지막 한달 데이터만 포함
                if record.usage_start_date.date() >= cutoff_date:
                    service_data[record.product_code].append(record)
        
        coverage_results = {}
        
        for service, records in service_data.items():
            # Calculate costs by coverage type
            total_cost = Decimal("0")
            ri_covered_cost = Decimal("0")
            sp_covered_cost = Decimal("0")
            on_demand_cost = Decimal("0")
            
            # Track by instance family
            family_costs: dict[str, dict[str, Decimal]] = defaultdict(
                lambda: {
                    "total": Decimal("0"),
                    "ri": Decimal("0"),
                    "sp": Decimal("0"),
                    "od": Decimal("0"),
                }
            )
            # 대표 instance_type / OS / tenancy 추적 (가장 비용이 큰 값)
            family_profile: dict[str, dict] = defaultdict(
                lambda: {"instance_type": None, "os": None, "tenancy": None, "max_cost": Decimal("0")}
            )
            
            for record in records:
                cost = record.unblended_cost
                
                # Serverless 사용량은 별도 "serverless" family로 집계
                is_serverless = record.is_serverless
                
                # instance_family가 없는 레코드(EBS, DataTransfer 등)는 breakdown에서 제외
                # Serverless는 "serverless" 특수 family로 별도 집계
                family = record.instance_family
                if is_serverless:
                    family = "serverless"
                elif not family or family == "unknown":
                    # EBS, DataTransfer, NatGateway 등 비-인스턴스 비용
                    # RI/SP 대상이 아니므로 coverage 계산(total_cost 분모)에서 제외
                    continue

                # 대표 프로파일 업데이트 (비용이 가장 큰 레코드 기준, serverless 제외)
                if not is_serverless and cost > family_profile[family]["max_cost"] and record.instance_type:
                    family_profile[family]["instance_type"] = record.instance_type
                    family_profile[family]["os"] = record.operating_system
                    family_profile[family]["tenancy"] = record.tenancy
                    family_profile[family]["max_cost"] = cost
                
                # Classify by line item type
                # EffectiveCost 사용: All Upfront RI/SP에서도 선불 상각 포함된 공정한 비용 비교
                if record.line_item_type == "DiscountedUsage":
                    # Reserved Instance usage — EffectiveCost 우선 사용
                    effective = record.ri_effective_cost or cost
                    total_cost += effective
                    ri_covered_cost += effective
                    family_costs[family]["total"] += effective
                    family_costs[family]["ri"] += effective
                elif record.line_item_type == "SavingsPlanCoveredUsage":
                    # Savings Plan usage — EffectiveCost 우선 사용
                    effective = record.sp_effective_cost or cost
                    total_cost += effective
                    sp_covered_cost += effective
                    family_costs[family]["total"] += effective
                    family_costs[family]["sp"] += effective
                elif record.line_item_type in ("SavingsPlanRecurringFee", "RIFee"):
                    # SP/RI 약정 비용 항목 - coverage total에 포함하지 않음
                    pass
                else:
                    # On-Demand usage
                    total_cost += cost
                    on_demand_cost += cost
                    family_costs[family]["total"] += cost
                    family_costs[family]["od"] += cost
            
            # Calculate coverage percentages
            if total_cost > 0:
                ri_coverage_pct = (ri_covered_cost / total_cost) * Decimal("100")
                sp_coverage_pct = (sp_covered_cost / total_cost) * Decimal("100")
                total_coverage_pct = ((ri_covered_cost + sp_covered_cost) / total_cost) * Decimal("100")
            else:
                ri_coverage_pct = Decimal("0")
                sp_coverage_pct = Decimal("0")
                total_coverage_pct = Decimal("0")
            
            # Build family breakdown
            breakdown_by_family = {}
            for family, costs in family_costs.items():
                family_total = costs["total"]
                if family_total > 0:
                    family_coverage_pct = (
                        (costs["ri"] + costs["sp"]) / family_total
                    ) * Decimal("100")
                else:
                    family_coverage_pct = Decimal("0")
                
                profile = family_profile.get(family, {})
                breakdown_by_family[family] = FamilyCoverage(
                    instance_family=family,
                    total_cost=family_total,
                    ri_covered_cost=costs["ri"],
                    sp_covered_cost=costs["sp"],
                    on_demand_cost=costs["od"],
                    coverage_pct=family_coverage_pct,
                    representative_instance_type=profile.get("instance_type"),
                    representative_os=profile.get("os"),
                    representative_tenancy=profile.get("tenancy"),
                )
            
            coverage_results[service] = ServiceCoverage(
                service=service,
                total_cost=total_cost,
                ri_covered_cost=ri_covered_cost,
                sp_covered_cost=sp_covered_cost,
                on_demand_cost=on_demand_cost,
                ri_coverage_pct=ri_coverage_pct,
                sp_coverage_pct=sp_coverage_pct,
                total_coverage_pct=total_coverage_pct,
                breakdown_by_family=breakdown_by_family,
            )
        
        return coverage_results
    
    def calculate_utilization(
        self,
        cur_data: NormalizedCURData,
        supplementary: SupplementaryData | None
    ) -> dict[str, ServiceUtilization]:
        """Calculate utilization of existing Reserved Instances and Savings Plans.
        
        CUR 네이티브 필드를 우선 사용:
        - RI unused: reservation/UnusedRecurringFee + reservation/UnusedAmortizedUpfrontFeeForBillingPeriod
        - SP unused: savingsPlan/TotalCommitmentToDate - savingsPlan/UsedCommitment
        
        네이티브 필드가 없으면 RIFee vs DiscountedUsage 비교로 fallback.
        """
        from datetime import timedelta

        cutoff_date = cur_data.end_date - timedelta(days=30)

        # 서비스별 집계
        # CUR 네이티브 unused 필드 (RIFee/SavingsPlanRecurringFee 행에서)
        service_ri_unused_native: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        service_sp_unused_native: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        ri_has_native: dict[str, bool] = defaultdict(bool)
        sp_has_native: dict[str, bool] = defaultdict(bool)

        # Fallback용: fee vs used 비교
        service_ri_fee: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        service_ri_used: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        service_sp_fee: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        service_sp_used: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

        # SP commitment 필드 (SavingsPlanRecurringFee 행)
        service_sp_total_commitment: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        service_sp_used_commitment: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

        for record in cur_data.records:
            if record.product_code not in self.RI_SP_ELIGIBLE_SERVICES:
                continue
            if record.usage_start_date.date() < cutoff_date:
                continue

            svc = record.product_code
            cost = record.unblended_cost

            if record.line_item_type == "RIFee":
                service_ri_fee[svc] += cost
                # 네이티브 unused 필드 추출
                unused_recurring = record.ri_unused_recurring_fee or Decimal("0")
                unused_amortized = record.ri_unused_amortized_upfront_fee or Decimal("0")
                if record.ri_unused_recurring_fee is not None or record.ri_unused_amortized_upfront_fee is not None:
                    ri_has_native[svc] = True
                    service_ri_unused_native[svc] += unused_recurring + unused_amortized

            elif record.line_item_type == "DiscountedUsage":
                service_ri_used[svc] += (record.ri_effective_cost or cost)

            elif record.line_item_type == "SavingsPlanRecurringFee":
                service_sp_fee[svc] += cost
                # 네이티브 commitment 필드 추출
                if record.sp_total_commitment_to_date is not None and record.sp_used_commitment is not None:
                    sp_has_native[svc] = True
                    service_sp_total_commitment[svc] += record.sp_total_commitment_to_date
                    service_sp_used_commitment[svc] += record.sp_used_commitment

            elif record.line_item_type == "SavingsPlanCoveredUsage":
                service_sp_used[svc] += (record.sp_effective_cost or cost)

        # supplementary 보완
        if supplementary and supplementary.existing_commitments:
            commitment_usage: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
            for record in cur_data.records:
                if record.usage_start_date.date() < cutoff_date:
                    continue
                if record.reservation_arn:
                    commitment_usage[record.reservation_arn] += (record.ri_effective_cost or record.unblended_cost)
                elif record.savings_plan_arn:
                    commitment_usage[record.savings_plan_arn] += (record.sp_effective_cost or record.unblended_cost)

            for commitment in supplementary.existing_commitments:
                svc = commitment.service
                used = commitment_usage.get(commitment.arn, Decimal("0"))
                # Compute SP는 여러 서비스에 걸쳐 적용되므로 개별 서비스에 배분하지 않음
                # CUR의 ComputeSavingsPlans product_code로 별도 집계됨
                if commitment.commitment_type in (
                    CommitmentType.COMPUTE_SP,
                    CommitmentType.EC2_INSTANCE_SP,
                    CommitmentType.SAGEMAKER_SP,
                    CommitmentType.DATABASE_SP,
                ):
                    continue
                if commitment.commitment_type.value.endswith("_ri"):
                    if service_ri_fee[svc] == 0:
                        service_ri_fee[svc] += commitment.monthly_cost
                    service_ri_used[svc] = max(service_ri_used[svc], used)
                else:
                    if service_sp_fee[svc] == 0:
                        service_sp_fee[svc] += commitment.monthly_cost
                    service_sp_used[svc] = max(service_sp_used[svc], used)

        # 모든 서비스 합집합
        all_services = set(service_ri_fee.keys()) | set(service_sp_fee.keys()) | \
                       set(service_ri_used.keys()) | set(service_sp_used.keys())
        for record in cur_data.records:
            if record.product_code in self.RI_SP_ELIGIBLE_SERVICES:
                all_services.add(record.product_code)

        utilization_results = {}
        for svc in all_services:
            ri_fee = service_ri_fee[svc]
            ri_used = service_ri_used[svc]
            sp_fee = service_sp_fee[svc]
            sp_used = service_sp_used[svc]

            # ── RI Utilization & Unused ──
            if ri_has_native.get(svc):
                # CUR 네이티브 필드 사용 (All Upfront 포함 정확한 값)
                ri_unused_cost = service_ri_unused_native[svc]
                # utilization: fee 중 unused 비율로 역산
                if ri_fee > 0:
                    ri_utilization_pct = max(
                        Decimal("0"),
                        min((Decimal("1") - ri_unused_cost / ri_fee) * Decimal("100"), Decimal("100"))
                    ) if ri_fee > ri_unused_cost else Decimal("0")
                elif ri_used > 0:
                    ri_utilization_pct = Decimal("100")
                else:
                    ri_utilization_pct = Decimal("0")
            elif ri_fee > 0:
                # Fallback: fee vs used 비교
                ri_utilization_pct = min((ri_used / ri_fee) * Decimal("100"), Decimal("100"))
                ri_unused_cost = max(ri_fee - ri_used, Decimal("0"))
            elif ri_used > 0:
                ri_utilization_pct = Decimal("100")
                ri_unused_cost = Decimal("0")
            else:
                ri_utilization_pct = Decimal("0")
                ri_unused_cost = Decimal("0")

            # ── SP Utilization & Unused ──
            if sp_has_native.get(svc):
                # CUR 네이티브: TotalCommitmentToDate - UsedCommitment
                total_commit = service_sp_total_commitment[svc]
                used_commit = service_sp_used_commitment[svc]
                sp_unused_cost = max(total_commit - used_commit, Decimal("0"))
                if total_commit > 0:
                    sp_utilization_pct = min(
                        (used_commit / total_commit) * Decimal("100"), Decimal("100")
                    )
                elif sp_used > 0:
                    sp_utilization_pct = Decimal("100")
                else:
                    sp_utilization_pct = Decimal("0")
            elif sp_fee > 0:
                sp_utilization_pct = min((sp_used / sp_fee) * Decimal("100"), Decimal("100"))
                sp_unused_cost = max(sp_fee - sp_used, Decimal("0"))
            elif sp_used > 0:
                sp_utilization_pct = Decimal("100")
                sp_unused_cost = Decimal("0")
            else:
                sp_utilization_pct = Decimal("0")
                sp_unused_cost = Decimal("0")

            utilization_results[svc] = ServiceUtilization(
                service=svc,
                ri_utilization_pct=ri_utilization_pct,
                sp_utilization_pct=sp_utilization_pct,
                ri_unused_cost=ri_unused_cost,
                sp_unused_cost=sp_unused_cost,
            )

        return utilization_results
    
    def get_usage_breakdown(
        self,
        cur_data: NormalizedCURData
    ) -> dict[str, UsageBreakdown]:
        """Classify service usage by On-Demand, RI, and SP.
        
        Args:
            cur_data: Normalized CUR data
            
        Returns:
            Dictionary mapping service name to UsageBreakdown
        """
        breakdowns: dict[str, UsageBreakdown] = {}
        
        for record in cur_data.records:
            service = record.product_code
            
            # Only include RI/SP eligible services
            if service not in self.RI_SP_ELIGIBLE_SERVICES:
                continue
            
            # 비-인스턴스 비용(EBS, DataTransfer 등) 제외 — RI/SP 대상 아님
            # Serverless는 포함 (SP 대상)
            if not record.is_serverless:
                family = record.instance_family
                if not family or family == "unknown":
                    continue
            
            if service not in breakdowns:
                breakdowns[service] = UsageBreakdown(service)
            
            breakdown = breakdowns[service]
            cost = record.unblended_cost
            
            # Classify by line item type
            # EffectiveCost 사용: All Upfront RI/SP에서도 공정한 비용 비교
            if record.line_item_type == "DiscountedUsage":
                effective = record.ri_effective_cost or cost
                breakdown.total_cost += effective
                breakdown.ri_covered_cost += effective
            elif record.line_item_type == "SavingsPlanCoveredUsage":
                effective = record.sp_effective_cost or cost
                breakdown.total_cost += effective
                breakdown.sp_covered_cost += effective
            elif record.line_item_type in ("SavingsPlanRecurringFee", "RIFee"):
                # 약정 비용 항목 제외
                pass
            else:
                breakdown.total_cost += cost
                breakdown.on_demand_cost += cost
        
        return breakdowns
