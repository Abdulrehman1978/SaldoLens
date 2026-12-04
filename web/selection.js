'use strict';
const categoryFits=(category,cents)=>!category||Boolean(cents)&&category.startsWith('Einnahmen / ')===(cents>0);
// Only controls the checkboxes in its own form. No synthetic event per row.
const groupSelection = (() => {
  const items = form => [...form.querySelectorAll('input[type="checkbox"][name="include"]:not(:disabled)')];
  const protectedItem = item => item.hasAttribute('data-selection-exception');
  const format = action => `<div class="selection-bar"><label class="check"><input type="checkbox" data-select-all aria-label="Alle auswählen / Alle abwählen"><span data-selection-label>Alle auswählen / Alle abwählen</span></label><button type="button" data-select-exceptions hidden>Ausnahmen ausdrücklich auswählen</button><span data-selection-count aria-live="polite"></span><span data-selection-action hidden>${action}</span></div>`;
  function refresh(form) {
    const master = form.querySelector('[data-select-all]');
    if (!master) return;
    const list = items(form), count=list.filter(item=>item.checked).length;
    const missingRegular=list.some(item=>!item.checked&&!protectedItem(item));
    const missingExceptions=list.filter(item=>!item.checked&&protectedItem(item)).length;
    const exceptions=form.querySelector('[data-select-exceptions]');
    master.checked=count>0&&count===list.length;
    master.indeterminate=count>0&&count<list.length;
    master.disabled=!count&&!missingRegular;
    form.querySelector('[data-selection-label]').textContent=missingRegular?'Alle auswählen':'Alle abwählen';
    exceptions.hidden=!missingExceptions;
    exceptions.textContent=`${missingExceptions} ${missingExceptions===1?'Ausnahme':'Ausnahmen'} ausdrücklich auswählen`;
    const counter=form.querySelector('[data-selection-count]');
    counter.textContent=`${count} von ${list.length} ausgewählt${missingExceptions?' · Ausnahmen bleiben abgewählt':''}`;
    const action=form.querySelector('[data-selection-action]').textContent;
    const submit=form.querySelector('[data-submit],[data-confirm]');
    if (submit) {
      const label=submit.querySelector('[data-submit-label]');
      (label||submit).textContent=`${count} ${count===1?submit.dataset.singular:submit.dataset.plural} ${action}`;
      submit.disabled=!count;
    }
    form.dispatchEvent(new CustomEvent('group-selection', {bubbles:true,detail:{count}}));
  }
  document.addEventListener('change', e=>{
    const item=e.target, form=item.form;
    if (!form) return;
    if (item.matches('[data-select-all]')) {
      const list=items(form);
      const add=list.some(row=>!row.checked&&!protectedItem(row));
      for (const row of list) if (!add||!protectedItem(row)) row.checked=add;
      refresh(form);
    } else if (item.matches('input[type="checkbox"][name="include"]')) refresh(form);
  });
  document.addEventListener('click', e=>{
    const button=e.target.closest('[data-select-exceptions]');
    if (!button) return;
    for (const row of items(button.form)) if (protectedItem(row)) row.checked=true;
    refresh(button.form);
    button.form.querySelector('[data-select-all]').focus();
  });
  return {format, init(root=document) {root.querySelectorAll('[data-select-all]').forEach(input=>refresh(input.form));}};
})();
