import { expect, test } from "@playwright/test";

// Going back from a detail page returns to where the list was left; going forward starts at the top.
test("back restores scroll", async ({ page }) => {
  await page.goto("/");
  await page.waitForSelector('a[href^="/film/"]');
  const top = () => page.evaluate(() => document.scrollingElement!.scrollTop);
  await page.evaluate(() => document.scrollingElement!.scrollTo(0, 600));
  await page.waitForTimeout(100);
  const before = await top();
  expect(before).toBeGreaterThan(100);
  await page.evaluate(() => (Array.from(document.querySelectorAll('a[href^="/film/"]')).find((a) => a.getBoundingClientRect().top > 0) as HTMLElement).click());
  await page.waitForURL(/\/film\//);
  await page.waitForTimeout(300);
  expect(await top()).toBe(0);
  await page.goBack();
  await page.waitForTimeout(500);
  expect(await top()).toBe(before);
});
