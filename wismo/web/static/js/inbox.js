(() => {
  const { $, esc, api } = UI;
  const panel = $("#ops-inbox");
  const rows = $("#notice-list");
  const feedback = $("#inbox-feedback");
  let actions = [];

  function render() {
    const filter = $("#notice-filter").value;
    const visible = actions.filter(a => filter === "all" || a.status === filter);
    $("#inbox-count").textContent = actions.filter(a => a.status === "pending").length + " pending";
    rows.innerHTML = visible.map(a => {
      const control = (op, label) => `<button class="btn" data-notice="${esc(a.id)}" data-op="${op}">${label}</button>`;
      const approve = a.status === "pending" ? control("approve", "Approve for demo outbox") : "";
      const dismiss = ["held", "pending"].includes(a.status) ? control("dismiss", "Dismiss") : "";
      return `<details class="notice"><summary><strong>${esc(a.shipment_id)} · ${esc(a.type_label)}</strong>
        <span>${esc(a.recipient.name)} · ${esc(a.status)}</span></summary>
        <p>${esc(a.why)}</p><p><b>${esc(a.recipient.channel)}</b> · ${esc(a.recipient.address)}</p>
        <blockquote>${esc(a.message)}</blockquote><small>${esc([a.rule_id,...a.evidence].filter(Boolean).join(" · "))}</small>
        ${a.held_reason ? "<p>"+esc(a.held_reason)+"</p>" : ""}<div>${approve} ${dismiss}</div></details>`;
    }).join("") || "<p>No notices with this status.</p>";
  }

  async function refresh() {
    actions = (await api("/api/ops/inbox")).actions;
    render();
  }

  panel.addEventListener("toggle", () => {
    if (panel.open) refresh().catch(e => { feedback.textContent = e.message; });
  });
  $("#notice-filter").addEventListener("change", render);
  panel.addEventListener("click", async e => {
    const b = e.target.closest("button");
    if (!b || b.disabled) return;
    b.disabled = true;
    try {
      if (b.dataset.op) {
        const r = await api("/api/ops/notices/" + encodeURIComponent(b.dataset.notice) + "/" + b.dataset.op, {});
        feedback.textContent = "Notice " + r.status + ".";
      } else if (b.id === "scan-fleet") {
        const r = await api("/api/ops/scan", {use_llm: $("#ops-writer").checked});
        feedback.textContent = `Scanned ${r.scanned} shipments. ${r.created} new notices, ${r.existing} already recorded.`;
      } else if (b.dataset.step) {
        await api("/api/ops/demo/duty/" + b.dataset.step, {});
        feedback.textContent = "Broker update recorded for XS2007. The inbox has been reassessed.";
        document.dispatchEvent(new Event("shipment-updated"));
      }
      await refresh();
    } catch (err) {
      feedback.textContent = err.message;
    } finally {
      b.disabled = false;
    }
  });
  refresh().catch(e => { feedback.textContent = e.message; });
})();
