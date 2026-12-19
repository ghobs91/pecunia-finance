#!/usr/bin/env node
/**
 * Phone-width audit: real Chrome, real backend, real data.
 *
 * Screenshots every route and the two triage dialogs at 390px, and measures two
 * things a unit test cannot see:
 *
 *   * horizontal overflow (content pushed past the viewport)
 *   * "cramped" blocks — a text block squeezed into a sliver because a flex row
 *     refused to stack. That is what the AI batch pane looked like: the status
 *     sentence was 90px wide and eight lines tall next to two buttons.
 *
 *   node scripts/mobile-audit.mjs [--out dir] [--skip-wizard]
 *
 * Requires a build (`npm run build`) and the backend on :8000; `vite preview`
 * is started on :4173 if nothing is serving it.
 *
 * The wizard half only runs when the household has a merchant long tail: the
 * Sankey folds anything past the top few merchants per category into
 * "Other merchants · <category>", and that band is the only way in. A household
 * whose categories each hold a handful of merchants gets
 * "no folded band found" — that is a data condition, not a failure.
 */
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const CHROME = process.env.CHROME_PATH ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = (process.env.AUDIT_BASE_URL ?? "http://localhost:4173").replace(/\/$/, "");
const EMAIL = process.env.AUDIT_EMAIL ?? "demo@pecunia.home";
const PASSWORD = process.env.AUDIT_PASSWORD ?? "pecunia-demo-password";
const PORT = Number(process.env.AUDIT_CDP_PORT ?? 9334);
const OUT = path.resolve(
  process.env.AUDIT_OUT ?? path.join(os.tmpdir(), "pecunia-mobile-audit"),
);

const args = process.argv.slice(2);
const argValue = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] ? args[index + 1] : fallback;
};
const SKIP_WIZARD = args.includes("--skip-wizard");
const ROUTES = argValue("--routes", "/,/spending,/transactions,/net-worth,/cash-planning,/investments,/settings")
  .split(",")
  .filter(Boolean);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** The PWA install sheet slides up over the graph and eats the first tap. */
async function dismissInstallPrompt(cdp) {
  const dismissed = await cdp.eval(`(() => {
    const button = Array.from(document.querySelectorAll('button')).find((node) => /Not now/i.test(node.textContent));
    if (!button) return false;
    button.click();
    return true;
  })()`);
  if (dismissed) await sleep(400);
  return dismissed;
}

class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(`${message.error.message} (${message.error.code})`));
        else resolve(message.result);
        return;
      }
      this.handlers.get(message.method)?.forEach((handler) => handler(message.params));
    });
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.socket.send(
        JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }),
      );
      setTimeout(() => {
        if (this.pending.delete(id)) reject(new Error(`CDP timeout: ${method}`));
      }, 60_000);
    });
  }

  on(method, handler) {
    if (!this.handlers.has(method)) this.handlers.set(method, new Set());
    this.handlers.get(method).add(handler);
  }

  once(method, timeoutMs = 30_000) {
    return new Promise((resolve, reject) => {
      const handler = (params) => {
        clearTimeout(timer);
        this.handlers.get(method)?.delete(handler);
        resolve(params);
      };
      const timer = setTimeout(() => {
        this.handlers.get(method)?.delete(handler);
        reject(new Error(`Timed out waiting for ${method}`));
      }, timeoutMs);
      if (!this.handlers.has(method)) this.handlers.set(method, new Set());
      this.handlers.get(method).add(handler);
    });
  }

  async eval(expression) {
    const result = await this.send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
      userGesture: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    }
    return result.result.value;
  }

  async waitFor(expression, { timeoutMs = 20_000, label = expression } = {}) {
    const deadline = Date.now() + timeoutMs;
    let lastError = null;
    while (Date.now() < deadline) {
      try {
        if (await this.eval(expression)) return true;
      } catch (error) {
        lastError = error;
      }
      await sleep(150);
    }
    throw new Error(`waitFor(${label}) timed out${lastError ? `: ${lastError.message}` : ""}`);
  }

  async navigate(url) {
    const loaded = this.once("Page.loadEventFired", 30_000).catch(() => undefined);
    await this.send("Page.navigate", { url });
    await loaded;
  }
}

async function ensurePreview() {
  const reachable = async () => {
    try {
      return (await fetch(`${BASE}/manifest.webmanifest`)).ok;
    } catch {
      return false;
    }
  };
  if (await reachable()) return async () => undefined;
  const server = spawn("npx", ["vite", "preview", "--port", new URL(BASE).port || "4173"], {
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env },
  });
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (await reachable()) return async () => server.kill("SIGTERM");
    await sleep(250);
  }
  server.kill("SIGKILL");
  throw new Error(`preview server never answered on ${BASE} — run \`npm run build\` first`);
}

async function launchChrome() {
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), "pecunia-audit-"));
  const child = spawn(
    CHROME,
    [
      "--headless=new",
      `--remote-debugging-port=${PORT}`,
      `--user-data-dir=${profile}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-extensions",
      "--disable-background-networking",
      "--disable-features=Translate,MediaRouter",
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  const endpoint = `http://127.0.0.1:${PORT}`;
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${endpoint}/json/version`);
      if (response.ok) return { child, endpoint, profile };
    } catch {
      /* not up yet */
    }
    await sleep(200);
  }
  child.kill("SIGKILL");
  throw new Error("Chrome never exposed its DevTools endpoint");
}

async function newPage(endpoint) {
  const target = await (await fetch(`${endpoint}/json/new?about:blank`, { method: "PUT" })).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", () => reject(new Error("CDP socket failed")), { once: true });
  });
  const cdp = new Cdp(socket);
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Network.enable");
  return cdp;
}

async function setViewport(cdp, width, height) {
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 2,
    mobile: true,
    screenWidth: width,
    screenHeight: height,
  });
}

/**
 * Blocks whose text is wrapped into a column narrower than a comfortable
 * line — the signature of a flex row that should have stacked on a phone.
 */
const CRAMPED_PROBE = `(() => {
  const rows = [];
  for (const node of document.querySelectorAll("main p, main li, main span, [role=dialog] p, [role=dialog] span, [role=dialog] li")) {
    if (!node.textContent || node.textContent.trim().length < 40) continue;
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.4 || 16;
    if (rect.width === 0 || rect.height === 0) continue;
    const lines = Math.round(rect.height / lineHeight);
    if (rect.width < 150 && lines >= 4) {
      rows.push({
        width: Math.round(rect.width),
        lines,
        text: node.textContent.trim().replace(/\\s+/g, " ").slice(0, 70),
        cls: String(node.className ?? "").slice(0, 50),
      });
    }
  }
  const seen = new Set();
  return rows.filter((row) => {
    const key = row.text + row.width;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 6);
})()`;

const OVERFLOW_PROBE = `(() => {
  const inScroller = (node) => {
    for (let parent = node.parentElement; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent);
      if (style.overflowX === "auto" || style.overflowX === "scroll") return true;
    }
    return false;
  };
  return {
    innerWidth: window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    offenders: Array.from(document.querySelectorAll("body *"))
      .filter((node) => {
        if (node.closest("[role=dialog]")) return false;
        const box = node.getBoundingClientRect();
        return box.width > 0 && box.right > window.innerWidth + 1 && !inScroller(node);
      })
      .slice(0, 4)
      .map((node) => String(node.className ?? node.tagName).slice(0, 60)),
  };
})()`;

const FIELD_ZOOM_PROBE = `(() => {
  /* iOS Safari zooms the page when a focused text field computes under 16px.
     Chrome does not zoom, so font-size is the measurable stand-in. */
  const ignored = new Set(["checkbox", "radio", "range", "file", "color", "hidden", "submit", "button", "reset"]);
  const visible = (node) => {
    const box = node.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && getComputedStyle(node).visibility !== "hidden";
  };
  const fields = Array.from(document.querySelectorAll("input, select, textarea"))
    .filter((node) => !ignored.has((node.getAttribute("type") || "").toLowerCase()))
    .filter(visible);
  return {
    count: fields.length,
    offenders: fields
      .map((node) => ({ node, size: parseFloat(getComputedStyle(node).fontSize) || 0 }))
      .filter((row) => row.size < 16)
      .slice(0, 6)
      .map((row) => ({
        tag:
          row.node.tagName.toLowerCase() +
          (row.node.getAttribute("type") ? "[" + row.node.getAttribute("type") + "]" : ""),
        size: row.size,
        cls: String(row.node.className ?? "").slice(0, 50),
      })),
  };
})()`;

const DIALOG_PROBE = `(() => {
  const dialog = document.querySelector('[role="dialog"]');
  if (!dialog) return null;
  const style = getComputedStyle(dialog);
  const rect = dialog.getBoundingClientRect();
  const contentRight = rect.right - parseFloat(style.paddingRight);
  const contentLeft = rect.left + parseFloat(style.paddingLeft);
  const offenders = [];
  const walk = (node) => {
    const box = node.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) return;
    if (/^(absolute|fixed)$/.test(getComputedStyle(node).position)) return;
    if (box.right > contentRight + 1 || box.left < contentLeft - 1) {
      offenders.push(String(node.className ?? node.tagName).slice(0, 40) + " → " + Math.round(box.right));
    }
    for (const child of node.children) walk(child);
  };
  for (const child of dialog.children) walk(child);
  return {
    innerWidth: window.innerWidth,
    width: Math.round(rect.width),
    left: Math.round(rect.left),
    right: Math.round(rect.right),
    height: Math.round(rect.height),
    scrollHeight: dialog.scrollHeight,
    offenders: offenders.slice(0, 4),
    cramped: [],
  };
})()`;

async function fullScreenshot(cdp, file) {
  const metrics = await cdp.send("Page.getLayoutMetrics");
  const height = Math.min(Math.ceil(metrics.cssContentSize.height), 4000);
  const { data } = await cdp.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: Math.ceil(metrics.cssContentSize.width), height, scale: 1 },
  });
  await fs.mkdir(path.dirname(file), { recursive: true });
  await fs.writeFile(file, Buffer.from(data, "base64"));
  return file;
}

async function viewportScreenshot(cdp, file) {
  const { data } = await cdp.send("Page.captureScreenshot", { format: "png", fromSurface: true });
  await fs.mkdir(path.dirname(file), { recursive: true });
  await fs.writeFile(file, Buffer.from(data, "base64"));
  return file;
}

/** Alt+C opens the global triage dialog. */
async function strokeAltC(cdp) {
  for (const type of ["keyDown", "keyUp"]) {
    await cdp.send("Input.dispatchKeyEvent", {
      type,
      key: "c",
      code: "KeyC",
      windowsVirtualKeyCode: 67,
      modifiers: 1,
      text: type === "keyDown" ? "ç" : undefined,
    });
  }
}

/** A real pointer press: Radix tabs activate on mousedown, not click(). */
async function clickAt(cdp, x, y) {
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none" });
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
}

async function clickSelector(cdp, expression) {
  const point = await cdp.eval(`(() => {
    const node = ${expression};
    if (!node) return null;
    const rect = node.getBoundingClientRect();
    return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
  })()`);
  if (!point) return null;
  await clickAt(cdp, point.x, point.y);
  return point;
}

/**
 * The categorizer wizard only opens from a folded "Other merchants · X" band in
 * the Sankey. ECharts draws to a canvas, so the only honest way to prove the
 * dialog from outside is to sweep the canvas until the HTML tooltip names a
 * folded band, then click that pixel.
 */
async function clickFoldedBand(cdp) {
  // The graph sits below the header and budget cards; pointer events outside the
  // viewport are dropped, so bring the canvas into view first.
  await cdp.eval(`document.querySelector('canvas')?.scrollIntoView({ block: 'center' })`);
  await sleep(700);
  const bounds = await cdp.eval(`(() => {
    const canvas = document.querySelector('canvas');
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    return { x: rect.left, y: rect.top, width: rect.width, height: rect.height };
  })()`);
  if (!bounds) return null;
  if (process.env.AUDIT_DEBUG) {
    console.log(`  canvas ${Math.round(bounds.width)}x${Math.round(bounds.height)} at ${Math.round(bounds.x)},${Math.round(bounds.y)}`);
  }
  // Sweep inside the page: zrender listens on the canvas element, so synthetic
  // mousemoves update the tooltip without a CDP round trip per pixel.
  const hit = await cdp.eval(`(() => {
    const canvas = document.querySelector('canvas');
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const tooltipText = () => {
      const nodes = Array.from(document.querySelectorAll('div'))
        .filter((node) => /pointer-events:\\s*none/.test(node.style.cssText) && node.style.position === 'absolute')
        .filter((node) => node.textContent.trim() && node.style.display !== 'none');
      const node = nodes[nodes.length - 1];
      return node ? node.textContent.replace(/\\s+/g, ' ').trim() : '';
    };
    const step = 4;
    let fallback = null;
    for (let y = rect.top + step; y < rect.top + rect.height; y += step) {
      for (let x = rect.left + step; x < rect.left + rect.width; x += step) {
        canvas.dispatchEvent(new MouseEvent('mousemove', { clientX: x, clientY: y, bubbles: true }));
        const text = tooltipText();
        if (!/Other merchants · .*categorize the \\d+ merchants/.test(text) || text.includes('→')) continue;
        const found = { x: Math.round(x), y: Math.round(y), tooltip: text.slice(0, 120) };
        // The wizard's queue is keyed by bucket name, and "Uncategorized" is the
        // bucket that actually has rows to file; other buckets open empty.
        if (/Other merchants · Uncategorized—/.test(text)) return found;
        fallback ??= found;
      }
    }
    return fallback;
  })()`);
  if (!hit) return null;
  await dismissInstallPrompt(cdp);
  // The fixed header and tab bar both cover the graph; nudge the page so the tap
  // lands on the band rather than on the chrome.
  const viewport = await cdp.eval(`({ width: innerWidth, height: innerHeight })`);
  const safeTop = 150;
  const safeBottom = viewport.height - 140;
  let delta = 0;
  if (hit.y < safeTop) delta = hit.y - safeTop;
  else if (hit.y > safeBottom) delta = hit.y - safeBottom;
  if (delta !== 0) {
    await cdp.eval(`window.scrollBy(0, ${delta})`);
    await sleep(250);
    hit.y -= delta;
  }
  await clickAt(cdp, hit.x, hit.y);
  const under = await cdp.eval(`(() => {
    const node = document.elementFromPoint(${hit.x}, ${hit.y});
    return node ? node.tagName + '.' + (node.className || '').toString().slice(0, 60) : 'none';
  })()`);
  const opened = await cdp
    .waitFor(`!!document.querySelector('[role="dialog"]')`, { timeoutMs: 4000, label: "wizard from band" })
    .then(() => true)
    .catch(() => false);
  return { ...hit, opened, under };
}

async function main() {
  await fs.mkdir(OUT, { recursive: true });
  const stopPreview = await ensurePreview();
  const { child, endpoint, profile } = await launchChrome();
  let cdp;
  const findings = [];
  try {
    cdp = await newPage(endpoint);
    await setViewport(cdp, 390, 844);
    await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
    await cdp.navigate(`${BASE}/login`);
    const status = await cdp.eval(`(async () => {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: ${JSON.stringify(EMAIL)}, password: ${JSON.stringify(PASSWORD)} }),
      });
      return response.status;
    })()`);
    if (status !== 200) throw new Error(`login failed: HTTP ${status}`);
    console.log(`audit out: ${OUT}`);

    for (const route of ROUTES) {
      const name = route === "/" ? "overview" : route.replace(/^\//, "").replace(/\//g, "-");
      await cdp.navigate(`${BASE}${route}`);
      await cdp.waitFor("!!document.querySelector('main')", { label: `main on ${route}` });
      await sleep(1400);
      await cdp.eval("window.scrollTo(0, 0)");
      await sleep(200);
      const shot = await fullScreenshot(cdp, path.join(OUT, `${name}.png`));
      const overflow = await cdp.eval(OVERFLOW_PROBE);
      const cramped = await cdp.eval(CRAMPED_PROBE);
      const fields = await cdp.eval(FIELD_ZOOM_PROBE);
      findings.push({ name, shot, overflow, cramped, fields });
      console.log(`\n${route}`);
      console.log(
        `  overflow: scrollWidth ${overflow.scrollWidth} vs ${overflow.innerWidth}` +
          (overflow.offenders.length ? ` · ${overflow.offenders.join(" | ")}` : ""),
      );
      for (const row of cramped) {
        console.log(`  cramped: ${row.width}px / ${row.lines} lines — "${row.text}"`);
      }
      if (!cramped.length) console.log("  cramped: none");
      console.log(`  fields: ${fields.count} visible, ${fields.offenders.length} under 16px`);
      for (const row of fields.offenders) console.log(`  zoom risk: ${row.tag} ${row.size}px ${row.cls}`);
    }

    // The sign-in screen is the first thing a phone shows and the one that
    // zoomed in the field report: check it logged out, then log back in.
    await cdp.send("Network.enable").catch(() => undefined);
    await cdp.send("Network.clearBrowserCookies").catch(() => undefined);
    await cdp.navigate(`${BASE}/login`);
    await cdp.waitFor(`!!document.querySelector('#r-email')`, { label: "login form" });
    await sleep(700);
    const loginShot = await fullScreenshot(cdp, path.join(OUT, "login.png"));
    const loginOverflow = await cdp.eval(OVERFLOW_PROBE);
    const loginFields = await cdp.eval(FIELD_ZOOM_PROBE);
    findings.push({ name: "login", shot: loginShot, overflow: loginOverflow, cramped: [], fields: loginFields });
    console.log(`\n/login (logged out)`);
    console.log(
      `  overflow: scrollWidth ${loginOverflow.scrollWidth} vs ${loginOverflow.innerWidth}` +
        (loginOverflow.offenders.length ? ` · ${loginOverflow.offenders.join(" | ")}` : ""),
    );
    console.log(`  fields: ${loginFields.count} visible, ${loginFields.offenders.length} under 16px`);
    for (const row of loginFields.offenders) console.log(`  zoom risk: ${row.tag} ${row.size}px ${row.cls}`);
    const relogin = await cdp.eval(`(async () => {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: ${JSON.stringify(EMAIL)}, password: ${JSON.stringify(PASSWORD)} }),
      });
      return response.status;
    })()`);
    if (relogin !== 200) throw new Error(`re-login failed: HTTP ${relogin}`);

    // Triage dialog (Alt+C) — reachable everywhere.
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor("!!document.querySelector('main')", { label: "triage host" });
    await sleep(600);
    await strokeAltC(cdp);
    await cdp.waitFor(`!!document.querySelector('[role="dialog"]')`, { label: "triage dialog" }).catch(() => undefined);
    await sleep(800);
    const triage = await cdp.eval(DIALOG_PROBE);
    const triageCramped = await cdp.eval(CRAMPED_PROBE);
    const triageShot = await viewportScreenshot(cdp, path.join(OUT, "dialog-triage.png"));
    console.log(`\ndialog: triage\n  box ${triage?.width}px · scroll ${triage?.scrollHeight}/${triage?.height}`);
    console.log(`  offenders: ${triage?.offenders.join(" | ") || "none"}`);
    for (const row of triageCramped) console.log(`  cramped: ${row.width}px / ${row.lines} lines — "${row.text}"`);
    findings.push({ name: "dialog-triage", shot: triageShot, dialog: triage, cramped: triageCramped });

    if (!SKIP_WIZARD) {
      // A long window guarantees a long merchant tail, and therefore folded bands.
      await cdp.navigate(`${BASE}/spending?start=2024-01-01&end=2026-12-31&preset=custom`);
      await cdp.waitFor("!!document.querySelector('canvas')", { label: "spending sankey" });
      await sleep(1200);
      // The folded merchant bands live on the second tab; the first one is the
      // income→category graph, which has no merchants to categorize.
      const tab = await clickSelector(
        cdp,
        `Array.from(document.querySelectorAll('[role=tab]')).find((node) => /merchant/i.test(node.textContent))`,
      );
      console.log(`  merchant tab: ${tab ? `${Math.round(tab.x)},${Math.round(tab.y)}` : "not found"}`);
      await sleep(1800);
      await dismissInstallPrompt(cdp);
      const hit = await clickFoldedBand(cdp);
      if (!hit) {
        console.log("\ndialog: wizard — no folded band found (sankey not ready or no long tail)");
      } else {
        await cdp.waitFor(`!!document.querySelector('[role="dialog"]')`, { label: "wizard dialog" }).catch(() => undefined);
        await sleep(900);
        const wizard = await cdp.eval(DIALOG_PROBE);
        const wizardCramped = await cdp.eval(CRAMPED_PROBE);
        const wizardShot = await viewportScreenshot(cdp, path.join(OUT, "dialog-wizard-one.png"));
        console.log(`\ndialog: wizard (clicked ${hit.tooltip} at ${hit.x},${hit.y} opened=${hit.opened} under=${hit.under})`);
        console.log(`  box ${wizard?.width}px · scroll ${wizard?.scrollHeight}/${wizard?.height}`);
        console.log(`  offenders: ${wizard?.offenders.join(" | ") || "none"}`);
        for (const row of wizardCramped) console.log(`  cramped: ${row.width}px / ${row.lines} lines — "${row.text}"`);
        findings.push({ name: "dialog-wizard-one", shot: wizardShot, dialog: wizard, cramped: wizardCramped });

        // Tick several: a header row plus a dense list of merchant rows.
        const manyTab = await cdp.eval(`(() => {
          const button = Array.from(document.querySelectorAll('[role=dialog] button, [role=dialog] [role=tab]')).find((b) => b.textContent.trim() === 'Tick several');
          button?.click();
          return Boolean(button);
        })()`);
        console.log(`\ndialog: wizard many — tab clicked: ${manyTab}`);
        await sleep(700);
        const many = await cdp.eval(DIALOG_PROBE);
        const manyCramped = await cdp.eval(CRAMPED_PROBE);
        const manyShot = await viewportScreenshot(cdp, path.join(OUT, "dialog-wizard-many.png"));
        console.log(`  box ${many?.width}px · scroll ${many?.scrollHeight}/${many?.height}`);
        console.log(`  offenders: ${many?.offenders.join(" | ") || "none"}`);
        for (const row of manyCramped) console.log(`  cramped: ${row.width}px / ${row.lines} lines — "${row.text}"`);
        findings.push({ name: "dialog-wizard-many", shot: manyShot, dialog: many, cramped: manyCramped });

        // AI batch: switch the mode tab, then ask the model. The demo household
        // has an Ollama endpoint, so this is a live run, not a stub.
        await cdp.eval(`(() => {
          const button = Array.from(document.querySelectorAll('button')).find((b) => b.textContent.trim() === 'AI batch');
          button?.click();
          return true;
        })()`);
        await sleep(400);
        const askAi = await cdp.eval(`(() => {
          const button = Array.from(document.querySelectorAll('[role=dialog] button')).find((b) => /Suggest with AI|Ask again/.test(b.textContent));
          button?.click();
          return Boolean(button);
        })()`);
        console.log(`\ndialog: wizard ai — ask clicked: ${askAi}`);
        if (askAi) {
          await cdp
            .waitFor(
              `(() => {
                const dialog = document.querySelector('[role=dialog]');
                if (!dialog) return false;
                // "Stop" only exists while the stream is running; the empty state
                // is rendered underneath it, so wait for the run to finish.
                const running = Array.from(dialog.querySelectorAll('button')).some(
                  (b) => b.textContent.trim() === 'Stop' && b.getClientRects().length > 0,
                );
                if (running) return false;
                const text = dialog.innerText;
                return (
                  /File \\d+ merchants?/.test(text) ||
                  /Nothing asked yet/.test(text) ||
                  /Every suggestion is filed/.test(text) ||
                  /could not/i.test(text)
                );
              })()`,
              { timeoutMs: 120_000, label: "ai rows or empty state" },
            )
            .catch((error) => console.log(`  (ai wait: ${error.message})`));
          await sleep(1200);
          const ai = await cdp.eval(DIALOG_PROBE);
          const aiCramped = await cdp.eval(CRAMPED_PROBE);
          const aiShot = await viewportScreenshot(cdp, path.join(OUT, "dialog-wizard-ai.png"));
          const aiText = await cdp.eval(`(() => {
            const dialog = document.querySelector('[role=dialog]');
            return dialog ? dialog.innerText.replace(/\\n+/g, " | ").slice(0, 700) : "";
          })()`);
          console.log(`  box ${ai?.width}px · scroll ${ai?.scrollHeight}/${ai?.height}`);
          console.log(`  offenders: ${ai?.offenders.join(" | ") || "none"}`);
          console.log(`  text: ${aiText}`);
          for (const row of aiCramped) console.log(`  cramped: ${row.width}px / ${row.lines} lines — "${row.text}"`);
          findings.push({ name: "dialog-wizard-ai", shot: aiShot, dialog: ai, cramped: aiCramped });
          // A toast fires on "suggestions ready"; it must clear the floating tab bar.
          const toast = await cdp.eval(`(() => {
            const list = document.querySelector('[data-sonner-toaster]');
            const nav = document.querySelector('nav[aria-label="Primary"]');
            if (!list) return null;
            const toastBox = list.getBoundingClientRect();
            const navBox = nav ? nav.getBoundingClientRect() : null;
            const cs = getComputedStyle(list);
            return {
              cssBottom: cs.bottom,
              offsetVar: cs.getPropertyValue('--offset-bottom'),
              mobileVar: cs.getPropertyValue('--mobile-offset-bottom'),
              isPhone: window.matchMedia('(max-width: 639px)').matches,
              toasterBottom: Math.round(toastBox.bottom),
              innerHeight: window.innerHeight,
              navTop: navBox ? Math.round(navBox.top) : null,
              overlapsNav: navBox ? toastBox.bottom > navBox.top : null,
            };
          })()`);
          console.log(`  toast: ${JSON.stringify(toast)}`);
          findings.push({ name: "toast", toast });
        }
      }
    }

    await fs.writeFile(path.join(OUT, "findings.json"), JSON.stringify(findings, null, 2));
    const problems = findings.filter(
      (item) =>
        item.cramped?.length ||
        item.fields?.offenders?.length ||
        item.dialog?.offenders?.length ||
        (item.overflow && item.overflow.scrollWidth > item.overflow.innerWidth + 1),
    );
    console.log(
      `\n${problems.length === 0 ? "clean" : `${problems.length} screen(s) with overflow or cramped text`} · ${OUT}`,
    );
    process.exitCode = problems.length === 0 ? 0 : 1;
  } finally {
    if (cdp) await cdp.send("Browser.close").catch(() => undefined);
    child.kill("SIGKILL");
    await stopPreview();
    await fs.rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
