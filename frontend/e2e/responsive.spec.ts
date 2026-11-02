import { expect, test } from "@playwright/test";

test("no horizontal page scroll, and primary navigation works", async ({ page }) => {
  for (const path of ["/", "/search", "/settings", "/series"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
  const mobileNav = page.getByRole("navigation", { name: "Primary mobile" });
  await expect(mobileNav).toBeVisible();
  await mobileNav.getByRole("link", { name: "Series" }).click();
  await expect(page).toHaveURL(/\/series$/);
});
