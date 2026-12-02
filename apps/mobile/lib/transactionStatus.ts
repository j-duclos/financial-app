import type { Transaction, TimelineRow } from "@budget-app/shared";
import { isImportMatchStatusMatched } from "@budget-app/shared";
import type { FinancialTone } from "@/theme";

export type TransactionStatusIcon =
  | "reconciled"
  | "manual"
  | "rule"
  | "plaid"
  | "transfer"
  | "forecast";

export type StatusIconFields = {
  reconciled?: boolean | null;
  source?: string | null;
  txn_source?: string | null;
  rule_id?: number | null;
  plaid_transaction_id?: string | null;
  import_match_status?: string | null;
  transaction_id?: number | null;
  status?: string | null;
  type?: string | null;
  category_name?: string | null;
  linked_transaction_id?: number | null;
  transfer_to_account?: unknown;
};

export function isBankImportedTransaction(txn: {
  plaid_transaction_id?: string | null;
  source?: string | null;
}): boolean {
  if ((txn.plaid_transaction_id ?? "").trim()) return true;
  return (txn.source ?? "").toUpperCase() === "PLAID";
}

/** Manual / scheduled rows may be deleted; bank imports and reconciled rows may not. */
export function canDeleteTransaction(txn: {
  reconciled?: boolean;
  plaid_transaction_id?: string | null;
  source?: string | null;
}): boolean {
  if (txn.reconciled) return false;
  if (isBankImportedTransaction(txn)) return false;
  return true;
}

/**
 * Category is metadata — allowed on imports. Reconciled rows lock category
 * (appears on reconciliation history).
 */
export function canChangeTransactionCategory(txn: { reconciled?: boolean }): boolean {
  return !txn.reconciled;
}

export function isTransferTransaction(txn: Transaction): boolean {
  if (txn.transfer_to_account != null || txn.linked_transaction_id != null) return true;
  const cat = txn.category?.name ?? "";
  return cat === "Transfer" || cat === "Bank Transfer" || cat === "Credit Card Payment";
}

export function transactionEditLockMessage(
  txn: {
    reconciled?: boolean;
    plaid_transaction_id?: string | null;
    source?: string | null;
  },
  accountName?: string | null
): string | null {
  if (txn.reconciled) {
    return "Reconciled transaction. Financial fields are locked.";
  }
  if (isBankImportedTransaction(txn)) {
    const from = accountName?.trim()
      ? `Imported from ${accountName.trim()}`
      : "Imported from your bank";
    return `${from}. Amount and posted date are controlled by your bank.`;
  }
  return null;
}

function isTransferFields(input: StatusIconFields): boolean {
  if (input.transfer_to_account != null || input.linked_transaction_id != null) return true;
  const cat = input.category_name ?? "";
  if (cat === "Transfer" || cat === "Bank Transfer" || cat === "Credit Card Payment") return true;
  return (input.type ?? "").toLowerCase().includes("transfer");
}

export function resolveStatusIconsFromFields(input: StatusIconFields): TransactionStatusIcon[] {
  const icons: TransactionStatusIcon[] = [];
  if (input.reconciled) icons.push("reconciled");

  const txnSrc = (input.source ?? "").toLowerCase();
  const ledgerSrc = (input.txn_source ?? "").toLowerCase();
  const importMatched = (input.import_match_status ?? "").toLowerCase() === "matched";
  const fromPlaid = Boolean((input.plaid_transaction_id ?? "").trim());

  if (txnSrc === "interest" || ledgerSrc === "interest") {
    return icons;
  }

  if (txnSrc === "plaid" || ledgerSrc === "plaid" || importMatched || fromPlaid) {
    icons.push("plaid");
  } else if (
    input.rule_id != null ||
    txnSrc === "rule" ||
    txnSrc === "one_time" ||
    ledgerSrc === "rule"
  ) {
    icons.push("rule");
  } else if (isTransferFields(input)) {
    icons.push("transfer");
  } else {
    icons.push("manual");
  }

  return icons;
}

export function resolveTransactionStatusIcons(
  txn: Transaction,
  timelineRow?: TimelineRow | null
): TransactionStatusIcon[] {
  return resolveStatusIconsFromFields({
    reconciled: txn.reconciled || timelineRow?.reconciled,
    source: txn.source,
    txn_source: timelineRow?.txn_source ?? timelineRow?.source,
    rule_id: txn.rule_id ?? timelineRow?.rule_id,
    plaid_transaction_id: txn.plaid_transaction_id ?? timelineRow?.plaid_transaction_id,
    import_match_status: txn.import_match_status ?? timelineRow?.import_match_status,
    transaction_id: txn.id ?? timelineRow?.transaction_id,
    status: txn.status ?? timelineRow?.status,
    type: timelineRow?.type,
    category_name: txn.category?.name ?? timelineRow?.category_name,
    linked_transaction_id: txn.linked_transaction_id,
    transfer_to_account: txn.transfer_to_account,
  });
}

export function resolveRowStatusIcons(
  txn?: Transaction | null,
  timelineRow?: TimelineRow | null
): TransactionStatusIcon[] {
  if (txn) return resolveTransactionStatusIcons(txn, timelineRow);
  if (!timelineRow) return [];
  return resolveStatusIconsFromFields({
    reconciled: timelineRow.reconciled,
    source: timelineRow.source,
    txn_source: timelineRow.txn_source,
    rule_id: timelineRow.rule_id,
    plaid_transaction_id: timelineRow.plaid_transaction_id,
    import_match_status: timelineRow.import_match_status,
    transaction_id: timelineRow.transaction_id,
    status: timelineRow.status,
    type: timelineRow.type,
    category_name: timelineRow.category_name,
  });
}

export const STATUS_ICON_LABELS: Record<TransactionStatusIcon, string> = {
  reconciled: "Reconciled",
  manual: "Manual",
  rule: "Scheduled",
  plaid: "Imported",
  transfer: "Transfer",
  forecast: "Forecast",
};

export type TransactionDetailBadge = {
  key: string;
  label: string;
  tone: FinancialTone;
};

/**
 * Compact detail chips. Origin belongs on the Source row — do not also chip
 * Imported / Scheduled / Manual. Pending here means bank settlement only.
 */
export function resolveTransactionDetailBadges(
  txn: Transaction,
  today: string
): TransactionDetailBadge[] {
  const badges: TransactionDetailBadge[] = [];
  const status = (txn.status ?? "").toUpperCase();
  const isPlanned = status === "PLANNED";
  const isBank = isBankImportedTransaction(txn);
  const matched = isImportMatchStatusMatched(txn.import_match_status);
  const isFutureDate = txn.date > today;
  const src = (txn.source ?? "").toUpperCase();

  if (isTransferTransaction(txn)) {
    badges.push({ key: "transfer", label: "Transfer", tone: "neutral" });
  }

  if (matched) {
    badges.push({ key: "matched", label: "Matched", tone: "positive" });
  }

  if (isPlanned) {
    if (isFutureDate) {
      if (src === "RULE" || txn.rule_id != null) {
        badges.push({ key: "forecast", label: "Forecast", tone: "neutral" });
      } else {
        badges.push({ key: "future", label: "Future", tone: "neutral" });
      }
    }
  } else if (isBank) {
    if (txn.cleared) {
      badges.push({ key: "cleared", label: "Cleared", tone: "positive" });
    } else {
      badges.push({ key: "pending", label: "Pending", tone: "warning" });
    }
  }

  if (txn.reconciled) {
    badges.push({ key: "reconciled", label: "Reconciled", tone: "neutral" });
  }

  return badges;
}
