/* ==========================================================================
   CARDS402 · Motor compartido Material 3 Expressive Motion
   ========================================================================== */
(() => {
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const toastEl = document.getElementById('toast');
  let toastTimer;

  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2400);
  }

  function attachRipple(el) {
    if (!el || el.dataset.mdRippleBound === '1') return;
    el.dataset.mdRippleBound = '1';
    el.classList.add('md-ripple');
    el.addEventListener('pointerdown', (e) => {
      if (reducedMotion) return;
      const rect = el.getBoundingClientRect();
      const size = Math.max(rect.width, rect.height);
      const ink = document.createElement('span');
      ink.className = 'md-ripple-ink';
      ink.style.width = `${size}px`;
      ink.style.height = `${size}px`;
      ink.style.left = `${e.clientX - rect.left - size / 2}px`;
      ink.style.top = `${e.clientY - rect.top - size / 2}px`;
      el.appendChild(ink);
      setTimeout(() => ink.remove(), 600);
    });
  }

  function bindRipples(root = document) {
    root.querySelectorAll('.btn, .code-btns button, .mcp-tab, .comm-filter, .lock-row, .docs-nav-item, .arch-pill, .client-tab, .docs-pager-btn, .docs-copy-btn').forEach(attachRipple);
  }

  // Barra de lectura superior Material 3
  const progBar = document.getElementById('md-progress');
  function updateReadingProgress() {
    if (!progBar) return;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    progBar.style.width = max > 0 ? `${Math.min(100, (window.scrollY / max) * 100)}%` : '0%';
  }
  window.addEventListener('scroll', updateReadingProgress, { passive: true });
  window.addEventListener('resize', updateReadingProgress, { passive: true });

  bindRipples(document);
  updateReadingProgress();

  window.CARDS402_UI = {
    reducedMotion,
    showToast,
    bindRipples,
    attachRipple,
    updateReadingProgress,
  };
})();
