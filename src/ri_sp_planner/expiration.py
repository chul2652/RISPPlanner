"""Expiration tracking for Reserved Instances and Savings Plans."""

from datetime import date, timedelta
from decimal import Decimal

from .models import (
    ExistingCommitment,
    ExpiringCommitment,
    ExpirationTimeline,
    MonthlyCoverageProjection,
    NormalizedCURData,
    ServiceCoverage,
    SupplementaryData,
)


class ExpirationTracker:
    """Tracks expiration dates of Reserved Instances and Savings Plans."""

    def build_timeline(
        self,
        cur_data: NormalizedCURData,
        supplementary: SupplementaryData | None,
    ) -> ExpirationTimeline:
        """
        Build expiration timeline from CUR data and supplementary data.

        Args:
            cur_data: Normalized CUR data
            supplementary: Supplementary data from AWS APIs (optional)

        Returns:
            ExpirationTimeline with all commitments sorted by expiration date
        """
        commitments: list[ExistingCommitment] = []

        # Get commitments from supplementary data if available
        if supplementary and supplementary.existing_commitments:
            commitments = supplementary.existing_commitments

        # CUR에서 ARN별 월 coverage 비용 집계 (EffectiveCost 기반)
        # 만료 시 On-Demand로 전환되는 실제 비용 = coverage 영향
        from datetime import timedelta
        from collections import defaultdict

        cutoff_date = cur_data.end_date - timedelta(days=30)
        arn_monthly_coverage: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

        for record in cur_data.records:
            if record.usage_start_date.date() < cutoff_date:
                continue
            if record.line_item_type == "DiscountedUsage" and record.reservation_arn:
                arn_monthly_coverage[record.reservation_arn] += (
                    record.ri_effective_cost or record.unblended_cost
                )
            elif record.line_item_type == "SavingsPlanCoveredUsage" and record.savings_plan_arn:
                arn_monthly_coverage[record.savings_plan_arn] += (
                    record.sp_effective_cost or record.unblended_cost
                )

        # Create expiring commitments with days until expiry
        today = date.today()
        expiring_commitments: list[ExpiringCommitment] = []

        for commitment in commitments:
            days_until_expiry = (commitment.end_date - today).days

            # Coverage 영향: CUR에서 해당 ARN이 실제로 커버하고 있는 월 비용
            # 이 값이 만료 시 On-Demand로 전환되는 금액
            cur_coverage = arn_monthly_coverage.get(commitment.arn, Decimal("0"))
            monthly_coverage_impact = cur_coverage if cur_coverage > 0 else commitment.monthly_cost

            expiring_commitments.append(
                ExpiringCommitment(
                    commitment=commitment,
                    days_until_expiry=days_until_expiry,
                    monthly_coverage_impact=monthly_coverage_impact,
                )
            )

        # Sort by expiration date (ascending)
        expiring_commitments.sort(key=lambda x: x.commitment.end_date)

        # Group by month (YYYY-MM format)
        monthly_expirations: dict[str, list[ExpiringCommitment]] = {}
        for exp_commitment in expiring_commitments:
            month_key = exp_commitment.commitment.end_date.strftime("%Y-%m")
            if month_key not in monthly_expirations:
                monthly_expirations[month_key] = []
            monthly_expirations[month_key].append(exp_commitment)

        return ExpirationTimeline(
            commitments=expiring_commitments,
            monthly_expirations=monthly_expirations,
        )

    def get_expiring_within(
        self,
        timeline: ExpirationTimeline,
        months: int = 12,
    ) -> list[ExpiringCommitment]:
        """
        Get commitments expiring within specified number of months.

        Args:
            timeline: Expiration timeline
            months: Number of months to look ahead (default: 12)

        Returns:
            List of commitments expiring within the specified period
        """
        today = date.today()
        # Use 365 days for 12 months to match calendar year
        # For other months, use approximate 30.42 days per month (365/12)
        if months == 12:
            cutoff_days = 365
        else:
            cutoff_days = int(months * 30.42)

        expiring_within = [
            commitment
            for commitment in timeline.commitments
            if 0 <= commitment.days_until_expiry <= cutoff_days
        ]

        return expiring_within

    def predict_coverage_changes(
        self,
        timeline: ExpirationTimeline,
        current_coverage: dict[str, ServiceCoverage],
    ) -> dict[str, list[MonthlyCoverageProjection]]:
        """
        Predict monthly coverage changes due to expirations.

        Args:
            timeline: Expiration timeline
            current_coverage: Current coverage by service

        Returns:
            Dictionary mapping service to list of monthly coverage projections
        """
        # Group commitments by service
        service_commitments: dict[str, list[ExpiringCommitment]] = {}
        for exp_commitment in timeline.commitments:
            service = exp_commitment.commitment.service
            if service not in service_commitments:
                service_commitments[service] = []
            service_commitments[service].append(exp_commitment)

        # Calculate projections for each service
        projections: dict[str, list[MonthlyCoverageProjection]] = {}

        for service, commitments in service_commitments.items():
            service_projections: list[MonthlyCoverageProjection] = []

            # Get current coverage for this service
            current_cov = current_coverage.get(service)
            if not current_cov:
                continue

            # Start with current coverage
            # Calculate actual current coverage from costs to ensure consistency
            if current_cov.total_cost > Decimal("0"):
                current_covered_cost = (
                    current_cov.ri_covered_cost + current_cov.sp_covered_cost
                )
                current_coverage_pct = (
                    current_covered_cost / current_cov.total_cost * Decimal("100")
                )
            else:
                current_covered_cost = Decimal("0")
                current_coverage_pct = Decimal("0")

            # Track coverage changes month by month
            monthly_expirations = timeline.monthly_expirations
            sorted_months = sorted(monthly_expirations.keys())

            prev_coverage_pct = current_coverage_pct

            for month in sorted_months:
                month_commitments = [
                    c for c in monthly_expirations[month] if c.commitment.service == service
                ]

                if not month_commitments:
                    continue

                # Calculate coverage impact for this month
                total_impact = sum(
                    c.monthly_coverage_impact for c in month_commitments
                )

                # Estimate new coverage after expiration
                # Assuming total cost remains constant
                if current_cov.total_cost > Decimal("0"):
                    new_covered_cost = current_covered_cost - total_impact
                    # Ensure covered cost doesn't go below 0
                    new_covered_cost = max(Decimal("0"), new_covered_cost)
                    new_coverage_pct = (
                        new_covered_cost / current_cov.total_cost * Decimal("100")
                    )
                else:
                    new_coverage_pct = Decimal("0")

                coverage_delta = new_coverage_pct - prev_coverage_pct

                service_projections.append(
                    MonthlyCoverageProjection(
                        month=month,
                        projected_coverage_pct=new_coverage_pct,
                        expiring_commitments=month_commitments,
                        coverage_delta=coverage_delta,
                    )
                )

                # Update for next iteration
                prev_coverage_pct = new_coverage_pct
                current_covered_cost = new_covered_cost

            projections[service] = service_projections

        return projections

