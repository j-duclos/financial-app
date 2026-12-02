import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  COLLAPSED_LEDGER_ROWS,
  LEDGER_SECTION_SURFACE,
  ledgerSectionExpandTooltip,
} from "./ledgerTableLayout";

const dir = dirname(fileURLToPath(import.meta.url));

describe("ledgerSectionExpandTooltip", () => {
  it("describes past expand and collapse", () => {
    expect(ledgerSectionExpandTooltip("past", false)).toContain("Expand past");
    expect(ledgerSectionExpandTooltip("past", true)).toContain(
      `${COLLAPSED_LEDGER_ROWS}-row preview`
    );
  });

  it("describes forecast expand and collapse", () => {
    expect(ledgerSectionExpandTooltip("forecast", false)).toContain("Expand forecast");
    expect(ledgerSectionExpandTooltip("forecast", true)).toContain(
      `${COLLAPSED_LEDGER_ROWS}-row preview`
    );
  });
});

describe("ledger section surfaces", () => {
  it("uses distinct washes for recent, pending, and upcoming", () => {
    expect(LEDGER_SECTION_SURFACE.past.section).toContain("blue-50");
    expect(LEDGER_SECTION_SURFACE.expected.section).toContain("#F4F6F8");
    expect(LEDGER_SECTION_SURFACE.future.section).toContain("#F3FAFB");
  });

  it("paints section bodies, not only headers", () => {
    const past = readFileSync(join(dir, "PastSection.tsx"), "utf8");
    const pending = readFileSync(join(dir, "PendingExpectedSection.tsx"), "utf8");
    const upcoming = readFileSync(join(dir, "ForecastCardsSection.tsx"), "utf8");
    expect(past).toMatch(/LEDGER_SECTION_SURFACE\.past/);
    expect(pending).toMatch(/LEDGER_SECTION_SURFACE\.expected/);
    expect(upcoming).toMatch(/LEDGER_SECTION_SURFACE\.future/);
    expect(pending).not.toMatch(/bg-white/);
    expect(upcoming).not.toMatch(/bg-white/);
  });
});
