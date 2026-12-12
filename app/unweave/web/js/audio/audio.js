import {openDereverb} from '../features/dereverb.js';
import {deviceSelect} from '../features/device.js';
import {colors, ORIGINAL_COLOR, STEMS, ORIGINAL_FILE} from '../core/constants.js';
import {$, el, token, time, notice, api, jobPending, projectJob, projectUrl, activeProject, stemLabel} from '../core/core.js';
import {store, nav} from '../core/store.js';
import {StemPlayer} from './player.js';
import {openSplitDialog} from './split.js';
import {formatClock} from './trim.js';
import {t, onLangChange} from '../core/i18n.js';
export const player = new StemPlayer();
player.onError = error => notice(error.message);

// Reuse decoded samples when revisiting songs or switching a song's saved stems.
// Track offsets and mix settings are rebuilt from the current project on every load.
const decodedTracks = new Map();
const decodedBudget = 192 * 1024 * 1024;
let decodedBytes = 0;

function decodedTrack(key) {
  const entry = decodedTracks.get(key);
  if (!entry) return null;
  decodedTracks.delete(key);
  decodedTracks.set(key, entry);
  return entry.buffer;
}

function rememberTrack(key, buffer) {
  const bytes = buffer.length * buffer.numberOfChannels * Float32Array.BYTES_PER_ELEMENT;
  if (key === null || bytes > decodedBudget) return;
  decodedBytes -= decodedTracks.get(key)?.bytes ?? 0;
  decodedTracks.delete(key);
  while (decodedBytes + bytes > decodedBudget) {
    const [oldest, entry] = decodedTracks.entries().next().value;
    decodedTracks.delete(oldest);
    decodedBytes -= entry.bytes;
  }
  decodedTracks.set(key, {buffer, bytes});
  decodedBytes += bytes;
}

export function clearAudio() {
  store.controller?.abort(); store.loading++; player.clear();
  store.songTrimEditor?.stopPreview();
  store.newTrimEditor?.stopPreview();
  store.splitEditor?.stopPreview();
  $('tracks').replaceChildren();
  $('audio-loading').hidden = true;
  for (const id of ['play', 'restart', 'seek', 'reset-mix', 'playback-speed', 'reset-speed']) $(id).disabled = true;
  $('seek').value = 0; $('seek').max = 1; $('elapsed').textContent = '0:00'; $('duration').textContent = '0:00';
}
export function buildStemPills(items) {
  const pills = new Map();
  $('audio-loading-stems').replaceChildren(...items.map(item => {
    const pill = el('span', 'stem-pill', item.name);
    pills.set(item.file, pill);
    return pill;
  }));
  return pills;
}
export function setLoadingProgress(label, fraction) {
  $('audio-loading-label').textContent = label;
  const pct = Math.round(Math.max(0, Math.min(1, fraction)) * 100);
  $('audio-loading-pct').textContent = `${pct}%`;
  $('audio-loading-bar').value = pct;
}
// Reads the response as a stream instead of one arrayBuffer() call so loading can show
// real byte progress (stems run tens of MB each) rather than just "file i of n".
export async function fetchWithProgress(url, signal, onBytes) {
  const response = await fetch(url, {headers: {'X-Unweave-Token': token}, signal});
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const total = Number(response.headers.get('Content-Length'));
  if (!response.body || total <= 0 || !Number.isSafeInteger(total) || response.headers.has('Content-Encoding')) {
    return response.arrayBuffer();
  }
  const reader = response.body.getReader();
  const buffer = new Uint8Array(total);
  let received = 0;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    buffer.set(value, received);
    received += value.length;
    onBytes(received, total);
  }
  if (received !== total) throw new Error(t('audio.incompleteTrack'));
  return buffer.buffer;
}
export function buildLoadItems(project, root) {
  const items = [];
  // Original plays alongside the separated stems (muted by default, for A/B — see
  // loadAudio) once they exist, and is the only track when they don't yet, so the song
  // can be previewed before choosing what to separate.
  if (project.original) {
    items.push({name: t('track.original'), file: ORIGINAL_FILE, offset: 0, bytes: project.original_bytes, muted: project.stems.length > 0,
      version: project.original_version ? `${project.original}:${project.original_version}` : null,
      url: `${projectUrl(project.id)}/original?${new URLSearchParams({root})}`});
  }
  for (const item of project.stems) {
    items.push({...item, name: stemLabel(item.file, item.name), url: `${projectUrl(project.id)}/audio/${encodeURIComponent(item.file)}?${new URLSearchParams({root})}`});
  }
  return items;
}
export async function loadAudio(project) {
  clearAudio();
  const epoch = store.loading;
  const root = store.state.root;
  const controller = new AbortController();
  store.controller = controller;
  const {signal} = controller;
  const items = buildLoadItems(project, root);
  if (!items.length) { $('audio-status').textContent = ''; return; }
  const pills = buildStemPills(items);
  // Every file's share of the bar is fixed up front from the sizes the project already
  // lists. Summing only the sizes seen so far made the bar hit 100% after the first file,
  // then fall back each time the next file's size became known.
  const known = items.map(item => Number(item.bytes) || 0);
  const sizes = known.filter(Boolean);
  const fallback = sizes.length ? sizes.reduce((a, b) => a + b, 0) / sizes.length : 1;
  const weights = known.map(size => size || fallback);
  const totalWeight = weights.reduce((a, b) => a + b, 0);
  const fractions = items.map(() => 0);
  let completed = 0;
  let progressFrame = 0;
  function showProgress() {
    progressFrame = 0;
    if (signal.aborted) return;
    const progress = fractions.reduce((sum, fraction, index) => sum + fraction * weights[index], 0);
    setLoadingProgress(t('loading.tracks', {completed, total: items.length}), progress / totalWeight);
  }
  const report = (i, part) => {
    if (signal.aborted) return;
    fractions[i] = Math.max(fractions[i], part);
    if (!progressFrame) progressFrame = requestAnimationFrame(showProgress);
  };
  $('audio-loading').hidden = false;
  showProgress();
  try {
    const context = player.ensureContext();
    const tracks = await Promise.all(items.map(async (item, i) => {
      pills.get(item.file)?.classList.add('loading');
      try {
        const key = item.version == null ? null : JSON.stringify([item.url, item.version, item.bytes]);
        let buffer = decodedTrack(key);
        if (!buffer) {
          const encoded = await fetchWithProgress(item.url, signal, (got, total) => report(i, 0.9 * got / total));
          signal.throwIfAborted();
          report(i, 0.9);
          buffer = await context.decodeAudioData(encoded);
          signal.throwIfAborted();
          rememberTrack(key, buffer);
        }
        pills.get(item.file)?.classList.replace('loading', 'done');
        completed++;
        report(i, 1);
        return {...item, buffer};
      } catch (error) {
        signal.throwIfAborted();
        throw new Error(t('audio.loadFailed', {name: item.name, error: error.message}));
      }
    }));
    if (epoch !== store.loading) return;
    cancelAnimationFrame(progressFrame);
    setLoadingProgress(t('loading.loaded'), 1);
    for (const track of tracks) track.projectOffset = Number(track.offset) || 0;
    const trim = project.separation?.trim;
    const original = tracks.find(track => track.file === ORIGINAL_FILE);
    let section = null;
    if (trim && original?.buffer) {
      const start = Number(trim.start);
      const end = Number(trim.end);
      if (Number.isFinite(start) && Number.isFinite(end) && end > start) {
        const clamped = {start: Math.max(0, start), end: Math.min(original.buffer.duration, end)};
        if (clamped.end - clamped.start > 0.001) section = clamped;
      }
    }
    if (section) {
      for (const track of tracks) {
        const offset = Number(track.offset) || 0;
        track.offset = Math.max(0, offset - section.start);
        track.bufferOffset = Math.max(0, section.start - offset);
      }
    }
    player.setTracks(tracks, section ? section.end - section.start : null);
    // Hear the separated result by default when there's one to hear; Original stays
    // available to solo for comparison. With no stems yet, Original is the only track
    // and plays normally.
    $('seek').max = player.duration;
    $('duration').textContent = time(player.duration);
    for (const id of ['play', 'restart', 'seek', 'reset-mix', 'playback-speed', 'reset-speed']) $(id).disabled = false;
    const stemTracks = tracks.filter(track => track.file !== ORIGINAL_FILE);
    const starts = stemTracks.map(track => track.offset || 0);
    const ends = stemTracks.map(track => (track.offset || 0) + track.buffer.duration);
    const sectionStart = starts.length ? Math.min(...starts) : 0;
    const sectionEnd = ends.length ? Math.max(...ends) : 0;
    if (section) {
      $('audio-status').textContent = t('audio.playingSectionFromStart', {end: formatClock(section.end - section.start, 1), length: (section.end - section.start).toFixed(1)});
    } else if (stemTracks.length && sectionStart > 0) {
      await player.seek(sectionStart);
      if (epoch !== store.loading) return;
      $('seek').value = sectionStart;
      $('elapsed').textContent = time(sectionStart);
      $('audio-status').textContent = t('audio.playingSectionRange', {start: formatClock(sectionStart, 1), end: formatClock(sectionEnd, 1), length: (sectionEnd - sectionStart).toFixed(1)});
    } else if (stemTracks.length && Math.max(...ends) - Math.min(...ends) > 0.25) {
      $('audio-status').textContent = t('audio.differentDurations');
    } else {
      $('audio-status').textContent = '';
    }
    renderTracks();
    $('audio-loading').hidden = true;
  } catch (error) {
    if (epoch !== store.loading || signal.aborted) return;
    controller.abort();
    $('audio-loading').hidden = true;
    $('audio-status').replaceChildren(el('span', '', t('audio.couldNotLoad', {error: error.message})));
    const retry = el('button', 'text-button', t('audio.retry'));
    retry.onclick = () => loadAudio(project);
    $('audio-status').append(retry);
  } finally {
    cancelAnimationFrame(progressFrame);
  }
}
// Draws the buffer on the player's timeline: `offset` is where it starts on that
// timeline, `bufferOffset` where in the buffer playback starts, and `timeline` the
// timeline's length. Stretches outside the buffer (a section split's lead and rhythm
// before and after their section) draw as a flat line.
export function drawWave(canvas, buffer, color, {offset = 0, bufferOffset = 0, timeline = null, width = canvas.clientWidth} = {}) {
  width = Math.max(150, width);
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale; canvas.height = 48 * scale;
  const context = canvas.getContext('2d'); context.scale(scale, scale);
  const data = buffer.getChannelData(0);
  const columns = Math.floor(width / 3);
  const length = timeline > 0 ? timeline : Math.max(0, buffer.duration - bufferOffset) + offset;
  const column = length / columns;
  const sample = time => Math.floor((time - offset + bufferOffset) * buffer.sampleRate);
  context.fillStyle = color;
  for (let i = 0; i < columns; i++) {
    const from = Math.max(0, sample(i * column));
    const end = Math.min(data.length, sample((i + 1) * column));
    let peak = 0;
    // Real samples, bounded work even on a full-length song.
    const skip = Math.max(1, Math.floor((end - from) / 64));
    for (let j = from; j < end; j += skip) peak = Math.max(peak, Math.abs(data[j]));
    const height = Math.max(2, Math.min(46, peak * 60));
    context.fillRect(i * 3, (48 - height) / 2, 2, height);
  }
}
export function renderTracks() {
  const rows = document.createDocumentFragment();
  const waves = [];
  for (const [index, track] of player.tracks.entries()) {
    const isOriginal = track.file === ORIGINAL_FILE;
    const stemName = track.file.replace(/\.(flac|wav)$/i, '');  // FLAC since 1.2.1; older projects keep WAV
    const color = isOriginal ? ORIGINAL_COLOR : (STEMS.find(([value]) => value === stemName)?.[2] || colors[index % colors.length]);
    const row = el('div', isOriginal ? 'track track-original' : 'track'); row.style.setProperty('--track-color', color);
    const label = el('div'); label.append(el('div', 'track-name', track.name[0].toUpperCase() + track.name.slice(1)),
      el('div', 'track-detail', `${track.buffer.numberOfChannels === 1 ? 'MONO' : 'STEREO'} · ${time(track.buffer.duration)}`));
    const actions = el('div', 'track-actions');
    const guitarMode = activeProject()?.separation?.lead_rhythm_split?.guitar;
    if (!isOriginal && stemName === 'guitar' && !['muted', 'grouped-reference'].includes(guitarMode)) {
      const split = el('button', 'split-guitar');
      split.type = 'button'; split.title = t('audio.splitGuitarTitle');
      split.setAttribute('aria-label', t('audio.splitGuitarTitle'));
      split.dataset.splitGuitar = ''; split.disabled = jobPending(projectJob(store.selected));
      split.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12h5c4 0 3-7 7-7h4M9 12c4 0 3 7 7 7h4M17 2l3 3-3 3M17 16l3 3-3 3"/></svg>';
      const projectId = store.selected;
      split.onclick = () => { player.pause(); openSplitDialog(projectId, track); };
      actions.append(split);
    }
    const ambience = el('button', 'btn btn-ghost btn-sm', t('dereverb.action'));
    ambience.type = 'button';
    ambience.dataset.dereverb = '';
    ambience.disabled = jobPending(projectJob(store.selected));
    ambience.onclick = () => { player.pause(); openDereverb(activeProject(), track); };
    actions.append(ambience);
    if (!isOriginal && stemName === 'drums') {
      const split = el('button', 'btn btn-ghost btn-sm', t('drums.action'));
      split.type = 'button'; split.dataset.splitDrums = '';
      split.disabled = jobPending(projectJob(store.selected));
      const projectId = store.selected;
      split.onclick = () => {
        player.pause();
        const dialog = el('dialog', 'dialog');
        const title = el('h2', '', t('drums.action'));
        title.id = 'drum-dialog-title'; dialog.setAttribute('aria-labelledby', title.id);
        const body = el('p', '', t('drums.description'));
        const {label, select} = deviceSelect('devices.drums');
        const errorText = el('p'); errorText.setAttribute('role', 'alert');
        const cancel = el('button', 'btn btn-ghost', t('drums.cancel'));
        const submit = el('button', 'btn btn-primary', t('drums.start'));
        cancel.type = submit.type = 'button';
        cancel.onclick = () => dialog.close();
        submit.onclick = async () => {
          submit.disabled = true;
          try {
            await api(`${projectUrl(projectId)}/split-drums`, {root: store.state.root, device: select.value});
            dialog.close(); await nav.refresh();
          } catch (error) { errorText.textContent = error.message; submit.disabled = false; }
        };
        const content = el('div', 'dialog-body');
        content.append(title, body, label, errorText, cancel, submit); dialog.append(content);
        dialog.addEventListener('close', () => dialog.remove(), {once: true});
        document.body.append(dialog); dialog.showModal();
      };
      actions.append(split);
    }
    label.append(actions);
    const wave = el('div', 'wave-wrap'); const canvas = el('canvas'); canvas.setAttribute('aria-hidden', 'true');
    wave.append(canvas, el('span', 'playhead'));
    wave.onclick = event => {
      if (!player.duration) return;
      const box = wave.getBoundingClientRect();
      player.seek(Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * player.duration).catch(e => notice(e.message, 'error'));
    };
    const controls = el('div', 'track-controls');
    for (const [key, text] of [['muted', 'M'], ['solo', 'S']]) {
      const button = el('button', '', text);
      button.setAttribute('aria-label', t(key === 'muted' ? 'audio.muteLabel' : 'audio.soloLabel', {name: track.name}));
      button.setAttribute('aria-pressed', String(track[key]));
      button.onclick = () => { track[key] = !track[key]; player.updateMix(); syncTrackControls(); };
      button.dataset.control = key; controls.append(button);
    }
    for (const [channel, text] of [['left', 'L'], ['right', 'R']]) {
      const button = el('button', '', text);
      button.type = 'button';
      button.dataset.channel = channel;
      button.title = t(`audio.${channel}Label`, {name: track.name});
      button.setAttribute('aria-label', button.title);
      button.disabled = track.buffer.numberOfChannels < 2;
      button.onclick = () => {
        track.channel = track.channel === channel ? 'stereo' : channel;
        player.updateMix();
        syncTrackControls();
      };
      controls.append(button);
    }
    const range = el('input'); range.type = 'range'; range.min = 0; range.max = 1.25; range.step = .01; range.value = track.volume;
    range.setAttribute('aria-label', t('audio.volumeLabel', {name: track.name}));
    const value = el('span', 'volume-value');
    const showVolume = () => {
      value.textContent = `${Math.round(track.volume * 100)}%`;
      range.setAttribute('aria-valuetext', value.textContent);
    };
    showVolume();
    range.oninput = () => { track.volume = Number(range.value); showVolume(); player.updateMix(); };
    controls.append(range, value); row.append(label, wave, controls); rows.append(row);
    waves.push({canvas, track, color});
  }
  $('tracks').replaceChildren(rows);
  syncTrackControls();
  const widths = waves.map(({canvas}) => canvas.clientWidth);
  waves.forEach(({canvas, track, color}, i) => drawWave(canvas, track.buffer, color, {
    offset: track.offset || 0, bufferOffset: track.bufferOffset || 0, timeline: player.duration, width: widths[i],
  }));
}
export function syncTrackControls() {
  [...$('tracks').children].forEach((row, i) => {
    const track = player.tracks[i];
    row.classList.toggle('muted', player.trackGain(track) === 0);
    row.querySelector('[data-control=muted]').setAttribute('aria-pressed', String(track.muted));
    row.querySelector('[data-control=solo]').setAttribute('aria-pressed', String(track.solo));
    for (const button of row.querySelectorAll('[data-channel]')) {
      button.setAttribute('aria-pressed', String(track.channel === button.dataset.channel));
    }
  });
}
onLangChange(() => {
  if (!player.tracks.length) return;
  for (const track of player.tracks) track.name = track.file === ORIGINAL_FILE ? t('track.original') : stemLabel(track.file, track.name);
  renderTracks();
});
export function animate() {
  const position = player.position();
  $('elapsed').textContent = time(position);
  if (document.activeElement !== $('seek')) $('seek').value = position;
  $('play').dataset.state = player.starting ? 'starting' : player.playing ? 'playing' : 'paused';
  $('play').setAttribute('aria-label', player.starting ? t('audio.cancelPlaybackStart') : player.playing ? t('audio.pause') : t('audio.play'));
  document.querySelectorAll('.playhead').forEach(p => p.style.left = `${player.duration ? position / player.duration * 100 : 0}%`);
  requestAnimationFrame(animate);
}
