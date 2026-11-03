import { expect, test, type Page } from "@playwright/test";

function torrent(name: string, extra = ""): { name: string; mimeType: string; buffer: Buffer } {
  const info =
    `d6:lengthi16000e4:name${name.length}:${name}` + `12:piece lengthi16384e6:pieces${"20"}:`;
  const pieces = "a".repeat(20);
  return {
    name: "fixture.torrent",
    mimeType: "application/x-bittorrent",
    buffer: Buffer.from(`d4:info${info}${pieces}${extra}ee`, "latin1"),
  };
}

async function openImport(page: Page) {
  await page.goto("/sources");
  await page.getByRole("button", { name: "Add source" }).first().click();
  return page.getByRole("dialog");
}

test.describe.configure({ mode: "serial" });

test("a magnet link with an unreachable swarm explains itself", async ({ page }) => {
  const dialog = await openImport(page);
  await dialog.getByRole("button", { name: "Magnet link" }).click();
  await dialog
    .getByRole("textbox")
    .fill(`magnet:?xt=urn:btih:${"c".repeat(40)}&dn=Quiet+Swarm+Film`);
  await expect(dialog.getByRole("button", { name: "Add source" })).toBeDisabled();
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();

  await expect(page.getByText("Needs inspection")).toBeVisible();
  await page.getByRole("button", { name: "Inspect" }).click();
  await expect(page.getByText("No peers responded")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

test("a hostile torrent is refused with a clear reason", async ({ page }) => {
  const dialog = await openImport(page);
  await dialog.getByLabel(/choose a .torrent file/i).setInputFiles(torrent("../../evil.mp4"));
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();
  await expect(dialog.getByRole("alert")).toContainText("unsafe path");
});

test("import a torrent from a title, then choose its file", async ({ page }) => {
  await page.goto("/series");
  await page.getByRole("link", { name: /^Emberfall, / }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Emberfall" })).toBeVisible();

  const panel = page.getByRole("region", { name: "Sources" });
  await panel.getByRole("button", { name: "Add source" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/choose a .torrent file/i).setInputFiles(torrent("Open.Film.1929.mkv"));
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();

  await expect(panel.getByRole("heading", { name: "Open.Film.1929.mkv" })).toBeVisible();
  await expect(panel.getByText(/You confirmed access/)).toBeVisible();
  await expect(panel.getByRole("checkbox", { name: /Open.Film.1929.mkv/ })).toBeChecked();
  await panel.getByRole("button", { name: "Save selection" }).click();
  await expect(panel.getByText("Selection saved.")).toBeVisible();

  await page.reload();
  await expect(panel.getByRole("checkbox", { name: /Open.Film.1929.mkv/ })).toBeChecked();
  await expect(panel.getByRole("button", { name: /play/i })).toHaveCount(0);

  const state = await page.request.get("/api/v1/settings");
  expect((await state.json()).torrent_engine.active_torrents).toBe(0);
});

test("removing a source keeps the title", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("button", { name: /Remove source Open.Film/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove source" }).click();
  await expect(page.getByRole("heading", { name: "Open.Film.1929.mkv" })).toHaveCount(0);
  await page.goto("/series");
  await expect(page.getByRole("heading", { name: "Emberfall" })).toBeVisible();
});
