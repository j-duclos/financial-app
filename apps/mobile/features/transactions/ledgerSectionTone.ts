import { BRAND_COLORS } from "@budget-app/shared";
import type { AppTheme } from "@/theme";

export type LedgerSectionTone = "recent" | "pending" | "upcoming";

export type LedgerSectionColors = {
  headerBackgroundColor: string;
  rowBackgroundColor: string;
  accentColor: string;
  headerForegroundColor: string;
};

/**
 * Headers keep a solid identity color; rows are a much lighter wash.
 * Recent = bold app blue. Pending = Flow navy. Upcoming = Sight teal from the wordmark.
 */
const LIGHT: Record<LedgerSectionTone, LedgerSectionColors> = {
  recent: {
    headerBackgroundColor: "#93C5FD",
    rowBackgroundColor: "#EFF6FF",
    accentColor: "#1D4ED8",
    headerForegroundColor: "#0F172A",
  },
  pending: {
    headerBackgroundColor: BRAND_COLORS.navy,
    rowBackgroundColor: "#F4F6F8",
    accentColor: BRAND_COLORS.navy,
    headerForegroundColor: "#FFFFFF",
  },
  upcoming: {
    headerBackgroundColor: BRAND_COLORS.teal,
    rowBackgroundColor: "#F3FAFB",
    accentColor: BRAND_COLORS.teal,
    headerForegroundColor: "#FFFFFF",
  },
};

const DARK: Record<LedgerSectionTone, LedgerSectionColors> = {
  recent: {
    headerBackgroundColor: "#1E40AF",
    rowBackgroundColor: "#1E3A5F",
    accentColor: "#93C5FD",
    headerForegroundColor: "#F8FAFC",
  },
  pending: {
    headerBackgroundColor: BRAND_COLORS.navy,
    rowBackgroundColor: "#152033",
    accentColor: "#93C5FD",
    headerForegroundColor: "#F8FAFC",
  },
  upcoming: {
    headerBackgroundColor: "#0A6F7A",
    rowBackgroundColor: "#14333A",
    accentColor: "#5EEAD4",
    headerForegroundColor: "#F8FAFC",
  },
};

export function ledgerSectionColors(theme: AppTheme, tone: LedgerSectionTone): LedgerSectionColors {
  return (theme.mode === "dark" ? DARK : LIGHT)[tone];
}
