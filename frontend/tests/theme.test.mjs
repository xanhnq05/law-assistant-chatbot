/**
 * FE08R — Real-module unit tests for BOTH production theme engines:
 *   - frontend/src/lib/theme.ts       (User Frontend)
 *   - admin-frontend/src/lib/theme.ts (Admin Portal)
 *
 * Directly imports and executes the production TypeScript modules via Node's
 * native TypeScript support — zero duplicated production logic.
 */
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const FRONTEND_DIR = path.resolve(import.meta.dirname, "..");
const ADMIN_DIR = path.resolve(import.meta.dirname, "../../admin-frontend");

const USER_THEME_URL = pathToFileURL(path.join(FRONTEND_DIR, "src/lib/theme.ts")).href;
const ADMIN_THEME_URL = pathToFileURL(path.join(ADMIN_DIR, "src/lib/theme.ts")).href;

const reqUser = createRequire(pathToFileURL(path.join(FRONTEND_DIR, "package.json")).href);
const reqAdmin = createRequire(pathToFileURL(path.join(ADMIN_DIR, "package.json")).href);

const UserReact = reqUser("react");
const { renderToStaticMarkup: renderUser } = reqUser("react-dom/server");
const AdminReact = reqAdmin("react");
const { renderToStaticMarkup: renderAdmin } = reqAdmin("react-dom/server");

let moduleNonce = 0;

function installBrowserEnv(storageImpl) {
  const attrs = new Map();
  const classes = new Set();
  const eventListeners = new Map();
  let setAttributeCalls = 0;

  const docElement = {
    setAttribute(k, v) {
      setAttributeCalls += 1;
      attrs.set(k, String(v));
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    classList: {
      toggle(cls, force) {
        if (force) classes.add(cls);
        else classes.delete(cls);
        return classes.has(cls);
      },
      contains(cls) {
        return classes.has(cls);
      },
    },
    style: { colorScheme: "" },
  };

  globalThis.document = { documentElement: docElement };
  globalThis.window = {
    localStorage: storageImpl,
    addEventListener(type, fn) {
      if (!eventListeners.has(type)) eventListeners.set(type, new Set());
      eventListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      eventListeners.get(type)?.delete(fn);
    },
    dispatchStorageEvent(key, newValue) {
      const fns = eventListeners.get("storage");
      if (!fns) return;
      for (const fn of Array.from(fns)) {
        fn({ key, newValue });
      }
    },
  };

  return {
    attrs,
    classes,
    docElement,
    eventListeners,
    getSetAttributeCalls: () => setAttributeCalls,
  };
}

function createMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
    removeItem(key) {
      map.delete(key);
    },
  };
}

async function loadFreshModule(baseUrl) {
  moduleNonce += 1;
  return import(`${baseUrl}?fe08r_case=${moduleNonce}`);
}

const TARGETS = [
  {
    name: "User Frontend",
    url: USER_THEME_URL,
    storageKey: "tlpl_user_theme",
    otherKey: "tlpl_admin_theme",
    keyExport: "USER_THEME_STORAGE_KEY",
    React: UserReact,
    render: renderUser,
    expectedDefaultColorScheme: "dark",
    expectedLightColorScheme: "light",
    expectedDarkColorScheme: "dark",
  },
  {
    name: "Admin Portal",
    url: ADMIN_THEME_URL,
    storageKey: "tlpl_admin_theme",
    otherKey: "tlpl_user_theme",
    keyExport: "ADMIN_THEME_STORAGE_KEY",
    React: AdminReact,
    render: renderAdmin,
    expectedDefaultColorScheme: "dark",
    expectedLightColorScheme: "light",
    expectedDarkColorScheme: "dark",
  },
];

test("FE08R: User and Admin production modules expose distinct isolated storage keys", async () => {
  const shared = createMemoryStorage();
  installBrowserEnv(shared);

  const userMod = await loadFreshModule(USER_THEME_URL);
  const adminMod = await loadFreshModule(ADMIN_THEME_URL);

  assert.strictEqual(userMod.USER_THEME_STORAGE_KEY, "tlpl_user_theme");
  assert.strictEqual(adminMod.ADMIN_THEME_STORAGE_KEY, "tlpl_admin_theme");
  assert.notStrictEqual(userMod.USER_THEME_STORAGE_KEY, adminMod.ADMIN_THEME_STORAGE_KEY);

  userMod.writeStoredTheme("dark", shared);
  adminMod.writeStoredTheme("light", shared);

  assert.strictEqual(userMod.readStoredTheme(shared), "dark");
  assert.strictEqual(adminMod.readStoredTheme(shared), "light");

  // Mutating one portal's theme never touches the other portal's storage key
  userMod.setAppTheme("light");
  assert.strictEqual(shared.getItem("tlpl_user_theme"), "light");
  assert.strictEqual(shared.getItem("tlpl_admin_theme"), "light");

  adminMod.setAppTheme("dark");
  assert.strictEqual(shared.getItem("tlpl_admin_theme"), "dark");
  assert.strictEqual(shared.getItem("tlpl_user_theme"), "light");
});

for (const target of TARGETS) {
  test(`FE08R [${target.name}]: parseThemeMode & readStoredTheme handle missing, invalid, null, and throwing getItem`, async () => {
    const store = createMemoryStorage();
    installBrowserEnv(store);
    const mod = await loadFreshModule(target.url);

    assert.strictEqual(mod[target.keyExport], target.storageKey);

    // Valid values
    assert.strictEqual(mod.parseThemeMode("default"), "default");
    assert.strictEqual(mod.parseThemeMode("light"), "light");
    assert.strictEqual(mod.parseThemeMode("dark"), "dark");

    // Invalid / missing values
    for (const bad of ["system", "auto", "DARK", "", " ", null, undefined, 123, {}]) {
      assert.strictEqual(mod.parseThemeMode(bad), "default");
    }

    // Missing storage key
    assert.strictEqual(mod.readStoredTheme(createMemoryStorage()), "default");

    // Invalid persisted value
    assert.strictEqual(
      mod.readStoredTheme(createMemoryStorage({ [target.storageKey]: "invalid-mode" })),
      "default"
    );

    // Explicit null storage
    assert.strictEqual(mod.readStoredTheme(null), "default");

    // Throwing getItem
    const throwingGet = {
      getItem() {
        throw new Error("SecurityError: localStorage.getItem blocked");
      },
    };
    assert.strictEqual(mod.readStoredTheme(throwingGet), "default");

    // Throwing getItem during fresh module boot falls back safely to default
    const envBoot = installBrowserEnv(throwingGet);
    const bootMod = await loadFreshModule(target.url);
    assert.strictEqual(bootMod.getCurrentTheme(), "default");
    assert.strictEqual(envBoot.docElement.getAttribute("data-theme"), "default");
    assert.strictEqual(envBoot.docElement.style.colorScheme, target.expectedDefaultColorScheme);
  });

  test(`FE08R [${target.name}]: throwing localStorage.setItem preserves runtime theme across new component mounts/remounts with zero render DOM mutation`, async () => {
    const throwingWriteStorage = {
      getItem() {
        return null;
      },
      setItem() {
        throw new Error("QuotaExceededError: storage write disabled");
      },
    };
    const env = installBrowserEnv(throwingWriteStorage);
    const mod = await loadFreshModule(target.url);

    // Starts on default when storage has no persisted preference
    assert.strictEqual(mod.getCurrentTheme(), "default");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "default");

    // Multiple subscribers (e.g. header ThemeSelector, settings ThemeSelector, Toaster)
    const subA = [];
    const subB = [];
    const unsubA = mod.subscribeTheme(() => subA.push(mod.getCurrentTheme()));
    const unsubB = mod.subscribeTheme(() => subB.push(mod.getCurrentTheme()));

    // User switches to Dark while localStorage.setItem throws
    mod.setAppTheme("dark");
    assert.strictEqual(mod.getCurrentTheme(), "dark");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "dark");
    assert.strictEqual(env.classes.has("dark"), true);
    assert.strictEqual(env.docElement.style.colorScheme, target.expectedDarkColorScheme);
    assert.deepStrictEqual(subA, ["dark"]);
    assert.deepStrictEqual(subB, ["dark"]);

    // Mount a brand new component calling real useTheme() (simulating route navigation / modal / settings mount)
    function LateMountedSelector() {
      const { theme } = mod.useTheme();
      return target.React.createElement("div", { "data-mounted-theme": theme }, theme);
    }

    const domCallsBeforeMount = env.getSetAttributeCalls();
    const html1 = target.render(target.React.createElement(LateMountedSelector));
    const html2 = target.render(target.React.createElement(LateMountedSelector));
    const domCallsAfterMount = env.getSetAttributeCalls();

    // Must NOT reset runtime theme or DOM to default, and must NOT mutate DOM during render
    assert.strictEqual(html1, '<div data-mounted-theme="dark">dark</div>');
    assert.strictEqual(html2, '<div data-mounted-theme="dark">dark</div>');
    assert.strictEqual(mod.getCurrentTheme(), "dark");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "dark");
    assert.strictEqual(
      domCallsAfterMount,
      domCallsBeforeMount,
      "useTheme() mount/render must not perform DOM mutations"
    );

    // Switch Dark -> Light -> Default: all subscribers stay synchronized
    mod.setAppTheme("light");
    assert.strictEqual(mod.getCurrentTheme(), "light");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "light");
    assert.strictEqual(env.docElement.style.colorScheme, target.expectedLightColorScheme);
    assert.strictEqual(
      target.render(target.React.createElement(LateMountedSelector)),
      '<div data-mounted-theme="light">light</div>'
    );

    mod.setAppTheme("default");
    assert.strictEqual(mod.getCurrentTheme(), "default");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "default");
    assert.deepStrictEqual(subA, ["dark", "light", "default"]);
    assert.deepStrictEqual(subB, ["dark", "light", "default"]);

    unsubA();
    unsubB();

    // Simulated reload with nothing persisted -> falls back to default as required
    mod.setAppTheme("dark");
    const reloadEnv = installBrowserEnv(throwingWriteStorage);
    const reloadedMod = await loadFreshModule(target.url);
    assert.strictEqual(reloadedMod.getCurrentTheme(), "default");
    assert.strictEqual(reloadEnv.docElement.getAttribute("data-theme"), "default");
  });

  test(`FE08R [${target.name}]: cross-tab storage event synchronizes own key, ignores other portal key, and cleans up listener`, async () => {
    const store = createMemoryStorage({ [target.storageKey]: "light" });
    const env = installBrowserEnv(store);
    const mod = await loadFreshModule(target.url);

    assert.strictEqual(mod.getCurrentTheme(), "light");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "light");

    const received = [];
    const unsub1 = mod.subscribeTheme(() => received.push(mod.getCurrentTheme()));
    const unsub2 = mod.subscribeTheme(() => received.push(`b:${mod.getCurrentTheme()}`));

    // Exactly 1 shared window storage listener even with 2 subscribers
    assert.strictEqual(env.eventListeners.get("storage")?.size, 1);

    // Other app's storage event is ignored
    globalThis.window.dispatchStorageEvent(target.otherKey, "dark");
    assert.strictEqual(mod.getCurrentTheme(), "light");
    assert.deepStrictEqual(received, []);

    // Own app's storage event updates runtime theme, DOM, and all subscribers
    globalThis.window.dispatchStorageEvent(target.storageKey, "dark");
    assert.strictEqual(mod.getCurrentTheme(), "dark");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "dark");
    assert.deepStrictEqual(received, ["dark", "b:dark"]);

    // Invalid external value falls back to default
    globalThis.window.dispatchStorageEvent(target.storageKey, "corrupted");
    assert.strictEqual(mod.getCurrentTheme(), "default");
    assert.strictEqual(env.docElement.getAttribute("data-theme"), "default");

    // Unsubscribing all subscribers detaches the window storage listener
    unsub1();
    assert.strictEqual(env.eventListeners.get("storage")?.size, 1);
    unsub2();
    assert.strictEqual(env.eventListeners.get("storage")?.size, 0);
  });
}
