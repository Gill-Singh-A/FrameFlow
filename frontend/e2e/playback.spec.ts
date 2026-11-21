import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const TORRENT = path.join(import.meta.dirname, ".fixtures", "frameflow-test-reel.torrent");

async function videoState(page: Page) {
  return page.locator("video").evaluate((element) => {
    const video = element as HTMLVideoElement;
    return {
      time: video.currentTime,
      paused: video.paused,
      ready: video.readyState,
      duration: video.duration,
      error: video.error?.code ?? null,
    };
  });
}

test.describe.configure({ mode: "serial" });

test("a torrent-backed video plays, seeks, pauses, and resumes", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/search?q=frameflow+test+reel");
  await page.getByRole("button", { name: "Add to library: FrameFlow Test Reel" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "FrameFlow Test Reel" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Play/ })).toHaveCount(0);

  const panel = page.getByRole("region", { name: "Sources" });
  await page.getByRole("button", { name: /^Sources/ }).click(); // collapsed by default
  await panel.getByRole("button", { name: "Add source" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/choose a .torrent file/i).setInputFiles(TORRENT);
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Add source" }).click();
  await expect(panel.getByText("Details available")).toBeVisible();

  await page.getByRole("button", { name: "Play FrameFlow Test Reel" }).click();
  await expect(page).toHaveURL(/\/watch\//);

  // It plays: time advances in a real decoder, served from the torrent.
  await expect
    .poll(async () => (await videoState(page)).time, { timeout: 60_000 })
    .toBeGreaterThan(2);
  const playing = await videoState(page);
  expect(playing.error).toBeNull();
  expect(playing.paused).toBe(false);
  expect(Math.round(playing.duration)).toBe(90);

  // It seeks to a part of the file that was not downloaded at the start.
  await page.locator("video").evaluate((element) => {
    (element as HTMLVideoElement).currentTime = 70;
  });
  await expect
    .poll(async () => (await videoState(page)).time, { timeout: 30_000 })
    .toBeGreaterThan(71);

  // The downloaded parts of the file are painted on the seek bar. The native range
  // control used to cover them with its own opaque track, so this checks both that
  // the spans exist and that the control is transparent enough to let them show.
  const spans = page.getByTestId("downloaded-span");
  await expect.poll(async () => spans.count(), { timeout: 30_000 }).toBeGreaterThan(0);
  const painted = await spans.first().evaluate((element) => {
    const style = getComputedStyle(element);
    return { colour: style.backgroundColor, width: element.getBoundingClientRect().width };
  });
  expect(painted.colour).toBe("rgb(180, 83, 11)");
  expect(painted.width).toBeGreaterThan(0);
  const track = await page
    .getByRole("slider", { name: "Seek" })
    .evaluate((element) => getComputedStyle(element).backgroundColor);
  expect(track).toBe("rgba(0, 0, 0, 0)");
  await page.locator("div.relative.flex.h-5").first().screenshot({
    path: "test-results/seek-bar.png",
  });

  // The two buttons beside Play step by ten seconds, in a real decoder.
  const stepped = (await videoState(page)).time;
  await page.getByRole("button", { name: "Back 10 seconds" }).click();
  await expect.poll(async () => (await videoState(page)).time).toBeLessThan(stepped - 8);
  const back = (await videoState(page)).time;
  await page.getByRole("button", { name: "Forward 10 seconds" }).click();
  await expect.poll(async () => (await videoState(page)).time).toBeGreaterThan(back + 8);

  // Keyboard pause and resume.
  await page.keyboard.press("Space");
  await expect.poll(async () => (await videoState(page)).paused).toBe(true);
  const pausedAt = (await videoState(page)).time;
  await page.waitForTimeout(1000);
  expect((await videoState(page)).time).toBeCloseTo(pausedAt, 1);
  await page.keyboard.press("k");
  await expect.poll(async () => (await videoState(page)).paused).toBe(false);

  // Seek back to the middle, then leave: the position is saved.
  await page.locator("video").evaluate((element) => {
    (element as HTMLVideoElement).currentTime = 30;
  });
  await expect
    .poll(async () => (await videoState(page)).time, { timeout: 30_000 })
    .toBeGreaterThan(31);
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "FrameFlow Test Reel" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Resume FrameFlow Test Reel" })).toBeVisible();

  await page.goto("/");
  const rail = page.getByRole("region", { name: "Continue Watching" });
  await expect(rail.getByRole("heading", { name: "FrameFlow Test Reel" })).toBeVisible();

  const settings = await (await page.request.get("/api/v1/settings")).json();
  expect(settings.torrent_engine.active_torrents).toBe(0); // leaving stopped the session
});

test("resuming continues near the saved position", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/movies");
  await page.getByRole("link", { name: /^FrameFlow Test Reel, / }).click();
  await page.getByRole("button", { name: "Resume FrameFlow Test Reel" }).click();
  await expect(page).toHaveURL(/\/watch\//);
  await expect
    .poll(async () => (await videoState(page)).time, { timeout: 60_000 })
    .toBeGreaterThan(30);
  expect((await videoState(page)).time).toBeLessThan(60);
  await page.getByRole("button", { name: "Back", exact: true }).click();
});

test("the player's statistics overlay is off by default", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/movies");
  await page.getByRole("link", { name: /^FrameFlow Test Reel, / }).click();
  await page.getByRole("button", { name: "Resume FrameFlow Test Reel" }).click();
  await expect(page).toHaveURL(/\/watch\//);
  await expect
    .poll(async () => (await videoState(page)).ready, { timeout: 60_000 })
    .toBeGreaterThan(1);
  const overlay = page.locator("dl[aria-label='Playback statistics']");
  await expect(overlay).toHaveCount(0);
  await page.getByRole("button", { name: "Playback statistics" }).click();
  await expect(overlay).toContainText("Direct play");
  await expect(overlay).toContainText("FrameFlow.Test.Reel.2021.mp4");
  await page.getByRole("button", { name: "Back", exact: true }).click();
});
