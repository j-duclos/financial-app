"""Plaid link exchange, account provisioning, and transactions sync."""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse, urlunparse

from django.db import transaction as db_transaction
from django.db.models import Max, Q
from django.utils import timezone
from plaid import ApiException
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.item_remove_request import ItemRemoveRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.products import Products
from plaid.model.transactions_refresh_request import TransactionsRefreshRequest
from plaid.model.transactions_sync_request import TransactionsSyncRequest

from accounts.models import Account
from accounts.services.credit_card import classify_plaid_credit_card_type
from common.services.cache import invalidate_financial_cache_for_household
from core.phone_e164 import normalize_to_e164
from core.timeline_cache import bump_timeline_cache_for_household
from timeline.models import RecurringRule, RecurringRuleSkip
from transactions.models import Transaction, TransactionMatch
from transactions.services.reconciliation import (
    import_locked_through_date,
    is_import_date_locked,
    is_recent_import_date,
    plaid_import_blocked_by_reconcile,
    suppress_plaid_imports_in_locked_periods,
)
from transactions.services.matching import (
    bank_movement_already_on_ledger,
    match_imported_transaction,
    collapse_materialized_actual_duplicates,
    ensure_reconciled_plaid_ledger_visibility,
    materialize_unmatched_plaid_imports,
    normalize_description,
    reconcile_orphan_matched_plaid_imports,
    release_excess_duplicate_plaid_imports,
    rematch_unmatched_manual_actuals,
    rematch_materialized_transfer_imports,
    repair_invalid_transaction_matches,
    repair_materialized_plaid_resync_duplicates,
    repair_mismatched_import_links,
    repair_orphan_absorbed_resync_matches,
    repair_transfer_leg_duplicates,
)

from .crypto import (
    PlaidTokenDecryptError,
    decrypt_plaid_access_token,
    decrypt_secret,
    encrypt_secret,
)
from .models import PlaidItem, PlaidLinkedAccount
from .plaid_api_client import _clean_cred, get_plaid_client, plaid_api_env

logger = logging.getLogger(__name__)

PLAID_SYNC_MIN_INTERVAL_SECONDS = int(os.environ.get("PLAID_SYNC_MIN_INTERVAL_SECONDS", "300"))


def plaid_sync_min_interval_seconds() -> int:
    return max(0, PLAID_SYNC_MIN_INTERVAL_SECONDS)


def should_skip_plaid_item_sync(plaid_item: PlaidItem, *, force: bool = False) -> bool:
    """Skip auto-sync when this login was synced recently (manual sync passes force=True)."""
    if force or not plaid_item.last_sync_at:
        return False
    elapsed = (timezone.now() - plaid_item.last_sync_at).total_seconds()
    return elapsed < plaid_sync_min_interval_seconds()


def _item_has_syncable_accounts(plaid_item: PlaidItem) -> bool:
    for la in plaid_item.linked_accounts.select_related("account"):
        if la.account.allows_plaid_sync():
            return True
    return False


def sync_all_plaid_items_for_user(
    user,
    *,
    household_id: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """
    Import transactions for every linked Plaid login the user can access.

    Skips logins synced within PLAID_SYNC_MIN_INTERVAL_SECONDS unless force=True.
    """
    from core.utils import get_households_for_user
    from billing.entitlements import user_may_use_plaid_sync

    households = get_households_for_user(user)
    if household_id is not None:
        households = households.filter(pk=household_id)
    items = list(
        PlaidItem.objects.filter(household__in=households)
        .prefetch_related("linked_accounts__account")
        .order_by("pk")
    )

    item_results: list[dict[str, Any]] = []
    totals: dict[str, int] = {
        "added": 0,
        "modified": 0,
        "removed": 0,
        "merged": 0,
        "skipped_items": 0,
        "synced_items": 0,
        "failed_items": 0,
    }

    if not user_may_use_plaid_sync(user):
        for item in items:
            if not item.linked_accounts.exists():
                continue
            label = (item.institution_name or "Bank").strip() or "Bank"
            item_results.append(
                {
                    "id": item.id,
                    "institution_name": label,
                    "skipped": True,
                    "reason": "premium_required",
                }
            )
            totals["skipped_items"] += 1
        return {
            "items": item_results,
            "totals": totals,
            "sync_paused": True,
            "reason": "premium_required",
        }

    for item in items:
        label = (item.institution_name or "Bank").strip() or "Bank"
        if not item.linked_accounts.exists():
            continue
        if not _item_has_syncable_accounts(item):
            item_results.append(
                {
                    "id": item.id,
                    "institution_name": label,
                    "skipped": True,
                    "reason": "sync_disabled",
                }
            )
            totals["skipped_items"] += 1
            continue
        if should_skip_plaid_item_sync(item, force=force):
            item_results.append(
                {
                    "id": item.id,
                    "institution_name": label,
                    "skipped": True,
                    "reason": "recently_synced",
                    "last_sync_at": item.last_sync_at.isoformat() if item.last_sync_at else None,
                }
            )
            totals["skipped_items"] += 1
            continue

        try:
            counts = sync_transactions_for_item(item, liabilities_force=force)
        except (ApiException, PlaidTokenDecryptError, RuntimeError) as exc:
            logger.exception("sync_all failed for plaid_item pk=%s", item.pk)
            item_results.append(
                {
                    "id": item.id,
                    "institution_name": label,
                    "error": str(exc),
                }
            )
            totals["failed_items"] += 1
            continue

        totals["synced_items"] += 1
        for key in ("added", "modified", "removed", "merged"):
            totals[key] += int(counts.get(key) or 0)
        item_results.append(
            {
                "id": item.id,
                "institution_name": label,
                "skipped": False,
                **counts,
            }
        )

    return {"items": item_results, "totals": totals}


def _safe_match_imported_transaction(row: Transaction) -> None:
    """Never let matching logic abort Plaid sync (DB or scoring edge cases)."""
    try:
        match_imported_transaction(row)
    except Exception:
        logger.exception("match_imported_transaction failed for transaction pk=%s", row.pk)


def _rematch_unmatched_imports_for_plaid_item(plaid_item: PlaidItem) -> None:
    """
    Retry matching for Plaid rows still UNMATCHED on this item's accounts.

    Picks up planned/rule rows that appeared after the import synced (match_imported_transaction
    only runs when the Plaid row is added or modified).
    """
    account_pks = list(plaid_item.linked_accounts.values_list("account_id", flat=True))
    if not account_pks:
        return
    qs = Transaction.objects.filter(
        account_id__in=account_pks,
    ).filter(
        Q(source=Transaction.Source.PLAID, import_match_status=Transaction.ImportMatchStatus.UNMATCHED)
        | (
            Q(source=Transaction.Source.ACTUAL)
            & Q(transfer_group__isnull=True)
            & Q(transfer_out__isnull=True)
            & Q(transfer_in__isnull=True)
            & ~Q(import_match_status=Transaction.ImportMatchStatus.DUPLICATE)
        )
    ).exclude(plaid_transaction_id__isnull=True).exclude(plaid_transaction_id="")
    for imp in qs.iterator(chunk_size=200):
        if is_import_date_locked(imp.account, imp.date):
            continue
        _safe_match_imported_transaction(imp)


def _create_plaid_sync_transaction(
    *,
    account_pk: int,
    pid: str,
    defaults: dict[str, Any],
) -> Transaction | None:
    """
    Insert a new Plaid row from /transactions/sync — or merge onto a manual twin.

    Older closed history is not imported again. A recent bank id is kept even when
    its date is on or before the last reconcile, unless that post is already reconciled.
    Returns None when the import is blocked (caller must not count it as added).

    Before creating a second ledger row, try high-confidence manual actual matching
    (same account/amount/direction, date ±2 days, fuzzy merchant). A unique hit updates
    the existing manual row in place; ambiguous candidates still create the import and
    attach MatchSuggestion rows for review.
    """
    from transactions.services.import_matching import (
        find_manual_match_for_import,
        merge_manual_transaction_with_import,
        suggest_manual_matches_for_new_import,
        try_merge_incoming_plaid_into_manual,
    )

    account = Account.objects.filter(pk=account_pk).first()
    txn_date = defaults["date"]
    if account and plaid_import_blocked_by_reconcile(
        account,
        txn_date,
        amount=defaults["amount"],
        payee=defaults.get("payee") or "",
        imported_description=defaults.get("imported_description") or "",
        plaid_transaction_id=pid,
    ):
        logger.info(
            "Skipping new Plaid import %s on %s for account %s — reconciled through %s",
            pid,
            txn_date,
            account_pk,
            import_locked_through_date(account),
        )
        return None

    merged = try_merge_incoming_plaid_into_manual(
        account_pk=account_pk, pid=pid, defaults=defaults
    )
    if merged is not None:
        return merged

    if bank_movement_already_on_ledger(
        account_id=account_pk,
        txn_date=defaults["date"],
        amount=defaults["amount"],
        payee=defaults.get("payee") or "",
        imported_description=defaults.get("imported_description") or "",
    ):
        defaults = {**defaults, "import_match_status": Transaction.ImportMatchStatus.DUPLICATE}
    created = Transaction.objects.create(plaid_transaction_id=pid, **defaults)
    if created.import_match_status != Transaction.ImportMatchStatus.DUPLICATE:
        # Ambiguous manual candidates → suggestions; otherwise rule/transfer matching.
        decision = find_manual_match_for_import(created)
        if decision.action == "suggest":
            suggest_manual_matches_for_new_import(created)
        elif decision.action == "merge" and decision.manual is not None:
            # Race: unique candidate appeared after the pre-create check.
            return merge_manual_transaction_with_import(decision.manual, created)
        else:
            _safe_match_imported_transaction(created)
    return created


def backfill_missing_plaid_imports(plaid_item: PlaidItem) -> dict[str, int]:
    """
    Create Plaid rows that exist at Plaid but are missing locally.

    Only imports dated after the account's last reconciled period end — closed periods
    are a hard cutoff.
    """
    client = get_plaid_client()
    access_token = decrypt_plaid_access_token(plaid_item.access_token_cipher)
    id_to_account_pk: dict[str, int] = {}
    for la in plaid_item.linked_accounts.select_related("account"):
        if la.account.allows_plaid_sync():
            id_to_account_pk[str(la.plaid_account_id)] = la.account_id

    added = 0
    cursor = ""
    while True:
        kwargs: dict[str, Any] = {"access_token": access_token, "count": 500}
        if cursor:
            kwargs["cursor"] = cursor
        resp = client.transactions_sync(TransactionsSyncRequest(**kwargs))
        data = resp.to_dict()
        for txn in list(data.get("added") or []) + list(data.get("modified") or []):
            if not isinstance(txn, dict):
                continue
            plaid_account_id = txn.get("account_id")
            aid_key = str(plaid_account_id)
            account_pk = id_to_account_pk.get(aid_key) if plaid_account_id else None
            if account_pk is None:
                continue
            defaults = _plaid_txn_to_defaults(txn, account_pk)
            if not defaults:
                continue
            pid = defaults.pop("plaid_transaction_id")
            if Transaction.objects.filter(plaid_transaction_id=pid).exists():
                continue
            created = _create_plaid_sync_transaction(
                account_pk=account_pk, pid=pid, defaults=defaults
            )
            if created is None:
                continue
            added += 1
        cursor = data.get("next_cursor") or ""
        if not data.get("has_more"):
            break
    return {"backfill_added": added}


def _apply_plaid_defaults_to_existing(existing: Transaction, defaults: dict[str, Any]) -> None:
    """
    Apply Plaid /transactions/sync fields to a row we already store.

    If this import is already linked to a planned row (TransactionMatch), do not reset
    ``import_match_status`` to UNMATCHED — Plaid sends ``modified`` often and defaults would
    otherwise clear MATCHED metadata on every sync.

    When the surviving row is a manual that absorbed a Plaid id, preserve user category,
    tags, memo, and source — only refresh bank identity / description fields.
    """
    to_apply = dict(defaults)
    if TransactionMatch.objects.filter(imported_transaction_id=existing.pk).exists():
        to_apply.pop("import_match_status", None)
    if existing.source in (Transaction.Source.ACTUAL, Transaction.Source.ONE_TIME):
        # Manual absorbed import — never flip source back to PLAID or wipe user metadata.
        for key in (
            "source",
            "category_id",
            "category",
            "tags",
            "memo",
            "reconciled",
            "reconciled_at",
            "reconciliation_id",
            "reconciliation",
            "status",
            "import_match_status",
        ):
            to_apply.pop(key, None)
        # Keep intentionally short user payee; still refresh imported_description / dates.
        user_payee = (existing.payee or "").strip()
        if user_payee and len(user_payee) < 28 and "POS DEBIT" not in user_payee.upper():
            to_apply.pop("payee", None)
    for key, val in to_apply.items():
        setattr(existing, key, val)


# Production OAuth return used when PLAID_REDIRECT_URI and FRONTEND_ORIGIN are unset.
DEFAULT_PRODUCTION_PLAID_REDIRECT_URI = "https://flowsight360.com/plaid/oauth-return"


def _link_redirect_uri() -> str | None:
    """
    Server default from PLAID_REDIRECT_URI. Used when the link-token request omits redirect_uri.
    When the browser sends redirect_uri, that value wins (see resolve_plaid_link_redirect_uri).
    """
    raw = _clean_cred(os.environ.get("PLAID_REDIRECT_URI"))
    if raw:
        return normalize_browser_plaid_redirect_uri(raw)
    from django.conf import settings as django_settings

    origin = (getattr(django_settings, "FRONTEND_ORIGIN", "") or "").strip().rstrip("/")
    if origin:
        try:
            return normalize_browser_plaid_redirect_uri(f"{origin}/plaid/oauth-return")
        except RuntimeError:
            pass
    if plaid_api_env() == "production":
        return DEFAULT_PRODUCTION_PLAID_REDIRECT_URI
    return None


def _redirect_uri_host_variants(uri: str) -> list[str]:
    """Apex and www must both be tried — Plaid allowlists are exact-match."""
    primary = normalize_browser_plaid_redirect_uri(uri)
    parsed = urlparse(primary)
    host = (parsed.hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1"):
        return [primary]
    alt_host = host[4:] if host.startswith("www.") else f"www.{host}"
    netloc = alt_host
    if parsed.port:
        netloc = f"{alt_host}:{parsed.port}"
    alternate = urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
    if alternate == primary:
        return [primary]
    return [primary, alternate]


def _link_token_redirect_candidates(client_resolved: str | None) -> list[str | None]:
    """Client URI (apex/www) then server PLAID_REDIRECT_URI variants if different."""
    ordered: list[str] = []
    if client_resolved:
        for uri in _redirect_uri_host_variants(client_resolved):
            if uri not in ordered:
                ordered.append(uri)
    server = _link_redirect_uri()
    if server:
        for uri in _redirect_uri_host_variants(server):
            if uri not in ordered:
                ordered.append(uri)
    if ordered:
        return ordered
    return [None]


def _plaid_rejected_redirect_uri(exc: ApiException) -> bool:
    raw_body = exc.body
    if isinstance(raw_body, (bytes, bytearray)):
        raw_body = raw_body.decode("utf-8", errors="replace")
    if not isinstance(raw_body, str) or not raw_body.strip():
        return False
    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError:
        return "redirect_uri" in raw_body.lower()
    code = str(parsed.get("error_code") or "")
    msg = str(parsed.get("error_message") or "").lower()
    return code == "INVALID_FIELD" and ("redirect_uri" in msg or "redirect uri" in msg)


def normalize_browser_plaid_redirect_uri(raw: str) -> str:
    """
    redirect_uri sent from the web app (current tunnel or localhost).
    Path must be /plaid/oauth-return (recommended), /accounts, or legacy /transactions; no query string.
    """
    s = (raw or "").strip()
    if not s:
        raise RuntimeError("redirect_uri is empty.")
    if "?" in s or "#" in s:
        raise RuntimeError("redirect_uri must not include ? or #.")
    if len(s) > 512:
        raise RuntimeError("redirect_uri is too long.")
    p = urlparse(s)
    if p.scheme not in ("http", "https"):
        raise RuntimeError("redirect_uri must use http:// or https://.")
    if not p.netloc:
        raise RuntimeError("redirect_uri is missing a host.")
    host = (p.hostname or "").lower()
    path = (p.path or "").rstrip("/") or "/"
    if path not in ("/accounts", "/transactions", "/plaid/oauth-return"):
        raise RuntimeError(
            "redirect_uri path must be /plaid/oauth-return (recommended), /accounts, or legacy /transactions. "
            "Example: https://your-frontend.example/plaid/oauth-return"
        )
    env = plaid_api_env()
    if p.scheme == "http":
        if env != "sandbox" or host not in ("localhost", "127.0.0.1"):
            raise RuntimeError(
                "redirect_uri may use http:// only for localhost or 127.0.0.1 when PLAID_ENV=sandbox."
            )
    return urlunparse((p.scheme.lower(), p.netloc, path, "", "", ""))


def resolve_plaid_link_redirect_uri(client_supplied: str | None) -> str | None:
    """Prefer browser-supplied redirect (tunnel / prod origin); else PLAID_REDIRECT_URI env."""
    s = (client_supplied or "").strip()
    if s:
        return normalize_browser_plaid_redirect_uri(s)
    return _link_redirect_uri()

# Posted date vs manual entry date often differ by a few days (authorization vs settlement).
MANUAL_MERGE_DATE_WINDOW_DAYS = 5


def _phone_from_env() -> str | None:
    """Optional PLAID_LINK_USER_PHONE in .env for server-wide testing defaults."""
    raw = _clean_cred(os.environ.get("PLAID_LINK_USER_PHONE"))
    return normalize_to_e164(raw) if raw else None


def _map_account_type(plaid_type: str | None, subtype: str | None) -> str:
    t = (plaid_type or "").lower()
    st = (subtype or "").lower()
    if t == "credit":
        return Account.AccountType.CREDIT
    if t == "depository":
        if st == "savings":
            return Account.AccountType.SAVINGS
        return Account.AccountType.CHECKING
    if t == "investment" or t == "brokerage":
        return Account.AccountType.INVESTMENT
    if t == "loan":
        return Account.AccountType.OTHER
    return Account.AccountType.OTHER


def create_link_token(
    *,
    client_user_id: str,
    phone_number: str | None = None,
    email_address: str | None = None,
    link_redirect_uri: str | None = None,
    android_package_name: str | None = None,
    access_token: str | None = None,
) -> str:
    """
    Prefills Link ``user`` with phone/email when provided — improves SMS MFA eligibility vs typing in iframe.
    Order: explicit ``phone_number`` → PLAID_LINK_USER_PHONE env fallback.

    ``link_redirect_uri``: from the web client (``VITE_PLAID_REDIRECT_URI`` or origin + ``/plaid/oauth-return``)
    work without editing server env. Must still be allowlisted in the Plaid Dashboard.

    When ``access_token`` is set, Link runs in update mode (no required products) and may
    request additional consent for Liabilities when that product is enabled.
    """
    from django.conf import settings as django_settings

    from .liabilities import liabilities_enabled

    client = get_plaid_client()
    phone = (phone_number or "").strip() or None
    if not phone:
        phone = _phone_from_env()
    email = (email_address or "").strip() or None

    user_kw: dict[str, Any] = {"client_user_id": client_user_id}
    if phone:
        user_kw["phone_number"] = phone
    if email:
        user_kw["email_address"] = email
    redirect_uri = resolve_plaid_link_redirect_uri(link_redirect_uri)
    req_kw: dict[str, Any] = dict(
        client_name="FlowSight",
        language="en",
        country_codes=[CountryCode("US")],
        user=LinkTokenCreateRequestUser(**user_kw),
    )
    if access_token:
        req_kw["access_token"] = access_token
        if liabilities_enabled():
            req_kw["additional_consented_products"] = [Products("liabilities")]
    else:
        req_kw["products"] = [Products("transactions")]
        if liabilities_enabled():
            req_kw["required_if_supported_products"] = [Products("liabilities")]
    webhook_url = (getattr(django_settings, "PLAID_WEBHOOK_URL", "") or "").strip()
    if webhook_url:
        req_kw["webhook"] = webhook_url
    package = (android_package_name or "").strip()
    if package:
        # Android / RN Android: Plaid rejects redirect_uri when android_package_name is set.
        req_kw["android_package_name"] = package
        redirect_uri = None
    candidates: list[str | None] = [None]
    if not package:
        candidates = _link_token_redirect_candidates(redirect_uri)
    last_exc: ApiException | None = None
    for candidate in candidates:
        attempt_kw = dict(req_kw)
        if candidate:
            attempt_kw["redirect_uri"] = candidate
        try:
            req = LinkTokenCreateRequest(**attempt_kw)
            resp = client.link_token_create(req)
            return resp.link_token
        except ApiException as exc:
            last_exc = exc
            if candidate is None or not _plaid_rejected_redirect_uri(exc):
                raise
            logger.info("Plaid rejected redirect_uri %s; trying host variant", candidate)
    assert last_exc is not None
    raise last_exc


def _normalize_plaid_mask(mask: str | None) -> str:
    if not mask:
        return ""
    digits = "".join(c for c in str(mask) if c.isdigit())
    return digits[-4:] if len(digits) >= 4 else digits


def find_manual_account_for_plaid(
    household_id: int,
    *,
    account_type: str,
    plaid_mask: str,
    institution_name: str,
) -> Account | None:
    """
    Prefer linking Plaid to an existing manual Account when **last_four + account_type** match.
    Names are intentionally ignored — users label accounts freely.
    If multiple rows share the same last four, institution string is used to narrow (still fuzzy).
    """
    norm = _normalize_plaid_mask(plaid_mask)
    if len(norm) != 4:
        return None

    # Include accounts already linked to Plaid — re-link must reuse the same row, not create duplicates.
    qs = Account.objects.plaid_linkable().filter(
        household_id=household_id,
        account_type=account_type,
        last_four=norm,
    ).order_by("id")
    count = qs.count()
    if count == 0:
        return None
    if count == 1:
        return qs.first()

    needle = (institution_name or "").strip().lower()
    if needle:
        for acct in qs:
            hay = (acct.institution or "").strip().lower()
            if hay and (hay == needle or needle in hay or hay in needle):
                return acct
    return qs.first()


def _detach_stale_plaid_link(acct: Account, *, for_item: PlaidItem) -> None:
    """Remove an account's Plaid mapping when re-attaching to a new Item."""
    try:
        la = acct.plaid_link
    except PlaidLinkedAccount.DoesNotExist:
        return
    if la.item_id == for_item.pk:
        return
    old_item = la.item
    la.delete()
    if not old_item.linked_accounts.exists():
        remove_plaid_item_from_plaid(old_item)
        old_item.delete()


def exchange_public_token(
    *,
    public_token: str,
    household_id: int,
) -> PlaidItem:
    """
    Exchange a Link public_token for an access token, persist the Item, and attach Plaid accounts.

    For each Plaid account: reuse an existing household Account when **account type + last four digits**
    match (see Account.last_four). Otherwise create a new Account. Names are never used for matching.
    """
    client = get_plaid_client()
    ex = client.item_public_token_exchange(ItemPublicTokenExchangeRequest(public_token=public_token))
    access_token = ex.access_token
    item_id = ex.item_id

    ag = client.accounts_get(AccountsGetRequest(access_token=access_token))
    agd = ag.to_dict()
    item_info = (agd.get("item") or {}) if isinstance(agd.get("item"), dict) else {}
    institution_id = item_info.get("institution_id") or ""
    institution_name = item_info.get("institution_name") or ""

    accounts = agd.get("accounts") or []

    with db_transaction.atomic():
        plaid_item = PlaidItem.objects.create(
            household_id=household_id,
            item_id=item_id,
            access_token_cipher=encrypt_secret(access_token),
            institution_id=institution_id or "",
            institution_name=institution_name or "",
        )
        max_pos = (
            Account.objects.filter(household_id=household_id).aggregate(m=Max("position")).get("m") or 0
        )
        pos = int(max_pos)
        prefix = institution_name or "Bank"
        for acc in accounts:
            aid = acc.get("account_id")
            name = (acc.get("name") or "Account").strip()
            official = (acc.get("official_name") or "").strip()
            core = official or name
            inst = (institution_name or "").strip() or prefix
            if inst and core.lower().startswith(inst.lower()):
                label = core[:255]
            elif inst:
                label = f"{inst} · {core}"[:255]
            else:
                label = core[:255]
            acct_type = _map_account_type(acc.get("type"), acc.get("subtype"))
            mask = str(acc.get("mask") or "").strip()[:16]

            matched = find_manual_account_for_plaid(
                household_id,
                account_type=acct_type,
                plaid_mask=mask,
                institution_name=institution_name or "",
            )
            if matched:
                acct = matched
                _detach_stale_plaid_link(acct, for_item=plaid_item)
                if not (acct.institution or "").strip() and institution_name:
                    acct.institution = institution_name[:255]
                    acct.save(update_fields=["institution", "updated_at"])
                lf = _normalize_plaid_mask(mask)
                if lf and len(lf) == 4 and not (acct.last_four or "").strip():
                    acct.last_four = lf
                    acct.save(update_fields=["last_four", "updated_at"])
            else:
                pos += 1
                lf_new = _normalize_plaid_mask(mask)
                create_kw = dict(
                    household_id=household_id,
                    account_type=acct_type,
                    name=label[:255],
                    institution=institution_name[:255] if institution_name else prefix[:255],
                    position=pos,
                    last_four=lf_new if len(lf_new) == 4 else "",
                )
                if acct_type == Account.AccountType.CREDIT:
                    create_kw["minimum_payment_mode"] = Account.MinimumPaymentMode.AUTOMATIC
                acct = Account.objects.create(**create_kw)
            PlaidLinkedAccount.objects.create(
                item=plaid_item,
                plaid_account_id=str(aid),
                mask=mask,
                account=acct,
            )
            if acct.status == Account.Status.ACTIVE and not acct.plaid_sync_enabled:
                acct.plaid_sync_enabled = True
                acct.save(update_fields=["plaid_sync_enabled", "updated_at"])

    from .liabilities import maybe_sync_credit_card_liabilities_for_item

    maybe_sync_credit_card_liabilities_for_item(plaid_item, force=True)
    return plaid_item


def _plaid_txn_to_defaults(txn: dict[str, Any], account_pk: int) -> dict[str, Any] | None:
    plaid_id = txn.get("transaction_id")
    if not plaid_id:
        return None
    raw_amt = txn.get("amount")
    if raw_amt is None:
        return None
    our_amount = -Decimal(str(raw_amt))
    if our_amount == 0:
        return None
    is_pending = bool(txn.get("pending"))
    payee = (txn.get("merchant_name") or txn.get("name") or "").strip() or "Unknown"
    memo = ""
    if isinstance(txn.get("original_description"), str):
        memo = txn["original_description"].strip()
    if not memo and isinstance(txn.get("name"), str) and txn.get("name") != payee:
        memo = txn["name"].strip()
    date_s = txn.get("date") or txn.get("authorized_date")
    if not date_s:
        return None
    if isinstance(date_s, date):
        d = date_s
    else:
        parts = str(date_s).split("-")
        if len(parts) != 3:
            return None
        d = date(int(parts[0]), int(parts[1]), int(parts[2]))
    raw_name = (txn.get("name") or "").strip()
    np = normalize_description(f"{payee} {raw_name}")
    pending_link = txn.get("pending_transaction_id")
    pending_transaction_id = str(pending_link).strip() if pending_link else ""
    defaults = {
        "plaid_transaction_id": str(plaid_id),
        "account_id": account_pk,
        "date": d,
        "posted_date": None if is_pending else d,
        "payee": payee[:255],
        "memo": (memo or "")[:2000],
        "imported_description": (raw_name or memo or "")[:2000],
        "normalized_payee": np[:512],
        "amount": our_amount,
        "source": Transaction.Source.PLAID,
        "cleared": not is_pending,
        "status": (
            Transaction.Status.PLANNED if is_pending else Transaction.Status.CLEARED
        ),
        "import_match_status": Transaction.ImportMatchStatus.UNMATCHED,
        "transaction_type": Transaction.TransactionType.OTHER,
        "is_pending": is_pending,
        "pending_transaction_id": pending_transaction_id[:128] if pending_transaction_id else None,
    }
    acct = Account.objects.filter(pk=account_pk).first()
    if acct and acct.is_credit_card():
        defaults["transaction_type"] = classify_plaid_credit_card_type(
            our_amount, payee, memo
        )
    return defaults


def reconcile_linked_account_ids_with_plaid(plaid_item: PlaidItem, client, access_token: str) -> None:
    """
    Align stored plaid_account_id / mask with Plaid's current accounts/get response.

    Some institutions rotate account_id strings; transactions/sync then fails with errors like
    "no valid accounts were found for this item" until IDs match again.
    """
    try:
        ag = client.accounts_get(AccountsGetRequest(access_token=access_token)).to_dict()
    except ApiException:
        return
    remote_accounts = [a for a in (ag.get("accounts") or []) if isinstance(a, dict)]
    remote_ids = {str(a.get("account_id")) for a in remote_accounts if a.get("account_id")}

    for la in plaid_item.linked_accounts.select_related("account"):
        cur = str(la.plaid_account_id)
        if cur in remote_ids:
            for rad in remote_accounts:
                if str(rad.get("account_id")) == cur:
                    rm = str(rad.get("mask") or "").strip()[:16]
                    if rm and rm != (la.mask or ""):
                        la.mask = rm
                        la.save(update_fields=["mask"])
                    break
            continue

        mask = (la.mask or "").strip()
        want_type = la.account.account_type
        for rad in remote_accounts:
            rm = str(rad.get("mask") or "").strip()
            if mask and rm != mask:
                continue
            if _map_account_type(rad.get("type"), rad.get("subtype")) != want_type:
                continue
            new_id = str(rad.get("account_id") or "")
            if not new_id:
                continue
            la.plaid_account_id = new_id
            if rm:
                la.mask = rm[:16]
            la.save(update_fields=["plaid_account_id", "mask"])
            remote_ids.add(new_id)
            break


def _delete_unreconciled_for_plaid_removed(
    tid: str,
    *,
    account_ids: list[int] | None = None,
) -> bool:
    """
    Plaid ``removed`` means the bank no longer has this transaction_id — typically a
    pending hold that dropped without posting, or a voided/cancelled posting.

    Unreconciled local rows are deleted. Reconciled rows stay (already on a closed statement).
    """
    from transactions.services.posting import delete_transaction_respecting_partner_ledger

    qs = Transaction.objects.filter(plaid_transaction_id=str(tid))
    if account_ids is not None:
        qs = qs.filter(account_id__in=account_ids)
    local = qs.first()
    if local is None:
        return False
    if local.reconciled:
        logger.info(
            "Plaid removed txn id=%s — keeping reconciled local row",
            tid,
        )
        return False
    logger.info(
        "Plaid removed txn id=%s — deleting unreconciled local row (dropped hold or void)",
        tid,
    )
    delete_transaction_respecting_partner_ledger(local)
    return True


def sync_transactions_for_item(plaid_item: PlaidItem, *, liabilities_force: bool = False) -> dict[str, int]:
    """
    Ask Plaid to refresh transaction data when supported, then run /transactions/sync
    until caught up. If nothing changes on the first pass (common right after linking),
    waits briefly and syncs again — refresh is sometimes asynchronous.
    """
    skipped_accounts = 0
    client = get_plaid_client()
    access_token = decrypt_plaid_access_token(plaid_item.access_token_cipher)

    reconcile_linked_account_ids_with_plaid(plaid_item, client, access_token)

    try:
        client.transactions_refresh(TransactionsRefreshRequest(access_token=access_token))
    except ApiException:
        pass

    def run_sync_pages() -> dict[str, int]:
        nonlocal skipped_accounts
        plaid_item.refresh_from_db(fields=["transactions_cursor"])
        cursor = plaid_item.transactions_cursor or None
        added = modified = removed = 0
        id_to_account_pk = {}
        account_by_pk: dict[int, Account] = {}
        for la in plaid_item.linked_accounts.select_related("account"):
            acct = la.account
            if acct.allows_plaid_sync():
                id_to_account_pk[str(la.plaid_account_id)] = la.account_id
                account_by_pk[la.account_id] = acct
            else:
                skipped_accounts += 1

        skipped_reconciled_period = 0

        while True:
            kwargs: dict[str, Any] = {"access_token": access_token, "count": 500}
            if cursor:
                kwargs["cursor"] = cursor
            resp = client.transactions_sync(TransactionsSyncRequest(**kwargs))
            data = resp.to_dict()
            next_cursor = data.get("next_cursor") or ""
            has_more = bool(data.get("has_more"))

            for txn in data.get("removed") or []:
                tid = txn.get("transaction_id") if isinstance(txn, dict) else None
                if not tid:
                    continue
                if _delete_unreconciled_for_plaid_removed(
                    str(tid),
                    account_ids=list(account_by_pk.keys()),
                ):
                    removed += 1

            for txn in list(data.get("added") or []) + list(data.get("modified") or []):
                if not isinstance(txn, dict):
                    continue
                plaid_account_id = txn.get("account_id")
                aid_key = str(plaid_account_id)
                account_pk = id_to_account_pk.get(aid_key) if plaid_account_id else None
                if account_pk is None:
                    continue
                defaults = _plaid_txn_to_defaults(txn, account_pk)
                if not defaults:
                    continue
                pid = defaults.pop("plaid_transaction_id")
                account = account_by_pk.get(account_pk)
                pending_link = (defaults.get("pending_transaction_id") or "").strip()

                # Posted txn that replaces a prior pending import — update in place.
                if pending_link and not defaults.get("is_pending"):
                    from transactions.services.import_matching import resolve_pending_to_posted

                    converted = resolve_pending_to_posted(
                        account_pk=account_pk,
                        posted_pid=pid,
                        pending_pid=pending_link,
                        defaults=defaults,
                    )
                    if converted is not None:
                        modified += 1
                        if converted.source == Transaction.Source.PLAID:
                            _safe_match_imported_transaction(converted)
                        continue

                existing = Transaction.objects.filter(plaid_transaction_id=pid).first()
                if existing:
                    if (
                        account
                        and is_import_date_locked(account, defaults["date"])
                        and not is_recent_import_date(defaults["date"])
                    ):
                        skipped_reconciled_period += 1
                        logger.info(
                            "Skipping Plaid modify %s on %s for account %s — reconciled through %s",
                            pid,
                            defaults["date"],
                            account_pk,
                            import_locked_through_date(account),
                        )
                        continue
                    _apply_plaid_defaults_to_existing(existing, defaults)
                    existing.save()
                    modified += 1
                    _safe_match_imported_transaction(existing)
                    continue

                # Closed history stays out. Recent ids still import — see plaid_import_blocked_by_reconcile.
                if account and plaid_import_blocked_by_reconcile(
                    account,
                    defaults["date"],
                    amount=defaults["amount"],
                    payee=defaults.get("payee") or "",
                    imported_description=defaults.get("imported_description") or "",
                    plaid_transaction_id=pid,
                ):
                    skipped_reconciled_period += 1
                    logger.info(
                        "Skipping new Plaid import %s on %s for account %s — reconciled through %s",
                        pid,
                        defaults["date"],
                        account_pk,
                        import_locked_through_date(account),
                    )
                    continue
                created = _create_plaid_sync_transaction(
                    account_pk=account_pk, pid=pid, defaults=defaults
                )
                if created is None:
                    skipped_reconciled_period += 1
                    continue
                added += 1

            cursor = next_cursor
            plaid_item.transactions_cursor = cursor or ""
            plaid_item.save(update_fields=["transactions_cursor", "updated_at"])

            if not has_more:
                break

        return {
            "added": added,
            "modified": modified,
            "removed": removed,
            "merged": 0,
            "skipped_reconciled_period": skipped_reconciled_period,
        }

    try:
        totals = run_sync_pages()
    except ApiException:
        reconcile_linked_account_ids_with_plaid(plaid_item, client, access_token)
        totals = run_sync_pages()

    if totals["added"] == totals["modified"] == totals["removed"] == 0:
        time.sleep(2)
        reconcile_linked_account_ids_with_plaid(plaid_item, client, access_token)
        extra = run_sync_pages()
        totals["added"] += extra["added"]
        totals["modified"] += extra["modified"]
        totals["removed"] += extra["removed"]
        totals["skipped_reconciled_period"] = totals.get("skipped_reconciled_period", 0) + extra.get(
            "skipped_reconciled_period", 0
        )

    try:
        backfill = backfill_missing_plaid_imports(plaid_item)
        totals.setdefault("backfill_added", 0)
        totals["backfill_added"] += int(backfill.get("backfill_added") or 0)
    except Exception:
        logger.exception("backfill_missing_plaid_imports failed for plaid_item pk=%s", plaid_item.pk)

    try:
        _rematch_unmatched_imports_for_plaid_item(plaid_item)
    except Exception:
        logger.exception("_rematch_unmatched_imports_for_plaid_item failed for plaid_item pk=%s", plaid_item.pk)

    try:
        account_pks = list(plaid_item.linked_accounts.values_list("account_id", flat=True))
        for aid in account_pks:
            from accounts.models import Account
            from transactions.services.reconciliation import sync_reconciled_ledger_integrity

            acc = Account.objects.filter(pk=aid).first()
            if acc is not None:
                sync_reconciled_ledger_integrity(acc)
            ensure_reconciled_plaid_ledger_visibility(account_id=aid)
            suppress_plaid_imports_in_locked_periods(account_id=aid)
            reconcile_orphan_matched_plaid_imports(account_id=aid)
            repair_invalid_transaction_matches(account_id=aid)
            repair_mismatched_import_links(account_id=aid)
            repair_orphan_absorbed_resync_matches(account_id=aid)
            repair_materialized_plaid_resync_duplicates(account_id=aid)
            release_excess_duplicate_plaid_imports(account_id=aid)
            from transactions.services.matching import (
                suppress_duplicate_plaid_imports_for_reconciled_transactions,
            )

            suppress_duplicate_plaid_imports_for_reconciled_transactions(account_id=aid)
            collapsed = collapse_materialized_actual_duplicates(account_id=aid)
            rematch_unmatched_manual_actuals(account_id=aid)
            materialized = materialize_unmatched_plaid_imports(account_id=aid)
            rematch_materialized_transfer_imports(account_id=aid)
            repair_transfer_leg_duplicates(account_ids=[aid])
            totals.setdefault("collapsed", 0)
            totals["collapsed"] += collapsed
            totals.setdefault("materialized", 0)
            totals["materialized"] += materialized
    except Exception:
        logger.exception("post-sync import repair failed for plaid_item pk=%s", plaid_item.pk)

    totals["skipped_sync_disabled_accounts"] = skipped_accounts
    plaid_item.last_sync_at = timezone.now()
    plaid_item.save(update_fields=["last_sync_at", "updated_at"])
    bump_timeline_cache_for_household(plaid_item.household_id)
    invalidate_financial_cache_for_household(plaid_item.household_id)
    from .liabilities import maybe_sync_credit_card_liabilities_for_item

    maybe_sync_credit_card_liabilities_for_item(plaid_item, force=liabilities_force)
    return totals


def disconnect_plaid_linked_account(linked_account: PlaidLinkedAccount) -> Account:
    """Remove Plaid mapping for one app account; keep the account and its transactions."""
    account = linked_account.account
    account.plaid_sync_enabled = False
    account.save(update_fields=["plaid_sync_enabled", "updated_at"])
    linked_account.delete()
    return account


def remove_plaid_item_from_plaid(plaid_item: PlaidItem) -> None:
    """Revoke the Item at Plaid (best effort)."""
    try:
        client = get_plaid_client()
        token = decrypt_plaid_access_token(plaid_item.access_token_cipher)
        client.item_remove(ItemRemoveRequest(access_token=token))
    except (ApiException, PlaidTokenDecryptError):
        pass
