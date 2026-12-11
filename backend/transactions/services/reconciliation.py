"""Bank reconciliation: compare ledger to statement balance and mark cleared transactions."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Optional

from django.core.exceptions import ValidationError
from django.db import transaction as db_transaction
from django.db.models import Max, Q, QuerySet, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts.models import Account
from common.services.cache import invalidate_user_financial_cache
from timeline.services.ledger import _balance_at_end_of_date, _opening_balance

from ..models import Reconciliation, ReconciliationEntry, Transaction, TransactionMatch
from .matching import (
    collapse_materialized_actual_duplicates,
    ledger_visible_transactions,
    match_imported_transaction,
    materialize_unmatched_plaid_imports,
    release_excess_duplicate_plaid_imports,
    restore_all_duplicate_plaid_imports,
    rematch_unmatched_manual_actuals,
    repair_cross_merchant_wrong_matches,
    repair_mismatched_import_links,
    repair_stale_planned_bank_text,
    heal_unmatched_rule_and_import_links,
)

BALANCE_TOLERANCE = Decimal("0.01")


def _normalize_credit_balance(account: Account, raw: Decimal) -> Decimal:
    if account.account_type == Account.AccountType.CREDIT and raw > 0:
        return -raw
    return raw


def _as_of_date(as_of: Optional[date] = None) -> date:
    return as_of or timezone.localdate()


def _active_completed_qs(account: Account) -> QuerySet[Reconciliation]:
    return Reconciliation.objects.filter(
        account=account,
        status=Reconciliation.Status.COMPLETED,
        is_active=True,
    )


def last_completed_reconciliation(account: Account) -> Reconciliation | None:
    return (
        _active_completed_qs(account)
        .order_by("-completed_at", "-id")
        .first()
    )


def list_reconciliation_sessions(account: Account) -> QuerySet[Reconciliation]:
    """All completed sessions for history (active and undone)."""
    return (
        Reconciliation.objects.filter(
            account=account,
            status=Reconciliation.Status.COMPLETED,
        )
        .select_related("user", "undone_by")
        .order_by("-completed_at", "-id")
    )


def get_reconciliation_session(session_id: int, account: Account) -> Reconciliation | None:
    return (
        Reconciliation.objects.filter(
            pk=session_id,
            account=account,
            status=Reconciliation.Status.COMPLETED,
        )
        .select_related("user", "account", "undone_by")
        .first()
    )


def _periods_overlap(start1: date, end1: date, start2: date, end2: date) -> bool:
    return start1 <= end2 and start2 <= end1


def _is_same_day_continuation(previous_end: date | None, period_start: date) -> bool:
    """True when the new period starts on the last closed day (same-day leftover rows)."""
    return previous_end is not None and period_start == previous_end


def validate_no_overlapping_active_session(
    account: Account,
    period_start: date,
    period_end: date,
    *,
    exclude_pk: int | None = None,
) -> None:
    """Reject a new period that covers dates already closed — except same-day continuation.

    Setup keeps the floor on the last reconciled day when unreconciled rows land that
    same day (Plaid sync after close). That is not a second session for an interior
    overlap; it continues from the close date.
    """
    latest = last_completed_reconciliation(account)
    qs = _active_completed_qs(account).filter(
        period_start_date__lte=period_end,
        period_end_date__gte=period_start,
    )
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    for rec in qs:
        if (
            latest is not None
            and rec.pk == latest.pk
            and _is_same_day_continuation(rec.period_end_date, period_start)
        ):
            continue
        raise ValueError(
            "An active reconciliation session already exists for an overlapping period."
        )


def _reconcile_floor_date(account: Account, as_of: Optional[date] = None) -> date:
    """
    First calendar date that may appear in reconcile lists.
    Day after the last completed period end, or the first unreconciled row on first reconcile.

    When Plaid or manual rows land on the last reconciled day (e.g. reconciled through today,
    then sync adds same-day charges), floor stays on that day instead of jumping to tomorrow.
    """
    as_of = _as_of_date(as_of)
    prev_end = last_reconcile_period_end(account)
    if prev_end is not None:
        recent_start = as_of - timedelta(days=RECENT_IMPORT_LOOKBACK_DAYS)
        earliest_recent = (
            ledger_visible_transactions(
                Transaction.objects.filter(
                    account=account,
                    reconciled=False,
                    date__gte=recent_start,
                    date__lte=min(prev_end, as_of),
                )
            )
            .order_by("date", "id")
            .values_list("date", flat=True)
            .first()
        )
        if earliest_recent is not None:
            return earliest_recent
        same_day_unreconciled = ledger_visible_transactions(
            Transaction.objects.filter(
                account=account,
                reconciled=False,
                date=prev_end,
                date__lte=as_of,
            )
        ).exists()
        if same_day_unreconciled:
            return prev_end
        return prev_end + timedelta(days=1)
    first = (
        ledger_visible_transactions(
            Transaction.objects.filter(
                account=account,
                reconciled=False,
                date__lte=as_of,
            )
        )
        .order_by("date", "id")
        .values_list("date", flat=True)
        .first()
    )
    return first if first else as_of


def min_reconcile_start_date(account: Account, as_of: Optional[date] = None) -> date:
    """Earliest allowed period start (same as reconcile date floor)."""
    return _reconcile_floor_date(account, as_of)


def last_reconcile_period_end(account: Account) -> date | None:
    prev = last_completed_reconciliation(account)
    if prev is None:
        return None
    if prev.period_end_date:
        return prev.period_end_date
    return (
        Transaction.objects.filter(account=account, reconciliation=prev)
        .aggregate(Max("date"))
        .get("date__max")
    )


def import_locked_through_date(account: Account) -> date | None:
    """
    Last calendar day closed by a completed reconciliation.

    Older Plaid history on or before this date is not re-imported. Recent bank
    posts are exempt — see ``is_recent_import_date``.
    """
    return last_reconcile_period_end(account)


# Pending holds often post a few days after the statement date the user just closed.
RECENT_IMPORT_LOOKBACK_DAYS = 14


def is_recent_import_date(txn_date: date, *, as_of: Optional[date] = None) -> bool:
    """True for bank posts new enough that a closed statement must not swallow them."""
    as_of = _as_of_date(as_of)
    return txn_date >= as_of - timedelta(days=RECENT_IMPORT_LOOKBACK_DAYS)


def is_import_date_locked(account: Account, txn_date: date) -> bool:
    """True when txn_date falls in a reconciled-and-closed period for this account."""
    cutoff = import_locked_through_date(account)
    return cutoff is not None and txn_date <= cutoff


def reconciled_post_already_on_ledger(
    account: Account,
    txn_date: date,
    amount: Decimal,
    *,
    payee: str = "",
    imported_description: str = "",
    plaid_transaction_id: str = "",
) -> bool:
    """True when a reconciled row already is this bank post (same day, amount, and text)."""
    label = (payee or imported_description or "").strip()
    pid = (plaid_transaction_id or "").strip()
    qs = Transaction.objects.filter(
        account=account,
        reconciled=True,
        date=txn_date,
        amount=amount,
    )
    if pid:
        qs = qs.filter(
            Q(plaid_transaction_id__isnull=True)
            | Q(plaid_transaction_id="")
            | Q(plaid_transaction_id=pid)
        )
    if not label:
        return qs.exists()
    return qs.filter(Q(payee=label) | Q(imported_description=label)).exists()


def plaid_import_blocked_by_reconcile(
    account: Account,
    txn_date: date,
    *,
    amount: Decimal,
    payee: str = "",
    imported_description: str = "",
    plaid_transaction_id: str = "",
) -> bool:
    """
    Skip a Plaid insert only when it would replay closed history.

    A new id from the last two weeks is kept even if its bank date is on or
    before the last reconcile, unless that exact post is already reconciled.
    """
    if not is_import_date_locked(account, txn_date):
        return False
    if is_recent_import_date(txn_date) and not reconciled_post_already_on_ledger(
        account,
        txn_date,
        amount,
        payee=payee,
        imported_description=imported_description,
        plaid_transaction_id=plaid_transaction_id,
    ):
        return False
    return True


def suppress_plaid_imports_in_locked_periods(*, account_id: int | None = None) -> int:
    """
    Hide unreconciled Plaid-sourced rows dated on or before the last reconcile period end.

    Last reconciled date is a hard import cutoff — re-sync junk in a closed period must not
    stay on the ledger. Reconciled rows are left alone. Manual ACTUAL leftovers (no Plaid id)
    stay visible so the user can still delete/edit them.
    """
    from accounts.models import Account

    accounts = Account.objects.all()
    if account_id is not None:
        accounts = accounts.filter(pk=account_id)

    suppressed = 0
    for account in accounts.iterator():
        cutoff = import_locked_through_date(account)
        if cutoff is None:
            continue
        qs = Transaction.objects.filter(
            account=account,
            reconciled=False,
            date__lte=cutoff,
        ).filter(
            Q(source=Transaction.Source.PLAID)
            | (
                Q(source=Transaction.Source.ACTUAL)
                & ~Q(plaid_transaction_id__isnull=True)
                & ~Q(plaid_transaction_id="")
            )
        ).exclude(
            import_match_status__in=[
                Transaction.ImportMatchStatus.DUPLICATE,
                Transaction.ImportMatchStatus.IGNORED,
            ]
        )
        for txn in qs.iterator(chunk_size=200):
            if TransactionMatch.objects.filter(imported_transaction_id=txn.pk).exists():
                # Canonical matched import — keep visible even inside a locked window.
                continue
            if is_recent_import_date(txn.date):
                from transactions.services.matching import (
                    duplicate_plaid_import_has_visible_ledger_twin,
                )

                if not duplicate_plaid_import_has_visible_ledger_twin(txn):
                    # Late bank post inside the closed window. Hiding it is how
                    # recent imports disappeared after reconcile.
                    continue
            txn.source = Transaction.Source.PLAID
            txn.import_match_status = Transaction.ImportMatchStatus.DUPLICATE
            txn.cleared = True
            txn.status = Transaction.Status.CLEARED
            txn.save(
                update_fields=[
                    "source",
                    "import_match_status",
                    "cleared",
                    "status",
                    "updated_at",
                ]
            )
            suppressed += 1
    return suppressed


def is_all_reconciled_through_today(account: Account, as_of: Optional[date] = None) -> bool:
    """True when the latest reconcile session covers through today and no ledger rows remain unreconciled."""
    as_of = _as_of_date(as_of)
    prev_end = last_reconcile_period_end(account)
    if prev_end is None or prev_end < as_of:
        return False
    return not ledger_visible_transactions(
        Transaction.objects.filter(
            account=account,
            reconciled=False,
            date__lte=as_of,
        )
    ).exists()


def resolve_period_dates(
    account: Account,
    start: Optional[date],
    end: Optional[date],
    as_of: Optional[date] = None,
    *,
    strict: bool = False,
) -> tuple[date, date]:
    as_of = _as_of_date(as_of)
    floor = _reconcile_floor_date(account, as_of)
    period_end = end or as_of
    if period_end > as_of:
        if strict:
            raise ValueError(f"Period end cannot be after today ({as_of.isoformat()}).")
        period_end = as_of
    if start is None:
        period_start = floor
    elif start < floor:
        if strict:
            prev_end = last_reconcile_period_end(account)
            anchor = prev_end.isoformat() if prev_end else "opening balance"
            raise ValueError(
                f"Period start cannot be before {floor.isoformat()} "
                f"(last reconciled through {anchor})."
            )
        period_start = floor
    else:
        period_start = start
    if not strict and period_start > as_of:
        period_start = as_of
    if period_end < period_start:
        if strict:
            raise ValueError("Period start must be on or before period end.")
        # Stale UI range (e.g. after delete/undo) entirely before the reconcile floor.
        period_end = min(period_start, as_of)
    if period_start > period_end:
        raise ValueError("Period start must be on or before period end.")
    return period_start, period_end


def app_current_balance(account: Account, as_of: Optional[date] = None) -> Decimal:
    """Ledger balance through end of ``as_of`` (default today), matching accounts list / timeline."""
    return _balance_at_end_of_date(account.pk, _as_of_date(as_of))


def period_opening_balance(account: Account, period_start: date) -> Decimal:
    """Ledger balance at the start of ``period_start`` (end of prior day)."""
    return _opening_balance(account.pk, period_start)


def last_reconciled_balance(account: Account, as_of: Optional[date] = None) -> Decimal:
    """
    Verified ending balance of the latest completed reconciliation on or before ``as_of``.

    Uses ``bank_current_balance`` (the statement checkpoint). Falls back to
    starting-balance ledger math when the account has never been reconciled
    through ``as_of``.
    """
    from .checkpoints import checkpoint_signed_balance, latest_completed_reconciliation_as_of

    as_of = _as_of_date(as_of)
    prev = latest_completed_reconciliation_as_of(account, as_of)
    if prev is not None:
        return checkpoint_signed_balance(prev, account)

    app_bal = app_current_balance(account, as_of)
    unrec_sum = sum_checked_amounts(unreconciled_transactions_qs(account, as_of))
    return app_bal - unrec_sum


def past_ledger_opening_balance(account: Account, as_of: Optional[date] = None) -> Decimal:
    """
    Opening balance for a ledger view that lists only unreconciled rows.

    Credit cards: positive = amount owed (matches Transactions ledger UI running math).
    """
    bal = last_reconciled_balance(account, as_of)
    if account.account_type == Account.AccountType.CREDIT:
        return abs(bal)
    return bal


def _timeline_row_from_transaction(txn: Transaction) -> dict:
    """Minimal timeline row shape for pending / superseded helpers."""
    source = (txn.source or "").lower()
    return {
        "date": txn.date,
        "status": txn.status,
        "source": source,
        "txn_source": source,
        "rule_id": txn.rule_id,
        "import_match_status": txn.import_match_status,
        "plaid_transaction_id": (txn.plaid_transaction_id or "").strip() or None,
        "amount": txn.amount,
        "account_id": txn.account_id,
        "description": txn.payee or "",
    }


def ledger_today_balance_before_pending(
    account: Account, as_of: Optional[date] = None
) -> Decimal:
    """
    Balance after posted ledger activity through ``as_of``, before pending planned rows.

    Same canonical walk as Recent ``running_balance`` ending — the anchor for Pending →
    Upcoming ``balance_after``. Never includes pending planned rows applied separately
    in the forecast walk.
    """
    from transactions.services.ledger_running_balances import posted_ledger_running_after_walk

    return posted_ledger_running_after_walk(account, as_of=_as_of_date(as_of))


def ledger_today_balances_before_pending(
    accounts: Iterable[Account],
    as_of: Optional[date] = None,
) -> dict[int, Decimal]:
    """Bulk posted-before-pending anchors — same walk as the single-account helper."""
    from transactions.services.historical_ledger import posted_balances_before_pending_for_accounts

    account_list = list(accounts)
    if not account_list:
        return {}
    return posted_balances_before_pending_for_accounts(
        account_list, as_of=_as_of_date(as_of)
    )


def unreconciled_transactions_qs(
    account: Account,
    as_of: Optional[date] = None,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> QuerySet[Transaction]:
    """Unreconciled ledger rows on or after the reconcile floor date."""
    as_of = _as_of_date(as_of)
    floor = _reconcile_floor_date(account, as_of)
    effective_start = max(start, floor) if start is not None else floor
    base = Transaction.objects.filter(
        account=account,
        reconciled=False,
        date__gte=effective_start,
        date__lte=as_of,
    )
    if end is not None:
        base = base.filter(date__lte=min(end, as_of))
    return ledger_visible_transactions(base).select_related("category").order_by("date", "id")


def filter_superseded_planned_transactions(txns: list[Transaction]) -> list[Transaction]:
    """
    Drop forecast PLANNED rows when the same day already has a cleared bank posting for the same amount.

    Matches the transactions ledger so reconcile does not list both "Gen's Rent" and the Zelle deposit.
    """
    if len(txns) < 2:
        return txns
    from timeline.services.ledger import is_superseded_planned_row

    compare_rows = [
        {
            "date": t.date,
            "amount": t.amount,
            "status": t.status,
            "rule_id": t.rule_id,
            "account_id": t.account_id,
            "description": t.payee or "",
            "payee": t.payee or "",
            "txn_source": t.source.lower() if t.source else None,
            "plaid_transaction_id": (t.plaid_transaction_id or "").strip() or None,
            "import_match_status": t.import_match_status,
        }
        for t in txns
    ]
    return [
        txn
        for txn, row in zip(txns, compare_rows)
        if not is_superseded_planned_row(row, compare_rows)
    ]


def _load_reconcile_period_transactions(
    account: Account,
    as_of: date,
    *,
    period_start: date,
    period_end: date,
) -> list[Transaction]:
    """Unreconciled rows for a reconcile period, with import healing and superseded PLANNED removed."""
    # Put back a second identical import that was hidden as a duplicate.
    restore_all_duplicate_plaid_imports(account_id=account.pk)
    release_excess_duplicate_plaid_imports(account_id=account.pk)
    repair_cross_merchant_wrong_matches(account_id=account.pk)
    repair_mismatched_import_links(account_id=account.pk)
    repair_stale_planned_bank_text(account_id=account.pk)
    materialize_unmatched_plaid_imports(account_id=account.pk)
    collapse_materialized_actual_duplicates(account_id=account.pk)
    rematch_unmatched_manual_actuals(account_id=account.pk)
    txns = list(
        unreconciled_transactions_qs(account, as_of, start=period_start, end=period_end)
    )
    heal_unmatched_rule_and_import_links(txns)
    txns = list(
        unreconciled_transactions_qs(account, as_of, start=period_start, end=period_end)
    )
    return filter_superseded_planned_transactions(txns)


def transaction_running_balances(
    account: Account,
    txns: list[Transaction],
    as_of: Optional[date] = None,
) -> dict[int, Decimal]:
    """
    Cumulative **statement** balance after each unreconciled row in the reconcile list.

    Anchors to the last completed reconciliation's bank balance (or ledger opening on first
    reconcile), not ``account.starting_balance`` alone — otherwise running balances diverge from
    the period opening shown in the UI after any prior reconcile.
    """
    if not txns:
        return {}
    as_of = _as_of_date(as_of)
    unreconciled_ids = {t.pk for t in txns}

    prev = last_completed_reconciliation(account)
    if prev is not None:
        running = Decimal(str(prev.bank_current_balance))
        prev_end = last_reconcile_period_end(account)
        walk_from = (prev_end + timedelta(days=1)) if prev_end is not None else _reconcile_floor_date(account, as_of)
    else:
        walk_from = _reconcile_floor_date(account, as_of)
        running = period_opening_balance(account, walk_from)

    result: dict[int, Decimal] = {}
    walk_txns = list(unreconciled_transactions_qs(account, as_of).filter(date__gte=walk_from))
    for txn in filter_superseded_planned_transactions(walk_txns):
        running += txn.amount
        if txn.pk in unreconciled_ids:
            result[txn.pk] = _normalize_credit_balance(account, running).quantize(Decimal("0.01"))
    return result


def sum_checked_amounts(checked: QuerySet[Transaction]) -> Decimal:
    agg = checked.aggregate(total=Coalesce(Sum("amount"), Decimal("0")))
    return Decimal(str(agg["total"]))


def calculating_balance(last_balance: Decimal, checked: QuerySet[Transaction]) -> Decimal:
    return last_balance + sum_checked_amounts(checked)


def calculated_balance_for_checked(
    account: Account,
    opening_bal: Decimal,
    checked_qs: QuerySet[Transaction],
    as_of: Optional[date] = None,
) -> Decimal:
    """
    Balance after the checked rows for reconcile completion.

    Uses period opening + sum of checked amounts only. Unchecked rows in the same period
    are reviewed separately after complete and must not affect the bank balance check.
    """
    _ = (account, as_of)
    checked_list = list(checked_qs.order_by("date", "id"))
    if not checked_list:
        return opening_bal.quantize(Decimal("0.01"))
    total = opening_bal + sum((Decimal(str(t.amount)) for t in checked_list), Decimal("0"))
    return total.quantize(Decimal("0.01"))


def checked_transaction_running_balances(
    opening_bal: Decimal,
    checked_list: Iterable[Transaction],
) -> dict[int, Decimal]:
    """Running balance after each checked row (checked subset only)."""
    result: dict[int, Decimal] = {}
    running = Decimal(str(opening_bal))
    for txn in sorted(checked_list, key=lambda t: (t.date, t.pk)):
        running += txn.amount
        result[txn.pk] = Decimal(str(running)).quantize(Decimal("0.01"))
    return result


def difference_remaining(bank_balance: Decimal, calc_balance: Decimal) -> Decimal:
    return bank_balance - calc_balance


def balances_within_tolerance(diff: Decimal, tolerance: Decimal = BALANCE_TOLERANCE) -> bool:
    return abs(diff) <= tolerance


def unreconciled_ids_through_balance_delta(
    account: Account,
    *,
    period_start: date,
    balance_delta: Decimal,
    exclude_ids: Iterable[int] = (),
) -> list[int]:
    """
    Unreconciled rows (date order from period_start) whose amounts sum to balance_delta.

    Handles import dates after period_end when those rows still belong on the closed statement.
    """
    delta = Decimal(str(balance_delta))
    if balances_within_tolerance(delta):
        return []
    pending = list(
        ledger_visible_transactions(
            Transaction.objects.filter(
                account=account,
                reconciled=False,
                date__gte=period_start,
            ).exclude(pk__in=list(exclude_ids))
        ).order_by("date", "id")
    )
    if not pending:
        return []
    cumulative = Decimal("0")
    ids: list[int] = []
    for txn in pending:
        cumulative += txn.amount
        ids.append(txn.pk)
        if balances_within_tolerance(cumulative - delta):
            return ids
    return []


def restore_reconciled_flags_from_session_entries(account: Account) -> int:
    """Re-apply reconciled=True for rows still tied to active completed session entries."""
    entry_qs = (
        ReconciliationEntry.objects.filter(
            session__account=account,
            session__status=Reconciliation.Status.COMPLETED,
            session__is_active=True,
            transaction__reconciled=False,
        )
        .select_related("session", "transaction")
        .order_by("session_id", "transaction__date", "transaction_id")
    )
    by_session: dict[int, list[int]] = {}
    sessions: dict[int, Reconciliation] = {}
    for entry in entry_qs:
        by_session.setdefault(entry.session_id, []).append(entry.transaction_id)
        sessions[entry.session_id] = entry.session

    if not by_session:
        return 0

    now = timezone.now()
    fixed = 0
    for session_id, txn_ids in by_session.items():
        session = sessions[session_id]
        _mark_transactions_reconciled_for_session(
            account=account,
            session=session,
            transaction_ids=txn_ids,
            opening_balance=Decimal(str(session.last_reconciled_balance)),
            reconciled_at=now,
        )
        fixed += len(txn_ids)
    return fixed


def restore_reconciled_flags_from_reconciliation_link(account: Account) -> int:
    """Fix rows that still point at a completed session but lost reconciled=True."""
    now = timezone.now()
    qs = Transaction.objects.filter(
        account=account,
        reconciled=False,
        reconciliation_id__isnull=False,
        reconciliation__status=Reconciliation.Status.COMPLETED,
        reconciliation__is_active=True,
    )
    return qs.update(
        reconciled=True,
        cleared=True,
        status=Transaction.Status.RECONCILED,
        reconciled_at=now,
    )


def sync_reconciled_ledger_integrity(
    account: Account,
    *,
    seal_closed_period: bool = False,
) -> dict[str, int]:
    """
    Repair reconciled flags and hide re-imported Plaid duplicates.

    Read paths (timeline, reconcile setup, previews) must NOT call this.

    Unsealing surplus auto-sealed leftovers is an administrative repair only
    (``sync_reconciled_ledger`` management command).
    seal_closed_period: only True from explicit reconcile-complete or the management command.
    """
    from .matching import (
        propagate_reconciled_status_to_match_legs,
        suppress_duplicate_plaid_imports_for_reconciled_transactions,
    )

    unsealed = unseal_surplus_reconciled_beyond_session_count(account)
    locked_suppressed = suppress_plaid_imports_in_locked_periods(account_id=account.pk)
    suppressed = suppress_duplicate_plaid_imports_for_reconciled_transactions(
        account_id=account.pk
    )
    flags_from_entries = restore_reconciled_flags_from_session_entries(account)
    flags_from_fk = restore_reconciled_flags_from_reconciliation_link(account)
    sealed = repair_unreconciled_in_last_closed_period(account) if seal_closed_period else 0
    matched = propagate_reconciled_status_to_match_legs(account_id=account.pk)
    if (
        unsealed
        or locked_suppressed
        or flags_from_entries
        or flags_from_fk
        or sealed
        or suppressed
        or matched
    ):
        from common.services.cache import invalidate_financial_cache_for_household

        invalidate_financial_cache_for_household(account.household_id)
    return {
        "unsealed_surplus": unsealed,
        "locked_period_suppressed": locked_suppressed,
        "flags_from_entries": flags_from_entries,
        "flags_from_fk": flags_from_fk,
        "sealed": sealed,
        "suppressed_duplicates": suppressed,
        "matched_legs": matched,
    }


def _mark_transactions_reconciled_for_session(
    *,
    account: Account,
    session: Reconciliation,
    transaction_ids: list[int],
    opening_balance: Decimal,
    reconciled_at,
    prefix_transactions: Iterable[Transaction] = (),
) -> None:
    if not transaction_ids:
        return
    pending = list(
        Transaction.objects.filter(pk__in=transaction_ids, account=account).order_by(
            "date", "id"
        )
    )
    ordered = sorted(
        list(prefix_transactions) + pending,
        key=lambda t: (t.date, t.pk),
    )
    running = checked_transaction_running_balances(opening_balance, ordered)
    Transaction.objects.filter(pk__in=transaction_ids).update(
        reconciled=True,
        reconciled_at=reconciled_at,
        reconciliation=session,
        cleared=True,
        status=Transaction.Status.RECONCILED,
    )
    existing = set(
        ReconciliationEntry.objects.filter(session=session).values_list(
            "transaction_id", flat=True
        )
    )
    ReconciliationEntry.objects.bulk_create(
        [
            ReconciliationEntry(
                session=session,
                transaction_id=pk,
                reconciled_balance=running.get(pk),
            )
            for pk in transaction_ids
            if pk not in existing
        ]
    )
    entry_count = ReconciliationEntry.objects.filter(session=session).count()
    if entry_count > (session.transaction_count or 0):
        session.transaction_count = entry_count
        session.save(update_fields=["transaction_count"])


def unseal_surplus_reconciled_beyond_session_count(account: Account) -> int:
    """
    Undo seal-all leftovers: session entries beyond transaction_count from complete.

    complete_reconciliation stores transaction_count = checked rows, then creates one
    entry per checked id. A later seal-all appended entries for unchecked leftovers,
    locking them incorrectly. Drop those surplus entries and clear their flags.
    """
    prev = last_completed_reconciliation(account)
    if prev is None:
        return 0
    intentional = max(0, int(prev.transaction_count or 0))
    entries = list(
        ReconciliationEntry.objects.filter(session=prev).order_by("id", "pk")
    )
    if len(entries) <= intentional:
        return 0
    surplus = entries[intentional:]
    surplus_entry_ids = [e.pk for e in surplus]
    surplus_txn_ids = [e.transaction_id for e in surplus]
    ReconciliationEntry.objects.filter(pk__in=surplus_entry_ids).delete()
    updated = Transaction.objects.filter(pk__in=surplus_txn_ids, account=account).update(
        reconciled=False,
        reconciliation=None,
        reconciled_at=None,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    if updated:
        from common.services.cache import invalidate_financial_cache_for_household

        invalidate_financial_cache_for_household(account.household_id)
    return updated


def repair_unreconciled_in_last_closed_period(account: Account) -> int:
    """
    Seal unreconciled rows whose amounts complete the last closed statement balance.

    Does not seal intentional unchecked leftovers from a partial reconcile — only rows
    still needed to reach bank_current_balance (legacy sessions that never flagged rows,
    or late imports whose amounts belong on the saved statement).
    """
    prev = last_completed_reconciliation(account)
    if prev is None or prev.period_end_date is None:
        return 0
    period_start = prev.period_start_date or prev.period_end_date
    opening = Decimal(str(prev.last_reconciled_balance))
    target = Decimal(str(prev.bank_current_balance))
    already = Transaction.objects.filter(
        account=account,
        reconciliation=prev,
        reconciled=True,
    ).aggregate(s=Coalesce(Sum("amount"), Decimal("0")))["s"]
    remaining_delta = target - opening - Decimal(str(already or 0))
    ids = unreconciled_ids_through_balance_delta(
        account,
        period_start=period_start,
        balance_delta=remaining_delta,
    )
    if not ids:
        return 0
    now = timezone.now()
    _mark_transactions_reconciled_for_session(
        account=account,
        session=prev,
        transaction_ids=ids,
        opening_balance=opening,
        reconciled_at=now,
    )
    from common.services.cache import invalidate_financial_cache_for_household

    invalidate_financial_cache_for_household(account.household_id)
    return len(ids)


def unreconcile_transactions_after_period_end(account: Account) -> int:
    """
    Clear reconciled flags on rows dated after the last active session's period_end.

    Catches rows linked to the active session, orphan reconciled=True rows (no FK), and
    stale ReconciliationEntry rows left on inactive sessions after a bad auto-seal.
    """
    prev = last_completed_reconciliation(account)
    if prev is None or prev.period_end_date is None:
        return 0
    period_end = prev.period_end_date
    qs = Transaction.objects.filter(
        account=account,
        reconciled=True,
        date__gt=period_end,
    )
    ids = list(qs.values_list("pk", flat=True))
    if not ids:
        return 0
    ReconciliationEntry.objects.filter(transaction_id__in=ids).delete()
    qs.update(
        reconciled=False,
        reconciliation=None,
        reconciled_at=None,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    from common.services.cache import invalidate_financial_cache_for_household

    invalidate_financial_cache_for_household(account.household_id)
    return len(ids)


def get_setup_data(
    account: Account,
    as_of: Optional[date] = None,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> dict[str, Any]:
    """Read-only reconcile setup. Must not create, update, or delete financial records."""
    as_of = _as_of_date(as_of)
    prev = last_completed_reconciliation(account)
    last_period_end = last_reconcile_period_end(account)
    starting = (
        str(_normalize_credit_balance(account, Decimal(str(account.starting_balance))))
        if account.starting_balance is not None
        else None
    )

    if is_all_reconciled_through_today(account, as_of):
        opening_bal = prev.bank_current_balance if prev is not None else period_opening_balance(account, as_of)
        return {
            "all_reconciled_through_today": True,
            "last_reconciled_balance": opening_bal,
            "period_opening_balance": opening_bal,
            "app_current_balance": app_current_balance(account, as_of),
            "unreconciled_transactions": [],
            "running_balances": {},
            "is_first_reconciliation": prev is None,
            "account_starting_balance": starting,
            "min_start_date": as_of,
            "period_start_date": as_of,
            "period_end_date": as_of,
            "last_reconcile_period_end": last_period_end,
            "max_end_date": as_of,
            "latest_session_id": prev.pk if prev else None,
        }

    floor = _reconcile_floor_date(account, as_of)
    period_start, period_end = resolve_period_dates(account, start, end, as_of, strict=False)

    if prev is not None:
        opening_bal = prev.bank_current_balance
    else:
        opening_bal = period_opening_balance(account, period_start)

    app_bal_period_end = app_current_balance(account, period_end)
    txns = _load_reconcile_period_transactions(
        account, as_of, period_start=period_start, period_end=period_end
    )
    running = transaction_running_balances(account, txns, as_of)
    return {
        "all_reconciled_through_today": False,
        "last_reconciled_balance": opening_bal,
        "period_opening_balance": opening_bal,
        "app_current_balance": app_bal_period_end,
        "unreconciled_transactions": txns,
        "running_balances": running,
        "is_first_reconciliation": prev is None,
        "account_starting_balance": starting,
        "min_start_date": floor,
        "period_start_date": period_start,
        "period_end_date": period_end,
        "last_reconcile_period_end": last_period_end,
        "max_end_date": as_of,
        "latest_session_id": prev.pk if prev else None,
    }


def preview_reconciliation(
    *,
    account: Account,
    bank_current_balance: Decimal,
    checked_transaction_ids: list[int],
    period_start: date,
    period_end: date,
    as_of: Optional[date] = None,
) -> dict[str, Any]:
    """
    Canonical live totals for an in-progress reconciliation (no writes).

    Mobile must use this instead of summing checked rows locally. Matches the
    opening / credit-normalization / difference rules used by ``complete_reconciliation``.
    """
    as_of = _as_of_date(as_of)
    period_start, period_end = resolve_period_dates(
        account, period_start, period_end, as_of, strict=True
    )
    bank_current_balance = Decimal(str(bank_current_balance))
    bank_current_balance = _normalize_credit_balance(account, bank_current_balance)

    prev = last_completed_reconciliation(account)
    if prev is not None:
        opening_bal = Decimal(str(prev.bank_current_balance))
    else:
        opening_bal = period_opening_balance(account, period_start)
    opening_bal = Decimal(str(opening_bal)).quantize(Decimal("0.01"))
    bank_current_balance = Decimal(str(bank_current_balance)).quantize(Decimal("0.01"))

    allowed_ids = {
        t.pk
        for t in _load_reconcile_period_transactions(
            account, as_of, period_start=period_start, period_end=period_end
        )
    }
    checked_ids = list(dict.fromkeys(int(x) for x in checked_transaction_ids))
    invalid = [pk for pk in checked_ids if pk not in allowed_ids]
    if invalid:
        raise ValueError(f"Invalid or already reconciled transaction ids: {invalid}")

    checked_list = list(
        Transaction.objects.filter(pk__in=checked_ids, account=account).order_by("date", "id")
    )
    cleared_balance = opening_bal + sum(
        (Decimal(str(txn.amount)) for txn in checked_list), Decimal("0")
    )
    cleared_balance = cleared_balance.quantize(Decimal("0.01"))
    diff = difference_remaining(bank_current_balance, cleared_balance)
    return {
        "account_id": account.pk,
        "period_start_date": period_start,
        "period_end_date": period_end,
        "period_opening_balance": opening_bal,
        "bank_current_balance": bank_current_balance,
        "cleared_balance": cleared_balance,
        "difference": diff,
        "can_complete": balances_within_tolerance(diff),
        "checked_count": len(checked_ids),
        "tolerance": BALANCE_TOLERANCE,
    }


@db_transaction.atomic
def complete_reconciliation(
    *,
    account: Account,
    user,
    bank_current_balance: Decimal,
    checked_transaction_ids: list[int],
    period_start: date,
    period_end: date,
    as_of: Optional[date] = None,
) -> Reconciliation:
    as_of = _as_of_date(as_of)
    account = Account.objects.select_for_update().get(pk=account.pk)
    period_start, period_end = resolve_period_dates(
        account, period_start, period_end, as_of, strict=True
    )
    validate_no_overlapping_active_session(account, period_start, period_end)
    bank_current_balance = Decimal(str(bank_current_balance))
    # Users enter credit "amount owed" as a positive number; store signed debt.
    bank_current_balance = _normalize_credit_balance(account, bank_current_balance)

    prev = last_completed_reconciliation(account)
    if prev is not None:
        opening_bal = Decimal(str(prev.bank_current_balance))
    else:
        opening_bal = period_opening_balance(account, period_start)
    opening_bal = Decimal(str(opening_bal)).quantize(Decimal("0.01"))
    app_bal = Decimal(str(app_current_balance(account, period_end))).quantize(Decimal("0.01"))
    bank_current_balance = Decimal(str(bank_current_balance)).quantize(Decimal("0.01"))

    allowed_ids = {
        t.pk
        for t in _load_reconcile_period_transactions(
            account, as_of, period_start=period_start, period_end=period_end
        )
    }
    checked_ids = list(dict.fromkeys(checked_transaction_ids))
    invalid = [pk for pk in checked_ids if pk not in allowed_ids]
    if invalid:
        raise ValueError(f"Invalid or already reconciled transaction ids: {invalid}")

    checked_list = list(
        Transaction.objects.select_for_update()
        .filter(pk__in=checked_ids, account=account)
        .order_by("date", "id")
    )
    final_bal = opening_bal + sum((Decimal(str(txn.amount)) for txn in checked_list), Decimal("0"))
    final_bal = final_bal.quantize(Decimal("0.01"))
    diff_remaining = difference_remaining(bank_current_balance, final_bal)
    if not balances_within_tolerance(diff_remaining):
        raise ValueError(
            f"Reconciliation does not balance (remaining difference {diff_remaining})."
        )

    running = checked_transaction_running_balances(opening_bal, checked_list)
    now = timezone.now()
    rec = Reconciliation(
        user=user,
        account=account,
        bank_current_balance=bank_current_balance,
        app_current_balance=app_bal,
        last_reconciled_balance=opening_bal,
        final_reconciled_balance=final_bal,
        difference=Decimal("0"),
        period_start_date=period_start,
        period_end_date=period_end,
        transaction_count=len(checked_ids),
        status=Reconciliation.Status.COMPLETED,
        is_active=True,
        completed_at=now,
    )
    try:
        rec.full_clean()
    except ValidationError as exc:
        raise ValueError("; ".join(exc.messages)) from exc
    rec.save()

    if checked_ids:
        Transaction.objects.filter(pk__in=checked_ids, account=account).update(
            reconciled=True,
            reconciled_at=now,
            reconciliation=rec,
            cleared=True,
            status=Transaction.Status.RECONCILED,
        )
        ReconciliationEntry.objects.bulk_create(
            [
                ReconciliationEntry(
                    session=rec,
                    transaction_id=pk,
                    reconciled_balance=running.get(pk),
                )
                for pk in checked_ids
            ]
        )

    sync_reconciled_ledger_integrity(account, seal_closed_period=True)

    # A clean close often changes no repair flags, so the integrity sync
    # above does not bump the timeline cache. The Recent opening is read
    # from that cache and would stay at the pre-reconcile starting balance.
    from common.services.cache import invalidate_financial_cache_for_household

    invalidate_financial_cache_for_household(account.household_id)
    if user is not None and getattr(user, "pk", None):
        invalidate_user_financial_cache(user.pk)
    return rec


def serialize_session_summary(rec: Reconciliation) -> dict[str, Any]:
    return {
        "id": rec.pk,
        "account_id": rec.account_id,
        "period_start_date": rec.period_start_date.isoformat() if rec.period_start_date else None,
        "period_end_date": rec.period_end_date.isoformat() if rec.period_end_date else None,
        "opening_balance": str(rec.last_reconciled_balance),
        "app_balance": str(rec.app_current_balance),
        "calculated_ending_balance": str(rec.final_reconciled_balance),
        "bank_balance": str(rec.bank_current_balance),
        "difference": str(rec.difference),
        "transaction_count": rec.transaction_count,
        "is_active": rec.is_active,
        "is_balanced": abs(rec.difference) <= BALANCE_TOLERANCE,
        "completed_at": rec.completed_at.isoformat() if rec.completed_at else None,
        "completed_by": rec.user.get_username() if rec.user_id else None,
        "undone_at": rec.undone_at.isoformat() if rec.undone_at else None,
        "undone_by": rec.undone_by.get_username() if rec.undone_by_id else None,
    }


def serialize_session_detail(rec: Reconciliation) -> dict[str, Any]:
    summary = serialize_session_summary(rec)
    entries = (
        rec.entries.select_related("transaction", "transaction__category")
        .order_by("transaction__date", "transaction__id")
    )
    summary["account_name"] = rec.account.name
    summary["transactions"] = [
        {
            "id": entry.transaction_id,
            "date": entry.transaction.date.isoformat(),
            "payee": entry.transaction.payee,
            "memo": entry.transaction.memo,
            "category": entry.transaction.category.name if entry.transaction.category_id else None,
            "amount": str(entry.transaction.amount),
            "reconciled_balance": str(entry.reconciled_balance) if entry.reconciled_balance is not None else None,
            "source": entry.transaction.source,
            "plaid_transaction_id": (entry.transaction.plaid_transaction_id or "").strip() or None,
            "import_match_status": entry.transaction.import_match_status,
            "rule_id": entry.transaction.rule_id,
        }
        for entry in entries
    ]
    return summary


@db_transaction.atomic
def reset_reconciliation_history_for_account(
    account: Account,
    *,
    user=None,
    reason: str = "ledger_reset",
) -> dict[str, Any]:
    """
    Deactivate all active reconciliation sessions and clear reconciled flags on the account.

    Used when the ledger is wiped and re-imported so reconcile is not locked to a prior period end.
    """
    now = timezone.now()
    active_sessions = list(
        _active_completed_qs(account).order_by("completed_at", "id")
    )
    if not active_sessions:
        txn_cleared = Transaction.objects.filter(account=account, reconciled=True).update(
            reconciled=False,
            reconciled_at=None,
            reconciliation=None,
            status=Transaction.Status.CLEARED,
        )
        return {
            "sessions_deactivated": 0,
            "transactions_unreconciled_count": txn_cleared,
            "reason": reason,
        }

    for session in active_sessions:
        session.is_active = False
        session.undone_at = now
        session.undone_by = user
        session.notes = (
            f"{session.notes}\n[{reason}]".strip()
            if session.notes
            else f"[{reason}]"
        )
        session.save(update_fields=["is_active", "undone_at", "undone_by", "notes", "updated_at"])

    txn_cleared = Transaction.objects.filter(account=account, reconciled=True).update(
        reconciled=False,
        reconciled_at=None,
        reconciliation=None,
        status=Transaction.Status.CLEARED,
    )
    if user is not None and getattr(user, "pk", None):
        invalidate_user_financial_cache(user.pk)
    return {
        "sessions_deactivated": len(active_sessions),
        "transactions_unreconciled_count": txn_cleared,
        "reason": reason,
    }


@db_transaction.atomic
def undo_reconciliation(*, session: Reconciliation, user) -> dict[str, Any]:
    if session.status != Reconciliation.Status.COMPLETED:
        raise ValueError("Only completed reconciliation sessions can be undone.")
    if not session.is_active:
        raise ValueError("This reconciliation session has already been undone.")

    latest = last_completed_reconciliation(session.account)
    if latest is None or latest.pk != session.pk:
        raise ValueError("Only the latest active reconciliation session can be undone.")

    txn_ids = list(session.entries.values_list("transaction_id", flat=True))
    if not txn_ids:
        txn_ids = list(
            Transaction.objects.filter(reconciliation=session).values_list("pk", flat=True)
        )

    now = timezone.now()
    updated = Transaction.objects.filter(pk__in=txn_ids, reconciliation=session).update(
        reconciled=False,
        reconciled_at=None,
        reconciliation=None,
        status=Transaction.Status.CLEARED,
    )

    session.is_active = False
    session.undone_at = now
    session.undone_by = user
    session.save(update_fields=["is_active", "undone_at", "undone_by", "updated_at"])

    new_last_end = last_reconcile_period_end(session.account)
    if user is not None and getattr(user, "pk", None):
        invalidate_user_financial_cache(user.pk)
    from common.services.cache import invalidate_financial_cache_for_household

    invalidate_financial_cache_for_household(session.account.household_id)
    return {
        "success": True,
        "account_id": session.account_id,
        "undone_session_id": session.pk,
        "transactions_unreconciled_count": updated,
        "new_last_reconciled_through": new_last_end.isoformat() if new_last_end else None,
    }
