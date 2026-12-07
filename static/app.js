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
      if (typeof event.data === 'string' && /\s/.test(event.data)) {
        event.preventDefault();
      }
    });
    field.addEventListener('paste', function (event) {
      var clipboard = event.clipboardData || window.clipboardData;
      var pasted = clipboard ? clipboard.getData('text') : '';
      if (/\s/.test(pasted)) {
        event.preventDefault();
      }
    });
    field.addEventListener('input', function () {
      if (/\s/.test(field.value)) {
        var start = typeof field.selectionStart === 'number' ? field.selectionStart : field.value.length;
        var end = typeof field.selectionEnd === 'number' ? field.selectionEnd : field.value.length;
        var before = field.value.slice(0, start).replace(/\s/g, '').length;
        field.value = field.value.replace(/\s/g, '');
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


  // Catalogue lists initially show five items. Users can progressively reveal more.
  d.querySelectorAll('[data-show-more]').forEach(function (button) {
    var list = d.getElementById(button.getAttribute('data-show-more'));
    if (!list) return;
    var items = Array.from(list.querySelectorAll('[data-list-item]'));
    var limit = parseInt(list.getAttribute('data-limit-list') || '5', 10);
    var shown = Math.min(limit, items.length);
    function updateList() {
      items.forEach(function (item, index) { item.hidden = index >= shown; });
      button.hidden = shown >= items.length;
      if (shown < items.length) button.textContent = 'Show more (' + (items.length - shown) + ' remaining)';
    }
    button.addEventListener('click', function () { shown = Math.min(shown + limit, items.length); updateList(); });
    updateList();
  });

  // Mobile sidebar.
  function nav(open) {
    d.body.classList.toggle('nav-open', open);
    if (nt) nt.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
      var firstLink = d.querySelector('#side .nav a');
      if (firstLink) firstLink.focus();
    } else if (nt && d.activeElement && d.activeElement.closest && d.activeElement.closest('#side')) {
      nt.focus();
    }
  }
  var nt = d.getElementById('nav-toggle');
  var sc = d.getElementById('scrim');
  if (nt) {
    nt.addEventListener('click', function () {
      var open = !d.body.classList.contains('nav-open');
      nav(open);
      nt.setAttribute('aria-label', open ? 'Close navigation menu' : 'Open navigation menu');
    });
  }
  if (sc) {
    sc.addEventListener('click', function () {
      nav(false);
      if (nt) {
        nt.setAttribute('aria-expanded', 'false');
        nt.setAttribute('aria-label', 'Open navigation menu');
        nt.focus();
      }
    });
  }
  var logoutDialog = d.getElementById('logout-dialog');
  var logoutForm = d.getElementById('logout-form');
  d.querySelectorAll('[data-open-logout]').forEach(function (button) {
    button.addEventListener('click', function () {
      if (logoutDialog && typeof logoutDialog.showModal === 'function') logoutDialog.showModal();
      else if (window.confirm('Log out of Library Desk?') && logoutForm) logoutForm.requestSubmit();
    });
  });
  if (logoutDialog) {
    var cancelLogout = logoutDialog.querySelector('[data-logout-cancel]');
    var confirmLogout = logoutDialog.querySelector('[data-logout-confirm]');
    if (cancelLogout) cancelLogout.addEventListener('click', function () { logoutDialog.close(); });
    if (confirmLogout) confirmLogout.addEventListener('click', function () {
      if (logoutForm) logoutForm.requestSubmit();
    });
    logoutDialog.addEventListener('click', function (event) {
      if (event.target === logoutDialog) logoutDialog.close();
    });
  }
  d.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && d.body.classList.contains('nav-open')) nav(false);
  });

  // Auto-dismiss temporary Flask flash messages; persistent dashboard alerts remain.
  d.querySelectorAll('.flash').forEach(function (notice) {
    var isError = /danger|error|warning/i.test(notice.className);
    notice.setAttribute('role', isError ? 'alert' : 'status');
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
    if (!isError) timer = window.setTimeout(dismiss, 6000);
    notice.addEventListener('mouseenter', function () { window.clearTimeout(timer); });
    notice.addEventListener('mouseleave', function () { if (!isError) timer = window.setTimeout(dismiss, 2500); });
    notice.addEventListener('focusin', function () { window.clearTimeout(timer); });
    notice.addEventListener('focusout', function () { if (!isError) timer = window.setTimeout(dismiss, 2500); });
  });

  // Prevent accidental duplicate POSTs while the server is processing a request.
  d.querySelectorAll('form[method="post" i]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (event.defaultPrevented || form.dataset.submitting === 'true') return;
      var submitter = event.submitter || form.querySelector('button[type="submit"], input[type="submit"]');
      if (!submitter || submitter.disabled) return;
      form.dataset.submitting = 'true';
      form.setAttribute('aria-busy', 'true');
      submitter.disabled = true;
      if (submitter.tagName === 'BUTTON') submitter.textContent = 'Working…';
      else submitter.value = 'Working…';
    });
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
