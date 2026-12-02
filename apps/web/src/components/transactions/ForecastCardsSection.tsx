import { useMemo, useRef } from "react";
import type { TimelineRow, Transaction } from "@budget-app/shared";
import TransactionRow, {
  canSelectTransactionForReview,
  timelineRowToData,
  transactionToData,
  type TransactionRowData,
} from "./TransactionRow";
import {
  LEDGER_SECTION_SURFACE,
  COLLAPSED_LEDGER_ROWS,
  LedgerColumnHeader,
  LedgerSectionHeader,
} from "./ledgerTableLayout";
import {
  forecastRowSeverityClasses,
  unmatchedScheduleRowClasses,
  UNMATCHED_SCHEDULE_ROW_TITLE,
} from "./forecastRowSeverity";
import {
  canEditLedgerTimelineRow,
  shouldHighlightUnmatchedScheduledRow,
  type LedgerRow,
} from "./transactionsLedgerUtils";
import { ledgerRowSelectionKey, sliceIdsByAnchor } from "../../lib/shiftClickSelection";

const ROW_REM = 2.5;
const compactScrollHeight = `${COLLAPSED_LEDGER_ROWS * ROW_REM}rem`;

type Props = {
  future: LedgerRow[];
  /** Full account timeline — used to detect unmatched scheduled rows vs later imports. */
  accountTimeline: TimelineRow[];
  currency: string;
  isCredit: boolean;
  isCreditAccount: boolean;
  /** Full-height forecast panel */
  expanded: boolean;
  /** Past is expanded — hide forecast rows (header only) */
  hiddenByPast: boolean;
  /** Timeline refetch in progress after an edit — show recalculating indicator */
  balancesRecalculating?: boolean;
  onToggleExpanded: () => void;
  onEditRow: (row: TimelineRow) => void;
  onEditTransaction: (txn: Transaction) => void;
  onSkipRow: (row: TimelineRow) => void;
  onDeleteRow: (row: TimelineRow) => void;
  onDeleteTransaction: (transactionId: number, label: string) => void;
  deletePending: boolean;
  minimumBuffer: number | null;
  selectedIds: Set<number>;
  onToggleSelected: (transactionId: number, selected: boolean) => void;
  onSetSelectedIds: (ids: number[], selected: boolean) => void;
  onSelectAllRows: (rows: TransactionRowData[], selected: boolean) => void;
};

export default function ForecastCardsSection({
  future,
  accountTimeline,
  currency,
  isCredit,
  isCreditAccount,
  expanded,
  hiddenByPast,
  balancesRecalculating = false,
  onToggleExpanded,
  onEditRow,
  onEditTransaction,
  onSkipRow,
  onDeleteRow,
  onDeleteTransaction,
  deletePending,
  minimumBuffer,
  selectedIds,
  onToggleSelected,
  onSetSelectedIds,
  onSelectAllRows,
}: Props) {
  const forecastRows = useMemo(
    () =>
      future.filter(
        (row): row is Extract<LedgerRow, { type: "recurring" } | { type: "transaction" }> =>
          row.type === "recurring" || row.type === "transaction"
      ),
    [future]
  );

  const selectableRows = useMemo(() => {
    const rows: TransactionRowData[] = [];
    for (const row of forecastRows) {
      if (row.type === "transaction") {
        const data = transactionToData(row.txn, row.balance);
        if (canSelectTransactionForReview(data)) rows.push(data);
      } else {
        const data = timelineRowToData(row.row, row.balance, "future");
        if (canSelectTransactionForReview(data)) rows.push(data);
      }
    }
    return rows;
  }, [forecastRows]);

  const selectableIds = useMemo(
    () =>
      selectableRows
        .map((r) => r.transactionId)
        .filter((id): id is number => id != null),
    [selectableRows]
  );
  const selectedInSection = selectableIds.filter((id) => selectedIds.has(id)).length;
  const allSelected = selectableIds.length > 0 && selectedInSection === selectableIds.length;
  const someSelected = selectedInSection > 0 && !allSelected;

  const selectionAnchorRef = useRef<string | null>(null);

  function handleRowSelect(row: TransactionRowData, selected: boolean, shiftKey = false) {
    const key = ledgerRowSelectionKey(row);
    if (!key) return;
    const orderedKeys = selectableRows
      .map((r) => ledgerRowSelectionKey(r))
      .filter((k): k is string => k != null);

    if (shiftKey && selectionAnchorRef.current != null) {
      const keys = sliceIdsByAnchor(orderedKeys, selectionAnchorRef.current, key);
      const rowsInRange = selectableRows.filter((r) => {
        const k = ledgerRowSelectionKey(r);
        return k != null && keys.includes(k);
      });
      onSelectAllRows(rowsInRange, true);
      return;
    }

    selectionAnchorRef.current = key;
    if (row.transactionId != null) onToggleSelected(row.transactionId, selected);
  }

  const showBody = !hiddenByPast;
  const sectionClass = hiddenByPast ? "flex-none shrink-0" : "flex-1 min-h-0";

  return (
    <section className={`flex flex-col border-t-4 border-[#0D9AA8] min-h-0 overflow-hidden ${LEDGER_SECTION_SURFACE.future.section} ${sectionClass}`}>
      <div className="sticky top-0 z-10 shrink-0 bg-[#0D9AA8] border-b border-[#0D9AA8]">
        <LedgerSectionHeader
          title="Upcoming Transactions"
          subtitle={
            balancesRecalculating
              ? "Recalculating forecast…"
              : expanded && isCreditAccount
                ? "Includes projected interest each billing cycle"
                : undefined
          }
          expanded={showBody && expanded}
          onToggleExpanded={onToggleExpanded}
          tone="forecast"
          expandChevron="forecast"
          className="border-b-0"
        />
        {showBody && (
          <LedgerColumnHeader
            className={LEDGER_SECTION_SURFACE.future.columns}
            selectAllChecked={allSelected}
            selectAllIndeterminate={someSelected}
            selectAllDisabled={deletePending || selectableIds.length === 0}
            onSelectAllChange={(checked) => {
              if (!checked) {
                onSetSelectedIds(selectableIds, false);
                onSelectAllRows(selectableRows, false);
                return;
              }
              onSelectAllRows(selectableRows, true);
            }}
          />
        )}
      </div>

      {showBody && (
        <>
          {forecastRows.length === 0 ? (
            <p className="px-4 py-6 text-sm text-slate-600 text-center">No future transactions in this time range.</p>
          ) : (
            <div
              className={`ledger-scroll flex-1 min-h-0 overflow-y-auto overscroll-y-contain ${LEDGER_SECTION_SURFACE.future.body}`}
              style={{ minHeight: compactScrollHeight }}
            >
              {forecastRows.map((row, index) => {
                if (row.type === "transaction") {
                  const data = transactionToData(row.txn, row.balance);
                  const editable = !row.txn.reconciled;
                  return (
                    <TransactionRow
                      key={`future-txn-${row.txn.id}`}
                      row={data}
                      variant="future"
                      currency={currency}
                      isCredit={isCredit}
                      rowSurface={forecastRowSeverityClasses({
                        balance: row.balance ?? 0,
                        rowDate: row.txn.date,
                        minimumBuffer,
                        isCredit,
                      })}
                      onEdit={editable ? () => onEditTransaction(row.txn) : undefined}
                      onDelete={
                        editable
                          ? () => onDeleteTransaction(row.txn.id, row.txn.payee || row.txn.date)
                          : undefined
                      }
                      actionsDisabled={deletePending}
                      selected={selectedIds.has(row.txn.id)}
                      onSelectedChange={(id, checked, shiftKey) =>
                        handleRowSelect(data, checked, Boolean(shiftKey))
                      }
                    />
                  );
                }

                const data = timelineRowToData(row.row, row.balance, "future");
                const rowKey =
                  row.row.source === "interest"
                    ? `interest-${row.row.account_id}-${row.row.date}`
                    : row.row.transaction_id != null
                      ? `txn-${row.row.transaction_id}`
                      : row.row.rule_id != null
                        ? `rec-${row.row.rule_id}-${row.row.date}`
                        : `rec-future-${row.row.account_id}-${row.row.date}-${index}`;

                const editable = canEditLedgerTimelineRow(row.row);

                const scheduleHighlight = shouldHighlightUnmatchedScheduledRow(row.row, accountTimeline);
                const rowSurface = scheduleHighlight
                  ? unmatchedScheduleRowClasses(
                      forecastRowSeverityClasses({
                        balance: row.balance,
                        rowDate: row.row.date,
                        minimumBuffer,
                        isCredit,
                      })
                    )
                  : forecastRowSeverityClasses({
                      balance: row.balance,
                      rowDate: row.row.date,
                      minimumBuffer,
                      isCredit,
                    });

                const isSelected =
                  data.transactionId != null ? selectedIds.has(data.transactionId) : false;

                return (
                  <TransactionRow
                    key={rowKey}
                    row={{ ...data, id: rowKey }}
                    variant="future"
                    currency={currency}
                    isCredit={isCredit}
                    rowSurface={rowSurface}
                    scheduleHighlightTitle={scheduleHighlight ? UNMATCHED_SCHEDULE_ROW_TITLE : undefined}
                    onEdit={editable ? () => onEditRow(row.row) : undefined}
                    onSkip={editable ? () => onSkipRow(row.row) : undefined}
                    onDelete={editable ? () => onDeleteRow(row.row) : undefined}
                    actionsDisabled={deletePending}
                    selected={isSelected}
                    onSelectedChange={(id, checked, shiftKey) =>
                      handleRowSelect(data, checked, Boolean(shiftKey))
                    }
                  />
                );
              })}
            </div>
          )}
        </>
      )}
    </section>
  );
}
