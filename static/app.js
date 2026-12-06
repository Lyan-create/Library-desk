(function () {
  var d = document;

  // Persistent light/dark appearance preference. The control changes colors only;
  // page layout and component structure remain unchanged.
  var themeButton = d.getElementById('theme-toggle');
  var savedTheme = 'light';
  try { savedTheme = window.localStorage.getItem('librarydesk-theme') || 'light'; } catch (e) {}
  if (savedTheme !== 'dark') savedTheme = 'light';
  d.documentElement.setAttribute('data-theme', savedTheme);
  function applyTheme(theme) {
    var next = theme === 'dark' ? 'dark' : 'light';
    d.documentElement.setAttribute('data-theme', next);
    if (themeButton) {
      themeButton.setAttribute('aria-label', next === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
      themeButton.setAttribute('title', next === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
    }
    try { window.localStorage.setItem('librarydesk-theme', next); } catch (e) {}
  }
  applyTheme(savedTheme);
  if (themeButton) themeButton.addEventListener('click', function () {
    applyTheme(d.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  });

  // Block whitespace in fields explicitly marked as credentials or identifiers.
  d.querySelectorAll('[data-no-spaces]').forEach(function (field) {
    field.addEventListener('keydown', function (event) {
      if (event.key === ' ' || event.code === 'Space') event.preventDefault();
    });
    field.addEventListener('beforeinput', function (event) {
      if (typeof event.data === 'string' && /\\s/.test(event.data)) {
        event.preventDefault();
      }
    });
    field.addEventListener('paste', function (event) {
      var clipboard = event.clipboardData || window.clipboardData;
      var pasted = clipboard ? clipboard.getData('text') : '';
      if (/\\s/.test(pasted)) {
        event.preventDefault();
      }
    });
    field.addEventListener('input', function () {
      if (/\\s/.test(field.value)) {
        var start = typeof field.selectionStart === 'number' ? field.selectionStart : field.value.length;
        var end = typeof field.selectionEnd === 'number' ? field.selectionEnd : field.value.length;
        var before = field.value.slice(0, start).replace(/\\s/g, '').length;
        field.value = field.value.replace(/\\s/g, '');
        if (typeof field.setSelectionRange === 'function' && /^(text|search|url|tel|password)$/i.test(field.type)) {
          field.setSelectionRange(before, before);
        }
      }
    });
  });

  // Accessible show/hide password buttons.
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

  // Mobile sidebar.
  function nav(open) {
    d.body.classList.toggle('nav-open', open);
  }
  var nt = d.getElementById('nav-toggle');
  var sc = d.getElementById('scrim');
  if (nt) {
    nt.addEventListener('click', function () {
      var open = !d.body.classList.contains('nav-open');
      nav(open);
      nt.setAttribute('aria-expanded', open ? 'true' : 'false');
      nt.setAttribute('aria-label', open ? 'Close navigation menu' : 'Open navigation menu');
    });
  }
  if (sc) {
    sc.addEventListener('click', function () {
      nav(false);
      if (nt) {
        nt.setAttribute('aria-expanded', 'false');
        nt.setAttribute('aria-label', 'Open navigation menu');
      }
    });
  }
  d.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') nav(false);
  });

  // Auto-dismiss temporary Flask flash messages; persistent dashboard alerts remain.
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
      window.setTimeout(function () {
        if (notice.parentNode) notice.parentNode.removeChild(notice);
      }, 260);
    }
    close.addEventListener('click', dismiss);
    timer = window.setTimeout(dismiss, /danger|error/i.test(notice.className) ? 10000 : 6000);
    notice.addEventListener('mouseenter', function () { window.clearTimeout(timer); });
    notice.addEventListener('mouseleave', function () { timer = window.setTimeout(dismiss, 2500); });
    notice.addEventListener('focusin', function () { window.clearTimeout(timer); });
    notice.addEventListener('focusout', function () { timer = window.setTimeout(dismiss, 2500); });
  });

  // Add accessible labels when tables collapse into stacked rows on small screens.
  d.querySelectorAll('.table-wrap table').forEach(function (table) {
    var headings = [].map.call(table.querySelectorAll('thead th'), function (cell) {
      return cell.textContent.trim();
    });
    table.querySelectorAll('tbody tr').forEach(function (row) {
      [].forEach.call(row.children, function (cell, index) {
        if (headings[index]) cell.setAttribute('data-label', headings[index]);
      });
    });
  });
})();
