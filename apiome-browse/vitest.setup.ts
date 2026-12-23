// Newer Node versions ship a global `localStorage` / `sessionStorage` (Web Storage) that, without
// `--localstorage-file`, shadows jsdom's and leaves `window.localStorage` undefined. Give jsdom
// tests a working in-memory Storage so they behave the same on every Node version.
function hasWorkingStorage(): boolean {
  try {
    return Boolean(window.localStorage);
  } catch {
    return false;
  }
}

if (typeof window !== 'undefined' && !hasWorkingStorage()) {
  for (const name of ['localStorage', 'sessionStorage'] as const) {
    const data = new Map<string, string>();
    const storage = {
      get length() {
        return data.size;
      },
      clear: () => data.clear(),
      getItem: (key: string) => data.get(key) ?? null,
      key: (index: number) => [...data.keys()][index] ?? null,
      removeItem: (key: string) => void data.delete(key),
      setItem: (key: string, value: string) => void data.set(key, String(value)),
    } as Storage;
    for (const target of [window, globalThis]) {
      Object.defineProperty(target, name, { value: storage, configurable: true, writable: true });
    }
  }
}
