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

  // Full-screen dashboard control. Browsers may restrict this on some mobile browsers.
  var fsButton = d.getElementById('fullscreen-toggle');
  function paintFullscreen() {
    if (!fsButton) return;
    var active = !!d.fullscreenElement;
    fsButton.innerHTML = active ? '⛶ <span>Exit full screen</span>' : '⛶ <span>Full screen</span>';
    fsButton.setAttribute('aria-label', active ? 'Exit full screen' : 'Enter full screen');
    fsButton.title = active ? 'Exit full screen' : 'Enter full screen';
  }
  if (fsButton) {
    fsButton.addEventListener('click', async function () {
      try {
        if (!d.fullscreenElement) {
          var target = d.documentElement;
          if (target.requestFullscreen) await target.requestFullscreen();
          else if (target.webkitRequestFullscreen) target.webkitRequestFullscreen();
          else window.alert('Full screen is not supported in this browser. Try opening Library Desk in your browser directly.');
        } else if (d.exitFullscreen) {
          await d.exitFullscreen();
        }
      } catch (err) {
        window.alert('Your browser did not allow full screen. On mobile, try opening the website directly in Chrome or Safari.');
      }
      paintFullscreen();
    });
    d.addEventListener('fullscreenchange', paintFullscreen);
    paintFullscreen();
  }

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
