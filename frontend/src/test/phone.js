// Test helper: makes jsdom answer `matchMedia` as a phone (or not). Call `setPhone(true)` in a test or beforeEach and
// `resetPhone()` in afterEach. Components that call useIsPhone() then render their phone markup.
let phone = false;
const listeners = new Set();

function install() {
  window.matchMedia = (query) => {
    const mq = {
      media: query,
      get matches() { return /max-width:\s*639/.test(query) ? phone : false; },
      addEventListener: (_t, fn) => listeners.add(fn),
      removeEventListener: (_t, fn) => listeners.delete(fn),
      addListener: (fn) => listeners.add(fn),
      removeListener: (fn) => listeners.delete(fn),
      onchange: null,
      dispatchEvent: () => false,
    };
    return mq;
  };
}

export function setPhone(on = true) {
  install();
  phone = on;
  listeners.forEach((fn) => fn());
}

export function resetPhone() {
  phone = false;
  delete window.matchMedia;
  listeners.clear();
}
