import { describe, it, expect } from "vitest";
import {
  buildLedgerRows,
  buildLedgerRowsFromTimeline,
  hideReconciledOpeningBalance,
  creditBalanceColorClass,
  ledgerOpeningBalance,
  accountLedgerDisplayBalance,
  accountPostedBalanceOrNull,
  openingWhenNoVisibleBalance,
  resolveLedgerOpening,
  isForecastTimelineRow,
  isPastTimelineRow,
  isProjectedInterestRow,
  isSupersededPlannedTimelineRow,
  shouldHighlightUnmatchedScheduledRow,
  creditOwedAsOfDateFromTimeline,
  creditOwedFromSignedBalance,
  accountTimelineRunningBalanceAsOfDate,
  creditCardSignedBalanceAtDate,
  creditSignedOpeningBalance,
  applyTimelineAmountToBalance,
  splitLedgerSections,
  currentBalanceFromLedgerSections,
  pendingSectionEndingBalance,
  lowestProjectedFromLedgerFuture,
  firstNegativeFromLedgerFuture,
  formatDateDisplay,
  todayStr,
  timelineRangeForFilter,
  upcomingTimelineRange,
  ledgerProjectionRange,
  indexTimelineRowsByAccount,
  UPCOMING_FORECAST_DAYS,
  forecastRangeToDays,
  DEFAULT_FORECAST_RANGE,
  pastTransactionsRange,
  ledgerPastTransactionStart,
  flattenLedgerHistoryPages,
  filterPastTransactionsAfterReconcileClose,
  transactionAlreadyInCheckpoint,
  buildLedgerRowsFromPastAndUpcomingTimeline,
  projectionTimelineRangeForAsOf,
  addDaysToIsoDate,
  maxIsoDate,
  timelineHasAccountRows,
  signedTimelineLedgerAmount,
} from "./transactionsLedgerUtils";
import type { TimelineRow } from "@budget-app/shared";

describe("timelineRangeForFilter", () => {
  it("uses a symmetric 14-day window", () => {
    const today = todayStr();
    const { start, end } = timelineRangeForFilter("14d");
    expect(start).toBe(addDaysToIsoDate(today, -14));
    expect(end).toBe(addDaysToIsoDate(today, 14));
  });
});

describe("upcomingTimelineRange", () => {
  it("spans today through default 30-day forecast", () => {
    const today = todayStr();
    const { start, end } = upcomingTimelineRange(today);
    expect(start).toBe(today);
    expect(end).toBe(addDaysToIsoDate(today, 30));
  });

  it("uses 30 days for 30d forecast range", () => {
    const today = todayStr();
    const { start, end } = upcomingTimelineRange(today, "30d");
    expect(start).toBe(today);
    expect(end).toBe(addDaysToIsoDate(today, 30));
  });

  it("uses 60 and 90 days for those forecast windows", () => {
    const today = todayStr();
    expect(upcomingTimelineRange(today, "60d").end).toBe(addDaysToIsoDate(today, 60));
    expect(upcomingTimelineRange(today, "90d").end).toBe(addDaysToIsoDate(today, 90));
  });

  it("uses 180 days for the 6-month forecast range", () => {
    const today = todayStr();
    const { end } = upcomingTimelineRange(today, "6m");
    expect(end).toBe(addDaysToIsoDate(today, 180));
  });

  it("maps forecast ranges to day counts for loading hints", () => {
    expect(forecastRangeToDays(DEFAULT_FORECAST_RANGE)).toBe(UPCOMING_FORECAST_DAYS);
    expect(forecastRangeToDays("6m")).toBe(180);
  });
});

describe("ledgerProjectionRange", () => {
  it("does not widen when History Range grows", () => {
    const today = todayStr();
    const oneMonthHistory = pastTransactionsRange("1m");
    const twelveMonthHistory = pastTransactionsRange("12m");
    expect(twelveMonthHistory.start < oneMonthHistory.start).toBe(true);

    const projection1m = ledgerProjectionRange(today, "6m");
    const projection12m = ledgerProjectionRange(today, "6m");
    expect(projection1m).toEqual(projection12m);
    expect(projection1m.start).toBe(today);
    expect(projection1m.end).toBe(addDaysToIsoDate(today, 180));
  });
});

describe("indexTimelineRowsByAccount", () => {
  it("groups rows once so callers do not rescan the full timeline", () => {
    const rows = [
      { date: "2026-08-01", account_id: 1, amount: "-1", running_balance: "1" },
      { date: "2026-08-02", account_id: 2, amount: "-2", running_balance: "2" },
      { date: "2026-08-03", account_id: 1, amount: "-3", running_balance: "3" },
    ] as TimelineRow[];
    const byAccount = indexTimelineRowsByAccount(rows);
    expect(byAccount.get(1)).toHaveLength(2);
    expect(byAccount.get(2)).toHaveLength(1);
    expect(byAccount.get(99)).toBeUndefined();
  });
});

describe("ledgerPastTransactionStart", () => {
  it("starts after closed reconcile period when statement was reconciled", () => {
    const periodEnd = "2026-06-02";
    const { start: filterStart } = pastTransactionsRange("3m");
    const start = ledgerPastTransactionStart("3m", true, {
      min_start_date: "2026-05-05",
      last_reconcile_period_end: periodEnd,
    });
    expect(start).toBe(maxIsoDate(filterStart, addDaysToIsoDate(periodEnd, 1)));
  });

  it("includes unreconciled rows from before the close when the floor is earlier", () => {
    const periodEnd = "2026-06-02";
    const start = ledgerPastTransactionStart("all", true, {
      min_start_date: "2026-05-28",
      last_reconcile_period_end: periodEnd,
    });
    expect(start).toBe("2026-05-28");
  });

  it("includes same-day post-reconcile rows on period end", () => {
    const periodEnd = "2026-06-02";
    const { start: filterStart } = pastTransactionsRange("3m");
    const start = ledgerPastTransactionStart("3m", true, {
      min_start_date: periodEnd,
      last_reconcile_period_end: periodEnd,
    });
    expect(start).toBe(maxIsoDate(filterStart, periodEnd));
  });
});

describe("filterPastTransactionsAfterReconcileClose", () => {
  it("hides reconciled history through the close, not later activity", () => {
    const periodEnd = "2026-06-02";
    const txns = [
      { id: 1, date: "2026-05-05", payee: "AT&T", amount: "-257.08", reconciled: true },
      { id: 2, date: "2026-06-02", payee: "INTEREST", amount: "-19.87", reconciled: true },
      { id: 3, date: "2026-06-04", payee: "Cursor", amount: "-65.52", reconciled: false },
    ] as never[];
    const kept = filterPastTransactionsAfterReconcileClose(txns, periodEnd, "2026-05-05");
    expect(kept.map((t) => t.id)).toEqual([3]);
  });

  it("keeps an unreconciled import dated before the close", () => {
    const periodEnd = "2026-06-02";
    const txns = [
      { id: 1, date: "2026-05-30", payee: "Late post", amount: "-12.00", reconciled: false },
      { id: 2, date: "2026-06-02", payee: "Reconciled", amount: "-4.00", reconciled: true },
    ] as never[];
    const kept = filterPastTransactionsAfterReconcileClose(txns, periodEnd, "2026-05-30");
    expect(kept.map((t) => t.id)).toEqual([1]);
  });

  it("keeps unreconciled same-day rows added after reconciling through that date", () => {
    const periodEnd = "2026-08-17";
    const txns = [
      { id: 1, date: "2026-08-16", payee: "Old", amount: "-10.00", reconciled: true },
      { id: 2, date: "2026-08-17", payee: "Reconciled today", amount: "-20.00", reconciled: true },
      { id: 3, date: "2026-08-17", payee: "Added after reconcile", amount: "-5.00", reconciled: false },
    ] as never[];
    const kept = filterPastTransactionsAfterReconcileClose(txns, periodEnd, periodEnd);
    expect(kept.map((t) => t.id)).toEqual([3]);
  });
});

describe("transactionAlreadyInCheckpoint", () => {
  it("treats reconciled rows on or before period end as already in the checkpoint", () => {
    expect(transactionAlreadyInCheckpoint({ date: "2026-07-27", reconciled: true }, "2026-07-27")).toBe(true);
    expect(transactionAlreadyInCheckpoint({ date: "2026-07-26", reconciled: false }, "2026-07-27")).toBe(false);
    expect(transactionAlreadyInCheckpoint({ date: "2026-07-27", reconciled: false }, "2026-07-27")).toBe(false);
    expect(transactionAlreadyInCheckpoint({ date: "2026-07-28", reconciled: false }, "2026-07-27")).toBe(false);
  });
});

describe("pastTransactionsRange", () => {
  it("ends at today for history queries", () => {
    const today = todayStr();
    const { end } = pastTransactionsRange("3m");
    expect(end).toBe(today);
  });

  it("allows all-history without a 90-day floor", () => {
    const today = todayStr();
    const all = pastTransactionsRange("all");
    expect(all.start).toBe("");
    expect(all.end).toBe(today);
    expect(pastTransactionsRange("12m").start < addDaysToIsoDate(today, -90)).toBe(true);
  });

  it("reverses newest-first pages into ledger order", () => {
    expect(flattenLedgerHistoryPages([{ results: [3, 2] }, { results: [1] }], true)).toEqual([
      1, 2, 3,
    ]);
  });
});

describe("buildLedgerRowsFromPastAndUpcomingTimeline", () => {
  it("combines posted past rows with upcoming projection rows", () => {
    const today = todayStr();
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 1,
          date: today,
          payee: "Coffee",
          amount: "-5.00",
          source: "PLAID",
        } as never,
      ],
      [
        {
          date: addDaysToIsoDate(today, 7),
          description: "Rent",
          account_id: 1,
          amount: "-1200.00",
          type: "OUTFLOW",
          status: "planned",
          source: "rule",
          rule_id: 9,
          transaction_id: null,
          running_balance: "500",
        } as TimelineRow,
      ],
      today,
      1000,
      false
    );
    const future = splitLedgerSections(rows).future;
    expect(future.length).toBe(1);
    expect(future[0].type).toBe("recurring");
  });

  it("does not merge omitted future listTransactions rows into Upcoming", () => {
    const today = "2026-09-04";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [],
      [
        {
          date: "2026-10-05",
          description: "OpenAI",
          account_id: 1,
          amount: "-21.84",
          type: "OUTFLOW",
          status: "planned",
          source: "rule",
          rule_id: 9,
          transaction_id: 501,
          balance_after: "1656.94",
        } as TimelineRow,
        {
          date: "2026-10-06",
          description: "Move to savings",
          account_id: 1,
          amount: "-1690.00",
          type: "OUTFLOW",
          status: "planned",
          source: "rule",
          rule_id: 10,
          transaction_id: 502,
          balance_after: "-33.06",
        } as TimelineRow,
      ],
      today,
      1678.78,
      false,
      { todayBalanceOverride: 1678.78 }
    );
    const future = splitLedgerSections(rows).future;
    const payees = future.map((r) =>
      r.type === "transaction" ? r.txn.payee : r.row.description
    );
    expect(payees).toEqual(["OpenAI", "Move to savings"]);
    expect(future[0].balance).toBe(1656.94);
    expect(future[1].balance).toBe(-33.06);
  });

  it("does not re-merge skipped rule-based card payments the timeline omitted", () => {
    const today = "2026-09-09";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [],
      [],
      today,
      5000,
      false
    );
    const future = splitLedgerSections(rows).future;
    expect(future).toEqual([]);
  });

  it("uses backend running_balance on past rows instead of reconstructing from amount", () => {
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 99,
          date: "2026-08-17",
          payee: "Quicksilver C/C Payment",
          amount: "-329.02",
          direction: "OUTFLOW",
          source: "ACTUAL",
          status: "CLEARED",
          running_balance: "1828.40",
        } as never,
      ],
      [],
      "2026-08-28",
      1828.4,
      false,
      { pastOpeningOverride: 1828.4 }
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.balance).toBeCloseTo(1828.4, 2);
    const past = sections.past[0];
    expect(past.type).toBe("transaction");
    if (past.type === "transaction") {
      expect(past.balance).toBeCloseTo(1828.4, 2);
    }
  });

  it("uses canonical Upcoming balance_after without continuing from the last past row", () => {
    const today = todayStr();
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 1,
          date: today,
          payee: "Coffee",
          amount: "-5.00",
          source: "PLAID",
          running_balance: "1000",
        } as never,
      ],
      [
        {
          date: addDaysToIsoDate(today, 1),
          description: "Lowes",
          account_id: 1,
          amount: "-110.01",
          type: "OUTFLOW",
          status: "planned",
          source: "rule",
          rule_id: 9,
          transaction_id: 50,
          running_balance: "632.52",
          balance_after: "889.99",
        } as TimelineRow,
      ],
      today,
      1000,
      false,
      { pastOpeningOverride: 1005 }
    );
    const sections = splitLedgerSections(rows);
    const lastPast = sections.past[sections.past.length - 1];
    const firstFuture = sections.future[0];
    expect(lastPast?.balance).toBeCloseTo(1000, 2);
    expect(firstFuture?.balance).toBeCloseTo(889.99, 2);
  });

  it("does not duplicate due planned rows in past and pending", () => {
    const today = todayStr();
    const plannedChewy = {
      id: 10,
      date: today,
      payee: "Chewy",
      amount: "-79.46",
      status: "PLANNED",
      source: "RULE",
      rule_id: 34,
    } as never;
    const clearedCoffee = {
      id: 11,
      date: today,
      payee: "Coffee Shop",
      amount: "-5.00",
      status: "CLEARED",
      source: "PLAID",
    } as never;
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [plannedChewy, clearedCoffee],
      [
        {
          date: today,
          description: "Chewy",
          account_id: 1,
          amount: "-79.46",
          type: "OUTFLOW",
          status: "PLANNED",
          source: "actual",
          txn_source: "rule",
          rule_id: 34,
          transaction_id: 10,
          running_balance: "900",
          balance_after: "915.54",
        } as TimelineRow,
      ],
      today,
      1000,
      false
    );
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(1);
    if (sections.past[0].type === "transaction") {
      expect(sections.past[0].txn.payee).toBe("Coffee Shop");
    }
    expect(sections.pending).toHaveLength(1);
    if (sections.pending[0].type === "transaction_from_timeline") {
      expect(sections.pending[0].row.description).toBe("Chewy");
    }
    expect(sections.pending[0].balance).toBeCloseTo(915.54, 2);
  });

  it("keeps overdue planned bills in Pending, not Recent", () => {
    const today = todayStr();
    const overdue = addDaysToIsoDate(today, -12);
    const plannedBill = {
      id: 44,
      date: overdue,
      payee: "Overdue electric",
      amount: "-85.00",
      status: "PLANNED",
      source: "RULE",
      rule_id: 8,
    } as never;
    const posted = {
      id: 45,
      date: today,
      payee: "Coffee",
      amount: "-4.00",
      status: "CLEARED",
      source: "PLAID",
      running_balance: "996",
    } as never;
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [plannedBill, posted],
      [
        {
          date: overdue,
          description: "Overdue electric",
          account_id: 1,
          amount: "-85.00",
          type: "OUTFLOW",
          status: "PLANNED",
          source: "actual",
          txn_source: "rule",
          rule_id: 8,
          transaction_id: 44,
          running_balance: "900",
          balance_after: "911.00",
        } as TimelineRow,
        {
          date: addDaysToIsoDate(today, 10),
          description: "Future rent",
          account_id: 1,
          amount: "-1200.00",
          type: "OUTFLOW",
          status: "planned",
          source: "rule",
          rule_id: 9,
          transaction_id: null,
          running_balance: "0",
          balance_after: "-289.00",
        } as TimelineRow,
      ],
      today,
      1000,
      false
    );
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(1);
    if (sections.past[0].type === "transaction") {
      expect(sections.past[0].txn.payee).toBe("Coffee");
    }
    expect(sections.pending).toHaveLength(1);
    if (sections.pending[0].type === "transaction_from_timeline") {
      expect(sections.pending[0].row.description).toBe("Overdue electric");
    }
    expect(sections.future).toHaveLength(1);
    expect(sections.today?.balance).toBeCloseTo(996, 2);
    expect(sections.pending[0].balance).toBeCloseTo(911, 2);
    expect(sections.future[0].balance).toBeCloseTo(-289, 2);
  });

  it("posted transfer legs stay in Recent; projected transfer legs stay in Upcoming", () => {
    const today = todayStr();
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 70,
          date: today,
          payee: "Move to savings",
          amount: "-200.00",
          status: "CLEARED",
          source: "ACTUAL",
          transfer_group_id: 3,
          linked_transaction_id: 71,
          running_balance: "800",
        } as never,
      ],
      [
        {
          date: addDaysToIsoDate(today, 14),
          description: "Move to credit card (Savor)",
          account_id: 1,
          amount: "-150.00",
          type: "TRANSFER",
          status: "planned",
          source: "rule",
          rule_id: 22,
          transaction_id: null,
          running_balance: "650",
          balance_after: "650",
        } as TimelineRow,
      ],
      today,
      1000,
      false
    );
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(1);
    if (sections.past[0].type === "transaction") {
      expect(sections.past[0].txn.payee).toBe("Move to savings");
      expect(sections.past[0].balance).toBeCloseTo(800, 2);
    }
    expect(sections.pending).toHaveLength(0);
    expect(sections.future).toHaveLength(1);
    expect(sections.future[0].balance).toBeCloseTo(650, 2);
  });

  it("uses credit-card balance math for past transactions (charges increase debt)", () => {
    const today = todayStr();
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 1,
          date: "2026-06-25",
          payee: "STORE 3068 MARICOPA AZ",
          amount: "-142.18",
          status: "CLEARED",
          source: "PLAID",
          running_balance: "-252.19",
        } as never,
      ],
      [
        {
          date: addDaysToIsoDate(today, 1),
          description: "Lowes (Lowe's)",
          account_id: 40,
          amount: "110.01",
          type: "INFLOW",
          status: "PLANNED",
          source: "actual",
          txn_source: "rule",
          rule_id: 5,
          transaction_id: 2,
          running_balance: "142.18",
          balance_after: "-142.18",
        } as TimelineRow,
      ],
      today,
      110.01,
      true
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.balance).toBeCloseTo(-110.01, 2);
    expect(sections.past[0].balance).toBeCloseTo(-252.19, 2);
    expect(sections.future[0].balance).toBeCloseTo(-142.18, 2);
  });

  it("does not double-count reconciled rows inside a closed reconcile period", () => {
    const periodEnd = "2026-06-02";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        { id: 1, date: "2026-05-05", payee: "AT&T", amount: "-257.08", status: "CLEARED", reconciled: true } as never,
        { id: 2, date: "2026-06-02", payee: "INTEREST", amount: "-19.87", status: "CLEARED", reconciled: true } as never,
        { id: 3, date: "2026-06-04", payee: "Cursor", amount: "-65.52", status: "CLEARED", reconciled: false, running_balance: "-824.83" } as never,
      ],
      [],
      "2026-06-27",
      0,
      true,
      {
        pastOpeningOverride: 759.31,
        lastReconcilePeriodEnd: periodEnd,
        reconcileFloor: "2026-05-05",
      }
    );
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(1);
    expect(sections.past[0].balance).toBeCloseTo(-824.83, 2);
  });

  it("shows an unreconciled transaction added on the last reconcile date", () => {
    const periodEnd = "2026-08-17";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        { id: 1, date: "2026-08-17", payee: "Coffee", amount: "-4.50", status: "CLEARED", reconciled: false, running_balance: "95.50" } as never,
      ],
      [],
      periodEnd,
      0,
      false,
      {
        pastOpeningOverride: 100,
        lastReconcilePeriodEnd: periodEnd,
        reconcileFloor: periodEnd,
        checkpointPeriodEnd: periodEnd,
      }
    );
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(1);
    expect(sections.past[0].type).toBe("transaction");
    if (sections.past[0].type === "transaction") {
      expect(sections.past[0].txn.payee).toBe("Coffee");
    }
    expect(sections.past[0].balance).toBeCloseTo(95.5, 2);
    expect(sections.today?.balance).toBeCloseTo(95.5, 2);
  });

  it("show-reconciled displays sealed history with no balance and opens at checkpoint", () => {
    const periodEnd = "2026-08-17";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 1,
          date: "2026-08-13",
          payee: "Papa Johns",
          amount: "-27.13",
          status: "RECONCILED",
          reconciled: true,
        } as never,
        {
          id: 2,
          date: "2026-08-14",
          payee: "Netflix",
          amount: "-21.21",
          status: "RECONCILED",
          reconciled: true,
        } as never,
        {
          id: 3,
          date: "2026-08-18",
          payee: "Sam's Club",
          amount: "-10.01",
          status: "CLEARED",
          reconciled: false,
          running_balance: "1818.39",
        } as never,
      ],
      [],
      "2026-08-25",
      1855.53,
      false,
      {
        pastOpeningOverride: 1828.4,
        lastReconcilePeriodEnd: null,
        checkpointPeriodEnd: periodEnd,
      }
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.balance).toBeCloseTo(1828.4, 2);
    expect(sections.past).toHaveLength(3);
    expect(sections.past[0].balance).toBeNull();
    expect(sections.past[1].balance).toBeNull();
    expect(sections.past[2].balance).toBeCloseTo(1818.39, 2);
    expect(sections.today?.balance).toBeCloseTo(1818.39, 2);
  });

  it("hide-reconciled omits sealed rows and continues from checkpoint", () => {
    const periodEnd = "2026-08-17";
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline(
      [
        {
          id: 1,
          date: "2026-08-13",
          payee: "Papa Johns",
          amount: "-27.13",
          status: "RECONCILED",
          reconciled: true,
        } as never,
        {
          id: 2,
          date: "2026-08-18",
          payee: "Sam's Club",
          amount: "-10.01",
          status: "CLEARED",
          reconciled: false,
          running_balance: "1818.39",
        } as never,
      ],
      [],
      "2026-08-25",
      0,
      false,
      {
        pastOpeningOverride: 1828.4,
        lastReconcilePeriodEnd: periodEnd,
        checkpointPeriodEnd: periodEnd,
      }
    );
    const sections = splitLedgerSections(rows);
    // Sealed history omitted; only post-close activity applies on top of checkpoint.
    expect(sections.past).toHaveLength(1);
    expect(sections.past[0].balance).toBeCloseTo(1818.39, 2);
  });

  it("hide-reconciled credit opening preserves signed reconcile balance", () => {
    expect(hideReconciledOpeningBalance(-1301.96, true)).toBeCloseTo(-1301.96, 2);
    expect(hideReconciledOpeningBalance(759.31, true)).toBeCloseTo(-759.31, 2);
    const rows = buildLedgerRowsFromTimeline(
      [
        {
          date: "2026-06-11",
          description: "CAPITAL ONE ONLINE PYMT",
          amount: "200.00",
          running_balance: "-1101.96",
          account_id: 6,
          status: "CLEARED",
        } as never,
        {
          date: "2026-06-12",
          description: "Cox",
          amount: "-70.00",
          running_balance: "-1171.96",
          account_id: 6,
          status: "CLEARED",
        } as never,
      ],
      "2026-06-30",
      0,
      true,
      -1301.96
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.balance).toBeCloseTo(-1301.96, 2);
    expect(sections.past[0].balance).toBeCloseTo(-1101.96, 2);
    expect(sections.past[1].balance).toBeCloseTo(-1171.96, 2);
  });

  it("show-all uses API running_balance instead of stored reconciled_balance", () => {
    const rows = buildLedgerRowsFromTimeline(
      [
        {
          date: "2026-05-02",
          description: "INTEREST CHARGE-PURCHASES",
          amount: "-4.08",
          type: "OUTFLOW",
          reconciled: true,
          reconciled_balance: "-162.39",
          running_balance: "-162.39",
          account_id: 7,
          status: "RECONCILED",
        } as never,
        {
          date: "2026-05-13",
          description: "CAPITAL ONE ONLINE PYMT",
          amount: "162.39",
          type: "INFLOW",
          reconciled: true,
          // Wrong stored value — must not win over backend running_balance.
          reconciled_balance: "162.39",
          running_balance: "0",
          account_id: 7,
          status: "RECONCILED",
        } as never,
        {
          date: "2026-07-02",
          description: "SandBox Vr",
          amount: "-346.02",
          type: "OUTFLOW",
          reconciled: false,
          running_balance: "-346.02",
          account_id: 7,
          status: "CLEARED",
        } as never,
      ],
      "2026-07-28",
      158.31,
      true,
      null,
      162.39
    );
    const sections = splitLedgerSections(rows);
    // opening -158.31 + (-4.08) = -162.39
    expect(sections.past[0].balance).toBeCloseTo(-162.39, 2);
    // -162.39 + 162.39 = 0
    expect(sections.past[1].balance).toBeCloseTo(0, 2);
    // 0 - 346.02 = -346.02
    expect(sections.past[2].balance).toBeCloseTo(-346.02, 2);
  });

  it("show-all uses API running_balance through reconciled and unreconciled rows", () => {
    const rows = buildLedgerRowsFromTimeline(
      [
        {
          date: "2026-06-02",
          description: "INTEREST CHARGE",
          amount: "-38.18",
          type: "OUTFLOW",
          reconciled: true,
          reconciled_balance: "-1301.96",
          running_balance: "-1301.96",
          account_id: 6,
          status: "RECONCILED",
        } as never,
        {
          date: "2026-06-03",
          description: "ED-3",
          amount: "-550.00",
          type: "OUTFLOW",
          reconciled: false,
          running_balance: "-1851.96",
          account_id: 6,
          status: "CLEARED",
        } as never,
        {
          date: "2026-06-11",
          description: "CAPITAL ONE ONLINE PYMT",
          amount: "200.00",
          type: "INFLOW",
          reconciled: false,
          running_balance: "-1651.96",
          account_id: 6,
          status: "CLEARED",
        } as never,
        {
          date: "2026-06-12",
          description: "Cox",
          amount: "-70.00",
          type: "OUTFLOW",
          reconciled: false,
          running_balance: "-1721.96",
          account_id: 6,
          status: "CLEARED",
        } as never,
      ],
      "2026-06-30",
      1263.78,
      true,
      null,
      -1301.96
    );
    const sections = splitLedgerSections(rows);
    // opening -1263.78 - 38.18 = -1301.96
    expect(sections.past[0].balance).toBeCloseTo(-1301.96, 2);
    expect(sections.past[1].balance).toBeCloseTo(-1851.96, 2);
    expect(sections.past[2].balance).toBeCloseTo(-1651.96, 2);
    expect(sections.past[3].balance).toBeCloseTo(-1721.96, 2);
    expect(sections.today?.balance).toBeCloseTo(-1721.96, 2);
  });

  it("hide-reconciled uses API running_balance on past rows when present", () => {
    const rows = buildLedgerRowsFromTimeline(
      [
        {
          date: "2026-06-26",
          description: "Chewy",
          amount: "-29.01",
          running_balance: "2205.84",
          account_id: 1,
          status: "CLEARED",
        } as never,
        {
          date: "2026-06-28",
          description: "Slim Chickens",
          amount: "-33.84",
          running_balance: "2174.01",
          account_id: 1,
          status: "CLEARED",
        } as never,
        {
          date: "2026-06-29",
          description: "Fry's Food and Drug",
          amount: "-17.91",
          running_balance: "1327.31",
          account_id: 1,
          status: "CLEARED",
        } as never,
      ],
      "2026-06-30",
      0,
      false,
      2234.85
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.balance).toBeCloseTo(2234.85, 2);
    expect(sections.past[0].balance).toBeCloseTo(2205.84, 2);
    expect(sections.past[1].balance).toBeCloseTo(2174.01, 2);
    expect(sections.past[2].balance).toBeCloseTo(1327.31, 2);
  });
});

describe("projectionTimelineRangeForAsOf", () => {
  it("uses a short history window and no long future horizon", () => {
    const today = todayStr();
    const { start, end, as_of } = projectionTimelineRangeForAsOf("2020-06-15");
    expect(as_of).toBe(today);
    expect(start).toBe(addDaysToIsoDate(as_of, -120));
    expect(end).toBe(addDaysToIsoDate(as_of, 1));
  });
});

describe("creditBalanceColorClass", () => {
  it("uses red for credit debt, green for credit, and gray for zero", () => {
    expect(creditBalanceColorClass(true, -351.79)).toBe("text-red-600");
    expect(creditBalanceColorClass(true, 351.79)).toBe("text-green-600");
    expect(creditBalanceColorClass(true, 0)).toBe("text-gray-500");
    expect(creditBalanceColorClass(false, 100)).toBe("text-gray-900");
  });
});

describe("ledgerOpeningBalance", () => {
  it("respects zero starting balance on credit cards", () => {
    expect(ledgerOpeningBalance("0", true)).toBe(0);
    expect(ledgerOpeningBalance("0.00", true)).toBe(0);
    expect(ledgerOpeningBalance(null, true)).toBe(0);
  });
});

describe("resolveLedgerOpening", () => {
  it("derives opening from first timeline row for credit cards", () => {
    const row: TimelineRow = {
      date: "2025-01-01",
      description: "Deposit",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "50",
      type: "INFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 1,
      running_balance: "100",
    };
    expect(resolveLedgerOpening(983.43, row, false)).toBe(50);
  });

  it("buildLedgerRowsFromTimeline uses configured starting balance for bank accounts", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-03-16",
        description: "Chewy",
        account_id: 1,
        account_name: "Chase",
        category_id: null,
        category_name: null,
        amount: "-125.53",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "6890.39",
      },
    ];
    const rows = buildLedgerRowsFromTimeline(timeline, todayStr(), 1805.3, false);
    expect(rows.find((r) => r.type === "starting_balance")?.balance).toBe(1805.3);
    const pastTxn = rows.find((r) => r.type === "transaction_from_timeline");
    expect(pastTxn?.balance).toBeCloseTo(6890.39, 2);
  });
});

describe("openingWhenNoVisibleBalance", () => {
  it("uses the current posted balance when no row explains the old opening", () => {
    expect(
      openingWhenNoVisibleBalance(2402.71, {
        hasVisiblePastBalance: false,
        hasPending: false,
        postedCurrentBalance: 376.13,
      })
    ).toBeCloseTo(376.13, 2);
  });

  it("keeps an older opening when a past balance is visible", () => {
    expect(
      openingWhenNoVisibleBalance(376.13, {
        hasVisiblePastBalance: true,
        hasPending: false,
        postedCurrentBalance: 200,
      })
    ).toBeCloseTo(376.13, 2);
  });

  it("keeps an older opening when pending rows carry the current balance", () => {
    expect(
      openingWhenNoVisibleBalance(376.13, {
        hasVisiblePastBalance: false,
        hasPending: true,
        postedCurrentBalance: 200,
      })
    ).toBeCloseTo(376.13, 2);
  });
});

describe("empty recent ledger", () => {
  it("does not show the pre-reconcile starting balance without the current balance", () => {
    const rows = buildLedgerRowsFromPastAndUpcomingTimeline([], [], "2026-12-09", 2402.71, false, {
      pastOpeningOverride: 2402.71,
      postedCurrentBalance: 376.13,
    });
    const sections = splitLedgerSections(rows);
    expect(sections.past).toHaveLength(0);
    expect(sections.pending).toHaveLength(0);
    expect(sections.start?.balance).toBeCloseTo(376.13, 2);
    expect(sections.today?.type).toBe("today_balance");
    if (sections.today?.type === "today_balance") {
      expect(sections.today.balance).toBeCloseTo(376.13, 2);
    }
    expect(currentBalanceFromLedgerSections(sections)).toBeCloseTo(376.13, 2);
  });
});

describe("accountPostedBalanceOrNull", () => {
  it("returns null when the account payload has no balance", () => {
    expect(accountPostedBalanceOrNull({}, false)).toBeNull();
  });

  it("uses the posted balance rather than a missing field's zero", () => {
    expect(accountPostedBalanceOrNull({ balance: "376.13" }, false)).toBeCloseTo(376.13, 2);
  });
});

describe("accountLedgerDisplayBalance", () => {
  it("uses available_balance for bank accounts", () => {
    expect(
      accountLedgerDisplayBalance({ available_balance: "1385.78", balance: "999" }, false)
    ).toBe(1385.78);
  });

  it("falls back to forecast_summary when balance fields are missing", () => {
    expect(
      accountLedgerDisplayBalance({ forecast_summary: { current_balance: "408.65" } }, false)
    ).toBe(408.65);
  });

  it("uses signed balance when credit balance_owed is stale zero", () => {
    expect(
      accountLedgerDisplayBalance({ balance_owed: "0", balance: "-500.00" }, true)
    ).toBe(-500);
  });
});

describe("currentBalanceFromLedgerSections", () => {
  it("uses last pending row balance when pending rows exist (matches Pending Transactions ending balance)", () => {
    const today = todayStr();
    const sections = splitLedgerSections([
      { type: "starting_balance", balance: 1644 },
      { type: "today_balance", balance: 1048.88 },
      {
        type: "transaction_from_timeline",
        row: { date: today, status: "PLANNED", source: "rule", rule_id: 1 } as never,
        balance: 732.88,
      },
      {
        type: "transaction_from_timeline",
        row: { date: today, status: "PLANNED", source: "rule", rule_id: 2 } as never,
        balance: 282.25,
      },
    ]);
    expect(currentBalanceFromLedgerSections(sections)).toBeCloseTo(282.25, 2);
  });

  it("uses last past balance when no pending rows", () => {
    const sections = splitLedgerSections([
      { type: "starting_balance", balance: 1644 },
      { type: "transaction_from_timeline", row: { date: "2026-07-06" } as never, balance: 1048.88 },
      { type: "today_balance", balance: 1048.88 },
    ]);
    expect(currentBalanceFromLedgerSections(sections)).toBeCloseTo(1048.88, 2);
  });

  it("matches screenshot: current balance is pending ending balance not recent-transactions ending", () => {
    const today = todayStr();
    const yesterday = addDaysToIsoDate(today, -1);
    const timeline: TimelineRow[] = [
      {
        date: today,
        description: "POS DEBIT FRYS",
        account_id: 1,
        amount: "-119.99",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        transaction_id: 1,
        running_balance: "822.05",
      },
      {
        date: yesterday,
        description: "Exeterfina Loan",
        account_id: 1,
        amount: "-393.79",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 10,
        transaction_id: 2,
        running_balance: "428.26",
        balance_after: "428.26",
      },
      {
        date: today,
        description: "ATT - Move to Venture",
        account_id: 1,
        amount: "-316.00",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 11,
        transaction_id: 3,
        running_balance: "112.26",
        balance_after: "112.26",
      },
    ];
    const rows = buildLedgerRowsFromTimeline(timeline, today, 942.04, false);
    const sections = splitLedgerSections(rows);

    expect(sections.today?.balance).toBeCloseTo(822.05, 2);
    expect(sections.pending).toHaveLength(2);
    expect(pendingSectionEndingBalance(rows)).toBeCloseTo(112.26, 2);
    expect(currentBalanceFromLedgerSections(sections)).toBeCloseTo(112.26, 2);
  });
});

describe("firstNegativeFromLedgerFuture", () => {
  it("returns first chronologically negative upcoming row date and balance", () => {
    const today = todayStr();
    const d1 = addDaysToIsoDate(today, 3);
    const d2 = addDaysToIsoDate(today, 10);
    const sections = splitLedgerSections([
      { type: "starting_balance", balance: 1000 },
      { type: "today_balance", balance: 282.25 },
      {
        type: "recurring",
        row: { date: d1, amount: "-100" } as never,
        balance: 182.25,
      },
      {
        type: "recurring",
        row: { date: d2, amount: "-500" } as never,
        balance: -317.75,
      },
    ]);
    expect(firstNegativeFromLedgerFuture(sections.future)).toEqual({
      date: d2,
      balance: -317.75,
    });
  });

  it("returns null when upcoming stays non-negative", () => {
    const today = todayStr();
    const sections = splitLedgerSections([
      { type: "today_balance", balance: 282.25 },
      {
        type: "recurring",
        row: { date: addDaysToIsoDate(today, 4), amount: "100" } as never,
        balance: 382.25,
      },
    ]);
    expect(firstNegativeFromLedgerFuture(sections.future)).toBeNull();
  });
});

describe("formatDateDisplay", () => {
  it("formats ISO date as MM-DD-YY", () => {
    expect(formatDateDisplay("2026-05-23")).toBe("05-23-26");
  });
});

describe("signedTimelineLedgerAmount", () => {
  it("uses the stored amount sign, not row type", () => {
    const row: TimelineRow = {
      date: "2026-08-26",
      description: "Platinum (Platinium)",
      account_id: 1,
      account_name: "Chase",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "100.00",
      type: "OUTFLOW",
      status: "PLANNED",
      source: "actual",
      rule_id: 48,
      transaction_id: 6877,
      running_balance: "0",
    };
    expect(signedTimelineLedgerAmount(row)).toBe(100);
  });

  it("subtracts positive outflow-type amounts from running balance", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-08-25",
        description: "Prior",
        account_id: 1,
        account_name: "Chase",
        category_id: null,
        category_name: null,
        amount: "-57.56",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "0",
      },
      {
        date: "2026-08-26",
        description: "Platinum",
        account_id: 1,
        account_name: "Chase",
        category_id: 1,
        category_name: "Credit Card Payment",
        amount: "100.00",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "actual",
        rule_id: 48,
        transaction_id: 2,
        running_balance: "0",
        balance_after: "42.44",
      },
    ];
    const rows = buildLedgerRowsFromTimeline(timeline, "2026-07-07", 200, false);
    const future = splitLedgerSections(rows).future;
    const platinum = future.find(
      (r) => r.type === "recurring" && r.row.description.includes("Platinum")
    );
    expect(platinum?.balance).toBe(42.44);
  });
});

describe("buildLedgerRowsFromTimeline", () => {
  const today = todayStr();

  it("splits past, today, and future rows", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2020-01-01",
        description: "Old",
        account_id: 1,
        account_name: "Checking",
        category_id: null,
        category_name: null,
        amount: "100",
        type: "INFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "100",
      },
      {
        date: today,
        description: "Today txn",
        account_id: 1,
        account_name: "Checking",
        category_id: null,
        category_name: null,
        amount: "-50",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 2,
        running_balance: "50",
      },
      {
        date: "2099-12-31",
        description: "Future",
        account_id: 1,
        account_name: "Checking",
        category_id: null,
        category_name: null,
        amount: "-10",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 5,
        transaction_id: 3,
        running_balance: "40",
      },
    ];

    const rows = buildLedgerRowsFromTimeline(timeline, today, 0, false);
    const sections = splitLedgerSections(rows);

    expect(sections.start?.type).toBe("starting_balance");
    expect(sections.past).toHaveLength(2);
    expect(sections.today?.balance).toBe(50);
    expect(sections.future).toHaveLength(1);
    expect(sections.future[0].type).toBe("recurring");
  });

  it("puts today planned rule rows in pending expected, not past or forecast", () => {
    const timeline: TimelineRow[] = [
      {
        date: today,
        description: "Geico",
        account_id: 1,
        account_name: "Checking",
        category_id: 10,
        category_name: "Auto Insurance",
        amount: "-403.43",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 1,
        transaction_id: 99,
        running_balance: "800",
      },
      {
        date: today,
        description: "Coffee",
        account_id: 1,
        account_name: "Checking",
        category_id: null,
        category_name: "Food",
        amount: "-5",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 2,
        running_balance: "795",
      },
    ];

    expect(isForecastTimelineRow(timeline[0], today)).toBe(false);
    expect(isForecastTimelineRow(timeline[1], today)).toBe(false);

    const sections = splitLedgerSections(buildLedgerRowsFromTimeline(timeline, today, 0, false));
    expect(sections.past).toHaveLength(1);
    expect(sections.pending).toHaveLength(1);
    expect(sections.future).toHaveLength(0);
    if (sections.pending[0].type === "transaction_from_timeline") {
      expect(sections.pending[0].row.description).toBe("Geico");
    }
  });

  it("uses past opening override when all past rows are hidden", () => {
    const today = todayStr();
    const sections = splitLedgerSections(
      buildLedgerRowsFromTimeline([], today, 0.12, false, 4.15)
    );
    expect(sections.start?.balance).toBeCloseTo(4.15, 2);
    expect(sections.past).toHaveLength(0);
    expect(sections.today?.balance).toBeCloseTo(4.15, 2);
  });

  it("never places projected interest in past section", () => {
    const today = todayStr();
    const pastInterest: TimelineRow = {
      date: addDaysToIsoDate(today, -14),
      description: "Projected Interest",
      account_id: 11,
      account_name: "Amazon",
      category_id: 1,
      category_name: "Interest",
      amount: "-22.71",
      type: "OUTFLOW",
      status: "planned",
      source: "interest",
      rule_id: null,
      transaction_id: null,
      running_balance: "-1022.71",
    };
    const futureInterest: TimelineRow = {
      date: addDaysToIsoDate(today, 14),
      description: "Projected Interest",
      account_id: 11,
      account_name: "Amazon",
      category_id: 1,
      category_name: "Interest",
      amount: "-23.00",
      type: "OUTFLOW",
      status: "planned",
      source: "interest",
      rule_id: null,
      transaction_id: null,
      running_balance: "-1045.71",
    };
    expect(isProjectedInterestRow(pastInterest)).toBe(true);
    expect(isPastTimelineRow(pastInterest, today)).toBe(false);
    expect(isPastTimelineRow(futureInterest, today)).toBe(false);
    expect(isForecastTimelineRow(futureInterest, today)).toBe(true);

    const sections = splitLedgerSections(
      buildLedgerRowsFromTimeline([pastInterest, futureInterest], today, 1000, true)
    );
    expect(sections.past).toHaveLength(0);
    expect(sections.future).toHaveLength(1);
    if (sections.future[0].type === "recurring") {
      expect(sections.future[0].row.description).toBe("Projected Interest");
    }
  });

  it("recomputes bank balance on visible past rows when duplicate planned is hidden", () => {
    const gyro: TimelineRow = {
      date: today,
      description: "Gyro Grill",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-46.96",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 10,
      running_balance: "1385.78",
    };
    const plannedPay: TimelineRow = {
      date: today,
      description: "Amazon",
      account_id: 1,
      account_name: "Chase",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "-100",
      type: "OUTFLOW",
      status: "PLANNED",
      source: "rule",
      rule_id: 9,
      transaction_id: 20,
      running_balance: "1285.78",
      financially_active: false,
    };
    const clearedPay: TimelineRow = {
      date: today,
      description: "Amazon",
      account_id: 1,
      account_name: "Chase",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "-100",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 21,
      running_balance: "1185.78",
    };
    const frys: TimelineRow = {
      date: today,
      description: "Frys",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-177.13",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 22,
      running_balance: "1008.65",
    };
    const opening = 1385.78 + 46.96;
    const sections = splitLedgerSections(
      buildLedgerRowsFromTimeline([gyro, plannedPay, clearedPay, frys], today, opening, false)
    );
    const pastBalances = sections.past
      .filter((r) => r.type === "transaction_from_timeline")
      .map((r) => (r.type === "transaction_from_timeline" ? r.balance : 0));
    expect(pastBalances).toHaveLength(3);
    expect(pastBalances[0]).toBeCloseTo(1385.78, 2);
    expect(pastBalances[1]).toBeCloseTo(1185.78, 2);
    expect(pastBalances[2]).toBeCloseTo(1008.65, 2);
    expect(sections.today?.balance).toBeCloseTo(1008.65, 2);
  });

  it("drops superseded planned row when cleared payment exists same day", () => {
    const planned: TimelineRow = {
      date: today,
      description: "Amazon",
      account_id: 11,
      account_name: "Amazon",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "100",
      type: "INFLOW",
      status: "PLANNED",
      source: "rule",
      rule_id: 9,
      transaction_id: 20,
      running_balance: "-251.79",
    };
    const cleared: TimelineRow = {
      date: today,
      description: "Amazon",
      account_id: 11,
      account_name: "Amazon",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "100",
      type: "INFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 21,
      running_balance: "-351.79",
    };
    expect(isSupersededPlannedTimelineRow(planned, [planned, cleared])).toBe(true);
    expect(isSupersededPlannedTimelineRow(cleared, [planned, cleared])).toBe(false);
  });

  it("does not invent opening balance from signed API running_balance", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2025-12-09",
        description: "Amazon",
        account_id: 11,
        account_name: "Amazon",
        category_id: null,
        category_name: null,
        amount: "-32.74",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "-32.74",
      },
    ];
    const sections = splitLedgerSections(buildLedgerRowsFromTimeline(timeline, today, 0, true));
    expect(sections.start).toBeNull();
    expect(sections.past[0].type).toBe("transaction_from_timeline");
    if (sections.past[0].type === "transaction_from_timeline") {
      expect(sections.past[0].balance).toBeCloseTo(-32.74, 2);
    }
  });

  it("recomputes past balance when a duplicate payment is hidden in forecast", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-05-14",
        description: "Amazon",
        account_id: 11,
        account_name: "Amazon",
        category_id: null,
        category_name: null,
        amount: "-10.91",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 2,
        running_balance: "-451.79",
      },
      {
        date: today,
        description: "Amazon",
        account_id: 11,
        account_name: "Amazon",
        category_id: 1,
        category_name: "Credit Card Payment",
        amount: "100",
        type: "INFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 9,
        transaction_id: 20,
        running_balance: "-251.79",
        financially_active: false,
      },
      {
        date: today,
        description: "Amazon",
        account_id: 11,
        account_name: "Amazon",
        category_id: 1,
        category_name: "Credit Card Payment",
        amount: "100",
        type: "INFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 21,
        running_balance: "-351.79",
      },
    ];

    const sections = splitLedgerSections(buildLedgerRowsFromTimeline(timeline, today, 0, true));
    const lastPast = sections.past[sections.past.length - 1];
    expect(lastPast.type).toBe("transaction_from_timeline");
    if (lastPast.type === "transaction_from_timeline") {
      expect(lastPast.balance).toBeCloseTo(-351.79, 2);
    }
    expect(sections.today?.balance).toBeCloseTo(-351.79, 2);
    expect(sections.future).toHaveLength(0);
  });
});

describe("applyTimelineAmountToBalance credit overpayment", () => {
  it("keeps positive credit after payment exceeds debt", () => {
    let running = -27.8;
    running = applyTimelineAmountToBalance(running, 620, true);
    expect(running).toBeCloseTo(592.2, 2);
    running = applyTimelineAmountToBalance(running, -619.2, true);
    expect(running).toBeCloseTo(-27, 2);
  });
});

describe("creditSignedOpeningBalance", () => {
  it("negates positive opening debt for signed credit balance", () => {
    expect(creditSignedOpeningBalance("110.01")).toBeCloseTo(-110.01, 2);
    expect(creditSignedOpeningBalance("0")).toBe(0);
    expect(creditSignedOpeningBalance(null)).toBe(0);
  });
});

describe("accountTimelineRunningBalanceAsOfDate", () => {
  it("reads the Balance-column running_balance for the last row on/before as-of", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-09-04",
        description: "Cursor",
        account_id: 5,
        account_name: "Venture",
        category_id: null,
        category_name: null,
        amount: "-65.52",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 1,
        transaction_id: 10,
        running_balance: "-1959.38",
      },
      {
        date: "2026-09-10",
        description: "Credit Card Pmt (Venture)",
        account_id: 5,
        account_name: "Venture",
        category_id: 1,
        category_name: "Credit Card Payment",
        amount: "650",
        type: "INFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 2,
        transaction_id: 11,
        running_balance: "-1309.38",
      },
    ];
    expect(accountTimelineRunningBalanceAsOfDate(timeline, 5, "2026-09-10")).toBeCloseTo(-1309.38, 2);
    expect(creditOwedFromSignedBalance(-1309.38)).toBeCloseTo(1309.38, 2);
    expect(creditOwedAsOfDateFromTimeline(timeline, 5, "2026-09-10")).toBeCloseTo(1309.38, 2);
  });
});

describe("creditOwedAsOfDateFromTimeline", () => {
  const today = todayStr();

  it("uses opening balance when card timeline has no rows", () => {
    expect(
      creditOwedAsOfDateFromTimeline([], 40, "2026-06-26", new Set(), -110.01)
    ).toBeCloseTo(110.01, 2);
  });

  it("returns owed as abs of negative signed balance through as-of date", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-05-20",
        description: "Charge",
        account_id: 5,
        account_name: "Savor",
        category_id: null,
        category_name: null,
        amount: "-500",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "-500",
      },
      {
        date: today,
        description: "Payment",
        account_id: 5,
        account_name: "Savor",
        category_id: null,
        category_name: null,
        amount: "200",
        type: "INFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 2,
        running_balance: "-300",
      },
    ];
    expect(creditOwedAsOfDateFromTimeline(timeline, 5, today, new Set())).toBeCloseTo(300, 2);
  });

  it("excludes edited payment and superseded planned duplicate on payment date", () => {
    const payDate = "2026-05-25";
    const planned: TimelineRow = {
      date: payDate,
      description: "Credit Card Pmt",
      account_id: 5,
      account_name: "Savor",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "350",
      type: "INFLOW",
      status: "PLANNED",
      source: "rule",
      rule_id: 9,
      transaction_id: 20,
      running_balance: "-150",
      financially_active: false,
    };
    const cleared: TimelineRow = {
      date: payDate,
      description: "Credit Card Pmt",
      account_id: 5,
      account_name: "Savor",
      category_id: 1,
      category_name: "Credit Card Payment",
      amount: "350",
      type: "INFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: 9,
      transaction_id: 21,
      running_balance: "-500",
    };
    const charge: TimelineRow = {
      date: "2026-05-24",
      description: "Store",
      account_id: 5,
      account_name: "Savor",
      category_id: null,
      category_name: null,
      amount: "-500",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 10,
      running_balance: "-500",
    };
    const timeline = [charge, planned, cleared];
    const exclude = new Set([21]);
    const signed = creditCardSignedBalanceAtDate(timeline, 5, payDate, exclude);
    expect(signed).toBeCloseTo(-500, 2);
    expect(creditOwedAsOfDateFromTimeline(timeline, 5, payDate, exclude)).toBeCloseTo(500, 2);
  });

  it("includes projected interest through the payment date so payoff matches the ledger", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-08-01",
        description: "United Healthcare",
        account_id: 5,
        account_name: "Savor",
        category_id: null,
        category_name: null,
        amount: "-630.81",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 9,
        running_balance: "-630.81",
      },
      {
        date: "2026-08-02",
        description: "Projected Interest",
        account_id: 5,
        account_name: "Savor",
        category_id: null,
        category_name: "Interest",
        amount: "-43.09",
        type: "OUTFLOW",
        status: "PLANNED",
        source: "interest",
        rule_id: null,
        transaction_id: null,
        running_balance: "-673.90",
      },
      {
        date: "2026-08-26",
        description: "Credit card pmt",
        account_id: 5,
        account_name: "Savor",
        category_id: 1,
        category_name: "Credit Card Payment",
        amount: "630.81",
        type: "INFLOW",
        status: "PLANNED",
        source: "actual",
        rule_id: null,
        transaction_id: 11,
        running_balance: "-43.09",
      },
    ];
    // Without interest this would be $630.81; with interest it matches the ledger ($673.90).
    expect(
      creditOwedAsOfDateFromTimeline(timeline, 5, "2026-08-26", new Set([11]))
    ).toBeCloseTo(673.9, 2);
  });
  it("excludes projected same-rule card payment with no transaction_id", () => {
    const timeline: TimelineRow[] = [
      {
        date: "2026-07-31",
        description: "Amazon",
        account_id: 11,
        account_name: "Amazon",
        category_id: null,
        category_name: null,
        amount: "-7.28",
        type: "OUTFLOW",
        status: "CLEARED",
        source: "actual",
        rule_id: null,
        transaction_id: 1,
        running_balance: "-356.73",
      },
      {
        date: "2026-08-21",
        description: "Amazon C/C Payment (Amazon)",
        account_id: 11,
        account_name: "Amazon",
        category_id: 55,
        category_name: "Credit Card Payment",
        amount: "40",
        type: "INFLOW",
        status: "PLANNED",
        source: "rule",
        rule_id: 29,
        transaction_id: null,
        running_balance: "-316.73",
      },
    ];
    expect(
      creditOwedAsOfDateFromTimeline(timeline, 11, "2026-08-21", new Set(), null, {
        ruleId: 29,
        date: "2026-08-21",
      })
    ).toBeCloseTo(356.73, 2);
  });
});

describe("buildLedgerRows fallback", () => {
  it("uses backend running_balance when computing fallback ledger balances", () => {
    const rows = buildLedgerRows(
      [
        {
          id: 1,
          date: "2024-01-01",
          payee: "Groceries",
          amount: "50",
          direction: "OUTFLOW",
          running_balance: "-50",
        } as never,
        {
          id: 2,
          date: "2024-01-02",
          payee: "Paycheck",
          amount: "100",
          direction: "INFLOW",
          running_balance: "50",
        } as never,
      ],
      0,
      "USD",
      false
    );

    const outflowRow = rows.find((r) => r.type === "transaction" && r.txn.id === 1);
    const inflowRow = rows.find((r) => r.type === "transaction" && r.txn.id === 2);

    expect(outflowRow?.balance).toBeCloseTo(-50, 2);
    expect(inflowRow?.balance).toBeCloseTo(50, 2);
  });

  it("inserts today balance before first future transaction", () => {
    const futureDate = "2099-06-01";
    const rows = buildLedgerRows(
      [
        {
          id: 1,
          date: "2020-01-01",
          payee: "Deposit",
          amount: "100",
          direction: "INFLOW",
        } as never,
        {
          id: 2,
          date: futureDate,
          payee: "Rent",
          amount: "-50",
          direction: "OUTFLOW",
        } as never,
      ],
      0,
      "USD",
      false
    );
    const todayIdx = rows.findIndex((r) => r.type === "today_balance");
    const futureIdx = rows.findIndex((r) => r.type === "transaction" && r.txn.date === futureDate);
    expect(todayIdx).toBeGreaterThan(-1);
    expect(todayIdx).toBeLessThan(futureIdx);
  });

  it("routes future fallback transactions to forecast section", () => {
    const today = todayStr();
    const futureDate = addDaysToIsoDate(today, 30);
    const rows = buildLedgerRows(
      [
        {
          id: 1,
          date: today,
          payee: "Today charge",
          amount: "-10",
          direction: "OUTFLOW",
        } as never,
        {
          id: 2,
          date: futureDate,
          payee: "Save for Rent",
          amount: "680",
          direction: "INFLOW",
        } as never,
      ],
      906.52,
      "USD",
      false
    );
    const sections = splitLedgerSections(rows);
    expect(sections.start?.type).toBe("starting_balance");
    expect(sections.start?.balance).toBe(906.52);
    expect(sections.past).toHaveLength(1);
    expect(sections.future).toHaveLength(1);
  });

  it("uses account starting balance and API balance for today row in fallback", () => {
    const today = todayStr();
    const rows = buildLedgerRows(
      [{ id: 1, date: today, payee: "Coffee", amount: "-10", direction: "OUTFLOW" } as never],
      1805.3,
      "USD",
      false,
      1923.99
    );
    expect(rows.find((r) => r.type === "starting_balance")?.balance).toBe(1805.3);
    expect(rows.find((r) => r.type === "today_balance")?.balance).toBe(1923.99);
  });
});

describe("timelineHasAccountRows", () => {
  it("returns false for empty or missing timeline", () => {
    expect(timelineHasAccountRows(undefined, 1)).toBe(false);
    expect(timelineHasAccountRows([], 1)).toBe(false);
  });

  it("returns true when rows exist for the account", () => {
    expect(
      timelineHasAccountRows(
        [{ account_id: 1, date: "2026-01-01", amount: "1", description: "x" } as TimelineRow],
        1
      )
    ).toBe(true);
    expect(
      timelineHasAccountRows(
        [{ account_id: 2, date: "2026-01-01", amount: "1", description: "x" } as TimelineRow],
        1
      )
    ).toBe(false);
  });
});

describe("lowestProjectedFromLedgerFuture", () => {
  it("returns the minimum running balance and its date from forecast rows", () => {
    const future = [
      { type: "recurring" as const, row: { date: "2026-07-02" } as TimelineRow, balance: 129.35 },
      { type: "recurring" as const, row: { date: "2026-07-03" } as TimelineRow, balance: 49.89 },
      { type: "recurring" as const, row: { date: "2026-07-10" } as TimelineRow, balance: 200 },
    ];
    expect(lowestProjectedFromLedgerFuture(future)).toEqual({
      balance: 49.89,
      date: "2026-07-03",
    });
  });
});

describe("shouldHighlightUnmatchedScheduledRow", () => {
  const plannedChewy: TimelineRow = {
    date: "2026-06-14",
    description: "Chewy",
    account_id: 1,
    account_name: "Chase",
    category_id: 1,
    category_name: "Dog Food",
    amount: "-79.46",
    type: "OUTFLOW",
    status: "PLANNED",
    source: "rule",
    rule_id: 10,
    transaction_id: null,
    running_balance: "3228.53",
  };

  const plannedAtt: TimelineRow = {
    ...plannedChewy,
    date: "2026-06-15",
    description: "ATT",
    amount: "-250.00",
    rule_id: 11,
  };

  const importedPypl: TimelineRow = {
    date: "2026-06-15",
    description: "PYPL PAYMTHLY",
    account_id: 1,
    account_name: "Chase",
    category_id: null,
    category_name: null,
    amount: "-36.88",
    type: "OUTFLOW",
    status: "CLEARED",
    source: "actual",
    rule_id: null,
    transaction_id: 99,
    txn_source: "plaid",
    running_balance: "3000",
  };

  it("highlights payroll when bank posts one day before the automation date", () => {
    const payrollDesc = "2930 JOHN GALT S PAYROLL PPD ID: 14409866";
    const plannedPayroll: TimelineRow = {
      date: "2026-06-19",
      description: payrollDesc,
      account_id: 1,
      account_name: "Chase",
      category_id: 2,
      category_name: "Paycheck / Salary",
      amount: "1835.52",
      type: "INFLOW",
      status: "PLANNED",
      source: "actual",
      txn_source: "rule",
      rule_id: 5,
      transaction_id: 200,
      running_balance: "3976.70",
    };
    const importedPayroll: TimelineRow = {
      date: "2026-06-18",
      description: payrollDesc,
      account_id: 1,
      account_name: "Chase",
      category_id: 2,
      category_name: "Paycheck / Salary",
      amount: "1835.52",
      type: "INFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 201,
      txn_source: "plaid",
      running_balance: "2361.21",
    };
    const timeline = [importedPayroll, plannedPayroll];
    expect(isSupersededPlannedTimelineRow(plannedPayroll, timeline)).toBe(false);
    expect(shouldHighlightUnmatchedScheduledRow(plannedPayroll, timeline)).toBe(true);
  });

  it("highlights when matching import exists within date window", () => {
    const importedChewy: TimelineRow = {
      date: "2026-06-14",
      description: "CHEWY INC",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-79.46",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 98,
      txn_source: "plaid",
      running_balance: "3100",
    };
    const timeline = [plannedChewy, importedChewy];
    expect(shouldHighlightUnmatchedScheduledRow(plannedChewy, timeline)).toBe(true);
  });

  it("does not highlight when a same-day import superseded the planned row", () => {
    const matched: TimelineRow = {
      date: "2026-06-15",
      description: "ATT",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-250.00",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: 11,
      transaction_id: 100,
      running_balance: "2900",
    };
    const timeline = [plannedAtt, matched];
    expect(shouldHighlightUnmatchedScheduledRow(plannedAtt, timeline)).toBe(false);
  });

  it("highlights materialized PLANNED rule rows when a matching import exists", () => {
    const materialized: TimelineRow = {
      date: "2026-06-14",
      description: "Chewy",
      account_id: 1,
      account_name: "Chase",
      category_id: 1,
      category_name: "Dog Food",
      amount: "-79.46",
      type: "OUTFLOW",
      status: "PLANNED",
      source: "actual",
      txn_source: "rule",
      rule_id: 34,
      transaction_id: 900,
      running_balance: "3228.53",
    };
    const importedChewy: TimelineRow = {
      date: "2026-06-14",
      description: "CHEWY INC",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-79.46",
      type: "OUTFLOW",
      status: "CLEARED",
      source: "actual",
      rule_id: null,
      transaction_id: 901,
      txn_source: "plaid",
      running_balance: "3200",
    };
    const timeline = [materialized, importedChewy];
    expect(shouldHighlightUnmatchedScheduledRow(materialized, timeline)).toBe(true);
  });

  it("does not highlight when a matched sibling rule row already absorbed the import", () => {
    const payrollDesc = "2930 JOHN GALT S PAYROLL PPD ID: 14409866";
    const matchedSibling: TimelineRow = {
      date: "2026-06-18",
      description: payrollDesc,
      account_id: 1,
      account_name: "Chase",
      category_id: 2,
      category_name: "Paycheck / Salary",
      amount: "1835.52",
      type: "INFLOW",
      status: "PLANNED",
      source: "actual",
      txn_source: "rule",
      rule_id: 46,
      import_match_status: "matched",
      transaction_id: 5936,
      running_balance: "2381.21",
    };
    const shadowScheduled: TimelineRow = {
      date: "2026-06-19",
      description: payrollDesc,
      account_id: 1,
      account_name: "Chase",
      category_id: 2,
      category_name: "Paycheck / Salary",
      amount: "1835.52",
      type: "INFLOW",
      status: "PLANNED",
      source: "actual",
      txn_source: "rule",
      rule_id: 46,
      transaction_id: 6444,
      running_balance: "3176.24",
    };
    const timeline = [matchedSibling, shadowScheduled];
    expect(shouldHighlightUnmatchedScheduledRow(shadowScheduled, timeline)).toBe(false);
  });

  it("does not highlight when the scheduled row is already matched to a bank import", () => {
    const matched: TimelineRow = {
      date: "2026-06-15",
      description: "POS DEBIT HENRY MEDS",
      account_id: 1,
      account_name: "Chase",
      category_id: null,
      category_name: null,
      amount: "-99.00",
      type: "OUTFLOW",
      status: "PLANNED",
      source: "actual",
      txn_source: "rule",
      import_match_status: "matched",
      rule_id: 42,
      transaction_id: 6119,
      running_balance: "3000",
    };
    const timeline = [matched, importedPypl];
    expect(shouldHighlightUnmatchedScheduledRow(matched, timeline)).toBe(false);
  });

  it("does not highlight transfer leg already confirmed by bank import", () => {
    const matchedTransferLeg: TimelineRow = {
      date: "2026-03-20",
      description: "Credit Card Payment",
      account_id: 2,
      account_name: "Savor",
      category_id: null,
      category_name: null,
      amount: "1100.00",
      type: "INFLOW",
      status: "PLANNED",
      source: "actual",
      transfer_group_id: 99,
      plaid_transaction_id: "pl-savor-in",
      import_match_status: "matched",
      transaction_id: 7001,
      running_balance: "0",
    };
    expect(shouldHighlightUnmatchedScheduledRow(matchedTransferLeg, [matchedTransferLeg])).toBe(false);
  });
});
