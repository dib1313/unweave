import {el, api, notice, projectUrl} from '../core/core.js';
import {store, nav} from '../core/store.js';
import {t} from '../core/i18n.js';
import {deviceSelect} from './device.js';

export function dereverbSelect(selected = '', optional = false) {
  const models = store.state.dereverb?.models || [];
  const row = el('div', 'dereverb-model-row');
  const label = el('label', 'model-device');
  const select = el('select');
  const star = el('button', 'btn btn-ghost btn-sm dereverb-favorite');
  star.type = 'button';
  if (optional) select.append(new Option(t('dereverb.off'), ''));
  const options = models.map(model => {
    const name = model.mono ? `${model.label} · ${t('dereverb.mono')}` : model.label;
    const option = new Option(name, model.id);
    select.append(option);
    return {option, name};
  });
  select.value = models.some(model => model.id === selected)
    ? selected : (optional ? '' : models[0]?.id || '');

  let saving = false;
  function updateStar() {
    const favorite = store.state.dereverb?.favorite;
    for (const {option, name} of options) {
      option.text = option.value === favorite ? `★ ${name}` : name;
    }
    const favored = Boolean(select.value && select.value === favorite);
    star.textContent = favored ? '★' : '☆';
    star.title = t(favored ? 'dereverb.favoriteRemove' : 'dereverb.favoriteAdd');
    star.setAttribute('aria-label', star.title);
    star.setAttribute('aria-pressed', String(favored));
    star.disabled = saving || !select.value;
  }
  select.addEventListener('change', updateStar);
  star.onclick = async () => {
    saving = star.disabled = true;
    try {
      const {favorite} = await api('/api/settings/dereverb-favorite', {
        model: select.value === store.state.dereverb.favorite ? null : select.value,
      });
      store.state.dereverb.favorite = favorite;
    } catch (error) {
      notice(error.message, 'error');
    } finally {
      saving = false;
      updateStar();
    }
  };
  updateStar();
  label.append(el('span', '', t(optional ? 'dereverb.model' : 'dereverb.trackModel')), select);
  row.append(label, star);
  return {row, select, models};
}

export function openDereverb(project, track) {
  if (!project) return;
  const dialog = el('dialog', 'dialog');
  const title = el('h2', '', t('dereverb.trackTitle', {name: track.name}));
  title.id = 'dereverb-title';
  dialog.setAttribute('aria-labelledby', title.id);
  const previous = project.dereverb_tracks?.[track.file];
  const model = dereverbSelect(store.state.dereverb?.favorite || previous?.active);
  const device = deviceSelect('dereverb.device');
  const monoHint = el('p', '', t('dereverb.monoHint'));
  const errorText = el('p');
  errorText.setAttribute('role', 'alert');
  const cancel = el('button', 'btn btn-ghost', t('drums.cancel'));
  const load = el('button', 'btn btn-primary', t('dereverb.load'));
  const submit = el('button', 'btn btn-primary', t('dereverb.start'));
  const saved = new Set(previous?.models);
  cancel.onclick = () => dialog.close();

  function updateActions() {
    const available = saved.has(model.select.value);
    load.hidden = !available;
    submit.textContent = t(available ? 'dereverb.rerun' : 'dereverb.start');
    submit.classList.toggle('btn-primary', !available);
    submit.classList.toggle('btn-ghost', available);
    monoHint.hidden = !model.models.find(entry => entry.id === model.select.value)?.mono;
  }
  async function run(useSaved) {
    load.disabled = submit.disabled = model.select.disabled = true;
    errorText.textContent = '';
    try {
      const action = useSaved ? 'dereverb/load' : 'dereverb';
      await api(`${projectUrl(project.id)}/${action}`, {
        root: store.state.root, track: track.file, model: model.select.value, ...(!useSaved ? {device: device.select.value} : {}),
      });
      dialog.close();
      await nav.refresh();
    } catch (error) {
      errorText.textContent = error.message;
      load.disabled = submit.disabled = model.select.disabled = false;
    }
  }
  model.select.addEventListener('change', updateActions);
  load.onclick = () => run(true);
  submit.onclick = () => run(false);
  updateActions();
  const content = el('div', 'dialog-body');
  content.append(title, el('p', '', t('dereverb.description')), model.row, monoHint, device.label,
    errorText, cancel, load, submit);
  dialog.append(content);
  dialog.addEventListener('close', () => dialog.remove(), {once: true});
  document.body.append(dialog);
  dialog.showModal();
}
