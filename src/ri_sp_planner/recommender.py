"""Plan recommendation logic for Reserved Instances & Savings Plans."""

import logging
from collections import defaultdict
from datetime import date
from decimal import Decimal

logger = logging.getLogger(__name__)

from .models import (
    AnalysisResult,
    CommitmentTerm,
    CommitmentType,
    ComparisonTable,
    NormalizedCURData,
    PaymentOption,
    PlanCoverageResult,
    PurchaseItem,
    PurchasePlan,
    PurchaseStrategy,
    UserPreferences,
    CONVERTIBLE_RI_SERVICES,
    STANDARD_RI_SERVICES,
    COMPUTE_SP_SERVICES,
    EC2_INSTANCE_SP_SERVICES,
    DATABASE_SP_SERVICES,
    SAGEMAKER_SP_SERVICES,
    REDSHIFT_SERVERLESS_RESERVATION_SERVICES,
    get_applicable_commitment_types,
    is_size_flexible,
    get_smallest_instance_in_family,
    get_normalization_factor,
)
from .pricing import PricingEngine
from .ai_advisor import BedrockAIAdvisor


class PlanRecommender:
    """
    Generates and compares purchase plan recommendations.
    
    This component creates multiple purchase plan strategies:
    - Flexibility plan: Convertible RI + Compute Savings Plans
    - Cost-optimized plan: Standard RI + EC2 Instance Savings Plans
    - Balanced plan: Mix of flexibility and cost optimization
    
    Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10
    """

    def __init__(self):
        self._pricing = PricingEngine()
        self._ai = BedrockAIAdvisor()

    @property
    def ai_available(self) -> bool:
        return self._ai.available

    @property
    def ai_model_id(self) -> str:
        return self._ai.model_id

    @property
    def pricing_used_fallback(self) -> bool:
        """Pricing API 대신 정적 fallback 할인율을 사용했는지 여부."""
        # recommender 자체 pricing + ai_advisor 내부 pricing 모두 체크
        ai_fallback = getattr(self._ai, '_pricing_engine', None)
        if ai_fallback and ai_fallback.used_fallback:
            return True
        return self._pricing.used_fallback

    # ── 절감액 계산 헬퍼 ────────────────────────────────────────────────

    def _calc_savings(
        self,
        analysis: AnalysisResult,
        items: list[PurchaseItem],
    ) -> tuple[Decimal, Decimal, Decimal]:
        """실제 할인율을 적용해 연간 절감액, 절감률, Unused 비용을 계산한다."""
        total_od_annual = sum(
            cov.on_demand_cost * 12
            for cov in analysis.coverage.values()
            if cov is not None
        )

        # 각 항목의 monthly_savings를 직접 합산 (중복 계산 방지)
        total_savings = sum(
            (item.monthly_savings or Decimal("0")) * 12
            for item in items
        )

        savings_pct = (
            (total_savings / total_od_annual * 100)
            if total_od_annual > 0
            else Decimal("0")
        )
        return total_savings, min(savings_pct, Decimal("100")), Decimal("0")

    def _build_service_profile(self, analysis: AnalysisResult) -> dict[str, dict]:
        """
        CUR coverage 데이터에서 서비스별 대표 instance_type / OS / tenancy를 추출한다.
        가장 On-Demand 비용이 큰 instance family의 프로파일을 사용한다.
        """
        profiles: dict[str, dict] = {}

        for svc, cov in analysis.coverage.items():
            if cov is None:
                continue

            best_family_cov = None
            best_cost = Decimal("0")
            for fc in cov.breakdown_by_family.values():
                if fc.on_demand_cost > best_cost and fc.representative_instance_type:
                    best_cost = fc.on_demand_cost
                    best_family_cov = fc

            if best_family_cov:
                profiles[svc] = {
                    "instance_type": best_family_cov.representative_instance_type,
                    "os": best_family_cov.representative_os or "Linux",
                    "tenancy": best_family_cov.representative_tenancy or "Shared",
                }
            else:
                # instance_type 정보 없으면 family 이름으로 추정
                best_family = None
                best_cost = Decimal("0")
                for fam, fc in cov.breakdown_by_family.items():
                    if fc.total_cost > best_cost and fam not in ("unknown", ""):
                        best_cost = fc.total_cost
                        best_family = fam
                profiles[svc] = {
                    "instance_type": f"{best_family}.xlarge" if best_family else None,
                    "os": "Linux",
                    "tenancy": "Shared",
                }

        return profiles

    def _build_detailed_profiles(self, analysis: AnalysisResult) -> dict[str, list[dict]]:
        """
        서비스별로 OS/tenancy/instance_family 조합을 분리해서 반환한다.
        RI는 OS/tenancy/family별로 별도 구매가 필요하므로 세분화한다.

        Size flexibility는 EC2 Regional RI (Linux, Shared, non-GPU)에만 적용.
        OpenSearch, RDS 등 non-EC2 서비스는 size flexibility 없음 → 실제 instance type 사용.
        """
        # EC2만 size flexibility 지원
        SIZE_FLEX_SERVICES = {"AmazonEC2"}

        result: dict[str, list[dict]] = {}

        for svc, cov in analysis.coverage.items():
            if cov is None:
                continue
            groups: list[dict] = []
            for fc in cov.breakdown_by_family.values():
                if fc.on_demand_cost <= 0:
                    continue
                family = fc.instance_family
                os_val = fc.representative_os or "Linux"
                tenancy_val = fc.representative_tenancy or "Shared"
                inst_type = fc.representative_instance_type

                # Size flexibility: EC2만, 그리고 Linux/Shared/non-GPU 조건 충족 시
                commitment_type_for_check = CommitmentType.STANDARD_RI
                size_flex = (
                    svc in SIZE_FLEX_SERVICES
                    and is_size_flexible(
                        commitment_type_for_check, family, os_val, tenancy_val,
                        pricing_engine=self._pricing,
                    )
                )

                if family == "serverless":
                    # Serverless: instance_type 없음, size flexibility 없음
                    groups.append({
                        "family": "serverless",
                        "os": None,
                        "tenancy": None,
                        "od_cost": fc.on_demand_cost,
                        "instance_type": None,
                        "size_flexible": False,
                        "quantity": 1,
                        "norm_factor": Decimal("1"),
                        "is_serverless": True,
                    })
                elif size_flex and family and family not in ("unknown", ""):
                    smallest = get_smallest_instance_in_family(family)
                    norm = get_normalization_factor(inst_type) if inst_type else Decimal("4")
                    smallest_norm = get_normalization_factor(smallest)
                    quantity = max(1, int((norm / smallest_norm).to_integral_value()))
                    groups.append({
                        "family": family,
                        "os": os_val,
                        "tenancy": tenancy_val,
                        "od_cost": fc.on_demand_cost,
                        "instance_type": smallest,  # 최소 size
                        "size_flexible": True,
                        "quantity": quantity,
                        "norm_factor": norm,
                        "is_serverless": False,
                    })
                else:
                    # non-EC2 또는 size flex 미지원: 실제 instance type 그대로 사용
                    groups.append({
                        "family": family,
                        "os": os_val,
                        "tenancy": tenancy_val,
                        "od_cost": fc.on_demand_cost,
                        "instance_type": inst_type,  # 실제 instance type
                        "size_flexible": False,
                        "quantity": 1,
                        "norm_factor": get_normalization_factor(inst_type) if inst_type else Decimal("4"),
                        "is_serverless": False,
                    })
            if groups:
                result[svc] = groups

        return result

    def _make_items(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        commitment_type_fn,
    ) -> tuple[list[PurchaseItem], list[PlanCoverageResult]]:
        """
        서비스별 OS/tenancy/family 조합으로 구매 항목을 생성한다.
        commitment_type_fn(service, strategy) -> CommitmentType | None
        """
        items: list[PurchaseItem] = []
        coverage_results: list[PlanCoverageResult] = []
        seen_services: set[str] = set()

        detailed = self._build_detailed_profiles(analysis)

        for svc, cov in analysis.coverage.items():
            if cov is None:
                continue
            current_coverage = cov.total_coverage_pct
            target_coverage = preferences.target_coverage_pct
            if current_coverage >= target_coverage:
                continue

            commitment_type = commitment_type_fn(svc, preferences.strategy)
            if commitment_type is None:
                continue

            term = preferences.term_preference or CommitmentTerm.ONE_YEAR
            payment = preferences.payment_preference or PaymentOption.PARTIAL_UPFRONT
            # Redshift Serverless Reservation: 1yr only, No/All Upfront만 지원 (Partial Upfront 없음)
            if commitment_type == CommitmentType.REDSHIFT_SERVERLESS_RESERVATION:
                term = CommitmentTerm.ONE_YEAR
                if payment == PaymentOption.PARTIAL_UPFRONT:
                    payment = PaymentOption.NO_UPFRONT
            purchase_date = self._determine_purchase_date(svc, analysis.timeline)
            region = preferences.target_regions[0] if preferences.target_regions else "us-east-1"

            # gap_ratio 적용하지 않음 — 전체 OD 비용을 후보로 AI에게 전달
            # 단, 이미 target 이상 커버된 family는 제외
            # AI가 target coverage를 고려하여 직접 수량/금액을 결정
            groups = detailed.get(svc, [])

            # family별 현재 coverage 조회
            svc_breakdown = cov.breakdown_by_family if cov else {}

            if groups and commitment_type in (
                CommitmentType.STANDARD_RI, CommitmentType.CONVERTIBLE_RI
            ):                # RI: OS/tenancy/family별로 별도 항목 생성
                for grp in groups:
                    grp_od_monthly = grp["od_cost"]  # family 전체 OD 비용
                    if grp_od_monthly <= 0:
                        continue

                    # 이미 target 이상 커버된 family는 후보에서 제외
                    fam = grp["family"]
                    fam_cov = svc_breakdown.get(fam)
                    if fam_cov and fam_cov.coverage_pct >= target_coverage:
                        continue

                    # Serverless family는 Serverless Reservation으로 처리
                    actual_commitment_type = commitment_type
                    grp_term = term
                    grp_payment = payment
                    if grp.get("is_serverless") and svc in REDSHIFT_SERVERLESS_RESERVATION_SERVICES:
                        actual_commitment_type = CommitmentType.REDSHIFT_SERVERLESS_RESERVATION
                        grp_term = CommitmentTerm.ONE_YEAR
                        grp_payment = payment if payment != PaymentOption.PARTIAL_UPFRONT else PaymentOption.NO_UPFRONT

                    # size_flex는 _build_detailed_profiles에서 이미 서비스별로 올바르게 판단됨
                    size_flex = grp["size_flexible"]
                    inst_type = grp["instance_type"]

                    discount = self._pricing.get_discount_rate(
                        service=svc,
                        commitment_type=actual_commitment_type.value,
                        term=grp_term.value,
                        payment_option=grp_payment.value,
                        instance_type=inst_type,
                        os=grp["os"],
                        tenancy=grp["tenancy"],
                        region=region,
                    )
                    # RI 구매 비용 = 커버할 On-Demand × (1 - 할인율)
                    monthly_cost = grp_od_monthly * (Decimal("1") - discount)
                    monthly_savings = grp_od_monthly * discount

                    item = PurchaseItem(
                        service=svc,
                        instance_family=grp["family"] if not grp.get("is_serverless") else None,
                        commitment_type=actual_commitment_type,
                        term=grp_term,
                        payment_option=grp_payment,
                        quantity=grp["quantity"],
                        hourly_commitment=monthly_cost / Decimal("730"),
                        monthly_cost=monthly_cost,
                        purchase_month=purchase_date,
                        region=region,
                        instance_type=inst_type,
                        operating_system=grp["os"],
                        tenancy=grp["tenancy"],
                        size_flexible=size_flex,
                        normalized_units=grp["norm_factor"] * grp["quantity"],
                        discount_rate=discount,
                        monthly_savings=monthly_savings,
                    )
                    items.append(item)
            else:
                # SP: 서비스 단위로 하나의 항목 (hourly commitment 기준)
                od_monthly = cov.on_demand_cost  # 서비스 전체 OD 비용
                if od_monthly <= 0:
                    continue
                # 서비스 전체가 이미 target 이상이면 제외 (위에서 체크하지만 안전장치)

                profile = (groups[0] if groups else {})
                discount = self._pricing.get_discount_rate(
                    service=svc,
                    commitment_type=commitment_type.value,
                    term=term.value,
                    payment_option=payment.value,
                    instance_type=profile.get("instance_type"),
                    os=profile.get("os", "Linux"),
                    tenancy=profile.get("tenancy", "Shared"),
                    region=region,
                )
                # SP 구매 비용 = 커버할 On-Demand × (1 - 할인율)
                monthly_cost = od_monthly * (Decimal("1") - discount)
                monthly_savings = od_monthly * discount

                item = PurchaseItem(
                    service=svc,
                    instance_family=None,
                    commitment_type=commitment_type,
                    term=term,
                    payment_option=payment,
                    quantity=1,
                    hourly_commitment=monthly_cost / Decimal("730"),
                    monthly_cost=monthly_cost,
                    purchase_month=purchase_date,
                    region=region,
                    instance_type=None,
                    operating_system=None,
                    tenancy=None,
                    size_flexible=False,
                    discount_rate=discount,
                    monthly_savings=monthly_savings,
                )
                items.append(item)

            seen_services.add(svc)
            coverage_results.append(PlanCoverageResult(
                service=svc,
                current_coverage_pct=current_coverage,
                projected_coverage_pct=min(target_coverage, Decimal("100")),
                unused_commitment_cost=Decimal("0"),
            ))

        # 만료 예정 항목 갱신 (향후 만료 예정만, 이미 만료된 항목 제외)
        for exp in analysis.timeline.commitments:
            if exp.days_until_expiry <= 0:
                continue  # 이미 만료됨
            svc = exp.commitment.service
            if svc in seen_services:
                continue
            commitment_type = commitment_type_fn(svc, preferences.strategy)
            if commitment_type is None:
                continue
            term = preferences.term_preference or CommitmentTerm.ONE_YEAR
            payment = preferences.payment_preference or PaymentOption.PARTIAL_UPFRONT
            purchase_date = exp.commitment.end_date.strftime("%Y-%m-%d")
            region = exp.commitment.region
            if preferences.target_regions and region not in preferences.target_regions:
                region = preferences.target_regions[0]

            size_flex = is_size_flexible(
                commitment_type,
                exp.commitment.instance_family,
                None, None,
                pricing_engine=self._pricing,
            )
            inst_type = (
                get_smallest_instance_in_family(exp.commitment.instance_family)
                if size_flex and exp.commitment.instance_family
                else None
            )

            item = PurchaseItem(
                service=svc,
                instance_family=exp.commitment.instance_family,
                commitment_type=commitment_type,
                term=term,
                payment_option=payment,
                quantity=1,
                hourly_commitment=exp.commitment.hourly_commitment,
                monthly_cost=exp.commitment.monthly_cost,
                purchase_month=purchase_date,
                region=region,
                instance_type=inst_type,
                size_flexible=size_flex,
            )
            items.append(item)

        return items, coverage_results

    def _calc_coverage_results(
        self,
        analysis: AnalysisResult,
        items: list[PurchaseItem],
    ) -> list[PlanCoverageResult]:
        """
        AWS 적용 우선순위에 따라 서비스별 예상 Coverage를 계산한다.

        적용 순서 (https://docs.aws.amazon.com/savingsplans/latest/userguide/sp-applying.html):
        1. Reserved Instances (Standard RI → Convertible RI)
        2. EC2 Instance Savings Plans
        3. Database / SageMaker Savings Plans
        4. Compute Savings Plans (가장 넓은 범위, 마지막 적용)

        각 항목의 covered_od = monthly_cost + monthly_savings (= 원래 OD 가격)
        이미 커버된 OD에는 중복 적용하지 않음.
        """
        from .models import CommitmentType

        # 적용 우선순위 정의
        PRIORITY = {
            CommitmentType.STANDARD_RI: 1,
            CommitmentType.CONVERTIBLE_RI: 2,
            CommitmentType.REDSHIFT_SERVERLESS_RESERVATION: 3,
            CommitmentType.EC2_INSTANCE_SP: 4,
            CommitmentType.DATABASE_SP: 5,
            CommitmentType.SAGEMAKER_SP: 6,
            CommitmentType.COMPUTE_SP: 7,  # 가장 마지막
        }

        # Compute SP가 적용 가능한 서비스
        COMPUTE_SP_SERVICES = {"AmazonEC2", "AmazonECS", "AmazonEKS", "AWSLambda"}

        # 서비스+family별 남은 OD 비용 추적
        remaining_od: dict[str, dict[str, Decimal]] = {}
        for svc, cov in analysis.coverage.items():
            remaining_od[svc] = {}
            for fam, fc in cov.breakdown_by_family.items():
                remaining_od[svc][fam] = fc.on_demand_cost

        # 서비스별 추가 커버 비용 추적
        service_additional_covered: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        family_additional_covered: dict[tuple, Decimal] = defaultdict(lambda: Decimal("0"))

        # 항목을 우선순위로 정렬
        sorted_items = sorted(items, key=lambda i: PRIORITY.get(i.commitment_type, 99))

        for item in sorted_items:
            covered_od = (item.monthly_cost or Decimal("0")) + (item.monthly_savings or Decimal("0"))
            if covered_od <= 0:
                continue

            svc = item.service
            fam = item.instance_family
            # instance_family가 없으면 instance_type에서 추출 (AI가 누락할 수 있음)
            if not fam and item.instance_type and "." in item.instance_type:
                fam = item.instance_type.split(".")[0]

            logger.info(
                f"[coverage_calc] svc={svc} fam={fam} type={item.instance_type} "
                f"ct={item.commitment_type.value} cost={item.monthly_cost} "
                f"savings={item.monthly_savings} covered_od={covered_od}"
            )

            # Compute SP: 여러 서비스에 걸쳐 적용
            # AWS 공식: "highest savings percentage first" 순서로 적용
            if item.commitment_type == CommitmentType.COMPUTE_SP:
                budget = covered_od
                eligible = []
                for s in COMPUTE_SP_SERVICES:
                    if s in remaining_od:
                        for f, od_left in remaining_od[s].items():
                            if od_left > 0:
                                # family별 Compute SP 할인율 조회
                                rep_type = None
                                cov = analysis.coverage.get(s)
                                if cov and f in cov.breakdown_by_family:
                                    rep_type = cov.breakdown_by_family[f].representative_instance_type
                                sp_discount = self._pricing.get_discount_rate(
                                    service=s,
                                    commitment_type="compute_sp",
                                    term=item.term.value,
                                    payment_option=item.payment_option.value,
                                    instance_type=rep_type,
                                    os="Linux",
                                    tenancy="Shared",
                                    region=item.region,
                                )
                                eligible.append((s, f, od_left, sp_discount))
                # 할인율 높은 순서로 정렬 (같으면 OD 큰 순서)
                eligible.sort(key=lambda x: (-x[3], -x[2]))

                for s, f, od_left, _disc in eligible:
                    if budget <= 0:
                        break
                    applied = min(budget, od_left)
                    remaining_od[s][f] -= applied
                    service_additional_covered[s] += applied
                    family_additional_covered[(s, f)] += applied
                    budget -= applied
                continue

            # RI / 서비스별 SP: 특정 서비스+family에 적용
            if fam and svc in remaining_od and fam in remaining_od[svc]:
                od_left = remaining_od[svc][fam]
                applied = min(covered_od, od_left)
                remaining_od[svc][fam] -= applied
                service_additional_covered[svc] += applied
                family_additional_covered[(svc, fam)] += applied
            elif svc in remaining_od:
                # family 없는 SP (서비스 단위) — 남은 OD가 큰 family부터
                budget = covered_od
                families = sorted(remaining_od[svc].items(), key=lambda x: -x[1])
                for f, od_left in families:
                    if budget <= 0:
                        break
                    applied = min(budget, od_left)
                    remaining_od[svc][f] -= applied
                    service_additional_covered[svc] += applied
                    family_additional_covered[(svc, f)] += applied
                    budget -= applied

        # 결과 생성
        results = []
        for svc in set(i.service for i in items):
            cov = analysis.coverage.get(svc)
            if cov is None or cov.total_cost == 0:
                continue

            current_pct = cov.total_coverage_pct
            total_cost = cov.total_cost
            additional = service_additional_covered.get(svc, Decimal("0"))

            # total_cost 대비 추가 coverage % (od_cost가 아님!)
            if total_cost > 0:
                additional_pct = (additional / total_cost) * Decimal("100")
            else:
                additional_pct = Decimal("0")

            projected_pct = current_pct + additional_pct

            results.append(PlanCoverageResult(
                service=svc,
                current_coverage_pct=current_pct,
                projected_coverage_pct=projected_pct,
                unused_commitment_cost=Decimal("0"),
            ))

        # family별 결과를 반환 (각 플랜별로 독립적으로 사용)
        self._last_family_additional_covered = dict(family_additional_covered)

        return results, dict(family_additional_covered)

    def create_flexibility_plan(
        self, analysis: AnalysisResult, preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> PurchasePlan:
        """Convertible RI + Compute/Database SP 중심의 유연성 플랜. AI가 직접 생성."""
        items, ai_reasoning = self._ai.recommend_flexibility_plan(
            analysis, preferences,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )

        purchase_timeline: dict[str, list[PurchaseItem]] = {}
        for item in items:
            purchase_timeline.setdefault(item.purchase_month, []).append(item)

        total_annual_cost = sum(i.monthly_cost * 12 for i in items)
        total_savings, savings_pct, unused_cost = self._calc_savings(analysis, items)
        coverage_results, fam_cov = self._calc_coverage_results(analysis, items)
        plan = PurchasePlan(
            plan_name="Flexibility Plan",
            plan_description=f"Convertible RI + Compute/Database SP — 유연성 최우선\n\n💡 AI: {ai_reasoning}",
            items=items,
            coverage_results=coverage_results,
            total_annual_cost=total_annual_cost,
            total_annual_savings=total_savings,
            savings_vs_on_demand_pct=savings_pct,
            total_unused_commitment_cost=unused_cost,
            monthly_purchase_timeline=purchase_timeline,
        )
        plan._family_coverage = fam_cov
        return plan

    def create_cost_optimized_plan(
        self, analysis: AnalysisResult, preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> PurchasePlan:
        """Standard RI + EC2 Instance/Database SP 중심의 비용 최적화 플랜. AI가 직접 생성."""
        # 비용 최적화 기본값: 3년, All Upfront (사용자가 지정 안 했을 때)
        cost_prefs = UserPreferences(
            strategy=preferences.strategy,
            target_coverage_pct=preferences.target_coverage_pct,
            term_preference=preferences.term_preference or CommitmentTerm.THREE_YEAR,
            payment_preference=preferences.payment_preference or PaymentOption.ALL_UPFRONT,
            target_regions=preferences.target_regions,
        )
        items, ai_reasoning = self._ai.recommend_cost_optimized_plan(
            analysis, cost_prefs,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )

        purchase_timeline: dict[str, list[PurchaseItem]] = {}
        for item in items:
            purchase_timeline.setdefault(item.purchase_month, []).append(item)

        total_annual_cost = sum(i.monthly_cost * 12 for i in items)
        total_savings, savings_pct, unused_cost = self._calc_savings(analysis, items)
        coverage_results, fam_cov = self._calc_coverage_results(analysis, items)
        plan = PurchasePlan(
            plan_name="Cost-Optimized Plan",
            plan_description=f"Standard RI + EC2 Instance/Database SP — 비용 절감 최우선\n\n💡 AI: {ai_reasoning}",
            items=items,
            coverage_results=coverage_results,
            total_annual_cost=total_annual_cost,
            total_annual_savings=total_savings,
            savings_vs_on_demand_pct=savings_pct,
            total_unused_commitment_cost=unused_cost,
            monthly_purchase_timeline=purchase_timeline,
        )
        plan._family_coverage = fam_cov
        return plan

    def create_balanced_plan(
        self, analysis: AnalysisResult, preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> PurchasePlan:
        """SP buffer + RI 조합 균형 플랜. AI가 직접 생성."""
        items, ai_reasoning = self._ai.recommend_balanced_plan(
            analysis, preferences,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )

        purchase_timeline: dict[str, list[PurchaseItem]] = {}
        for item in items:
            purchase_timeline.setdefault(item.purchase_month, []).append(item)

        total_annual_cost = sum(i.monthly_cost * 12 for i in items)
        total_savings, savings_pct, unused_cost = self._calc_savings(analysis, items)
        coverage_results, fam_cov = self._calc_coverage_results(analysis, items)
        plan = PurchasePlan(
            plan_name="Balanced Plan",
            plan_description=f"Savings Plans 기반 + Reserved Instances 보완 — 실용적 균형\n\n💡 AI: {ai_reasoning}",
            items=items,
            coverage_results=coverage_results,
            total_annual_cost=total_annual_cost,
            total_annual_savings=total_savings,
            savings_vs_on_demand_pct=savings_pct,
            total_unused_commitment_cost=unused_cost,
            monthly_purchase_timeline=purchase_timeline,
        )
        plan._family_coverage = fam_cov
        return plan
    
    def _determine_purchase_date(self, service: str, timeline) -> str:
        """
        Determine the optimal purchase date based on expiration timeline.

        Returns purchase date in YYYY-MM-DD format.
        If an expiring commitment exists for the service, returns the expiration date.
        Otherwise returns the first day of next month.
        """
        service_expirations = [
            exp for exp in timeline.commitments
            if exp.commitment.service == service
        ]

        if service_expirations:
            earliest = min(service_expirations, key=lambda x: x.commitment.end_date)
            return earliest.commitment.end_date.strftime("%Y-%m-%d")
        else:
            today = date.today()
            if today.month == 12:
                next_month = date(today.year + 1, 1, 1)
            else:
                next_month = date(today.year, today.month + 1, 1)
            return next_month.strftime("%Y-%m-%d")

    def _flexibility_type(self, service: str, strategy) -> CommitmentType | None:
        """
        유연성 플랜에 적합한 commitment type 반환.

        우선순위:
        1. EC2: Convertible RI (가장 유연한 RI)
        2. EC2/Lambda/Fargate: Compute SP (region/OS/family 무관)
        3. DB 서비스: Database SP (engine/family 무관)
        4. SageMaker: SageMaker SP
        5. SP가 없는 서비스(OpenSearch, Redshift, MemoryDB 등): Standard RI (유일한 옵션)
        """
        if strategy != PurchaseStrategy.SP_ONLY:
            if service in CONVERTIBLE_RI_SERVICES:
                return CommitmentType.CONVERTIBLE_RI

        if strategy != PurchaseStrategy.RI_ONLY:
            if service in COMPUTE_SP_SERVICES:
                return CommitmentType.COMPUTE_SP
            if service in DATABASE_SP_SERVICES:
                return CommitmentType.DATABASE_SP
            if service in SAGEMAKER_SP_SERVICES:
                return CommitmentType.SAGEMAKER_SP

        # SP가 없는 RI 지원 서비스 (OpenSearch, Redshift, MemoryDB, DynamoDB 등)
        # Flexibility Plan이라도 이 서비스들은 Standard RI가 유일한 할인 옵션
        if strategy != PurchaseStrategy.SP_ONLY and service in STANDARD_RI_SERVICES:
            return CommitmentType.STANDARD_RI

        # Redshift Serverless: RPU 기반 Reservation (1yr only, 20-24% 할인)
        if strategy != PurchaseStrategy.SP_ONLY and service in REDSHIFT_SERVERLESS_RESERVATION_SERVICES:
            return CommitmentType.REDSHIFT_SERVERLESS_RESERVATION

        return None

    def _cost_optimized_type(self, service: str, strategy) -> CommitmentType | None:
        """비용 최적화 플랜에 적합한 commitment type 반환."""
        if strategy != PurchaseStrategy.SP_ONLY:
            if service in STANDARD_RI_SERVICES:
                return CommitmentType.STANDARD_RI
            if service in REDSHIFT_SERVERLESS_RESERVATION_SERVICES:
                return CommitmentType.REDSHIFT_SERVERLESS_RESERVATION
        if strategy != PurchaseStrategy.RI_ONLY:
            if service in EC2_INSTANCE_SP_SERVICES:
                return CommitmentType.EC2_INSTANCE_SP
            if service in DATABASE_SP_SERVICES:
                return CommitmentType.DATABASE_SP
            if service in SAGEMAKER_SP_SERVICES:
                return CommitmentType.SAGEMAKER_SP
            if service in COMPUTE_SP_SERVICES:
                return CommitmentType.COMPUTE_SP
        return None

    def compare_plans(self, plans: list[PurchasePlan]) -> ComparisonTable:
        """
        Generate a comparison table for multiple purchase plans.
        
        Creates a summary table comparing key metrics across plans:
        - Total annual cost
        - Total annual savings
        - Savings percentage vs On-Demand
        - Total unused commitment cost (waste)
        - Coverage by service
        - Commitment type distribution
        
        Args:
            plans: List of purchase plans to compare
            
        Returns:
            ComparisonTable with plans and comparison metrics
            
        Validates: Requirements 6.7
        """
        comparison_metrics = [
            "Total Annual Cost",
            "Total Annual Savings",
            "Savings vs On-Demand %",
            "Total Unused Commitment Cost",
            "Number of Purchase Items",
            "Commitment Types Used",
        ]
        
        return ComparisonTable(
            plans=plans,
            comparison_metrics=comparison_metrics,
        )
