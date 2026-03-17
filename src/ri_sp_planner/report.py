"""Report generation and serialization for RI/SP Purchase Planner."""

import csv
import json
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from .models import (
    AnalysisResult,
    ComparisonTable,
    PurchasePlan,
    PurchaseItem,
    PlanCoverageResult,
    MonthlyCoverageProjection,
)


class ReportGenerator:
    """Generate reports and serialize analysis results."""

    def serialize_to_json(self, result: AnalysisResult) -> str:
        """Serialize AnalysisResult to JSON string.
        
        Args:
            result: Analysis result to serialize
            
        Returns:
            JSON string representation
        """
        return json.dumps(self._to_serializable(result), indent=2)

    def deserialize_from_json(self, json_str: str) -> AnalysisResult:
        """Deserialize JSON string to AnalysisResult.
        
        Args:
            json_str: JSON string to deserialize
            
        Returns:
            AnalysisResult object
        """
        data = json.loads(json_str)
        return self._from_serializable(data)

    def export_to_csv(self, plans: list[PurchasePlan], output_path: str) -> None:
        """Export purchase plans to CSV file.
        
        Args:
            plans: List of purchase plans to export
            output_path: Path to output CSV file
        """
        output_file = Path(output_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        
        with open(output_file, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            
            # Write header
            writer.writerow([
                'Plan Name',
                'Service',
                'Instance Family',
                'Commitment Type',
                'Term',
                'Payment Option',
                'Quantity',
                'Hourly Commitment',
                'Monthly Cost',
                'Purchase Month',
                'Region'
            ])
            
            # Write data rows
            for plan in plans:
                for item in plan.items:
                    writer.writerow([
                        plan.plan_name,
                        item.service,
                        item.instance_family or '',
                        item.commitment_type.value,
                        item.term.value,
                        item.payment_option.value,
                        item.quantity,
                        str(item.hourly_commitment),
                        str(item.monthly_cost),
                        item.purchase_month,
                        item.region
                    ])

    def export_to_excel(self, plans: list[PurchasePlan], output_path: str) -> None:
        """Export purchase plans to Excel file.
        
        Args:
            plans: List of purchase plans to export
            output_path: Path to output Excel file
        """
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill
        except ImportError:
            raise ImportError(
                "openpyxl is required for Excel export. "
                "Install it with: pip install openpyxl"
            )
        
        output_file = Path(output_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Purchase Plans"
        
        # Header style
        header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        
        # Write header
        headers = [
            'Plan Name',
            'Service',
            'Instance Family',
            'Commitment Type',
            'Term',
            'Payment Option',
            'Quantity',
            'Hourly Commitment',
            'Monthly Cost',
            'Purchase Month',
            'Region'
        ]
        
        for col_idx, header in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
        
        # Write data rows
        row_idx = 2
        for plan in plans:
            for item in plan.items:
                ws.cell(row=row_idx, column=1, value=plan.plan_name)
                ws.cell(row=row_idx, column=2, value=item.service)
                ws.cell(row=row_idx, column=3, value=item.instance_family or '')
                ws.cell(row=row_idx, column=4, value=item.commitment_type.value)
                ws.cell(row=row_idx, column=5, value=item.term.value)
                ws.cell(row=row_idx, column=6, value=item.payment_option.value)
                ws.cell(row=row_idx, column=7, value=item.quantity)
                ws.cell(row=row_idx, column=8, value=float(item.hourly_commitment))
                ws.cell(row=row_idx, column=9, value=float(item.monthly_cost))
                ws.cell(row=row_idx, column=10, value=item.purchase_month)
                ws.cell(row=row_idx, column=11, value=item.region)
                row_idx += 1
        
        # Auto-adjust column widths
        for column in ws.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            ws.column_dimensions[column_letter].width = min(max_length + 2, 50)
        
        wb.save(output_file)

    def _to_serializable(self, obj: Any) -> Any:
        """Convert object to JSON-serializable format."""
        if isinstance(obj, (date, datetime)):
            return obj.isoformat()
        elif isinstance(obj, Decimal):
            return str(obj)
        elif isinstance(obj, Enum):
            return obj.value
        elif hasattr(obj, '__dataclass_fields__'):
            return {k: self._to_serializable(v) for k, v in asdict(obj).items()}
        elif isinstance(obj, dict):
            return {k: self._to_serializable(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._to_serializable(item) for item in obj]
        return obj

    def _from_serializable(self, data: dict) -> AnalysisResult:
        """Convert serialized data back to AnalysisResult."""
        from .models import (
            AnalysisResult, ComparisonTable, DataSourceType,
            ExpirationTimeline, ExpiringCommitment, ExistingCommitment,
            FamilyCoverage, MonthlyCoverageProjection, PlanCoverageResult,
            PurchaseItem, PurchasePlan, ServiceCoverage, ServiceUtilization,
            UserPreferences, CommitmentType, CommitmentTerm, PaymentOption,
            PurchaseStrategy
        )
        
        # Helper to convert date strings
        def parse_date(date_str: str) -> date:
            if 'T' in date_str:
                return datetime.fromisoformat(date_str).date()
            return date.fromisoformat(date_str)
        
        # Helper to convert Decimal strings
        def parse_decimal(value: str | float | int) -> Decimal:
            return Decimal(str(value))
        
        # Reconstruct nested objects
        coverage = {}
        for service, cov_data in data['coverage'].items():
            breakdown = {}
            for family, fam_data in cov_data['breakdown_by_family'].items():
                breakdown[family] = FamilyCoverage(
                    instance_family=fam_data['instance_family'],
                    total_cost=parse_decimal(fam_data['total_cost']),
                    ri_covered_cost=parse_decimal(fam_data['ri_covered_cost']),
                    sp_covered_cost=parse_decimal(fam_data['sp_covered_cost']),
                    on_demand_cost=parse_decimal(fam_data['on_demand_cost']),
                    coverage_pct=parse_decimal(fam_data['coverage_pct'])
                )
            
            coverage[service] = ServiceCoverage(
                service=cov_data['service'],
                total_cost=parse_decimal(cov_data['total_cost']),
                ri_covered_cost=parse_decimal(cov_data['ri_covered_cost']),
                sp_covered_cost=parse_decimal(cov_data['sp_covered_cost']),
                on_demand_cost=parse_decimal(cov_data['on_demand_cost']),
                ri_coverage_pct=parse_decimal(cov_data['ri_coverage_pct']),
                sp_coverage_pct=parse_decimal(cov_data['sp_coverage_pct']),
                total_coverage_pct=parse_decimal(cov_data['total_coverage_pct']),
                breakdown_by_family=breakdown
            )
        
        utilization = {}
        for service, util_data in data['utilization'].items():
            utilization[service] = ServiceUtilization(
                service=util_data['service'],
                ri_utilization_pct=parse_decimal(util_data['ri_utilization_pct']),
                sp_utilization_pct=parse_decimal(util_data['sp_utilization_pct']),
                ri_unused_cost=parse_decimal(util_data['ri_unused_cost']),
                sp_unused_cost=parse_decimal(util_data['sp_unused_cost'])
            )
        
        # Reconstruct timeline
        timeline_data = data['timeline']
        expiring_commitments = []
        for exp_data in timeline_data['commitments']:
            commitment_data = exp_data['commitment']
            commitment = ExistingCommitment(
                arn=commitment_data['arn'],
                commitment_type=CommitmentType(commitment_data['commitment_type']),
                service=commitment_data['service'],
                instance_family=commitment_data['instance_family'],
                region=commitment_data['region'],
                start_date=parse_date(commitment_data['start_date']),
                end_date=parse_date(commitment_data['end_date']),
                term=CommitmentTerm(commitment_data['term']),
                payment_option=PaymentOption(commitment_data['payment_option']),
                hourly_commitment=parse_decimal(commitment_data['hourly_commitment']),
                monthly_cost=parse_decimal(commitment_data['monthly_cost'])
            )
            expiring_commitments.append(ExpiringCommitment(
                commitment=commitment,
                days_until_expiry=exp_data['days_until_expiry'],
                monthly_coverage_impact=parse_decimal(exp_data['monthly_coverage_impact'])
            ))
        
        monthly_expirations = {}
        for month, exp_list in timeline_data['monthly_expirations'].items():
            month_expirations = []
            for exp_data in exp_list:
                commitment_data = exp_data['commitment']
                commitment = ExistingCommitment(
                    arn=commitment_data['arn'],
                    commitment_type=CommitmentType(commitment_data['commitment_type']),
                    service=commitment_data['service'],
                    instance_family=commitment_data['instance_family'],
                    region=commitment_data['region'],
                    start_date=parse_date(commitment_data['start_date']),
                    end_date=parse_date(commitment_data['end_date']),
                    term=CommitmentTerm(commitment_data['term']),
                    payment_option=PaymentOption(commitment_data['payment_option']),
                    hourly_commitment=parse_decimal(commitment_data['hourly_commitment']),
                    monthly_cost=parse_decimal(commitment_data['monthly_cost'])
                )
                month_expirations.append(ExpiringCommitment(
                    commitment=commitment,
                    days_until_expiry=exp_data['days_until_expiry'],
                    monthly_coverage_impact=parse_decimal(exp_data['monthly_coverage_impact'])
                ))
            monthly_expirations[month] = month_expirations
        
        timeline = ExpirationTimeline(
            commitments=expiring_commitments,
            monthly_expirations=monthly_expirations
        )
        
        # Reconstruct coverage projections
        coverage_projections = {}
        for service, proj_list in data['coverage_projections'].items():
            projections = []
            for proj_data in proj_list:
                exp_commitments = []
                for exp_data in proj_data['expiring_commitments']:
                    commitment_data = exp_data['commitment']
                    commitment = ExistingCommitment(
                        arn=commitment_data['arn'],
                        commitment_type=CommitmentType(commitment_data['commitment_type']),
                        service=commitment_data['service'],
                        instance_family=commitment_data['instance_family'],
                        region=commitment_data['region'],
                        start_date=parse_date(commitment_data['start_date']),
                        end_date=parse_date(commitment_data['end_date']),
                        term=CommitmentTerm(commitment_data['term']),
                        payment_option=PaymentOption(commitment_data['payment_option']),
                        hourly_commitment=parse_decimal(commitment_data['hourly_commitment']),
                        monthly_cost=parse_decimal(commitment_data['monthly_cost'])
                    )
                    exp_commitments.append(ExpiringCommitment(
                        commitment=commitment,
                        days_until_expiry=exp_data['days_until_expiry'],
                        monthly_coverage_impact=parse_decimal(exp_data['monthly_coverage_impact'])
                    ))
                
                projections.append(MonthlyCoverageProjection(
                    month=proj_data['month'],
                    projected_coverage_pct=parse_decimal(proj_data['projected_coverage_pct']),
                    expiring_commitments=exp_commitments,
                    coverage_delta=parse_decimal(proj_data['coverage_delta'])
                ))
            coverage_projections[service] = projections
        
        # Reconstruct plans
        plans = []
        for plan_data in data['plans']:
            items = []
            for item_data in plan_data['items']:
                items.append(PurchaseItem(
                    service=item_data['service'],
                    instance_family=item_data['instance_family'],
                    commitment_type=CommitmentType(item_data['commitment_type']),
                    term=CommitmentTerm(item_data['term']),
                    payment_option=PaymentOption(item_data['payment_option']),
                    quantity=item_data['quantity'],
                    hourly_commitment=parse_decimal(item_data['hourly_commitment']),
                    monthly_cost=parse_decimal(item_data['monthly_cost']),
                    purchase_month=item_data['purchase_month'],
                    region=item_data['region']
                ))
            
            coverage_results = []
            for cov_data in plan_data['coverage_results']:
                coverage_results.append(PlanCoverageResult(
                    service=cov_data['service'],
                    current_coverage_pct=parse_decimal(cov_data['current_coverage_pct']),
                    projected_coverage_pct=parse_decimal(cov_data['projected_coverage_pct']),
                    unused_commitment_cost=parse_decimal(cov_data['unused_commitment_cost'])
                ))
            
            monthly_timeline = {}
            for month, item_list in plan_data['monthly_purchase_timeline'].items():
                month_items = []
                for item_data in item_list:
                    month_items.append(PurchaseItem(
                        service=item_data['service'],
                        instance_family=item_data['instance_family'],
                        commitment_type=CommitmentType(item_data['commitment_type']),
                        term=CommitmentTerm(item_data['term']),
                        payment_option=PaymentOption(item_data['payment_option']),
                        quantity=item_data['quantity'],
                        hourly_commitment=parse_decimal(item_data['hourly_commitment']),
                        monthly_cost=parse_decimal(item_data['monthly_cost']),
                        purchase_month=item_data['purchase_month'],
                        region=item_data['region']
                    ))
                monthly_timeline[month] = month_items
            
            plans.append(PurchasePlan(
                plan_name=plan_data['plan_name'],
                plan_description=plan_data['plan_description'],
                items=items,
                coverage_results=coverage_results,
                total_annual_cost=parse_decimal(plan_data['total_annual_cost']),
                total_annual_savings=parse_decimal(plan_data['total_annual_savings']),
                savings_vs_on_demand_pct=parse_decimal(plan_data['savings_vs_on_demand_pct']),
                total_unused_commitment_cost=parse_decimal(plan_data['total_unused_commitment_cost']),
                monthly_purchase_timeline=monthly_timeline
            ))
        
        # Reconstruct comparison
        comparison = ComparisonTable(
            plans=plans,
            comparison_metrics=data['comparison']['comparison_metrics']
        )
        
        # Reconstruct preferences
        pref_data = data['preferences']
        preferences = UserPreferences(
            strategy=PurchaseStrategy(pref_data['strategy']),
            target_coverage_pct=parse_decimal(pref_data['target_coverage_pct']),
            term_preference=CommitmentTerm(pref_data['term_preference']) if pref_data['term_preference'] else None,
            payment_preference=PaymentOption(pref_data['payment_preference']) if pref_data['payment_preference'] else None,
            target_regions=pref_data['target_regions']
        )
        
        return AnalysisResult(
            coverage=coverage,
            utilization=utilization,
            timeline=timeline,
            coverage_projections=coverage_projections,
            plans=plans,
            comparison=comparison,
            preferences=preferences,
            data_source=DataSourceType(data['data_source']),
            analysis_date=parse_date(data['analysis_date']),
            supplementary_available=data['supplementary_available']
        )
