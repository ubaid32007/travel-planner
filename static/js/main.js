// Small progressive enhancements shared across pages.
document.addEventListener("click", function (e) {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  const target = document.querySelector(btn.dataset.copy);
  if (!target) return;
  const text = target.textContent.trim();
  const done = () => {
    const old = btn.textContent;
    btn.textContent = "Copied!";
    setTimeout(() => (btn.textContent = old), 1500);
  };
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text).then(done);
  }
});
