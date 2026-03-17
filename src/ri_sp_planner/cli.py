"""Command-line interface for RI/SP Purchase Planner."""

import argparse
import sys
from pathlib import Path

from .agent import RISPPurchasePlannerAgent


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description="AWS Reserved Instances & Savings Plans Purchase Planner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Analyze from local CSV file
  ri-sp-planner --file data/cur_report.csv
  
  # Analyze from S3
  ri-sp-planner --s3 s3://my-bucket/cur/report.csv
  
  # Analyze from Athena table
  ri-sp-planner --athena my_database.cur_table
  
  # Specify preferences
  ri-sp-planner --file data/cur_report.csv \\
    --strategy mixed \\
    --target-coverage 85 \\
    --term 1yr \\
    --payment no_upfront \\
    --regions us-east-1 us-west-2
  
  # Export to all formats
  ri-sp-planner --file data/cur_report.csv --export all
        """
    )
    
    # Data source arguments (mutually exclusive)
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument(
        "--file",
        metavar="PATH",
        help="Path to CUR CSV or Parquet file"
    )
    source_group.add_argument(
        "--s3",
        metavar="URI",
        help="S3 URI to CUR file (e.g., s3://bucket/path/to/cur.csv)"
    )
    source_group.add_argument(
        "--athena",
        metavar="TABLE",
        help="Athena table in format: database.table"
    )
    
    # File format (only for --file)
    parser.add_argument(
        "--format",
        choices=["csv", "parquet"],
        default="csv",
        help="File format (default: csv)"
    )
    
    # User preferences
    parser.add_argument(
        "--strategy",
        choices=["ri_only", "sp_only", "mixed"],
        help="Purchase strategy (default: mixed)"
    )
    parser.add_argument(
        "--target-coverage",
        type=float,
        metavar="PCT",
        help="Target coverage percentage (default: 80)"
    )
    parser.add_argument(
        "--term",
        choices=["1yr", "3yr"],
        help="Commitment term preference (default: mixed)"
    )
    parser.add_argument(
        "--payment",
        choices=["all_upfront", "partial_upfront", "no_upfront"],
        help="Payment option preference (default: mixed)"
    )
    parser.add_argument(
        "--regions",
        nargs="+",
        metavar="REGION",
        help="Target AWS regions (e.g., us-east-1 us-west-2)"
    )
    
    # Output options
    parser.add_argument(
        "--output-dir",
        default="output",
        metavar="DIR",
        help="Output directory for reports (default: output)"
    )
    parser.add_argument(
        "--export",
        choices=["json", "csv", "excel", "all"],
        default="json",
        help="Export format (default: json)"
    )
    
    # Parse arguments
    args = parser.parse_args()
    
    # Determine data source and type
    if args.file:
        data_source = args.file
        source_type = "file"
        file_format = args.format
    elif args.s3:
        data_source = args.s3
        source_type = "s3"
        file_format = "csv"  # Will be auto-detected
    elif args.athena:
        data_source = args.athena
        source_type = "athena"
        file_format = "csv"
    else:
        parser.error("No data source specified")
        return 1
    
    # Create and run agent
    try:
        agent = RISPPurchasePlannerAgent()
        
        result = agent.run(
            data_source=data_source,
            source_type=source_type,
            file_format=file_format,
            strategy=args.strategy,
            target_coverage=args.target_coverage,
            term=args.term,
            payment=args.payment,
            regions=args.regions,
            output_dir=args.output_dir,
            export_format=args.export,
        )
        
        print("\n✓ Analysis completed successfully!")
        print(f"  Generated {len(result.plans)} purchase plans")
        print(f"  Reports saved to: {args.output_dir}/")
        
        return 0
        
    except FileNotFoundError as e:
        print(f"\n✗ File not found: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"\n✗ Invalid input: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
