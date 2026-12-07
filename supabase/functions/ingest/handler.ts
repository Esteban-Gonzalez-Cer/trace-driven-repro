/**
 * The public crash receiver: a Sentry-compatible endpoint for the apps the owner links on the
 * dashboard. It is the only part of the system the internet can reach, so it does little:
 *
 * 1. `POST .../api/<project>/envelope/` (or `/store/` for a bare event), nothing else, no CORS.
 * 2. At most 1 MB as sent (the declared length is checked before reading).
 * 3. The project's DSN key (`sentry_key` in `X-Sentry-Auth` or the query), compared in constant
 *    time. An unknown project and a wrong key get the same 401, so projects cannot be probed.
 * 4. gzip or deflate undone, and the result again capped at 1 MB while it is produced, so a
 *    small "zip bomb" cannot grow past it.
 * 5. Only `event` items are read (at most 50 items); sessions, reports and the rest are skipped.
 * 6. Each event is stored through the database's `accept_raw_event`, which enforces 60 events a
 *    minute and 100 waiting per project, and 50 MB waiting in total (429 with Retry-After,
 *    which the SDK honors).
 *
 * The event is stored as sent. Turning it into the model's payload (variables only from the
 * app's own frames, strict limits) happens on the owner's Mac, with the tested Python code
 * (src/tracerepro/live/sentry_event.py). The same rules as src/tracerepro/live/ingest.py.
 */

export const MAX_BYTES = 1024 * 1024;
export const MAX_ITEMS = 50;
const PATH = /\/api\/(\d{1,15})\/(envelope|store)\/?$/;

export type Accepted = "ok" | "rate_limited" | "backlog_full";

export interface Deps {
  /** The project's DSN key, or null when there is no such project. */
  projectKey(projectId: number): Promise<string | null>;
  /** Count and store one event (the database's accept_raw_event). */
  accept(projectId: number, event: Record<string, unknown>): Promise<Accepted>;
}

export class Refused extends Error {
  constructor(readonly status: number, readonly detail: string) {
    super(detail);
  }
}

function reply(status: number, body: Record<string, unknown>, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store", ...headers },
  });
}

/** `sentry_key` of `X-Sentry-Auth: Sentry sentry_key=..., sentry_version=7, ...`, else the query's. */
export function sentryKey(header: string | null, queryKey: string | null): string | null {
  if (header) {
    const [scheme, ...rest] = header.trim().split(" ");
    if (scheme?.toLowerCase() === "sentry") {
      for (const part of rest.join(" ").split(",")) {
        const [name, ...value] = part.trim().split("=");
        if (name === "sentry_key") return value.join("=").trim();
      }
    }
  }
  return queryKey;
}

/** Equal strings, compared without an early exit (both hashed first, so lengths do not leak). */
export async function sameKey(given: string, expected: string): Promise<boolean> {
  const encode = (text: string) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [a, b] = await Promise.all([encode(given), encode(expected)]);
  const x = new Uint8Array(a);
  const y = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i]! ^ y[i]!;
  return diff === 0;
}

/** All of a stream, refused past `limit` bytes as soon as it gets there. */
export async function readCapped(stream: ReadableStream<Uint8Array> | null, limit: number, what: string) {
  const chunks: Uint8Array[] = [];
  let size = 0;
  if (stream) {
    const reader = stream.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > limit) throw new Refused(413, `at most ${limit} bytes ${what}`);
        chunks.push(value);
      }
    } catch (error) {
      await reader.cancel().catch(() => undefined);
      if (error instanceof Refused) throw error;
      throw new Refused(400, `the body could not be read ${what}`);
    }
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.byteLength;
  }
  return out;
}

export async function decodeBody(raw: Uint8Array, encoding: string | null): Promise<Uint8Array> {
  const kind = (encoding ?? "identity").trim().toLowerCase();
  if (kind === "identity" || kind === "") return raw;
  if (kind !== "gzip" && kind !== "deflate") {
    throw new Refused(415, `content encoding ${JSON.stringify(kind.slice(0, 20))} is not accepted`);
  }
  // slice(): a copy on a plain ArrayBuffer, which Blob accepts on every TypeScript version.
  const inflated = new Blob([raw.slice()]).stream().pipeThrough(new DecompressionStream(kind));
  return await readCapped(inflated, MAX_BYTES, "once decompressed");
}

const decoder = new TextDecoder("utf-8", { fatal: true });

function jsonObject(bytes: Uint8Array, where: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(decoder.decode(bytes));
  } catch {
    throw new Refused(400, `${where} is not JSON`);
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Refused(400, `${where} is not an object`);
  }
  return value as Record<string, unknown>;
}

function line(bytes: Uint8Array, from: number): [Uint8Array, number] {
  const end = bytes.indexOf(10, from);
  return end === -1 ? [bytes.subarray(from), bytes.length] : [bytes.subarray(from, end), end + 1];
}

function blank(bytes: Uint8Array, from: number): boolean {
  for (let i = from; i < bytes.length; i++) {
    const c = bytes[i];
    if (c !== 10 && c !== 13 && c !== 32 && c !== 9) return false;
  }
  return true;
}

/** The `event` payloads of an envelope; other items are skipped without being parsed. */
export function eventItems(body: Uint8Array): Record<string, unknown>[] {
  let [head, at] = line(body, 0);
  jsonObject(head, "the envelope header");
  const events: Record<string, unknown>[] = [];
  for (let n = 0; n <= MAX_ITEMS; n++) {
    if (blank(body, at)) return events;
    if (n === MAX_ITEMS) throw new Refused(400, `more than ${MAX_ITEMS} items`);
    let headerLine: Uint8Array;
    [headerLine, at] = line(body, at);
    const header = jsonObject(headerLine, "an item header");
    const length = header.length;
    let payload: Uint8Array;
    if (length === undefined || length === null) {
      [payload, at] = line(body, at);
    } else if (
      typeof length === "number" && Number.isInteger(length) && length >= 0 && length <= body.length - at
    ) {
      payload = body.subarray(at, at + length);
      at += length;
      if (body[at] === 10) at += 1;
    } else {
      throw new Refused(400, "an item length is wrong");
    }
    if (header.type === "event") events.push(jsonObject(payload, "an event"));
  }
  return events;
}

export function createHandler(deps: Deps): (request: Request) => Promise<Response> {
  return async (request) => {
    try {
      const url = new URL(request.url);
      const match = PATH.exec(url.pathname);
      if (!match) return reply(404, { detail: "not found" });
      if (request.method !== "POST") return reply(405, { detail: "POST only" }, { allow: "POST" });
      const projectId = Number(match[1]);
      const envelope = match[2] === "envelope";

      const declared = request.headers.get("content-length");
      if (declared !== null && /^\d+$/.test(declared) && Number(declared) > MAX_BYTES) {
        throw new Refused(413, `at most ${MAX_BYTES} bytes`);
      }
      const given = sentryKey(request.headers.get("x-sentry-auth"), url.searchParams.get("sentry_key"));
      const expected = Number.isSafeInteger(projectId) && projectId > 0
        ? await deps.projectKey(projectId)
        : null;
      // The same answer for an unknown project and a wrong key; compare even when unknown.
      const right = await sameKey(given ?? "", expected ?? "\u0000no project");
      if (!given || !expected || !right) throw new Refused(401, "bad or missing key");

      const raw = await readCapped(request.body, MAX_BYTES, "as sent");
      const body = await decodeBody(raw, request.headers.get("content-encoding"));
      const events = envelope ? eventItems(body) : [jsonObject(body, "the event")];
      let firstId: unknown = null;
      for (const event of events) {
        let outcome: Accepted;
        try {
          outcome = await deps.accept(projectId, event);
        } catch {
          throw new Refused(503, "the event could not be stored");
        }
        if (outcome !== "ok") {
          throw new Refused(
            429,
            outcome === "rate_limited"
              ? "too many events; try again in a minute"
              : "too many events waiting; try again later",
          );
        }
        firstId ??= event.event_id ?? null;
      }
      return reply(200, { id: typeof firstId === "string" ? firstId.slice(0, 64) : null });
    } catch (error) {
      if (error instanceof Refused) {
        return reply(
          error.status,
          { detail: error.detail },
          error.status === 429 ? { "retry-after": "60" } : {},
        );
      }
      console.error("ingest failed:", error instanceof Error ? error.name : "unknown");
      return reply(500, { detail: "internal error" });
    }
  };
}
