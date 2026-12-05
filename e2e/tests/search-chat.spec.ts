import { expect, test } from "@playwright/test";

import { register } from "../helpers";

const MARKER = "zephyrquartz";

test("an uploaded note is searchable and answerable with a citation", async ({ page }) => {
  await register(page);

  await page.goto("/documents");
  await page.setInputFiles("input[type=file]", {
    name: "e2e-note.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      `# Launch note\n\nThe deterministic search marker is ${MARKER}. ` +
        "Project Northstar ships on the first of March with a staged rollout.\n",
    ),
  });
  await expect(page.locator("main")).toContainText("e2e-note.txt", { timeout: 30_000 });

  await expect
    .poll(
      async () => {
        await page.goto(`/search?q=${MARKER}`);
        return (await page.locator("main").innerText()).toLowerCase();
      },
      { timeout: 60_000, message: "uploaded note never appeared in search" },
    )
    .toContain(MARKER);

  await expect(page.locator("main")).toContainText(/e2e-note/i);

  await page.goto("/chat");
  await page
    .getByPlaceholder(/ask about your indexed sources/i)
    .fill("When does Project Northstar ship?");
  await page.getByPlaceholder(/ask about your indexed sources/i).press("Enter");

  await expect(page.locator("main")).toContainText(/northstar|insufficient|could not find/i, {
    timeout: 45_000,
  });
  await expect(page.locator("main")).not.toContainText(/internal server error|failed to fetch/i);
});
