(function () {
  var d = document, root = d.documentElement, mq = matchMedia('(prefers-color-scheme: dark)');
  function isDark() { var t = root.dataset.theme; return t ? t === 'dark' : mq.matches; }
  function paint() {
    var b = d.getElementById('theme-toggle'); if (!b) return;
    b.dataset.mode = isDark() ? 'dark' : 'light';
    b.setAttribute('aria-label', isDark() ? 'Switch to light mode' : 'Switch to dark mode');
  }
  var tb = d.getElementById('theme-toggle');
  if (tb) tb.addEventListener('click', function () {
    var next = isDark() ? 'light' : 'dark'; root.dataset.theme = next;
    try { localStorage.setItem('theme', next); } catch (e) {}
    paint();
  });
  if (mq.addEventListener) mq.addEventListener('change', paint);
  paint();

  // mobile sidebar
  function nav(open) { d.body.classList.toggle('nav-open', open); }
  var nt = d.getElementById('nav-toggle'), sc = d.getElementById('scrim');
  if (nt) nt.addEventListener('click', function () { nav(!d.body.classList.contains('nav-open')); });
  if (sc) sc.addEventListener('click', function () { nav(false); });
  d.addEventListener('keydown', function (e) { if (e.key === 'Escape') nav(false); });

  // label table cells so rows can stack as cards on phones
  d.querySelectorAll('.table-wrap table').forEach(function (t) {
    var h = [].map.call(t.querySelectorAll('thead th'), function (x) { return x.textContent.trim(); });
    t.querySelectorAll('tbody tr').forEach(function (r) {
      [].forEach.call(r.children, function (c, i) { if (h[i]) c.setAttribute('data-label', h[i]); });
    });
  });
})();
