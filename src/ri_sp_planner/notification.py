"""Notification Manager for purchase alerts."""

from datetime import date
from decimal import Decimal
import uuid

from .models import PurchaseAlert, PurchasePlan


class NotificationManager:
    """
    Manages purchase alerts for confirmed purchase plans.
    
    Validates: Requirements 7.1, 7.2, 7.3, 7.4
    """

    def __init__(self):
        """Initialize the notification manager with an empty alert list."""
        self._alerts: list[PurchaseAlert] = []

    def register_alerts(self, plan: PurchasePlan) -> list[PurchaseAlert]:
        """
        Register alerts for each purchase point in the plan.
        
        Args:
            plan: The purchase plan to create alerts for
            
        Returns:
            List of newly created alerts
            
        Validates: Requirement 7.1
        """
        new_alerts = []
        
        # Create one alert per unique purchase month (not per item)
        for purchase_month, items in plan.monthly_purchase_timeline.items():
            # Skip if no items in this month
            if not items:
                continue
                
            # Calculate total estimated cost for this purchase month
            total_cost = sum(item.monthly_cost for item in items)
            
            # Parse purchase month (YYYY-MM format) to create date
            year, month = map(int, purchase_month.split('-'))
            purchase_date = date(year, month, 1)
            
            # Get representative service and commitment type from first item
            # (since this is a monthly alert, not item-specific)
            first_item = items[0]
            
            # Create one alert for this purchase month
            alert = PurchaseAlert(
                alert_id=str(uuid.uuid4()),
                service=first_item.service,
                commitment_type=first_item.commitment_type,
                purchase_date=purchase_date,
                estimated_cost=total_cost,
                plan_name=plan.plan_name
            )
            new_alerts.append(alert)
            self._alerts.append(alert)
        
        return new_alerts

    def list_alerts(self) -> list[PurchaseAlert]:
        """
        Return the list of all registered alerts.
        
        Returns:
            List of all registered alerts
            
        Validates: Requirements 7.2, 7.3
        """
        return self._alerts.copy()

    def delete_alert(self, alert_id: str) -> list[PurchaseAlert]:
        """
        Delete an alert and return the updated list.
        
        Args:
            alert_id: The ID of the alert to delete
            
        Returns:
            Updated list of alerts after deletion
            
        Validates: Requirement 7.4
        """
        self._alerts = [alert for alert in self._alerts if alert.alert_id != alert_id]
        return self._alerts.copy()
