/* Progressive enhancement only: no network hooks, timers for jobs, or navigation delays. */
(() => {
  'use strict';
  if (window.zachMotionInstalled) return;
  window.zachMotionInstalled = true;
  const root = document.documentElement;
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  let preference = 'auto';
  try { preference = localStorage.getItem('zp-motion') || 'auto'; } catch (_) {}
  const button = document.createElement('button');
  button.type = 'button'; button.className = 'zp-motion-toggle';
  button.title = 'Activer ou réduire les animations visuelles';
  const enabled = () => preference !== 'off' && !reduced.matches;
  function apply() {
    root.classList.toggle('zp-motion-on', enabled());
    button.textContent = enabled() ? 'Animations : oui' : 'Animations : réduites';
    button.setAttribute('aria-pressed', String(enabled()));
    if (!enabled()) document.getElementById('zp-welcome')?.remove();
  }
  button.addEventListener('click', () => {
    preference = enabled() ? 'off' : 'auto';
    try { localStorage.setItem('zp-motion', preference); } catch (_) {}
    apply();
  });
  reduced.addEventListener('change', apply);
  document.querySelector('.navbar')?.append(button);
  const preview = document.createElement('button');
  preview.type = 'button'; preview.className = 'zp-motion-toggle';
  preview.textContent = 'Aperçu des animations';
  document.querySelector('.navbar')?.append(preview);
  let welcomeTimer;
  function showWelcome(demo = false) {
    clearTimeout(welcomeTimer);
    document.getElementById('zp-welcome')?.remove();
    const welcome = document.createElement('div'); welcome.id = 'zp-welcome';
    welcome.setAttribute('role','status');
    welcome.innerHTML = '<img src="/static/zach-prod-logo.svg" alt=""><span>Zach Prod<small></small></span><span class="zp-demo-ring" aria-hidden="true"></span>';
    welcome.querySelector('small').textContent = !enabled()
      ? 'Mouvements réduits : animations désactivées.'
      : demo ? 'Aperçu visuel — aucune tâche lancée' : 'Bienvenue dans votre studio';
    document.body.append(welcome);
    welcomeTimer = window.setTimeout(() => welcome.remove(), demo ? 4500 : 2600);
  }
  preview.addEventListener('click', () => {
    document.getElementById('zp-motion-preview')?.remove();
    const panel = document.createElement('dialog');
    panel.id = 'zp-motion-preview';
    panel.setAttribute('aria-labelledby', 'zp-preview-title');
    panel.innerHTML = '<h2 id="zp-preview-title">Aperçu des animations</h2><p class="zp-preview-note"></p>' +
      '<div class="zp-preview-grid"><section><span class="zp-demo-ring" aria-hidden="true"></span><h3>Chargement</h3></section>' +
      '<section><span class="zp-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span><h3>Onde douce</h3></section>' +
      '<section><img class="zp-preview-logo" src="/static/zach-prod-logo.svg" alt=""><h3>Accueil du studio</h3></section></div>' +
      '<p>Exemples visuels uniquement : aucune génération ni aucun upload ne sont lancés.</p><button class="zp-motion-toggle" type="button">Fermer l’aperçu</button>';
    panel.querySelector('.zp-preview-note').textContent = enabled() ? 'L’aperçu reste ouvert jusqu’à sa fermeture.' :
      reduced.matches ? 'Les mouvements sont réduits par le réglage d’accessibilité du système : les exemples restent fixes.' : 'Animations désactivées. Ferme cette fenêtre et active « Animations » dans la barre du haut.';
    const close = () => { panel.close(); panel.remove(); preview.focus(); };
    panel.querySelector('button').addEventListener('click', close);
    panel.addEventListener('cancel', e => { e.preventDefault(); close(); });
    document.body.append(panel); panel.showModal();
  });
  apply();
  function visibility() { root.classList.toggle('zp-motion-paused', document.hidden); }
  document.addEventListener('visibilitychange', visibility); visibility();
  let welcomed = false;
  try { welcomed = sessionStorage.getItem('zp-welcomed') === 'yes'; sessionStorage.setItem('zp-welcomed','yes'); } catch (_) { welcomed = true; }
  if (!welcomed && enabled()) {
    showWelcome();
  }
  // Watch actual loading indicators. Offscreen and hidden loaders never animate.
  const tracked = new Set();
  const intersect = new IntersectionObserver(entries => {
    for (const e of entries) {
      const active = e.isIntersecting && e.target.getClientRects().length > 0;
      if (e.target.classList.contains('zp-loading-visible') !== active) e.target.classList.toggle('zp-loading-visible', active);
    }
  });
  let queued = false;
  function scan() {
    queued = false;
    const candidates = new Set(document.querySelectorAll('.loading,[aria-busy="true"],button:disabled'));
    for (const el of candidates) {
      if (el.id === 'zp-welcome' || el === button) continue;
      if (el.tagName === 'BUTTON' && !/(charg|génér|gener|analys|upload|envoi|export|connexion|patient)/i.test(el.textContent)) continue;
      if (!tracked.has(el)) { tracked.add(el); intersect.observe(el); }
    }
    for (const el of tracked) {
      if (!el.isConnected || !candidates.has(el) || (el.tagName === 'BUTTON' && !el.disabled)) {
        intersect.unobserve(el); tracked.delete(el); el.classList.remove('zp-loading-visible');
      }
    }
  }
  const observer = new MutationObserver(() => {
    if (!queued) { queued = true; requestAnimationFrame(scan); }
  });
  observer.observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:['disabled','aria-busy']});
  scan();
  window.addEventListener('pagehide', () => { observer.disconnect(); intersect.disconnect(); });
  window.addEventListener('pageshow', e => { if (e.persisted) { tracked.clear(); observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['disabled','aria-busy']}); scan(); } });
})();
