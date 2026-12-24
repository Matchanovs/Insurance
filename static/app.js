document.addEventListener("click", (e) => {
  const menu = e.target.closest("[data-menu]");
  if (menu) document.querySelector(".side").classList.toggle("open");
  if (e.target.closest("[data-print]")) print();
  const copy = e.target.closest("[data-copy]");
  if (copy) navigator.clipboard.writeText(copy.dataset.copy).then(() => { copy.textContent = "Nusxalandi"; });
});
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) { e.preventDefault(); return; }
  if (form.method === "post") setTimeout(() => form.querySelectorAll("button[type=submit],button:not([type])").forEach((b) => { b.disabled = true; }), 0);
});
window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
document.querySelectorAll(".drop").forEach((zone) => {
  const input = zone.querySelector("input[type=file]"), label = zone.querySelector("[data-files]");
  const show = () => { if (label) label.textContent = [...input.files].map((f) => f.name).join(", "); };
  input.addEventListener("change", show);
  ["dragenter", "dragover"].forEach((n) => zone.addEventListener(n, (e) => { e.preventDefault(); zone.classList.add("over"); }));
  ["dragleave", "drop"].forEach((n) => zone.addEventListener(n, (e) => { e.preventDefault(); zone.classList.remove("over"); }));
  zone.addEventListener("drop", (e) => { input.files = e.dataTransfer.files; show(); });
});
const waiting = document.querySelector("[data-refresh]");
if (waiting) setTimeout(() => { if (!document.activeElement || document.activeElement === document.body) location.reload(); }, 1000 * Number(waiting.dataset.refresh));
document.addEventListener("input", (e) => {  // 01032026 -> 01.03.2026 while typing
  const i = e.target;
  if (!i.matches("[data-date]") || e.inputType !== "insertText" || i.selectionStart !== i.value.length) return;
  i.value = i.value.replace(/\.\.$/, ".");  // the person typed the dot too
  if (/^\d{2}$|^\d{2}\.\d{2}$/.test(i.value)) i.value += ".";
});
