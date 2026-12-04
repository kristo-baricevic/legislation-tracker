import { expect, test, type Locator, type Page } from "@playwright/test";
import { bill, fixtures } from "./fixtures/profile";

// A pointer cursor alone isn't a visible change to the control itself.
function paint(target: Locator) {
  return target.evaluate(el => {
    const s = getComputedStyle(el);
    return [s.color, s.backgroundColor, s.textDecoration, s.textUnderlineOffset, s.outline, s.boxShadow, s.borderColor];
  });
}

async function expectHoverCue(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  const resting = await paint(target);
  const bounds = await target.boundingBox();
  await target.hover();
  await expect(target).toHaveCSS("cursor", "pointer");
  await expect.poll(() => paint(target)).not.toEqual(resting);
  expect(await target.boundingBox()).toEqual(bounds);
  await page.mouse.move(0, 0);
  await expect.poll(() => paint(target)).toEqual(resting);
}

async function expectNoHoverChange(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  const resting = await paint(target);
  await target.hover();
  expect(await paint(target)).toEqual(resting);
  await page.mouse.move(0, 0);
}

for (const path of ["/", "/bills"]) {
  test(`Log out matches the inactive nav border on ${path}`, async ({ page }) => {
    await fixtures(page);
    await page.goto(path);
    const nav = page.locator("header nav");
    const settings = nav.getByRole("link", { name: "Settings" });
    const logout = nav.getByRole("button", { name: "Log out" });
    const border = (item: Locator) => item.evaluate(el => getComputedStyle(el).borderBottom);
    const resting = await border(settings);
    await settings.hover();
    const hovered = await border(settings);
    expect(hovered).not.toBe(resting);
    expect(await border(logout)).toBe(resting);
    await logout.hover();
    expect(await border(logout)).toBe(hovered);
    await expect(logout).toHaveCSS("text-decoration-line", "none");
    await expect(logout).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  });
}

test("inactive navigation and layout controls respond; selected ones keep their styling", async ({ page }) => {
  await fixtures(page);
  await page.goto("/bills");
  const nav = page.getByRole("navigation").first();
  const current = nav.getByRole("link", { name: "Bills", exact: true });
  await expect(current).toHaveAttribute("aria-current", "page");
  await expectNoHoverChange(page, current);
  await expectNoHoverChange(page, page.getByRole("button", { name: "Grid", exact: true }));
  await expectHoverCue(page, nav.getByRole("link", { name: "Topics", exact: true }));
  await expectHoverCue(page, page.getByRole("button", { name: "List", exact: true }));
  await expectHoverCue(page, page.getByRole("link", { name: "Original bill", exact: true }));
  await expect(current).toHaveAttribute("aria-current", "page");
});

test("bill card titles change color without shifting the underline or the text", async ({ page }) => {
  await fixtures(page);
  await page.route("**/api/tracking/recommendations/**", route => route.fulfill({ json: {
    algorithm: "explicit-facets-mmr-v1", generated_at: "2026-10-10T00:00:00Z", count: 1,
    next_cursor: null, results: [{bill: {...bill, id: 11, title: "Recommended bill"}, score: 1, reasons: []}],
    unsupported_follow_types: [], empty_reason: null,
  }}));
  let reference: { offset: string; thickness: string; hoverColor: string } | undefined;
  for (const [path, names] of [["/bills", ["Original bill"]], ["/", ["Original bill", "Recommended bill"]]] as const) {
    await page.goto(path);
    for (const name of names) {
      const title = page.getByRole("heading", { name, exact: true }).locator("a,button");
      const congress = page.getByRole("article").filter({has: title}).getByText("119th Congress", {exact:true});
      await expect(congress).toBeVisible();
      expect((await congress.boundingBox())!.y).toBeLessThan((await title.boundingBox())!.y);
      await title.scrollIntoViewIfNeeded();
      await page.mouse.move(0, 0);
      const styles = () => title.evaluate(el => {
        const s = getComputedStyle(el);
        return { color: s.color, line: s.textDecorationLine, offset: s.textUnderlineOffset, thickness: s.textDecorationThickness };
      });
      const before = await styles(), bounds = await title.boundingBox();
      expect(before.line).toBe("underline");
      await title.hover();
      const after = await styles();
      expect(after.color).not.toBe(before.color);
      expect(after).toEqual({ ...before, color: after.color });
      expect(await title.boundingBox()).toEqual(bounds);
      const appearance = { offset: before.offset, thickness: before.thickness, hoverColor: after.color };
      if (reference) expect(appearance).toEqual(reference);
      else reference = appearance;
      await title.click();
      if (path === "/bills") {
        await expect(page).toHaveURL(/\/bills\/10$/);
      } else {
        const dialog = page.getByRole("dialog");
        await expect(dialog.getByRole("link", { name: new RegExp(name) }).first()).toHaveAttribute("href", name === "Original bill" ? "/bills/10" : "/bills/11");
        await expect(page).toHaveURL(/\/$/);
        await dialog.getByRole("button", { name: "Close bill details" }).click();
        await expect(dialog).toHaveCount(0);
      }
    }
  }
});

for (const width of [390, 1280]) test(`dashboard action buttons change fill without moving at ${width}px`, async ({page}) => {
  await page.setViewportSize({width, height:850});
  await fixtures(page);
  await page.route("**/api/auth/session/current/**", route => route.fulfill({json:{authenticated:true,current_congress:119,user:{email:"fixture@example.test",is_superuser:true}}}));
  const rep = {id: 2, name: "Example Member", bioguide_id: "", chamber: "house", state: "NY"};
  await page.route("**/api/tracking/", route => route.fulfill({json: {bills: [{id:1,bill},{id:2,bill:{...bill,id:12,title:"Finished bill",enhancement_status:"succeeded",enhancement_id:7}}], topics: [], legislators: [{id: 2, representative: rep, card: {top_topics: []}}]}}));
  await page.route("**/tracking/recommendations/**", route => route.fulfill({json: {results: [{bill: {...bill,id:11},reasons:[],score:1}], next_cursor:"next", count:1, unsupported_follow_types:[]}}));
  await page.route("**/tracking/representative-recommendations/**", route => route.fulfill({json: {results: [{representative_id:3, name:"Member Three", bioguide_id:"", card:{top_topics:[]}, topic_activity_evidence:{representative:rep}, reasons:[]}], has_more:true}}));
  await page.goto("/");
  const row = (name: string) => page.getByRole("region", {name,exact:true});
  for (const button of [
    row("Followed bills").getByRole("article").filter({has:page.getByRole("heading",{name:"Original bill"})}).getByRole("button",{name:"Unfollow",exact:true}),
    row("Followed bills").getByRole("button",{name:"Enhance",exact:true}),
    row("Recommended bills").getByRole("button",{name:/Follow bill/}),
    row("Recommended bills").getByRole("button",{name:"Enhance",exact:true}),
    row("Tracked legislators").getByRole("button",{name:/Research Example Member/i}),
    row("Recommended representatives").getByRole("button",{name:/Follow representative/}),
    row("Recommended representatives").getByRole("button",{name:/Research Member Three/i}),
    page.getByRole("button",{name:"Refresh bill recommendations"}),
    page.getByRole("button",{name:"Refresh representative recommendations"}),
    page.getByRole("button",{name:"More representative recommendations"}),
    page.getByRole("button",{name:"Expand legislation ingestion"}),
  ]) {
    await button.scrollIntoViewIfNeeded();
    await page.mouse.move(0,0);
    const background = () => button.evaluate(el => getComputedStyle(el).backgroundColor);
    const before = await background(), box = await button.boundingBox();
    await button.hover();
    await expect(button).not.toHaveCSS("background-color", before);
    expect(await button.boundingBox()).toEqual(box);
    await page.mouse.move(0,0);
    await expect(button).toHaveCSS("background-color", before);
  }
  const enhanced = row("Followed bills").getByRole("button", {name:"Enhanced", exact:true});
  await expect(enhanced).toBeDisabled();
  await expectNoHoverChange(page, enhanced);
});

for (const name of ["Enhance", "Close bill details"]) {
  test(`bill modal header: ${name} changes fill and text without moving`, async ({ page }) => {
    await fixtures(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Original bill", exact: true }).click();
    const button = page.getByRole("dialog").getByRole("button", { name, exact: true });
    await expect(button).toBeEnabled();
    await page.mouse.move(0, 0);
    const resting = await button.evaluate(el => ({fill: getComputedStyle(el).backgroundColor, text: getComputedStyle(el).color}));
    const bounds = await button.boundingBox();
    await button.hover();
    await expect(button).not.toHaveCSS("background-color", resting.fill);
    await expect(button).not.toHaveCSS("color", resting.text);
    expect(await button.boundingBox()).toEqual(bounds);
    await page.mouse.move(0, 0);
    await expect(button).toHaveCSS("background-color", resting.fill);
    await expect(button).toHaveCSS("color", resting.text);
  });
}

for (const width of [390, 1280]) {
  test(`all modal types share heading and button treatments at ${width}px`, async ({page}) => {
    await page.setViewportSize({width, height: 850});
    await fixtures(page);
    await page.route("**/enhancements/estimate/**", route => route.fulfill({json: {
      can_enhance: true, credential_revision: 1, source_fingerprint: "source", request_fingerprint: "request",
      estimated_input_tokens: 100, max_output_tokens: 100,
    }}));
    await page.route("**/research/**", route => route.fulfill({json: {
      period: 2026, status: "needs_review", snapshot: null, portrait: null, biography: null,
      run: {id: "review", status: "needs_review", sections: {finance: {status: "needs_review", representative_name: "Same Name",
        candidates: [{name: "Example candidate", candidate_id: "S12345678", state: "VT", office: "S"}]}}},
    }}));
    const headingFont = (dialog: Locator) => dialog.getByRole("heading", {level: 2}).first().evaluate(el => getComputedStyle(el).font);
    const appearance = (button: Locator) => button.evaluate(el => {
      const s = getComputedStyle(el);
      return [s.backgroundColor, s.color, s.border, s.borderRadius, s.font, s.padding];
    });
    async function states(button: Locator) {
      await page.mouse.move(0, 0);
      const rest = await appearance(button);
      const bounds = await button.boundingBox();
      await button.hover();
      const hover = await appearance(button);
      expect(hover[0]).not.toBe(rest[0]);
      expect(await button.boundingBox()).toEqual(bounds);
      return {rest, hover};
    }
    await page.goto("/");
    await page.getByRole("button", {name: "Original bill", exact:true}).click();
    const billDialog = page.getByRole("dialog", {name: "Original bill", exact:true});
    const heading = await headingFont(billDialog);
    const secondary = await states(billDialog.getByRole("button", {name:"Close bill details"}));
    await billDialog.getByRole("button", {name:"Enhance", exact:true}).click();
    const estimate = page.getByRole("dialog", {name:"Confirm enhancement"});
    expect(await headingFont(estimate)).toBe(heading);
    expect(await states(estimate.getByRole("button", {name:"Cancel"}))).toEqual(secondary);
    const primary = await states(estimate.getByRole("button", {name:"Confirm and enhance"}));
    await estimate.getByRole("button", {name:"Cancel"}).click();
    await billDialog.getByRole("link", {name:"Same Name"}).click();
    const member = page.getByRole("dialog", {name:"Same Name", exact:true});
    expect(await headingFont(member)).toBe(heading);
    expect(await states(member.getByRole("button", {name:"Close legislator profile"}))).toEqual(secondary);
    await member.getByRole("button", {name:"Review FEC match"}).click();
    const candidate = page.getByRole("dialog", {name:"Confirm FEC candidate"});
    expect(await headingFont(candidate)).toBe(heading);
    const confirm = candidate.getByRole("button", {name:"Confirm and collect records"});
    await expect(confirm).toBeDisabled();
    expect(await states(candidate.getByRole("button", {name:"Cancel"}))).toEqual(secondary);
    await candidate.getByRole("radio").check();
    expect(await states(confirm)).toEqual(primary);
    await candidate.getByRole("button", {name:"Cancel"}).click();
    await expect(member).toBeVisible();
  });

  test(`bill titles in the member modal are unboxed at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 850 });
    await fixtures(page);
    await page.goto("/");
    await page.getByRole("button", { name: "Original bill", exact: true }).click();
    await page.getByRole("dialog").getByRole("link", { name: "Same Name" }).click();
    const title = page.getByRole("dialog", {name:"Same Name",exact:true}).getByRole("button", {name:"Another introduced bill"});
    await title.scrollIntoViewIfNeeded();
    await expect(title).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await expect(title).toHaveCSS("padding", "0px");
    await expect(title).toHaveCSS("border-width", "0px");
    await expect(title).toHaveCSS("text-decoration-line", "underline");
    await title.hover();
    await expect(title).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await title.click();
    await expect(page.getByRole("dialog", {name:"Another introduced bill",exact:true})).toBeVisible();
  });
}

test("leaving a card trigger toward its tooltip or scrolling at the page edge dismisses it", async ({ page }) => {
  await fixtures(page);
  await page.setViewportSize({ width: 1280, height: 2000 });
  await page.goto("/");
  const avatar = page.getByRole("region", { name: "Followed bills" }).getByRole("link", { name: "Same Name" });
  const tip = page.getByRole("tooltip");
  await avatar.hover();
  await expect(tip).toBeVisible();
  const box = (await tip.boundingBox())!;
  await page.mouse.move(box.x + 10, box.y + box.height / 2);
  await expect(tip).toHaveCount(0);
  await avatar.hover();
  await expect(tip).toBeVisible();
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await page.mouse.wheel(0, -120);
  await expect(tip).toHaveCount(0);
});

test("only topics the reader explicitly follows are tinted on recommendation cards", async ({ page }) => {
  await fixtures(page);
  await page.route("**/api/tracking/", route => route.fulfill({ json: { bills: [{id: 1, bill}], topics: [{id: 2, topic: {id: 9, name: "Education"}}], legislators: [] } }));
  await page.route("**/api/tracking/recommendations/**", route => route.fulfill({ json: {
    algorithm: "explicit-facets-mmr-v1", generated_at: "2026-10-10T00:00:00Z", count: 1, next_cursor: null,
    results: [{ bill: {...bill, id: 11, topics: [{topic_id: 9, name: "Education"}]}, score: 1, reasons: [
      {kind: "followed_bill_topic", topic_id: 5, name: "Health", seed_bill_id: 10, seed_bill_number: "HR 5", seed_session: 119},
    ] }], unsupported_follow_types: [], empty_reason: null,
  }}));
  await page.goto("/");
  const row = page.getByRole("region", {name: "Recommended bills"});
  const followed = row.getByRole("link", {name: "Education"}), other = row.getByRole("link", {name: "Health"});
  await expect(other).toBeVisible();
  const background = await other.evaluate(el => getComputedStyle(el).backgroundColor);
  await expect(followed).not.toHaveCSS("background-color", background);
});

test("member topic pills stay free of underlines and link to their topic", async ({ page }) => {
  await fixtures(page);
  await page.route("**/api/tracking/", route => route.fulfill({ json: {
    bills: [], topics: [{id: 2, topic: {id: 9, name: "Education"}}], legislators: [{ id: 1, representative: { id: 1, name: "Example Member", bioguide_id: "", chamber: "house", state: "NY" }, card: {top_topics: [{id: 9, name: "Education"}, {id: 5, name: "Health"}]} }],
  }}));
  await page.goto("/");
  const row = page.getByRole("region", {name: "Tracked legislators"});
  const pill = row.getByRole("link", {name: "Education"});
  const neutral = row.getByRole("link", {name: "Health"});
  await expect(neutral).toBeVisible();
  await expect(pill).not.toHaveCSS("background-color", await neutral.evaluate(el => getComputedStyle(el).backgroundColor));
  await expect(pill).toHaveAttribute("href", "/bills?topic_id=9");
  await expect(pill).toHaveCSS("text-decoration-line", "none");
  const border = await pill.evaluate(el => getComputedStyle(el).borderColor);
  await pill.hover();
  await expect(pill).toHaveCSS("text-decoration-line", "none");
  await expect(pill).not.toHaveCSS("border-color", border);
});

test("bill-card topic headings have no background whether followed or not", async ({ page }) => {
  await fixtures(page);
  await page.route("**/api/tracking/?view=membership", route => route.fulfill({json: {
    topics: [{id: 1, topic: {id: 9}}], bills: [], legislators: [],
  }}));
  await page.route(/\/api\/bills\/\?/, route => route.fulfill({json: {count: 2, next: null, previous: null, results: [
    {...bill, topics: [{topic_id: 9, name: "Education"}]},
    {...bill, id: 11, topics: [{topic_id: 5, name: "Health"}]},
  ]}}));
  await page.goto("/bills?session=119");
  const results = page.getByRole("region", {name: "Bill results"});
  const followed = results.getByText("Education", {exact: true});
  const other = results.getByText("Health", {exact: true});
  await expect(other).toBeVisible();
  await expect(followed).toBeVisible();
  await expect(followed).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await expect(other).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await page.route("**/api/tracking/", route => route.fulfill({json: {
    topics: [{id: 1, topic: {id: 9, name: "Education"}}], legislators: [],
    bills: [{id: 1, bill: {...bill, topics: [{topic_id: 9, name: "Education"}]}}],
  }}));
  await page.goto("/");
  const dashboardTopic = page.getByRole("region", {name: "Followed bills"}).getByText("Education", {exact: true});
  await expect(dashboardTopic).toBeVisible();
  await expect(dashboardTopic).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
});

test("existing save button hover stays free of an extra overlay", async ({ page }) => {
  await fixtures(page);
  await page.goto("/bills");
  await page.getByRole("button", { name: "Save this search" }).click();
  const save = page.getByRole("button", { name: "Save search", exact: true });
  await expect(save).toBeDisabled();
  await page.mouse.move(0, 0);
  await page.getByRole("textbox", { name: "Saved search name" }).fill("Education");
  await expectHoverCue(page, save);
  const original = await save.evaluate(el => {
    const css = getComputedStyle(el);
    return { background: css.backgroundColor, decoration: css.textDecoration, shadow: css.boxShadow };
  });
  await save.hover();
  await expect(save).not.toHaveCSS("background-color", original.background);
  await expect(save).toHaveCSS("text-decoration", original.decoration);
  await expect(save).toHaveCSS("box-shadow", original.shadow);
});

for (const [path, name] of [["/bills/10", "Money"], ["/representatives/1?congress=119", "Campaign funding"]]) {
  test(`hover previews but does not activate ${name}; keyboard focus stays visible`, async ({ page }) => {
    await fixtures(page);
    if (path.startsWith("/representatives")) {
      await page.route("**/api/representatives/1/", route => route.fulfill({ json: { id: 1, name: "Same Name", state: "VT", party: "I", chamber: "senate", bioguide_id: "S000033" } }));
      await page.route(/\/representatives\/1\/(committees|cosponsored-bills)\//, route => route.fulfill({ json: { count: 0, next: null, previous: null, results: [] } }));
    }
    await page.goto(path);
    const tab = page.getByRole("tab", { name, exact: true });
    const selected = page.getByRole("tab", { selected: true });
    await expect(tab).toHaveAttribute("aria-selected", "false");
    const selectedPaint = await paint(selected);
    await expectNoHoverChange(page, selected);
    await expectHoverCue(page, tab);
    await expect(tab).toHaveAttribute("aria-selected", "false");
    expect(await paint(selected)).toEqual(selectedPaint);
    const previousId = await selected.getAttribute("id");
    await selected.focus();
    await page.keyboard.press("End");
    await expect(selected).not.toHaveAttribute("id", previousId!);
    await expect(selected).toBeFocused();
    await expect(selected).toHaveCSS("outline-style", "solid");
  });
}
