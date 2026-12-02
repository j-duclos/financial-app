import { useMemo, useRef, useEffect } from "react";
import { formatCurrency } from "@budget-app/shared";
import TransactionRow, {
  canSelectTransactionForReview,
  timelineRowToData,
  transactionToData,
} from "./TransactionRow";
import {
  COLLAPSED_LEDGER_ROWS,
  LEDGER_SECTION_SURFACE,
  LEDGER_TABLE_GRID,
  LedgerColumnHeader,
  LedgerSectionHeader,
} from "./ledgerTableLayout";
import { creditBalanceColorClass, canEditLedgerTimelineRow, shouldHighlightUnmatchedScheduledRow, type LedgerRow } from "./transactionsLedgerUtils";
import { unmatchedScheduleRowClasses, UNMATCHED_SCHEDULE_ROW_TITLE } from "./forecastRowSeverity";
import { isBankImportedTransaction } from "./transactionStatusUtils";
import type { TimelineRow } from "@budget-app/shared";
import { sliceIdsByAnchor } from "../../lib/shiftClickSelection";
export const PAST_SCROLL_MIN_ROWS = COLLAPSED_LEDGER_ROWS;

const ROW_REM = 2.5;
const compactScrollHeight = `${COLLAPSED_LEDGER_ROWS * ROW_REM}rem`;

type Props = {
  start: LedgerRow | null;
  past: LedgerRow[];
  /** Full account timeline — used to detect unmatched scheduled rows vs later imports. */
  accountTimeline: TimelineRow[];
  /** Unfiltered past row count (for "X of Y" when filters are active). */
  totalUnfilteredCount?: number;
  currency: string;
  isCredit: boolean;
  /** Full-height scroll panel */
  expanded: boolean;
  /** Forecast is open — show header only */
  minimized: boolean;
  onToggleExpanded: () => void;
  /** Older history pages not yet fetched (lazy pagination). */
  hasMoreHistory?: boolean;
  isLoadingMoreHistory?: boolean;
  onLoadMoreHistory?: () => void;
  accountId: number | "";
  onEditRow: (row: import("@budget-app/shared").TimelineRow) => void;
  onEditTransaction: (txn: import("@budget-app/shared").Transaction) => void;
  onDuplicateById: (transactionId: number) => void;
  onDuplicate: (txn: import("@budget-app/shared").Transaction) => void;
  onDeleteRow: (row: import("@budget-app/shared").TimelineRow) => void;
  onDelete: (transactionId: number, label: string) => void;
  deletePending: boolean;
  selectedIds: Set<number>;
  onToggleSelected: (transactionId: number, selected: boolean) => void;
  onSetSelectedIds: (ids: number[], selected: boolean) => void;
};

export default function PastSection({
  start,
  past,
  accountTimeline,
  totalUnfilteredCount,
  currency,
  isCredit,
  expanded,
  minimized,
  onToggleExpanded,
  hasMoreHistory = false,
  isLoadingMoreHistory = false,
  onLoadMoreHistory,
  accountId,
  onEditRow,
  onEditTransaction,
  onDuplicateById,
  onDuplicate,
  onDeleteRow,
  onDelete,
  deletePending,
  selectedIds,
  onToggleSelected,
  onSetSelectedIds,
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const fmtBal = (bal: number) => formatCurrency(bal, currency);
  const creditClass = (bal: number) => creditBalanceColorClass(isCredit, bal);

  const showBody = !minimized;

  const selectableIds = useMemo(() => {
    const ids: number[] = [];
    for (const row of past) {
      if (row.type === "transaction_from_timeline") {
        const data = timelineRowToData(row.row, row.balance, "past");
        if (canSelectTransactionForReview(data) && data.transactionId != null) {
          ids.push(data.transactionId);
        }
      } else if (row.type === "transaction") {
        const data = transactionToData(row.txn, row.balance);
        if (canSelectTransactionForReview(data) && data.transactionId != null) {
          ids.push(data.transactionId);
        }
      }
    }
    return ids;
  }, [past]);

  const selectedInSection = selectableIds.filter((id) => selectedIds.has(id)).length;
  const allSelected = selectableIds.length > 0 && selectedInSection === selectableIds.length;
  const someSelected = selectedInSection > 0 && !allSelected;

  const selectionAnchorRef = useRef<number | null>(null);

  function handleToggleSelected(id: number, selected: boolean, shiftKey = false) {
    if (shiftKey && selectionAnchorRef.current != null) {
      const range = sliceIdsByAnchor(selectableIds, selectionAnchorRef.current, id);
      onSetSelectedIds(range, true);
      return;
    }
    selectionAnchorRef.current = id;
    onToggleSelected(id, selected);
  }

  useEffect(() => {
    if (!showBody) return;
    const el = scrollRef.current;
    if (!el) return;
    const scrollToBottom = () => {
      el.scrollTop = el.scrollHeight - el.clientHeight;
    };
    scrollToBottom();
    const raf = requestAnimationFrame(scrollToBottom);
    const t = setTimeout(scrollToBottom, 50);
    return () => {
      cancelAnimationFrame(raf);
      clearTimeout(t);
    };
  }, [accountId, past.length, expanded, minimized, showBody]);

  const sectionClass =
    minimized || !expanded ? "flex-none shrink-0" : "flex-1 min-h-0";

  return (
    <section className={`flex flex-col overflow-hidden border-b-4 border-blue-600 ${LEDGER_SECTION_SURFACE.past.section} ${sectionClass}`}>
      <LedgerSectionHeader
        title="Recent Transactions"
        expanded={showBody && expanded}
        onToggleExpanded={onToggleExpanded}
        hasRows={past.length > 0}
        tone="past"
        expandChevron="past"
      />
      {showBody && (
        <>
          <LedgerColumnHeader
            className={`shrink-0 ${LEDGER_SECTION_SURFACE.past.columns}`}
            selectAllChecked={allSelected}
            selectAllIndeterminate={someSelected}
            selectAllDisabled={deletePending || selectableIds.length === 0}
            onSelectAllChange={(checked) => onSetSelectedIds(selectableIds, checked)}
          />
          <div
            ref={scrollRef}
            className={`ledger-scroll overflow-y-auto overscroll-y-contain border-b border-blue-200 ${LEDGER_SECTION_SURFACE.past.body} ${
              expanded ? "flex-1 min-h-0" : ""
            }`}
            style={
              expanded
                ? undefined
                : { height: compactScrollHeight, maxHeight: compactScrollHeight }
            }
          >
            {hasMoreHistory ? (
              <div className="px-4 py-2 border-b border-gray-100 bg-gray-50/80">
                <button
                  type="button"
                  onClick={() => onLoadMoreHistory?.()}
                  disabled={isLoadingMoreHistory}
                  className="w-full rounded border border-gray-300 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60"
                >
                  {isLoadingMoreHistory ? "Loading older transactions…" : "Load older transactions"}
                </button>
              </div>
            ) : null}

            {start?.type === "starting_balance" && (
              <div className={`${LEDGER_TABLE_GRID} px-4 py-2 bg-blue-200 border-b border-blue-300 text-sm`}>
                <span aria-hidden />
                <span className="text-gray-400 text-xs">—</span>
                <span aria-hidden />
                <span className="font-medium text-gray-600">Starting Balance</span>
                <span aria-hidden />
                <span aria-hidden />
                <span aria-hidden />
                <span className={`text-right font-semibold tabular-nums ${creditClass(start.balance)}`}>
                  {fmtBal(start.balance)}
                </span>
                <span aria-hidden />
              </div>
            )}

            {past.length === 0 ? (
              <p className="px-4 py-6 text-sm text-gray-500 text-center">
                {totalUnfilteredCount != null && totalUnfilteredCount > 0
                  ? "No transactions match the current filters."
                  : "No past transactions in this range."}
              </p>
            ) : (
              past.map((row) => {
                if (row.type === "transaction_from_timeline") {
                  const data = timelineRowToData(row.row, row.balance, "past");
                  const editable = canEditLedgerTimelineRow(row.row);
                  const scheduleHighlight = shouldHighlightUnmatchedScheduledRow(
                    row.row,
                    accountTimeline
                  );
                  return (
                    <TransactionRow
                      key={data.id}
                      row={data}
                      variant="past"
                      currency={currency}
                      isCredit={isCredit}
                      rowSurface={
                        scheduleHighlight ? unmatchedScheduleRowClasses() : undefined
                      }
                      scheduleHighlightTitle={
                        scheduleHighlight ? UNMATCHED_SCHEDULE_ROW_TITLE : undefined
                      }
                      onEdit={editable ? () => onEditRow(row.row) : undefined}
                      onDuplicate={
                        editable && row.row.transaction_id != null
                          ? () => onDuplicateById(row.row.transaction_id!)
                          : undefined
                      }
                      onDelete={editable ? () => onDeleteRow(row.row) : undefined}
                      actionsDisabled={deletePending}
                      selected={
                        data.transactionId != null ? selectedIds.has(data.transactionId) : false
                      }
                      onSelectedChange={handleToggleSelected}
                    />
                  );
                }
                if (row.type === "transaction") {
                  const data = transactionToData(row.txn, row.balance);
                  return (
                    <TransactionRow
                      key={data.id}
                      row={data}
                      variant="past"
                      currency={currency}
                      isCredit={isCredit}
                      onEdit={row.txn.reconciled ? undefined : () => onEditTransaction(row.txn)}
                      onDuplicate={row.txn.reconciled ? undefined : () => onDuplicate(row.txn)}
                      onDelete={
                        row.txn.reconciled || isBankImportedTransaction(row.txn)
                          ? undefined
                          : () => onDelete(row.txn.id, row.txn.payee)
                      }
                      actionsDisabled={deletePending}
                      selected={selectedIds.has(row.txn.id)}
                      onSelectedChange={handleToggleSelected}
                    />
                  );
                }
                return null;
              })
            )}
          </div>
        </>
      )}
    </section>
  );
}
