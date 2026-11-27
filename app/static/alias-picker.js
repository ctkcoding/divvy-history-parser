/* Type-to-filter alias comboboxes. Plain JS, no dependencies. */
(() => {
  const normalize = (value) => value.trim().toLowerCase();

  const setup = (box) => {
    const input = box.querySelector('.alias-input');
    const list = box.querySelector('.alias-options');
    const form = box.closest('form');
    if (!input || !list || !form) return;

    const options = Array.from(list.querySelectorAll('.alias-option'));
    const hidden = form.querySelector('input[name="alias_id"]');
    const submit = form.querySelector('button[type="submit"]');
    if (!hidden) return;

    const required = box.dataset.aliasRequired === 'true';
    const emptyMeansAll = box.dataset.emptyMeansAll === 'true';
    let highlighted = null;

    const emptyRow = document.createElement('li');
    emptyRow.className = 'alias-empty';
    emptyRow.textContent = 'No matching aliases';
    emptyRow.hidden = true;
    list.appendChild(emptyRow);

    const visibleOptions = () => options.filter((option) => !option.hidden);

    const syncSubmitState = () => {
      if (!submit) return;
      const hasSelection = hidden.value !== '';
      const isEmpty = input.value.trim() === '';
      submit.disabled = required ? !hasSelection : !(hasSelection || (emptyMeansAll && isEmpty));
    };

    const setExpanded = (expanded) => {
      input.setAttribute('aria-expanded', expanded ? 'true' : 'false');
      if (!expanded) input.removeAttribute('aria-activedescendant');
    };

    const clearHighlight = () => {
      options.forEach((option) => option.classList.remove('highlighted'));
      highlighted = null;
      input.removeAttribute('aria-activedescendant');
    };

    const close = () => {
      list.hidden = true;
      setExpanded(false);
      clearHighlight();
    };

    const open = () => {
      list.hidden = false;
      setExpanded(true);
    };

    const render = () => {
      const query = normalize(input.value);
      let visibleCount = 0;
      options.forEach((option) => {
        const match = !query || normalize(option.textContent).includes(query);
        option.hidden = !match;
        if (match) visibleCount += 1;
      });
      emptyRow.hidden = query === '' || visibleCount !== 0;
      clearHighlight();
    };

    const select = (option) => {
      input.value = option.textContent;
      hidden.value = option.dataset.aliasId || '';
      close();
      syncSubmitState();
    };

    const highlightAt = (index) => {
      const visible = visibleOptions();
      if (!visible.length) return;
      const bounded = Math.max(0, Math.min(index, visible.length - 1));
      highlighted = visible[bounded];
      options.forEach((option) => option.classList.remove('highlighted'));
      highlighted.classList.add('highlighted');
      input.setAttribute('aria-activedescendant', highlighted.id);
    };

    const exactMatch = () => {
      const query = normalize(input.value);
      const matches = options.filter((option) => normalize(option.textContent) === query);
      return matches.length === 1 ? matches[0] : null;
    };

    input.addEventListener('focus', () => {
      render();
      open();
    });

    input.addEventListener('input', () => {
      hidden.value = '';
      syncSubmitState();
      render();
      open();
    });

    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        if (list.hidden) {
          render();
          open();
        }
        const visible = visibleOptions();
        const current = highlighted ? visible.indexOf(highlighted) : -1;
        highlightAt(current + 1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        if (list.hidden) {
          render();
          open();
        }
        const visible = visibleOptions();
        const current = highlighted ? visible.indexOf(highlighted) : visible.length;
        highlightAt(current - 1);
      } else if (event.key === 'Enter') {
        event.preventDefault();
        const option = highlighted || exactMatch();
        if (option) select(option);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
    });

    input.addEventListener('blur', () => {
      close();
    });

    list.addEventListener('pointerdown', (event) => {
      const option = event.target.closest('.alias-option');
      if (option && !option.hidden) {
        event.preventDefault();
        select(option);
      }
    });

    render();
    close();
    syncSubmitState();
  };

  document.querySelectorAll('.alias-combobox').forEach(setup);
})();
