import {el} from '../core/core.js';
import {t} from '../core/i18n.js';
import {DEVICE_MODES} from './plan-model.js';

export function deviceSelect(title, selected = 'auto') {
  const label = el('label', 'model-device');
  const select = el('select');
  for (const mode of DEVICE_MODES) {
    const option = el('option', '', t(`devices.${mode}`));
    option.value = mode;
    select.append(option);
  }
  select.value = selected;
  label.append(el('span', '', t(title)), select);
  return {label, select};
}
