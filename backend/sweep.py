"""Scheduled job (Azure Container Apps Job ib-sweep, every 15 minutes): payment-link
reminders and deadlines, and requests left unconfirmed past their payment deadline.

    python sweep.py
"""
import payment_routes
from app import app

if __name__ == "__main__":
    with app.app_context():
        payment_routes.sweep_payment_links()
        payment_routes.expire_overdue()
