import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const source = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "ledgerSectionTone.ts"),
  "utf8"
);

describe("ledgerSectionColors", () => {
  it("keeps bold Recent headers and much lighter Recent rows", () => {
    expect(source).toMatch(/headerBackgroundColor: "#93C5FD"/);
    expect(source).toMatch(/rowBackgroundColor: "#EFF6FF"/);
  });

  it("uses Flow navy and Sight teal from the wordmark, not orange or mint", () => {
    expect(source).toMatch(/BRAND_COLORS\.navy/);
    expect(source).toMatch(/BRAND_COLORS\.teal/);
    expect(source).not.toMatch(/#FED7AA|#99F6E4|#C2410C/);
  });

  it("splits header and row fills", () => {
    expect(source).toMatch(/headerBackgroundColor/);
    expect(source).toMatch(/rowBackgroundColor/);
    expect(source).toMatch(/headerForegroundColor/);
  });
});
