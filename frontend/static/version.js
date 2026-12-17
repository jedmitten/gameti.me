fetch('/static/version.txt')
  .then(r => (r.ok ? r.text() : ''))  // no version.txt (bare dev server): leave the badge alone
  .then(v => {
    const sha = v.trim();
    if (!sha) return;
    document.querySelectorAll('.version-badge').forEach(el => {
      el.textContent = sha;
      el.title = 'Build: ' + sha;
    });
  })
  .catch(() => {});
