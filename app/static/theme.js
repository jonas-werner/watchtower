// Apply before the stylesheet loads to avoid flashing the wrong theme.
(() => {
  const system = matchMedia('(prefers-color-scheme: dark)');
  const saved = () => { try { return localStorage.getItem('watchtower-theme'); } catch { return null; } };
  const apply = theme => {
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]').content = theme === 'dark' ? '#14171c' : '#f5f6f2';
    window.dispatchEvent(new Event('watchtower-theme-change'));
  };
  window.watchtowerTheme = {apply};
  const preferred = () => ['light', 'dark'].includes(saved()) ? saved() : (system.matches ? 'dark' : 'light');
  apply(preferred());
  system.addEventListener('change', () => { if (!['light', 'dark'].includes(saved())) apply(preferred()); });
  window.addEventListener('storage', event => { if (event.key === 'watchtower-theme') apply(preferred()); });
})();
