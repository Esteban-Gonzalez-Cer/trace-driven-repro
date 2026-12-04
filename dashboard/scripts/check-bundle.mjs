// Fails the build if the built page holds anything that looks like a secret.
// The page is public: only the project address and the publishable key may be in it.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const DIST = new URL("../dist/", import.meta.url).pathname;
const RULES = [
  [/sb_secret_[A-Za-z0-9_-]+/, "a Supabase secret key"],
  [/SUPABASE_SECRET_KEY|SERVICE_ROLE_KEY/, "the name of a server-side secret"],
  [/gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}/, "a GitHub token"],
  [/sk-ant-[A-Za-z0-9_-]{10,}/, "an Anthropic key"],
  [/DEMO_INGEST_KEY|DEMO_WEBHOOK_SECRET|GITHUB_DEMO_TOKEN|GITHUB_APP_KEY_FILE/, "the name of a backend secret"],
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----/, "a private key (the GitHub App's stays on the Mac)"],
  [/not connected to Supabase/, "the development-only sample data (src/test/sample.ts)"],
];

/** A JWT whose payload says role service_role: the legacy secret key. */
function serviceRoleJwt(text) {
  for (const match of text.matchAll(/eyJ[A-Za-z0-9_-]+\.(eyJ[A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+/g)) {
    try {
      const payload = JSON.parse(Buffer.from(match[1], "base64url").toString("utf8"));
      if (payload.role === "service_role") return true;
    } catch {
      // not a JWT after all
    }
  }
  return false;
}

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

const problems = [];
for (const path of files(DIST)) {
  const text = readFileSync(path, "utf8");
  for (const [pattern, what] of RULES) {
    if (pattern.test(text)) problems.push(`${path}: ${what}`);
  }
  if (serviceRoleJwt(text)) problems.push(`${path}: a service_role key`);
  if (path.endsWith(".map")) problems.push(`${path}: a source map (it would publish the source)`);
}
if (problems.length) {
  console.error("The built page must hold no secret:\n  " + problems.join("\n  "));
  process.exit(1);
}
console.log(`bundle check: ${files(DIST).length} files, no secrets`);
