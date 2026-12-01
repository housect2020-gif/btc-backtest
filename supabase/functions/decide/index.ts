// Edge function "decide": receives your Approve / Decline clicks from the website.
//
// 1. Checks the request comes from YOU (signed in, email = ALLOWED_EMAIL).
// 2. Saves the decisions in the "decisions" table.
// 3. Tells GitHub to run the desk right away (repository_dispatch "approval").
//
// Secrets to set in Supabase (Edge Functions > Secrets):
//   ALLOWED_EMAIL  your email address
//   GH_TOKEN       fine-grained GitHub token (this repo only, Contents: read & write)
//   GH_REPO        housect2020-gif/btc-backtest

import { createClient } from "jsr:@supabase/supabase-js@2";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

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
  const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
  const allowed = (Deno.env.get("ALLOWED_EMAIL") ?? "").trim().toLowerCase();
  const ghToken = Deno.env.get("GH_TOKEN") ?? "";
  const ghRepo = Deno.env.get("GH_REPO") ?? "";
  if (!url || !key || !allowed || !ghToken || !ghRepo) {
    return json({ error: "The function's secrets aren't all set up yet." }, 500);
  }

  // Who is calling? The website sends the signed-in user's token.
  const jwt = (req.headers.get("Authorization") ?? "").replace(/^Bearer\s+/i, "");
  const admin = createClient(url, key, { auth: { persistSession: false } });
  const { data, error } = await admin.auth.getUser(jwt);
  const email = (data?.user?.email ?? "").toLowerCase();
  if (error || !data?.user || email !== allowed) {
    return json({ error: "Only the desk owner can approve or decline orders." }, 403);
  }

  // Keep only well-formed decisions.
  let body: { decisions?: { order_id?: unknown; decision?: unknown }[] };
  try {
    body = await req.json();
  } catch {
    return json({ error: "Bad request" }, 400);
  }
  const rows = (Array.isArray(body?.decisions) ? body.decisions : [])
    .filter((d) =>
      Number.isInteger(d?.order_id) && (d.order_id as number) > 0 &&
      (d?.decision === "approve" || d?.decision === "decline"))
    .slice(0, 50)
    .map((d) => ({ order_id: d.order_id as number, decision: d.decision as string, decided_by: data.user.id }));
  if (!rows.length) return json({ error: "No valid decisions in the request." }, 400);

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
