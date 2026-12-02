"use strict";
const el = (id) => document.getElementById(id);
const dateFmt = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const monthFmt = new Intl.DateTimeFormat("en-GB", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});
const shortMonthFmt = new Intl.DateTimeFormat("en-GB", {
  month: "short",
  year: "2-digit",
  timeZone: "UTC",
});
const numbers = new Intl.NumberFormat("en-AU", { maximumFractionDigits: 2 });
const showDay = (value) => dateFmt.format(new Date(value + "T00:00:00Z"));
const showMonth = (value) => monthFmt.format(new Date(value.slice(0, 7) + "-01T00:00:00Z"));
function plusDays(value, days) {
  const day = new Date(value + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() + days);
  return day.toISOString().slice(0, 10);
}
function node(tag, value, cls) {
  const n = document.createElement(tag);
  if (value !== undefined) n.textContent = value;
  if (cls) n.className = cls;
  return n;
}
function replace(id, rows) {
  el(id).replaceChildren(...rows);
}
let model = null;
let saving = false;
let retryDate = null;
let localError = "";

async function api(path, body) {
  const options =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Coastline-Request": "1",
          },
          body: JSON.stringify(body),
        };
  const response = await fetch(path, { cache: "no-store", ...options });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The local demo could not save the change.");
  return result;
}
function setNotice(text, retry) {
  el("notice").hidden = !text;
  el("notice-text").textContent = text || "";
  el("retry").hidden = !retry;
}
function render() {
  if (!model) return;
  const s = model,
    p = s.proposal,
    receipt = s.receipt;
  el("golive").min = s.effective;
  el("golive").value = p.date;
  for (const id of ["golive", "target", "delayed"]) el(id).disabled = saving || Boolean(s.pending);
  el("target").setAttribute("aria-pressed", String(p.date === s.target));
  el("delayed").setAttribute("aria-pressed", String(p.date === plusDays(s.target, 21)));
  el("cards").setAttribute("aria-busy", String(saving));
  el("dec-amount").textContent = numbers.format(p.december);
  const months = [...new Set(["2026-11", "2026-12", "2027-01", p.month])].sort();
  replace(
    "bars",
    months.map((m) => {
      const active = m === p.month;
      const row = node("div", undefined, "bar-row" + (active ? " active" : ""));
      const track = node("div", undefined, "bar-track");
      track.setAttribute("aria-hidden", "true");
      track.append(node("span", undefined, "bar-fill"));
      row.append(
        node("span", shortMonthFmt.format(new Date(m + "-01T00:00:00Z"))),
        track,
        node("span", numbers.format(active ? p.subtotal : 0), "bar-value"),
      );
      return row;
    }),
  );
  el("forecast-story").textContent = p.december
    ? "Due " + showDay(p.due) + " if issued on go-live and paid on terms."
    : "AUD " +
      numbers.format(p.subtotal) +
      " falls due in " +
      showMonth(p.due) +
      " if issued on go-live.";
  el("customer").textContent = p.customer;
  el("invoice-date").textContent = showDay(p.date);
  el("net-label").textContent = "Due date · Net " + p.net;
  el("due-date").textContent = showDay(p.due);
  replace(
    "lines",
    p.lines.map((l) => {
      const tr = node("tr");
      tr.append(node("td", l.description), node("td", numbers.format(l.amount)));
      return tr;
    }),
  );
  el("subtotal").textContent = "AUD " + numbers.format(p.subtotal);
  el("draft-badge").textContent = receipt
    ? s.pending
      ? "Last verified draft"
      : "Verified Xero draft"
    : "Local preview";
  el("draft-badge").classList.toggle("verified", Boolean(receipt && !s.pending));
  el("invoice-foot").textContent = receipt
    ? receipt.number + " · Verified " + new Date(receipt.checkedAt).toLocaleString()
    : "Local rehearsal preview. A Xero connection enables draft sync.";
  el("xero-link").hidden = !receipt;
  if (receipt) el("xero-link").href = receipt.url;
  else el("xero-link").removeAttribute("href");
  el("event-count").textContent =
    "Latest " + s.history.length + (s.history.length === 1 ? " revision" : " revisions");
  replace(
    "history",
    s.history.map((event) => {
      const due = plusDays(event.date, p.net);
      const tr = node("tr");
      for (const value of [
        "v" + event.revision,
        showDay(event.date),
        showDay(due),
        "AUD " + numbers.format(due.slice(0, 7) === "2026-12" ? p.subtotal : 0),
        event.source === "xero" ? "Verified in Xero" : "Local preview",
      ])
        tr.append(node("td", value));
      return tr;
    }),
  );
  const facts = [
    ["Reference", p.reference],
    ["Contract target", showDay(s.target)],
    ["Signing instalment", "AUD " + numbers.format(s.signing) + " · separate"],
    ["Go-live subtotal", "AUD " + numbers.format(p.subtotal)],
    ["Payment terms", "Net " + p.net + " calendar days"],
  ];
  replace(
    "terms-list",
    facts.map(([k, v]) => {
      const r = node("div");
      r.append(node("dt", k), node("dd", v));
      return r;
    }),
  );
  el("xero-status").textContent =
    s.xero.warning ||
    (s.xero.connected
      ? "Connected to " + s.xero.org + ". Only the Coastline sales draft is synced."
      : "Local preview is active. Connect a Xero Demo Company for a provider-verified draft.");
  el("client").placeholder = s.xero.clientConfigured
    ? "Saved client ID"
    : "Desktop application client ID";
  el("sync").hidden = !s.xero.connected || Boolean(receipt && !s.pending);
  el("balance-status").textContent = s.sandbox
    ? "Last successful sandbox read · " + new Date(s.sandbox.at).toLocaleString()
    : "A fresh read uses the signed-in Airwallex sandbox CLI.";
  replace(
    "balance-pair",
    s.sandbox
      ? ["AUD", "VND"].map((c) => node("span", c + " " + numbers.format(s.sandbox.currencies[c])))
      : [],
  );
  const notice = s.pending
    ? "Xero verification pending for " +
      showDay(s.pending.date) +
      ". " +
      (s.pending.message || "Both panels show the last saved revision.")
    : localError;
  if (!saving) setNotice(notice, Boolean(retryDate || s.pending));
}
async function refresh() {
  model = await api("/api/state");
  render();
}
async function change(value) {
  if (saving || !model || !value) return;
  saving = true;
  localError = "";
  retryDate = null;
  render();
  setNotice(
    model.xero.connected
      ? "Updating the Xero draft and verifying its dates…"
      : "Updating the draft preview and forecast…",
    false,
  );
  try {
    model = await api("/api/events/go-live", { date: value, revision: model.revision });
    el("announcement").textContent =
      "Saved. Invoice due " +
      showDay(model.proposal.due) +
      ". December forecast AUD " +
      numbers.format(model.proposal.december) +
      ".";
  } catch (error) {
    localError = error.message;
    try {
      model = await api("/api/state");
    } catch {
      /* Retain the last verified view while offline. */
    }
    retryDate = model.pending ? model.pending.date : value;
  } finally {
    saving = false;
    render();
  }
}
el("golive").addEventListener("change", (event) => {
  if (!event.target.value || !event.target.validity.valid) {
    localError = "Choose a valid date on or after the effective date.";
    render();
    return;
  }
  change(event.target.value);
});
el("target").addEventListener("click", () => change(model.target));
el("delayed").addEventListener("click", () => change(plusDays(model.target, 21)));
el("retry").addEventListener("click", () => change(model.pending?.date || retryDate));
el("terms").addEventListener("click", () => el("source-dialog").showModal());
el("connections").addEventListener("click", () => {
  el("connection-message").textContent = "";
  el("connection-dialog").showModal();
});
document
  .querySelectorAll("dialog .close")
  .forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));
document.querySelectorAll("dialog").forEach((d) =>
  d.addEventListener("click", (e) => {
    if (e.target !== d) return;
    const r = d.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      d.close();
  }),
);
el("authorize").addEventListener("click", async () => {
  const button = el("authorize");
  button.disabled = true;
  try {
    const result = await api("/api/xero/connect", { clientId: el("client").value.trim() });
    location.assign(result.url);
  } catch (error) {
    el("connection-message").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
el("sync").addEventListener("click", async () => {
  el("connection-dialog").close();
  await change(model.pending?.date || model.proposal.date);
});
el("balance").addEventListener("click", async () => {
  const b = el("balance");
  b.disabled = true;
  b.textContent = "Reading sandbox…";
  el("connection-message").textContent = "";
  try {
    model = await api("/api/airwallex/refresh", {});
    render();
  } catch (error) {
    el("connection-message").textContent = error.message;
  } finally {
    b.disabled = false;
    b.textContent = "Read sandbox balances";
  }
});
(async () => {
  try {
    await refresh();
    const result = new URLSearchParams(location.search).get("connection");
    if (result) {
      history.replaceState(null, "", "/");
      el("connection-dialog").showModal();
      el("connection-message").textContent =
        result === "ready"
          ? "Xero verified the Demo Company. Sync the current draft to begin."
          : result === "cancelled"
            ? "Xero connection was cancelled."
            : model.xero.warning;
    }
  } catch (error) {
    setNotice("Unable to load the rehearsal. " + error.message, false);
  }
})();
