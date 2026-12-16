// /blog/ filter — progressive enhancement. Narrows the latest entries and the
// archive rows to posts whose title or summary (data-post-filter-item, already
// lower-cased) holds every typed word. Groups (a year, the Latest list, the
// Archive) with nothing left are hidden; the count is announced. Without
// JavaScript the filter stays hidden and the page is the plain list.
(function () {
  var box = document.querySelector('[data-post-filter]');
  if (!box) return;
  var input = box.querySelector('[data-post-filter-input]');
  var clear = box.querySelector('[data-post-filter-clear]');
  var reset = box.querySelector('[data-post-filter-reset]');
  var count = box.querySelector('[data-post-filter-count]');
  var empty = box.querySelector('[data-post-filter-empty]');
  var emptyText = box.querySelector('[data-post-filter-empty-text]');
  var items = Array.prototype.slice.call(document.querySelectorAll('[data-post-filter-item]'));
  var groups = Array.prototype.slice.call(document.querySelectorAll('[data-post-filter-group]'));
  var total = items.length;

  function apply() {
    var query = input.value.trim();
    var terms = query.toLowerCase().split(/\s+/).filter(Boolean);
    var shown = 0;
    items.forEach(function (item) {
      var text = item.getAttribute('data-post-filter-item');
      var match = terms.every(function (t) { return text.indexOf(t) !== -1; });
      item.hidden = !match;
      if (match) shown += 1;
    });
    // Innermost groups first (document order puts a year after its archive),
    // so the archive section sees its years' final state.
    groups.slice().reverse().forEach(function (group) {
      group.hidden = !group.querySelector('[data-post-filter-item]:not([hidden])');
    });
    clear.classList.toggle('cds--search-close--hidden', !query);
    count.textContent = query
      ? shown + ' of ' + total + (shown === 1 ? ' post matches' : ' posts match')
      : '';
    empty.hidden = !query || shown > 0;
    if (!empty.hidden) {
      emptyText.textContent = 'No post title or summary matches “' + query + '”.';
    }
  }

  function clearFilter() {
    input.value = '';
    apply();
    input.focus();
  }

  input.addEventListener('input', apply);
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { input.value = ''; apply(); }
  });
  clear.addEventListener('click', clearFilter);
  reset.addEventListener('click', clearFilter);

  box.hidden = false;
  apply();
})();
