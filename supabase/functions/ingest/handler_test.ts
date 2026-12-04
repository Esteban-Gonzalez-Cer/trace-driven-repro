/**
 * The receiver's rules, with a fake database. Run: deno test supabase/functions/ingest
 * (an end-to-end check with the real Sentry SDK and a local Supabase: docs/demo/PROJECTS.md).
 */
import { type Accepted, createHandler, type Deps, eventItems, MAX_BYTES, sentryKey } from "./handler.ts";

const KEY = "a".repeat(48);
const URL = "https://ref.supabase.co/functions/v1/ingest/api/7/envelope/";
const AUTH = {
  "x-sentry-auth": `Sentry sentry_key=${KEY}, sentry_version=7, sentry_client=sentry.python/3.0`,
};

function assertEquals(actual: unknown, expected: unknown, message = "") {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${message} expected ${e}, got ${a}`);
}

class FakeDb implements Deps {
  stored: Array<[number, Record<string, unknown>]> = [];
  answer: Accepted = "ok";
  broken = false;
  projectKey(projectId: number) {
    return Promise.resolve(projectId === 7 ? KEY : null);
  }
  accept(projectId: number, event: Record<string, unknown>) {
    if (this.broken) return Promise.reject(new Error("down"));
    this.stored.push([projectId, event]);
    return Promise.resolve(this.answer);
  }
}

const encoder = new TextEncoder();
const EVENT = { event_id: "c".repeat(32), exception: { values: [{ type: "KeyError" }] } };

function envelope(...items: string[]) {
  return encoder.encode([JSON.stringify({ event_id: EVENT.event_id }), ...items].join("\n") + "\n");
}
const eventItem = (event: unknown = EVENT) => `{"type":"event"}\n${JSON.stringify(event)}`;

async function gzip(data: BlobPart) {
  const stream = new Blob([data]).stream().pipeThrough(new CompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function send(
  db: FakeDb,
  body: BodyInit | null,
  init: { url?: string; headers?: Record<string, string>; method?: string } = {},
) {
  const handler = createHandler(db);
  const response = await handler(
    new Request(init.url ?? URL, {
      method: init.method ?? "POST",
      headers: init.headers ?? { ...AUTH, "content-encoding": "gzip" },
      body,
    }),
  );
  return { status: response.status, body: await response.json(), headers: response.headers };
}

Deno.test("a gzipped envelope's event is stored for its project", async () => {
  const db = new FakeDb();
  const reply = await send(db, await gzip(envelope(eventItem())));
  assertEquals(reply.status, 200);
  assertEquals(reply.body, { id: EVENT.event_id });
  assertEquals(db.stored, [[7, EVENT]]);
});

Deno.test("only event items are read; others are skipped unparsed", async () => {
  const db = new FakeDb();
  const event = JSON.stringify(EVENT);
  const body = envelope(
    `{"type":"session","length":7}\nnot-js!`,
    `{"type":"event","length":${encoder.encode(event).length}}\n${event}`,
    `{"type":"client_report"}\n{broken`,
  );
  assertEquals((await send(db, await gzip(body))).status, 200);
  assertEquals(db.stored.length, 1);
});

Deno.test("an unknown project and a wrong key get the same 401", async () => {
  const db = new FakeDb();
  const body = await gzip(envelope(eventItem()));
  const wrong = { "x-sentry-auth": `Sentry sentry_key=${"b".repeat(48)}`, "content-encoding": "gzip" };
  const other = URL.replace("/api/7/", "/api/8/");
  assertEquals((await send(db, body, { headers: wrong })).status, 401);
  assertEquals((await send(db, body, { url: other })).status, 401);
  assertEquals((await send(db, body, { headers: { "content-encoding": "gzip" } })).status, 401);
  assertEquals(
    (await send(db, body, { url: `${URL}?sentry_key=${KEY}`, headers: { "content-encoding": "gzip" } }))
      .status,
    200,
  );
  assertEquals(db.stored.length, 1);
});

Deno.test("size is capped as sent and once decompressed (a zip bomb)", async () => {
  const db = new FakeDb();
  const big = new Uint8Array(MAX_BYTES + 1).fill(120);
  assertEquals((await send(db, big, { headers: { ...AUTH } })).status, 413);
  const bomb = new Uint8Array(MAX_BYTES * 3).fill(32);
  bomb.set(envelope(`{"type":"event"}`), 0);
  const zipped = await gzip(bomb);
  if (zipped.length >= MAX_BYTES) throw new Error("the bomb should be small");
  assertEquals((await send(db, zipped)).status, 413);
  assertEquals(db.stored.length, 0);
});

Deno.test("bad bodies and encodings are refused", async () => {
  const db = new FakeDb();
  const plain = { ...AUTH };
  assertEquals((await send(db, encoder.encode("not json\n"), { headers: plain })).status, 400);
  assertEquals(
    (await send(db, envelope(`{"type":"event","length":999}`, "{}"), { headers: plain })).status,
    400,
  );
  assertEquals(
    (await send(db, envelope(...Array(51).fill(`{"type":"session"}\n{}`)), { headers: plain })).status,
    400,
  );
  assertEquals(
    (await send(db, encoder.encode("{}"), { headers: { ...AUTH, "content-encoding": "br" } })).status,
    415,
  );
  assertEquals(
    (await send(db, encoder.encode("not gzip"), { headers: { ...AUTH, "content-encoding": "gzip" } })).status,
    400,
  );
  assertEquals(db.stored.length, 0);
});

Deno.test("the store endpoint takes a bare event", async () => {
  const db = new FakeDb();
  const reply = await send(db, encoder.encode(JSON.stringify(EVENT)), {
    url: URL.replace("envelope", "store"),
    headers: { ...AUTH },
  });
  assertEquals(reply.status, 200);
  assertEquals(db.stored, [[7, EVENT]]);
});

Deno.test("the database's limits become 429 with Retry-After", async () => {
  for (const answer of ["rate_limited", "backlog_full"] as const) {
    const db = new FakeDb();
    db.answer = answer;
    const reply = await send(db, await gzip(envelope(eventItem())));
    assertEquals(reply.status, 429);
    assertEquals(reply.headers.get("retry-after"), "60");
  }
});

Deno.test("a database failure is a 503, and nothing else is answered", async () => {
  const db = new FakeDb();
  db.broken = true;
  assertEquals((await send(db, await gzip(envelope(eventItem())))).status, 503);
  assertEquals((await send(db, null, { method: "GET" })).status, 405);
  assertEquals(
    (await send(db, null, { url: "https://ref.supabase.co/functions/v1/ingest/admin" })).status,
    404,
  );
  assertEquals((await send(db, null, { url: URL.replace("/7/", "/0/") })).status, 401);
});

Deno.test("sentry_key is read from the header or the query", () => {
  assertEquals(sentryKey("Sentry sentry_key=abc, sentry_version=7", null), "abc");
  assertEquals(sentryKey("sentry sentry_version=7,sentry_key=abc", null), "abc");
  assertEquals(sentryKey("Bearer abc", null), null);
  assertEquals(sentryKey(null, "q"), "q");
});

Deno.test("eventItems reads lengths in bytes", () => {
  const event = JSON.stringify({ message: "café" });
  const body = envelope(`{"type":"event","length":${encoder.encode(event).length}}\n${event}`);
  assertEquals(eventItems(body), [{ message: "café" }]);
});
