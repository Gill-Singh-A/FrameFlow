import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const TORRENT_B = path.join(import.meta.dirname, ".fixtures", "frameflow-test-reel-b.torrent");

const state = (page: Page) =>
  page.locator("video").evaluate((element) => {
    const video = element as HTMLVideoElement;
    const tracks = Array.from(video.textTracks);
    return {
      src: video.currentSrc,
      time: video.currentTime,
      paused: video.paused,
      error: video.error?.code ?? null,
      showing: tracks.filter((t) => t.mode === "showing").map((t) => t.cues?.length ?? 0),
    };
  });

async function reveal(page: Page) {
  await page.mouse.move(400, 300);
  await page.mouse.move(420, 320);
}

test.describe.configure({ mode: "serial" });

test("switch sources mid-film, keeping the position, with subtitles from the torrent", async ({
  page,
}) => {
  test.setTimeout(150_000);
  await page.goto("/movies");
  await page.getByRole("link", { name: /^FrameFlow Test Reel, / }).click();
  const panel = page.getByRole("region", { name: "Sources" });
  await panel.getByRole("button", { name: "Add source" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/choose a .torrent file/i).setInputFiles(TORRENT_B);
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();
  await expect(panel.getByRole("heading", { name: "FrameFlow.Test.Reel.B" })).toBeVisible();

  // The newest source plays first: the one carrying subtitles.
  await page.getByRole("button", { name: /^(Play|Resume) FrameFlow Test Reel/ }).click();
  await expect(page).toHaveURL(/\/watch\//);
  await expect.poll(async () => (await state(page)).time, { timeout: 60_000 }).toBeGreaterThan(1);
  const firstSession = page.url();

  await reveal(page);
  await page.getByRole("button", { name: "Subtitles and audio" }).click();
  const menu = page.getByRole("dialog", { name: "Subtitles and audio" });
  await menu.getByRole("radio", { name: /English/ }).check();
  await expect.poll(async () => (await state(page)).showing, { timeout: 15_000 }).toEqual([18]);
  await menu.getByRole("button", { name: "Close subtitles" }).click();

  await page.locator("video").evaluate((element) => {
    (element as HTMLVideoElement).currentTime = 40;
  });
  await expect.poll(async () => (await state(page)).time, { timeout: 30_000 }).toBeGreaterThan(41);

  await reveal(page);
  await page.getByRole("button", { name: "Sources" }).click();
  const choices = page.getByRole("dialog", { name: "Choose a source" });
  await expect(choices).toContainText("Playing: FrameFlow.Test.Reel.B");
  const before = (await state(page)).time;
  await choices.getByRole("button", { name: /FrameFlow.Test.Reel.2021.mp4/ }).click();

  await expect(page).not.toHaveURL(firstSession, { timeout: 60_000 });
  await expect(page.getByText(/^Switched to /)).toBeVisible();
  await expect
    .poll(async () => (await state(page)).time, { timeout: 30_000 })
    .toBeGreaterThan(before - 1);
  const after = await state(page);
  expect(after.error).toBeNull();
  expect(after.time).toBeLessThan(before + 15); // continued near where it was, not from zero

  // The old session was stopped once the new one took over.
  const settings = await (await page.request.get("/api/v1/settings")).json();
  expect(settings.torrent_engine.active_torrents).toBe(1);
  await reveal(page);
  await page.getByRole("button", { name: "Back", exact: true }).click();
});

test("each source shows how its last playback went", async ({ page }) => {
  await page.goto("/movies");
  await page.getByRole("link", { name: /^FrameFlow Test Reel, / }).click();
  const panel = page.getByRole("region", { name: "Sources" });
  await expect(panel.getByText(/Last played at .* from \d+ peers/).first()).toBeVisible();
});
