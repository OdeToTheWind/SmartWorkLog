/* Offline logging (roadmap 2.3).
   Time entries and daily updates made without a connection are kept on this device and sent when it is back.
   Each item carries an id made on the device, so sending it twice (flaky network, two tabs) never duplicates it:
   the server answers the second time with {duplicate: true}.
   The queue is stored per signed-in person and cleared when they sign out. */
import { api } from "./api";

const EVT = "worklog:offline-queue";
const PATHS = { time: "/time/entries", update: "/daily-updates" };

const userId = () => {
  try { return JSON.parse(localStorage.getItem("worklog_user") || "null")?.id || null; } catch { return null; }
};
const key = () => (userId() ? `worklog_outbox_${userId()}` : null);

export const newId = (prefix) => {
  const rnd = (window.crypto?.randomUUID?.() || `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`).replace(/[^A-Za-z0-9-]/g, "");
  return `${prefix}-${rnd}`.slice(0, 64);
};

export function queued() {
  const k = key();
  if (!k) return [];
  try { return JSON.parse(localStorage.getItem(k) || "[]"); } catch { return []; }
}

function save(items) {
  const k = key();
  if (!k) return;
  localStorage.setItem(k, JSON.stringify(items));
  window.dispatchEvent(new CustomEvent(EVT, { detail: items.length }));
}

export function clearOutbox() {
  Object.keys(localStorage).filter((k) => k.startsWith("worklog_outbox_")).forEach((k) => localStorage.removeItem(k));
  window.dispatchEvent(new CustomEvent(EVT, { detail: 0 }));
}

export const onQueueChange = (fn) => {
  const h = (e) => fn(e.detail);
  window.addEventListener(EVT, h);
  return () => window.removeEventListener(EVT, h);
};

const isNetworkError = (e) => !e?.response;

/** Send now if possible; keep it on the device if there is no connection.
    Returns {data} when the server answered, {queued: true} when stored for later. Server errors are thrown. */
export async function sendOrQueue(kind, body) {
  const idField = kind === "time" ? "id" : "client_id";
  const item = { kind, body: { ...body, [idField]: body[idField] || newId(kind === "time" ? "t" : "u") }, at: new Date().toISOString() };
  if (navigator.onLine !== false) {
    try {
      const { data } = await api.post(PATHS[kind], item.body);
      return { data };
    } catch (e) {
      if (!isNetworkError(e)) throw e;
    }
  }
  save([...queued(), item]);
  return { queued: true };
}

let flushing = false;
/** Send everything waiting. Items the server refuses (e.g. a locked week) are dropped and reported. */
export async function flush() {
  if (flushing || navigator.onLine === false) return { sent: 0, failed: [] };
  flushing = true;
  let sent = 0;
  const failed = [];
  try {
    for (const item of queued()) {
      try {
        await api.post(PATHS[item.kind], item.body);
        sent += 1;
      } catch (e) {
        if (isNetworkError(e) || [401, 408, 429, 500, 502, 503, 504].includes(e.response.status)) break; // try later
        failed.push({ item, error: e.response?.data?.detail || `Error ${e.response.status}` });
      }
      save(queued().filter((x) => (x.body.id || x.body.client_id) !== (item.body.id || item.body.client_id)));
    }
  } finally {
    flushing = false;
  }
  return { sent, failed };
}
