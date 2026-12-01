#!/usr/bin/env node
/**
 * Real-browser PWA verification.
 *
 * Boots the production bundle (`vite preview`), drives headless Chrome over the
 * DevTools protocol with no third-party dependencies, and checks the things a
 * unit test cannot: that the worker installs, that navigations survive the
 * network going away, and that cached figures are actually rendered offline.
 *
 *   npm run build && npm run preview &   # or: npm run verify:pwa
 *   node scripts/pwa-verify.mjs
 *
 * Exit code is 1 if any assertion fails, so it can gate a release.
 */
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const CHROME = process.env.CHROME_PATH ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = (process.env.PWA_BASE_URL ?? "http://localhost:4173").replace(/\/$/, "");
const EMAIL = process.env.PWA_EMAIL ?? "demo@pecunia.home";
const PASSWORD = process.env.PWA_PASSWORD ?? "pecunia-demo-password";
const SHOTS_DIR = path.resolve(process.cwd(), "public/screenshots");
const PORT = Number(process.env.PWA_CDP_PORT ?? 9333);

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  console.log(`${ok ? "  ok  " : " FAIL "} ${name}${detail ? ` — ${detail}` : ""}`);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/* --------------------------------------------------------------- CDP client */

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
      const handlers = this.handlers.get(message.method);
      if (handlers) handlers.forEach((handler) => handler(message.params));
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
      }, 30_000);
    });
  }

  once(method, timeoutMs = 20_000) {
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

/* ------------------------------------------------------------------- chrome */

/** Start `vite preview` when nothing is already serving the build. */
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
  server.stderr.on("data", (chunk) => {
    const text = chunk.toString();
    if (/error/i.test(text)) process.stderr.write(`[preview] ${text}`);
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
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), "pecunia-pwa-"));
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
  cdp.targetId = target.id;
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Network.enable");
  return cdp;
}

async function setViewport(cdp, width, height, mobile) {
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile,
    screenWidth: width,
    screenHeight: height,
  });
}

const NETWORK_STATE = (offline) => ({
  offline,
  latency: offline ? 0 : 10,
  downloadThroughput: offline ? 0 : -1,
  uploadThroughput: offline ? 0 : -1,
  connectionType: offline ? "none" : "wifi",
});

/**
 * Page-level emulation alone is a lie: it sets navigator.onLine and throttles
 * the page's own requests, but a service worker's fetch() keeps talking to the
 * network. Offline is emulated on the worker target too, so cache fallback is
 * exercised for real instead of quietly hitting a live server.
 */
async function setOffline(cdp, offline) {
  await cdp.send("Network.emulateNetworkConditions", NETWORK_STATE(offline));
  for (const sessionId of await attachWorkers(cdp)) {
    await cdp
      .send("Network.emulateNetworkConditions", NETWORK_STATE(offline), sessionId)
      .catch(() => undefined);
  }
}

const workerSessions = [];
async function attachWorkers(cdp) {
  const { targetInfos } = await cdp.send("Target.getTargets");
  const workers = targetInfos.filter((info) => info.type === "service_worker" && /\/sw\.js/.test(info.url));
  for (const worker of workers) {
    if (workerSessions.includes(worker.targetId)) continue;
    try {
      const { sessionId } = await cdp.send("Target.attachToTarget", {
        targetId: worker.targetId,
        flatten: true,
      });
      await cdp.send("Network.enable", {}, sessionId);
      workerSessions.push(worker.targetId);
      workerSessions.sessionIds = [...(workerSessions.sessionIds ?? []), sessionId];
    } catch {
      /* worker restarting */
    }
  }
  return workerSessions.sessionIds ?? [];
}

async function screenshot(cdp, file) {
  const { data } = await cdp.send("Page.captureScreenshot", { format: "png", fromSurface: true });
  await fs.mkdir(path.dirname(file), { recursive: true });
  await fs.writeFile(file, Buffer.from(data, "base64"));
  return file;
}

/* --------------------------------------------------------------------- main */

async function main() {
  console.log(`PWA verification against ${BASE}\n`);
  const stopPreview = await ensurePreview();
  const { child, endpoint, profile } = await launchChrome();
  let cdp;
  try {
    cdp = await newPage(endpoint);
    await setViewport(cdp, 1280, 800, false);

    // ---------------------------------------------------------------- sign in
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
    check("demo sign-in via the proxied API", status === 200, `HTTP ${status}`);

    // ------------------------------------------------------- worker lifecycle
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor("!!navigator.serviceWorker", { label: "serviceWorker API" });
    const registration = await cdp.eval(`(async () => {
      const ready = await navigator.serviceWorker.ready;
      return {
        scope: ready.scope,
        state: ready.active && ready.active.state,
        controlled: !!navigator.serviceWorker.controller,
        caches: await caches.keys(),
      };
    })()`);
    check("service worker activates", registration.state === "activated", registration.state);
    check("worker controls the open page", registration.controlled);
    check("worker scope covers the app root", registration.scope === `${BASE}/`, registration.scope);
    check(
      "precache cache exists",
      registration.caches.some((name) => name.startsWith("pecunia-shell-")),
      registration.caches.join(", "),
    );

    const precached = await cdp.eval(`(async () => {
      const names = (await caches.keys()).filter((name) => name.startsWith("pecunia-shell-"));
      if (!names.length) return [];
      const cache = await caches.open(names[0]);
      return (await cache.keys()).map((request) => new URL(request.url).pathname);
    })()`);
    check("app shell is precached", precached.includes("/index.html"), `${precached.length} entries`);
    check("offline fallback page is precached", precached.includes("/offline.html"));

    // ------------------------------------------------------ populate UI + API
    await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: "dashboard figures" });
    const onlineFigures = await cdp.eval(
      `(() => { const node = document.querySelector("[data-money]"); return node && node.textContent; })()`,
    );
    check("dashboard renders live figures", Boolean(onlineFigures), String(onlineFigures).trim());

    for (const route of ["/transactions", "/spending"]) {
      await cdp.navigate(`${BASE}${route}`);
      await cdp.waitFor("!!document.querySelector('main')", { label: `main on ${route}` });
      await sleep(1200);
    }

    const apiCache = await cdp.eval(`(async () => {
      const names = (await caches.keys()).filter((name) => name.startsWith("pecunia-api-"));
      let entries = 0;
      const paths = [];
      for (const name of names) {
        const cache = await caches.open(name);
        const keys = await cache.keys();
        entries += keys.length;
        paths.push(...keys.map((request) => new URL(request.url).pathname));
      }
      return { entries, paths };
    })()`);
    check("GET responses are cached for offline replay", apiCache.entries > 0, `${apiCache.entries} entries`);
    check(
      "analytics endpoints are among them",
      apiCache.paths.some((p) => p.startsWith("/api/analytics/")),
      apiCache.paths.slice(0, 4).join(", "),
    );

    // --------------------------------------------------------- install surface
    const manifest = await cdp.send("Page.getAppManifest").catch(() => null);
    if (manifest) {
      check(
        "manifest parses without errors",
        (manifest.errors?.length ?? 0) === 0,
        JSON.stringify(manifest.errors ?? []),
      );
      const parsed = manifest.data ? JSON.parse(manifest.data) : null;
      check("manifest is named", parsed?.name === "Pecunia — Household Finance", parsed?.name);
      check("manifest is standalone", parsed?.display === "standalone");
      check(
        "manifest start_url stays inside scope",
        Boolean(parsed?.start_url?.startsWith("/")),
        parsed?.start_url,
      );
    } else {
      check("manifest parses without errors", false, "Page.getAppManifest unavailable");
    }

    const installability = await cdp.send("Page.getInstallabilityErrors").catch(() => null);
    if (installability) {
      const errors = installability.installabilityErrors ?? [];
      check(
        "Chrome reports the app installable",
        errors.length === 0,
        errors.map((e) => `${e.errorId}: ${e.errorArguments?.join(",") ?? ""}`).join("; "),
      );
    } else {
      check("Chrome reports the app installable", false, "Page.getInstallabilityErrors unavailable");
    }

    // -------------------------------------------------------------- offline UX
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: "dashboard before offline" });

    await setOffline(cdp, true);
    await cdp
      .navigate(`${BASE}/transactions`)
      .catch((error) => console.log(`  (offline nav: ${error.message})`));
    await cdp
      .waitFor(`/transactions/i.test(document.body.innerText) && document.body.innerText.length > 200`, {
        timeoutMs: 20_000,
        label: "offline transactions render",
      })
      .catch(() => undefined);
    const offlineTransactions = await cdp.eval(`(() => ({
      title: document.title,
      pathname: location.pathname,
      text: document.body.innerText,
      rows: document.querySelectorAll("tbody tr").length,
      controlled: !!navigator.serviceWorker.controller,
      online: navigator.onLine,
    }))()`);
    check(
      "offline navigation serves the cached shell for the requested route",
      offlineTransactions.title.includes("Pecunia") && offlineTransactions.pathname === "/transactions",
      `${offlineTransactions.pathname} · ${offlineTransactions.title}`,
    );
    check(
      "offline transactions table is replayed from the API cache",
      offlineTransactions.rows > 0,
      `${offlineTransactions.rows} rows`,
    );
    check(
      "offline banner is shown",
      /you're offline/i.test(offlineTransactions.text),
      offlineTransactions.text.split("\n").find((line) => /offline/i.test(line)) ?? "",
    );

    await cdp.navigate(`${BASE}/`).catch(() => undefined);
    await cdp
      .waitFor(`!!document.querySelector("[data-money]")`, { timeoutMs: 15_000, label: "offline figures" })
      .catch(() => undefined);
    const offlineFigures = await cdp.eval(
      `(() => { const node = document.querySelector("[data-money]"); return node && node.textContent; })()`,
    );
    check(
      "cached figures render with no network",
      Boolean(offlineFigures) && offlineFigures === onlineFigures,
      `${onlineFigures} online / ${offlineFigures} offline`,
    );

    // A route never visited before must still boot (shell is precached).
    await cdp.navigate(`${BASE}/investments`).catch(() => undefined);
    await cdp
      .waitFor(`document.body.innerText.length > 200`, { timeoutMs: 15_000, label: "cold offline render" })
      .catch(() => undefined);
    const coldOffline = await cdp.eval(`(() => ({
      title: document.title,
      pathname: location.pathname,
      text: document.body.innerText.slice(0, 600),
    }))()`);
    check(
      "an unvisited route still boots offline (shell fallback)",
      coldOffline.title.includes("Pecunia") && coldOffline.pathname === "/investments",
      `${coldOffline.pathname} · ${coldOffline.title}`,
    );

    // No fabricated data: an endpoint that was never cached must fail, not
    // resolve with something stale.
    const uncached = await cdp.eval(`(async () => {
      try {
        const response = await fetch("/api/analytics/never-visited-endpoint");
        return { resolved: true, status: response.status };
      } catch (error) {
        return { resolved: false, error: String(error) };
      }
    })()`);
    check(
      "uncached GETs fail offline instead of inventing data",
      uncached.resolved === false || (uncached.resolved && uncached.status >= 400),
      JSON.stringify(uncached),
    );

    await setOffline(cdp, false);

    // ---------------------------------------------------------------- reload
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: "reconnected dashboard" });
    const backOnline = await cdp.eval(`(() => ({
      online: navigator.onLine,
      banner: /You're offline/i.test(document.body.innerText),
    }))()`);
    check("reconnects and drops the offline banner", backOnline.online && !backOnline.banner);

    // ----------------------------------------------------------- screenshots
    await setViewport(cdp, 1280, 800, false);
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: "wide screenshot" });
    await sleep(600);
    const wide = await screenshot(cdp, path.join(SHOTS_DIR, "wide.png"));

    await setViewport(cdp, 720, 1280, true);
    await cdp.navigate(`${BASE}/`);
    await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: "narrow screenshot" });
    await sleep(600);
    const narrow = await screenshot(cdp, path.join(SHOTS_DIR, "narrow.png"));
    check("screenshots captured for the manifest", true, `${wide}, ${narrow}`);

    // A standalone app cannot pinch-zoom its way out of horizontal overflow, so
    // every common phone width has to fit.
    for (const width of [360, 390, 430, 720]) {
      await setViewport(cdp, width, 844, true);
      await cdp.navigate(`${BASE}/`);
      await cdp.waitFor(`!!document.querySelector("[data-money]")`, { label: `overflow check ${width}` });
      await sleep(400);
      const metrics = await cdp.eval(`(() => ({
        innerWidth: window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        offenders: Array.from(document.querySelectorAll("main *"))
          .filter((node) => node.getBoundingClientRect().right > window.innerWidth + 1)
          .slice(0, 3)
          .map((node) => node.getAttribute("class") || node.tagName),
      }))()`);
      check(
        `no horizontal overflow at ${width}px`,
        metrics.scrollWidth <= metrics.innerWidth + 1,
        `scrollWidth ${metrics.scrollWidth} vs ${metrics.innerWidth}${metrics.offenders.length ? ` · ${metrics.offenders.join(" | ")}` : ""}`,
      );
    }
  } finally {
    try {
      await cdp?.send("Browser.close");
    } catch {
      /* already gone */
    }
    child.kill("SIGKILL");
    await fs.rm(profile, { recursive: true, force: true }).catch(() => undefined);
    await stopPreview();
  }

  const failed = results.filter((result) => !result.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  if (failed.length) {
    console.log(`Failed: ${failed.map((result) => result.name).join("; ")}`);
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
