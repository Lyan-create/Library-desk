(function () {
  var d = document, root = d.documentElement, mq = matchMedia('(prefers-color-scheme: dark)');
  function isDark() { var t = root.dataset.theme; return t ? t === 'dark' : mq.matches; }
  try {
    var savedTheme = localStorage.getItem('theme');
    var savedAccent = localStorage.getItem('accent');
    if (savedTheme) root.dataset.theme = savedTheme;
    if (savedAccent) root.dataset.accent = savedAccent;
  } catch (e) {}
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

  var palette = d.getElementById('accent-picker');
  if (palette) {
    try { palette.value = localStorage.getItem('accent') || 'blue'; } catch (e) {}
    palette.addEventListener('change', function () {
      root.dataset.accent = palette.value;
      try { localStorage.setItem('accent', palette.value); } catch (e) {}
    });
  }

  // Accessible show/hide password buttons; works with touchscreens too.
  d.querySelectorAll('[data-toggle-password]').forEach(function (button) {
    button.addEventListener('click', function () {
      var input = d.getElementById(button.getAttribute('data-toggle-password'));
      if (!input) return;
      var reveal = input.type === 'password';
      input.type = reveal ? 'text' : 'password';
      button.textContent = reveal ? 'Hide' : 'Show';
      button.setAttribute('aria-label', reveal ? 'Hide password' : 'Show password');
      button.setAttribute('aria-pressed', reveal ? 'true' : 'false');
      input.focus();
    });
  });

  // mobile sidebar
  function nav(open) { d.body.classList.toggle('nav-open', open); }
  var nt = d.getElementById('nav-toggle'), sc = d.getElementById('scrim');
  if (nt) nt.addEventListener('click', function () { var open = !d.body.classList.contains('nav-open'); nav(open); nt.setAttribute('aria-expanded', open ? 'true' : 'false'); nt.setAttribute('aria-label', open ? 'Close navigation menu' : 'Open navigation menu'); });
  if (sc) sc.addEventListener('click', function () { nav(false); if (nt) { nt.setAttribute('aria-expanded', 'false'); nt.setAttribute('aria-label', 'Open navigation menu'); } });
  d.addEventListener('keydown', function (e) { if (e.key === 'Escape') nav(false); });

  // Auto-dismiss temporary Flask flash messages for every account role.
  // Persistent dashboard alerts and the Notifications inbox are intentionally untouched.
  d.querySelectorAll('.flash').forEach(function (notice) {
    notice.setAttribute('role', 'status');
    notice.style.transition = 'opacity .25s ease, transform .25s ease';
    notice.style.position = 'relative';
    var close = d.createElement('button');
    close.type = 'button';
    close.className = 'flash-dismiss';
    close.textContent = '×';
    close.setAttribute('aria-label', 'Dismiss notification');
    close.style.cssText = 'float:right;border:0;background:transparent;color:inherit;font:inherit;font-size:1.25rem;line-height:1;cursor:pointer;margin-left:1rem;padding:0 .2rem';
    notice.appendChild(close);
    var timer;
    function dismiss() {
      if (!notice.isConnected) return;
      notice.style.opacity = '0';
      notice.style.transform = 'translateY(-4px)';
      window.setTimeout(function () { if (notice.parentNode) notice.parentNode.removeChild(notice); }, 260);
    }
    close.addEventListener('click', dismiss);
    timer = window.setTimeout(dismiss, /danger|error/i.test(notice.className) ? 10000 : 6000);
    notice.addEventListener('mouseenter', function () { window.clearTimeout(timer); });
    notice.addEventListener('mouseleave', function () { timer = window.setTimeout(dismiss, 2500); });
    notice.addEventListener('focusin', function () { window.clearTimeout(timer); });
    notice.addEventListener('focusout', function () { timer = window.setTimeout(dismiss, 2500); });
  });

  // label table cells so rows can stack as cards on phones
  d.querySelectorAll('.table-wrap table').forEach(function (t) {
    var h = [].map.call(t.querySelectorAll('thead th'), function (x) { return x.textContent.trim(); });
    t.querySelectorAll('tbody tr').forEach(function (r) {
      [].forEach.call(r.children, function (c, i) { if (h[i]) c.setAttribute('data-label', h[i]); });
    });
  });
})();
