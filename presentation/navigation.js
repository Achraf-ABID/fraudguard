// Navigation de la présentation : flèches, clics (data-go, data-back, data-var), notes (N), plein écran (F).
const scene = document.getElementById('scene');
const slides = [...scene.querySelectorAll('.slide')];
const principales = slides.filter(s => s.dataset.kind !== 'detail');
const pos = document.getElementById('pos');
const notes = document.getElementById('notes');
const barre = document.getElementById('barre');
let courant = null;

const ajuster = () => {
  const k = Math.min(innerWidth / 1920, innerHeight / 1080);
  scene.style.transform = `translate(-50%, -50%) scale(${k})`;
};

const afficher = id => {
  const s = document.getElementById(id);
  const cible = s && s.classList.contains('slide') ? s : principales[0];
  if (cible === courant) return;
  for (const x of slides) { x.classList.toggle('on', x === cible); x.inert = x !== cible; }
  courant = cible;
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
  const detail = cible.dataset.kind === 'detail';
  pos.textContent = detail ? 'Détail · Entrée ou Échap pour revenir' : `${principales.indexOf(cible) + 1} / ${principales.length}`;
  const a = cible.querySelector('aside');
  notes.textContent = a ? a.textContent : '';
};

const aller = id => { if (location.hash.slice(1) !== id) location.hash = id; else afficher(id); };
const pas = d => {
  const i = principales.indexOf(courant);
  const j = Math.max(0, Math.min(principales.length - 1, i + d));
  aller(principales[j].id);
};
const retour = () => aller(courant.dataset.parent || principales[0].id);

const plein = () => {
  try {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen().catch(() => {});
  } catch (e) {}
};
const basculerNotes = () => { notes.hidden = !notes.hidden; };

const choisir = (cle) => {
  const sl = courant;
  if (!sl) return;
  for (const v of sl.querySelectorAll('.var')) v.classList.toggle('choisie', v.dataset.var === cle);
  for (const i of sl.querySelectorAll('[data-g]')) i.hidden = i.dataset.g !== cle;
  for (const l of sl.querySelectorAll('[data-l]')) l.hidden = l.dataset.l !== cle;
};
const deplacer = d => {
  const vs = [...courant.querySelectorAll('.var')];
  const i = vs.findIndex(v => v.classList.contains('choisie'));
  const j = Math.max(0, Math.min(vs.length - 1, i + d));
  choisir(vs[j].dataset.var);
};

document.addEventListener('click', e => {
  const v = e.target.closest('[data-var]');
  if (v) { choisir(v.dataset.var); return; }
  const g = e.target.closest('[data-go]');
  if (g) { e.stopPropagation(); aller(g.dataset.go); return; }
  if (e.target.closest('[data-back]')) retour();
});

document.addEventListener('keydown', e => {
  const k = e.key;
  const t = e.target;
  if (t.closest && t.closest('#barre')) return;
  if ((k === 'Enter' || k === ' ') && t.dataset && t.dataset.var) { e.preventDefault(); choisir(t.dataset.var); return; }
  if ((k === 'ArrowUp' || k === 'ArrowDown') && courant && courant.querySelector('.var')) { e.preventDefault(); deplacer(k === 'ArrowUp' ? -1 : 1); return; }
  if ((k === 'Enter' || k === ' ') && t.dataset && (t.dataset.go || 'back' in t.dataset)) {
    e.preventDefault();
    if (t.dataset.go) aller(t.dataset.go); else retour();
    return;
  }
  if (k === 'f' || k === 'F') { plein(); return; }
  if (k === 'n' || k === 'N') { basculerNotes(); return; }
  const detail = courant && courant.dataset.kind === 'detail';
  if (detail) {
    if (['Enter', 'Escape', 'Backspace', 'ArrowLeft', 'ArrowRight', ' ', 'PageUp', 'PageDown'].includes(k)) { e.preventDefault(); retour(); }
    return;
  }
  if (['ArrowRight', ' ', 'PageDown', 'Enter'].includes(k)) { e.preventDefault(); pas(1); }
  else if (['ArrowLeft', 'PageUp', 'Backspace'].includes(k)) { e.preventDefault(); pas(-1); }
  else if (k === 'Home') aller(principales[0].id);
  else if (k === 'End') aller(principales[principales.length - 1].id);
});

document.getElementById('prec').addEventListener('click', () => courant.dataset.kind === 'detail' ? retour() : pas(-1));
document.getElementById('suiv').addEventListener('click', () => courant.dataset.kind === 'detail' ? retour() : pas(1));
document.getElementById('bnotes').addEventListener('click', basculerNotes);
document.getElementById('bplein').addEventListener('click', plein);

let minuteur = null;
const reveiller = () => {
  barre.classList.remove('cache');
  clearTimeout(minuteur);
  minuteur = setTimeout(() => barre.classList.add('cache'), 2500);
};
addEventListener('mousemove', reveiller);
addEventListener('keydown', reveiller);

addEventListener('resize', ajuster);
addEventListener('hashchange', () => afficher(location.hash.slice(1)));
ajuster();
afficher(location.hash.slice(1));
reveiller();
