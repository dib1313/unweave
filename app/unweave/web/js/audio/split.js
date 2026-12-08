import {$, el, notice, api, projectUrl, jobPending, projectJob} from '../core/core.js';
import {store, nav} from '../core/store.js';
import {TrimEditor, trimRequest, sectionText} from './trim.js';
import {t} from '../core/i18n.js';

function renderChip(offset) {
  const chip = $('split-chip');
  const range = store.splitRange;
  const duration = store.splitEditor?.duration || 0;
  chip.replaceChildren();
  if (!range || !duration || (range.start <= 0.001 && range.end >= duration - 0.001)) {
    chip.hidden = true;
    return;
  }
  chip.hidden = false;
  chip.append(el('span', '', sectionText(range, offset)));
}

export function openSplitDialog(projectId, track) {
  store.splitEditor?.destroy();
  store.splitEditor = null;
  $('split-trim').replaceChildren();
  $('split-error').textContent = '';
  $('split-submit').disabled = false;
  $('guitar-test-submit').disabled = false;
  const offset = track.projectOffset ?? track.offset ?? 0;
  const duration = track.buffer.duration;
  store.splitProject = projectId;
  store.splitRange = {start: 0, end: duration};
  store.splitEditor = new TrimEditor($('split-trim'), {
    duration,
    buffer: track.buffer,
    displayOffset: offset,
    start: 0,
    end: duration,
    hint: t('split.hint'),
    onChange: range => { store.splitRange = range; renderChip(offset); },
  });
  renderChip(offset);
  if (!$('split-dialog').open) $('split-dialog').showModal();
}

$('split-dialog').addEventListener('close', () => store.splitEditor?.stopPreview());

$('split-form').onsubmit = async event => {
  event.preventDefault();
  if (!store.splitProject || jobPending(projectJob(store.splitProject))) return;
  const duration = store.splitEditor?.duration || 0;
  const offset = store.splitEditor?.displayOffset || 0;
  const testing = event.submitter === $('guitar-test-submit');
  const trim = trimRequest(store.splitRange, duration)
    || (offset > 0 ? {start: 0, end: Number(duration.toFixed(3))} : null);
  $('split-submit').disabled = true;
  $('guitar-test-submit').disabled = true;
  try {
    await api(`${projectUrl(store.splitProject)}/split-guitar`, {
      root: store.state.root, ...(trim ? {trim} : {}),
      ...(testing ? {benchmark_device: $('guitar-test-device').value} : {}),
    });
    store.splitEditor?.stopPreview();
    $('split-dialog').close();
    notice();
    await nav.refresh();
  } catch (error) {
    $('split-error').textContent = error.message;
    $('split-submit').disabled = false;
    $('guitar-test-submit').disabled = false;
  }
};

export function renderGuitarTests(project) {
  const host = $('guitar-test-results');
  const finished = (store.state.finished_jobs || []).filter(job => job.project === project.id && job.guitar_report);
  const latest = ['cpu', 'cuda'].map(device => finished.findLast(job => job.guitar_report.requested === device));
  host.hidden = latest.every(job => !job);
  if (host.hidden) return;
  const signature = JSON.stringify([store.state.root, ...latest.map(job => job?.id), t('guitarTest.results')]);
  if (host.dataset.signature === signature) return;
  host.dataset.signature = signature;
  host.replaceChildren(el('h2', '', t('guitarTest.results')));
  for (const job of latest.filter(Boolean)) {
    const report = job.guitar_report;
    const requested = report.requested === 'cuda' ? 'NVIDIA GPU' : 'CPU';
    const vram = report.peak_vram_mib == null ? '' : ` · ${report.peak_vram_mib} MiB VRAM`;
    const row = el('div', 'dialog-sub');
    row.append(el('p', '', `${requested} → ${report.device_name} · ${report.inference_seconds} s${vram}`));
    if (report.fallback_reason) {
      const attempted = report.cuda_attempt_peak_mib == null ? '' : ` · ${report.cuda_attempt_peak_mib} MiB VRAM`;
      row.append(el('p', '', `${report.fallback_reason}${attempted}`));
    }
    const open = el('button', 'btn btn-ghost btn-sm', t('guitarTest.open'));
    open.type = 'button';
    open.onclick = async () => {
      try {
        await api(`${projectUrl(project.id)}/reveal`, {root: store.state.root, target: `guitar-test-${job.id}`});
      } catch (error) { notice(error.message, 'error'); }
    };
    row.append(open);
    host.append(row);
  }
  const [cpu, gpu] = latest.map(job => job?.guitar_report);
  if (cpu && gpu && gpu.device === 'cuda') {
    const same = cpu.input_sha256 === gpu.input_sha256
      && cpu.source_start_seconds === gpu.source_start_seconds
      && cpu.torch_version === gpu.torch_version && cpu.model_sha256 === gpu.model_sha256;
    if (same && gpu.inference_seconds > 0) {
      host.append(el('p', 'hint', t('guitarTest.ratio', {ratio: (cpu.inference_seconds / gpu.inference_seconds).toFixed(2)})));
    } else if (!same) {
      host.append(el('p', 'hint', t('guitarTest.different')));
    }
  }
}
