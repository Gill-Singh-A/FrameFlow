import { expect, test } from "@playwright/test";
import { lanAddress } from "./lan";

const address = lanAddress();

test.skip(address === null, "needs a LAN address");

test("an unpaired LAN browser must pair, and unpairing locks it out again", async ({
  page,
  request,
}) => {
  const lan = `http://${address}:8298`;
  await page.goto(lan);
  await expect(page.getByRole("heading", { name: "Pair this device" })).toBeVisible();
  if (process.env.FRAMEFLOW_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.FRAMEFLOW_SCREENSHOTS}/pairing.png` });
  }
  // Nothing from the library is reachable before pairing.
  expect((await page.request.get(`${lan}/api/v1/media`)).status()).toBe(401);

  // The server itself (loopback) is trusted and creates the code.
  const created = await request.post("http://127.0.0.1:8298/api/v1/auth/pairing-codes");
  expect(created.status()).toBe(201);
  const { code } = (await created.json()) as { code: string };

  await page.getByLabel("Pairing code").fill("WRON-GCOD");
  await page.getByRole("button", { name: "Pair" }).click();
  await expect(page.getByRole("alert")).toContainText("wrong or has expired");

  await page.getByLabel("Pairing code").fill(code);
  await page.getByLabel("Name for this device").fill("Playwright browser");
  await page.getByRole("button", { name: "Pair" }).click();
  await expect(page.getByRole("navigation").first()).toBeVisible();

  // The cookie can't be read by scripts on the page.
  expect(await page.evaluate(() => document.cookie)).not.toContain("frameflow_device");
  expect((await page.request.get(`${lan}/api/v1/media`)).status()).toBe(200);

  await page.goto(`${lan}/settings`);
  const devices = page.getByRole("region", { name: "Devices" });
  await expect(devices).toContainText("Playwright browser · this device");
  await devices.getByRole("button", { name: "Unpair" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Unpair" }).click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Pair this device" })).toBeVisible();
});
