import {$, time, notice} from '../core/core.js';
import {store} from '../core/store.js';
import {player, renderTracks, syncTrackControls} from './audio.js';
import {t} from '../core/i18n.js';
/* ---------- transport ---------- */
$('play').onclick = () => player.playing || player.starting ? player.pause() : player.play().catch(e => notice(e.message, 'error'));
$('restart').onclick = () => player.seek(0).catch(e => notice(e.message, 'error'));
$('seek').oninput = () => { $('elapsed').textContent = time(Number($('seek').value)); };
$('seek').onchange = () => player.seek(Number($('seek').value)).catch(e => notice(e.message, 'error'));
$('master-volume').oninput = () => player.setVolume(Number($('master-volume').value));
function showSpeed() {
  const percent = Number($('playback-speed').value);
  $('speed-value').textContent = `${percent}%`;
  $('playback-speed').setAttribute('aria-valuetext', t('transport.speedPercent', {percent}));
}
$('playback-speed').oninput = showSpeed;
$('playback-speed').onchange = () => {
  showSpeed();
  player.setPlaybackRate(Number($('playback-speed').value) / 100).catch(e => notice(e.message, 'error'));
};
$('reset-speed').onclick = () => {
  $('playback-speed').value = 100; showSpeed();
  player.setPlaybackRate(1).catch(e => notice(e.message, 'error'));
};
$('reset-mix').onclick = () => {
  for (const track of player.tracks) {
    Object.assign(track, {muted: track.defaultMuted, solo: false, volume: 1, channel: 'stereo'});
  }
  player.updateMix();
  renderTracks();
};
document.addEventListener('keydown', event => {
  if (store.view !== 'song' || event.code !== 'Space' || $('transport').hidden || $('play').disabled
      || event.isComposing || event.ctrlKey || event.altKey || event.metaKey
      || document.querySelector('dialog[open]')) return;
  const target = event.target;
  if (target.isContentEditable || target.closest?.('textarea, input:not([type=range]):not([type=checkbox]):not([type=radio]):not([type=button])')) return;
  // Consume Space even on a focused mixer control, including repeated keydowns.
  event.preventDefault();
  if (!event.repeat) $('play').click();
});
window.addEventListener('resize', () => { if (player.tracks.length) { renderTracks(); syncTrackControls(); } });

