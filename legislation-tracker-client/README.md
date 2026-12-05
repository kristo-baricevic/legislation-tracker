# Legislation Tracker (frontend)

**Full-stack local setup (Postgres + Redis + Django + Celery + this app, without Docker):** see the **[root README](../README.md)**.

## Getting Started

Use Node.js 22 and the pnpm version pinned in `package.json`, then run the development server (the backend should be running separately):

```bash
corepack enable
pnpm install --frozen-lockfile
pnpm dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

### Auth (login / sign up)

The app has **Log in** and **Sign up** pages that use the Django web-session API. To use them:

1. Run the backend (`legislation-tracker-backend`) and ensure it is available at `http://localhost:8000` (or set `NEXT_PUBLIC_API_URL` in `.env.local` to your backend URL).
2. Create an account at `/signup`, then log in at `/login`. JWTs stay in secure HttpOnly cookies; the web app does not store them in `localStorage`.

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

### Bill search and tracking

Open `/bills?session=119&q=grants` to search the 119th Congress. With a query, the default sort is Relevance. Clear the query and it returns to Unsorted. Choosing a sort explicitly adds it to the URL, so `/bills?session=119&q=grants&sort=recent_activity` keeps Recent activity after a reload. The page reads the filters from the URL and passes the effective sort to the list API. [Read the sort default](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/page.tsx#L80-L92) · [Build the list request](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/page.tsx#L328-L342) · [Serialize the filters](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/page.tsx#L398-L425)

For a signed-in user, `tracking=tracked` limits the list to their followed bills. Follow and Unfollow persist a change for one bill ID. Saved searches store the filter choices so the user can apply them again. The browser regression below follows one fixture bill, then verifies the complementary results in each view. [Follow handler](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/page.tsx#L485-L505) · [Saved search fields](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/page.tsx#L533-L548) · [Tracking regression](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/e2e/bills-filters.spec.ts#L88-L98)

~~~ts
const card = page.getByRole("article").filter({ has: page.getByRole("heading", { name: titles[1] }) });
await card.getByRole("button", { name: "Follow", exact: true }).click();
await expect(card.getByRole("button", { name: "Unfollow" })).toBeVisible();
const tracking = page.locator("select").filter({ has: page.locator('option[value="tracked"]') });
await tracking.selectOption("tracked");
await verify(page, { ...session, tracking: "tracked" }, [titles[1]]);
await tracking.selectOption("untracked");
await verify(page, { ...session, tracking: "untracked" }, [titles[0], titles[2]]);
await tracking.selectOption("");
await verify(page, session, titles);
~~~

### Reader-first bill brief

Federal bills with a `2.1-legal-nlp` contract open with a compact orientation:
the latest attributed CRS summary when available, or an honest notice when no
CRS summary has been published, plus any explicit purpose found in the bill,
policy areas, and extraction counts. The substantive brief then loads bounded
pages in official source order rather than ranking provisions.

The financial breakdown includes every recognized appropriation,
authorization, allocation, transfer, rescission, reduction, cancellation,
set-aside, limitation, and other explicit financial action. It is never capped
to a "top" list and the UI does not add unlike amounts into a misleading grand
total. Exact-clause financial links appear beneath the matching plain-English
line; broader account or program provisions appear once at section level.
Readers can load evidence text, deadlines/effective dates, definitions, full
official summaries, and the complete grouped voting record on demand.

### Documents, versions and history

To check a statement against its source, open its citation in the reader and follow the document link. To inspect the bill over time, open `/bills/<bill-id>?tab=versions`. That tab supplies the comparison component with the bill's documents and contracts, labels the active version, and lists the bill history below the versions. **Read text** opens `/documents/<document-id>` for the selected version when text is available. **Download** uses that version's download URL. [Citation navigation example](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/e2e/reader-tabs.spec.ts#L51-L64) · [Comparison inputs and active version](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/%5Bid%5D/page.tsx#L417-L435) · [Document actions and history](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/bills/%5Bid%5D/page.tsx#L436-L471)

### Representatives, committees, topics and votes

From a representative's **Committees** tab, select a membership. The link carries the Congress, committee ID and search name, plus an anchor to the matching committee. From **Topics**, selecting a topic opens the bill list filtered by its ID. [Build the committee link](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/components/RepresentativeCommittees.tsx#L31-L38) · [Open bills for a topic](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/app/topics/page.tsx#L185-L194)

For voting history, open **Votes** on a member profile and select a bill from the results. To compare two members in one Congress, open `/representatives/compare?ids=<first-id>,<second-id>&congress=119`. The seeded browser example compares Alex Avery and Blair Brooks and expects one agreement and one disagreement across two shared yes/no votes. The denominator is the pair's shared votes. [Profile and vote links](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/e2e/representative-insights.spec.ts#L23-L30) · [Comparison and expected evidence](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-client/e2e/representative-insights.spec.ts#L31-L43)

### AI enhancement

Settings lets a signed-in reader select a provider and model and validate their credential. On an eligible federal bill, the reader confirms a bounded estimate before the worker starts. The page polls progress. A published enhancement can also be read while signed out. The API keeps credentials and attempt history private. See the [claim reader pipeline](../docs/bill-enhancement/README.md).

### Representative browser journey on PostgreSQL

The representative-insights journey uses the real Django API and a seeded
PostgreSQL database. From the backend directory, start the isolated database:

```bash
docker compose -f docker-compose.e2e-postgres.yml up -d
```

Then, from this directory, run:

```bash
E2E_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/legislation_e2e \
  pnpm test:e2e -- e2e/representative-insights.spec.ts
```

The E2E API bootstrap reads that URL, migrates the database, and seeds the
bill, member, committee, and roll-call evidence used by the journey. Tear the
database down with `docker compose -f docker-compose.e2e-postgres.yml down -v`
from `legislation-tracker-backend/` when it is no longer needed.
