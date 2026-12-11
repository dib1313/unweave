import {el, api, projectUrl} from '../core/core.js';
import {store, nav} from '../core/store.js';
import {t} from '../core/i18n.js';
import {deviceSelect} from './device.js';

export const DEREVERB_MODELS = {
  anvuew: 'Anvuew Less Aggressive',
  sucial: 'Sucial Dereverb-Echo Fused',
  mdx23c: 'MDX23C Dereverb',
};

export function dereverbSelect(selected = '', optional = false) {
  const label = el('label', 'model-device');
  const select = el('select');
  if (optional) select.append(new Option(t('dereverb.off'), ''));
  for (const [value, name] of Object.entries(DEREVERB_MODELS)) {
    select.append(new Option(name, value));
  }
  select.value = selected || (optional ? '' : 'anvuew');
  label.append(el('span', '', t('dereverb.model')), select);
  return {label, select};
}

export function openDereverb(project, selected) {
  const dialog = el('dialog', 'dialog');
  const title = el('h2', '', t('dereverb.action'));
  title.id = 'dereverb-title';
  dialog.setAttribute('aria-labelledby', title.id);
  const model = dereverbSelect(selected);
  const device = deviceSelect('devices.dereverb');
  const errorText = el('p');
  errorText.setAttribute('role', 'alert');
  const cancel = el('button', 'btn btn-ghost', t('drums.cancel'));
  const submit = el('button', 'btn btn-primary', t('drums.start'));
  cancel.onclick = () => dialog.close();
  submit.onclick = async () => {
    submit.disabled = true;
    errorText.textContent = '';
    try {
      await api(`${projectUrl(project)}/dereverb`, {
        root: store.state.root, model: model.select.value, device: device.select.value,
      });
      dialog.close();
      await nav.refresh();
    } catch (error) {
      errorText.textContent = error.message;
      submit.disabled = false;
    }
  };
  const content = el('div', 'dialog-body');
  content.append(title, el('p', '', t('dereverb.description')), model.label, device.label, errorText, cancel, submit);
  dialog.append(content);
  dialog.addEventListener('close', () => dialog.remove(), {once: true});
  document.body.append(dialog);
  dialog.showModal();
}
