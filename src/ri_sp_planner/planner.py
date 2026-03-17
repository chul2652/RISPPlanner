"""Purchase planning logic for Reserved Instances & Savings Plans."""

import warnings
from decimal import Decimal

from .models import (
    CommitmentTerm,
    ExpirationTimeline,
    PaymentOption,
    PurchasePlan,
    PurchaseStrategy,
    ServiceCoverage,
    ServicePricing,
    ServiceUtilization,
    UserPreferences,
)


class PurchasePlanner:
    """
    Coordinates purchase plan generation based on user preferences.
    
    This component collects user preferences and orchestrates the generation
    of purchase plans by combining coverage analysis, utilization data,
    expiration timeline, and pricing information.
    """

    def collect_preferences(
        self,
        strategy: PurchaseStrategy | None = None,
        target_coverage_pct: Decimal | None = None,
        term_preference: CommitmentTerm | None = None,
        payment_preference: PaymentOption | None = None,
        target_regions: list[str] | None = None,
    ) -> UserPreferences:
        """
        Collect user preferences for purchase planning.
        
        Applies default values when preferences are not specified:
        - target_coverage_pct defaults to 80% (Requirement 4.7)
        
        Issues warnings for potentially problematic configurations:
        - Warns when target_coverage_pct exceeds 95% (Requirement 9.3)
        
        Args:
            strategy: Purchase strategy (RI_ONLY, SP_ONLY, MIXED)
            target_coverage_pct: Target coverage percentage (default: 80)
            term_preference: Preferred commitment term (1yr, 3yr, or None for mixed)
            payment_preference: Preferred payment option (or None for mixed)
            target_regions: List of target AWS regions
            
        Returns:
            UserPreferences object with collected or default values
            
        Validates:
            Requirements 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 9.3
        """
        # Apply default target coverage of 80% (Requirement 4.7)
        if target_coverage_pct is None:
            target_coverage_pct = Decimal("80")
        
        # Warn if target coverage exceeds 95% (Requirement 9.3)
        if target_coverage_pct > Decimal("95"):
            warnings.warn(
                f"Target coverage of {target_coverage_pct}% exceeds 95%. "
                "This may result in high unused commitment cost (waste). "
                "Recommended coverage range is 70%-90%.",
                UserWarning,
                stacklevel=2
            )
        
        # Default strategy to MIXED if not specified
        if strategy is None:
            strategy = PurchaseStrategy.MIXED
        
        # Default to empty regions list if not specified
        if target_regions is None:
            target_regions = []
        
        return UserPreferences(
            strategy=strategy,
            target_coverage_pct=target_coverage_pct,
            term_preference=term_preference,
            payment_preference=payment_preference,
            target_regions=target_regions,
        )

    def generate_plans(
        self,
        preferences: UserPreferences,
        coverage: dict[str, ServiceCoverage],
        utilization: dict[str, ServiceUtilization],
        timeline: ExpirationTimeline,
        pricing: dict[str, ServicePricing] | None = None,
    ) -> list[PurchasePlan]:
        """
        Generate purchase plans based on preferences and analysis results.
        
        Coordinates the generation of at least 3 purchase plans by combining:
        - User preferences (strategy, target coverage, term, payment, regions)
        - Current coverage and utilization analysis
        - Expiration timeline for renewal timing
        - Pricing data for cost calculations (optional)
        
        Args:
            preferences: User preferences for purchase planning
            coverage: Service-level coverage analysis
            utilization: Service-level utilization analysis
            timeline: Expiration timeline for existing commitments
            pricing: Optional pricing data from AWS APIs
            
        Returns:
            List of at least 3 PurchasePlan objects
            
        Validates:
            Requirements 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 6.1
        """
        # TODO: Implement plan generation logic
        # This will be implemented in subsequent tasks (8.2, 8.3, 8.4)
        # For now, return empty list to satisfy the interface
        return []
