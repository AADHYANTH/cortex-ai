import { expect, test } from "@playwright/test";

import { PASSWORD, register, trackPageErrors } from "../helpers";

test("a new account signs up, keeps its session and can sign out", async ({ page }) => {
  const errors = trackPageErrors(page);
  const email = await register(page);

  await page.reload();
  await expect(page.getByRole("link", { name: "Overview" })).toBeVisible();

  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: /settings/i })).toBeVisible();

  await page.locator("main").getByRole("button", { name: /sign out/i }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await expect(page).toHaveURL(/\/$/);
  expect(errors).toEqual([]);
});

test("a signed-out visitor is redirected away from the console", async ({ page }) => {
  await page.goto("/search");
  await expect(page).toHaveURL(/\/login\?next=%2Fsearch/);
  await expect(page.getByRole("heading", { name: /sign in to your workspace/i })).toBeVisible();
});
