from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Account
from core.models import Household, HouseholdMembership
from transactions.models import Reconciliation, ReconciliationEntry, Transaction
from transactions.services.reconciliation import (
    BALANCE_TOLERANCE,
    app_current_balance,
    balances_within_tolerance,
    calculated_balance_for_checked,
    calculating_balance,
    complete_reconciliation,
    difference_remaining,
    filter_superseded_planned_transactions,
    get_setup_data,
    last_completed_reconciliation,
    last_reconcile_period_end,
    last_reconciled_balance,
    min_reconcile_start_date,
    sum_checked_amounts,
    undo_reconciliation,
    validate_no_overlapping_active_session,
)
from transactions.services.posting import post_transaction

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="reconcile_user", password="pass1234")


@pytest.fixture
def household(db, user):
    h = Household.objects.create(name="Reconcile HH")
    HouseholdMembership.objects.create(household=h, user=user, role=HouseholdMembership.Role.OWNER)
    return h


@pytest.fixture
def account(db, household):
    return Account.objects.create(
        household=household,
        account_type=Account.AccountType.CHECKING,
        name="Checking",
        currency="USD",
        starting_balance=Decimal("1000.00"),
    )


@pytest.fixture
def auth_client(api_client, user):
    api_client.force_authenticate(user=user)
    return api_client


@pytest.fixture
def api_client():
    return APIClient()


class TestReconciliationCalculations:
    def test_last_reconciled_balance_defaults_to_starting_balance(self, account):
        assert last_reconciled_balance(account) == Decimal("1000.00")

    def test_app_current_balance_includes_posted_transactions(self, account, user):
        post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Coffee",
            amount=Decimal("-5.00"),
        )
        assert app_current_balance(account) == Decimal("995.00")

    def test_calculating_balance_and_tolerance(self, account, user):
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Deposit",
            amount=Decimal("50.00"),
        )
        t2 = post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Gas",
            amount=Decimal("-20.00"),
        )
        last = last_reconciled_balance(account)
        checked = Transaction.objects.filter(pk__in=[t1.pk, t2.pk])
        assert sum_checked_amounts(checked) == Decimal("30.00")
        calc = calculating_balance(last, checked)
        assert calc == Decimal("1030.00")
        bank = Decimal("1030.00")
        diff = difference_remaining(bank, calc)
        assert balances_within_tolerance(diff, BALANCE_TOLERANCE)

    def test_complete_reconciliation_marks_transactions(self, account, user):
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Paycheck",
            amount=Decimal("500.00"),
        )
        last = last_reconciled_balance(account)
        bank = last + t1.amount
        rec = complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=bank,
            checked_transaction_ids=[t1.pk],
            period_start=timezone.localdate(),
            period_end=timezone.localdate(),
        )
        t1.refresh_from_db()
        assert rec.status == Reconciliation.Status.COMPLETED
        assert rec.final_reconciled_balance == bank
        assert rec.difference == Decimal("0")
        assert rec.transaction_count == 1
        assert rec.is_active is True
        assert t1.reconciled is True
        assert t1.reconciliation_id == rec.pk
        assert t1.reconciled_at is not None
        assert ReconciliationEntry.objects.filter(session=rec, transaction=t1).exists()

    def test_completed_statement_replaces_starting_balance_as_recent_opening(
        self, account, user, household
    ):
        """Hide-reconciled Recent must open at the statement, not the old starting balance."""
        from transactions.services.reconciliation import past_ledger_opening_balance

        account.starting_balance = Decimal("2402.71")
        account.save(update_fields=["starting_balance"])
        txn = post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Cleared activity",
            amount=Decimal("-2026.58"),
        )
        rev_before = household.financial_revision
        complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=Decimal("376.13"),
            checked_transaction_ids=[txn.pk],
            period_start=timezone.localdate(),
            period_end=timezone.localdate(),
        )
        household.refresh_from_db()
        assert household.financial_revision > rev_before
        assert last_reconciled_balance(account) == Decimal("376.13")
        assert past_ledger_opening_balance(account) == Decimal("376.13")
        setup = get_setup_data(account)
        assert Decimal(str(setup["last_reconciled_balance"])) == Decimal("376.13")

    def test_transaction_running_balances_are_cumulative_per_row(self, account, user):
        post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 1, 29),
            payee="A",
            amount=Decimal("100.00"),
        )
        t2 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 1, 29),
            payee="B",
            amount=Decimal("50.00"),
        )
        from transactions.services.reconciliation import transaction_running_balances

        txns = list(
            __import__("transactions.services.reconciliation", fromlist=["unreconciled_transactions_qs"])
            .unreconciled_transactions_qs(account)
        )
        balances = transaction_running_balances(account, txns)
        assert balances[txns[0].pk] == Decimal("1100.00")
        assert balances[t2.pk] == Decimal("1150.00")

    def test_running_balances_follow_last_bank_reconcile_not_raw_ledger(self, account, user):
        """After a prior reconcile, running balances must start from the saved bank balance."""
        from transactions.services.reconciliation import transaction_running_balances

        post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 10),
            payee="Old",
            amount=Decimal("-5000.00"),
        )
        adj = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 13),
            payee="Adjust",
            amount=Decimal("236.52"),
        )
        complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=Decimal("1236.52"),
            checked_transaction_ids=[adj.pk],
            period_start=date(2026, 5, 10),
            period_end=date(2026, 5, 13),
        )
        payroll = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 14),
            payee="Payroll",
            amount=Decimal("1835.52"),
        )
        txns = list(
            __import__("transactions.services.reconciliation", fromlist=["unreconciled_transactions_qs"])
            .unreconciled_transactions_qs(account, start=date(2026, 5, 14), end=date(2026, 5, 14))
        )
        balances = transaction_running_balances(account, txns)
        assert balances[payroll.pk] == Decimal("3072.04")

    def test_calculated_balance_for_checked_uses_running_balance(self, account, user):
        """After a prior reconcile, opening + raw sum can disagree with running balances."""
        from transactions.services.reconciliation import (
            calculated_balance_for_checked,
            transaction_running_balances,
            unreconciled_transactions_qs,
        )

        post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 10),
            payee="Old",
            amount=Decimal("-5000.00"),
        )
        adj = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 13),
            payee="Adjust",
            amount=Decimal("236.52"),
        )
        complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=Decimal("1236.52"),
            checked_transaction_ids=[adj.pk],
            period_start=date(2026, 5, 10),
            period_end=date(2026, 5, 13),
        )
        payroll = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 14),
            payee="Payroll",
            amount=Decimal("1835.52"),
        )
        fee = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 14),
            payee="Fee",
            amount=Decimal("-21.21"),
        )
        txns = list(
            unreconciled_transactions_qs(
                account, start=date(2026, 5, 14), end=date(2026, 5, 14)
            )
        )
        opening = Decimal("1236.52")
        checked = Transaction.objects.filter(pk__in=[payroll.pk, fee.pk])
        raw_sum = calculating_balance(opening, checked)
        assert raw_sum == Decimal("3050.83")
        assert calculated_balance_for_checked(account, opening, checked) == Decimal("3050.83")
        running = transaction_running_balances(account, txns)
        assert running[fee.pk] == Decimal("3050.83")

    def test_complete_reconciliation_after_prior_session_uses_running_balance(self, account, user):
        post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 10),
            payee="Old",
            amount=Decimal("-5000.00"),
        )
        adj = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 13),
            payee="Adjust",
            amount=Decimal("236.52"),
        )
        complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=Decimal("1236.52"),
            checked_transaction_ids=[adj.pk],
            period_start=date(2026, 5, 10),
            period_end=date(2026, 5, 13),
        )
        payroll = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 14),
            payee="Payroll",
            amount=Decimal("1835.52"),
        )
        fee = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 14),
            payee="Fee",
            amount=Decimal("-21.21"),
        )
        bank = Decimal("3050.83")
        rec = complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=bank,
            checked_transaction_ids=[payroll.pk, fee.pk],
            period_start=date(2026, 5, 14),
            period_end=date(2026, 5, 14),
        )
        assert rec.final_reconciled_balance == bank

    def test_complete_reconciliation_with_unchecked_siblings_in_period(self, account, user):
        """Partial selection: unchecked rows in the period must not block completion."""
        checked_a = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Deposit",
            amount=Decimal("100.00"),
        )
        post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Pending fee",
            amount=Decimal("-50.00"),
        )
        checked_c = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Refund",
            amount=Decimal("25.00"),
        )
        opening = last_reconciled_balance(account)
        bank = opening + Decimal("125.00")
        rec = complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=bank,
            checked_transaction_ids=[checked_a.pk, checked_c.pk],
            period_start=date(2026, 6, 1),
            period_end=date(2026, 6, 1),
        )
        assert rec.final_reconciled_balance == bank
        pending = Transaction.objects.get(payee="Pending fee")
        assert pending.reconciled is False

    def test_complete_reconciliation_rejects_imbalance(self, account, user):
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=timezone.localdate(),
            payee="Snack",
            amount=Decimal("-3.00"),
        )
        with pytest.raises(ValueError, match="does not balance"):
            complete_reconciliation(
                account=account,
                user=user,
                bank_current_balance=Decimal("999.00"),
                checked_transaction_ids=[t1.pk],
                period_start=timezone.localdate(),
                period_end=timezone.localdate(),
            )


def test_reconcile_setup_all_reconciled_through_today(auth_client, account, user):
    today = timezone.localdate()
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=today,
        payee="Coffee",
        amount=Decimal("-4.50"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("995.50"),
        checked_transaction_ids=[txn.pk],
        period_start=today,
        period_end=today,
    )
    r = auth_client.get("/api/reconcile/setup/", {"account_id": account.pk})
    assert r.status_code == 200, r.data
    data = r.json()
    assert data["all_reconciled_through_today"] is True
    assert data["unreconciled_transactions"] == []
    assert data["last_reconcile_period_end"] == today.isoformat()


def test_reconcile_setup_after_same_day_imports_post_reconcile(auth_client, account, user):
    """New unreconciled rows on the last reconciled day must not 400 the setup endpoint."""
    today = timezone.localdate()
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=today,
        payee="Coffee",
        amount=Decimal("-4.50"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("995.50"),
        checked_transaction_ids=[txn.pk],
        period_start=today,
        period_end=today,
    )
    post_transaction(
        user=user,
        account_id=account.pk,
        date=today,
        payee="Snack",
        amount=Decimal("-2.00"),
    )
    r = auth_client.get("/api/reconcile/setup/", {"account_id": account.pk})
    assert r.status_code == 200, r.data
    data = r.json()
    assert data["all_reconciled_through_today"] is False
    assert data["min_start_date"] == today.isoformat()
    assert data["period_start_date"] == today.isoformat()
    assert len(data["unreconciled_transactions"]) >= 1


def test_reconcile_setup_api_returns_date_range_fields(auth_client, account):
    r = auth_client.get("/api/reconcile/setup/", {"account_id": account.pk})
    assert r.status_code == 200, r.data
    data = r.json()
    assert data["last_reconciled_balance"] == "1000.00"
    assert data["period_opening_balance"] == "1000.00"
    assert data["app_current_balance"] == "1000.00"
    assert "min_start_date" in data
    assert "period_start_date" in data
    assert "period_end_date" in data
    assert data["unreconciled_transactions"] == []


def test_unreconciled_excludes_dates_on_or_before_last_period_end(account, user):
    """Rows on/before a completed period end never reappear, even if reconciled=False."""
    jan = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 1, 15),
        payee="Old",
        amount=Decimal("5.00"),
    )
    feb = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 2, 10),
        payee="Mid",
        amount=Decimal("10.00"),
    )
    mar = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 3, 5),
        payee="New",
        amount=Decimal("3.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1015.00"),
        checked_transaction_ids=[feb.pk],
        period_start=date(2026, 2, 1),
        period_end=date(2026, 2, 27),
    )
    jan.refresh_from_db()
    assert jan.reconciled is False
    from transactions.services.reconciliation import get_setup_data

    data = get_setup_data(
        account,
        start=date(2026, 1, 1),
        end=date(2026, 3, 5),
    )
    ids = [t.pk for t in data["unreconciled_transactions"]]
    assert jan.pk not in ids
    assert feb.pk not in ids
    assert mar.pk in ids
    assert data["min_start_date"] == date(2026, 2, 28)
    assert data["period_start_date"] == date(2026, 2, 28)


def test_reconcile_date_range_limits_start_after_prior_period(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 1, 10),
        payee="A",
        amount=Decimal("10.00"),
    )
    t2 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 1, 20),
        payee="B",
        amount=Decimal("5.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1010.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 1, 10),
        period_end=date(2026, 1, 10),
    )
    r = auth_client.get(
        "/api/reconcile/setup/",
        {"account_id": account.pk, "start": "2026-01-10", "end": "2026-01-31"},
    )
    assert r.status_code == 200, r.data
    body = r.json()
    assert body["min_start_date"] == "2026-01-11"
    assert body["period_start_date"] == "2026-01-11"
    assert len(body["unreconciled_transactions"]) == 1
    assert body["unreconciled_transactions"][0]["id"] == t2.pk


def test_reconcile_setup_clamps_stale_period_before_floor(auth_client, account, user):
    """Stale cached start/end entirely before the reconcile floor must not 400."""
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 2, 1),
        payee="A",
        amount=Decimal("10.00"),
    )
    t2 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 2, 10),
        payee="B",
        amount=Decimal("5.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1010.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 2, 1),
        period_end=date(2026, 2, 2),
    )
    r = auth_client.get(
        "/api/reconcile/setup/",
        {"account_id": account.pk, "start": "2026-01-30", "end": "2026-02-02"},
    )
    assert r.status_code == 200, r.data
    body = r.json()
    assert body["min_start_date"] == "2026-02-03"
    assert body["period_start_date"] == "2026-02-03"
    assert body["period_end_date"] == "2026-02-03"
    assert body["unreconciled_transactions"] == []

    r2 = auth_client.get(
        "/api/reconcile/setup/",
        {"account_id": account.pk, "start": "2026-02-03", "end": "2026-02-10"},
    )
    assert r2.status_code == 200, r2.data
    ids = [row["id"] for row in r2.json()["unreconciled_transactions"]]
    assert ids == [t2.pk]


def test_reconcile_setup_clamps_period_end_after_today(auth_client, account, user):
    post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 1, 10),
        payee="A",
        amount=Decimal("10.00"),
    )
    r = auth_client.get(
        "/api/reconcile/setup/",
        {"account_id": account.pk, "start": "2026-01-10", "end": "2099-12-31"},
    )
    assert r.status_code == 200, r.data
    body = r.json()
    assert body["period_end_date"] == timezone.localdate().isoformat()


def test_reconcile_complete_api(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="Interest",
        amount=Decimal("10.00"),
    )
    bank = "1010.00"
    r = auth_client.post(
        "/api/reconcile/complete/",
        {
            "account_id": account.pk,
            "bank_current_balance": bank,
            "checked_transaction_ids": [t1.pk],
            "period_start_date": timezone.localdate().isoformat(),
            "period_end_date": timezone.localdate().isoformat(),
        },
        format="json",
    )
    assert r.status_code == 201, r.data
    body = r.json()
    assert body["final_reconciled_balance"] == bank
    t1.refresh_from_db()
    assert t1.reconciled is True


def test_reconcile_complete_api_rejects_bad_balance(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="Fee",
        amount=Decimal("-2.00"),
    )
    r = auth_client.post(
        "/api/reconcile/complete/",
        {
            "account_id": account.pk,
            "bank_current_balance": "500.00",
            "checked_transaction_ids": [t1.pk],
            "period_start_date": timezone.localdate().isoformat(),
            "period_end_date": timezone.localdate().isoformat(),
        },
        format="json",
    )
    assert r.status_code == 400


def test_overlapping_active_sessions_rejected(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="A",
        amount=Decimal("10.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1010.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    with pytest.raises(ValueError, match="overlapping"):
        validate_no_overlapping_active_session(
            account,
            date(2026, 5, 12),
            date(2026, 5, 20),
        )


def test_same_day_continuation_is_not_an_overlapping_session(account, user):
    """Leftover rows on the close date may start the next session on that same day."""
    first = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 8, 17),
        payee="Checked in first session",
        amount=Decimal("-10.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("990.00"),
        checked_transaction_ids=[first.pk],
        period_start=date(2026, 8, 17),
        period_end=date(2026, 8, 17),
    )
    leftover = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 8, 17),
        payee="Arrived after close",
        amount=Decimal("-5.00"),
    )
    later = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 8, 19),
        payee="Later",
        amount=Decimal("-2.00"),
    )
    validate_no_overlapping_active_session(
        account,
        date(2026, 8, 17),
        date(2026, 9, 1),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("983.00"),
        checked_transaction_ids=[leftover.pk, later.pk],
        period_start=date(2026, 8, 17),
        period_end=date(2026, 9, 1),
    )
    leftover.refresh_from_db()
    later.refresh_from_db()
    assert rec.period_start_date == date(2026, 8, 17)
    assert leftover.reconciled is True
    assert later.reconciled is True


def test_latest_session_and_next_period_start(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="Seed",
        amount=Decimal("1.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1001.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    latest = last_completed_reconciliation(account)
    assert latest is not None
    assert latest.period_end_date == date(2026, 5, 13)
    assert last_reconcile_period_end(account) == date(2026, 5, 13)
    assert min_reconcile_start_date(account) == date(2026, 5, 14)


def test_undo_latest_session_clears_transaction_flags(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="Deposit",
        amount=Decimal("25.00"),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1025.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    result = undo_reconciliation(session=rec, user=user)
    t1.refresh_from_db()
    rec.refresh_from_db()
    assert result["success"] is True
    assert result["transactions_unreconciled_count"] == 1
    assert t1.reconciled is False
    assert t1.reconciled_at is None
    assert t1.reconciliation_id is None
    assert rec.is_active is False
    assert rec.undone_at is not None
    assert ReconciliationEntry.objects.filter(session=rec).exists()
    assert Transaction.objects.filter(pk=t1.pk).exists()


def test_cannot_undo_non_latest_session(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="First",
        amount=Decimal("1.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1001.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    t2 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 20),
        payee="Later",
        amount=Decimal("10.00"),
    )
    rec2 = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1011.00"),
        checked_transaction_ids=[t2.pk],
        period_start=date(2026, 5, 14),
        period_end=date(2026, 5, 26),
    )
    older = Reconciliation.objects.filter(account=account).order_by("completed_at").first()
    with pytest.raises(ValueError, match="latest"):
        undo_reconciliation(session=older, user=user)
    assert rec2.is_active is True


def test_reconcile_sessions_list_api(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="List",
        amount=Decimal("1.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1001.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    r = auth_client.get("/api/reconcile/sessions/", {"account_id": account.pk})
    assert r.status_code == 200, r.data
    body = r.json()
    assert len(body["results"]) == 1
    assert body["results"][0]["can_undo"] is True
    assert body["results"][0]["bank_balance"] == "1001.00"


def test_reconcile_session_detail_api(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 5, 10),
        payee="Coffee",
        amount=Decimal("-4.00"),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("996.00"),
        checked_transaction_ids=[t1.pk],
        period_start=date(2026, 5, 10),
        period_end=date(2026, 5, 13),
    )
    r = auth_client.get(f"/api/reconcile/sessions/{rec.pk}/")
    assert r.status_code == 200, r.data
    body = r.json()
    assert body["transaction_count"] == 1
    assert len(body["transactions"]) == 1
    assert body["transactions"][0]["payee"] == "Coffee"


def test_reconcile_session_undo_api(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="Refund",
        amount=Decimal("12.00"),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1012.00"),
        checked_transaction_ids=[t1.pk],
        period_start=timezone.localdate(),
        period_end=timezone.localdate(),
    )
    r = auth_client.post(f"/api/reconcile/sessions/{rec.pk}/undo/", {}, format="json")
    assert r.status_code == 200, r.data
    body = r.json()
    assert body["success"] is True
    assert body["transactions_unreconciled_count"] == 1
    t1.refresh_from_db()
    assert t1.reconciled is False


def test_reconcile_setup_hides_superseded_planned_when_bank_row_exists(account, user):
    """Recurring forecast + same-day Plaid deposit should not both appear in reconcile."""
    d = date(2026, 6, 3)
    amt = Decimal("1800.00")
    planned = Transaction.objects.create(
        account=account,
        date=d,
        payee="Gen's Rent",
        amount=amt,
        source=Transaction.Source.RULE,
        status=Transaction.Status.PLANNED,
    )
    bank = Transaction.objects.create(
        account=account,
        date=d,
        payee="Zelle payment from GENEVIEVE DUCLOS WFCT128CLCFF",
        amount=amt,
        source=Transaction.Source.PLAID,
        plaid_transaction_id="pl-gens-rent-jun3",
        imported_description="Zelle payment from GENEVIEVE DUCLOS WFCT128CLCFF",
        import_match_status=Transaction.ImportMatchStatus.UNMATCHED,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    data = get_setup_data(account, start=d, end=d)
    ids = [t.pk for t in data["unreconciled_transactions"]]
    assert planned.pk not in ids
    assert bank.pk in ids


def test_reconcile_running_balance_excludes_superseded_planned_duplicate(account, user):
    """Gen's Rent forecast must not inflate running balances when the Zelle deposit cleared same day."""
    from transactions.services.reconciliation import transaction_running_balances

    d = date(2026, 6, 3)
    amt = Decimal("1800.00")
    opening = Decimal("1499.82")
    account.starting_balance = opening
    account.save(update_fields=["starting_balance", "updated_at"])
    planned = Transaction.objects.create(
        account=account,
        date=d,
        payee="Gen's Rent",
        amount=amt,
        source=Transaction.Source.RULE,
        status=Transaction.Status.PLANNED,
    )
    bank = Transaction.objects.create(
        account=account,
        date=d,
        payee="Zelle payment from GENEVIEVE DUCLOS WFCT128CLCFF",
        amount=amt,
        source=Transaction.Source.ACTUAL,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    data = get_setup_data(account, start=d, end=d)
    assert planned.pk not in {t.pk for t in data["unreconciled_transactions"]}
    assert bank.pk in data["running_balances"]
    assert data["running_balances"][bank.pk] == opening + amt
    rb = transaction_running_balances(account, data["unreconciled_transactions"], d)
    assert rb[bank.pk] == opening + amt


def test_filter_superseded_planned_transactions(account):
    d = date(2026, 6, 3)
    amt = Decimal("1800.00")
    planned = Transaction.objects.create(
        account=account,
        date=d,
        payee="Gen's Rent",
        amount=amt,
        source=Transaction.Source.RULE,
        status=Transaction.Status.PLANNED,
    )
    bank = Transaction.objects.create(
        account=account,
        date=d,
        payee="Zelle payment from GENEVIEVE DUCLOS",
        amount=amt,
        source=Transaction.Source.PLAID,
        plaid_transaction_id="pl-dup-test",
        import_match_status=Transaction.ImportMatchStatus.UNMATCHED,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    filtered = filter_superseded_planned_transactions([planned, bank])
    assert [t.pk for t in filtered] == [bank.pk]


def test_reconcile_setup_hides_rent_when_materialized_zelle_exists(account, user):
    """Scheduled Rent must not appear when a cleared -3100 Zelle import posted same day."""
    d = date(2026, 7, 2)
    amt = Decimal("-3100.00")
    planned = Transaction.objects.create(
        account=account,
        date=d,
        payee="Rent",
        amount=amt,
        source=Transaction.Source.RULE,
        status=Transaction.Status.PLANNED,
    )
    bank = Transaction.objects.create(
        account=account,
        date=d,
        payee="Zelle payment to RYAN MANCEBO JPM99co1l9gu",
        amount=amt,
        source=Transaction.Source.ACTUAL,
        plaid_transaction_id="pl-rent-zelle-jul2",
        import_match_status=Transaction.ImportMatchStatus.NONE,
        cleared=True,
        status=Transaction.Status.CLEARED,
    )
    data = get_setup_data(account, start=d, end=d)
    ids = [t.pk for t in data["unreconciled_transactions"]]
    assert planned.pk not in ids
    assert bank.pk in ids


class TestReconciliationSeal:
    def test_repair_marks_orphan_statement_rows_on_setup(self, account, user):
        opening = Decimal("1000.00")
        account.starting_balance = opening
        account.save(update_fields=["starting_balance"])
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 5),
            payee="AT&T",
            amount=Decimal("-257.08"),
        )
        t2 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 13),
            payee="CAPITAL ONE ONLINE PYMT",
            amount=Decimal("250.00"),
        )
        t3 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 3),
            payee="INTEREST CHARGE",
            amount=Decimal("-19.87"),
        )
        bank = opening + t1.amount + t2.amount + t3.amount
        assert bank == Decimal("973.05")
        rec = Reconciliation.objects.create(
            user=user,
            account=account,
            bank_current_balance=bank,
            app_current_balance=bank,
            last_reconciled_balance=opening,
            final_reconciled_balance=bank,
            difference=Decimal("0"),
            period_start_date=date(2026, 5, 5),
            period_end_date=date(2026, 6, 2),
            transaction_count=3,
            status=Reconciliation.Status.COMPLETED,
            is_active=True,
            completed_at=timezone.now(),
        )
        # Simulate legacy bug: session saved but rows stayed unreconciled.
        assert all(not t.reconciled for t in (t1, t2, t3))

        from transactions.services.reconciliation import repair_unreconciled_in_last_closed_period

        repaired = repair_unreconciled_in_last_closed_period(account)
        assert repaired == 3
        for txn in (t1, t2, t3):
            txn.refresh_from_db()
            assert txn.reconciled is True
            assert txn.reconciliation_id == rec.pk

        get_setup_data(account)
        assert Transaction.objects.filter(account=account, reconciled=False).count() == 0

    def test_sync_restores_flags_from_session_entries(self, account, user):
        opening = Decimal("1000.00")
        account.starting_balance = opening
        account.save(update_fields=["starting_balance"])
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 13),
            payee="CAPITAL ONE ONLINE PYMT",
            amount=Decimal("550.00"),
        )
        bank = opening + t1.amount
        rec = Reconciliation.objects.create(
            user=user,
            account=account,
            bank_current_balance=bank,
            app_current_balance=bank,
            last_reconciled_balance=opening,
            final_reconciled_balance=bank,
            difference=Decimal("0"),
            period_start_date=date(2026, 5, 1),
            period_end_date=date(2026, 5, 31),
            transaction_count=1,
            status=Reconciliation.Status.COMPLETED,
            is_active=True,
            completed_at=timezone.now(),
        )
        ReconciliationEntry.objects.create(
            session=rec,
            transaction=t1,
            reconciled_balance=bank,
        )
        t1.reconciled = False
        t1.reconciliation = None
        t1.save(update_fields=["reconciled", "reconciliation"])

        from transactions.services.reconciliation import sync_reconciled_ledger_integrity

        result = sync_reconciled_ledger_integrity(account)
        t1.refresh_from_db()
        assert result["flags_from_entries"] == 1
        assert t1.reconciled is True
        assert t1.reconciliation_id == rec.pk

    def test_seal_rows_matching_statement_balance(self, account, user):
        opening = Decimal("1000.00")
        account.starting_balance = opening
        account.save(update_fields=["starting_balance"])
        may_rows = [
            post_transaction(
                user=user,
                account_id=account.pk,
                date=date(2026, 5, 5),
                payee="CAPITAL ONE ONLINE PYMT",
                amount=Decimal("32.00"),
            ),
            post_transaction(
                user=user,
                account_id=account.pk,
                date=date(2026, 5, 13),
                payee="CAPITAL ONE ONLINE PYMT",
                amount=Decimal("550.00"),
            ),
            post_transaction(
                user=user,
                account_id=account.pk,
                date=date(2026, 5, 14),
                payee="Amazon",
                amount=Decimal("-23.67"),
            ),
        ]
        leftover = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 5, 20),
            payee="Not on statement",
            amount=Decimal("-99.00"),
        )
        bank = opening + sum(t.amount for t in may_rows)
        rec = Reconciliation.objects.create(
            user=user,
            account=account,
            bank_current_balance=bank,
            app_current_balance=bank,
            last_reconciled_balance=opening,
            final_reconciled_balance=bank,
            difference=Decimal("0"),
            period_start_date=date(2026, 5, 1),
            period_end_date=date(2026, 5, 31),
            transaction_count=len(may_rows),
            status=Reconciliation.Status.COMPLETED,
            is_active=True,
            completed_at=timezone.now(),
        )
        from transactions.services.reconciliation import sync_reconciled_ledger_integrity

        sync_reconciled_ledger_integrity(account, seal_closed_period=True)
        for txn in may_rows:
            txn.refresh_from_db()
            assert txn.reconciled is True, txn.payee
            assert txn.reconciliation_id == rec.pk
        leftover.refresh_from_db()
        assert leftover.reconciled is False

    def test_unreconcile_transactions_after_period_end(self, account, user):
        opening = Decimal("1000.00")
        account.starting_balance = opening
        account.save(update_fields=["starting_balance"])
        in_period = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="In period",
            amount=Decimal("-50.00"),
        )
        after_period = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 5),
            payee="After period",
            amount=Decimal("-25.00"),
        )
        # Statement balance only includes in-period activity (after_period is next period).
        bank = opening + in_period.amount
        rec = Reconciliation.objects.create(
            user=user,
            account=account,
            bank_current_balance=bank,
            app_current_balance=bank,
            last_reconciled_balance=opening,
            final_reconciled_balance=bank,
            difference=Decimal("0"),
            period_start_date=date(2026, 5, 1),
            period_end_date=date(2026, 6, 2),
            transaction_count=1,
            status=Reconciliation.Status.COMPLETED,
            is_active=True,
            completed_at=timezone.now(),
        )
        from transactions.services.reconciliation import (
            repair_unreconciled_in_last_closed_period,
            unreconcile_transactions_after_period_end,
        )

        repair_unreconciled_in_last_closed_period(account)
        after_period.refresh_from_db()
        assert after_period.reconciled is False

        after_period.reconciled = True
        after_period.reconciliation = rec
        after_period.save(update_fields=["reconciled", "reconciliation"])
        ReconciliationEntry.objects.create(
            session=rec,
            transaction=after_period,
            reconciled_balance=bank,
        )
        assert unreconcile_transactions_after_period_end(account) == 1
        after_period.refresh_from_db()
        in_period.refresh_from_db()
        assert after_period.reconciled is False
        assert after_period.reconciliation_id is None
        assert in_period.reconciled is True

    def test_complete_leaves_unchecked_editable_and_unseals_surplus(self, account, user):
        """Partial complete must not lock leftovers; surplus seal-all entries are cleared."""
        checked_a = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Deposit",
            amount=Decimal("100.00"),
        )
        leftover = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Duplicate fee",
            amount=Decimal("-50.00"),
        )
        checked_c = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 6, 1),
            payee="Refund",
            amount=Decimal("25.00"),
        )
        opening = last_reconciled_balance(account)
        bank = opening + Decimal("125.00")
        rec = complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=bank,
            checked_transaction_ids=[checked_a.pk, checked_c.pk],
            period_start=date(2026, 6, 1),
            period_end=date(2026, 6, 1),
        )
        leftover.refresh_from_db()
        assert leftover.reconciled is False

        # Simulate prior seal-all bug: leftover was forced into the session.
        leftover.reconciled = True
        leftover.reconciliation = rec
        leftover.reconciled_at = timezone.now()
        leftover.status = Transaction.Status.RECONCILED
        leftover.save(
            update_fields=["reconciled", "reconciliation", "reconciled_at", "status"]
        )
        ReconciliationEntry.objects.create(
            session=rec,
            transaction=leftover,
            reconciled_balance=bank,
        )
        from transactions.services.reconciliation import (
            unseal_surplus_reconciled_beyond_session_count,
        )

        assert unseal_surplus_reconciled_beyond_session_count(account) == 1
        leftover.refresh_from_db()
        assert leftover.reconciled is False
        assert leftover.reconciliation_id is None


def test_reconcile_setup_isolates_other_users_account(auth_client, account, household):
    other = User.objects.create_user(username="other_reconcile", password="pass1234")
    other_hh = Household.objects.create(name="Other HH")
    HouseholdMembership.objects.create(
        household=other_hh, user=other, role=HouseholdMembership.Role.OWNER
    )
    other_acct = Account.objects.create(
        household=other_hh,
        account_type=Account.AccountType.CHECKING,
        name="Other checking",
        currency="USD",
        starting_balance=Decimal("50.00"),
    )
    r = auth_client.get("/api/reconcile/setup/", {"account_id": other_acct.pk})
    assert r.status_code == 404
    r = auth_client.post(
        "/api/reconcile/complete/",
        {
            "account_id": other_acct.pk,
            "bank_current_balance": "50.00",
            "checked_transaction_ids": [],
            "period_start_date": timezone.localdate().isoformat(),
            "period_end_date": timezone.localdate().isoformat(),
        },
        format="json",
    )
    assert r.status_code == 404
    r = auth_client.get("/api/reconcile/sessions/", {"account_id": other_acct.pk})
    assert r.status_code == 404
    assert account.household_id == household.pk


def test_reconcile_setup_filters_by_account_and_date_and_unreconciled(auth_client, account, household, user):
    other_acct = Account.objects.create(
        household=household,
        account_type=Account.AccountType.SAVINGS,
        name="Savings",
        currency="USD",
        starting_balance=Decimal("200.00"),
    )
    in_range = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 6, 10),
        payee="In range",
        amount=Decimal("-10.00"),
    )
    post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 7, 10),
        payee="After range",
        amount=Decimal("-3.00"),
    )
    post_transaction(
        user=user,
        account_id=other_acct.pk,
        date=date(2026, 6, 10),
        payee="Other account",
        amount=Decimal("-8.00"),
    )
    already = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 6, 5),
        payee="Already done",
        amount=Decimal("-2.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("998.00"),
        checked_transaction_ids=[already.pk],
        period_start=date(2026, 6, 5),
        period_end=date(2026, 6, 5),
    )
    r = auth_client.get(
        "/api/reconcile/setup/",
        {
            "account_id": account.pk,
            "start": "2026-06-06",
            "end": "2026-06-30",
        },
    )
    assert r.status_code == 200, r.data
    ids = [row["id"] for row in r.json()["unreconciled_transactions"]]
    assert ids == [in_range.pk]


def test_reconcile_setup_uses_imported_description_when_memo_empty(auth_client, account, user):
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="AfterPay",
        amount=Decimal("-12.00"),
    )
    Transaction.objects.filter(pk=txn.pk).update(
        imported_description="AFTERPAY 185-52896014 CA 07/28"
    )
    r = auth_client.get(
        "/api/reconcile/setup/",
        {
            "account_id": account.pk,
            "start": timezone.localdate().isoformat(),
            "end": timezone.localdate().isoformat(),
        },
    )
    assert r.status_code == 200
    row = r.json()["unreconciled_transactions"][0]
    assert row["payee"] == "AfterPay"
    assert row["memo"] == "AFTERPAY 185-52896014 CA 07/28"


def test_reconcile_row_payload_includes_import_fields_for_status_icons(account, user):
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="QuikTrip",
        amount=Decimal("-6.74"),
    )
    Transaction.objects.filter(pk=txn.pk).update(
        source=Transaction.Source.ACTUAL,
        plaid_transaction_id="pl-quiktrip-1",
        import_match_status=Transaction.ImportMatchStatus.NONE,
    )
    txn.refresh_from_db()
    from transactions.reconcile_views import _serialize_reconcile_txn

    row = _serialize_reconcile_txn(txn, "1000.00")
    assert row["source"] == Transaction.Source.ACTUAL
    assert row["plaid_transaction_id"] == "pl-quiktrip-1"
    assert row["import_match_status"] == Transaction.ImportMatchStatus.NONE
    assert row["rule_id"] is None


def test_complete_uses_decimal_cents_not_float(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="A",
        amount=Decimal("0.10"),
    )
    t2 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="B",
        amount=Decimal("0.20"),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1000.30"),
        checked_transaction_ids=[t1.pk, t2.pk],
        period_start=timezone.localdate(),
        period_end=timezone.localdate(),
    )
    assert rec.final_reconciled_balance == Decimal("1000.30")
    assert rec.difference == Decimal("0")


def test_complete_rolls_back_when_integrity_sync_fails(account, user, monkeypatch):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="Atomic",
        amount=Decimal("5.00"),
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("sync failed")

    monkeypatch.setattr(
        "transactions.services.reconciliation.sync_reconciled_ledger_integrity",
        boom,
    )
    with pytest.raises(RuntimeError, match="sync failed"):
        complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=Decimal("1005.00"),
            checked_transaction_ids=[t1.pk],
            period_start=timezone.localdate(),
            period_end=timezone.localdate(),
        )
    assert Reconciliation.objects.count() == 0
    t1.refresh_from_db()
    assert t1.reconciled is False
    assert t1.reconciliation_id is None


def test_reconciled_transaction_cannot_be_edited(account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="Locked",
        amount=Decimal("-1.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("999.00"),
        checked_transaction_ids=[t1.pk],
        period_start=timezone.localdate(),
        period_end=timezone.localdate(),
    )
    from rest_framework.exceptions import ValidationError
    from transactions.services.immutability import reject_if_reconciled

    t1.refresh_from_db()
    with pytest.raises(ValidationError, match="cannot be edited"):
        reject_if_reconciled(t1, action="edited")


def test_session_history_stores_calculated_ending_balance(auth_client, account, user):
    t1 = post_transaction(
        user=user,
        account_id=account.pk,
        date=timezone.localdate(),
        payee="History",
        amount=Decimal("25.00"),
    )
    rec = complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("1025.00"),
        checked_transaction_ids=[t1.pk],
        period_start=timezone.localdate(),
        period_end=timezone.localdate(),
    )
    r = auth_client.get(f"/api/reconcile/sessions/{rec.pk}/")
    assert r.status_code == 200
    body = r.json()
    assert body["opening_balance"] == "1000.00"
    assert body["calculated_ending_balance"] == "1025.00"
    assert body["bank_balance"] == "1025.00"
    assert body["difference"] == "0.00"
    assert body["transactions"][0]["id"] == t1.pk



class TestReconcilePreviewAndRunningBalanceRegression:
    def test_preview_matches_complete_formula_without_writes(self, account, user, auth_client):
        from transactions.services.reconciliation import preview_reconciliation

        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 8, 1),
            payee="A",
            amount=Decimal("-250.00"),
        )
        t2 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 8, 2),
            payee="B",
            amount=Decimal("-250.00"),
        )
        preview = preview_reconciliation(
            account=account,
            bank_current_balance=Decimal("500.00"),
            checked_transaction_ids=[t1.pk, t2.pk],
            period_start=date(2026, 8, 1),
            period_end=date(2026, 8, 20),
        )
        assert preview["period_opening_balance"] == Decimal("1000.00")
        assert preview["cleared_balance"] == Decimal("500.00")
        assert preview["difference"] == Decimal("0.00")
        assert preview["can_complete"] is True
        assert Transaction.objects.filter(reconciled=True).count() == 0
        assert Reconciliation.objects.count() == 0

        r = auth_client.post(
            "/api/reconcile/preview/",
            {
                "account_id": account.pk,
                "bank_current_balance": "500.00",
                "checked_transaction_ids": [t1.pk, t2.pk],
                "period_start_date": "2026-08-01",
                "period_end_date": "2026-08-20",
            },
            format="json",
        )
        assert r.status_code == 200
        body = r.json()
        assert body["cleared_balance"] == "500.00"
        assert body["difference"] == "0.00"
        assert body["can_complete"] is True

    def test_preview_nonzero_difference_blocks_can_complete(self, account, user, auth_client):
        t1 = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 8, 1),
            payee="A",
            amount=Decimal("-100.00"),
        )
        r = auth_client.post(
            "/api/reconcile/preview/",
            {
                "account_id": account.pk,
                "bank_current_balance": "500.00",
                "checked_transaction_ids": [t1.pk],
                "period_start_date": "2026-08-01",
                "period_end_date": "2026-08-20",
            },
            format="json",
        )
        assert r.status_code == 200
        body = r.json()
        assert body["cleared_balance"] == "900.00"
        assert body["difference"] == "-400.00"
        assert body["can_complete"] is False

    def test_finalize_does_not_overwrite_historical_running_balances(self, account, user):
        """
        Mandatory regression: statement ending balance is session metadata.

        Distinct per-row running balances must remain distinct after finalize —
        they must NOT all collapse to the statement ending balance.
        """
        # Opening 1250 → after A/B/C (-250 each): running 1000, 750, 500. Statement ending = 500.
        account.starting_balance = Decimal("1250.00")
        account.save(update_fields=["starting_balance"])

        t_a = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 7, 1),
            payee="Tx A",
            amount=Decimal("-250.00"),
        )
        t_b = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 7, 2),
            payee="Tx B",
            amount=Decimal("-250.00"),
        )
        t_c = post_transaction(
            user=user,
            account_id=account.pk,
            date=date(2026, 7, 3),
            payee="Tx C",
            amount=Decimal("-250.00"),
        )

        amounts_before = {
            t_a.pk: Decimal(str(t_a.amount)),
            t_b.pk: Decimal(str(t_b.amount)),
            t_c.pk: Decimal(str(t_c.amount)),
        }

        from transactions.services.reconciliation import transaction_running_balances

        setup = get_setup_data(account, start=date(2026, 7, 1), end=date(2026, 7, 31))
        pre_running = transaction_running_balances(account, setup["unreconciled_transactions"])
        assert pre_running[t_a.pk] == Decimal("1000.00")
        assert pre_running[t_b.pk] == Decimal("750.00")
        assert pre_running[t_c.pk] == Decimal("500.00")

        statement_ending = Decimal("500.00")
        rec = complete_reconciliation(
            account=account,
            user=user,
            bank_current_balance=statement_ending,
            checked_transaction_ids=[t_a.pk, t_b.pk, t_c.pk],
            period_start=date(2026, 7, 1),
            period_end=date(2026, 7, 31),
        )

        assert rec.bank_current_balance == statement_ending
        assert rec.final_reconciled_balance == statement_ending

        entries = {
            e.transaction_id: Decimal(str(e.reconciled_balance))
            for e in ReconciliationEntry.objects.filter(session=rec)
        }
        assert entries[t_a.pk] == Decimal("1000.00")
        assert entries[t_b.pk] == Decimal("750.00")
        assert entries[t_c.pk] == Decimal("500.00")
        # Critical: must NOT all become the statement ending balance.
        assert len(set(entries.values())) == 3
        assert not all(v == statement_ending for v in entries.values())

        for txn in (t_a, t_b, t_c):
            txn.refresh_from_db()
            assert Decimal(str(txn.amount)) == amounts_before[txn.pk]
            assert txn.reconciled is True
