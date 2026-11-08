import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const TORRENT_C = path.join(import.meta.dirname, ".fixtures", "emberfall-s01.torrent");

const state = (page: Page) =>
  page.locator("video").evaluate((element) => {
    const video = element as HTMLVideoElement;
    return {
      src: video.currentSrc,
      time: video.currentTime,
      duration: video.duration,
      error: video.error?.code ?? null,
      showing: Array.from(video.textTracks)
        .filter((t) => t.mode === "showing")
        .map((t) => t.cues?.length ?? 0),
    };
  });

// Set FRAMEFLOW_SCREENSHOTS to a directory to keep pictures of the menus for review.
async function snap(page: Page, name: string) {
  const directory = process.env.FRAMEFLOW_SCREENSHOTS;
  if (directory) await page.screenshot({ path: path.join(directory, `${name}.png`) });
}

async function reveal(page: Page) {
  await page.mouse.move(400, 300);
  await page.mouse.move(420, 320);
}

test("a season pack the browser can't decode plays converted, then on to the next episode", async ({
  page,
}) => {
  test.setTimeout(240_000);
  await page.goto("/series");
  await page.getByRole("link", { name: /^Emberfall, / }).click();
  const panel = page.getByRole("region", { name: "Sources" });
  await panel.getByRole("button", { name: "Add source" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/choose a .torrent file/i).setInputFiles(TORRENT_C);
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();
  await expect(panel.getByRole("heading", { name: "Emberfall.S01" })).toBeVisible();

  // Nothing watched yet, so the first episode is up next.
  await page.getByRole("button", { name: /^Play S1 E1/ }).click();
  await expect(page).toHaveURL(/\/watch\//);
  await expect(page.getByText(/so FrameFlow is converting it/)).toBeVisible({ timeout: 60_000 });
  await expect.poll(async () => (await state(page)).time, { timeout: 120_000 }).toBeGreaterThan(2);
  const playing = await state(page);
  expect(playing.src).toMatch(/^blob:/); // hls.js through Media Source Extensions
  expect(playing.error).toBeNull();
  expect(Math.round(playing.duration)).toBe(24); // the whole episode, published up front

  await reveal(page);
  await page.getByRole("button", { name: "Playback statistics" }).click();
  await expect(page.locator('dl[aria-label="Playback statistics"]')).toContainText("Converted");
  await page.keyboard.press("Escape");

  await reveal(page);
  await page.getByRole("button", { name: "Quality" }).click();
  await expect(page.getByRole("menuitemradio", { name: /480p/ })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await expect(page.getByRole("menuitemradio", { name: /Original/ })).toBeDisabled();
  await snap(page, "quality-menu");
  await page.getByRole("button", { name: "Close quality" }).click();

  // The subtitle inside the file comes from the conversion.
  await reveal(page);
  await page.getByRole("button", { name: "Subtitles and audio" }).click();
  const menu = page.getByRole("dialog", { name: "Subtitles and audio" });
  await menu.getByRole("radiogroup", { name: "Subtitle track" }).getByRole("radio").nth(1).check();
  await expect
    .poll(async () => (await state(page)).showing[0] ?? 0, { timeout: 30_000 })
    .toBeGreaterThan(0);
  await snap(page, "subtitles-menu");
  await menu.getByRole("button", { name: "Close subtitles" }).click();

  // A seek near the end lands in a segment not converted yet, then offers the next one.
  await page.locator("video").evaluate((element) => {
    (element as HTMLVideoElement).currentTime = 20;
  });
  const card = page.getByRole("complementary", { name: "Next episode" });
  await expect(card).toContainText("S1 E2", { timeout: 60_000 });
  await snap(page, "next-episode");
  const first = page.url();
  await card.getByRole("button", { name: /Play next/ }).click();
  await expect(page).not.toHaveURL(first, { timeout: 60_000 });
  await expect(page.getByText("Playing S1 E2.")).toBeVisible();
  await expect.poll(async () => (await state(page)).time, { timeout: 120_000 }).toBeGreaterThan(1);

  // Back on the title page, the finished first episode moved Up Next along.
  await reveal(page);
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByRole("button", { name: /^(Play|Resume) S1 E2/ })).toBeVisible();

  // Leave the series with only the source the other specs expect.
  await page.goto("/sources");
  await page.getByRole("button", { name: /Remove source Emberfall.S01/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove source" }).click();
  await expect(page.getByRole("heading", { name: "Emberfall.S01" })).toHaveCount(0);
});
