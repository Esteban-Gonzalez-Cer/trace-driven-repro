import { describe, expect, it } from "vitest";

import { ConfigError, readConfig } from "../config";
import { ago, safePrUrl, startOfUtcDay } from "../format";
import { passwordProblem } from "../password";

const URL = "https://abcdefghijklmnop.supabase.co";

describe("readConfig", () => {
  it("takes a project URL and a publishable key", () => {
    expect(readConfig({ VITE_SUPABASE_URL: `${URL}/`, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x" })).toEqual({
      url: URL,
      key: "sb_publishable_x",
      appSlug: null,
    });
    expect(
      readConfig({ VITE_SUPABASE_URL: URL, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x", VITE_GITHUB_APP_SLUG: "my-app" }).appSlug,
    ).toBe("my-app");
  });

  it.each(["My App", "../x", "a/b", "x".repeat(40)])("refuses the App name %s", (slug) => {
    expect(() =>
      readConfig({ VITE_SUPABASE_URL: URL, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x", VITE_GITHUB_APP_SLUG: slug }),
    ).toThrow(/VITE_GITHUB_APP_SLUG/);
  });

  it.each([
    ["sb_secret_abc", /SECRET key/],
    ["eyJ.service_role.x", /SECRET key/],
    ["anything-else", /publishable key/],
    ["", /publishable key/],
  ])("refuses the key %s", (key, message) => {
    expect(() => readConfig({ VITE_SUPABASE_URL: URL, VITE_SUPABASE_PUBLISHABLE_KEY: key })).toThrow(message);
  });

  it.each(["http://abcdefghijklmnop.supabase.co", "https://evil.example", `${URL}.evil.example`, "https://x.supabase.co", ""])(
    "refuses the URL %s",
    (url) => {
      expect(() => readConfig({ VITE_SUPABASE_URL: url, VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x" })).toThrow(
        ConfigError,
      );
    },
  );

  it("takes a local Supabase for development", () => {
    expect(readConfig({ VITE_SUPABASE_URL: "http://127.0.0.1:54321", VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x" }).url).toBe(
      "http://127.0.0.1:54321",
    );
  });
});

describe("safePrUrl", () => {
  it.each([
    ["https://github.com/o/r/pull/1", "https://github.com/o/r/pull/1"],
    ["http://github.com/o/r/pull/1", null],
    ["javascript:alert(1)", null],
    ["https://github.com.evil.example/x", null],
    ["https://user@github.com/x", null],
    ["not a url", null],
    [null, null],
  ])("%s → %s", (url, expected) => {
    expect(safePrUrl(url)).toBe(expected);
  });
});

describe("format", () => {
  it("says how long ago", () => {
    const now = Date.parse("2026-12-04T12:00:00Z");
    expect(ago("2026-12-04T11:59:30Z", now)).toBe("30s ago");
    expect(ago("2026-12-04T11:00:00Z", now)).toBe("1h ago");
    expect(ago("2026-12-02T12:00:00Z", now)).toBe("2d ago");
  });

  it("counts the day in UTC", () => {
    expect(startOfUtcDay(new Date("2026-12-04T23:30:00-05:00"))).toBe("2026-12-05T00:00:00.000Z");
  });

  it("checks password rules", () => {
    expect(passwordProblem("Short1")).not.toBeNull();
    expect(passwordProblem("alllowercase1")).not.toBeNull();
    expect(passwordProblem("Long-enough-1")).toBeNull();
  });
});
