"""
AWS Bedrock AI Advisor for RI/SP purchase plan optimization.

Uses Claude on Amazon Bedrock to intelligently recommend purchase plans by:
1. Avoiding SP purchases for usage already covered by RI
2. Selecting flexibility-first SP types for Flexibility Plan
3. Balancing RI + SP buffer for Balanced Plan
4. Providing reasoning for each recommendation
"""

import json
import logging
import os
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError, NoCredentialsError

from .models import (
    AnalysisResult,
    CommitmentTerm,
    CommitmentType,
    PaymentOption,
    PlanCoverageResult,
    PurchaseItem,
    PurchasePlan,
    PurchaseStrategy,
    ServiceCoverage,
    UserPreferences,
    RI_SUPPORTED_SERVICES,
    SP_SUPPORTED_SERVICES,
    COMPUTE_SP_SERVICES,
    EC2_INSTANCE_SP_SERVICES,
    DATABASE_SP_SERVICES,
    SAGEMAKER_SP_SERVICES,
    is_size_flexible,
    get_smallest_instance_in_family,
)

logger = logging.getLogger(__name__)

# AI 요청/응답 로그 디렉토리
AI_LOG_DIR = Path("logs/ai_requests")

# 기본 Bedrock 모델 (Amazon Nova Pro - 추천 모델)
DEFAULT_MODEL_ID = "amazon.nova-pro-v1:0"
FALLBACK_MODEL_ID = "us.anthropic.claude-3-5-sonnet-20241022-v2:0"


def _decimal_default(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


class BedrockAIAdvisor:
    """
    AWS Bedrock 기반 AI 구매 계획 어드바이저.

    세 가지 플랜 타입에 대해 AI가 최적 구매 항목을 추천한다:
    - Flexibility Plan: SP 위주, size/region/OS flexibility 최대화
    - Cost-Optimized Plan: RI 위주, 할인율 최대화
    - Balanced Plan: SP buffer + RI 조합, AI가 비율 결정
    """

    def __init__(self, region: str = "us-east-1", model_id: str = DEFAULT_MODEL_ID):
        self._region = region
        self._model_id = model_id
        self._client = None
        self._available = False
        # PricingEngine 인스턴스 공유 (매번 새로 만들지 않음)
        from .pricing import PricingEngine
        self._pricing_engine = PricingEngine(region=region)

        try:
            from botocore.config import Config
            self._client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(
                    read_timeout=300,    # 5분 (대용량 프롬프트 처리 시간 확보)
                    connect_timeout=10,
                    retries={"max_attempts": 2, "mode": "standard"},
                ),
            )
            self._available = True
            logger.info(f"Bedrock AI Advisor initialized with model: {model_id}")
        except Exception as e:
            logger.warning(f"Bedrock client init failed: {e}")

    @property
    def available(self) -> bool:
        return self._available

    @property
    def model_id(self) -> str:
        return self._model_id

    # ── Public API ──────────────────────────────────────────────────────

    def recommend_flexibility_plan(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> tuple[list[PurchaseItem], str]:
        if not self._available:
            return [], "AI advisor unavailable"
        prompt = self._build_flexibility_prompt(
            analysis, preferences,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )
        return self._invoke_and_parse(prompt, [], "flexibility")

    def recommend_cost_optimized_plan(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> tuple[list[PurchaseItem], str]:
        if not self._available:
            return [], "AI advisor unavailable"
        prompt = self._build_cost_optimized_prompt(
            analysis, preferences,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )
        return self._invoke_and_parse(prompt, [], "cost_optimized")

    def recommend_balanced_plan(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> tuple[list[PurchaseItem], str]:
        if not self._available:
            return [], "AI advisor unavailable"
        prompt = self._build_balanced_prompt(
            analysis, preferences,
            user_instruction=user_instruction, previous_plan=previous_plan,
        )
        return self._invoke_and_parse(prompt, [], "balanced")

    # ── Prompt builders ─────────────────────────────────────────────────

    def _format_plan_detail(self, plan: "PurchasePlan") -> str:
        """직전 구매 계획의 세부 항목을 텍스트로 직렬화한다."""
        lines = [
            f"### {plan.plan_name}",
            f"Annual Cost: ${float(plan.total_annual_cost):,.0f}",
            f"Annual Savings: ${float(plan.total_annual_savings):,.0f}",
            f"Items ({len(plan.items)}):",
        ]
        for item in plan.items:
            lines.append(
                f"  - service={item.service}"
                f" type={item.commitment_type.value}"
                f" instance={item.instance_type or 'N/A'}"
                f" family={item.instance_family or 'N/A'}"
                f" os={item.operating_system or 'N/A'}"
                f" tenancy={item.tenancy or 'N/A'}"
                f" size_flex={item.size_flexible}"
                f" term={item.term.value}"
                f" payment={item.payment_option.value}"
                f" qty={item.quantity}"
                f" region={item.region}"
                f" monthly_cost=${float(item.monthly_cost):.2f}"
                f" monthly_savings=${float(item.monthly_savings):.2f}"
                f" discount={float(item.discount_rate or 0)*100:.1f}%"
            )
        return "\n".join(lines)

    def _build_context(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        previous_plan: "PurchasePlan | None" = None,
    ) -> str:
        """공통 컨텍스트 섹션 생성. 가이드 기반 usage_statistics 포함."""
        import json as _json

        lines = ["## Current Coverage Analysis (Cost-based)"]
        for svc, cov in analysis.coverage.items():
            if cov is None:
                continue
            label = RI_SUPPORTED_SERVICES.get(svc) or SP_SUPPORTED_SERVICES.get(svc) or svc
            lines.append(
                f"- {label}: total_cost=${float(cov.total_cost):.2f}/mo, "
                f"ri_covered=${float(cov.ri_covered_cost):.2f}/mo, "
                f"sp_covered=${float(cov.sp_covered_cost):.2f}/mo, "
                f"on_demand=${float(cov.on_demand_cost):.2f}/mo, "
                f"coverage={float(cov.total_coverage_pct):.1f}%"
            )
            for fam, fc in cov.breakdown_by_family.items():
                if fc.on_demand_cost > 0:
                    lines.append(
                        f"  - family={fam}, instance_type={fc.representative_instance_type}, "
                        f"os={fc.representative_os}, tenancy={fc.representative_tenancy}, "
                        f"od=${float(fc.on_demand_cost):.2f}/mo"
                    )

        # Usage Statistics 블록 (시간 기반 통계 + stability_score)
        if hasattr(analysis, '_usage_statistics') and analysis._usage_statistics:
            usage_stats = analysis._usage_statistics
        else:
            # 동적 계산 (analysis에 캐시되지 않은 경우)
            from .coverage import CoverageAnalyzer
            try:
                analyzer = CoverageAnalyzer()
                # cur_data가 없으면 빈 리스트
                usage_stats = []
            except Exception:
                usage_stats = []

        if usage_stats:
            lines.append("\n## Usage Statistics (Hour-based, last 30 days)")
            lines.append("CRITICAL: Use stability_score to decide RI vs SP:")
            lines.append("  - stability_score >= 0.85 → RI recommended (stable usage)")
            lines.append("  - stability_score 0.70~0.84 → RI possible, consider SP hybrid")
            lines.append("  - stability_score < 0.70 → Compute SP recommended (volatile)")
            lines.append("  - Use daily_p10_hours for conservative RI quantity (covers 90% of days)")
            lines.append("")
            # 상위 20개만 포함 (토큰 절약)
            for stat in usage_stats[:20]:
                lines.append(
                    f"- {stat['service']} | {stat['region']} | {stat['instance_type']} | "
                    f"{stat['platform']} | {stat['tenancy']}"
                )
                us = stat['usage_summary']
                cc = stat['current_coverage']
                lines.append(
                    f"  hours: avg={us['daily_avg_hours']}, p10={us['daily_p10_hours']}, "
                    f"p50={us['daily_p50_hours']}, p90={us['daily_p90_hours']}, "
                    f"stability={us['stability_score']}, zero_days={us['zero_usage_days']}"
                )
                lines.append(
                    f"  coverage: ri={cc['ri_covered_hours']}h, sp={cc['sp_covered_hours']}h, "
                    f"od={cc['ondemand_hours']}h, current_rate={cc['coverage_rate']:.1%}, "
                    f"per_service_target={float(preferences.target_coverage_pct):.0f}%, "
                    f"gap_to_per_service_target={stat['coverage_gap']:.1%}"
                )

        lines.append("\n## User Preferences")
        lines.append(f"- Strategy: {preferences.strategy.value}")
        lines.append(
            f"- Target Coverage: {float(preferences.target_coverage_pct):.0f}% PER SERVICE "
            f"(THIS IS THE TOTAL SERVICE-LEVEL TARGET INCLUDING EXISTING RI/SP. "
            f"Coverage is measured as: (RI_covered + SP_covered) / total_service_cost × 100. "
            f"It is NOT per-instance-family — it is the ENTIRE SERVICE total. "
            f"Example: ElastiCache has t2($24) + r6g($43) = $67 total. "
            f"Target {float(preferences.target_coverage_pct):.0f}% means cover $67×{float(preferences.target_coverage_pct)/100:.0%}=${float(preferences.target_coverage_pct)*67/10000:.0f} total, "
            f"NOT {float(preferences.target_coverage_pct):.0f}% of each family separately. "
            f"If covering just t2 at 100% already gives {float(24/67*100):.0f}% service coverage, "
            f"you may not need to cover r6g at all to reach {float(preferences.target_coverage_pct):.0f}%.)"
        )
        lines.append(f"- Term preference: {preferences.term_preference.value if preferences.term_preference else 'mixed'}")
        lines.append(f"- Payment preference: {preferences.payment_preference.value if preferences.payment_preference else 'mixed'}")
        lines.append(f"- Target regions: {', '.join(preferences.target_regions)}")

        # 사용자 조건을 절대 위반 불가 제약으로 명시
        lines.append("\n## ⚠️ MANDATORY USER CONSTRAINTS (NEVER VIOLATE)")
        lines.append("The following constraints are set by the user and MUST be strictly followed.")
        lines.append("Violating any of these is NOT acceptable under any circumstances.\n")

        # 전략 제약
        strategy = preferences.strategy.value
        if strategy == "ri_only":
            lines.append("🚫 STRATEGY = RI_ONLY: You MUST NOT include ANY Savings Plans items (compute_sp, ec2_instance_sp, database_sp, sagemaker_sp). ALL items must be RI type (standard_ri or convertible_ri).")
        elif strategy == "sp_only":
            lines.append("🚫 STRATEGY = SP_ONLY: You MUST NOT include ANY Reserved Instances items (standard_ri, convertible_ri). ALL items must be SP type (compute_sp, ec2_instance_sp, database_sp, sagemaker_sp).")
        else:
            lines.append("✅ STRATEGY = MIXED: Both RI and SP items are allowed.")

        # 약정 기간 제약
        if preferences.term_preference:
            term_val = preferences.term_preference.value
            lines.append(f"🚫 TERM = {term_val}: ALL items MUST use term='{term_val}'. Do NOT use any other term value. This applies to every single item without exception.")
        else:
            lines.append("✅ TERM = mixed: Both 1yr and 3yr terms are allowed.")

        # 결제 옵션 제약
        if preferences.payment_preference:
            pay_val = preferences.payment_preference.value
            lines.append(f"🚫 PAYMENT = {pay_val}: ALL items MUST use payment_option='{pay_val}'. Do NOT use any other payment option. This applies to every single item without exception.")
        else:
            lines.append("✅ PAYMENT = mixed: All payment options are allowed.")

        # 리전 제약
        if preferences.target_regions:
            regions_str = ", ".join(f"'{r}'" for r in preferences.target_regions)
            lines.append(f"🚫 REGIONS: ALL items MUST use one of these regions: {regions_str}. Do NOT use any other region.")

        lines.append("\n## AWS RI/SP Rules (CRITICAL)")
        lines.append(f"""
- **TARGET COVERAGE = TOTAL coverage including EXISTING RI/SP + NEW purchases.**
  If a service already has 40% coverage, and target is {float(preferences.target_coverage_pct):.0f}%, 
  you only need NEW items to cover the remaining {float(preferences.target_coverage_pct):.0f}%-40%=20% gap.
  Do NOT recommend items that would push total coverage above the target.
- RI and SP can BOTH apply to the same instance, but RI takes priority (RI is applied first).
  When RI covers an instance, SP commitment for that same instance is NOT additionally applied.
  Therefore, to avoid unused SP commitment (waste), ensure RI + SP combined coverage does NOT exceed the target coverage percentage.
  Example: Target = {float(preferences.target_coverage_pct):.0f}%. If existing RI/SP covers 40% of a service, new items should cover only {float(preferences.target_coverage_pct):.0f}%-40%=20% more.
- EC2 Regional RI (Linux, Shared tenancy, non-GPU families) supports size flexibility:
  purchase the smallest size (e.g. t2.nano, c5.large) to cover all sizes in the family.
- Compute Savings Plans apply to: EC2 (any family/size/region/OS), Lambda, Fargate.
  They do NOT apply to RDS, ElastiCache, Redshift, OpenSearch, SageMaker.
- EC2 Instance Savings Plans apply to: EC2 only, within a specific instance family+region.
- Database Savings Plans apply to: RDS, Aurora, DynamoDB, ElastiCache, DocumentDB, etc.
  They do NOT apply to OpenSearch, Redshift, MemoryDB.
- SageMaker Savings Plans apply to: SageMaker only.
- Standard RI: highest discount, but locked to specific instance type/OS/tenancy/AZ or region.
- Convertible RI: lower discount than Standard, but can exchange instance family/OS/tenancy.
  Only EC2 supports Convertible RI.
- SP discount rates (approximate): Compute SP ~38-58%, EC2 Instance SP ~46-64%,
  Standard RI ~36-60%, Convertible RI ~28-54%.

## MANDATORY COVERAGE RULE (MUST FOLLOW)
The following services have NO Savings Plans available. Standard RI is the ONLY discount option.
You MUST include Standard RI recommendations for these services if they have on-demand usage
and are in the candidate list. Do NOT omit them regardless of plan type:
  - AmazonES (Amazon OpenSearch Service): Standard RI only
  - AmazonRedshift: Standard RI only
  - AmazonMemoryDB: Standard RI only
  - AmazonDynamoDB: Standard RI only (for provisioned capacity)
  - AmazonMediaLive: Standard RI only

For Flexibility Plan: even though we prefer SP for flexibility, these services MUST use
Standard RI because there is no SP alternative. Include them in the plan.
For Balanced Plan: these services should use Standard RI as they have no SP option.
""")

        # 직전 계획 세부 내용 (있을 경우)
        if previous_plan:
            lines.append("\n## Previous Plan Details (for reference and improvement)")
            lines.append("Use this as the baseline. Apply the user instruction to improve upon it.")
            lines.append(self._format_plan_detail(previous_plan))

        return "\n".join(lines)

    def _format_candidates(self, items: list[PurchaseItem], analysis: "AnalysisResult | None" = None) -> str:
        """후보 항목을 JSON으로 직렬화. 각 항목에 usage_statistics + coverage 정보 포함."""
        # usage_statistics를 (service, instance_type)으로 인덱싱
        usage_stats_map: dict[tuple, dict] = {}
        if analysis and hasattr(analysis, '_usage_statistics') and analysis._usage_statistics:
            for stat in analysis._usage_statistics:
                key = (stat["service"], stat.get("instance_type", "unknown"))
                usage_stats_map[key] = stat

        candidates = []
        for i, item in enumerate(items):
            entry = {
                "id": i,
                "service": item.service,
                "commitment_type": item.commitment_type.value,
                "instance_family": item.instance_family,
                "instance_type": item.instance_type,
                "os": item.operating_system,
                "tenancy": item.tenancy,
                "size_flexible": item.size_flexible,
                "term": item.term.value,
                "payment_option": item.payment_option.value,
                "region": item.region,
                "quantity": item.quantity,
                "monthly_cost_usd": float(item.monthly_cost),
                "monthly_savings_usd": float(item.monthly_savings),
                "discount_rate_pct": float((item.discount_rate or 0) * 100),
                "purchase_date": item.purchase_month,
            }
            # 현재 coverage 정보 + target + gap
            if analysis and item.service in analysis.coverage:
                svc_cov = analysis.coverage[item.service]
                entry["current_service_coverage_pct"] = float(svc_cov.total_coverage_pct)
                target_pct = float(analysis.preferences.target_coverage_pct) if analysis.preferences else 80.0
                entry["target_coverage_pct"] = target_pct
                if item.instance_family and item.instance_family in svc_cov.breakdown_by_family:
                    fam_cov = svc_cov.breakdown_by_family[item.instance_family]
                    entry["current_family_coverage_pct"] = float(fam_cov.coverage_pct)
                    entry["family_od_cost_usd"] = float(fam_cov.on_demand_cost)
                    entry["coverage_gap_pct"] = max(0.0, target_pct - float(fam_cov.coverage_pct))

            # usage_statistics 매칭 (stability_score, p10/p50/p90)
            stat = usage_stats_map.get((item.service, item.instance_type))
            if not stat and item.instance_family:
                for k, v in usage_stats_map.items():
                    if k[0] == item.service and v.get("instance_type", "").startswith(item.instance_family + "."):
                        stat = v
                        break
            if stat:
                us = stat["usage_summary"]
                cc = stat["current_coverage"]
                entry["usage_statistics"] = {
                    "daily_avg_hours": us["daily_avg_hours"],
                    "daily_p10_hours": us["daily_p10_hours"],
                    "daily_p50_hours": us["daily_p50_hours"],
                    "daily_p90_hours": us["daily_p90_hours"],
                    "stability_score": us["stability_score"],
                    "zero_usage_days": us["zero_usage_days"],
                }
                entry["current_coverage_detail"] = {
                    "ri_covered_hours": cc["ri_covered_hours"],
                    "sp_covered_hours": cc["sp_covered_hours"],
                    "ondemand_hours": cc["ondemand_hours"],
                    "coverage_rate": cc["coverage_rate"],
                }

            candidates.append(entry)
        return json.dumps(candidates, indent=2)

    def _build_flexibility_prompt(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> str:
        context = self._build_context(analysis, preferences, previous_plan=previous_plan)
        instruction_section = f"\n## User Instruction (MUST follow)\n{user_instruction}\n" if user_instruction else ""

        return f"""You are an AWS cost optimization expert. Your task is to create a **Flexibility Plan** for Reserved Instances and Savings Plans.

⚠️ CRITICAL: Before generating any items, re-read the "MANDATORY USER CONSTRAINTS" section in the context below. Every item you generate MUST comply with those constraints on strategy, term, payment, and region. Non-compliance is not acceptable.

{context}
{instruction_section}
## Flexibility Plan Rules
1. **PRIORITY: Maximize operational flexibility** over discount rate.
2. **PRIMARY STRATEGY - Compute Savings Plans for EC2/Lambda/Fargate**: Use Compute SP as the main coverage vehicle. It applies regardless of instance family, size, region, or OS - maximum flexibility.
3. **Database Savings Plans for DB services** (RDS, ElastiCache, DynamoDB, DocumentDB): Use Database SP for flexibility across engines and instance families.
4. **SageMaker Savings Plans** for SageMaker only.
5. **Convertible RI is a FALLBACK only**: Use Convertible RI ONLY when Savings Plans are not available for a service (e.g., OpenSearch, Redshift, MemoryDB).
6. **MANDATORY - Services with NO Savings Plans**: OpenSearch (AmazonES), Redshift, MemoryDB MUST use Standard RI (no SP alternative exists).
7. **SP+RI overlap rule**: Ensure RI + SP combined coverage does NOT exceed the target coverage percentage per service.
8. **Coverage target**: MUST achieve the target coverage for ALL services with on-demand usage. Use stability_score and daily_p10_hours from Usage Statistics to determine quantities.
9. **Prefer 1-year term** for flexibility (easier to adjust annually).
10. **Prefer No Upfront or Partial Upfront** payment for cash flow flexibility.
11. **monthly_cost_usd**: This is the RI/SP purchase cost per month (NOT the On-Demand cost). Calculate as: on_demand_cost_to_cover × (1 - discount_rate).

## Response Format
Respond with a JSON object ONLY (no markdown, no explanation outside JSON):
{{
  "reasoning": "최적화 결정에 대한 간략한 설명 (한국어로 2-3문장)",
  "items": [
    {{
      "service": "AmazonEC2|AmazonRDS|AmazonES|...",
      "commitment_type": "convertible_ri|compute_sp|ec2_instance_sp|database_sp|sagemaker_sp|standard_ri",
      "instance_family": "t2|m5|null (SP는 null)",
      "instance_type": "t2.nano|m5.large|null",
      "os": "Linux|Windows|RHEL|null",
      "tenancy": "Shared|Dedicated|null",
      "size_flexible": true|false,
      "term": "1yr|3yr",
      "payment_option": "all_upfront|partial_upfront|no_upfront",
      "region": "us-east-1|...",
      "quantity": 1,
      "monthly_cost_usd": 0.0,
      "purchase_date": "YYYY-MM-DD"
    }}
  ]
}}"""

    def _build_cost_optimized_prompt(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> str:
        context = self._build_context(analysis, preferences, previous_plan=previous_plan)
        instruction_section = f"\n## User Instruction (MUST follow)\n{user_instruction}\n" if user_instruction else ""

        return f"""You are an AWS cost optimization expert. Your task is to create a **Cost-Optimized Plan** for Reserved Instances and Savings Plans.

⚠️ CRITICAL: Before generating any items, re-read the "MANDATORY USER CONSTRAINTS" section in the context below. Every item you generate MUST comply with those constraints on strategy, term, payment, and region. Non-compliance is not acceptable.

{context}
{instruction_section}
## Cost-Optimized Plan Rules
1. **PRIORITY: Maximize discount rate** for stable, predictable workloads.
2. **Prefer Standard RI** for EC2 - highest discount (~40-60%), best for stable instance types.
3. **Prefer EC2 Instance Savings Plans** for EC2 when instance family is predictable but size may vary.
4. **Avoid over-coverage (SP+RI overlap)**: Combined RI + SP coverage must NOT exceed the target coverage percentage per service.
5. **For non-EC2 RI services** (RDS, ElastiCache, Redshift, OpenSearch, MemoryDB, DynamoDB): Use Standard RI for maximum discount.
6. **For SageMaker**: Use SageMaker Savings Plans (no RI available).
7. **Prefer 3-year term** for maximum discount on stable workloads.
8. **Prefer All Upfront** payment for maximum discount.
9. **Use size flexibility**: For EC2 Linux/Shared RI, purchase smallest size in family.
10. **Coverage target**: MUST achieve the target coverage for ALL services with on-demand usage. Use stability_score and daily_p10_hours from Usage Statistics.
11. **monthly_cost_usd**: This is the RI/SP purchase cost per month (NOT the On-Demand cost). Calculate as: on_demand_cost_to_cover × (1 - discount_rate).

## Response Format
Respond with a JSON object ONLY (no markdown, no explanation outside JSON):
{{
  "reasoning": "최적화 결정에 대한 간략한 설명 (한국어로 2-3문장)",
  "items": [
    {{
      "service": "AmazonEC2|AmazonRDS|AmazonES|...",
      "commitment_type": "standard_ri|convertible_ri|ec2_instance_sp|database_sp|sagemaker_sp|compute_sp",
      "instance_family": "t2|m5|null",
      "instance_type": "t2.nano|m5.large|null",
      "os": "Linux|Windows|RHEL|null",
      "tenancy": "Shared|Dedicated|null",
      "size_flexible": true|false,
      "term": "1yr|3yr",
      "payment_option": "all_upfront|partial_upfront|no_upfront",
      "region": "us-east-1|...",
      "quantity": 1,
      "monthly_cost_usd": 0.0,
      "purchase_date": "YYYY-MM-DD"
    }}
  ]
}}"""

    def _build_balanced_prompt(
        self,
        analysis: AnalysisResult,
        preferences: UserPreferences,
        user_instruction: str | None = None,
        previous_plan: "PurchasePlan | None" = None,
    ) -> str:
        context = self._build_context(analysis, preferences, previous_plan=previous_plan)
        instruction_section = f"\n## User Instruction (MUST follow)\n{user_instruction}\n" if user_instruction else ""

        return f"""You are an AWS cost optimization expert. Your task is to create a **Balanced Plan** that combines SP buffer with high-discount RI.

⚠️ CRITICAL: Before generating any items, re-read the "MANDATORY USER CONSTRAINTS" section in the context below. Every item you generate MUST comply with those constraints on strategy, term, payment, and region. Non-compliance is not acceptable.

{context}
{instruction_section}
## Balanced Plan Strategy
1. **SP as a buffer layer**: Use Compute Savings Plans to cover a baseline of EC2/Lambda/Fargate usage (~30-40% of on-demand). This provides flexibility for workload changes.
2. **RI for stable, predictable workloads**: Use Standard RI for the remaining coverage gap on stable instance families.
3. **Avoid over-coverage (SP+RI overlap)**: Combined RI + SP coverage must NOT exceed the target coverage per service.
4. **Recommended split** (adjust based on workload stability):
   - Stable families (stability_score >= 0.85): 60-70% RI + 10-20% Compute SP buffer
   - Variable families (stability_score < 0.70): 30-40% Compute SP + 20-30% RI
   - Non-EC2 services: Standard RI for stable DB instances + Database SP for variable usage
5. **For SageMaker**: SageMaker Savings Plans only.
6. **MANDATORY - Services with NO Savings Plans**: OpenSearch (AmazonES), Redshift, MemoryDB, DynamoDB MUST use Standard RI.
7. **Term**: Mix 1yr and 3yr based on workload stability. Use 3yr for very stable, 1yr for uncertain.
8. **Payment**: Partial Upfront as default balance between upfront cost and discount.
9. **Coverage target**: MUST achieve the target coverage for ALL services with on-demand usage.
10. **monthly_cost_usd**: This is the RI/SP purchase cost per month. Calculate as: on_demand_cost_to_cover × (1 - discount_rate).

## Response Format
Respond with a JSON object ONLY (no markdown, no explanation outside JSON):
{{
  "reasoning": "SP/RI 분배 전략과 그 이유에 대한 상세 설명 (한국어로 3-5문장)",
  "items": [
    {{
      "service": "AmazonEC2|AmazonRDS|AmazonES|...",
      "commitment_type": "compute_sp|standard_ri|convertible_ri|ec2_instance_sp|database_sp|sagemaker_sp",
      "instance_family": "t2|m5|null",
      "instance_type": "t2.nano|m5.large|null",
      "os": "Linux|Windows|RHEL|null",
      "tenancy": "Shared|Dedicated|null",
      "size_flexible": true|false,
      "term": "1yr|3yr",
      "payment_option": "all_upfront|partial_upfront|no_upfront",
      "region": "us-east-1|...",
      "quantity": 1,
      "monthly_cost_usd": 0.0,
      "purchase_date": "YYYY-MM-DD"
    }}
  ]
}}"""

    # ── Bedrock invocation ───────────────────────────────────────────────

    def _invoke_and_parse(
        self,
        prompt: str,
        fallback_items: list[PurchaseItem],
        plan_type: str,
    ) -> tuple[list[PurchaseItem], str]:
        """Bedrock 호출 후 응답을 파싱해서 PurchaseItem 목록으로 변환."""
        try:
            response_text = self._invoke_bedrock(prompt, plan_type)
            return self._parse_response(response_text, fallback_items)
        except Exception as e:
            logger.warning(f"AI advisor failed for {plan_type}: {e}")
            return fallback_items, f"AI optimization failed ({e}), using rule-based plan"

    def _invoke_bedrock(self, prompt: str, plan_type: str = "unknown") -> str:
        """Bedrock Converse API 호출. request/response를 logs/ai_requests/ 에 저장."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]  # ms 단위
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_id": self._model_id,
            "plan_type": plan_type,
            "request": {"prompt": prompt},
            "response": None,
            "error": None,
            "latency_ms": None,
        }

        start = datetime.now(timezone.utc)
        try:
            response = self._client.converse(
                modelId=self._model_id,
                messages=[
                    {
                        "role": "user",
                        "content": [{"text": prompt}],
                    }
                ],
                inferenceConfig={
                    "maxTokens": 8192,
                    "temperature": 0.1,
                },
            )
            response_text = response["output"]["message"]["content"][0]["text"]
            log_entry["response"] = {
                "text": response_text,
                "usage": response.get("usage", {}),
                "stop_reason": response.get("stopReason", ""),
            }
            return response_text

        except ClientError as e:
            error_code = e.response["Error"]["Code"]
            log_entry["error"] = {"code": error_code, "message": str(e)}

            if error_code == "ValidationException":
                logger.warning(f"Model {self._model_id} failed, trying {FALLBACK_MODEL_ID}")
                self._model_id = FALLBACK_MODEL_ID
                log_entry["model_id"] = FALLBACK_MODEL_ID

                response = self._client.converse(
                    modelId=FALLBACK_MODEL_ID,
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"maxTokens": 8192, "temperature": 0.1},
                )
                response_text = response["output"]["message"]["content"][0]["text"]
                log_entry["response"] = {
                    "text": response_text,
                    "usage": response.get("usage", {}),
                    "stop_reason": response.get("stopReason", ""),
                }
                log_entry["error"] = None  # fallback 성공
                return response_text
            raise

        finally:
            elapsed = (datetime.now(timezone.utc) - start).total_seconds() * 1000
            log_entry["latency_ms"] = round(elapsed, 1)
            self._write_log(ts, log_entry)

    def _write_log(self, ts: str, entry: dict[str, Any]) -> None:
        """AI 요청/응답을 JSON 파일로 저장한다."""
        try:
            AI_LOG_DIR.mkdir(parents=True, exist_ok=True)
            plan_type = entry.get("plan_type", "unknown")
            model_slug = self._model_id.replace(":", "-").replace(".", "-")
            log_file = AI_LOG_DIR / f"{ts}_{plan_type}_{model_slug}.json"
            with open(log_file, "w", encoding="utf-8") as f:
                json.dump(entry, f, ensure_ascii=False, indent=2, default=str)
            logger.debug(f"AI log saved: {log_file}")
        except Exception as e:
            logger.warning(f"Failed to write AI log: {e}")

    def _parse_response(
        self,
        response_text: str,
        fallback_items: list[PurchaseItem],
    ) -> tuple[list[PurchaseItem], str]:
        """AI 응답 JSON을 PurchaseItem 목록으로 변환."""
        # JSON 블록 추출 (마크다운 코드블록 처리)
        text = response_text.strip()
        if "```json" in text:
            text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
            text = text.split("```")[1].split("```")[0].strip()

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            # JSON 파싱 실패 시 reason 필드의 특수문자 제거 후 재시도
            logger.warning(f"Initial JSON parse failed: {e}, attempting cleanup...")
            try:
                import re
                # "reason": "..." 필드를 제거 (파싱 실패의 주요 원인)
                cleaned = re.sub(r',?\s*"reason"\s*:\s*"(?:[^"\\]|\\.)*"', '', text)
                # 줄바꿈이 포함된 문자열 값 정리
                cleaned = re.sub(r'(?<!\\)\n', ' ', cleaned)
                data = json.loads(cleaned)
                logger.info("JSON parse succeeded after cleanup")
            except Exception as e2:
                # 잘린 JSON 복구 시도: maxTokens 초과로 JSON이 중간에 잘린 경우
                try:
                    # items 배열까지만 추출해서 닫기
                    if '"items"' in text:
                        # 마지막 완전한 } 찾기
                        last_brace = text.rfind("}")
                        if last_brace > 0:
                            truncated = text[:last_brace + 1]
                            # 열린 배열/객체 닫기
                            open_brackets = truncated.count("[") - truncated.count("]")
                            open_braces = truncated.count("{") - truncated.count("}")
                            truncated += "]" * open_brackets + "}" * open_braces
                            data = json.loads(truncated)
                            # 잘림 경고를 reasoning에 추가
                            orig_reasoning = data.get("reasoning", "")
                            data["reasoning"] = (
                                f"⚠️ AI 응답이 토큰 제한으로 잘려서 일부 항목이 누락되었을 수 있습니다. "
                                f"(복구된 항목: {len(data.get('items', []))}개)\n\n{orig_reasoning}"
                            )
                            logger.warning(f"JSON truncation repaired: {len(data.get('items', []))} items recovered")
                        else:
                            raise e2
                    else:
                        raise e2
                except Exception as e3:
                    logger.warning(f"Failed to parse AI response as JSON: {e}\nResponse: {text[:500]}")
                    return fallback_items, f"AI response parse error: {e}"

        reasoning = data.get("reasoning", "No reasoning provided")
        raw_items = data.get("items", [])

        if not raw_items:
            return fallback_items, reasoning

        # fallback_items를 id로 인덱싱
        fallback_by_id = {i: item for i, item in enumerate(fallback_items)}

        items: list[PurchaseItem] = []
        for raw in raw_items:
            try:
                item = self._raw_to_purchase_item(raw, fallback_by_id)
                if item:
                    items.append(item)
            except Exception as e:
                logger.warning(f"Failed to parse item {raw}: {e}")

        if not items:
            return fallback_items, reasoning

        return items, reasoning

    def _raw_to_purchase_item(
        self,
        raw: dict,
        fallback_by_id: dict[int, PurchaseItem],
    ) -> PurchaseItem | None:
        """AI 응답의 단일 항목을 PurchaseItem으로 변환. base fallback 없이 AI 응답 기반."""
        # commitment_type 파싱
        ct_str = raw.get("commitment_type", "")
        try:
            commitment_type = CommitmentType(ct_str)
        except ValueError:
            return None

        # term 파싱
        term_str = raw.get("term", "1yr")
        try:
            term = CommitmentTerm(term_str)
        except ValueError:
            term = CommitmentTerm.ONE_YEAR

        # payment 파싱
        pay_str = raw.get("payment_option", "partial_upfront")
        try:
            payment = PaymentOption(pay_str)
        except ValueError:
            payment = PaymentOption.PARTIAL_UPFRONT

        monthly_cost = Decimal(str(raw.get("monthly_cost_usd", 0)))
        if monthly_cost <= 0:
            return None

        # 기본 필드
        instance_family = raw.get("instance_family")
        instance_type = raw.get("instance_type")
        # instance_family가 없으면 instance_type에서 추출
        if not instance_family and instance_type and "." in str(instance_type):
            instance_family = str(instance_type).split(".")[0]
        os_val = raw.get("os") or "Linux"
        tenancy_val = raw.get("tenancy") or "Shared"
        size_flex = is_size_flexible(commitment_type, instance_family, os_val, tenancy_val)
        if size_flex and instance_family and not instance_type:
            instance_type = get_smallest_instance_in_family(instance_family)

        service = raw.get("service", "")
        region = raw.get("region", "us-east-1")

        # discount_rate: PricingEngine에서 조회 (recommender의 인스턴스 재사용)
        discount_rate = self._pricing_engine.get_discount_rate(
            service=service,
            commitment_type=commitment_type.value,
            term=term.value,
            payment_option=payment.value,
            instance_type=instance_type,
            os=os_val,
            tenancy=tenancy_val,
            region=region,
        )
        # monthly_savings = monthly_cost × discount / (1 - discount)
        if discount_rate and discount_rate > 0:
            monthly_savings = monthly_cost * discount_rate / (Decimal("1") - discount_rate)
        else:
            monthly_savings = Decimal("0")

        return PurchaseItem(
            service=service,
            instance_family=instance_family,
            commitment_type=commitment_type,
            term=term,
            payment_option=payment,
            quantity=int(raw.get("quantity", 1)),
            hourly_commitment=monthly_cost / Decimal("730"),
            monthly_cost=monthly_cost,
            purchase_month=raw.get("purchase_date", ""),
            region=region,
            instance_type=instance_type,
            operating_system=os_val,
            tenancy=tenancy_val,
            size_flexible=size_flex,
            discount_rate=discount_rate,
            monthly_savings=monthly_savings,
        )


    # ── Chat API ─────────────────────────────────────────────────────────

    def chat(
        self,
        user_message: str,
        conversation_history: list[dict],
        analysis: "AnalysisResult",
        current_plans: list["PurchasePlan"],
        cur_data: "NormalizedCURData | None" = None,
    ) -> tuple[str, list["PurchasePlan"] | None]:
        """
        사용자 메시지에 응답한다.

        1단계: AI가 질문/설명인지, 계획 재생성 요청인지, CUR 분석 요청인지 판단
        2단계a: CUR 분석 필요 시 관련 레코드를 추출해서 AI에게 분석 요청
        2단계b: 재생성 필요 시 user_instruction을 create_xxxx_plan에 전달해 새 계획 생성

        Args:
            cur_data: 현재 세션의 NormalizedCURData (CUR 분석 질문 시 활용)

        Returns:
            (assistant_message, new_plans_or_None)
        """
        if not self._available:
            return "AI advisor is not available. Please check your AWS credentials.", None

        # ── 1단계: 재생성 필요 여부 판단 ────────────────────────────────
        intent_prompt = self._build_intent_prompt(
            user_message, conversation_history, analysis, current_plans
        )
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_id": self._model_id,
            "plan_type": "chat_intent",
            "request": {"system": intent_prompt, "user_message": user_message},
            "response": None,
            "error": None,
            "latency_ms": None,
        }
        start = datetime.now(timezone.utc)
        try:
            intent_response = self._client.converse(
                modelId=self._model_id,
                messages=[{"role": "user", "content": [{"text": intent_prompt}]}],
                inferenceConfig={"maxTokens": 2048, "temperature": 0.1},
            )
            intent_text = intent_response["output"]["message"]["content"][0]["text"]
            log_entry["response"] = {"text": intent_text, "usage": intent_response.get("usage", {})}
        except Exception as e:
            log_entry["error"] = str(e)
            intent_text = json.dumps({
                "needs_regeneration": False,
                "reply": f"AI 호출 오류가 발생했습니다: {str(e)[:200]}"
            })
        finally:
            elapsed = (datetime.now(timezone.utc) - start).total_seconds() * 1000
            log_entry["latency_ms"] = round(elapsed, 1)
            self._write_log(ts, log_entry)

        # intent 파싱
        _ERROR_REPLY = "죄송합니다, 응답을 처리하는 중 오류가 발생했습니다. 다시 시도해 주세요."

        def _looks_like_json(s: str) -> bool:
            """문자열에 JSON 구조가 포함되어 있는지 확인."""
            stripped = s.strip()
            return stripped.startswith("{") or stripped.startswith("[") or "{" in stripped

        try:
            text = intent_text.strip()
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0].strip()
            elif "```" in text:
                text = text.split("```")[1].split("```")[0].strip()
            parsed = json.loads(text)
            # 파싱 결과가 dict인지 확인 (list 등 다른 타입 방어)
            if not isinstance(parsed, dict):
                raise ValueError(f"Expected dict, got {type(parsed)}")
            intent_data = parsed
        except Exception:
            # JSON 파싱 실패 시: JSON처럼 보이는 텍스트는 사용자에게 노출하지 않음
            raw = intent_text.strip()
            fallback_reply = _ERROR_REPLY if _looks_like_json(raw) else raw
            intent_data = {"needs_regeneration": False, "reply": fallback_reply}

        needs_regen = intent_data.get("needs_regeneration", False)
        needs_cur = intent_data.get("needs_cur_analysis", False)
        needs_clarification = intent_data.get("needs_clarification", False)
        reply_text = intent_data.get("reply", "")
        instruction = intent_data.get("instruction", user_message)
        trigger = intent_data.get("trigger", "AI 추천")
        cur_query = intent_data.get("cur_query", user_message)

        # ── CUR 데이터 분석 경로 ─────────────────────────────────────────
        if needs_cur and not needs_regen:
            if cur_data is None:
                return "CUR 데이터가 로드되지 않았습니다. 먼저 데이터를 업로드해 주세요.", None
            cur_answer = self._analyze_cur_data(cur_data, cur_query, analysis)
            return cur_answer, None

        # ── 애매한 경우: 사용자에게 확인 ────────────────────────────────
        if needs_clarification:
            return reply_text or "새로운 계획을 생성할까요? 원하시면 '생성해줘' 또는 '바꿔줘'라고 말씀해 주세요.", None

        if not needs_regen:
            # reply가 있으면 그대로 반환, 없으면 intent_text를 사용하되 JSON이면 오류 메시지로
            if reply_text:
                return reply_text, None
            raw = intent_text.strip()
            return (_ERROR_REPLY if _looks_like_json(raw) else raw), None

        # ── 2단계: create_xxxx_plan으로 새 계획 생성 ────────────────────
        # import here to avoid circular
        from .recommender import PlanRecommender
        recommender = PlanRecommender()
        recommender._ai = self  # 동일 AI 인스턴스 재사용

        # 직전 계획에서 각 플랜 타입별 이전 버전 찾기
        def find_prev(name: str):
            return next((p for p in current_plans if p.plan_name == name), None)

        new_bal = recommender.create_balanced_plan(
            analysis, analysis.preferences,
            user_instruction=instruction,
            previous_plan=find_prev("Balanced Plan"),
        )
        new_cost = recommender.create_cost_optimized_plan(
            analysis, analysis.preferences,
            user_instruction=instruction,
            previous_plan=find_prev("Cost-Optimized Plan"),
        )
        new_flex = recommender.create_flexibility_plan(
            analysis, analysis.preferences,
            user_instruction=instruction,
            previous_plan=find_prev("Flexibility Plan"),
        )
        new_plans = [new_bal, new_cost, new_flex]

        # 응답 메시지 구성
        response_msg = reply_text or f"요청하신 조건({instruction})을 반영하여 새 계획을 생성했습니다."
        response_msg += f"\n\n✅ **새 계획 생성 완료** — {trigger}"
        response_msg += f"\n- Balanced Plan: {len(new_bal.items)}개 항목, 연간 절감 ${float(new_bal.total_annual_savings):,.0f}"
        response_msg += f"\n- Cost-Optimized Plan: {len(new_cost.items)}개 항목, 연간 절감 ${float(new_cost.total_annual_savings):,.0f}"
        response_msg += f"\n- Flexibility Plan: {len(new_flex.items)}개 항목, 연간 절감 ${float(new_flex.total_annual_savings):,.0f}"

        return response_msg, new_plans

    def _build_intent_prompt(
        self,
        user_message: str,
        conversation_history: list[dict],
        analysis: "AnalysisResult",
        current_plans: list["PurchasePlan"],
    ) -> str:
        """사용자 메시지가 계획 재생성을 요구하는지 판단하는 프롬프트."""
        context = self._build_context(analysis, analysis.preferences)

        plans_summary = []
        for plan in current_plans:
            plans_summary.append(
                f"- {plan.plan_name}: {len(plan.items)}개 항목, "
                f"연간 구매비용 ${float(plan.total_annual_cost):,.0f}, "
                f"연간 절감액 ${float(plan.total_annual_savings):,.0f}"
            )

        history_text = ""
        for msg in conversation_history[-6:]:
            role = "User" if msg["role"] == "user" else "AI"
            content = msg["content"]
            if "```plan_update" in content:
                content = content[:content.find("```plan_update")].strip()
            history_text += f"{role}: {content[:200]}\n"

        return f"""You are an AWS cost optimization expert. Analyze the user's message and determine if it requires regenerating purchase plans.

{context}

## Current Plans Summary
{chr(10).join(plans_summary)}

## Recent Conversation
{history_text}

## User's Latest Message
{user_message}

## Task
Determine if the user is:
1. Asking a question or requesting explanation → needs_regeneration: false
2. Requesting a change to the purchase plans (e.g., change term, change instance type, adjust coverage, change strategy) → needs_regeneration: true
3. Asking a question that requires analyzing raw CUR data (e.g., specific instance types, usage patterns, which instances are master/data nodes, detailed usage breakdown by instance) → needs_cur_analysis: true

**CRITICAL RULE**: Only set needs_regeneration=true when the user gives an EXPLICIT COMMAND or IMPERATIVE request to modify the plans.
- Commands that trigger regeneration: "바꿔줘", "변경해줘", "해줘", "수정해줘", "적용해줘", "생성해줘", "만들어줘", "최적화해줘", "조정해줘", or English equivalents like "change", "update", "apply", "regenerate", "optimize"
- Questions that do NOT trigger regeneration: "왜", "어떻게", "뭐야", "어떤", "얼마나", "가능해?", "좋아?", "맞아?", "어때?", or any sentence ending with "?" or "야?", "이야?", "인가?", "까?", "나요?", "어요?"
- When in doubt, set needs_clarification: true and ask the user if they want to regenerate plans

If needs_regeneration is true, extract the specific instruction to pass to the plan generation AI.
If needs_cur_analysis is true, set needs_regeneration to false and provide a reply indicating you will analyze the CUR data.
If needs_clarification is true, set needs_regeneration to false and ask the user in the reply field whether they want to regenerate plans.

Respond with JSON ONLY:
{{
  "needs_regeneration": true|false,
  "needs_cur_analysis": true|false,
  "needs_clarification": true|false,
  "reply": "Korean response to the user (explanation if no regen, clarification question if ambiguous, or brief acknowledgment if regen)",
  "instruction": "Specific instruction for plan regeneration (only if needs_regeneration=true). Be precise and actionable.",
  "trigger": "Short label for this version (e.g., '3년 약정으로 변경', 'EC2 t2→t3 변경')",
  "cur_query": "Specific question to answer from CUR data (only if needs_cur_analysis=true)"
}}"""

    def _build_chat_system_prompt(
        self,
        analysis: "AnalysisResult",
        current_plans: list["PurchasePlan"],
    ) -> str:
        """Chat용 시스템 프롬프트 생성."""
        context = self._build_context(analysis, analysis.preferences)

        plans_summary = []
        for plan in current_plans:
            items_summary = []
            for item in plan.items:
                items_summary.append(
                    f"  - {item.service} {item.commitment_type.value} "
                    f"{item.instance_type or 'N/A'} {item.term.value} "
                    f"{item.payment_option.value} ${float(item.monthly_cost):.2f}/mo "
                    f"savings=${float(item.monthly_savings):.2f}/mo"
                )
            plans_summary.append(
                f"### {plan.plan_name}\n"
                f"Description: {plan.plan_description.split(chr(10))[0]}\n"
                f"Annual Cost: ${float(plan.total_annual_cost):,.0f}\n"
                f"Annual Savings: ${float(plan.total_annual_savings):,.0f}\n"
                f"Items:\n" + "\n".join(items_summary)
            )

        return f"""You are an AWS cost optimization expert helping a user understand and optimize their RI/SP purchase plans.

{context}

## Current Purchase Plans
{chr(10).join(plans_summary)}

## Your Role
1. Answer questions about why specific items were recommended
2. Explain trade-offs between different commitment types
3. Suggest optimizations based on user feedback
4. When the user asks to modify plans or try different strategies, generate updated plans

## Response Format
- For explanations/questions: respond in plain text (Korean or English based on user's language)
- When generating NEW plans based on user request, include a JSON block at the END of your response:

```plan_update
{{
  "trigger": "brief description of what changed",
  "plans": [
    {{
      "plan_name": "...",
      "plan_description": "...",
      "items": [
        {{
          "service": "AmazonEC2",
          "commitment_type": "standard_ri|convertible_ri|compute_sp|ec2_instance_sp|database_sp|sagemaker_sp|redshift_serverless_reservation",
          "instance_family": "t2",
          "instance_type": "t2.nano",
          "os": "Linux",
          "tenancy": "Shared",
          "size_flexible": true,
          "term": "1yr|3yr",
          "payment_option": "all_upfront|partial_upfront|no_upfront",
          "region": "us-east-1",
          "quantity": 1,
          "monthly_cost_usd": 10.0,
          "purchase_date": "2026-03-01"
        }}
      ]
    }}
  ]
}}
```

Only include the plan_update block when the user explicitly asks to change/optimize plans.
Keep the same 3 plan structure (Flexibility, Cost-Optimized, Balanced) unless user asks otherwise.
"""

    def _build_chat_messages(
        self,
        history: list[dict],
        user_message: str,
    ) -> list[dict]:
        """대화 히스토리를 Bedrock Converse API 형식으로 변환."""
        messages = []
        for msg in history:
            role = msg["role"]
            content = msg["content"]
            # plan_update 블록은 메시지에서 제거 (컨텍스트 절약)
            if "```plan_update" in content:
                content = content[:content.find("```plan_update")].strip()
            if content:
                messages.append({"role": role, "content": [{"text": content}]})
        messages.append({"role": "user", "content": [{"text": user_message}]})
        return messages

    def _extract_plan_update(
        self,
        response_text: str,
        analysis: "AnalysisResult",
        current_plans: list["PurchasePlan"],
    ) -> list["PurchasePlan"] | None:
        """
        응답에서 plan_update JSON 블록을 추출해 PurchasePlan 목록으로 변환.

        AI가 반환하는 items는 변경/추가 항목만 포함할 수 있으므로,
        기존 계획의 항목과 병합한다.
        """
        if "```plan_update" not in response_text:
            return None

        try:
            json_str = response_text.split("```plan_update")[1].split("```")[0].strip()
            data = json.loads(json_str)
            raw_plans = data.get("plans", [])
            if not raw_plans:
                return None

            from .models import PurchasePlan, PlanCoverageResult
            from .pricing import PricingEngine
            pricing = PricingEngine()

            # 기존 계획을 이름으로 인덱싱
            current_by_name = {p.plan_name: p for p in current_plans}

            new_plans = []
            for rp in raw_plans:
                plan_name = rp.get("plan_name", "AI Plan")
                raw_items = rp.get("items", [])

                # AI가 반환한 새 항목 파싱
                new_items = []
                for raw_item in raw_items:
                    item = self._raw_to_purchase_item(raw_item, {})
                    if item:
                        discount = pricing.get_discount_rate(
                            service=item.service,
                            commitment_type=item.commitment_type.value,
                            term=item.term.value,
                            payment_option=item.payment_option.value,
                            instance_type=item.instance_type,
                            os=item.operating_system,
                            tenancy=item.tenancy,
                            region=item.region,
                        )
                        from dataclasses import replace as dc_replace
                        od_monthly = Decimal("0")
                        cov = analysis.coverage.get(item.service)
                        if cov:
                            od_monthly = cov.on_demand_cost / Decimal("12")
                        monthly_savings = od_monthly * discount
                        item = dc_replace(
                            item,
                            discount_rate=discount,
                            monthly_savings=monthly_savings,
                        )
                        new_items.append(item)

                # 기존 계획이 있으면 기존 항목 + 새 항목 병합
                # (같은 service+commitment_type+instance_type 조합은 새 항목으로 교체)
                existing_plan = current_by_name.get(plan_name)
                if existing_plan and new_items:
                    # 새 항목의 키 집합
                    new_keys = {
                        (i.service, i.commitment_type, i.instance_type)
                        for i in new_items
                    }
                    # 기존 항목 중 새 항목과 겹치지 않는 것만 유지
                    kept_items = [
                        i for i in existing_plan.items
                        if (i.service, i.commitment_type, i.instance_type) not in new_keys
                    ]
                    merged_items = kept_items + new_items
                elif new_items:
                    merged_items = new_items
                elif existing_plan:
                    # 새 항목이 없으면 기존 계획 유지
                    merged_items = existing_plan.items
                else:
                    continue

                total_annual_cost = sum(i.monthly_cost * 12 for i in merged_items)
                total_savings = sum(i.monthly_savings * 12 for i in merged_items)
                total_od = Decimal(str(sum(
                    float(cov.on_demand_cost) * 12
                    for cov in analysis.coverage.values()
                    if cov
                )))
                savings_pct = (
                    total_savings / total_od * Decimal("100")
                    if total_od > 0 else Decimal("0")
                )
                timeline: dict[str, list] = {}
                for item in merged_items:
                    timeline.setdefault(item.purchase_month, []).append(item)

                new_plans.append(PurchasePlan(
                    plan_name=plan_name,
                    plan_description=rp.get("plan_description", existing_plan.plan_description if existing_plan else "AI-generated plan"),
                    items=merged_items,
                    coverage_results=existing_plan.coverage_results if existing_plan else [],
                    total_annual_cost=total_annual_cost,
                    total_annual_savings=Decimal(str(total_savings)),
                    savings_vs_on_demand_pct=savings_pct,
                    total_unused_commitment_cost=Decimal("0"),
                    monthly_purchase_timeline=timeline,
                ))

            # 기존 계획 중 AI가 업데이트하지 않은 것은 그대로 유지
            updated_names = {p.plan_name for p in new_plans}
            for existing in current_plans:
                if existing.plan_name not in updated_names:
                    new_plans.append(existing)

            # 원래 순서 유지 (Flexibility, Cost-Optimized, Balanced)
            order = {p.plan_name: i for i, p in enumerate(current_plans)}
            new_plans.sort(key=lambda p: order.get(p.plan_name, 99))

            return new_plans if new_plans else None

        except Exception as e:
            logger.warning(f"Failed to extract plan update: {e}")
            return None

    def _analyze_cur_data(
        self,
        cur_data: "NormalizedCURData",
        query: str,
        analysis: "AnalysisResult",
    ) -> str:
        """
        CUR 레코드를 집계/요약해서 사용자 질문에 답변한다.

        레코드 원본 대신 pandas 집계 결과를 프롬프트에 포함해서 토큰 수를 최소화.
        """
        if not self._available:
            return "AI 어드바이저를 사용할 수 없습니다."

        import pandas as pd

        # NormalizedCURRecord → DataFrame 변환
        rows = []
        for rec in cur_data.records:
            rows.append({
                "date": rec.usage_start_date.strftime("%Y-%m"),
                "service": rec.product_code,
                "usage_type": rec.usage_type,
                "line_item_type": rec.line_item_type,
                "usage_amount": float(rec.usage_amount),
                "cost": float(rec.unblended_cost),
                "has_ri": bool(rec.reservation_arn),
                "has_sp": bool(rec.savings_plan_arn),
                "instance_family": rec.instance_family or "",
            })

        if not rows:
            return "CUR 데이터에 레코드가 없습니다."

        df = pd.DataFrame(rows)

        # 질문 키워드로 관련 행 필터링
        query_lower = query.lower()
        keywords = [w for w in query_lower.split() if len(w) > 2]

        mask = pd.Series([False] * len(df))
        for kw in keywords:
            mask |= (
                df["usage_type"].str.lower().str.contains(kw, na=False) |
                df["service"].str.lower().str.contains(kw, na=False) |
                df["instance_family"].str.lower().str.contains(kw, na=False)
            )

        filtered_df = df[mask] if mask.any() else df

        # usage_type × line_item_type 기준 집계 (최대 50행)
        agg = (
            filtered_df
            .groupby(["service", "usage_type", "line_item_type"], as_index=False)
            .agg(
                total_usage=("usage_amount", "sum"),
                total_cost=("cost", "sum"),
                ri_covered=("has_ri", "sum"),
                sp_covered=("has_sp", "sum"),
                record_count=("cost", "count"),
            )
            .sort_values("total_cost", ascending=False)
            .head(50)
        )

        # 텍스트 테이블로 변환
        agg_lines = ["service | usage_type | line_item_type | total_usage | total_cost($) | ri_records | sp_records | count"]
        agg_lines.append("-" * 100)
        for _, row in agg.iterrows():
            agg_lines.append(
                f"{row['service']} | {row['usage_type']} | {row['line_item_type']} | "
                f"{row['total_usage']:.2f} | {row['total_cost']:.4f} | "
                f"{int(row['ri_covered'])} | {int(row['sp_covered'])} | {int(row['record_count'])}"
            )
        agg_text = "\n".join(agg_lines)

        # 커버리지 요약
        coverage_lines = []
        for svc, cov in analysis.coverage.items():
            if cov:
                coverage_lines.append(
                    f"- {svc}: total=${float(cov.total_cost):.2f}/mo, "
                    f"coverage={float(cov.total_coverage_pct):.1f}% "
                    f"(RI={float(cov.ri_coverage_pct):.1f}%, SP={float(cov.sp_coverage_pct):.1f}%)"
                )

        prompt = f"""You are an AWS cost optimization expert analyzing CUR (Cost and Usage Report) data.

## Service Coverage Summary
{chr(10).join(coverage_lines)}

## CUR Data Aggregated by usage_type × line_item_type
(Filtered by query keywords, top 50 rows by cost, {len(filtered_df):,} matching records out of {len(df):,} total)
{agg_text}

## User Question
{query}

Answer the user's question based on the aggregated CUR data above.
- Be specific and reference actual usage_type values from the data
- line_item_type "DiscountedUsage" = RI covered, "SavingsPlanCoveredUsage" = SP covered, "Usage" = On-Demand
- Respond in Korean"""

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_id": self._model_id,
            "plan_type": "cur_analysis",
            "request": {"query": query, "filtered_records": len(filtered_df), "total_records": len(df)},
            "response": None,
            "error": None,
            "latency_ms": None,
        }
        start = datetime.now(timezone.utc)
        try:
            response = self._client.converse(
                modelId=self._model_id,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 1024, "temperature": 0.2},
            )
            result = response["output"]["message"]["content"][0]["text"]
            log_entry["response"] = {"text": result, "usage": response.get("usage", {})}
            return result
        except Exception as e:
            log_entry["error"] = str(e)
            logger.warning(f"CUR analysis failed: {e}")
            return f"CUR 데이터 분석 중 오류가 발생했습니다: {e}"
        finally:
            elapsed = (datetime.now(timezone.utc) - start).total_seconds() * 1000
            log_entry["latency_ms"] = round(elapsed, 1)
            self._write_log(ts, log_entry)

    def compare_plan_versions(
        self,
        current_plans: list["PurchasePlan"],
        compare_plans: list["PurchasePlan"],
        current_label: str,
        compare_label: str,
    ) -> str:
        """
        두 버전의 구매 계획을 AI로 비교 분석한다.

        Returns:
            Korean analysis text
        """
        if not self._available:
            return "AI 비교 분석을 사용할 수 없습니다."

        def format_plans(plans: list["PurchasePlan"], label: str) -> str:
            lines = [f"## {label}"]
            for plan in plans:
                lines.append(f"### {plan.plan_name}")
                lines.append(f"- 연간 구매비용: ${float(plan.total_annual_cost):,.0f}")
                lines.append(f"- 연간 절감액: ${float(plan.total_annual_savings):,.0f}")
                lines.append(f"- 항목 수: {len(plan.items)}")
                for item in plan.items:
                    lines.append(
                        f"  - {item.service} {item.commitment_type.value}"
                        f" {item.instance_type or 'N/A'}"
                        f" {item.term.value} {item.payment_option.value}"
                        f" qty={item.quantity}"
                        f" ${float(item.monthly_cost):.2f}/mo"
                        f" discount={float(item.discount_rate or 0)*100:.1f}%"
                    )
            return "\n".join(lines)

        prompt = f"""You are an AWS cost optimization expert. Compare these two versions of purchase plans and provide a concise analysis in Korean.

{format_plans(current_plans, f"현재 버전: {current_label}")}

{format_plans(compare_plans, f"비교 버전: {compare_label}")}

Analyze the differences between the two versions:
1. What changed (added/removed/modified items)
2. Cost impact (which version is cheaper and by how much)
3. Savings impact (which version saves more)
4. Trade-offs (flexibility vs cost, risk considerations)
5. Recommendation (which version is better and why)

Respond in Korean, concisely (5-8 sentences total). Use bullet points for clarity."""

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_id": self._model_id,
            "plan_type": "version_compare",
            "request": {"prompt": prompt},
            "response": None,
            "error": None,
            "latency_ms": None,
        }
        start = datetime.now(timezone.utc)
        try:
            response = self._client.converse(
                modelId=self._model_id,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 1024, "temperature": 0.2},
            )
            result = response["output"]["message"]["content"][0]["text"]
            log_entry["response"] = {"text": result, "usage": response.get("usage", {})}
            return result
        except Exception as e:
            log_entry["error"] = str(e)
            logger.warning(f"Version compare failed: {e}")
            return f"AI 비교 분석 오류: {e}"
        finally:
            elapsed = (datetime.now(timezone.utc) - start).total_seconds() * 1000
            log_entry["latency_ms"] = round(elapsed, 1)
            self._write_log(ts, log_entry)
