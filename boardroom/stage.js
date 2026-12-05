"use strict";
const node = (id) => document.getElementById(id);
const money = new Intl.NumberFormat("en-GB");
const dateFormat = new Intl.DateTimeFormat("en-GB", {day:"numeric", month:"short", year:"numeric", timeZone:"UTC"});
const day = (iso) => dateFormat.format(new Date(iso + "T00:00:00Z"));
const label = (id, value) => { node(id).textContent = value; };
let model;
let sending = false;
let polling = false;
let boardText = "";
let lastActionError = "";

function list(id, lines) {
  node(id).replaceChildren(...lines.map((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
}
function paint(state) {
  if (model && state.revision === model.revision) return;
  model = state;
  const {phase, days, flags} = state;
  const {issue, prior, priorHistory, correction, count, sheet} = state.case;
  const caught = flags.some((item) => item.row === issue.row);
  for (const scene of ["vote","reveal","rule","board","answer"]) node(scene).hidden = scene !== phase;
  node("reset").hidden = phase === "vote";
  if (phase === "vote") {
    document.querySelectorAll("details").forEach((item) => { item.open = false; });
    label("opening-date", day(issue.date));
    label("vote-amount", money.format(issue.amount));
    label("vote-payee", issue.payee);
    label("vote-date", day(issue.date));
    list("prior-history", priorHistory.map((p) => day(p.date) + " · VND " + money.format(p.amount) + " · row " + p.row));
  } else if (phase === "reveal") {
    label("reveal-vote", state.vote === "review"
      ? "You held the request for review. Munia released it. Its ledger records the second payment as a mistake."
      : "You chose to release the request. Munia did too. Its ledger records the second payment as a mistake.");
    label("offset-note", "Finance recovered the extra payment by reducing the August payment to zero.");
    label("prior-day", day(prior.date)); label("prior-source", sheet + " · row " + prior.row);
    label("second-day", day(issue.date)); label("second-source", sheet + " · row " + issue.row);
    label("prior-amount", money.format(prior.amount)); label("second-amount", money.format(issue.amount));
    label("source-note", "The August correction appears on " + day(correction.date) + " in row " + correction.row + ".");
  } else if (phase === "rule") {
    node("days").value = days; label("rule-days", days);
    label("rule-total", count + " payments"); label("hold-count", flags.length);
    const others = flags.length - Number(caught);
    label("duplicate-result", (caught ? "Flags the documented July duplicate." : "Misses the documented July duplicate.")
      + (others ? " Also flags " + others + " other recorded payment" + (others === 1 ? "." : "s.") : ""));
    node("fit-result").hidden = !state.optimized;
    if (state.optimized) {
      const windows = state.fittedWindows;
      label("fit-result", "On these records, windows from " + windows[0] + " to " + windows[windows.length-1]
        + " days flag just that one entry. Try one more day and inspect what else gets held.");
    }
    list("flag-list", flags.length ? flags.map((f) => day(f.date) + " · " + f.payee + " · VND "
      + money.format(f.amount) + " · row " + f.row + " matches row " + f.priorRow + " (" + f.days + " days earlier).")
      : ["No positive contractor payment matched within this window."]);
  } else if (phase === "board") {
    const line = "A " + days + "-day review of repeat payments would have flagged " + flags.length
      + " of Munia’s " + count + " recorded contractor payments. "
      + (caught ? "The July duplicate is among them." : "The July duplicate would have passed.");
    const action = "For a pilot, Finance would compare each flagged request with the underlying invoice before releasing it. "
      + "The replay checks each entry against earlier recorded payments. All payment decisions here are hypothetical.";
    label("board-main", line); label("board-action", action); label("copy", "Copy board note");
    const run = state.nextRun;
    const runTitle = "Staged run · " + day(run.date) + " · VND " + money.format(run.total);
    const runResult = run.held + " of " + run.count + " amounts flagged. VND " + money.format(run.toCheck)
      + " passes this rule for a funding check.";
    label("run-heading", runTitle); label("run-result", runResult);
    let walletResult = "";
    if (state.wallet) {
      const when = new Date(state.wallet.at).toLocaleString();
      walletResult = "Airwallex sandbox · " + when + " · VND " + money.format(state.wallet.availableVnd)
        + " available. " + (run.toCheck === 0 ? "All five amounts would go to Finance for review."
          : run.toCheck > state.wallet.availableVnd
          ? "Finance would need to check the funding currency and FX for this scenario."
          : "The VND balance covers this staged amount.");
    }
    label("wallet-result", walletResult);
    boardText = [line, action, runTitle, runResult, walletResult].filter(Boolean).join("\n\n");
  } else if (phase === "answer") {
    label("answer-heading",state.answer.question);
    label("answer-text",state.answer.text);
    const lines = state.answer.evidence.map((row) => {
      const block = document.createElement("div");
      block.className = "evidence";
      const heading = document.createElement("strong");
      heading.textContent = day(row.date) + " · VND " + money.format(row.amount);
      const source = document.createElement("small");
      source.textContent = sheet + " · row " + row.row + " · " + row.payee;
      const note = document.createElement("p");
      note.textContent = row.note;
      block.append(heading, source, note);
      return block;
    });
    node("answer-evidence").replaceChildren(...lines);
  }
}
function errorText(error) {
  label("status", "The rehearsal could not refresh. " + error.message);
}
async function command(action, fields = {}) {
  if (sending) return;
  sending = true;
  lastActionError = ""; label("status","");
  try {
    const response = await fetch("/control", {method:"POST", headers:{"Content-Type":"application/json","X-Munia-Rehearsal":"1"},
      body:JSON.stringify({action, ...fields})});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Check the local server.");
    paint(data); label("status","");
  } catch (error) { lastActionError = error.message; label("status", lastActionError); }
  finally { sending = false; }
}
async function refresh() {
  if (sending || polling) return;
  polling = true;
  const beganAt = model?.revision;
  try {
    const response = await fetch("/state", {cache:"no-store"});
    if (!response.ok) throw new Error("Check the local server.");
    const data = await response.json();
    if (!sending && model?.revision === beganAt) { paint(data); label("status",lastActionError); }
  } catch (error) { if (!sending) errorText(error); }
  finally { polling = false; }
}
node("hold").addEventListener("click", () => command("vote", {choice:"review"}));
node("release").addEventListener("click", () => command("vote", {choice:"release"}));
node("reset").addEventListener("click", () => command("reset"));
node("test-rule").addEventListener("click", () => command("rule", {days:model.days}));
node("days").addEventListener("change", (event) => command("rule", {days:Number(event.target.value)}));
node("optimize").addEventListener("click", () => command("find"));
node("to-board").addEventListener("click", () => command("board"));
node("revise").addEventListener("click", () => command("rule", {days:model.days}));
node("answer-rule").addEventListener("click", () => command("rule", {days:model.days}));
node("wallet").addEventListener("click", async () => {
  const button = node("wallet");
  button.disabled = true; button.textContent = "Reading Airwallex sandbox…";
  await command("wallet");
  button.disabled = false; button.textContent = "Check Airwallex sandbox funding";
});
node("copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(boardText); label("copy","Copied"); }
  catch { label("status","Select the board note to copy it."); }
});
refresh();
window.setInterval(refresh, 900);
