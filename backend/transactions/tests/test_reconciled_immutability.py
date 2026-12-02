from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models import Account
from transactions.models import Transaction
from transactions.services.posting import post_transaction
from transactions.services.reconciliation import complete_reconciliation


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def account(db, household):
    return Account.objects.create(
        household=household,
        account_type=Account.AccountType.CHECKING,
        name="Checking",
        currency="USD",
        starting_balance=Decimal("1000.00"),
    )


@pytest.mark.django_db
def test_reconciled_transaction_cannot_be_patched(api_client, user, account):
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 6, 10),
        payee="Coffee",
        amount=Decimal("-4.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("996.00"),
        checked_transaction_ids=[txn.pk],
        period_start=date(2026, 6, 10),
        period_end=date(2026, 6, 10),
        as_of=date(2026, 6, 10),
    )
    txn.refresh_from_db()
    assert txn.reconciled is True

    api_client.force_authenticate(user=user)
    resp = api_client.patch(
        f"/api/transactions/{txn.pk}/",
        {"payee": "Changed payee"},
        format="json",
    )
    assert resp.status_code == 400
    assert "Reconciled" in str(resp.data)


@pytest.mark.django_db
def test_reconciled_transaction_cannot_be_deleted(api_client, user, account):
    txn = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 6, 11),
        payee="Groceries",
        amount=Decimal("-20.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("980.00"),
        checked_transaction_ids=[txn.pk],
        period_start=date(2026, 6, 11),
        period_end=date(2026, 6, 11),
        as_of=date(2026, 6, 11),
    )
    api_client.force_authenticate(user=user)
    resp = api_client.delete(f"/api/transactions/{txn.pk}/")
    assert resp.status_code == 400
    assert Transaction.objects.filter(pk=txn.pk).exists()


@pytest.mark.django_db
def test_imported_transaction_cannot_be_deleted(api_client, user, account):
    txn = Transaction.objects.create(
        account=account,
        date=date(2026, 8, 18),
        payee="Walmart",
        amount=Decimal("-150.62"),
        status=Transaction.Status.CLEARED,
        cleared=True,
        source=Transaction.Source.PLAID,
        plaid_transaction_id="txn_imported_1",
    )
    api_client.force_authenticate(user=user)
    resp = api_client.delete(f"/api/transactions/{txn.pk}/")
    assert resp.status_code == 400
    assert "Imported" in str(resp.data)
    assert Transaction.objects.filter(pk=txn.pk).exists()


@pytest.mark.django_db
def test_imported_pending_hold_can_be_deleted(api_client, user, account):
    txn = Transaction.objects.create(
        account=account,
        date=date(2026, 10, 31),
        payee="Paypal Pay in 4",
        memo="POS DEBIT PYPL PAYIN4",
        amount=Decimal("-79.29"),
        status=Transaction.Status.PLANNED,
        cleared=False,
        is_pending=True,
        source=Transaction.Source.PLAID,
        plaid_transaction_id="txn_hold_1",
    )
    api_client.force_authenticate(user=user)
    resp = api_client.delete(f"/api/transactions/{txn.pk}/")
    assert resp.status_code == 204
    assert not Transaction.objects.filter(pk=txn.pk).exists()


@pytest.mark.django_db
def test_hidden_duplicate_import_can_be_deleted_after_reconcile(api_client, user, account):
    """Complete marks leftover Plaid rows DUPLICATE (hidden from the ledger list)."""
    leftover = Transaction.objects.create(
        account=account,
        date=date(2026, 10, 31),
        payee="Paypal Pay in 4",
        amount=Decimal("-79.29"),
        status=Transaction.Status.CLEARED,
        cleared=True,
        source=Transaction.Source.PLAID,
        plaid_transaction_id="txn_hold_dup",
        import_match_status=Transaction.ImportMatchStatus.UNMATCHED,
    )
    kept = post_transaction(
        user=user,
        account_id=account.pk,
        date=date(2026, 10, 14),
        payee="Rent",
        amount=Decimal("-100.00"),
    )
    complete_reconciliation(
        account=account,
        user=user,
        bank_current_balance=Decimal("900.00"),
        checked_transaction_ids=[kept.pk],
        period_start=date(2026, 10, 14),
        period_end=date(2026, 11, 6),
        as_of=date(2026, 11, 6),
    )
    leftover.refresh_from_db()
    assert leftover.import_match_status == Transaction.ImportMatchStatus.DUPLICATE

    api_client.force_authenticate(user=user)
    listed = api_client.get("/api/transactions/")
    assert listed.status_code == 200
    payload = listed.data
    rows = payload["results"] if isinstance(payload, dict) and "results" in payload else payload
    ids = [row["id"] for row in rows]
    assert leftover.pk not in ids

    resp = api_client.delete(f"/api/transactions/{leftover.pk}/")
    assert resp.status_code == 204, resp.data
    assert not Transaction.objects.filter(pk=leftover.pk).exists()
