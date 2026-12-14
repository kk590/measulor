"""Purchase records, scan entitlements, and time-boxed plan access.

- One-time purchases add scan credits
- Active Paddle subscription → unlimited while active
- UPI / admin mark-paid → access_grants with paid_until (month ≈ 30d, year ≈ 365d)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from ...db import access_grants, credits, purchases, subscriptions, users, utcnow, webhook_events

logger = logging.getLogger(__name__)

PAID_TRANSACTION_STATUSES = {"paid", "completed"}
ACTIVE_SUBSCRIPTION_STATUSES = {"active", "trialing"}
REVOKING_ADJUSTMENTS = {"refund", "chargeback"}

INTERVAL_DAYS = {
    "month": 30,
    "monthly": 30,
    "year": 365,
    "yearly": 365,
    "annual": 365,
}


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


class EntitlementStore:
    def __init__(self, engine: Engine, price_id: str, scans_per_purchase: int):
        self.engine = engine
        self.price_id = price_id
        self.scans_per_purchase = scans_per_purchase

    def _matching_items(self, entity: dict) -> list:
        items = entity.get("items") or []
        if not self.price_id:
            return items
        return [
            item
            for item in items
            if (item.get("price") or {}).get("id") == self.price_id or item.get("price_id") == self.price_id
        ]

    def transaction_has_price(self, transaction: dict) -> bool:
        return bool(self._matching_items(transaction))

    def awaiting_subscription(self, transaction: dict) -> bool:
        if transaction.get("subscription_id"):
            return False
        return any((item.get("price") or {}).get("billing_cycle") for item in self._matching_items(transaction))

    def record_transaction(self, transaction: dict) -> Optional[str]:
        transaction_id = transaction.get("id")
        customer_id = transaction.get("customer_id")
        status = transaction.get("status")
        if not transaction_id or not customer_id or status not in PAID_TRANSACTION_STATUSES:
            return None
        if not self.transaction_has_price(transaction):
            logger.warning("Transaction %s does not include the configured price", transaction_id)
            return None
        if self.awaiting_subscription(transaction):
            return None
        subscription_id = transaction.get("subscription_id")
        scans = 0 if subscription_id else self.scans_per_purchase
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    purchases.insert().values(
                        transaction_id=transaction_id,
                        customer_id=customer_id,
                        subscription_id=subscription_id,
                        status=status,
                        scans_granted=scans,
                    )
                )
                if scans:
                    self._add_credits(conn, customer_id, scans)
                if subscription_id:
                    self._upsert_subscription(conn, subscription_id, customer_id, "active", only_if_missing=True)
        except IntegrityError:
            pass
        return customer_id

    def record_subscription(self, subscription: dict, occurred_at: Optional[str] = None) -> None:
        subscription_id = subscription.get("id")
        customer_id = subscription.get("customer_id")
        status = subscription.get("status")
        if not subscription_id or not customer_id or not status:
            return
        if not self._matching_items(subscription):
            status = "canceled"
        version = subscription.get("updated_at") or occurred_at
        with self.engine.begin() as conn:
            row = conn.execute(
                select(subscriptions).where(subscriptions.c.subscription_id == subscription_id)
            ).first()
            incoming, stored = _parse_time(version), _parse_time(row.paddle_updated_at if row else None)
            if incoming and stored and incoming < stored:
                return
            self._upsert_subscription(conn, subscription_id, customer_id, status, version=version)

    def record_refund(self, adjustment: dict) -> None:
        action = adjustment.get("action")
        if adjustment.get("status") != "approved":
            return
        transaction_id = adjustment.get("transaction_id")
        if action == "chargeback_reverse":
            self._restore_purchase(transaction_id)
            return
        if action not in REVOKING_ADJUSTMENTS:
            return
        with self.engine.begin() as conn:
            row = conn.execute(select(purchases).where(purchases.c.transaction_id == transaction_id)).first()
            if not row or row.status == "refunded":
                return
            conn.execute(
                update(purchases).where(purchases.c.transaction_id == transaction_id).values(status="refunded")
            )
            if row.scans_granted:
                balance = self.balance(row.customer_id, conn)
                conn.execute(
                    update(credits)
                    .where(credits.c.customer_id == row.customer_id)
                    .values(balance=max(0, balance - row.scans_granted))
                )

    def _restore_purchase(self, transaction_id: str) -> None:
        with self.engine.begin() as conn:
            row = conn.execute(select(purchases).where(purchases.c.transaction_id == transaction_id)).first()
            if not row or row.status != "refunded":
                return
            conn.execute(update(purchases).where(purchases.c.transaction_id == transaction_id).values(status="paid"))
            if row.scans_granted:
                conn.execute(
                    update(credits)
                    .where(credits.c.customer_id == row.customer_id)
                    .values(balance=credits.c.balance + row.scans_granted)
                )

    def mark_event_processed(self, event_id: str, event_type: str) -> bool:
        try:
            with self.engine.begin() as conn:
                conn.execute(webhook_events.insert().values(event_id=event_id, event_type=event_type))
            return True
        except IntegrityError:
            return False

    def unmark_event(self, event_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(webhook_events.delete().where(webhook_events.c.event_id == event_id))

    def balance(self, customer_id: str, conn=None) -> int:
        query = select(credits.c.balance).where(credits.c.customer_id == customer_id)
        if conn is not None:
            value = conn.execute(query).scalar()
        else:
            with self.engine.connect() as c:
                value = c.execute(query).scalar()
        return int(value or 0)

    def active_subscription_ids(self, customer_id: str) -> list:
        if not customer_id:
            return []
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(subscriptions.c.subscription_id).where(
                    subscriptions.c.customer_id == customer_id,
                    subscriptions.c.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
                )
            ).all()
        return [row.subscription_id for row in rows]

    def grant_access(
        self,
        *,
        txn_id: str,
        interval: str = "month",
        tier: str = "",
        phone: str = "",
        user_id: Optional[str] = None,
        customer_id: Optional[str] = None,
        paid_until: Optional[datetime] = None,
        status: str = "PAID",
    ) -> Optional[dict]:
        interval_key = (interval or "month").strip().lower()
        days = INTERVAL_DAYS.get(interval_key, 30)
        now = utcnow()
        if status.upper() != "PAID":
            with self.engine.begin() as conn:
                conn.execute(
                    update(access_grants).where(access_grants.c.txn_id == txn_id).values(status="cancelled")
                )
            return {"txn_id": txn_id, "status": "cancelled", "paid_until": None}
        until = paid_until or (now + timedelta(days=days))
        if isinstance(until, str):
            until = _parse_time(until) or (now + timedelta(days=days))
        if not user_id and phone:
            with self.engine.connect() as conn:
                row = conn.execute(select(users.c.id).where(users.c.phone == phone)).first()
                if row:
                    user_id = row.id
        with self.engine.begin() as conn:
            existing = conn.execute(select(access_grants).where(access_grants.c.txn_id == txn_id)).first()
            if existing:
                conn.execute(
                    update(access_grants)
                    .where(access_grants.c.txn_id == txn_id)
                    .values(
                        status="active",
                        paid_until=until,
                        tier=tier or existing.tier,
                        interval=interval_key if interval_key in INTERVAL_DAYS else existing.interval,
                        user_id=user_id or existing.user_id,
                        customer_id=customer_id or existing.customer_id,
                        phone=phone or existing.phone,
                    )
                )
            else:
                try:
                    conn.execute(
                        access_grants.insert().values(
                            user_id=user_id,
                            customer_id=customer_id,
                            phone=phone or None,
                            txn_id=txn_id,
                            tier=tier or "",
                            interval=interval_key if interval_key in INTERVAL_DAYS else "month",
                            status="active",
                            paid_until=until,
                        )
                    )
                except IntegrityError:
                    conn.execute(
                        update(access_grants)
                        .where(access_grants.c.txn_id == txn_id)
                        .values(status="active", paid_until=until)
                    )
        return {
            "txn_id": txn_id,
            "status": "active",
            "paid_until": until.isoformat() + "Z",
            "interval": interval_key,
            "tier": tier,
        }

    def active_grant(
        self,
        user_id: Optional[str] = None,
        customer_id: Optional[str] = None,
        phone: Optional[str] = None,
    ):
        now = utcnow()
        clauses = [access_grants.c.status == "active", access_grants.c.paid_until > now]
        identity = []
        if user_id:
            identity.append(access_grants.c.user_id == user_id)
        if customer_id:
            identity.append(access_grants.c.customer_id == customer_id)
        if phone:
            identity.append(access_grants.c.phone == phone)
        if not identity:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(
                select(access_grants)
                .where(*clauses, or_(*identity))
                .order_by(access_grants.c.paid_until.desc())
                .limit(1)
            ).first()
        if not row:
            return None
        return {
            "txn_id": row.txn_id,
            "tier": row.tier or "",
            "interval": row.interval or "month",
            "paid_until": row.paid_until.isoformat() + "Z" if row.paid_until else None,
        }

    def summary(self, customer_id: Optional[str]) -> dict:
        return self.summary_for_user(None, customer_id)

    def summary_for_user(
        self,
        user_id: Optional[str],
        customer_id: Optional[str],
        phone: Optional[str] = None,
    ) -> dict:
        subscribed = bool(customer_id and self.active_subscription_ids(customer_id))
        remaining = self.balance(customer_id) if customer_id else 0
        grant = self.active_grant(user_id=user_id, customer_id=customer_id, phone=phone)
        plan_active = bool(grant)
        can_scan = subscribed or remaining > 0 or plan_active
        return {
            "customer": bool(customer_id or user_id),
            "subscription_active": subscribed,
            "plan_active": plan_active,
            "paid_until": grant["paid_until"] if grant else None,
            "tier": grant["tier"] if grant else "",
            "interval": grant["interval"] if grant else "",
            "scans_remaining": remaining,
            "can_scan": can_scan,
        }

    def consume(
        self,
        customer_id: Optional[str],
        user_id: Optional[str] = None,
        phone: Optional[str] = None,
    ) -> Optional[str]:
        if customer_id and self.active_subscription_ids(customer_id):
            return "subscription"
        if self.active_grant(user_id=user_id, customer_id=customer_id, phone=phone):
            return "plan"
        if not customer_id:
            return None
        with self.engine.begin() as conn:
            result = conn.execute(
                update(credits)
                .where(credits.c.customer_id == customer_id, credits.c.balance > 0)
                .values(balance=credits.c.balance - 1)
            )
        return "credit" if result.rowcount == 1 else None

    def refund_credit(self, customer_id: str) -> None:
        with self.engine.begin() as conn:
            self._add_credits(conn, customer_id, 1)

    @staticmethod
    def _add_credits(conn, customer_id: str, amount: int) -> None:
        result = conn.execute(
            update(credits).where(credits.c.customer_id == customer_id).values(balance=credits.c.balance + amount)
        )
        if result.rowcount == 0:
            conn.execute(credits.insert().values(customer_id=customer_id, balance=amount))

    @staticmethod
    def _upsert_subscription(conn, subscription_id, customer_id, status, only_if_missing=False, version=None):
        exists = conn.execute(
            select(subscriptions.c.subscription_id).where(subscriptions.c.subscription_id == subscription_id)
        ).first()
        if exists:
            if not only_if_missing:
                conn.execute(
                    update(subscriptions)
                    .where(subscriptions.c.subscription_id == subscription_id)
                    .values(
                        status=status,
                        customer_id=customer_id,
                        paddle_updated_at=version,
                        updated_at=utcnow(),
                    )
                )
        else:
            conn.execute(
                subscriptions.insert().values(
                    subscription_id=subscription_id,
                    customer_id=customer_id,
                    status=status,
                    paddle_updated_at=version,
                )
            )
