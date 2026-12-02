// Edge function "decide": receives Approve / Decline clicks from the website.
//
// 1. Checks the caller is signed in AND an approved member.
// 2. Keeps only clicks on that member's OWN orders that are still waiting.
// 3. Saves them in "decisions" and tells GitHub to run the desk right away.
// Also: {action: "run_agents"} from the admin re-runs any city agent that
// missed its time (System check page button).
//
// Secrets to set in Supabase (Edge Functions > Secrets):
//   GH_TOKEN  fine-grained GitHub token (this repo only, Contents: read & write)
//   GH_REPO   housect2020-gif/btc-backtest

import { createClient } from "jsr:@supabase/supabase-js@2";

const VERSION = "2026-12-02 v6 (members, pause, ping, run agents)";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

// Supabase provides the project's secret key under different names depending
// on the project's age; use whichever exists. SERVICE_KEY is a manual fallback.
function secretKey(): string {
  const direct = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || Deno.env.get("SUPABASE_SECRET_KEY");
  if (direct) return direct;
  const many = Deno.env.get("SUPABASE_SECRET_KEYS");
  if (many) {
    try {
      const parsed = JSON.parse(many);
      const first = parsed.default ?? Object.values(parsed)[0];
      if (typeof first === "string") return first;
    } catch { /* not JSON */ }
  }
  return Deno.env.get("SERVICE_KEY") ?? "";
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...cors, "Content-Type": "application/json" },
  });
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  if (req.method !== "POST") return json({ error: "POST only" }, 405);

  const url = Deno.env.get("SUPABASE_URL") ?? "";
  const key = secretKey();
  const ghToken = Deno.env.get("GH_TOKEN") ?? "";
  const ghRepo = Deno.env.get("GH_REPO") ?? "";
  if (!url || !key || !ghToken || !ghRepo) {
    let isPing = false;
    try { isPing = !!(await req.clone().json())?.ping; } catch { /* not JSON */ }
    if (isPing) return json({ ok: false, version: VERSION, secrets: { GH_TOKEN: !!ghToken, GH_REPO: !!ghRepo, secret_key: !!key } });
    const missing = [!url && "SUPABASE_URL", !key && "secret key", !ghToken && "GH_TOKEN", !ghRepo && "GH_REPO"]
      .filter(Boolean).join(", ");
    return json({ error: `The function is missing: ${missing}` }, 500);
  }

  // Read the request body once (it may be a health ping from check.html).
  let body: { ping?: boolean; action?: string; decisions?: { order_id?: unknown; decision?: unknown }[] };
  try {
    body = await req.json();
  } catch {
    return json({ error: "Bad request" }, 400);
  }
  if (body?.ping) {
    // Health check: says which version is deployed and whether secrets exist. Never their values.
    return json({ ok: true, version: VERSION, secrets: { GH_TOKEN: !!ghToken, GH_REPO: !!ghRepo, secret_key: !!key } });
  }

  // Who is calling? The website sends the signed-in user's token.
  const jwt = (req.headers.get("Authorization") ?? "").replace(/^Bearer\s+/i, "");
  const admin = createClient(url, key, { auth: { persistSession: false } });
  const { data: who, error: authError } = await admin.auth.getUser(jwt);
  if (authError || !who?.user) return json({ error: "Please sign in again." }, 401);
  const uid = who.user.id;

  const { data: member } = await admin.from("members").select("status, role").eq("user_id", uid).maybeSingle();
  if (member?.status !== "approved") {
    return json({ error: "Your account isn't approved yet." }, 403);
  }

  // Admin only: ask GitHub to re-run any city agent that missed its time (no trading).
  if ((body as { action?: string })?.action === "run_agents") {
    if (member?.role !== "admin") return json({ error: "Only the admin can start the agents." }, 403);
    const run = await fetch(`https://api.github.com/repos/${ghRepo}/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${ghToken}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "paper-desk",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ event_type: "catch_up" }),
    });
    return json({ started: run.status === 204, github_status: run.status });
  }

  // Paused desks can't trade: the member's own pause, the shutoff, or the admin's stop-all.
  const [{ data: prefs }, { data: control }] = await Promise.all([
    admin.from("settings").select("paused").eq("user_id", uid).maybeSingle(),
    admin.from("control").select("all_paused").eq("id", 1).maybeSingle(),
  ]);
  if (control?.all_paused) return json({ error: "All desks are stopped by the admin right now." }, 423);
  if (prefs?.paused) return json({ error: "Your desk is paused. Resume it in Your settings first." }, 423);

  // Keep only well-formed clicks.
  const wanted = (Array.isArray(body?.decisions) ? body.decisions : [])
    .filter((d) =>
      Number.isInteger(d?.order_id) && (d.order_id as number) > 0 &&
      (d?.decision === "approve" || d?.decision === "decline"))
    .slice(0, 50) as { order_id: number; decision: string }[];
  if (!wanted.length) return json({ error: "No valid decisions in the request." }, 400);

  // Only this member's own orders that are still waiting.
  const { data: open, error: openError } = await admin.from("orders").select("order_id")
    .eq("user_id", uid).eq("status", "pending").in("order_id", wanted.map((d) => d.order_id));
  if (openError) return json({ error: "Could not check your orders: " + openError.message }, 500);
  const openIds = new Set((open ?? []).map((o: { order_id: number }) => o.order_id));
  const rows = wanted.filter((d) => openIds.has(d.order_id))
    .map((d) => ({ order_id: d.order_id, decision: d.decision, decided_by: uid }));
  if (!rows.length) return json({ error: "Those orders are no longer waiting. Refresh the page." }, 409);

  const { error: insertError } = await admin.from("decisions").insert(rows);
  if (insertError) return json({ error: "Could not save: " + insertError.message }, 500);

  // Wake up the desk on GitHub.
  const gh = await fetch(`https://api.github.com/repos/${ghRepo}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${ghToken}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "paper-desk",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ event_type: "approval" }),
  });

  return json({ saved: rows.length, desk_started: gh.status === 204, github_status: gh.status });
});
