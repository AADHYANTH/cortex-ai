import { expect, test } from "@playwright/test";

import { register, trackPageErrors } from "../helpers";

test("every console page renders with no uncaught errors", async ({ page }) => {
  const errors = trackPageErrors(page);
  await register(page);

  const routes: Array<[string, RegExp]> = [
    ["/", /knowledge state|overview/i],
    ["/documents", /documents/i],
    ["/search", /search your indexed sources|search/i],
    ["/chat", /ask cortex/i],
    ["/graph", /knowledge graph|graph/i],
    ["/memory", /memory/i],
    ["/sync", /sync/i],
    ["/github", /github/i],
    ["/research", /research/i],
    ["/settings", /settings/i],
  ];

  for (const [route, heading] of routes) {
    await page.goto(route);
    await expect(page.locator("main")).toContainText(heading);
    await expect(page.locator("body")).not.toContainText("Application error");
  }

  expect(errors).toEqual([]);
});
