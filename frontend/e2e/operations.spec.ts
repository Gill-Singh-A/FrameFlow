import { expect, test } from "@playwright/test";

test("settings back up, report storage, and check connections", async ({ page }) => {
  await page.goto("/settings");

  const backups = page.getByRole("region", { name: "Backups" });
  await backups.getByRole("button", { name: "Back up now" }).click();
  const download = backups.getByRole("link", { name: /Download backup/ }).first();
  await expect(download).toBeVisible();
  const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
  expect(file.suggestedFilename()).toMatch(/^lantern-backup-\d{8}T\d{6}Z(-\d+)?\.tar\.gz$/);

  const storage = page.getByRole("region", { name: "Storage" });
  await expect(storage.getByRole("meter")).toBeVisible();

  const diagnostics = page.getByRole("region", { name: "Diagnostics" });
  await expect(diagnostics).toContainText("Lantern 1.0.0");
  await diagnostics.getByRole("button", { name: "Check connections" }).click();
  const checks = diagnostics.getByRole("list", { name: "Connection check" });
  await expect(checks).toContainText("TMDB API");
  await expect(checks).toContainText("Reachable");
  if (process.env.LANTERN_SCREENSHOTS) {
    await page.screenshot({
      path: `${process.env.LANTERN_SCREENSHOTS}/settings.png`,
      fullPage: true,
    });
  }

  // LAN access is off here, so there is no Devices section.
  await expect(page.getByRole("region", { name: "Devices" })).toHaveCount(0);
});
