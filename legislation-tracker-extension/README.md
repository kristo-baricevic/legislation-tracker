# Legislation Tracker browser extension

Open the popup on an article to see related bills and topics. **View** opens a matching bill in the web app. Sign in inside the popup to track a bill or follow a topic. Article matching works while signed out. [Bill result cards](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L287-L324) · [Tracking actions](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L372-L395)

## Load and connect

1. Start the API and web app using the [project setup guide](../README.md#run-the-complete-app-in-docker).
2. In Chrome, open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select the `legislation-tracker-extension` directory containing `manifest.json`.
3. Open a regular article tab and click the extension. Under **Backend settings**, set **API URL** to the Django origin and **App URL** to the frontend origin. For a stack exposed on ports 18001 and 13000, enter `http://localhost:18001` and `http://localhost:13000` respectively. Choose **Save endpoints** and grant the requested API host permission. The defaults are ports 8000 and 3000. [Default endpoints](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/extension-utils.js#L7-L13) · [Permissions](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/manifest.json#L6-L15) · [Save and check endpoints](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L137-L163)

## From article to bill

Opening the popup injects the extractor into the active tab. It looks for an article container, falls back to the page body, clones the content, strips navigation and other noise, collapses whitespace and keeps the first 10,000 JavaScript string units. The popup sends the extracted text and page URL to the configured API. [Select and clean the article](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/content.js#L9-L48) · [Run extraction and display matches](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L405-L432)

~~~js
async function matchArticle(article) {
  return publicJson(
    "/api/bills/match-article/",
    utils.buildJsonRequest("POST", { text: article.text, url: article.url }),
  );
}
~~~

The response supplies `topics` and `bills`. Each bill card uses the returned ID to build its **View** link against the configured app origin. A signed-in **Track** click posts that ID to the tracking API. The popup stores its access and refresh tokens in extension-local storage and clears them when the API origin changes. [Match request](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L398-L403) · [Render results](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L287-L337) · [Persist a follow](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L380-L390) · [Restore tokens for the configured origin](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L115-L135)

## Verify

From the repository root, run the endpoint utility and popup authentication tests:

~~~sh
node --test legislation-tracker-extension/tests/*.test.js
~~~

For a manual check, open the popup on an article and select **View** on a match. The bill should open under the saved **App URL**. If the popup cannot read the page, switch from the browser's internal pages to a regular article. [Extraction errors](https://github.com/kristo-baricevic/legislation-tracker/blob/5f40a0e6a08ed194cc190e896d513f3e5500c121/legislation-tracker-extension/popup.js#L410-L426)
