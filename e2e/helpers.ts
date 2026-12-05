import { expect, type Page } from "@playwright/test";

export const PASSWORD = "correct-horse-9";

export function uniqueEmail(prefix = "e2e"): string {
  return `${prefix}-${Date.now()}-${Math.floor(Math.random() * 1000)}@example.com`;
}

/** Registers a new workspace through the real sign-up form and lands on the dashboard. */
export async function register(page: Page, email = uniqueEmail()): Promise<string> {
  await page.goto("/login?mode=register");
  await page.fill("#name", "E2E User");
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await expect(page).toHaveURL(/\/$/, { timeout: 20_000 });
  await expect(page.getByRole("link", { name: "Overview" })).toBeVisible();
  return email;
}

/** Collects uncaught page errors so a spec can assert the app stayed healthy. */
export function trackPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}
