const { chromium } = require('playwright');
const readline = require('readline');

let browser = null;
let page = null;

async function ensurePage() {
  if (page && !page.isClosed()) {
    return page;
  }
  if (!browser) {
    browser = await chromium.launch({ headless: false });
  }
  page = await browser.newPage();
  return page;
}

async function handleCommand(msg) {
  const { cmd, args = {} } = msg;
  const page = await ensurePage();

  if (cmd === 'open_url') {
    const { url } = args;
    if (!url) {
      return { ok: false, error: 'url is required' };
    }
    await page.goto(url, { waitUntil: 'domcontentloaded' });
    const title = await page.title();
    return { ok: true, url: page.url(), title };
  }

  if (cmd === 'fill_and_submit') {
    const { selector, text, submitSelector } = args;
    if (!selector) {
      return { ok: false, error: 'selector is required' };
    }

    // Fill the input field
    await page.fill(selector, text ?? '');

    // Explicitly fire an input event so any listeners (e.g., enabling the
    // disabled send button) are triggered, even if Playwright's fill
    // implementation changes.
    try {
      await page.dispatchEvent(selector, 'input');
    } catch (e) {
      // If dispatching the event fails, continue; most flows will still work.
    }

    if (submitSelector) {
      // Wait until the submit button is enabled/clickable, mirroring the
      // Selenium helper in tests that waits for send_btn.is_enabled().
      try {
        await page.waitForSelector(`${submitSelector}:not([disabled])`, { timeout: 10000 });
      } catch (e) {
        // If the button never becomes enabled, fall through and let the click
        // either succeed (if clickable) or raise an error that will be
        // returned to the Python side.
      }

      await page.click(submitSelector);
      // Give the client-side UI a brief moment to render the next message.
      await page.waitForTimeout(500);
    }

    const title = await page.title();
    return { ok: true, url: page.url(), title };
  }

  if (cmd === 'click') {
    const { selector } = args;
    if (!selector) {
      return { ok: false, error: 'selector is required' };
    }
    await page.click(selector);
    await page.waitForTimeout(500);
    const title = await page.title();
    return { ok: true, url: page.url(), title };
  }

  if (cmd === 'get_content') {
    const maxChars = args.maxChars || 2000;
    const title = await page.title();
    const bodyText = await page.textContent('body');
    const text = (bodyText || '').slice(0, maxChars);
    return { ok: true, url: page.url(), title, text };
  }

  if (cmd === 'shutdown') {
    if (browser) {
      await browser.close();
    }
    return { ok: true, shutdown: true };
  }

  return { ok: false, error: `Unknown cmd: ${cmd}` };
}

const rl = readline.createInterface({
  input: process.stdin,
  output: process.stdout,
  terminal: false,
});

rl.on('line', async (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;

  let msg;
  try {
    msg = JSON.parse(trimmed);
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: `Invalid JSON: ${e.message}` }));
    return;
  }

  try {
    const result = await handleCommand(msg);
    console.log(JSON.stringify(result));
    if (result.shutdown) {
      rl.close();
      process.exit(0);
    }
  } catch (e) {
    console.log(
      JSON.stringify({ ok: false, error: e && e.message ? e.message : String(e) }),
    );
  }
});

process.on('SIGINT', async () => {
  try {
    if (browser) {
      await browser.close();
    }
  } finally {
    process.exit(0);
  }
});
