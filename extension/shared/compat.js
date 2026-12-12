/**
 * Cross-browser WebExtension API wrapper for Chromium (Chrome/Brave/Vivaldi) and Firefox.
 */

export const ext = globalThis.browser ?? globalThis.chrome;

export async function sessionGet(keys) {
  const area = ext.storage.session ?? ext.storage.local;
  return area.get(keys);
}

export async function sessionSet(items) {
  const area = ext.storage.session ?? ext.storage.local;
  return area.set(items);
}

export async function sessionRemove(keys) {
  const area = ext.storage.session ?? ext.storage.local;
  return area.remove(keys);
}

export async function localGet(keys) {
  return ext.storage.local.get(keys);
}

export async function localSet(items) {
  return ext.storage.local.set(items);
}

export async function sendNativeMessageCompat(hostName, payload) {
  return new Promise((resolve, reject) => {
    try {
      const maybePromise = ext.runtime.sendNativeMessage(hostName, payload, (response) => {
        const lastErr = ext.runtime?.lastError;
        if (lastErr) {
          reject(new Error(lastErr.message));
          return;
        }
        resolve(response);
      });
      if (maybePromise && typeof maybePromise.then === 'function') {
        maybePromise.then(resolve, reject);
      }
    } catch (err) {
      reject(err);
    }
  });
}

export async function sendTabMessageSafe(tabId, message) {
  try {
    return await ext.tabs.sendMessage(tabId, message);
  } catch {
    return null;
  }
}
