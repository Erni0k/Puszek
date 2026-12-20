import { describe, expect, it } from "vitest";
import { withQuery } from "./api/client";
import { dayRange, dayStart } from "./moderation";

describe("query helpers", () => {
  it("leaves out empty values", () => {
    const query = { user_id: "", action: undefined, page: 2, text: "a b&c" };
    expect(withQuery("/api/cases", query)).toBe("/api/cases?page=2&text=a+b%26c");
    expect(withQuery("/api/cases", {})).toBe("/api/cases");
  });

  it("turns days into an inclusive range", () => {
    const { since, until } = dayRange("2026-12-01", "2026-12-01");
    expect(new Date(until ?? "").getTime() - new Date(since ?? "").getTime()).toBe(86_400_000);
    expect(dayStart("")).toBeUndefined();
    expect(dayStart("not a day")).toBeUndefined();
  });
});
