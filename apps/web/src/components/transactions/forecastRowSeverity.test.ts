import { describe, expect, it } from "vitest";
import { forecastRowSeverityClasses, unmatchedScheduleRowClasses } from "./forecastRowSeverity";

describe("forecastRowSeverityClasses", () => {
  it("uses a light Sight wash for healthy forecast rows", () => {
    const c = forecastRowSeverityClasses({
      balance: 500,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: false,
    });
    expect(c.backgroundClass).toBe("bg-[#F3FAFB]");
    expect(c.borderClass).toBe("border-b border-[#D5EBEE]");
  });

  it("uses a stronger amber when below buffer", () => {
    const c = forecastRowSeverityClasses({
      balance: 50,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: false,
    });
    expect(c.backgroundClass).toBe("bg-amber-100/90");
  });

  it("uses red background when negative", () => {
    const c = forecastRowSeverityClasses({
      balance: -10,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: false,
    });
    expect(c.backgroundClass).toBe("bg-red-50/40");
  });

  it("skips buffer coloring for credit accounts", () => {
    const c = forecastRowSeverityClasses({
      balance: 50,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: true,
    });
    expect(c.backgroundClass).toBe("bg-[#F3FAFB]");
  });

  it("uses sky tint for unmatched scheduled rows", () => {
    const c = unmatchedScheduleRowClasses();
    expect(c.backgroundClass).toContain("sky");
    expect(c.borderClass).toContain("border-sky");
  });

  it("applies sky unmatched highlight over the healthy upcoming wash", () => {
    const base = forecastRowSeverityClasses({
      balance: 500,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: false,
    });
    const merged = unmatchedScheduleRowClasses(base);
    expect(merged.backgroundClass).toContain("sky");
  });

  it("keeps critical severity background when merging schedule highlight", () => {
    const base = forecastRowSeverityClasses({
      balance: -10,
      rowDate: "2026-06-01",
      minimumBuffer: 100,
      isCredit: false,
    });
    const merged = unmatchedScheduleRowClasses(base);
    expect(merged.backgroundClass).toBe(base.backgroundClass);
    expect(merged.borderClass).toContain("border-sky");
  });
});
