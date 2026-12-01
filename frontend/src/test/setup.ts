import "@testing-library/jest-dom";

/**
 * Node 22 ships an experimental global `localStorage` that resolves to
 * undefined unless the process was started with --localstorage-file, and it
 * shadows the one jsdom would install. Tests that exercise the PWA dismissal
 * snooze (and anything else reading a preference) need a real Storage
 * implementation, so install a minimal in-memory one when it is missing.
 */
if (typeof window !== "undefined" && typeof window.localStorage === "undefined") {
  class MemoryStorage implements Storage {
    private data = new Map<string, string>();

    get length() {
      return this.data.size;
    }

    clear() {
      this.data.clear();
    }

    getItem(key: string) {
      return this.data.get(key) ?? null;
    }

    key(index: number) {
      return Array.from(this.data.keys())[index] ?? null;
    }

    removeItem(key: string) {
      this.data.delete(key);
    }

    setItem(key: string, value: string) {
      this.data.set(key, value);
    }
  }

  Object.defineProperty(window, "localStorage", {
    value: new MemoryStorage(),
    configurable: true,
    writable: true,
  });
}
