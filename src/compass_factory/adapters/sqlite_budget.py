"""Persistent call reservations shared by tasks and Discovery sessions."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

from compass_factory.core.call_budget import BudgetConfig, BudgetStop

BUDGET_SCHEMA = """
CREATE TABLE IF NOT EXISTS budget_orders (
    root TEXT PRIMARY KEY, max_calls INTEGER NOT NULL, pool TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS budget_months (
    month TEXT PRIMARY KEY, max_calls INTEGER NOT NULL, experiment_calls INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS budget_calls (
    id TEXT PRIMARY KEY, root TEXT NOT NULL, month TEXT NOT NULL,
    pool TEXT NOT NULL, tokens INTEGER
);
CREATE INDEX IF NOT EXISTS idx_budget_calls_root ON budget_calls(root);
CREATE INDEX IF NOT EXISTS idx_budget_calls_month ON budget_calls(month, pool);
CREATE TABLE IF NOT EXISTS budget_grants (
    root TEXT NOT NULL, decision TEXT NOT NULL, extra INTEGER NOT NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY(root, decision)
);
"""


def _month(now: datetime | None) -> str:
    value = now or datetime.now(UTC)
    if value.tzinfo is None:
        raise ValueError("La fecha debe incluir zona horaria.")
    return value.astimezone(UTC).strftime("%Y-%m")


def _root(conn: sqlite3.Connection, owner: str) -> str:
    row = conn.execute("SELECT root FROM budget_aliases WHERE owner = ?", (owner,)).fetchone()
    return str(row[0]) if row else owner


def link_budget_owner(conn: sqlite3.Connection, owner: str, parent: str) -> None:
    """Join existing accounts in the same transaction as task creation."""
    source, target = _root(conn, owner), _root(conn, parent)
    if source == target:
        return
    old = conn.execute("SELECT * FROM budget_orders WHERE root = ?", (source,)).fetchone()
    new = conn.execute("SELECT * FROM budget_orders WHERE root = ?", (target,)).fetchone()
    if old and new and old["pool"] != new["pool"]:
        raise BudgetStop(
            "Las cuentas usan bolsas distintas. Revise el encargo antes de vincularlo."
        )
    if old:
        if new:
            conn.execute(
                "UPDATE budget_orders SET max_calls = MIN(max_calls, ?) WHERE root = ?",
                (old["max_calls"], target),
            )
        else:
            conn.execute("UPDATE budget_orders SET root = ? WHERE root = ?", (target, source))
        conn.execute("DELETE FROM budget_orders WHERE root = ?", (source,))
    conn.execute("UPDATE budget_calls SET root = ? WHERE root = ?", (target, source))
    conflict = conn.execute(
        "SELECT 1 FROM budget_grants a JOIN budget_grants b ON a.decision = b.decision "
        "WHERE a.root = ? AND b.root = ? AND a.extra <> b.extra",
        (source, target),
    ).fetchone()
    if conflict:
        raise BudgetStop("Hay ampliaciones incompatibles. Revise las decisiones del encargo.")
    conn.execute(
        "INSERT OR IGNORE INTO budget_grants(root, decision, extra, granted_at) "
        "SELECT ?, decision, extra, granted_at FROM budget_grants WHERE root = ?",
        (target, source),
    )
    conn.execute("DELETE FROM budget_grants WHERE root = ?", (source,))
    conn.execute("UPDATE budget_aliases SET root = ? WHERE root = ?", (target, source))
    conn.execute(
        "INSERT INTO budget_aliases(owner, root) VALUES (?, ?) "
        "ON CONFLICT(owner) DO UPDATE SET root = excluded.root",
        (source, target),
    )


def migrate_budget_owners(conn: sqlite3.Connection) -> None:
    """Create aliases and backfill the old queue atomically, once."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='budget_aliases'"
    ).fetchone():
        return
    conn.execute("CREATE TABLE budget_aliases (owner TEXT PRIMARY KEY, root TEXT NOT NULL)")
    for owner, parent in conn.execute(
        "SELECT task_id, depends_on_task_id FROM tasks WHERE depends_on_task_id IS NOT NULL "
        "UNION ALL SELECT task_id, item_id FROM backlog_items WHERE task_id IS NOT NULL"
    ):
        link_budget_owner(conn, owner, parent)


class SqliteBudgetMixin:
    def has_call_limits(self, owner: str) -> bool:
        """Omitting --global-config must not reopen an existing task or chat account."""
        with self._connect() as conn:
            conn.execute("BEGIN")
            root = _root(conn, owner)
            if conn.execute(
                "SELECT 1 FROM budget_orders WHERE root = ?", (root,)
            ).fetchone():
                return True
            if not root.startswith("chat-"):
                return False
            return (
                conn.execute(
                    "SELECT 1 FROM budget_months WHERE month = ? LIMIT 1", (_month(None),)
                ).fetchone()
                is not None
            )

    def call_balance(
        self, owner: str, config: BudgetConfig, *, now: datetime | None = None
    ) -> dict:
        month = _month(now)
        with self._connect() as conn:
            conn.execute("BEGIN;")
            return self._budget_balance(conn, owner, config, month)

    def _budget_balance(self, conn, owner, config, month):
        root = _root(conn, owner)
        if config.chat_calls and root.startswith("chat-"):
            return self._legacy_balance(conn, owner, config, month)
        return self._task_balance(conn, owner, config)

    def _task_balance(self, conn, owner, config):
        root = _root(conn, owner)
        order = conn.execute("SELECT * FROM budget_orders WHERE root = ?", (root,)).fetchone()
        cap = (
            min(int(order["max_calls"]), config.max_order_calls)
            if order
            else config.max_order_calls
        )
        extra = conn.execute(
            "SELECT COALESCE(SUM(extra), 0) FROM budget_grants WHERE root = ?", (root,)
        ).fetchone()[0]
        used, uncertain = conn.execute(
            "SELECT COUNT(*), COUNT(*) - COUNT(tokens) FROM budget_calls WHERE root = ?", (root,)
        ).fetchone()
        total = max(0, int(cap) + int(extra))
        remaining = max(0, total - int(used))
        reason = None
        resume = "Puede continuar con el saldo disponible."
        if config.max_order_calls <= 0 and not order:
            reason = "Configure el límite de llamadas por tarea."
            resume = "Ajusta el valor en los ajustes de la fábrica."
        elif cap <= 0:
            reason = "Configure un límite positivo de llamadas por tarea."
            resume = "Revise la configuración del operador."
        elif remaining == 0:
            reason = "Presupuesto de llamadas de la tarea agotado: límite alcanzado."
            resume = "Continúa desde la web con 5 más o déjala aquí."
        return dict(
            order_remaining=remaining,
            month_remaining=remaining,
            uncertain=int(uncertain),
            pool="regular",
            reason=reason,
            resume=resume,
            used=int(used),
            limit=total,
            remaining=remaining,
        )

    def _legacy_balance(self, conn, owner, config, month):
        """Chat compatibility: its monthly account still shares the month limits."""
        root = _root(conn, owner)
        order = conn.execute("SELECT * FROM budget_orders WHERE root = ?", (root,)).fetchone()
        period = conn.execute("SELECT * FROM budget_months WHERE month = ?", (month,)).fetchone()
        pool = str(order["pool"]) if order else ("experiment" if config.experiment else "regular")
        cap = (
            min(int(order["max_calls"]), config.max_order_calls)
            if order
            else config.max_order_calls
        )
        extra = conn.execute(
            "SELECT COALESCE(SUM(extra), 0) FROM budget_grants WHERE root = ?", (root,)
        ).fetchone()[0]
        used, uncertain = conn.execute(
            "SELECT COUNT(*), COUNT(*) - COUNT(tokens) FROM budget_calls WHERE root = ?", (root,)
        ).fetchone()
        monthly_cap = int(period["max_calls"]) if period else config.max_month_calls
        experiment_cap = int(period["experiment_calls"]) if period else config.experiment_calls
        if pool == "experiment":
            pool_cap = min(experiment_cap, config.experiment_calls)
        else:
            pool_cap = min(
                monthly_cap - experiment_cap, config.max_month_calls - config.experiment_calls
            )
        monthly_used = conn.execute(
            "SELECT COUNT(*) FROM budget_calls WHERE month = ? AND pool = ?", (month, pool)
        ).fetchone()[0]
        order_remaining = max(0, cap + extra - used)
        total_used = conn.execute(
            "SELECT COUNT(*) FROM budget_calls WHERE month = ?", (month,)
        ).fetchone()[0]
        month_remaining = max(
            0,
            min(
                pool_cap - monthly_used,
                config.max_month_calls - total_used,
                monthly_cap - total_used,
            ),
        )
        reason = None
        resume = "Puede continuar con el saldo disponible."
        if (
            cap <= 0
            or monthly_cap <= 0
            or experiment_cap < 0
            or experiment_cap > monthly_cap
            or config.max_month_calls <= 0
            or config.experiment_calls < 0
            or config.experiment_calls > config.max_month_calls
        ):
            reason = "Configure límites positivos de llamadas por encargo y mes."
            resume = "Revise la configuración del operador."
        elif order_remaining == 0:
            reason = "Presupuesto del encargo agotado."
            resume = "Registre la ampliación con factory budget-grant y reintente."
        elif month_remaining == 0:
            reason = "Presupuesto mensual de esta bolsa agotado."
            resume = "Espere al siguiente mes UTC."
        return dict(
            order_remaining=order_remaining,
            month_remaining=month_remaining,
            uncertain=uncertain,
            pool=pool,
            reason=reason,
            resume=resume,
            used=int(used),
            limit=int(cap) + int(extra),
            remaining=order_remaining,
        )

    def reserve_call(self, owner: str, config: BudgetConfig, *, now: datetime | None = None) -> str:
        with self._connect(write=True) as conn:
            month = _month(now)
            balance = self._budget_balance(conn, owner, config, month)
            if balance["reason"]:
                raise BudgetStop(f"{balance['reason']} {balance['resume']}")
            root = _root(conn, owner)
            if config.chat_calls and root.startswith("chat-"):
                conn.execute(
                    "INSERT OR IGNORE INTO budget_months VALUES (?, ?, ?)",
                    (month, config.max_month_calls, config.experiment_calls),
                )
            conn.execute(
                "INSERT OR IGNORE INTO budget_orders VALUES (?, ?, ?)",
                (root, config.max_order_calls, balance["pool"]),
            )
            reservation = uuid4().hex
            conn.execute(
                "INSERT INTO budget_calls VALUES (?, ?, ?, ?, NULL)",
                (reservation, root, month, balance["pool"]),
            )
            return reservation

    def finish_call(self, reservation_id: str, tokens: int | None) -> None:
        if tokens is not None and (isinstance(tokens, bool) or tokens < 0):
            raise ValueError("El consumo de tokens debe ser positivo o desconocido.")
        with self._connect(write=True) as conn:
            conn.execute(
                "UPDATE budget_calls SET tokens = ? WHERE id = ? AND tokens IS NULL",
                (tokens, reservation_id),
            )

    def cancel_call(self, reservation_id: str) -> None:
        """Only when it is certain that nobody was asked with it: a failure is still charged."""
        with self._connect(write=True) as conn:
            call = conn.execute(
                "DELETE FROM budget_calls WHERE id = ? AND tokens IS NULL RETURNING root, month",
                (reservation_id,),
            ).fetchone()
            if call is None:
                return
            # The first call fixes the limits of its order and its month. This one never was.
            conn.execute(
                "DELETE FROM budget_orders WHERE root = :id"
                " AND NOT EXISTS (SELECT 1 FROM budget_calls WHERE root = :id)",
                {"id": call[0]},
            )
            conn.execute(
                "DELETE FROM budget_months WHERE month = :id"
                " AND NOT EXISTS (SELECT 1 FROM budget_calls WHERE month = :id)",
                {"id": call[1]},
            )

    def open_calls(self, owner: str) -> list[str]:
        """The reservations whose tokens are not known yet, the newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM budget_calls WHERE root = ? AND tokens IS NULL"
                " ORDER BY rowid DESC LIMIT 100",
                (_root(conn, owner),),
            )
            return [str(row[0]) for row in rows]

    def grant_calls(self, owner: str, extra: int, decision: str) -> bool:
        if (
            type(extra) is not int
            or extra <= 0
            or not isinstance(decision, str)
            or not decision.strip()
        ):
            raise ValueError("Indique una ampliación positiva y una decisión explícita.")
        decision = decision.strip()
        with self._connect(write=True) as conn:
            root = _root(conn, owner)
            existing = conn.execute(
                "SELECT extra FROM budget_grants WHERE root = ? AND decision = ?", (root, decision)
            ).fetchone()
            if existing:
                if existing[0] != extra:
                    raise ValueError("La decisión ya existe con otro importe.")
                return False
            conn.execute(
                "INSERT INTO budget_grants VALUES (?, ?, ?, ?)",
                (root, decision, extra, datetime.now(UTC).isoformat()),
            )
            return True
