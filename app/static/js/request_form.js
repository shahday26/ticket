// Builds the "new request" form and submits it as JSON. No inline scripts (CSP: script-src 'self').
(() => {
  'use strict';
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const clone = (id) => document.getElementById(id).content.firstElementChild.cloneNode(true);
  const csrf = $('meta[name="csrf-token"]').content;

  const form = $('#request-form');
  const errorsBox = $('#errors');

  // ---- helpers -----------------------------------------------------------
  const value = (root, name) => $(`[data-f="${name}"]`, root);
  const text = (root, name) => value(root, name).value.trim();
  const num = (root, name) => {
    const raw = value(root, name).value.trim();
    return raw === '' ? null : Number(raw);
  };
  const clean = (obj) => Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== null && v !== ''));

  // ---- adding and removing blocks -----------------------------------------
  function addVm() {
    const vm = clone('tpl-vm');
    $('#vms').append(vm);
    addDisk(vm);
  }

  function addDisk(vm) {
    $('.disks', vm).append(clone('tpl-disk'));
  }

  function addPart(disk) {
    $('.part-list', disk).append(clone('tpl-part'));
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
    errorsBox.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function submit(event) {
    event.preventDefault();
    errorsBox.hidden = true;
    const button = $('button[type="submit"]', form);
    button.disabled = true;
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
    }
  }

  // ---- events (delegated, so blocks added later work too) -----------------------------
  form.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'add-vm') addVm();
    else if (action === 'add-change') addChange();
    else if (action === 'add-disk') addDisk(button.closest('.vm'));
    else if (action === 'add-part') addPart(button.closest('.disk'));
    else if (action === 'remove') {
      const block = button.closest(button.dataset.target);
      const siblings = $$(button.dataset.target, block.parentElement);
      if (siblings.length > 1) block.remove();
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

  addVm();
  addChange();
  mode();
})();
