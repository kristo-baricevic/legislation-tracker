// Run against the local QA app with S.4387 enhancement 99 and a signed-in test session.
const { chromium, expect } = require("@playwright/test");

const paragraphs = [
  "The bill directs a study of how violence, trauma, and mental health conditions affect pregnancy-related health and death, and requires guidance for health and community organizations. It also offers grants to eligible organizations and governments for approaches to improve health for affected people",
  "The bill authorizes $15 million for each of fiscal years 2027 through 2029 for the grants; this authorization does not state a total cost.",
];

async function check() {
  const origin = "http://localhost:13000";
  const cookies = process.env.S4387_TEST_COOKIES;
  if (!cookies) throw new Error("Supply local QA session cookies as a JSON object in S4387_TEST_COOKIES.");
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext();
    await context.addCookies(Object.entries(JSON.parse(cookies)).map(([name, value]) => ({name, value, url: origin})));
    const page = await context.newPage();
    await page.goto(origin + "/bills/15778");
    await page.getByRole("button", {name: "Enhanced", exact: true}).click();
    const summary = page.locator("section").filter({
      has: page.getByRole("heading", {name: "Summary", exact: true, level: 2}),
    }).getByRole("paragraph");
    await expect(summary).toHaveCount(2);
    for (const [index, text] of paragraphs.entries()) {
      await expect(summary.nth(index)).toHaveText(text + "[" + (index + 1) + "]", {useInnerText: true});
    }
    await summary.nth(1).getByRole("button").click();
    await expect(page.getByRole("dialog")).toContainText("authorized to be appropriated $15,000,000");
    console.log("S.4387 displays both saved paragraphs and opens the funding citation.");
  } finally {
    await browser.close();
  }
}

check().catch(error => {console.error(error); process.exitCode = 1;});
