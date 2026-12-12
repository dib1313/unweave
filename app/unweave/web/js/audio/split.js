import {$, el, notice, api, activeProject, projectUrl, jobPending, projectJob} from '../core/core.js';
import {store, nav} from '../core/store.js';
import {TrimEditor, trimRequest, sectionText} from './trim.js';
import {t} from '../core/i18n.js';
import {deviceSelect} from '../features/device.js';

function selectedTrim() {
  return trimRequest(store.splitRange, store.splitEditor?.duration || 0);
}

function updateActions() {
  const model = $('split-model').querySelector('select').value;
  const trim = selectedTrim();
  const saved = activeProject()?.guitar_results?.some(entry =>
    entry.model === model && (trim ? entry.range?.[0] === trim.start && entry.range?.[1] === trim.end : !entry.range));
  $('split-load').hidden = !saved;
  $('split-submit').textContent = t(saved ? 'split.reprocess' : 'dialog.split.submit');
  $('split-submit').classList.toggle('btn-primary', !saved);
  $('split-submit').classList.toggle('btn-ghost', saved);
}

function renderChip(offset) {
  const chip = $('split-chip');
  const range = selectedTrim();
  chip.replaceChildren();
  chip.hidden = !range;
  if (range) chip.append(el('span', '', sectionText(range, offset)));
}

export function openSplitDialog(projectId, track) {
  store.splitEditor?.destroy();
  store.splitEditor = null;
  $('split-trim').replaceChildren();
  $('split-error').textContent = '';
  $('split-submit').disabled = $('split-load').disabled = false;
  $('guitar-device').replaceChildren(deviceSelect('devices.guitar').label);
  const active = activeProject()?.separation?.lead_rhythm_split;
  const field = el('label', 'model-device');
  const model = el('select');
  model.append(new Option(t('plan.listraDefault'), 'listra92'), new Option('Drypaint HTDemucs', 'drypaint'));
  model.value = active?.model === 'drypaint' ? 'drypaint' : 'listra92';
  model.onchange = updateActions;
  field.append(el('span', '', t('plan.guitarModel')), model);
  $('split-model').replaceChildren(field);
  const offset = track.projectOffset ?? track.offset ?? 0;
  const duration = track.buffer.duration;
  store.splitProject = projectId;
  const [start, end] = active?.range || [0, duration];
  store.splitRange = {start, end};
  store.splitEditor = new TrimEditor($('split-trim'), {
    duration, buffer: track.buffer, displayOffset: offset, start, end,
    hint: t('split.hint'),
    onChange: range => { store.splitRange = range; renderChip(offset); updateActions(); },
  });
  renderChip(offset);
  updateActions();
  if (!$('split-dialog').open) $('split-dialog').showModal();
}

$('split-dialog').addEventListener('close', () => store.splitEditor?.stopPreview());

async function split(useSaved) {
  if (!store.splitProject || jobPending(projectJob(store.splitProject))) return;
  $('split-submit').disabled = $('split-load').disabled = true;
  const model = $('split-model').querySelector('select').value;
  const trim = selectedTrim();
  try {
    await api(`${projectUrl(store.splitProject)}/split-guitar${useSaved ? '/load' : ''}`, {
      root: store.state.root, model, ...(trim ? {trim} : {}),
      device: $('guitar-device').querySelector('select').value,
    });
    $('split-dialog').close();
    notice();
    await nav.refresh();
  } catch (error) {
    $('split-error').textContent = error.message;
    $('split-submit').disabled = $('split-load').disabled = false;
  }
}
$('split-load').onclick = () => split(true);
$('split-form').onsubmit = event => {
  event.preventDefault();
  split(false);
};
