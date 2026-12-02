from typing import Optional

from datetime import date
from decimal import Decimal

from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.viewsets import ModelViewSet
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.request import Request
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import OrderingFilter

from core.utils import get_households_for_user
from core.permissions import IsHouseholdMember
from .models import Transaction, TransactionMatch, Transfer
from .serializers import TransactionSerializer, TransferCreateSerializer, TransferSerializer
from .rule_transfer_pairs import find_rule_transfer_counterpart_txn
from .services import (
    AmbiguousImportResolution,
    ImportResolutionError,
    cleanup_orphaned_rule_materializations_for_user,
    confirm_expected_transaction,
    create_transfer,
    delete_transaction_respecting_partner_ledger,
    find_import_candidates_for_planned,
    match_expected_to_import,
    move_scheduled_date,
    post_transaction,
    resolve_expected_as_imported,
    skip_scheduled_transaction,
)
from .services.immutability import is_financial_update, reject_if_bank_imported, reject_if_reconciled
from .services.matching import (
    explain_import_candidate_exclusions,
    find_candidate_matches,
    ignore_imported_transaction,
    manual_match_transactions,
    mark_import_duplicate,
    unmatch_transaction,
)
from .services.import_matching import (
    keep_both_manual_and_import,
    merge_manual_transaction_with_import,
    reject_manual_import_suggestion,
)
from .pagination import TransactionPagination


def _dedupe_rule_rows_on_date(
    *,
    rule_id: int,
    occurrence_date,
    keep_ids: set[int],
    account_ids: list[int],
) -> None:
    """No-op.

    Date edits must not delete other rule rows. Duplicate cleanup is only allowed
    when a Plaid import matches a rule or manual row within ±5 days.
    """
    return


def _record_rule_occurrence_date_move(
    instance: Transaction,
    *,
    old_date,
    new_date,
    other: Optional[Transaction],
) -> None:
    """Skip the old schedule date after a one-off date change. Do not delete other rows."""
    if instance.rule_id is None or old_date == new_date or new_date is None:
        return
    from timeline.models import RecurringRule, RecurringRuleSkip

    RecurringRuleSkip.objects.get_or_create(rule_id=instance.rule_id, date=old_date)
    # A moved occurrence is intentional — do not treat the new date as user-deleted.
    RecurringRuleSkip.objects.filter(rule_id=instance.rule_id, date=new_date).delete()

    rule = RecurringRule.objects.filter(pk=instance.rule_id).first()
    if rule is None:
        return

    keep_ids = _rule_occurrence_keep_ids(instance, other=other, old_date=old_date)

    if rule.transfer_to_account_id:
        account_ids = [rule.account_id, rule.transfer_to_account_id]
    else:
        account_ids = [instance.account_id]

    _dedupe_rule_rows_on_date(
        rule_id=rule.id,
        occurrence_date=old_date,
        keep_ids=keep_ids,
        account_ids=account_ids,
    )
    # Never delete an unpaired transfer leg on the new date — only dedupe when both legs are known.
    if not rule.transfer_to_account_id or len(keep_ids) >= 2:
        _dedupe_rule_rows_on_date(
            rule_id=rule.id,
            occurrence_date=new_date,
            keep_ids=keep_ids,
            account_ids=account_ids,
        )


def _rule_occurrence_keep_ids(
    instance: Transaction,
    *,
    other: Optional[Transaction],
    old_date,
) -> set[int]:
    """Transaction ids that must survive dedupe after a one-off rule date edit."""
    keep_ids = {instance.pk}
    if other is not None:
        keep_ids.add(other.pk)
    elif instance.rule_id is not None:
        for lookup_date in (old_date, instance.date):
            if lookup_date is None:
                continue
            cp = find_rule_transfer_counterpart_txn(
                rule_id=instance.rule_id,
                exclude_txn_pk=instance.pk,
                old_date=lookup_date,
                old_amount=instance.amount,
                old_account_id=instance.account_id,
                transfer_group_id=instance.transfer_group_id,
            )
            if cp is not None:
                keep_ids.add(cp.pk)
                break
    for mm in TransactionMatch.objects.filter(
        Q(imported_transaction_id=instance.pk) | Q(planned_transaction_id=instance.pk)
    ):
        keep_ids.add(mm.imported_transaction_id)
        keep_ids.add(mm.planned_transaction_id)
    return keep_ids


def _resolve_transfer_pair(
    instance: Transaction,
) -> tuple[Optional[Transfer], Optional[Transaction]]:
    try:
        t = instance.transfer_out
        return t, t.to_transaction
    except Transfer.DoesNotExist:
        pass
    try:
        t = instance.transfer_in
        return t, t.from_transaction
    except Transfer.DoesNotExist:
        pass
    return None, None


def _find_likely_transfer_counterpart(instance: Transaction, *, on_date) -> Optional[Transaction]:
    """When the Transfer row is missing, find the other leg by date, amount, and payee."""
    from datetime import timedelta

    from .rule_transfer_pairs import RULE_TRANSFER_DATE_SLACK_DAYS

    if instance.transfer_group_id:
        other = (
            Transaction.objects.filter(transfer_group_id=instance.transfer_group_id)
            .exclude(pk=instance.pk)
            .first()
        )
        if other is not None:
            return other
    if instance.amount in (None, 0):
        return None
    abs_amt = abs(instance.amount)
    opp_amt = abs_amt if instance.amount < 0 else -abs_amt
    payee_root = (instance.payee or "").split("(")[0].strip()[:40]
    base = Transaction.objects.filter(
        amount=opp_amt,
        account__household_id=instance.account.household_id,
    ).exclude(account_id=instance.account_id).exclude(pk=instance.pk)
    if instance.rule_id:
        base = base.filter(rule_id=instance.rule_id)
    else:
        base = base.filter(
            source__in=[
                Transaction.Source.ACTUAL,
                Transaction.Source.RULE,
                Transaction.Source.ONE_TIME,
            ]
        )
    exact = base.filter(date=on_date)
    if payee_root:
        hit = exact.filter(Q(payee__icontains=payee_root) | Q(payee__startswith=payee_root)).order_by("id").first()
        if hit is not None:
            return hit
    hit = exact.order_by("id").first()
    if hit is not None:
        return hit
    # Date moved on one leg only — still pair within a small window.
    lo = on_date - timedelta(days=RULE_TRANSFER_DATE_SLACK_DAYS)
    hi = on_date + timedelta(days=RULE_TRANSFER_DATE_SLACK_DAYS)
    near = list(base.filter(date__gte=lo, date__lte=hi))
    if not near:
        return None
    if payee_root:
        payee_near = [
            c
            for c in near
            if payee_root.lower() in (c.payee or "").lower()
            or (c.payee or "").lower().startswith(payee_root.lower())
        ]
        if payee_near:
            near = payee_near
    return min(near, key=lambda t: (abs((t.date - on_date).days), t.pk))


def _link_rule_transfer_pair_if_needed(instance: Transaction, other: Transaction) -> None:
    """Persist TransferGroup so paired rule legs stay together on later edits."""
    if instance.rule_id is None or other.rule_id is None or instance.rule_id != other.rule_id:
        return
    from timeline.models import RecurringRule
    from timeline.services.ledger import _link_rule_transfer_pair_transactions

    rule = RecurringRule.objects.filter(pk=instance.rule_id).first()
    if rule is None or rule.transfer_to_account_id is None:
        return
    if instance.account_id == rule.account_id and other.account_id == rule.transfer_to_account_id:
        txn_from, txn_to = instance, other
    elif other.account_id == rule.account_id and instance.account_id == rule.transfer_to_account_id:
        txn_from, txn_to = other, instance
    else:
        # Legs may have been retargeted; still link by sign.
        if (instance.amount or 0) < 0:
            txn_from, txn_to = instance, other
        else:
            txn_from, txn_to = other, instance
    in_amount = abs(txn_to.amount or instance.amount or other.amount or Decimal("0"))
    if in_amount <= 0:
        return
    _link_rule_transfer_pair_transactions(
        rule=rule,
        d=instance.date,
        txn_from=txn_from,
        txn_to=txn_to,
        from_acc_id=txn_from.account_id,
        to_acc_id=txn_to.account_id,
        in_amount=in_amount,
    )


def _ensure_rule_transfer_counterpart_after_update(
    instance: Transaction,
    *,
    old_date,
    old_amount,
    old_account_id: int,
) -> Optional[Transaction]:
    """
    Return the other leg of a recurring transfer after PATCH, creating it when it was never
    materialized or when the date move made the 7-day slack lookup miss a distant/composite leg.
    """
    from timeline.models import RecurringRule
    from timeline.services.ledger import _materialize_rule_occurrence

    if instance.rule_id is None:
        return None

    other = find_rule_transfer_counterpart_txn(
        rule_id=instance.rule_id,
        exclude_txn_pk=instance.pk,
        old_date=old_date,
        old_amount=old_amount,
        old_account_id=old_account_id,
    )
    if other is not None:
        return other

    rule = RecurringRule.objects.filter(pk=instance.rule_id).first()
    if rule is None or rule.transfer_to_account_id is None:
        return None

    if instance.account_id == rule.account_id:
        counterparty_id = rule.transfer_to_account_id
        counterparty_category_id = None
        opposite_amount = -instance.amount
    elif instance.account_id == rule.transfer_to_account_id:
        counterparty_id = rule.account_id
        counterparty_category_id = rule.category_id
        opposite_amount = -instance.amount
    else:
        return None

    exact = (
        Transaction.objects.filter(
            rule_id=rule.id,
            account_id=counterparty_id,
            date=instance.date,
            amount=opposite_amount,
        )
        .exclude(pk=instance.pk)
        .first()
    )
    if exact is not None:
        return exact

    return _materialize_rule_occurrence(
        rule,
        instance.date,
        counterparty_id,
        opposite_amount,
        rule.name,
        counterparty_category_id,
    )


class TransactionViewSet(ModelViewSet):
    serializer_class = TransactionSerializer
    permission_classes = [IsHouseholdMember]
    pagination_class = TransactionPagination
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_fields = ["account", "category", "rule_id"]
    ordering_fields = ["date", "id", "amount"]
    ordering = ["-date", "-id"]

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        include = (request.query_params.get("include_running_balance") or "").lower() in (
            "true",
            "1",
            "yes",
        )
        if not include:
            return response
        account_raw = request.query_params.get("account")
        try:
            account_id = int(account_raw) if account_raw not in (None, "") else None
        except (TypeError, ValueError):
            account_id = None
        if account_id is None:
            return response

        from datetime import date as date_cls

        from accounts.models import Account

        from .services.ledger_running_balances import running_balances_for_account_transactions

        households = get_households_for_user(request.user)
        account = Account.objects.filter(household__in=households, pk=account_id).first()
        if account is None:
            return response

        results = response.data.get("results") if isinstance(response.data, dict) else None
        if not isinstance(results, list) or not results:
            return response

        txn_ids = [row.get("id") for row in results if isinstance(row, dict) and row.get("id") is not None]
        date_before = request.query_params.get("date_before")
        as_of = date_cls.today()
        if date_before:
            try:
                as_of = date_cls.fromisoformat(str(date_before))
            except ValueError:
                pass
        balances = running_balances_for_account_transactions(account, txn_ids, as_of=as_of)
        for row in results:
            if not isinstance(row, dict):
                continue
            rid = row.get("id")
            if rid in balances:
                row["running_balance"] = balances[rid]
        return response

    def get_queryset(self):
        from .services.matching import ledger_visible_transactions

        households = get_households_for_user(self.request.user)
        qs = ledger_visible_transactions(
            Transaction.objects.filter(account__household__in=households)
        ).select_related(
            "account",
            "category",
            "account__household",
            "transfer_out",
            "transfer_out__to_transaction",
            "transfer_out__to_transaction__account",
            "transfer_in",
            "transfer_in__from_transaction",
            "transfer_in__from_transaction__account",
            "rule",
            "rule__account",
            "rule__transfer_to_account",
            "transfer_group",
            "transfer_group__from_account",
            "transfer_group__to_account",
        ).prefetch_related(
            Prefetch(
                "transfer_group__transactions",
                queryset=Transaction.objects.select_related("account"),
            ),
        )
        date_after = self.request.query_params.get("date_after")
        date_before = self.request.query_params.get("date_before")
        show_reconciled = (self.request.query_params.get("show_reconciled") or "").lower()
        include_reconciled_after = self.request.query_params.get("include_reconciled_after")
        reconciled = self.request.query_params.get("reconciled")
        search = (self.request.query_params.get("search") or "").strip()

        if search:
            qs = qs.filter(Q(payee__icontains=search) | Q(memo__icontains=search))

        if show_reconciled in ("true", "1", "yes"):
            rec_after = include_reconciled_after or date_after
            if rec_after:
                qs = qs.filter(Q(reconciled=False) | Q(reconciled=True, date__gte=rec_after))
            else:
                qs = qs.filter(Q(reconciled=False) | Q(reconciled=True))
            if date_before:
                qs = qs.filter(date__lte=date_before)
        else:
            if date_after:
                qs = qs.filter(date__gte=date_after)
            if date_before:
                qs = qs.filter(date__lte=date_before)
            if reconciled is not None and reconciled != "":
                if reconciled.lower() in ("true", "1", "yes"):
                    qs = qs.filter(reconciled=True)
                elif reconciled.lower() in ("false", "0", "no"):
                    qs = qs.filter(reconciled=False)
        return qs

    def _get_lifecycle_transaction(self, pk: int) -> Transaction:
        """Lifecycle actions must resolve planned rows hidden from ledger_visible_transactions."""
        from django.shortcuts import get_object_or_404

        households = get_households_for_user(self.request.user)
        return get_object_or_404(
            Transaction.objects.filter(account__household__in=households).select_related(
                "account", "account__household"
            ),
            pk=pk,
        )

    def create(self, request: Request, *args, **kwargs):
        data = request.data
        account_id = data.get("account_id") or data.get("account")
        if not account_id:
            return Response(
                {"account_id": ["This field is required."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            txn = post_transaction(
                user=request.user,
                account_id=account_id,
                date=data["date"],
                payee=data.get("payee", ""),
                amount=data["amount"],
                category_id=data.get("category_id") or data.get("category"),
                memo=data.get("memo", ""),
                cleared=data.get("cleared", False),
                tags=data.get("tags") or [],
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        from common.services.cache import invalidate_financial_cache_for_household

        invalidate_financial_cache_for_household(txn.account.household_id, bump_revision=False)
        serializer = self.get_serializer(txn)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        old_date = instance.date
        old_amount = instance.amount
        old_account_id = instance.account_id
        old_rule_id = getattr(instance, "rule_id", None)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # Serializer may create a Transfer + card leg (link_in_leg). get_queryset uses
        # select_related(transfer_out); without a refresh this row still looks unlinked in memory,
        # so pairing/sync sees the wrong counterpart — especially for rule
        # materializations that had no bridge before PATCH.
        instance = Transaction.objects.select_related("account", "category").get(pk=instance.pk)
        new_date = serializer.validated_data.get("date")
        # If user explicitly cleared rule_id (PATCH null), skip this date on the rule and detach the paired leg.
        # Do not treat "rule_id omitted" on partial update as detach — validated_data.get("rule_id") would be None.
        if (
            old_rule_id is not None
            and "rule_id" in serializer.validated_data
            and serializer.validated_data.get("rule_id") is None
        ):
            from timeline.models import RecurringRuleSkip
            RecurringRuleSkip.objects.get_or_create(rule_id=old_rule_id, date=old_date)
            paired = find_rule_transfer_counterpart_txn(
                rule_id=old_rule_id,
                exclude_txn_pk=instance.pk,
                old_date=old_date,
                old_amount=old_amount,
                old_account_id=old_account_id,
                transfer_group_id=instance.transfer_group_id,
            )
            if paired is not None:
                Transaction.objects.filter(pk=paired.pk).update(rule_id=None)
        # Optionally change the transfer's "to" account (credit account) when editing the from leg.
        # Handled below for both Transfer-linked and rule-created pairs.
        transfer_to_account_id = serializer.validated_data.get("transfer_to_account_id")
        transfer, other = _resolve_transfer_pair(instance)
        if other is None and instance.transfer_group_id:
            other = (
                Transaction.objects.filter(transfer_group_id=instance.transfer_group_id)
                .exclude(pk=instance.pk)
                .first()
            )
        # Never fuzzy-match another same-amount payment. Only the linked Transfer /
        # TransferGroup sibling, or the same recurring rule's other leg.
        if other is None and instance.rule_id is not None:
            other = _find_likely_transfer_counterpart(instance, on_date=old_date)
            if other is None and instance.date != old_date:
                other = _find_likely_transfer_counterpart(instance, on_date=instance.date)

        if other is None and instance.rule_id is not None:
            other = _ensure_rule_transfer_counterpart_after_update(
                instance,
                old_date=old_date,
                old_amount=old_amount,
                old_account_id=old_account_id,
            )

        if other is not None and transfer is None and instance.rule_id is not None:
            _link_rule_transfer_pair_if_needed(instance, other)
            instance = Transaction.objects.select_related("account", "category").get(pk=instance.pk)
            other.refresh_from_db()

        if (
            "date" in serializer.validated_data
            and old_date != serializer.validated_data["date"]
        ):
            from timeline.models import RecurringRuleSkip
            from transactions.services.posting import sync_transfer_pair_date

            skip_from = other
            if skip_from is not None and skip_from.rule_id is not None:
                RecurringRuleSkip.objects.get_or_create(rule_id=skip_from.rule_id, date=skip_from.date)
            synced = sync_transfer_pair_date(
                instance,
                serializer.validated_data["date"],
                lookup_date=old_date,
            )
            if synced is not None:
                other = synced

        if other is not None:
            if transfer_to_account_id is not None and transfer is None:
                from timeline.models import RecurringRule
                rule = RecurringRule.objects.filter(pk=instance.rule_id).first()
                if rule and instance.account_id == rule.account_id:
                    new_to = transfer_to_account_id
                    if new_to.pk != instance.account_id and getattr(new_to, "household_id", None) == instance.account.household_id:
                        Transaction.objects.filter(pk=other.pk).update(account=new_to)
            # Destination retarget only when editing the paying (from) leg — never when the
            # card/receiving side sent transfer_to_account_id as "Paid from".
            if (
                transfer is not None
                and transfer_to_account_id is not None
                and transfer.from_transaction_id == instance.pk
            ):
                new_to = transfer_to_account_id
                if new_to.pk != instance.account_id and new_to.household_id == instance.account.household_id:
                    Transaction.objects.filter(pk=transfer.to_transaction_id).update(account=new_to)
            # Other-account retarget when editing the receiving (to) leg.
            if (
                transfer is not None
                and transfer_to_account_id is not None
                and transfer.to_transaction_id == instance.pk
            ):
                new_from = transfer_to_account_id
                if (
                    new_from.pk != instance.account_id
                    and new_from.household_id == instance.account.household_id
                ):
                    Transaction.objects.filter(pk=transfer.from_transaction_id).update(account=new_from)
            sync_fields = {}
            if "payee" in serializer.validated_data:
                sync_fields["payee"] = serializer.validated_data["payee"]
            if "memo" in serializer.validated_data:
                sync_fields["memo"] = serializer.validated_data["memo"]
            if "amount" in serializer.validated_data:
                sync_fields["amount"] = -serializer.validated_data["amount"]
            if sync_fields:
                Transaction.objects.filter(pk=other.pk).update(**sync_fields)
                if transfer is not None and "amount" in sync_fields:
                    Transfer.objects.filter(pk=transfer.pk).update(
                        amount=abs(serializer.validated_data["amount"])
                    )
            from transactions.services.posting import swap_transfer_pair_if_amount_sign_flipped

            if "amount" in serializer.validated_data:
                instance.refresh_from_db()
                swap_transfer_pair_if_amount_sign_flipped(instance, old_amount)
        if (
            instance.rule_id is not None
            and new_date is not None
            and old_date != new_date
            and "date" in serializer.validated_data
        ):
            _record_rule_occurrence_date_move(
                instance,
                old_date=old_date,
                new_date=new_date,
                other=other,
            )
        from common.services.cache import invalidate_financial_cache_for_household

        invalidate_financial_cache_for_household(
            instance.account.household_id,
            bump_revision=is_financial_update(serializer.validated_data),
        )
        data = dict(serializer.data)
        if other is not None:
            data["synced_to_account_id"] = other.account_id
        return Response(data)

    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request: Request, pk=None):
        """Mark a due scheduled transaction as manually posted (non-Plaid workflow)."""
        txn = self._get_lifecycle_transaction(pk)
        try:
            txn = confirm_expected_transaction(txn, user=request.user)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        ser = self.get_serializer(txn)
        return Response(ser.data)

    @action(detail=True, methods=["post"], url_path="skip")
    def skip_occurrence(self, request: Request, pk=None):
        """Skip a scheduled occurrence without deleting past actuals."""
        txn = self._get_lifecycle_transaction(pk)
        try:
            skip_scheduled_transaction(txn, user=request.user)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], url_path="move-date")
    def move_date(self, request: Request, pk=None):
        """Move a planned occurrence to a new date."""
        txn = self._get_lifecycle_transaction(pk)
        raw = request.data.get("date")
        if not raw:
            return Response({"detail": "date is required (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            txn = move_scheduled_date(txn, raw, user=request.user)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        ser = self.get_serializer(txn)
        return Response(ser.data)

    @action(detail=True, methods=["get"], url_path="import-candidates")
    def import_candidates(self, request: Request, pk=None):
        """Unmatched Plaid imports that could match this planned row."""
        planned = self._get_lifecycle_transaction(pk)
        ranked = find_import_candidates_for_planned(planned)
        payload = {
            "candidates": [
                {
                    "imported_transaction_id": imp.pk,
                    "score": sc,
                    "parts": parts,
                    "date": imp.date.isoformat(),
                    "payee": imp.payee,
                    "amount": str(imp.amount),
                    "reject": parts.get("reject"),
                }
                for imp, sc, parts in ranked[:20]
            ]
        }
        if not payload["candidates"]:
            payload["diagnostics"] = explain_import_candidate_exclusions(planned)[:20]
        return Response(payload)

    def _resolve_expected_import_response(self, request: Request, pk=None):
        planned = self._get_lifecycle_transaction(pk)
        try:
            result = resolve_expected_as_imported(planned, user=request.user)
        except AmbiguousImportResolution as e:
            return Response({"detail": str(e)}, status=status.HTTP_409_CONFLICT)
        except ImportResolutionError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="resolve-as-imported")
    def resolve_as_imported(self, request: Request, pk=None):
        """Replace this planned occurrence with the bank post, or drop it if the user confirmed."""
        return self._resolve_expected_import_response(request, pk)

    @action(detail=True, methods=["post"], url_path="match")
    def match_import(self, request: Request, pk=None):
        """Resolve a planned row against a bank import.

        When ``imported_transaction_id`` is omitted, automatically identify the
        imported record. An explicit id is still accepted for legacy mobile callers.
        """
        planned = self._get_lifecycle_transaction(pk)
        raw = request.data.get("imported_transaction_id") if request.data is not None else None
        if raw is None or raw == "":
            return self._resolve_expected_import_response(request, pk)
        try:
            m = match_expected_to_import(
                planned,
                imported_id=int(raw),
                user=request.user,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        payload = {
            "resolved": True,
            "imported_transaction_id": int(raw),
            "removed_planned_transaction_id": planned.pk,
            "preserved_counterpart_transaction_id": None,
            "match_id": m.pk if m is not None else None,
        }
        return Response(payload, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], url_path="import-unmatched")
    def import_unmatched(self, request: Request):
        """Plaid rows not yet matched to a forecast transaction."""
        households = get_households_for_user(request.user)
        qs = (
            Transaction.objects.filter(
                account__household__in=households,
                source=Transaction.Source.PLAID,
                import_match_status=Transaction.ImportMatchStatus.UNMATCHED,
            )
            .select_related("account")
            .order_by("-date", "-id")[:500]
        )
        ser = self.get_serializer(qs, many=True)
        return Response(ser.data)

    @action(detail=True, methods=["get"], url_path="match-suggestions")
    def match_suggestions(self, request: Request, pk=None):
        txn = self.get_object()
        ranked = find_candidate_matches(txn)
        return Response(
            {
                "candidates": [
                    {"planned_transaction_id": p.pk, "score": sc, "parts": parts}
                    for p, sc, parts in ranked[:20]
                ]
            }
        )

    @action(detail=True, methods=["post"], url_path="match-manual")
    def match_manual(self, request: Request, pk=None):
        """Match these — link this Plaid import to a planned/manual row (merges manuals in place)."""
        imp = self.get_object()
        raw = request.data.get("planned_transaction_id")
        if raw is None:
            return Response(
                {"detail": "planned_transaction_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        planned_id = int(raw)
        households = get_households_for_user(request.user)
        planned = Transaction.objects.filter(
            pk=planned_id, account__household__in=households
        ).first()
        if planned is None:
            return Response({"detail": "planned_transaction_id not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            # Manual ACTUAL/ONE_TIME: merge onto the manual row (same backend as auto-match).
            if (
                planned.source in (Transaction.Source.ACTUAL, Transaction.Source.ONE_TIME)
                and planned.rule_id is None
                and planned.transfer_group_id is None
            ):
                merged = merge_manual_transaction_with_import(
                    planned, imp, confidence="MANUAL"
                )
                return Response(
                    {
                        "merged_transaction_id": merged.pk,
                        "plaid_transaction_id": merged.plaid_transaction_id,
                    },
                    status=status.HTTP_200_OK,
                )
            m = manual_match_transactions(
                planned_id=planned_id,
                imported_id=imp.pk,
                user=request.user,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        if m is None:
            return Response({"detail": "Matched."}, status=status.HTTP_200_OK)
        return Response({"match_id": m.pk}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="keep-both")
    def keep_both(self, request: Request, pk=None):
        """Keep both — dismiss match suggestions; leave import and manual as separate rows."""
        imp = self.get_object()
        raw = request.data.get("planned_transaction_id")
        planned_id = int(raw) if raw is not None else None
        keep_both_manual_and_import(imported_id=imp.pk, planned_id=planned_id)
        return Response({"detail": "Kept both."})

    @action(detail=True, methods=["post"], url_path="not-a-match")
    def not_a_match(self, request: Request, pk=None):
        """Not a match — dismiss one suggested manual↔import pair."""
        imp = self.get_object()
        raw = request.data.get("planned_transaction_id")
        if raw is None:
            return Response(
                {"detail": "planned_transaction_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reject_manual_import_suggestion(imported_id=imp.pk, planned_id=int(raw))
        return Response({"detail": "Suggestion dismissed."})

    @action(detail=True, methods=["post"], url_path="unmatch")
    def unmatch(self, request: Request, pk=None):
        imp = self.get_object()
        reject_if_reconciled(imp, action="unmatched")
        m = TransactionMatch.objects.filter(imported_transaction=imp).first()
        if m is None:
            return Response(
                {"detail": "This transaction is not linked as a matched Plaid import."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reject_if_reconciled(m.planned_transaction, action="unmatched")
        unmatch_transaction(m)
        return Response({"detail": "Unmatched."})

    @action(detail=True, methods=["post"], url_path="ignore-import")
    def ignore_import(self, request: Request, pk=None):
        imp = self.get_object()
        reject_if_reconciled(imp, action="ignored")
        try:
            ignore_imported_transaction(imp)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Ignored."})

    @action(detail=True, methods=["post"], url_path="mark-duplicate")
    def mark_duplicate(self, request: Request, pk=None):
        imp = self.get_object()
        try:
            mark_import_duplicate(imp)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Marked duplicate."})

    @action(detail=False, methods=["post"], url_path="cleanup-orphaned-rule-rows")
    def cleanup_orphaned_rule_rows(self, request: Request):
        """
        Remove materialized future rows left by deleted recurring rules (source=RULE, rule_id=NULL).
        """
        deleted = cleanup_orphaned_rule_materializations_for_user(request.user)
        return Response({"deleted": deleted}, status=status.HTTP_200_OK)

    def destroy(self, request: Request, *args, **kwargs):
        # Remaining-panel leftovers and dropped holds are often hidden from
        # ledger_visible_transactions (DUPLICATE / IGNORED). Resolve by household
        # so DELETE does not 404 with "No Transaction matches the given query."
        instance = self._get_lifecycle_transaction(int(kwargs["pk"]))
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance: Transaction):
        reject_if_reconciled(instance, action="deleted")
        reject_if_bank_imported(instance, action="deleted")
        today = timezone.localdate()
        if instance.source == Transaction.Source.INTEREST:
            from timeline.models import InterestCycleSkip

            anchor = instance.interest_cycle_end_date or instance.date
            InterestCycleSkip.objects.get_or_create(
                account_id=instance.account_id,
                cycle_end_date=anchor,
            )
        # Record skip for any planned rule occurrence so materialization does not recreate it.
        rule_id = instance.rule_id
        occ_date = instance.date
        record_skip = (
            rule_id is not None
            and instance.status == Transaction.Status.PLANNED
        )
        if record_skip:
            from timeline.models import RecurringRuleSkip
            RecurringRuleSkip.objects.get_or_create(rule_id=rule_id, date=occ_date)
        # Transfer pairs: delete both legs unless counterparty account is manual-only
        # (preserve_partner_transfer_legs); see delete_transaction_respecting_partner_ledger.
        delete_transaction_respecting_partner_ledger(instance)
        if record_skip:
            from transactions.services.expected_lifecycle import purge_planned_rule_occurrence

            purge_planned_rule_occurrence(rule_id, occ_date)


class TransferCreateView(APIView):
    permission_classes = [IsHouseholdMember]

    def post(self, request: Request):
        serializer = TransferCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payee = request.data.get("payee")
        if payee is not None and isinstance(payee, str):
            payee = payee.strip()
        else:
            payee = None
        try:
            transfer = create_transfer(
                user=request.user,
                from_account_id=data["from_account"].pk,
                to_account_id=data["to_account"].pk,
                amount=data["amount"],
                transfer_date=data["date"],
                memo=data.get("memo", ""),
                from_category_id=data.get("from_category_id").pk if data.get("from_category_id") else None,
                payee=payee if payee else None,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        out = TransferSerializer(transfer)
        return Response(out.data, status=status.HTTP_201_CREATED)


class TransferBalancePreviewView(APIView):
    """Preview signed balances before/after a hypothetical transfer (no persistence)."""

    permission_classes = [IsHouseholdMember]

    def post(self, request: Request):
        from decimal import Decimal

        from transactions.services.transfer_balance_preview import preview_transfer_balances

        raw_amount = request.data.get("amount")
        raw_date = request.data.get("date")
        from_id = request.data.get("from_account_id")
        to_id = request.data.get("to_account_id")
        exclude = request.data.get("exclude_transaction_ids") or []

        if from_id is None or raw_date is None or raw_amount is None:
            return Response(
                {"detail": "from_account_id, date, and amount are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            amount = Decimal(str(raw_amount))
        except Exception:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            transfer_date = date.fromisoformat(str(raw_date)[:10])
        except ValueError:
            return Response({"detail": "Invalid date."}, status=status.HTTP_400_BAD_REQUEST)

        exclude_ids = [int(x) for x in exclude if x is not None]

        try:
            payload = preview_transfer_balances(
                request.user,
                from_account_id=int(from_id),
                to_account_id=int(to_id) if to_id is not None else None,
                amount=amount,
                transfer_date=transfer_date,
                exclude_transaction_ids=exclude_ids,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(payload)
