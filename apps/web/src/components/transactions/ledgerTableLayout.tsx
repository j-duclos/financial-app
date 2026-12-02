import HoverTooltip from "../HoverTooltip";

export const COLLAPSED_LEDGER_ROWS = 5;

/** Hover + aria text for past/forecast ledger expand controls. */
export function ledgerSectionExpandTooltip(
  kind: "past" | "forecast",
  expanded: boolean
): string {
  const name = kind === "past" ? "past" : "forecast";
  if (expanded) {
    return `Collapse ${name} to a ${COLLAPSED_LEDGER_ROWS}-row preview`;
  }
  if (kind === "past") {
    return "Expand past to full height (forecast shrinks to header)";
  }
  return "Expand forecast to full height (past shrinks to header)";
}

/** Shared column grid: Select | Date | Type | Description | Kind | Category | Amount | Balance | actions */
export const LEDGER_TABLE_GRID =
  "grid grid-cols-[1.5rem_8.5rem_2.5rem_minmax(14rem,1fr)_5rem_minmax(6rem,12rem)_6.5rem_6.5rem_2.75rem] gap-x-3 items-center w-full";

type SectionHeaderProps = {
  title: string;
  subtitle?: string;
  expanded: boolean;
  onToggleExpanded: () => void;
  tone?: "past" | "entry" | "forecast";
  showExpand?: boolean;
  /** Past sections: hide expand when there are no rows. */
  hasRows?: boolean;
  /** Past: › collapsed / ˅ expanded. Forecast: ˄ collapsed / ˅ expanded. */
  expandChevron?: "past" | "forecast";
  className?: string;
};

const toneStyles = {
  past: { header: "bg-blue-200 border-blue-300 text-blue-950", section: "border-blue-600" },
  entry: { header: "bg-[#0A2540] border-[#0A2540] text-white", section: "border-[#0A2540]" },
  forecast: { header: "bg-[#0D9AA8] border-[#0D9AA8] text-white", section: "border-[#0D9AA8]" },
};

/** Headers keep identity color; rows are a much lighter wash. */
export const LEDGER_SECTION_SURFACE = {
  past: {
    section: "bg-blue-50",
    body: "bg-blue-50",
    columns: "bg-blue-50 border-blue-100",
    row: "bg-blue-50 hover:bg-blue-100/60 border-b border-blue-100",
  },
  expected: {
    section: "bg-[#F4F6F8]",
    body: "bg-[#F4F6F8]",
    columns: "bg-[#EEF2F6] border-slate-200",
    row: "bg-[#F4F6F8] hover:bg-slate-100/80 border-b border-slate-100",
  },
  future: {
    section: "bg-[#F3FAFB]",
    body: "bg-[#F3FAFB]",
    columns: "bg-[#E7F4F6] border-[#D5EBEE]",
    row: "bg-[#F3FAFB] hover:bg-[#E7F4F6] border-b border-[#D5EBEE]",
  },
} as const;

export function LedgerSectionHeader({
  title,
  subtitle,
  expanded,
  onToggleExpanded,
  tone = "past",
  showExpand = true,
  hasRows = true,
  expandChevron,
  className = "",
}: SectionHeaderProps) {
  const styles = toneStyles[tone];
  const chevron = expandChevron ?? (tone === "forecast" ? "forecast" : "past");
  const canExpand =
    showExpand && (tone === "entry" ? false : tone === "forecast" ? true : hasRows);
  const expandTip = canExpand ? ledgerSectionExpandTooltip(chevron, expanded) : null;

  return (
    <header
      className={`px-4 py-1 border-b flex items-center justify-between gap-3 shrink-0 ${styles.header} ${className}`}
    >
      <div className="min-w-0 flex-1 flex items-center gap-x-2">
        <h2 className="text-sm font-semibold shrink-0">{title}</h2>
        {subtitle && (
          <span className="text-xs opacity-80 truncate">{subtitle}</span>
        )}
      </div>
      {canExpand && expandTip && (
        <button
          type="button"
          onClick={onToggleExpanded}
          aria-label={expandTip}
          title={expandTip}
          className="p-1 rounded-md hover:bg-black/5 border border-transparent hover:border-black/10 shrink-0"
        >
          <HoverTooltip label={expandTip} decorateOnly>
            {chevron === "forecast" ? (
              expanded ? <ChevronDownIcon /> : <ChevronUpIcon />
            ) : expanded ? (
              <ChevronDownIcon />
            ) : (
              <ChevronRightIcon />
            )}
          </HoverTooltip>
        </button>
      )}
    </header>
  );
}

export function LedgerColumnHeader({
  className = "",
  centered = false,
  hideBalance = false,
  hideKind = false,
  hideType = false,
  selectAllChecked = false,
  selectAllIndeterminate = false,
  onSelectAllChange,
  selectAllDisabled = false,
}: {
  className?: string;
  /** Center labels (new-transaction entry row) */
  centered?: boolean;
  /** New-transaction row has no running balance column */
  hideBalance?: boolean;
  /** New-transaction row has no kind column label */
  hideKind?: boolean;
  /** New-transaction row has no type column label */
  hideType?: boolean;
  selectAllChecked?: boolean;
  selectAllIndeterminate?: boolean;
  onSelectAllChange?: (checked: boolean) => void;
  selectAllDisabled?: boolean;
}) {
  const label = centered ? "text-center" : "";
  const amountLabel = centered ? "text-center" : "text-right";
  return (
    <div
      className={`${LEDGER_TABLE_GRID} px-4 py-1.5 text-[10px] font-semibold text-gray-500 uppercase tracking-wide border-b ${className}`}
    >
      {onSelectAllChange ? (
        <span className="flex justify-center">
          <input
            type="checkbox"
            checked={selectAllChecked}
            ref={(el) => {
              if (el) el.indeterminate = selectAllIndeterminate && !selectAllChecked;
            }}
            onChange={(e) => onSelectAllChange(e.target.checked)}
            disabled={selectAllDisabled}
            aria-label="Select all transactions in this section"
            className="h-3.5 w-3.5 rounded border-gray-300 text-blue-600 focus:ring-blue-500 disabled:opacity-40"
          />
        </span>
      ) : (
        <span aria-hidden />
      )}
      <span className={label}>Date</span>
      {hideType ? <span aria-hidden /> : <span className={`${label} text-center`}>Type</span>}
      <span className={label}>Description</span>
      {hideKind ? <span aria-hidden /> : <span className={label}>Kind</span>}
      <span className={label}>Category</span>
      <span className={amountLabel}>Amount</span>
      {hideBalance ? <span aria-hidden /> : <span className={amountLabel}>Balance</span>}
      <span aria-hidden />
    </div>
  );
}

function ChevronUpIcon() {
  return (
    <svg className="w-5 h-5" viewBox="0 0 20 20" fill="currentColor" aria-hidden>
      <path
        fillRule="evenodd"
        d="M14.707 12.707a1 1 0 01-1.414 0L10 9.414l-3.293 3.293a1 1 0 01-1.414-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 010 1.414z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function ChevronDownIcon() {
  return (
    <svg className="w-5 h-5" viewBox="0 0 20 20" fill="currentColor" aria-hidden>
      <path
        fillRule="evenodd"
        d="M5.293 7.293a1 1 0 011.414 0L10 10.586l3.293-3.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 010-1.414z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function ChevronRightIcon() {
  return (
    <svg className="w-5 h-5" viewBox="0 0 20 20" fill="currentColor" aria-hidden>
      <path
        fillRule="evenodd"
        d="M7.293 14.707a1 1 0 010-1.414L10.586 10 7.293 6.707a1 1 0 011.414-1.414l4 4a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0z"
        clipRule="evenodd"
      />
    </svg>
  );
}
