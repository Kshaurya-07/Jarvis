// Piece 20 — local test harness for frontend/extension/popup.js.
//
// NOT part of the extension runtime: it is never loaded by popup.html
// or listed in manifest.json. Run it with:
//   node frontend/extension/popup.test-harness.js
//
// It loads popup.js in a VM with stubbed `chrome` (tabs / scripting /
// storage), `document`, `fetch` and `window`, then asserts the cloud
// contract:
//   - every cloud fetch goes to https://jarvis-kumar-shaurya.vercel.app
//     (never 127.0.0.1 / localhost);
//   - every cloud fetch carries `Authorization: Bearer exttok_...`;
//   - the health check hits /api/health;
//   - a 401 surfaces the honest "sign in required" state;
//   - with no token saved, Read explains a token is needed instead of
//     failing cryptically.
// The token used here is a FAKE test value, never a real token.

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const CLOUD = "https://jarvis-kumar-shaurya.vercel.app";
const FAKE_TOKEN = "exttok_test1234abcd";
const EXT_DIR = __dirname;
const popupSrc = fs.readFileSync(path.join(EXT_DIR, "popup.js"), "utf8");

let failures = 0;
let checks = 0;
function check(name, ok, extra) {
  checks += 1;
  if (ok) {
    console.log(`  PASS  ${name}`);
  } else {
    failures += 1;
    console.log(`  FAIL  ${name}${extra ? " — " + extra : ""}`);
  }
}

const flush = async (rounds = 40) => {
  for (let i = 0; i < rounds; i++) {
    await new Promise((r) => setTimeout(r, 0));
  }
};

function makeEl(id) {
  const classes = new Set();
  const listeners = {};
  const el = {
    id,
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    innerHTML: "",
    title: "",
    style: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
    addEventListener: (type, fn) => {
      (listeners[type] = listeners[type] || []).push(fn);
    },
    _fire: async (type, ev) => {
      for (const fn of listeners[type] || []) await fn(ev);
    },
    _listeners: listeners,
    appendChild: () => {},
    remove: () => {},
    querySelector: () => null,
    select: () => {},
    focus: () => {},
  };
  return el;
}

const okJson = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
});

// Build one sandboxed popup instance per scenario.
function runPopup({ storedToken, fetchBehavior }) {
  const elements = {};
  const getEl = (id) => {
    if (!elements[id]) elements[id] = makeEl(id);
    return elements[id];
  };
  const modeRadio = makeEl("mode-summary");
  modeRadio.value = "summary";
  const autoRadio = makeEl("auto-read");
  autoRadio.value = "read";
  const docListeners = {};
  const documentStub = {
    getElementById: getEl,
    querySelector: (sel) => {
      if (String(sel).includes("auto_action")) return autoRadio;
      if (String(sel).includes("mode")) return modeRadio;
      return null;
    },
    querySelectorAll: (sel) => {
      if (String(sel).includes("auto_action")) return [autoRadio];
      return [modeRadio];
    },
    createElement: (tag) => makeEl("created-" + tag),
    addEventListener: (type, fn) => {
      docListeners[type] = fn;
    },
    execCommand: () => true,
  };
  const storageData = storedToken
    ? { jarvis_extension_token: storedToken }
    : {};
  const chromeStub = {
    tabs: {
      query: async () => [
        { id: 7, url: "https://example.com/page", title: "Example Page" },
      ],
    },
    scripting: {
      executeScript: async () => [
        {
          result: {
            url: "https://example.com/page",
            title: "Example Page",
            text: "Hello world page text",
            totalLength: 22,
          },
        },
      ],
    },
    storage: {
      local: {
        get: async (key) => ({ [key]: storageData[key] }),
        set: async (obj) => Object.assign(storageData, obj),
        remove: async (key) => {
          delete storageData[key];
        },
      },
    },
  };
  const fetchCalls = [];
  const fetchStub = async (url, options = {}) => {
    fetchCalls.push({ url, options });
    return fetchBehavior(url, options);
  };
  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    AbortController,
    URL,
    document: documentStub,
    chrome: chromeStub,
    fetch: fetchStub,
    alert: () => {},
  };
  sandbox.window = sandbox; // window.SpeechRecognition etc. stay undefined
  vm.createContext(sandbox);
  vm.runInContext(popupSrc, sandbox, { filename: "popup.js" });
  return {
    elements,
    getEl,
    fetchCalls,
    storageData,
    fireDomReady: async () => {
      await docListeners.DOMContentLoaded();
      await flush();
    },
    clickRead: async () => {
      await getEl("read-btn")._fire("click", {});
      await flush();
    },
  };
}

function assertCloudFetches(label, fetchCalls) {
  check(`${label}: at least one cloud fetch made`, fetchCalls.length > 0);
  for (const c of fetchCalls) {
    check(
      `${label}: fetch goes to cloud base (${c.url})`,
      typeof c.url === "string" && c.url.startsWith(CLOUD + "/"),
      `got ${c.url}`
    );
    check(
      `${label}: fetch never targets localhost (${c.url})`,
      !/127\.0\.0\.1|localhost/.test(c.url),
      `got ${c.url}`
    );
    const auth = c.options.headers && c.options.headers.Authorization;
    check(
      `${label}: fetch carries Authorization Bearer exttok_...`,
      typeof auth === "string" &&
        auth.startsWith("Bearer exttok_") &&
        auth === `Bearer ${FAKE_TOKEN}`,
      `got ${auth}`
    );
  }
}

async function main() {
  console.log("== Static checks ==");
  check("BACKEND_URL is the cloud URL", popupSrc.includes(`"${CLOUD}"`));
  check(
    "no 127.0.0.1 anywhere in popup.js",
    !popupSrc.includes("127.0.0.1"),
    "localhost fallback must be gone"
  );
  check(
    "no localhost string anywhere in popup.js",
    !/localhost/i.test(popupSrc),
    "no localhost fallback in code or comments"
  );
  check("health check hits /api/health", popupSrc.includes("/api/health"));
  check(
    "no bare /health endpoint remains",
    !popupSrc.includes('"/health"') && !popupSrc.includes("`/health`"),
    "cloud health lives at /api/health"
  );
  check(
    "cloudFetch adds Authorization Bearer header",
    popupSrc.includes("Authorization") && popupSrc.includes("Bearer ${token}")
  );
  check(
    "token stored under jarvis_extension_token",
    popupSrc.includes("jarvis_extension_token")
  );
  const manifest = JSON.parse(
    fs.readFileSync(path.join(EXT_DIR, "manifest.json"), "utf8")
  );
  check('manifest name is "Jarvis Companion"', manifest.name === "Jarvis Companion");
  check("manifest version is 0.2.0", manifest.version === "0.2.0");
  check(
    "manifest host_permissions cover the cloud origin",
    Array.isArray(manifest.host_permissions) &&
      manifest.host_permissions.includes(CLOUD + "/*")
  );
  check(
    "manifest keeps activeTab + scripting",
    manifest.permissions.includes("activeTab") &&
      manifest.permissions.includes("scripting")
  );

  console.log("== Scenario A: token saved, cloud healthy, Read works ==");
  const a = runPopup({
    storedToken: FAKE_TOKEN,
    fetchBehavior: (url) => {
      if (url === CLOUD + "/api/health") return okJson(200, { version: "0.2.0" });
      if (url === CLOUD + "/api/extension/read-page") {
        return okJson(200, {
          reply: "Test summary.",
          chars_processed: 22,
          disclosure: "Test disclosure.",
        });
      }
      return okJson(404, {});
    },
  });
  await a.fireDomReady();
  check(
    "health check hits /api/health",
    a.fetchCalls.some((c) => c.url === CLOUD + "/api/health")
  );
  check(
    'status shows "Cloud connected"',
    a.getEl("status-text").textContent === "Cloud connected",
    `got "${a.getEl("status-text").textContent}"`
  );
  assertCloudFetches("A health", a.fetchCalls);
  await a.clickRead();
  check(
    "read-page called on cloud",
    a.fetchCalls.some((c) => c.url === CLOUD + "/api/extension/read-page")
  );
  check(
    'result shows the server reply',
    a.getEl("result-text").textContent === "Test summary.",
    `got "${a.getEl("result-text").textContent}"`
  );
  assertCloudFetches("A all", a.fetchCalls);

  console.log("== Scenario B: token saved, health returns 401 ==");
  const b = runPopup({
    storedToken: FAKE_TOKEN,
    fetchBehavior: (url) => {
      if (url === CLOUD + "/api/health") return okJson(401, { detail: "bad token" });
      return okJson(404, {});
    },
  });
  await b.fireDomReady();
  check(
    '401 health shows honest "Sign in required" state',
    b.getEl("status-text").textContent === "Sign in required",
    `got "${b.getEl("status-text").textContent}"`
  );

  console.log("== Scenario C: no token saved ==");
  const c = runPopup({
    storedToken: null,
    fetchBehavior: () => okJson(200, {}),
  });
  await c.fireDomReady();
  check(
    'no token shows honest "Sign in required" state',
    c.getEl("status-text").textContent === "Sign in required",
    `got "${c.getEl("status-text").textContent}"`
  );
  check("no fetch is made without a token", c.fetchCalls.length === 0);
  await c.clickRead();
  check(
    "Read without a token explains a token is needed",
    /Sign in required/.test(c.getEl("error-message").textContent) &&
      /extension token/.test(c.getEl("error-message").textContent),
    `got "${c.getEl("error-message").textContent}"`
  );
  check("Read without a token makes no fetch", c.fetchCalls.length === 0);

  console.log("== Scenario D: token saved, read-page returns 401 ==");
  const d = runPopup({
    storedToken: FAKE_TOKEN,
    fetchBehavior: (url) => {
      if (url === CLOUD + "/api/health") return okJson(200, { version: "0.2.0" });
      if (url === CLOUD + "/api/extension/read-page") {
        return okJson(401, { detail: "token revoked" });
      }
      return okJson(404, {});
    },
  });
  await d.fireDomReady();
  await d.clickRead();
  check(
    "401 on read-page surfaces the sign-in message",
    /Sign in required/.test(d.getEl("error-message").textContent),
    `got "${d.getEl("error-message").textContent}"`
  );
  assertCloudFetches("D all", d.fetchCalls);

  console.log(`\n${checks - failures}/${checks} checks passed.`);
  if (failures > 0) {
    console.log("HARNESS FAILED");
    process.exitCode = 1;
  } else {
    console.log("HARNESS PASSED");
  }
}

main().catch((err) => {
  console.error("HARNESS ERROR:", err);
  process.exitCode = 1;
});
