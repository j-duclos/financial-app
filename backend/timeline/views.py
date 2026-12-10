from datetime import date, timedelta
from decimal import Decimal
import logging

from django.db.models import Prefetch
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from core.utils import get_households_for_user
from core.permissions import IsHouseholdMember
from common.services.forecast_horizon import MAX_TIMELINE_FORECAST_LOOKAHEAD_DAYS, normalize_forecast_days
from transactions.models import Transaction, Transfer

from .models import (
    RecurringRule,
    RecurringRuleSchedule,
    Scenario,
    ScenarioRuleOverride,
    ScenarioOneTimeEvent,
    ScenarioAddedRecurring,
    ScenarioCategoryShock,
    StatementTransaction,
    ReconciliationMatch,
    UpcomingChargeNotification,
)
from .serializers import (
    RecurringRuleSerializer,
    ScenarioSerializer,
    ScenarioRuleOverrideSerializer,
    ScenarioOneTimeEventSerializer,
    ScenarioAddedRecurringSerializer,
    ScenarioCategoryShockSerializer,
    ScenarioGuidedStrategyWriteSerializer,
    StatementTransactionSerializer,
    ReconciliationMatchSerializer,
    UpcomingChargeNotificationSerializer,
)
from .services.scenario_comparison import (
    build_scenario_comparison_context,
    evaluate_affordability,
    serialize_scenario_comparison,
)
from .services.guided_strategy import GuidedStrategyConfigError
from .services.ledger import build_timeline
from .services.canonical_timeline_cache import get_or_build_canonical_forecast_timeline
from .services.ledger_section_balances import rows_need_ledger_balance_after
from core.timeline_cache import (
    get_cached_timeline_response,
    set_cached_timeline_response,
    timeline_response_cache_key,
)
from .services.resolve_risk import build_resolve_risk_plan
from .services.transfer_simulation import simulate_transfer_impact

logger = logging.getLogger(__name__)
from .services.rule_cleanup import (
    delete_future_materialized_transactions_for_rule,
    delete_materialized_transactions_for_rule_on_or_after,
    pause_recurring_rule,
    resume_recurring_rule,
)
from .services.rule_schedule import promote_due_schedules
from .services.materialization import (
    DEFAULT_MATERIALIZE_DAYS,
    ensure_planned_occurrence_transaction,
    materialize_recurring_transactions_for_user,
    refresh_rule_materialization,
)
from .reconcile_services import parse_csv_to_statement_rows, get_suggestions
from .pagination import RecurringRulePagination


class UpcomingChargeNotificationViewSet(ModelViewSet):
    """List and mark read upcoming charge notifications (due within the next 3 calendar days)."""

    serializer_class = UpcomingChargeNotificationSerializer
    permission_classes = [IsHouseholdMember]
    http_method_names = ["get", "head", "options", "patch"]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        today = timezone.localdate()
        window_end = today + timedelta(days=2)
        qs = (
            UpcomingChargeNotification.objects.filter(
                household__in=households,
                due_date__gte=today,
                due_date__lte=window_end,
            )
            .select_related("rule", "rule__account", "household")
            .order_by("due_date", "-created_at")
        )
        if self.request.query_params.get("unread_only", "").lower() in ("true", "1", "yes"):
            qs = qs.filter(read_at__isnull=True)
        return qs

    def partial_update(self, request, *args, **kwargs):
        """Support PATCH to mark as read (send read_at in body or use action)."""
        instance = self.get_object()
        if request.data.get("read") is not False:
            instance.read_at = instance.read_at or timezone.now()
            instance.save(update_fields=["read_at"])
        return Response(UpcomingChargeNotificationSerializer(instance, context={"request": request}).data)


class RecurringRuleViewSet(ModelViewSet):
    serializer_class = RecurringRuleSerializer
    permission_classes = [IsHouseholdMember]
    pagination_class = RecurringRulePagination

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return (
            RecurringRule.objects.filter(household__in=households)
            .select_related(
                "account",
                "category",
                "household",
                "transfer_to_account",
            )
            .prefetch_related(
                Prefetch(
                    "schedules",
                    queryset=RecurringRuleSchedule.objects.select_related(
                        "account",
                        "category",
                        "transfer_to_account",
                    ).order_by("effective_from", "id"),
                )
            )
        )

    def perform_create(self, serializer):
        from billing.entitlements import require_recurring_rule_slot

        if serializer.validated_data.get("active", True):
            require_recurring_rule_slot(self.request.user)
        rule = serializer.save()
        if not rule.active:
            pause_recurring_rule(rule)
        else:
            refresh_rule_materialization(self.request.user, rule)

    def update(self, request, *args, **kwargs):
        household_ids = list(get_households_for_user(request.user).values_list("id", flat=True))
        promote_due_schedules(household_ids=household_ids)
        instance = self.get_object()
        was_active = instance.active
        partial = kwargs.pop("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        will_be_active = serializer.validated_data.get("active", was_active)
        if not was_active and will_be_active:
            from billing.entitlements import require_recurring_rule_slot

            require_recurring_rule_slot(request.user)
        serializer.save()
        instance = serializer.instance
        cutoff = serializer.materialize_cutoff
        today = timezone.localdate()
        response = Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )
        # Move any "from" leg transactions that are on a different account onto the rule's
        # current account. If the same occurrence already exists on the target account
        # (e.g. materialized when viewing the timeline), remove the duplicate instead of moving.
        instance.refresh_from_db()
        if was_active and not instance.active:
            pause_recurring_rule(instance)
        elif not was_active and instance.active:
            resume_recurring_rule(instance)
        valid_account_ids = [instance.account_id]
        if instance.transfer_to_account_id:
            valid_account_ids.append(instance.transfer_to_account_id)
        # Only adjust future materialized rows; past ledger history stays as-is.
        future_rule_txns = Transaction.objects.filter(rule_id=instance.id, date__gte=today)
        to_move = list(
            future_rule_txns.exclude(account_id__in=valid_account_ids)
        )
        for txn in to_move:
            existing = Transaction.objects.filter(
                rule_id=instance.id,
                date=txn.date,
                account_id=instance.account_id,
            ).first()
            # Same sign => same "leg" (e.g. both expense); avoid keeping transfer to-leg as "existing"
            if existing is not None and (existing.amount * txn.amount) > 0:
                # Duplicate: delete the one we would have moved (and its transfer pair if any)
                try:
                    tr = txn.transfer_out
                except Transfer.DoesNotExist:
                    try:
                        tr = txn.transfer_in
                    except Transfer.DoesNotExist:
                        tr = None
                if tr:
                    other = (
                        tr.to_transaction
                        if tr.from_transaction_id == txn.pk
                        else tr.from_transaction
                    )
                    tr.delete()
                    other.delete()
                txn.delete()
            else:
                txn.account_id = instance.account_id
                txn.save(update_fields=["account_id"])

        # Deduplicate: if multiple transactions exist for the same rule/date/account (same sign),
        # keep one and delete the rest. Prefer keeping one that is part of a transfer (so we don't
        # remove the other leg); then keep oldest by id so we don't delete the original.
        same_account = list(
            future_rule_txns.filter(account_id=instance.account_id)
            .select_related("transfer_out", "transfer_in")
            .order_by("date", "id")
        )
        from collections import defaultdict
        by_key = defaultdict(list)  # (date, sign) -> [txn, ...]
        for txn in same_account:
            sign = 1 if (txn.amount and txn.amount >= 0) else -1
            by_key[(txn.date, sign)].append(txn)
        for (_date, _sign), txns in by_key.items():
            if len(txns) <= 1:
                continue
            # Prefer keeping the one that is part of a transfer; else keep oldest (smallest id)
            def _has_transfer(t):
                try:
                    t.transfer_out
                    return True
                except Transfer.DoesNotExist:
                    pass
                try:
                    t.transfer_in
                    return True
                except Transfer.DoesNotExist:
                    return False
            has_transfer = [t for t in txns if _has_transfer(t)]
            keep_candidates = has_transfer if has_transfer else txns
            keep = min(keep_candidates, key=lambda t: t.id)
            for txn in txns:
                if txn.id == keep.id:
                    continue
                try:
                    tr = txn.transfer_out
                except Transfer.DoesNotExist:
                    try:
                        tr = txn.transfer_in
                    except Transfer.DoesNotExist:
                        tr = None
                if tr:
                    other = (
                        tr.to_transaction
                        if tr.from_transaction_id == txn.pk
                        else tr.from_transaction
                    )
                    tr.delete()
                    other.delete()
                txn.delete()

        # Final cleanup: move "to" legs to the new transfer_to_account if the rule's destination card
        # changed; otherwise remove transactions on wrong accounts.
        wrong_account = future_rule_txns.exclude(account_id__in=valid_account_ids)
        if instance.transfer_to_account_id:
            # Move existing "to" legs (e.g. old card) to the new destination card instead of deleting
            wrong_account.update(account_id=instance.transfer_to_account_id)
        else:
            wrong_account.delete()

        # Remove materialized rows from cutoff so the next timeline build uses schedule segments.
        if cutoff <= today:
            delete_future_materialized_transactions_for_rule(instance.pk)
        else:
            delete_materialized_transactions_for_rule_on_or_after(instance.pk, cutoff)

        if instance.active:
            refresh_rule_materialization(request.user, instance)

        return response

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        rule = self.get_object()
        pause_recurring_rule(rule)
        rule.refresh_from_db()
        serializer = RecurringRuleSerializer(rule, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        rule = self.get_object()
        if not rule.active:
            from billing.entitlements import require_recurring_rule_slot

            require_recurring_rule_slot(request.user)
        resume_recurring_rule(rule)
        rule.refresh_from_db()
        refresh_rule_materialization(request.user, rule)
        serializer = RecurringRuleSerializer(rule, context={"request": request})
        return Response(serializer.data)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """
        Canonical Recurring page summary for the caller's households.

        Monthly obligations use backend estimated_monthly_amount (expense magnitude only).
        Status counts use backend payment_status_from_next_occurrence (no client due-soon math).
        """
        from bills.recurring_payment_status import (
            DUE_SOON_DAYS,
            get_next_rule_run_date,
            payment_status_from_next_occurrence,
            rule_is_running,
        )
        from timeline.services.rule_amounts import rule_estimated_monthly_amount_from_fields
        from timeline.services.rule_schedule import resolve_rule_params

        today = timezone.localdate()
        horizon = today + timedelta(days=30)
        qs = self.get_queryset()
        active_rule_count = 0
        monthly_obligations = Decimal("0")
        upcoming_count = 0
        missed_count = 0
        due_soon_count = 0

        for rule in qs:
            if not rule_is_running(rule, today):
                status = payment_status_from_next_occurrence(rule, None, today=today)
                if status == "missed":
                    missed_count += 1
                elif status == "due_soon":
                    due_soon_count += 1
                continue

            active_rule_count += 1
            params = resolve_rule_params(rule, today)
            monthly = rule_estimated_monthly_amount_from_fields(
                amount=params.amount,
                frequency=params.frequency,
                interval=params.interval,
                direction=params.direction,
            )
            if params.direction == RecurringRule.Direction.EXPENSE:
                monthly_obligations += abs(monthly)

            next_due = get_next_rule_run_date(rule, today)
            status = payment_status_from_next_occurrence(rule, next_due, today=today)
            if status == "missed":
                missed_count += 1
            elif status == "due_soon":
                due_soon_count += 1
            if next_due is not None and today <= next_due <= horizon:
                upcoming_count += 1

        return Response(
            {
                "active_rule_count": active_rule_count,
                "monthly_recurring_obligations": str(
                    monthly_obligations.quantize(Decimal("0.01"))
                ),
                "upcoming_count": upcoming_count,
                "missed_count": missed_count,
                "due_soon_count": due_soon_count,
                "due_soon_days": DUE_SOON_DAYS,
            }
        )

    @action(detail=True, methods=["get"])
    def occurrences(self, request, pk=None):
        """
        Bounded upcoming occurrence preview for one rule (Detail screens).

        Query params:
          limit — max occurrences (default 5, max 20)
        """
        from bills.recurring_payment_status import (
            DUE_SOON_DAYS,
            get_next_rule_run_date,
            payment_status_from_next_occurrence,
            rule_is_running,
        )
        from timeline.services.rule_schedule import generate_rule_occurrence_dates

        rule = self.get_object()
        try:
            limit = int(request.query_params.get("limit", 5))
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 20))

        today = timezone.localdate()
        serializer = RecurringRuleSerializer(rule, context={"request": request})
        rule_data = serializer.data

        upcoming: list[dict] = []
        if rule_is_running(rule, today):
            end = today + timedelta(days=365 * 2)
            for due in generate_rule_occurrence_dates(rule, today, end):
                if due < today:
                    continue
                days = (due - today).days
                if days < 0:
                    status = "missed"
                elif days <= DUE_SOON_DAYS:
                    status = "due_soon"
                else:
                    status = "scheduled"
                upcoming.append(
                    {
                        "due_date": due.isoformat(),
                        "status": status,
                        "amount": rule_data.get("amount"),
                    }
                )
                if len(upcoming) >= limit:
                    break

        next_due = get_next_rule_run_date(rule, today) if rule_is_running(rule, today) else None
        return Response(
            {
                "rule": rule_data,
                "next_occurrence_date": next_due.isoformat() if next_due else None,
                "payment_status": payment_status_from_next_occurrence(
                    rule, next_due, today=today
                ),
                "upcoming_occurrences": upcoming,
            }
        )

    def perform_destroy(self, instance: RecurringRule):
        """
        Materialized planned rows still reference this rule; FK is SET_NULL on rule delete which
        leaves them in the ledger. Remove future-dated (> local today) rule rows first; keep past
        history (dates before today) so the register stays accurate after SET_NULL.
        """
        delete_future_materialized_transactions_for_rule(instance.pk)
        super().perform_destroy(instance)


class ScenarioViewSet(ModelViewSet):
    serializer_class = ScenarioSerializer
    permission_classes = [IsHouseholdMember]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return Scenario.objects.filter(household__in=households)

    @action(detail=True, methods=["get", "post"], url_path="overrides")
    def overrides(self, request, pk=None):
        scenario = self.get_object()
        if request.method == "GET":
            qs = ScenarioRuleOverride.objects.filter(scenario=scenario).select_related(
                "rule", "rule__account", "rule__category", "override_account", "override_category"
            )
            serializer = ScenarioRuleOverrideSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data)
        serializer = ScenarioRuleOverrideSerializer(
            data={**request.data, "scenario": scenario.pk},
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(scenario=scenario)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="one-time-events")
    def one_time_events(self, request, pk=None):
        scenario = self.get_object()
        if request.method == "GET":
            qs = ScenarioOneTimeEvent.objects.filter(scenario=scenario).select_related(
                "account", "transfer_to_account", "category"
            )
            serializer = ScenarioOneTimeEventSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data)
        serializer = ScenarioOneTimeEventSerializer(
            data={**request.data, "scenario": scenario.pk},
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(scenario=scenario)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="added-recurring")
    def added_recurring(self, request, pk=None):
        scenario = self.get_object()
        if request.method == "GET":
            qs = ScenarioAddedRecurring.objects.filter(scenario=scenario).select_related(
                "account", "transfer_to_account", "category"
            )
            serializer = ScenarioAddedRecurringSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data)
        serializer = ScenarioAddedRecurringSerializer(
            data={**request.data, "scenario": scenario.pk},
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(scenario=scenario)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="category-shocks")
    def category_shocks(self, request, pk=None):
        scenario = self.get_object()
        if request.method == "GET":
            qs = ScenarioCategoryShock.objects.filter(scenario=scenario).select_related("category")
            serializer = ScenarioCategoryShockSerializer(qs, many=True, context={"request": request})
            return Response(serializer.data)
        serializer = ScenarioCategoryShockSerializer(
            data={**request.data, "scenario": scenario.pk},
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(scenario=scenario)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "put", "delete"], url_path="guided-strategy")
    def guided_strategy(self, request, pk=None):
        """Persisted guided What-If strategy for this scenario (create/replace/delete)."""
        from .services.guided_strategy import (
            delete_guided_strategy,
            load_guided_strategy,
            replace_guided_strategy,
            serialize_guided_strategy,
        )

        scenario = self.get_object()
        if request.method == "GET":
            strategy = load_guided_strategy(scenario)
            if strategy is None:
                return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
            return Response(serialize_guided_strategy(strategy))

        if request.method == "DELETE":
            strategy = load_guided_strategy(scenario)
            if strategy is None:
                return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
            delete_guided_strategy(strategy)
            return Response(status=status.HTTP_204_NO_CONTENT)

        serializer = ScenarioGuidedStrategyWriteSerializer(
            data=request.data,
            context={"request": request, "scenario": scenario},
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        strategy = replace_guided_strategy(
            scenario,
            strategy_type=data["strategy_type"],
            source_account=data["source_account"],
            savings_account=data["savings_account"],
            included_debt_accounts=list(data.get("included_debt_accounts") or []),
            savings_transfer_rules=list(data.get("savings_transfer_rules") or []),
            start_date=data["start_date"],
            minimum_cash_buffer=data.get("minimum_cash_buffer", Decimal("0.00")),
            allocation_percent=data.get("allocation_percent", Decimal("100.00")),
            payoff_strategy=data.get("payoff_strategy") or "avalanche",
            custom_debt_order=list(data.get("custom_debt_order") or []),
            resume_savings_after_payoff=data.get("resume_savings_after_payoff", True),
        )
        return Response(serialize_guided_strategy(strategy))

    @action(detail=True, methods=["get"], url_path="changes")
    def changes(self, request, pk=None):
        """Aggregate scenario edits for mobile read path (one request vs four)."""
        scenario = self.get_object()
        overrides_qs = ScenarioRuleOverride.objects.filter(scenario=scenario).select_related(
            "rule",
            "rule__account",
            "rule__account__household",
            "rule__category",
            "rule__transfer_to_account",
            "override_account",
            "override_account__household",
            "override_category",
        ).prefetch_related(
            Prefetch(
                "rule__schedules",
                queryset=RecurringRuleSchedule.objects.order_by("effective_from", "id"),
            )
        )
        events_qs = ScenarioOneTimeEvent.objects.filter(scenario=scenario).select_related(
            "account",
            "account__household",
            "transfer_to_account",
            "transfer_to_account__household",
            "category",
        )
        shocks_qs = ScenarioCategoryShock.objects.filter(scenario=scenario).select_related("category")
        added_qs = ScenarioAddedRecurring.objects.filter(scenario=scenario).select_related(
            "account",
            "account__household",
            "transfer_to_account",
            "transfer_to_account__household",
            "category",
        )
        ctx = {"request": request}
        return Response(
            {
                "overrides": ScenarioRuleOverrideSerializer(overrides_qs, many=True, context=ctx).data,
                "one_time_events": ScenarioOneTimeEventSerializer(events_qs, many=True, context=ctx).data,
                "category_shocks": ScenarioCategoryShockSerializer(shocks_qs, many=True, context=ctx).data,
                "added_recurring": ScenarioAddedRecurringSerializer(added_qs, many=True, context=ctx).data,
            }
        )

    @action(detail=True, methods=["get"], url_path="compare")
    def compare(self, request, pk=None):
        scenario = self.get_object()
        horizon = request.query_params.get("horizon", "12m")
        household_id = request.query_params.get("household_id")
        household_id = int(household_id) if household_id else None
        logger.info(
            "scenario compare start scenario_id=%s horizon=%s household_id=%s",
            scenario.id,
            horizon,
            household_id,
        )
        try:
            comparison_ctx = build_scenario_comparison_context(
                request.user,
                scenario.id,
                horizon=horizon,
                household_id=household_id,
            )
        except GuidedStrategyConfigError as e:
            return Response(
                {"detail": e.detail, "errors": e.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception:
            logger.exception(
                "scenario compare failed scenario_id=%s horizon=%s",
                scenario.id,
                horizon,
            )
            return Response(
                {"detail": "Could not recalculate this plan."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        payload = serialize_scenario_comparison(comparison_ctx)
        from recommendations.services.engine import build_scenario_recommendations

        try:
            payload["recommendations"] = build_scenario_recommendations(
                request.user,
                scenario.id,
                days=comparison_ctx.sts_days,
                as_of_date=comparison_ctx.as_of_date,
                comparison_context=comparison_ctx,
            )
        except Exception:
            payload["recommendations"] = []
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="duplicate")
    def duplicate(self, request, pk=None):
        source = self.get_object()
        new_name = (request.data.get("name") or f"{source.name} (copy)").strip()
        copy = Scenario.objects.create(
            household=source.household,
            name=new_name,
            description=source.description,
            template=source.template,
            horizon_months=source.horizon_months,
        )
        for ov in source.rule_overrides.all():
            ScenarioRuleOverride.objects.create(
                scenario=copy,
                rule=ov.rule,
                override_amount=ov.override_amount,
                override_active=ov.override_active,
                override_start_date=ov.override_start_date,
                override_end_date=ov.override_end_date,
                override_account=ov.override_account,
                override_category=ov.override_category,
                notes=ov.notes,
            )
        for ev in source.one_time_events.all():
            ScenarioOneTimeEvent.objects.create(
                scenario=copy,
                date=ev.date,
                account=ev.account,
                transfer_to_account=ev.transfer_to_account,
                description=ev.description,
                category=ev.category,
                direction=ev.direction,
                amount=ev.amount,
                notes=ev.notes,
            )
        for added in source.added_recurring.all():
            ScenarioAddedRecurring.objects.create(
                scenario=copy,
                name=added.name,
                account=added.account,
                transfer_to_account=added.transfer_to_account,
                category=added.category,
                direction=added.direction,
                amount=added.amount,
                currency=added.currency,
                frequency=added.frequency,
                interval=added.interval,
                day_of_week=added.day_of_week,
                day_of_month=added.day_of_month,
                nth_week=added.nth_week,
                start_date=added.start_date,
                end_date=added.end_date,
                notes=added.notes,
            )
        for shock in source.category_shocks.all():
            ScenarioCategoryShock.objects.create(
                scenario=copy,
                category=shock.category,
                percent_change=shock.percent_change,
                start_date=shock.start_date,
                end_date=shock.end_date,
            )
        from .services.guided_strategy import copy_guided_strategy

        copy_guided_strategy(source, copy)
        serializer = ScenarioSerializer(copy, context={"request": request})
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="affordability")
    def affordability(self, request):
        from datetime import datetime as dt

        account_id = request.data.get("account_id")
        amount = request.data.get("amount")
        event_date = request.data.get("date")
        description = request.data.get("description") or request.data.get("item_name") or "What-if purchase"
        horizon = request.data.get("horizon", "6m")
        household_id = request.data.get("household_id")

        if not account_id or amount is None or not event_date:
            return Response(
                {"detail": "account_id, amount, and date are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            parsed_date = dt.strptime(str(event_date)[:10], "%Y-%m-%d").date()
        except ValueError:
            return Response({"detail": "Invalid date."}, status=status.HTTP_400_BAD_REQUEST)

        households = get_households_for_user(request.user)
        from accounts.models import Account

        acc = Account.objects.filter(pk=int(account_id), household__in=households).first()
        if not acc:
            return Response({"detail": "Account not found."}, status=status.HTTP_404_NOT_FOUND)

        result = evaluate_affordability(
            request.user,
            account_id=int(account_id),
            amount=Decimal(str(amount)),
            event_date=parsed_date,
            description=str(description),
            household_id=int(household_id) if household_id else acc.household_id,
            horizon=str(horizon),
        )
        return Response(result)


class ScenarioRuleOverrideViewSet(ModelViewSet):
    serializer_class = ScenarioRuleOverrideSerializer
    permission_classes = [IsHouseholdMember]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return ScenarioRuleOverride.objects.filter(
            scenario__household__in=households
        ).select_related("scenario", "rule", "override_account", "override_category")

    def perform_create(self, serializer):
        scenario_id = self.request.data.get("scenario") or self.kwargs.get("scenario_id")
        if scenario_id:
            serializer.save(scenario_id=scenario_id)
        else:
            serializer.save()


class ScenarioOneTimeEventViewSet(ModelViewSet):
    serializer_class = ScenarioOneTimeEventSerializer
    permission_classes = [IsHouseholdMember]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return ScenarioOneTimeEvent.objects.filter(
            scenario__household__in=households
        ).select_related("scenario", "account", "transfer_to_account", "category")

    def perform_create(self, serializer):
        scenario_id = self.request.data.get("scenario")
        if scenario_id:
            serializer.save(scenario_id=scenario_id)
        else:
            serializer.save()


class ScenarioCategoryShockViewSet(ModelViewSet):
    serializer_class = ScenarioCategoryShockSerializer
    permission_classes = [IsHouseholdMember]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return ScenarioCategoryShock.objects.filter(
            scenario__household__in=households
        ).select_related("scenario", "category")

    def perform_create(self, serializer):
        scenario_id = self.request.data.get("scenario")
        if scenario_id:
            serializer.save(scenario_id=scenario_id)
        else:
            serializer.save()


class ScenarioAddedRecurringViewSet(ModelViewSet):
    serializer_class = ScenarioAddedRecurringSerializer
    permission_classes = [IsHouseholdMember]

    def get_queryset(self):
        households = get_households_for_user(self.request.user)
        return ScenarioAddedRecurring.objects.filter(
            scenario__household__in=households
        ).select_related("scenario", "account", "transfer_to_account", "category")

    def perform_create(self, serializer):
        scenario_id = self.request.data.get("scenario")
        if scenario_id:
            serializer.save(scenario_id=scenario_id)
        else:
            serializer.save()


def _resolve_timeline_household_id(
    *,
    account_id: int | None,
    household_id: int | None,
    user,
) -> int | None:
    """Cache busting uses household version keys — derive from account when the client omits household_id."""
    if household_id is not None:
        return household_id
    if account_id is None:
        return None
    from accounts.models import Account

    return (
        Account.objects.filter(pk=account_id, household__memberships__user=user)
        .values_list("household_id", flat=True)
        .first()
    )


class MaterializeRecurringView(APIView):
    """Explicitly materialize future rule-created transactions (not done on dashboard/timeline reads)."""

    permission_classes = [IsHouseholdMember]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        raw_days = data.get("forecast_days", DEFAULT_MATERIALIZE_DAYS)
        try:
            forecast_days = normalize_forecast_days(int(raw_days))
        except (TypeError, ValueError):
            return Response(
                {"detail": "forecast_days must be one of the allowed Forecast Window values."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        account_id = data.get("account_id")
        rule_id = data.get("rule_id")
        force = bool(data.get("force", False))
        occurrence_date = None
        raw_occurrence_date = data.get("occurrence_date")
        if raw_occurrence_date is not None and str(raw_occurrence_date).strip() != "":
            try:
                occurrence_date = date.fromisoformat(str(raw_occurrence_date).strip()[:10])
            except ValueError:
                return Response({"detail": "occurrence_date must be YYYY-MM-DD."}, status=400)

        account_ids = None
        if account_id is not None and str(account_id).strip() != "":
            try:
                account_ids = [int(account_id)]
            except (TypeError, ValueError):
                return Response({"detail": "account_id must be an integer."}, status=400)

        rule_ids = None
        if rule_id is not None and str(rule_id).strip() != "":
            try:
                rule_ids = [int(rule_id)]
            except (TypeError, ValueError):
                return Response({"detail": "rule_id must be an integer."}, status=400)

        try:
            summary = materialize_recurring_transactions_for_user(
                request.user,
                account_ids=account_ids,
                rule_ids=rule_ids,
                force=force,
                forecast_days=forecast_days,
                occurrence_date=occurrence_date,
            )
        except Exception as exc:
            return Response(
                {"detail": f"Materialization error: {type(exc).__name__}: {exc}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        return Response(summary)


class ResolveRuleOccurrenceView(APIView):
    """Find or create the transaction row backing a projected pending/forecast rule occurrence."""

    permission_classes = [IsHouseholdMember]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        try:
            rule_id = int(data["rule_id"])
            account_id = int(data["account_id"])
            occurrence_date = date.fromisoformat(str(data["occurrence_date"]).strip()[:10])
        except (KeyError, TypeError, ValueError):
            return Response(
                {"detail": "rule_id, account_id, and occurrence_date (YYYY-MM-DD) are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            txn = ensure_planned_occurrence_transaction(
                request.user,
                rule_id=rule_id,
                account_id=account_id,
                occurrence_date=occurrence_date,
            )
        except Exception as exc:
            return Response(
                {"detail": f"Could not resolve occurrence: {type(exc).__name__}: {exc}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        if txn is None:
            return Response(
                {"detail": "No transaction could be materialized for this rule occurrence."},
                status=status.HTTP_404_NOT_FOUND,
            )
        from common.services.cache import invalidate_user_financial_cache

        invalidate_user_financial_cache(request.user.pk)
        return Response({"transaction_id": txn.pk})


def _maybe_attach_engine_shadow(
    payload: dict,
    *,
    include: bool,
    as_of,
    account_id: int | None,
    balance_walk_source: str = "server",
    copy_rows: bool = True,
    anchors: dict | None = None,
) -> dict:
    if not include:
        return payload
    from timeline.services.engine_shadow import attach_engine_shadow_payload

    return attach_engine_shadow_payload(
        payload,
        as_of=as_of,
        account_id=account_id,
        balance_walk_source=balance_walk_source,
        copy_rows=copy_rows,
        anchors=anchors,
    )


def _posted_before_pending_map(snapshots: dict) -> dict:
    return {int(aid): snap.posted_balance_before_pending for aid, snap in snapshots.items()}


def _load_timeline_anchor_snapshots(account_ids: set[int], as_of):
    from timeline.services.ledger_anchors import load_ledger_anchor_snapshots

    return load_ledger_anchor_snapshots(account_ids, as_of)


def _resolve_past_opening_balance_str(
    *,
    account_id: int,
    as_of,
    snapshots: dict,
    household_id: int | None,
    user,
) -> str | None:
    snap = snapshots.get(int(account_id))
    if snap is not None:
        derived = snap.past_opening_from_checkpoint()
        if derived is not None:
            return str(derived)
    from accounts.models import Account
    from transactions.services.reconciliation import past_ledger_opening_balance

    acc_qs = Account.objects.filter(pk=account_id)
    if household_id is not None:
        acc_qs = acc_qs.filter(household_id=household_id)
    else:
        acc_qs = acc_qs.filter(household__in=get_households_for_user(user))
    acc = acc_qs.first()
    if acc is None:
        return None
    return str(past_ledger_opening_balance(acc, as_of))


def _prepare_timeline_engine_payload(
    payload: dict,
    *,
    include_engine_shadow: bool,
    client_balance_walk: bool,
    as_of,
    account_id: int | None,
    copy_rows: bool = True,
    anchors: dict | None = None,
) -> dict:
    """Attach engine metadata; for client-skip, null leftover ``balance_after``."""
    from timeline.services.engine_shadow import (
        BALANCE_WALK_SOURCE_CLIENT,
        BALANCE_WALK_SOURCE_SERVER,
        apply_client_balance_walk_contract,
    )

    working = payload
    if client_balance_walk:
        if copy_rows:
            working = apply_client_balance_walk_contract(payload)
        else:
            for row in working.get("timeline") or []:
                row["balance_after"] = None
            last_running: dict = {}
            for row in working.get("timeline") or []:
                aid = row.get("account_id")
                if aid is not None:
                    last_running[aid] = row.get("running_balance")
            for summary in working.get("account_summary") or []:
                aid = summary.get("account_id")
                if aid in last_running and last_running[aid] is not None:
                    summary["ending_balance"] = last_running[aid]
    source = BALANCE_WALK_SOURCE_CLIENT if client_balance_walk else BALANCE_WALK_SOURCE_SERVER
    return _maybe_attach_engine_shadow(
        working,
        include=include_engine_shadow or client_balance_walk,
        as_of=as_of,
        account_id=account_id,
        balance_walk_source=source,
        copy_rows=copy_rows and not client_balance_walk,
        anchors=anchors,
    )


class TimelineView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        import time

        from common.services.profiler import perf_enabled, perf_print
        from timeline.services.timeline_perf import TimelineRequestPerf
        from timeline.services.timeline_response import (
            build_account_summary,
            slice_cached_canonical_rows,
            stringify_timeline_rows,
        )

        perf = TimelineRequestPerf()
        perf.start_queries()
        try:
            start, end, as_of_date, _forecast_days = _timeline_date_range(request)
            today = timezone.localdate()
            if end > today:
                forward_days = (end - today).days
                if forward_days > MAX_TIMELINE_FORECAST_LOOKAHEAD_DAYS:
                    perf.finish()
                    return Response(
                        {
                            "detail": (
                                f"Forecast end may not exceed {MAX_TIMELINE_FORECAST_LOOKAHEAD_DAYS} "
                                "days from today."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            scenario_id = request.query_params.get("scenario_id")
            account_id = request.query_params.get("account_id")
            household_id = request.query_params.get("household_id")

            scenario_id = int(scenario_id) if scenario_id else None
            account_id = int(account_id) if account_id else None
            household_id = int(household_id) if household_id else None
            household_id = _resolve_timeline_household_id(
                account_id=account_id,
                household_id=household_id,
                user=request.user,
            )
            exclude_reconciled_past = request.query_params.get("exclude_reconciled_past", "").lower() in (
                "true",
                "1",
                "yes",
            )
            include_engine_shadow = request.query_params.get("include_engine_shadow", "").lower() in (
                "true",
                "1",
                "yes",
            )
            from timeline.services.engine_shadow import is_client_balance_walk

            client_balance_walk = is_client_balance_walk(request.query_params.get("balance_walk"))
            if client_balance_walk:
                include_engine_shadow = True
            ledger_anchor_raw = request.query_params.get("ledger_anchor")
            if ledger_anchor_raw is not None and str(ledger_anchor_raw).strip() != "":
                perf.finish()
                return Response(
                    {
                        "detail": (
                            "ledger_anchor is not accepted — canonical balance_after "
                            "is computed server-side."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            as_of = as_of_date or today
            date_span_days = (end - start).days
            cache_key = timeline_response_cache_key(
                household_id=household_id,
                user_id=request.user.pk,
                start=start,
                end=end,
                account_id=account_id,
                scenario_id=scenario_id,
                as_of_date=as_of_date,
                exclude_reconciled_past=exclude_reconciled_past,
            )
            with perf.stage("cache_lookup_ms"):
                cached = get_cached_timeline_response(cache_key)
            if cached is not None:
                need_engine = include_engine_shadow or client_balance_walk
                # Always recompute. A cached past_opening_balance is the
                # pre-checkpoint opening and must not outlive a completed
                # reconciliation (the forecast cache key does not change
                # unless household financial_revision is bumped).
                need_past = exclude_reconciled_past and account_id is not None
                snapshots: dict = {}
                if need_engine or need_past:
                    ids = (
                        {int(account_id)}
                        if account_id is not None
                        else {
                            int(s["account_id"])
                            for s in (cached.get("account_summary") or [])
                            if s.get("account_id") is not None
                        }
                    )
                    if not ids and need_engine:
                        ids = {
                            int(r["account_id"])
                            for r in (cached.get("timeline") or [])
                            if r.get("account_id") is not None
                        }
                    with perf.stage("anchor_ms"):
                        snapshots = _load_timeline_anchor_snapshots(ids, as_of)
                if need_past:
                    with perf.stage("past_opening_ms"):
                        opening = _resolve_past_opening_balance_str(
                            account_id=int(account_id),
                            as_of=as_of,
                            snapshots=snapshots,
                            household_id=household_id,
                            user=request.user,
                        )
                        if opening is not None:
                            cached = dict(cached)
                            cached["past_opening_balance"] = opening
                injected = _posted_before_pending_map(snapshots) if need_engine else None
                body = _prepare_timeline_engine_payload(
                    cached,
                    include_engine_shadow=include_engine_shadow,
                    client_balance_walk=client_balance_walk,
                    as_of=as_of,
                    account_id=account_id,
                    copy_rows=True,
                    anchors=injected,
                )
                perf.meta.update(
                    {
                        "cache_hit": True,
                        "returned_rows": len(body.get("timeline") or []),
                        "requested_accounts": 1 if account_id is not None else len(body.get("account_summary") or []),
                        "household_accounts": len(body.get("account_summary") or []),
                        "source_rows": len(cached.get("timeline") or []),
                        "date_span_days": date_span_days,
                    }
                )
                stats = perf.finish()
                resp = Response(body)
                resp["Cache-Control"] = "private, max-age=60"
                resp["X-Timeline-Cache"] = "hit"
                resp["X-Timeline-Skip-Logic"] = "1"
                resp["X-Canonical-Timeline"] = "http-cache"
                resp["X-Balance-Walk-Mode"] = "client" if client_balance_walk else "server"
                if client_balance_walk:
                    resp["X-Balance-Walk-Skipped"] = "true"
                resp["X-Timeline-Elapsed-Ms"] = f"{stats['total_ms']:.0f}"
                return resp

            t0 = time.perf_counter()
            canonical_hit = False
            used_canonical = False
            rows: list
            source_rows = 0
            household_accounts = 0
            snapshots = {}
            anchor_map = None
            will_walk = account_id is not None and not client_balance_walk
            need_engine = include_engine_shadow or client_balance_walk
            need_past = exclude_reconciled_past and account_id is not None
            need_anchors = will_walk or need_engine or need_past

            can_use_canonical = (
                exclude_reconciled_past
                and start >= as_of
                and end >= as_of
            )
            if can_use_canonical:
                forecast_days = (end - as_of).days
                if forecast_days < 0:
                    forecast_days = 0
                with perf.stage("cache_lookup_ms"):
                    raw_rows, canonical_hit = get_or_build_canonical_forecast_timeline(
                        request.user,
                        today=as_of,
                        forecast_days=forecast_days,
                        household_id=household_id,
                        scenario_id=scenario_id,
                        caller="timeline_page",
                    )
                if not canonical_hit:
                    perf.stages["forecast_build_ms"] = perf.stages.get("cache_lookup_ms", 0.0)
                    perf.stages["cache_lookup_ms"] = 0.0
                used_canonical = True
                source_rows = len(raw_rows)
                household_accounts = len(
                    {int(r["account_id"]) for r in raw_rows if r.get("account_id") is not None}
                )
                if account_id is not None and need_anchors:
                    with perf.stage("anchor_ms"):
                        snapshots = _load_timeline_anchor_snapshots({int(account_id)}, as_of)
                        anchor_map = _posted_before_pending_map(snapshots)
                rows = slice_cached_canonical_rows(
                    raw_rows,
                    account_id=int(account_id) if account_id is not None else None,
                    as_of=as_of,
                    projection_start=start,
                    projection_end=end,
                    skip_balance_walk=client_balance_walk or account_id is None,
                    anchors=anchor_map,
                    perf=perf,
                )
                if need_engine and account_id is None:
                    ids = {
                        int(r["account_id"])
                        for r in rows
                        if r.get("account_id") is not None
                    }
                    with perf.stage("anchor_ms"):
                        snapshots = _load_timeline_anchor_snapshots(ids, as_of)
                        anchor_map = _posted_before_pending_map(snapshots)
            else:
                with perf.stage("forecast_build_ms"):
                    rows = build_timeline(
                        request.user,
                        start_date=start,
                        end_date=end,
                        scenario_id=scenario_id,
                        account_id=account_id,
                        household_id=household_id,
                        as_of_date=as_of_date,
                        projection_only=True,
                        exclude_reconciled_past=exclude_reconciled_past,
                        caller="timeline_page",
                    )
                source_rows = len(rows)
                household_accounts = len(
                    {int(r["account_id"]) for r in rows if r.get("account_id") is not None}
                )
                if client_balance_walk:
                    perf.meta["balance_walk_skipped"] = True
                if need_engine or need_past:
                    ids = (
                        {int(account_id)}
                        if account_id is not None
                        else {
                            int(r["account_id"])
                            for r in rows
                            if r.get("account_id") is not None
                        }
                    )
                    with perf.stage("anchor_ms"):
                        snapshots = _load_timeline_anchor_snapshots(ids, as_of)
                        anchor_map = _posted_before_pending_map(snapshots)

            if client_balance_walk:
                for r in rows:
                    r["balance_after"] = None
            elif rows_need_ledger_balance_after(rows, today=as_of, account_id=account_id):
                logger.error(
                    "canonical timeline missing balance_after account_id=%s as_of=%s",
                    account_id,
                    as_of,
                )

            with perf.stage("serialization_ms"):
                stringify_timeline_rows(rows)
            with perf.stage("account_summary_ms"):
                payload = {
                    "timeline": rows,
                    "account_summary": build_account_summary(rows),
                }
            if need_past:
                with perf.stage("past_opening_ms"):
                    opening = _resolve_past_opening_balance_str(
                        account_id=int(account_id),
                        as_of=as_of,
                        snapshots=snapshots,
                        household_id=household_id,
                        user=request.user,
                    )
                    if opening is not None:
                        payload["past_opening_balance"] = opening

            elapsed_ms = (time.perf_counter() - t0) * 1000
            balance_walk_skipped = bool(perf.meta.get("balance_walk_skipped") or client_balance_walk)
            balance_walk_ms = perf.stages.get("balance_walk_ms")
            account_count = len(payload["account_summary"])
            if perf_enabled():
                walk_part = (
                    "balance_walk_skipped=true"
                    if client_balance_walk or balance_walk_skipped
                    else (
                        f"balance_walk_ms={balance_walk_ms:.1f}"
                        if balance_walk_ms
                        else "balance_walk_ms=n/a"
                    )
                )
                perf_print(
                    f"[PERF] timeline_endpoint elapsed_ms={elapsed_ms:.0f} "
                    f"assembly_ms={perf.stages.get('cache_lookup_ms', 0) + perf.stages.get('forecast_build_ms', 0):.1f} {walk_part} "
                    f"balance_walk_mode={'client' if client_balance_walk else 'server'} "
                    f"canonical={'HIT' if canonical_hit else ('MISS' if used_canonical else 'n/a')} "
                    f"rows={len(rows)} accounts={account_count} account_id={account_id}"
                )

            # Statement checkpoint is loaded per request. Do not persist it on
            # the forecast payload, or a later reconcile keeps the old opening.
            cache_payload = (
                {k: v for k, v in payload.items() if k != "past_opening_balance"}
                if "past_opening_balance" in payload
                else payload
            )
            payload = _prepare_timeline_engine_payload(
                payload,
                include_engine_shadow=include_engine_shadow,
                client_balance_walk=client_balance_walk,
                as_of=as_of,
                account_id=account_id,
                copy_rows=False,
                anchors=anchor_map if need_engine else None,
            )

            perf.meta.update(
                {
                    "cache_hit": bool(canonical_hit),
                    "source_rows": source_rows,
                    "returned_rows": len(rows),
                    "requested_accounts": 1 if account_id is not None else household_accounts,
                    "household_accounts": household_accounts,
                    "date_span_days": date_span_days,
                }
            )
            stats = perf.finish()

            resp = Response(payload)
            if not client_balance_walk:
                set_cached_timeline_response(cache_key, cache_payload)
            resp["Cache-Control"] = "no-store, no-cache, must-revalidate"
            resp["X-Timeline-Cache"] = "miss"
            if used_canonical:
                resp["X-Canonical-Timeline"] = "hit" if canonical_hit else "miss"
            else:
                resp["X-Canonical-Timeline"] = "bypass"
            resp["X-Timeline-Skip-Logic"] = "1"
            resp["X-Timeline-Elapsed-Ms"] = f"{elapsed_ms:.0f}"
            resp["X-Timeline-Assembly-Ms"] = f"{perf.stages.get('cache_lookup_ms', 0):.1f}"
            resp["X-Balance-Walk-Mode"] = "client" if client_balance_walk else "server"
            if client_balance_walk or balance_walk_skipped:
                resp["X-Balance-Walk-Skipped"] = "true"
            elif balance_walk_ms:
                resp["X-Balance-Walk-Ms"] = f"{balance_walk_ms:.1f}"
            return resp
        except Exception as e:
            perf.finish()
            return Response(
                {"detail": f"Timeline error: {type(e).__name__}: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


def _first_day_of_month(d: date, months_back: int = 0) -> date:
    year, month = d.year, d.month - months_back
    while month < 1:
        month += 12
        year -= 1
    return date(year, month, 1)


def _timeline_date_range(request):
    """Shared start/end resolution for timeline and calendar endpoints."""
    from datetime import datetime as dt

    start = request.query_params.get("start")
    end = request.query_params.get("end")
    as_of = request.query_params.get("as_of")
    horizon = request.query_params.get("horizon", "6m")
    forecast_days_raw = request.query_params.get("forecast_days")
    today = timezone.localdate()
    as_of_date = dt.strptime(as_of, "%Y-%m-%d").date() if as_of else None
    forecast_days: int | None = None
    if forecast_days_raw:
        try:
            forecast_days = max(1, int(forecast_days_raw))
        except ValueError:
            forecast_days = None
    if forecast_days is not None:
        end = today + timedelta(days=forecast_days)
    elif not end:
        if horizon == "14d":
            end = today + timedelta(days=14)
        elif horizon == "3m":
            end = today + timedelta(days=90)
        elif horizon == "12m":
            end = today + timedelta(days=365)
        elif horizon == "18m":
            end = today + timedelta(days=548)
        elif horizon == "24m":
            end = today + timedelta(days=730)
        elif horizon == "36m":
            end = today + timedelta(days=1095)
        else:
            end = today + timedelta(days=180)
    else:
        end = dt.strptime(end, "%Y-%m-%d").date() if isinstance(end, str) else end
    if not start:
        lookback_raw = request.query_params.get("lookback_months", "0")
        try:
            lookback_months = max(0, min(12, int(lookback_raw)))
        except ValueError:
            lookback_months = 0
        start = _first_day_of_month(today, lookback_months)
    else:
        start = dt.strptime(start, "%Y-%m-%d").date() if isinstance(start, str) else start
    return start, end, as_of_date, forecast_days


class TransferSimulationView(APIView):
    """What-if transfer simulation for calendar day drawer (no persistence)."""

    permission_classes = [IsHouseholdMember]

    def post(self, request):
        from datetime import datetime as dt

        from_account_id = request.data.get("from_account_id")
        to_account_id = request.data.get("to_account_id")
        amount = request.data.get("amount")
        transfer_date = request.data.get("transfer_date")
        focus_date = request.data.get("focus_date")
        horizon = request.data.get("horizon", "6m")
        household_id = request.data.get("household_id")
        scenario_id = request.data.get("scenario_id")

        if not from_account_id or not to_account_id or amount is None or not transfer_date:
            return Response(
                {"detail": "from_account_id, to_account_id, amount, and transfer_date are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            parsed_transfer = dt.strptime(str(transfer_date)[:10], "%Y-%m-%d").date()
            parsed_focus = (
                dt.strptime(str(focus_date)[:10], "%Y-%m-%d").date()
                if focus_date
                else parsed_transfer
            )
        except ValueError:
            return Response({"detail": "Invalid date."}, status=status.HTTP_400_BAD_REQUEST)

        households = get_households_for_user(request.user)
        from accounts.models import Account

        from_acc = Account.objects.filter(
            pk=int(from_account_id), household__in=households
        ).first()
        if not from_acc:
            return Response({"detail": "Account not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            result = simulate_transfer_impact(
                request.user,
                from_account_id=int(from_account_id),
                to_account_id=int(to_account_id),
                amount=Decimal(str(amount)),
                transfer_date=parsed_transfer,
                focus_date=parsed_focus,
                household_id=int(household_id) if household_id else from_acc.household_id,
                scenario_id=int(scenario_id) if scenario_id else None,
                horizon=str(horizon),
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result)


class ResolveRiskView(APIView):
    """Deterministic resolve-risk plan for a cash account (simulation-based)."""

    permission_classes = [IsHouseholdMember]

    def get(self, request):
        from accounts.models import Account

        account_id = request.query_params.get("account_id")
        days = request.query_params.get("days", "30")
        if not account_id:
            return Response(
                {"detail": "account_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        households = get_households_for_user(request.user)
        if not Account.objects.filter(pk=int(account_id), household__in=households).exists():
            return Response({"detail": "Account not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            plan = build_resolve_risk_plan(
                request.user,
                int(account_id),
                days=int(days),
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(plan)


def _calendar_filter_params(request):
    start, end, as_of_date, forecast_days = _timeline_date_range(request)
    scenario_id = request.query_params.get("scenario_id")
    raw_account = request.query_params.get("account_id")
    household_id = request.query_params.get("household_id")
    scenario_id = int(scenario_id) if scenario_id else None
    account_id = None
    if raw_account and str(raw_account).lower() not in ("all", ""):
        account_id = int(raw_account)
    household_id = int(household_id) if household_id else None
    return start, end, as_of_date, forecast_days, scenario_id, account_id, household_id


def _calendar_no_store(payload):
    resp = Response(payload)
    resp["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


class TimelineCalendarView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        try:
            from timeline.services.calendar import public_calendar_payload
            from timeline.services.calendar_cache import get_or_build_canonical_calendar

            start, end, as_of_date, forecast_days, scenario_id, account_id, household_id = (
                _calendar_filter_params(request)
            )
            payload = get_or_build_canonical_calendar(
                request.user,
                start_date=start,
                end_date=end,
                scenario_id=scenario_id,
                account_id=account_id,
                household_id=household_id,
                as_of_date=as_of_date,
                projection_only=True,
                forecast_days=forecast_days,
            )
            return _calendar_no_store(public_calendar_payload(payload))
        except Exception as e:
            return Response(
                {"detail": f"Timeline calendar error: {type(e).__name__}: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class TimelineCalendarSummaryView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        try:
            from timeline.services.calendar import calendar_summary_payload
            from timeline.services.calendar_cache import get_or_build_canonical_calendar

            start, end, as_of_date, forecast_days, scenario_id, account_id, household_id = (
                _calendar_filter_params(request)
            )
            payload = get_or_build_canonical_calendar(
                request.user,
                start_date=start,
                end_date=end,
                scenario_id=scenario_id,
                account_id=account_id,
                household_id=household_id,
                as_of_date=as_of_date,
                projection_only=True,
                forecast_days=forecast_days,
            )
            return _calendar_no_store(calendar_summary_payload(payload))
        except Exception as e:
            return Response(
                {"detail": f"Timeline calendar summary error: {type(e).__name__}: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class TimelineCalendarChunkView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        try:
            from datetime import datetime as dt

            from timeline.services.calendar import calendar_chunk_payload
            from timeline.services.calendar_cache import get_or_build_calendar_for_chunk

            start, end, as_of_date, forecast_days, scenario_id, account_id, household_id = (
                _calendar_filter_params(request)
            )
            raw_chunk_start = request.query_params.get("chunk_start")
            raw_chunk_end = request.query_params.get("chunk_end")
            try:
                chunk_start = (
                    dt.strptime(str(raw_chunk_start)[:10], "%Y-%m-%d").date()
                    if raw_chunk_start
                    else start
                )
                chunk_end = (
                    dt.strptime(str(raw_chunk_end)[:10], "%Y-%m-%d").date()
                    if raw_chunk_end
                    else end
                )
            except ValueError:
                return Response(
                    {"detail": "Invalid chunk_start or chunk_end."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            chunk_start = max(start, chunk_start)
            chunk_end = min(end, chunk_end)
            if chunk_start > chunk_end:
                return Response(
                    {"detail": "chunk_start must be on or before chunk_end."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            payload = get_or_build_calendar_for_chunk(
                request.user,
                range_start=start,
                range_end=end,
                chunk_start=chunk_start,
                chunk_end=chunk_end,
                scenario_id=scenario_id,
                account_id=account_id,
                household_id=household_id,
                as_of_date=as_of_date,
                projection_only=True,
                forecast_days=forecast_days,
            )
            return _calendar_no_store(calendar_chunk_payload(payload, chunk_start, chunk_end))
        except Exception as e:
            return Response(
                {"detail": f"Timeline calendar chunk error: {type(e).__name__}: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class ReconcileImportCsvView(APIView):
    permission_classes = [IsHouseholdMember]

    def post(self, request):
        account_id = request.data.get("account_id")
        file = request.FILES.get("file") or request.data.get("file")
        if not account_id or not file:
            return Response(
                {"detail": "account_id and file are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        households = get_households_for_user(request.user)
        from accounts.models import Account
        acc = Account.objects.filter(pk=account_id, household__in=households).first()
        if not acc:
            return Response({"detail": "Account not found."}, status=status.HTTP_404_NOT_FOUND)
        content = file.read() if hasattr(file, "read") else file
        try:
            rows = parse_csv_to_statement_rows(
                content,
                account_id=int(account_id),
                household_id=acc.household_id,
                date_col=request.data.get("date_col", "date"),
                description_col=request.data.get("description_col", "description"),
                amount_col=request.data.get("amount_col", "amount"),
            )
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        created = []
        for r in rows:
            st = StatementTransaction.objects.create(
                household_id=r["household_id"],
                account_id=r["account_id"],
                posted_date=r["posted_date"],
                description=r["description"],
                amount=r["amount"],
                raw=r,
            )
            created.append(StatementTransactionSerializer(st, context={"request": request}).data)
        return Response({"imported": len(created), "rows": created}, status=status.HTTP_201_CREATED)


class ReconcileSuggestionsView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        account_id = request.query_params.get("account_id")
        start = request.query_params.get("start")
        end = request.query_params.get("end")
        if not account_id or not start or not end:
            return Response(
                {"detail": "account_id, start, end are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from datetime import datetime
        start_date = datetime.strptime(start, "%Y-%m-%d").date()
        end_date = datetime.strptime(end, "%Y-%m-%d").date()
        households = get_households_for_user(request.user)
        suggestions = get_suggestions(
            int(account_id), start_date, end_date, request.user, list(households.values_list("pk", flat=True))
        )
        return Response({"suggestions": suggestions})


class ReconcileMatchView(APIView):
    permission_classes = [IsHouseholdMember]

    def post(self, request):
        statement_txn_id = request.data.get("statement_txn_id")
        matched_transaction_id = request.data.get("matched_transaction_id")
        status_val = request.data.get("status", ReconciliationMatch.Status.MATCHED)
        if not statement_txn_id:
            return Response(
                {"detail": "statement_txn_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        households = get_households_for_user(request.user)
        st = StatementTransaction.objects.filter(
            pk=statement_txn_id, household__in=households
        ).first()
        if not st:
            return Response({"detail": "Statement transaction not found."}, status=status.HTTP_404_NOT_FOUND)
        matched_transaction = None
        if matched_transaction_id:
            from transactions.models import Transaction

            matched_transaction = Transaction.objects.filter(
                pk=matched_transaction_id, account__household__in=households
            ).first()
            if matched_transaction is None:
                return Response({"detail": "Transaction not found."}, status=status.HTTP_404_NOT_FOUND)
        from django.utils import timezone
        match, created = ReconciliationMatch.objects.update_or_create(
            statement_txn=st,
            defaults={
                "matched_transaction": matched_transaction,
                "status": status_val,
                "matched_at": timezone.now() if status_val == ReconciliationMatch.Status.MATCHED else None,
            },
        )
        return Response(
            ReconciliationMatchSerializer(match, context={"request": request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ReconcileUnmatchedView(APIView):
    permission_classes = [IsHouseholdMember]

    def get(self, request):
        account_id = request.query_params.get("account_id")
        households = get_households_for_user(request.user)
        qs = StatementTransaction.objects.filter(household__in=households).select_related("account")
        if account_id:
            qs = qs.filter(account_id=account_id)
        unmatched_stmt = []
        for st in qs:
            if not hasattr(st, "match") or not st.match or st.match.status != ReconciliationMatch.Status.MATCHED:
                unmatched_stmt.append(StatementTransactionSerializer(st).data)
        return Response({
            "unmatched_statement": unmatched_stmt,
        })
