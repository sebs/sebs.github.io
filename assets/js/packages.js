// /packages/ — behaviour for the package catalogue.
//
// The page itself is rendered at build time from _data/package_stats.yml (see
// scripts/fetch_package_stats.py); nothing here fetches anything. Same house style
// as shell.js: vanilla, driving the classes Carbon's CSS already ships, every
// feature guarded by its own root element so the static render always stands
// on its own. The parts that make no sense without JavaScript (the toolbar,
// the copy buttons) ship `hidden` in the markup and are revealed here.
(function () {
  'use strict';

  var NUMBER = new Intl.NumberFormat('en-US');

  function all(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function num(value) {
    return NUMBER.format(Math.round(value));
  }

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // "2026-06-04" -> "Jun 4, 2026". Read as UTC so the date never slips a day,
  // and spelled out by hand to match the dates Liquid renders ("%b %-d, %Y") —
  // toLocaleDateString says "Sept" in some locales and "September" in others.
  function day(iso) {
    var parsed = new Date(iso + 'T00:00:00Z');
    if (isNaN(parsed.getTime())) return iso;
    return MONTHS[parsed.getUTCMonth()] + ' ' + parsed.getUTCDate() + ', ' + parsed.getUTCFullYear();
  }

  // "2026-06-01" -> "Jun 2026", matching Liquid's "%b %Y".
  function month(iso) {
    var parsed = new Date(iso + 'T00:00:00Z');
    if (isNaN(parsed.getTime())) return iso;
    return MONTHS[parsed.getUTCMonth()] + ' ' + parsed.getUTCFullYear();
  }

  function announce(message) {
    var region = document.querySelector('[data-announce]');
    if (region) region.textContent = message;
  }

  // --- Copy buttons ---------------------------------------------------------
  // Every [data-copy] button copies its own attribute.
  function copyToClipboard(text) {
    // The async API is the good path, but it rejects wherever the permission
    // is withheld (some Safari and Firefox contexts, an unfocused document),
    // so a rejection falls through to the old selection trick rather than
    // straight to an error.
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () { return selectionCopy(text); });
    }
    return selectionCopy(text);
  }

  function selectionCopy(text) {
    return new Promise(function (resolve, reject) {
      var area = el('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      var copied = false;
      try { copied = document.execCommand('copy'); } catch (e) { copied = false; }
      document.body.removeChild(area);
      if (copied) resolve(); else reject(new Error('copy unavailable'));
    });
  }

  function initCopyButtons() {
    document.addEventListener('click', function (event) {
      var button = event.target.closest('[data-copy]');
      if (!button) return;
      var label = button.querySelector('[data-copy-label]');
      copyToClipboard(button.getAttribute('data-copy')).then(function () {
        button.classList.add('is-copied');
        if (label) label.textContent = 'Copied';
        announce('Copied to clipboard');
        clearTimeout(button.copyTimer);
        button.copyTimer = setTimeout(function () {
          button.classList.remove('is-copied');
          if (label) label.textContent = 'Copy';
        }, 2000);
      }, function () {
        announce('Could not copy — select the command and copy it by hand.');
      });
    });
  }

  // Snippets carry the text to copy; the button itself is cloned in from one
  // template, so the icons are not repeated ~150 times in the HTML.
  function initSnippets() {
    var template = document.querySelector('[data-copy-button]');
    if (!template || !template.content) return;
    all('[data-copy-text]').forEach(function (snippet) {
      var text = snippet.getAttribute('data-copy-text');
      var button = template.content.firstElementChild.cloneNode(true);
      button.setAttribute('data-copy', text);
      button.setAttribute('aria-label', 'Copy command: ' + text);
      snippet.appendChild(button);
    });
  }

  // --- Catalogue: expand, sort, filter, search -------------------------------
  function initCatalogue() {
    var table = document.querySelector('[data-pkg-table]');
    if (!table) return;

    var body = table.querySelector('tbody');
    var entries = all('tr[data-pkg]', table).map(function (row, index) {
      return {
        row: row,
        detail: row.nextElementSibling,
        order: index,
        text: row.getAttribute('data-search') || '',
        registry: row.getAttribute('data-registry') || '',
        keys: {
          name: (row.getAttribute('data-command') || row.getAttribute('data-short') || '').toLowerCase(),
          downloads: Number(row.getAttribute('data-downloads')) || 0
        }
      };
    });
    if (!entries.length) return;

    all('.cds--table-expand__button', table).forEach(function (button) { button.hidden = false; });

    // Expanding rows. Carbon's contract: the parent row carries
    // .cds--expandable-row while open and the expand cell carries
    // data-previous-value="collapsed", which turns the chevron.
    table.addEventListener('click', function (event) {
      var button = event.target.closest('.cds--table-expand__button');
      if (!button || !table.contains(button)) return;
      var row = button.closest('tr');
      var detail = row.nextElementSibling;
      var open = !row.classList.contains('cds--expandable-row');
      row.classList.toggle('cds--expandable-row', open);
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-label', (open ? 'Hide' : 'Show') + ' details for ' + row.getAttribute('data-name'));
      if (open) button.parentNode.setAttribute('data-previous-value', 'collapsed');
      else button.parentNode.removeAttribute('data-previous-value');
      // A collapsed detail row is only 0px tall, so without `inert` its links
      // and copy buttons would still be in the tab order.
      if (detail) {
        if (open) detail.removeAttribute('inert');
        else detail.setAttribute('inert', '');
      }
    });

    // Sorting reorders the one body in place. Carbon's third click ("none")
    // restores the order the page was rendered in — downloads, busiest first.
    var headers = all('th[data-sort]', table);
    var sortKey = null;
    var sortDir = 'none';
    // The entries in the order the body shows them, which applyFilter walks.
    var shownOrder = entries.slice();

    function applySort(key, direction) {
      sortKey = key;
      sortDir = direction;
      headers.forEach(function (header) {
        var active = key && header.getAttribute('data-sort') === key;
        var button = header.querySelector('.cds--table-sort');
        header.setAttribute('aria-sort', active ? direction : 'none');
        button.classList.toggle('cds--table-sort--active', !!active);
        button.classList.toggle('cds--table-sort--descending', !!active && direction === 'descending');
      });

      var sign = direction === 'ascending' ? 1 : -1;
      shownOrder = entries.slice().sort(function (a, b) {
        if (!key) return a.order - b.order;
        var left = a.keys[key];
        var right = b.keys[key];
        var result = typeof left === 'string' ? left.localeCompare(right) : left - right;
        return (result * sign) || (a.order - b.order);
      });
      shownOrder.forEach(function (entry) {
        body.appendChild(entry.row);
        body.appendChild(entry.detail);
      });
      applyFilter();
    }

    headers.forEach(function (header) {
      header.querySelector('.cds--table-sort').addEventListener('click', function () {
        var key = header.getAttribute('data-sort');
        // Numbers are most useful biggest-first; names read A to Z.
        var cycle = key === 'name'
          ? ['ascending', 'descending', 'none']
          : ['descending', 'ascending', 'none'];
        var next = sortKey === key ? cycle[(cycle.indexOf(sortDir) + 1) % cycle.length] : cycle[0];
        applySort(next === 'none' ? null : key, next);
      });
    });

    // Filtering and searching.
    var toolbar = document.querySelector('[data-pkg-toolbar]');
    var search = document.querySelector('[data-pkg-search]');
    var clear = document.querySelector('[data-pkg-clear]');
    var empty = document.querySelector('[data-pkg-empty]');
    var emptyText = empty && empty.querySelector('[data-pkg-empty-text]');
    var emptyAll = empty && empty.querySelector('[data-pkg-empty-all]');
    var emptyClear = empty && empty.querySelector('[data-pkg-empty-clear]');
    var count = document.querySelector('[data-pkg-count]');
    var more = document.querySelector('[data-pkg-more]');
    var moreButton = more && more.querySelector('[data-pkg-more-button]');

    // The table opens on its busiest rows; the rest are a click (or a search)
    // away. Without JavaScript every row is rendered, so nothing is lost.
    var LIMIT = 12;
    var showAll = entries.length <= LIMIT;

    // The registry filter: "top" is the busiest LIMIT rows across every
    // registry (all of them once "Show all" is pressed); a registry shows
    // every row it has. A search runs inside whichever is selected.
    var filterButtons = all('[data-pkg-filter] [data-filter]');
    var filter = 'top';
    var REGISTRY_NAMES = { npm: 'npm', pypi: 'PyPI', docker: 'Docker' };

    function inFilter(entry) {
      return filter === 'top' || entry.registry === filter;
    }

    function applyFilter() {
      var query = (search.value || '').trim().toLowerCase();
      var terms = query ? query.split(/\s+/) : [];
      var limited = filter === 'top' && !showAll && query === '';
      var scope = 0;
      var matches = 0;
      var matchesAnywhere = 0;
      var shown = 0;

      shownOrder.forEach(function (entry) {
        var included = inFilter(entry);
        if (included) scope += 1;
        var hit = terms.every(function (term) {
          return entry.text.indexOf(term) !== -1;
        });
        if (hit) matchesAnywhere += 1;
        var match = included && hit;
        if (match) matches += 1;
        var visible = match && (!limited || matches <= LIMIT);
        entry.row.hidden = !visible;
        entry.detail.hidden = !visible;
        if (visible) shown += 1;
      });

      var where = filter === 'top' ? '' : ' on ' + (REGISTRY_NAMES[filter] || filter);
      clear.classList.toggle('cds--search-close--hidden', !query);
      empty.hidden = matches > 0;
      if (!empty.hidden) {
        // Name what was searched and where, and offer the way out: the same
        // search across every registry when that finds something, or a reset.
        if (emptyText) {
          emptyText.textContent = 'Nothing' + (where || ' in the catalogue') +
            ' matches \u201c' + search.value.trim() + '\u201d.';
        }
        if (emptyAll) {
          var elsewhere = filter !== 'top' && matchesAnywhere > 0;
          emptyAll.hidden = !elsewhere;
          if (elsewhere) {
            emptyAll.textContent = 'Search all registries (' + matchesAnywhere +
              (matchesAnywhere === 1 ? ' match)' : ' matches)');
          }
        }
      }
      if (more) {
        more.hidden = !limited || shown === matches;
        if (moreButton) moreButton.textContent = 'Show all ' + entries.length + ' rows';
      }
      var rows = function (n) { return n + (n === 1 ? ' row' : ' rows'); };
      count.textContent = query
        ? matches + ' of ' + rows(scope) + where + (matches === 1 ? ' matches' : ' match')
        : (shown === scope ? rows(scope) + where : 'The ' + shown + ' busiest of ' + rows(scope));
    }

    function selectFilter(value) {
      filter = value;
      filterButtons.forEach(function (other) {
        var selected = other.getAttribute('data-filter') === value;
        other.classList.toggle('cds--content-switcher--selected', selected);
        other.setAttribute('aria-pressed', String(selected));
      });
      applyFilter();
    }

    filterButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        selectFilter(button.getAttribute('data-filter'));
      });
    });

    if (emptyAll) {
      emptyAll.addEventListener('click', function () {
        selectFilter('top');
        search.focus();
      });
    }

    if (moreButton) {
      moreButton.addEventListener('click', function () {
        var first = shownOrder.filter(function (entry) { return entry.row.hidden; })[0];
        showAll = true;
        applyFilter();
        // Keep the keyboard where the reader was going: the first new row.
        if (first) {
          var button = first.row.querySelector('.cds--table-expand__button');
          if (button) button.focus();
        }
      });
    }

    search.addEventListener('input', applyFilter);
    search.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') { search.value = ''; applyFilter(); }
    });
    function clearSearch() {
      search.value = '';
      applyFilter();
      search.focus();
    }
    clear.addEventListener('click', clearSearch);
    if (emptyClear) emptyClear.addEventListener('click', clearSearch);

    toolbar.hidden = false;
    applyFilter();
  }

  // --- Shared hover readout -------------------------------------------------
  // Both plots hang their tooltip off `.site-plot`, which is the positioning
  // context — inside the heatmap's own scroll container it would be clipped.
  function showTip(plot, lines, rect) {
    var tip = plot.querySelector('[data-tip]');
    if (!tip) return;
    tip.textContent = '';
    lines.filter(Boolean).forEach(function (line, index) {
      tip.appendChild(el(index === 0 ? 'strong' : 'span', null, line));
    });
    tip.hidden = false;

    var box = plot.getBoundingClientRect();
    var centre = rect.left + rect.width / 2 - box.left;
    var above = rect.top - box.top - tip.offsetHeight - 8;
    tip.style.left = Math.round(Math.max(0, Math.min(box.width - tip.offsetWidth, centre - tip.offsetWidth / 2))) + 'px';
    tip.style.top = Math.round(above >= 0 ? above : rect.bottom - box.top + 8) + 'px';
  }

  function hideTip(plot) {
    var tip = plot.querySelector('[data-tip]');
    if (tip) tip.hidden = true;
  }

  // --- Release heatmap ------------------------------------------------------
  function initHeatmap() {
    var plot = document.querySelector('[data-heat]');
    if (!plot) return;
    var scroller = plot.querySelector('.site-heat__scroll');
    var cells = all('.site-heat__cell[data-n]', plot);
    if (!cells.length) return;

    function show(cell) {
      var releases = Number(cell.getAttribute('data-n'));
      cells.forEach(function (other) { other.classList.toggle('is-active', other === cell); });
      showTip(plot, [
        releases + (releases === 1 ? ' release' : ' releases'),
        month(cell.getAttribute('data-d')),
        cell.getAttribute('data-p')
      ], cell.getBoundingClientRect());
    }

    function clear() {
      cells.forEach(function (cell) { cell.classList.remove('is-active'); });
      hideTip(plot);
    }

    plot.addEventListener('pointerover', function (event) {
      var cell = event.target.closest('.site-heat__cell[data-n]');
      if (cell) show(cell);
    });
    plot.addEventListener('pointerleave', clear);

    // Roving tabindex: the grid is a single tab stop and the arrow keys walk
    // the months that actually have releases, rather than every square
    // landing in the tab order.
    var current = cells.length - 1;
    cells.forEach(function (cell, index) { cell.tabIndex = index === current ? 0 : -1; });

    function focusCell(index) {
      index = Math.max(0, Math.min(cells.length - 1, index));
      cells[current].tabIndex = -1;
      current = index;
      cells[current].tabIndex = 0;
      cells[current].focus();
    }

    plot.addEventListener('keydown', function (event) {
      var step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (step) { event.preventDefault(); focusCell(current + step); return; }
      if (event.key === 'Home') { event.preventDefault(); focusCell(0); }
      if (event.key === 'End') { event.preventDefault(); focusCell(cells.length - 1); }
    });
    plot.addEventListener('focusin', function (event) {
      var cell = event.target.closest('.site-heat__cell[data-n]');
      if (!cell) return;
      current = cells.indexOf(cell);
      show(cell);
    });
    plot.addEventListener('focusout', function (event) {
      if (!plot.contains(event.relatedTarget)) clear();
    });

    // Open on the most recent months when the grid is wider than the viewport.
    if (scroller && scroller.scrollWidth > scroller.clientWidth) {
      var last = cells[cells.length - 1];
      scroller.scrollLeft = last.offsetLeft - scroller.clientWidth / 2;
    }

    // On a phone the grid scrolls sideways. Mark the sides with months out
    // of view (the stylesheet fades them) and say which way to swipe.
    var hint = document.querySelector('[data-heat-hint]');
    function markOverflow() {
      if (!scroller) return;
      var max = scroller.scrollWidth - scroller.clientWidth;
      var before = max > 1 && scroller.scrollLeft > 1;
      var after = max > 1 && scroller.scrollLeft < max - 1;
      plot.toggleAttribute('data-more-start', before);
      plot.toggleAttribute('data-more-end', after);
      if (!hint) return;
      hint.hidden = !before && !after;
      hint.textContent = before && after ? '← Swipe for the other months →'
        : before ? '← Swipe for earlier months'
        : after ? 'Swipe for later months →' : '';
    }
    if (scroller) {
      scroller.addEventListener('scroll', markOverflow, { passive: true });
      window.addEventListener('resize', markOverflow);
      markOverflow();
    }
  }

  // --- Combined download chart ---------------------------------------------
  function initChart() {
    var plot = document.querySelector('[data-chart]');
    if (!plot) return;
    var values = (plot.getAttribute('data-values') || '').split(',').map(Number);
    var starts = (plot.getAttribute('data-starts') || '').split(',');
    if (values.length < 2 || values.length !== starts.length) return;

    var svg = plot.querySelector('.site-chart');
    var cursor = plot.querySelector('[data-chart-cursor]');
    var dot = plot.querySelector('[data-chart-dot]');
    var peak = Math.max.apply(null, values) || 1;
    var current = -1;

    function show(index, speak) {
      current = Math.max(0, Math.min(values.length - 1, index));
      var box = svg.getBoundingClientRect();
      var x = (current / (values.length - 1)) * box.width;
      var y = (1 - values[current] / peak) * box.height;
      var reading = num(values[current]) + ' downloads, week of ' + day(starts[current]);

      cursor.hidden = false;
      cursor.style.left = Math.round(x) + 'px';
      dot.hidden = false;
      dot.style.left = Math.round(x) + 'px';
      dot.style.top = Math.round(y) + 'px';
      showTip(plot, [
        num(values[current]) + ' downloads',
        'week of ' + day(starts[current])
      ], { left: box.left + x, right: box.left + x, width: 0, top: box.top + y, bottom: box.top + y });
      // The tooltip is decoration (aria-hidden, inside a role="img"), so
      // stepping by keyboard has to say the figure out loud itself. Pointer
      // moves stay silent — they would announce on every pixel.
      if (speak) announce(reading);
    }

    function hide() {
      current = -1;
      cursor.hidden = true;
      dot.hidden = true;
      hideTip(plot);
    }

    plot.addEventListener('pointermove', function (event) {
      var box = svg.getBoundingClientRect();
      show(Math.round(((event.clientX - box.left) / box.width) * (values.length - 1)));
    });
    plot.addEventListener('pointerleave', hide);

    // Keyboard: the plot becomes one tab stop that steps week by week. It
    // takes over the SVG's label so the reading is not announced twice.
    plot.tabIndex = 0;
    plot.setAttribute('role', 'img');
    plot.setAttribute('aria-label', svg.getAttribute('aria-label') + '. Use the arrow keys to step through the weeks.');
    plot.addEventListener('focus', function () { if (current < 0) show(values.length - 1, true); });
    plot.addEventListener('blur', hide);
    plot.addEventListener('keydown', function (event) {
      var step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      show((current < 0 ? values.length - 1 : current) + step, true);
    });
  }

  initCopyButtons();
  initSnippets();
  initCatalogue();
  initHeatmap();
  initChart();
})();
