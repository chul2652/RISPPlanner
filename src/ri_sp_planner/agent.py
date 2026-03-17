"""Main agent workflow for RI/SP Purchase Planner."""

import logging
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .coverage import CoverageAnalyzer
from .expiration import ExpirationTracker
from .ingestion import DataIngestionEngine
from .models import (
    AnalysisResult,
    CommitmentTerm,
    DataSourceType,
    NormalizedCURData,
    PaymentOption,
    PurchaseStrategy,
    SupplementaryData,
)
from .notification import NotificationManager
from .planner import PurchasePlanner
from .recommender import PlanRecommender
from .report import ReportGenerator


logger = logging.getLogger(__name__)


class RISPPurchasePlannerAgent:
    """
    Main agent for Reserved Instances & Savings Plans purchase planning.
    
    Orchestrates the complete workflow:
    1. Data collection from various sources
    2. Coverage and utilization analysis
    3. Expiration tracking
    4. Purchase plan generation
    5. Report generation and notification management
    
    Validates: All system requirements
    """

    def __init__(self):
        """Initialize the agent with all required components."""
        self.ingestion_engine = DataIngestionEngine()
        self.coverage_analyzer = CoverageAnalyzer()
        self.expiration_tracker = ExpirationTracker()
        self.purchase_planner = PurchasePlanner()
        self.plan_recommender = PlanRecommender()
        self.report_generator = ReportGenerator()
        self.notification_manager = NotificationManager()
        
        # Configure logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )

    def run(
        self,
        data_source: str,
        source_type: str = "file",
        file_format: str = "csv",
        strategy: Optional[str] = None,
        target_coverage: Optional[float] = None,
        term: Optional[str] = None,
        payment: Optional[str] = None,
        regions: Optional[list[str]] = None,
        output_dir: str = "output",
        export_format: str = "json",
    ) -> AnalysisResult:
        """
        Run the complete purchase planning workflow.
        
        Args:
            data_source: Path to CUR file, S3 URI, or Athena table
            source_type: Type of data source ("file", "s3", "athena")
            file_format: Format of file ("csv" or "parquet") for file source
            strategy: Purchase strategy ("ri_only", "sp_only", "mixed")
            target_coverage: Target coverage percentage (default: 80)
            term: Commitment term preference ("1yr", "3yr", or None for mixed)
            payment: Payment option preference ("all_upfront", "partial_upfront", "no_upfront", or None)
            regions: List of target AWS regions
            output_dir: Directory for output files
            export_format: Export format ("json", "csv", "excel", or "all")
            
        Returns:
            AnalysisResult with complete analysis and recommendations
        """
        try:
            logger.info("=" * 80)
            logger.info("AWS Reserved Instances & Savings Plans Purchase Planner")
            logger.info("=" * 80)
            
            # Step 1: Data Collection
            logger.info("\n[Step 1/6] Collecting CUR data...")
            cur_data = self._collect_data(data_source, source_type, file_format)
            logger.info(f"✓ Loaded {cur_data.record_count} CUR records")
            logger.info(f"  Date range: {cur_data.start_date} to {cur_data.end_date}")
            
            # Check data period (Requirement 9.2)
            days_of_data = (cur_data.end_date - cur_data.start_date).days
            if days_of_data < 30:
                logger.warning(
                    f"⚠ Warning: Only {days_of_data} days of data available. "
                    f"For accurate analysis, at least 30 days of data is recommended. "
                    f"Analysis accuracy may be limited."
                )
            
            # Step 2: Fetch Supplementary Data
            logger.info("\n[Step 2/6] Fetching supplementary data from AWS APIs...")
            supplementary = self._fetch_supplementary_data(cur_data)
            
            if supplementary.api_available:
                logger.info(f"✓ Fetched {len(supplementary.existing_commitments)} existing commitments")
            else:
                logger.warning("⚠ AWS API unavailable - using CUR data only")
                for limitation in supplementary.limitations:
                    logger.warning(f"  - {limitation}")
            
            # Step 3: Analyze Coverage and Utilization
            logger.info("\n[Step 3/6] Analyzing coverage and utilization...")
            coverage = self.coverage_analyzer.calculate_coverage(cur_data, supplementary)
            utilization = self.coverage_analyzer.calculate_utilization(cur_data, supplementary)
            
            logger.info(f"✓ Analyzed {len(coverage)} services")
            for service, cov in coverage.items():
                logger.info(
                    f"  {service}: {cov.total_coverage_pct:.1f}% coverage "
                    f"(RI: {cov.ri_coverage_pct:.1f}%, SP: {cov.sp_coverage_pct:.1f}%)"
                )
            
            # Step 4: Track Expirations
            logger.info("\n[Step 4/6] Tracking commitment expirations...")
            timeline = self.expiration_tracker.build_timeline(cur_data, supplementary)
            expiring_soon = self.expiration_tracker.get_expiring_within(timeline, months=12)
            
            logger.info(f"✓ Found {len(timeline.commitments)} total commitments")
            logger.info(f"  {len(expiring_soon)} expiring within 12 months")
            
            coverage_projections = self.expiration_tracker.predict_coverage_changes(
                timeline, coverage
            )
            
            # Step 5: Collect Preferences and Generate Plans
            logger.info("\n[Step 5/6] Generating purchase plans...")
            preferences = self._collect_preferences(
                strategy, target_coverage, term, payment, regions
            )
            
            logger.info(f"  Strategy: {preferences.strategy.value}")
            logger.info(f"  Target Coverage: {preferences.target_coverage_pct}%")
            
            # Check for high coverage target (Requirement 9.3)
            if preferences.target_coverage_pct > Decimal("95"):
                logger.warning(
                    f"⚠ Warning: Target coverage of {preferences.target_coverage_pct}% is very high. "
                    f"This may result in significant unused commitment costs (waste). "
                    f"Recommended coverage range: 70%-90%"
                )
            
            # Generate plans using recommender
            analysis_result_partial = AnalysisResult(
                coverage=coverage,
                utilization=utilization,
                timeline=timeline,
                coverage_projections=coverage_projections,
                plans=[],  # Will be filled by recommender
                comparison=None,  # Will be filled by recommender
                preferences=preferences,
                data_source=cur_data.source_type,
                analysis_date=date.today(),
                supplementary_available=supplementary.api_available,
            )
            
            # Create at least 3 plans (Requirement 6.1)
            plans = []
            plans.append(
                self.plan_recommender.create_flexibility_plan(
                    analysis_result_partial, preferences
                )
            )
            plans.append(
                self.plan_recommender.create_cost_optimized_plan(
                    analysis_result_partial, preferences
                )
            )
            plans.append(
                self.plan_recommender.create_balanced_plan(
                    analysis_result_partial, preferences
                )
            )
            
            comparison = self.plan_recommender.compare_plans(plans)
            
            logger.info(f"✓ Generated {len(plans)} purchase plans")
            for plan in plans:
                logger.info(f"  - {plan.plan_name}: {len(plan.items)} purchase items")
            
            # Create final analysis result
            analysis_result = AnalysisResult(
                coverage=coverage,
                utilization=utilization,
                timeline=timeline,
                coverage_projections=coverage_projections,
                plans=plans,
                comparison=comparison,
                preferences=preferences,
                data_source=cur_data.source_type,
                analysis_date=date.today(),
                supplementary_available=supplementary.api_available,
            )
            
            # Step 6: Generate Reports
            logger.info("\n[Step 6/6] Generating reports...")
            self._generate_reports(analysis_result, output_dir, export_format)
            
            logger.info("\n" + "=" * 80)
            logger.info("✓ Analysis complete!")
            logger.info(f"  Reports saved to: {output_dir}/")
            logger.info("=" * 80)
            
            return analysis_result
            
        except Exception as e:
            logger.error(f"\n✗ Error: {str(e)}")
            raise

    def _collect_data(
        self,
        data_source: str,
        source_type: str,
        file_format: str,
    ) -> NormalizedCURData:
        """
        Collect CUR data from the specified source.
        
        Args:
            data_source: Path to CUR file, S3 URI, or Athena table
            source_type: Type of data source
            file_format: Format of file for file source
            
        Returns:
            NormalizedCURData
            
        Raises:
            ValueError: If source type is invalid or data collection fails
        """
        if source_type == "file":
            return self.ingestion_engine.ingest_from_file(data_source, file_format)
        elif source_type == "s3":
            return self.ingestion_engine.ingest_from_s3(data_source)
        elif source_type == "athena":
            # Parse Athena table specification (format: "database.table")
            parts = data_source.split(".")
            if len(parts) != 2:
                raise ValueError(
                    f"Invalid Athena table specification: {data_source}. "
                    f"Expected format: database.table"
                )
            database, table = parts
            return self.ingestion_engine.ingest_from_athena(database, table)
        else:
            raise ValueError(
                f"Invalid source type: {source_type}. "
                f"Supported types: file, s3, athena"
            )

    def _fetch_supplementary_data(
        self,
        cur_data: NormalizedCURData,
    ) -> SupplementaryData:
        """
        Fetch supplementary data from AWS APIs.
        
        Args:
            cur_data: Normalized CUR data
            
        Returns:
            SupplementaryData (may have limitations if APIs fail)
        """
        try:
            return self.ingestion_engine.fetch_supplementary_data(cur_data)
        except Exception as e:
            logger.warning(f"Failed to fetch supplementary data: {str(e)}")
            # Return empty supplementary data with limitations
            return SupplementaryData(
                existing_commitments=[],
                pricing_data={},
                api_available=False,
                limitations=[
                    "AWS API unavailable - analysis based on CUR data only",
                    str(e),
                ],
            )

    def _collect_preferences(
        self,
        strategy: Optional[str],
        target_coverage: Optional[float],
        term: Optional[str],
        payment: Optional[str],
        regions: Optional[list[str]],
    ):
        """
        Collect and validate user preferences.
        
        Args:
            strategy: Purchase strategy string
            target_coverage: Target coverage percentage
            term: Commitment term string
            payment: Payment option string
            regions: List of target regions
            
        Returns:
            UserPreferences object
        """
        # Parse strategy
        strategy_enum = None
        if strategy:
            strategy_map = {
                "ri_only": PurchaseStrategy.RI_ONLY,
                "sp_only": PurchaseStrategy.SP_ONLY,
                "mixed": PurchaseStrategy.MIXED,
            }
            strategy_enum = strategy_map.get(strategy.lower())
            if not strategy_enum:
                logger.warning(
                    f"Invalid strategy '{strategy}', using default (mixed)"
                )
        
        # Parse target coverage
        target_coverage_decimal = None
        if target_coverage is not None:
            target_coverage_decimal = Decimal(str(target_coverage))
        
        # Parse term
        term_enum = None
        if term:
            term_map = {
                "1yr": CommitmentTerm.ONE_YEAR,
                "3yr": CommitmentTerm.THREE_YEAR,
            }
            term_enum = term_map.get(term.lower())
            if not term_enum:
                logger.warning(f"Invalid term '{term}', using mixed")
        
        # Parse payment
        payment_enum = None
        if payment:
            payment_map = {
                "all_upfront": PaymentOption.ALL_UPFRONT,
                "partial_upfront": PaymentOption.PARTIAL_UPFRONT,
                "no_upfront": PaymentOption.NO_UPFRONT,
            }
            payment_enum = payment_map.get(payment.lower())
            if not payment_enum:
                logger.warning(f"Invalid payment option '{payment}', using mixed")
        
        return self.purchase_planner.collect_preferences(
            strategy=strategy_enum,
            target_coverage_pct=target_coverage_decimal,
            term_preference=term_enum,
            payment_preference=payment_enum,
            target_regions=regions or [],
        )

    def _generate_reports(
        self,
        analysis_result: AnalysisResult,
        output_dir: str,
        export_format: str,
    ) -> None:
        """
        Generate reports in the specified format(s).
        
        Args:
            analysis_result: Complete analysis result
            output_dir: Directory for output files
            export_format: Export format(s)
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        
        formats = ["json", "csv", "excel"] if export_format == "all" else [export_format]
        
        for fmt in formats:
            if fmt == "json":
                json_path = output_path / "analysis_result.json"
                json_str = self.report_generator.serialize_to_json(analysis_result)
                json_path.write_text(json_str, encoding="utf-8")
                logger.info(f"  ✓ JSON report: {json_path}")
            
            elif fmt == "csv":
                csv_path = output_path / "purchase_plans.csv"
                self.report_generator.export_to_csv(
                    analysis_result.plans, str(csv_path)
                )
                logger.info(f"  ✓ CSV report: {csv_path}")
            
            elif fmt == "excel":
                excel_path = output_path / "purchase_plans.xlsx"
                try:
                    self.report_generator.export_to_excel(
                        analysis_result.plans, str(excel_path)
                    )
                    logger.info(f"  ✓ Excel report: {excel_path}")
                except ImportError:
                    logger.warning(
                        "  ⚠ Excel export requires openpyxl. "
                        "Install with: pip install openpyxl"
                    )
