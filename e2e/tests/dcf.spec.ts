import { expect, test } from "@playwright/test";

import { TICKER } from "./helpers";

// §37.6 (ADR-0080): the Financials DCF model on the demo seed, with no mocks. It shows the value
// per share against the price, the growth the price implies and the cited inputs; an edited
// assumption recomputes and is kept in the URL; one the server would refuse is stopped in the
// field; a bank says why there is no model. Spec refs: §37.6, CIT-003.

test("DCF: edit an assumption, refuse an impossible one, reset", async ({ page }) => {
  await page.goto(`/company/${TICKER}/financials#dcf`);
  await page.waitForLoadState("networkidle"); // the first DCF per API process reads every filed fact
  const section = page.locator("#dcf");
  const value = section.getByText("Value per share", { exact: true }).locator("..");
  await expect(value).toContainText(/\$\d/);
  await expect(section.getByText("Growth the price implies")).toBeVisible();
  await expect(section.getByRole("button", { name: /^Revenue \(TTM\): .* Open source$/ })).toBeVisible();
  await expect(section.getByRole("note")).toContainText("A model, not a forecast");

  const before = (await value.textContent()) ?? "";
  const growth = section.getByLabel("Revenue growth, years 1–5");
  await growth.fill("3");
  await growth.press("Enter");
  await expect(page).toHaveURL(/dcf_growth=0\.030000/);
  await expect(value).not.toHaveText(before);

  const discount = section.getByLabel("Discount rate");
  await discount.fill("2"); // below the 2.5% terminal growth
  await discount.press("Enter");
  await expect(section.getByText("The discount rate must be above terminal growth.")).toBeVisible();
  await expect(discount).toHaveAttribute("aria-invalid", "true");
  await expect(page).not.toHaveURL(/dcf_discount_rate/);

  await section.getByRole("button", { name: "Reset to defaults" }).click();
  await expect(page).not.toHaveURL(/dcf_growth/);
  await expect(value).toHaveText(before);
});

test("DCF: a shared link opens the same scenario", async ({ page }) => {
  await page.goto(`/company/${TICKER}/financials?dcf_growth=0.050000&dcf_discount_rate=0.100000#dcf`);
  await page.waitForLoadState("networkidle"); // the first DCF per API process reads every filed fact
  const section = page.locator("#dcf");
  await expect(section.getByLabel("Revenue growth, years 1–5")).toHaveValue("5");
  await expect(section.getByLabel("Discount rate")).toHaveValue("10");
  await expect(section.getByRole("button", { name: "Reset to defaults" })).toBeVisible();
});

test("DCF: a bank gets the reason, not a number", async ({ page }) => {
  await page.goto("/company/JPM/financials#dcf");
  await page.waitForLoadState("networkidle"); // the first DCF per API process reads every filed fact
  await expect(page.locator("#dcf")).toContainText("Not computed for banks");
});
