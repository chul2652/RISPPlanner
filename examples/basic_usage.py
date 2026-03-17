#!/usr/bin/env python3
"""Basic usage example for RI/SP Purchase Planner."""

import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.ri_sp_planner.agent import RISPPurchasePlannerAgent


def main():
    """Run a basic analysis example."""
    # Initialize the agent
    agent = RISPPurchasePlannerAgent()
    
    # Run analysis with a sample CUR file
    result = agent.run(
        data_source="data/sample_cur.csv",
        source_type="file",
        file_format="csv",
        strategy="mixed",
        target_coverage=80.0,
        term="1yr",
        payment="no_upfront",
        regions=["us-east-1", "us-west-2"],
        output_dir="output",
        export_format="all",
    )
    
    # Display summary
    print("\n" + "=" * 80)
    print("Analysis Summary")
    print("=" * 80)
    
    print(f"\nServices Analyzed: {len(result.coverage)}")
    for service, coverage in result.coverage.items():
        print(f"  {service}:")
        print(f"    Total Coverage: {coverage.total_coverage_pct:.1f}%")
        print(f"    RI Coverage: {coverage.ri_coverage_pct:.1f}%")
        print(f"    SP Coverage: {coverage.sp_coverage_pct:.1f}%")
        print(f"    Total Cost: ${coverage.total_cost:.2f}")
    
    print(f"\nPurchase Plans Generated: {len(result.plans)}")
    for plan in result.plans:
        print(f"  {plan.plan_name}:")
        print(f"    Items: {len(plan.items)}")
        print(f"    Annual Cost: ${plan.total_annual_cost:.2f}")
        print(f"    Annual Savings: ${plan.total_annual_savings:.2f}")
        print(f"    Savings vs On-Demand: {plan.savings_vs_on_demand_pct:.1f}%")
    
    print("\n" + "=" * 80)


if __name__ == "__main__":
    main()
