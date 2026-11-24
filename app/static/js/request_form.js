// Builds the "new request" form and submits it as JSON. No inline scripts (CSP: script-src 'self').
(() => {
  'use strict';
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const clone = (id) => document.getElementById(id).content.firstElementChild.cloneNode(true);
  const csrf = $('meta[name="csrf-token"]').content;

  const form = $('#request-form');
  const errorsBox = $('#errors');
  const live = $('#live');

  // ---- helpers -----------------------------------------------------------
  const value = (root, name) => $(`[data-f="${name}"]`, root);
  const text = (root, name) => value(root, name).value.trim();
  const num = (root, name) => {
    const raw = value(root, name).value.trim();
    return raw === '' ? null : Number(raw);
  };
  const clean = (obj) => Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== null && v !== ''));

  // ---- numbering: "VM 2", "Disk 1", and button names that say which block they act on ----
  const setLabel = (el, label) => el && el.setAttribute('aria-label', label);

  // Polite announcement for screen readers (the region is visually hidden).
  const announce = (message) => {
    live.textContent = '';
    window.setTimeout(() => {
      live.textContent = message;
    }, 50);
  };

  function renumber() {
    $$('.vm').forEach((vm, v) => {
      const n = v + 1;
      $('h2', vm).textContent = `VM ${n}`;
      setLabel($('[data-action="remove"][data-target=".vm"]', vm), `Remove VM ${n}`);
      setLabel($('[data-action="add-disk"]', vm), `Add disk to VM ${n}`);
      $$('.disk', vm).forEach((disk, d) => {
        $('.disk-title', disk).textContent = `Disk ${d + 1}`;
        setLabel($('[data-action="remove"][data-target=".disk"]', disk), `Remove disk ${d + 1} of VM ${n}`);
        setLabel($('[data-action="add-part"]', disk), `Add partition to disk ${d + 1} of VM ${n}`);
        $$('.part', disk).forEach((part, p) => {
          setLabel($('[data-action="remove"]', part), `Remove partition ${p + 1} of disk ${d + 1} of VM ${n}`);
        });
      });
    });
    $$('.change').forEach((change, c) => {
      $('h2', change).textContent = `Change ${c + 1}`;
      setLabel($('[data-action="remove"]', change), `Remove change ${c + 1}`);
    });
  }

  const focusFirst = (block) => {
    if (block) $('input, select, textarea', block)?.focus();
  };

  // ---- adding blocks: each add returns the new block, so focus can move into it ----------
  function addVm() {
    const vm = clone('tpl-vm');
    $('#vms').append(vm);
    addDisk(vm);
    return vm;
  }

  function addDisk(vm) {
    const disk = clone('tpl-disk');
    $('.disks', vm).append(disk);
    renumber();
    return disk;
  }

  function addPart(disk) {
    const part = clone('tpl-part');
    $('.part-list', disk).append(part);
    renumber();
    return part;
  }

  function setChangeFields(change) {
    const type = value(change, 'type').value;
    const holder = $('.fields', change);
    holder.replaceChildren(...document.getElementById(`tpl-fields-${type}`).content.cloneNode(true).children);
  }

  function addChange() {
    const change = clone('tpl-change');
    $('#changes').append(change);
    setChangeFields(change);
    renumber();
    return change;
  }

  // ---- mode: new client / existing client, new VMs / modify ------------------
  function mode() {
    const existing = form.elements.client_type.value === 'existing';
    $('#what').hidden = !existing;
    const kind = existing ? form.elements.kind.value : 'new_vms';
    $('#vms-section').hidden = kind !== 'new_vms';
    $('#changes-section').hidden = kind !== 'modify';
    return { existing, kind };
  }

  // ---- reading the form --------------------------------------------------------
  function readPayload() {
    const { existing, kind } = mode();
    const payload = {
      client_name: form.elements.client_name.value,
      client_type: existing ? 'existing' : 'new',
      kind,
      notes: form.elements.notes.value,
    };
    if (kind === 'new_vms') {
      payload.vms = $$('.vm').map((vm) => ({
        name: text(vm, 'name'),
        os: text(vm, 'os'),
        vcpu: num(vm, 'vcpu'),
        ram_gb: num(vm, 'ram_gb'),
        notes: text(vm, 'notes'),
        disks: $$('.disk', vm).map((disk) => {
          const custom = text(disk, 'partitioning') === 'custom';
          return {
            size_gb: num(disk, 'size_gb'),
            partitioning: custom ? 'custom' : 'default',
            partitions: custom
              ? $$('.part', disk).map((p) => ({
                  mount_point: text(p, 'mount_point'),
                  size_gb: num(p, 'size_gb'),
                  filesystem: text(p, 'filesystem'),
                }))
              : [],
          };
        }),
      }));
    } else {
      payload.changes = $$('.change').map((c) => {
        const type = text(c, 'type');
        const fields = {};
        $$('[data-f]', $('.fields', c)).forEach((el) => {
          fields[el.dataset.f] = el.type === 'number' ? (el.value === '' ? null : Number(el.value)) : el.value.trim();
        });
        return clean({ type, ...fields });
      });
    }
    return payload;
  }

  // ---- showing server messages ---------------------------------------------------
  function showErrors(items) {
    errorsBox.replaceChildren(
      ...items.map((e) => {
        const line = document.createElement('div');
        line.textContent = e.where ? `${e.where}: ${e.message}` : e.message;
        return line;
      }),
    );
    errorsBox.hidden = false;
    // Focus (not only scroll) so keyboard and screen reader users land on the messages.
    errorsBox.focus();
  }

  async function submit(event) {
    event.preventDefault();
    errorsBox.hidden = true;
    const button = $('button[type="submit"]', form);
    button.disabled = true;
    form.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(form.dataset.action || '/requests', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify(readPayload()),
        credentials: 'same-origin',
      });
      const body = await response.json().catch(() => ({}));
      if (response.ok) {
        window.location.assign(body.url);
        return;
      }
      showErrors(body.errors || [{ where: '', message: 'Something went wrong. Please try again.' }]);
    } catch {
      showErrors([{ where: '', message: 'Could not reach the server. Please try again.' }]);
    } finally {
      button.disabled = false;
      form.removeAttribute('aria-busy');
    }
  }

  // ---- events (delegated, so blocks added later work too) -----------------------------
  form.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'add-vm') focusFirst(addVm());
    else if (action === 'add-change') focusFirst(addChange());
    else if (action === 'add-disk') focusFirst(addDisk(button.closest('.vm')));
    else if (action === 'add-part') focusFirst(addPart(button.closest('.disk')));
    else if (action === 'remove') {
      const block = button.closest(button.dataset.target);
      const siblings = $$(button.dataset.target, block.parentElement);
      if (siblings.length > 1) {
        // The neighbour takes the removed block's place, so focus goes there instead of getting lost.
        const index = siblings.indexOf(block);
        const next = siblings[index + 1] || siblings[index - 1];
        block.remove();
        renumber();
        focusFirst(next);
      } else {
        announce('At least one is needed.');
      }
    }
  });

  form.addEventListener('change', (event) => {
    const el = event.target;
    if (el.name === 'client_type' || el.name === 'kind') mode();
    if (el.dataset.f === 'partitioning') {
      const disk = el.closest('.disk');
      const custom = el.value === 'custom';
      $('.parts', disk).hidden = !custom;
      if (custom && !$('.part', disk)) addPart(disk);
    }
    if (el.dataset.f === 'type' && el.closest('.change')) setChangeFields(el.closest('.change'));
  });

  form.addEventListener('submit', submit);

  // The page opens with one VM and one change ready. Focus stays where the browser put it.
  addVm();
  addChange();
  mode();
})();
