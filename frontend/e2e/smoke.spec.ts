import { expect, test, type Page } from "@playwright/test";

const stub = "http://127.0.0.1:9911/__control";

async function addFromSearch(page: Page, query: string, title: string) {
  await page.goto(`/search?q=${encodeURIComponent(query)}`);
  await page.getByRole("button", { name: `Add to library: ${title}` }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ request }) => {
  await request.get(`${stub}/online`);
});

test("first run shows an honest empty library", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Your library is empty")).toBeVisible();
  await page.getByRole("link", { name: "Find something to add" }).click();
  await expect(page.getByRole("searchbox")).toBeFocused();
});

test("search, add, and browse a movie", async ({ page }) => {
  await addFromSearch(page, "clockwork", "The Clockwork Orchard");
  await expect(page.getByText("TMDB user score")).toBeVisible();
  await expect(page.getByRole("region", { name: "Sources" })).toContainText(
    "No source is attached",
  );
  await expect(page.getByRole("button", { name: /play/i })).toHaveCount(0);

  await page.getByRole("link", { name: "Movies" }).first().click();
  await expect(page.getByRole("heading", { name: "The Clockwork Orchard" })).toBeVisible();
});

test("a series shows ordered seasons and episodes", async ({ page }) => {
  await addFromSearch(page, "emberfall", "Emberfall");
  await expect(page.getByRole("heading", { name: "S1 Chapter 1" })).toBeVisible();
  await page.getByRole("combobox", { name: "Season" }).selectOption({ label: "Season 2" });
  await expect(page.getByRole("heading", { name: "S2 Chapter 3" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "S1 Chapter 1" })).toHaveCount(0);
});

test("a documentary reaches the Documentaries page", async ({ page }) => {
  await addFromSearch(page, "currents", "Deep Currents");
  await page.goto("/documentaries");
  await expect(page.getByRole("heading", { name: "Deep Currents" })).toBeVisible();
});

test("search filters narrow catalog results", async ({ page }) => {
  await page.goto("/search?q=e");
  await expect(page.getByRole("heading", { name: "Emberfall" })).toBeVisible();
  await page.getByRole("button", { name: "Movies", exact: true }).click();
  await expect(page.getByRole("region", { name: "In your library" })).not.toContainText(
    "Emberfall",
  );
});

test("My List persists across reloads", async ({ page }) => {
  await page.goto("/");
  const hero = page.getByRole("region", { name: "Featured" });
  await expect(hero).toBeVisible();
  const title = await hero.getByRole("heading", { level: 1 }).innerText();
  await hero.getByRole("button", { name: /to My List/ }).click();
  await expect(hero.getByRole("button", { name: /from My List/ })).toBeVisible();
  await page.reload();
  await page.goto("/my-list");
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
});

test("home rails appear only with content, and artwork is served locally", async ({ page }) => {
  const external: string[] = [];
  page.on("request", (request) => {
    if (!request.url().startsWith("http://localhost:8299")) external.push(request.url());
  });
  await page.goto("/");
  for (const name of ["Recently Added", "Movies", "Series", "Documentaries", "Genres", "My List"]) {
    await expect(page.getByRole("region", { name, exact: true })).toBeVisible();
  }
  await expect(page.getByRole("region", { name: "Continue Watching" })).toHaveCount(0);
  const poster = page.locator("article img").first();
  await expect(poster).toHaveJSProperty("complete", true);
  expect(await poster.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  expect(external).toEqual([]);
});

test("keyboard users can reach cards and activate them", async ({ page }) => {
  await page.goto("/movies");
  const card = page.getByRole("link", { name: /^The Clockwork Orchard, Movie/ });
  await card.focus();
  await expect(card).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/title\//);
});

test("a provider outage keeps the library usable and explains itself", async ({
  page,
  request,
}) => {
  await request.get(`${stub}/offline`);
  try {
    await page.goto("/");
    await expect(page.getByRole("region", { name: "Recently Added" })).toBeVisible();
    await page.goto("/search?q=zzz-new");
    await expect(page.getByText(/^TMDB:/)).toBeVisible();
  } finally {
    await request.get(`${stub}/online`);
  }
});

test("fix match replaces the details", async ({ page }) => {
  await page.goto("/documentaries");
  await page.getByRole("link", { name: /^Deep Currents/ }).click();
  await page.getByRole("button", { name: "Fix match" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("searchbox").fill("emberfall");
  await expect(dialog.getByText("Emberfall")).toBeVisible();
  await dialog.getByRole("button", { name: /Use: Emberfall/ }).click();
  await expect(dialog.getByRole("alert")).toContainText("already uses this match");
  await dialog.getByRole("searchbox").fill("clockwork");
  await expect(dialog.getByRole("button", { name: /Use: The Clockwork/ })).toBeVisible();
});

test("removal needs confirmation", async ({ page }) => {
  await page.goto("/documentaries");
  await page.getByRole("link", { name: /^Deep Currents/ }).click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await page.getByRole("button", { name: "Keep" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Deep Currents" })).toBeVisible();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await page.getByRole("button", { name: "Remove from library" }).click();
  await expect(page).toHaveURL("/");
  await page.goto("/documentaries");
  await expect(page.getByRole("heading", { name: "Deep Currents" })).toHaveCount(0);
});

test("settings report diagnostics and what isn't available", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByText(/libtorrent 2\./)).toBeVisible();
  await expect(page.getByText(/Image-based subtitles/)).toBeVisible();
  await expect(page.getByText(/^On, 720p by default/)).toBeVisible();
  await expect(page.getByText(/No peer connections are open/)).toBeVisible();
  await expect(page.locator("body")).not.toContainText("e2e-key");
});

test("the UI runs under its content security policy", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") violations.push(message.text());
  });
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Recently Added" })).toBeVisible();
  expect(violations).toEqual([]);
});
