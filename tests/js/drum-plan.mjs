import assert from 'node:assert/strict';
import {createPlan,setDrumSplit,setSplit,setGrouped,setEnabled,describePlan,toRequest,fromRequest,clone,steps,storedRequest} from '../../app/unweave/web/js/features/plan-model.js';
let p=createPlan();
assert.equal(toRequest(p).split_drums,undefined);
setDrumSplit(p,true);
let r=toRequest(p);
assert.equal(r.split_drums,true);
assert(!r.stems.includes('drums'));
assert(r.stems.includes('kick'));
assert.equal(describePlan(p).files,11);
assert.deepEqual(toRequest(fromRequest(r)),r);
assert.equal(describePlan(p).passes,2);
assert(steps(p).some(s=>s.id==='drums'));
setSplit(p,true);
assert.equal(describePlan(p).passes,3);
assert.equal(describePlan(p).files,12);
assert(!toRequest(p).stems.includes('guitar'));
assert.deepEqual(toRequest(fromRequest(toRequest(p))),toRequest(p));
setGrouped(p,'snare',true);
assert(toRequest(p).group.includes('snare'));
assert(!toRequest(p).stems.includes('snare'));
assert.deepEqual(toRequest(clone(p)),toRequest(p));
setGrouped(p,'drums',true);
assert.equal(p.splitDrums,false);
assert(!p.grouped.has('snare'));
setGrouped(p,'drums',false);
setDrumSplit(p,true);
setEnabled(p,'drums',false);
assert.equal(p.splitDrums,false);
p=createPlan({enabled:['drums'],splitDrums:true});
for(const name of ['kick','snare','toms','hh','ride','crash'])setGrouped(p,name,true);
assert.deepEqual(toRequest(p),{stems:[],group:['kick','snare','toms','hh','ride','crash'],split:false,split_drums:true});
assert.deepEqual(toRequest(fromRequest(toRequest(p))),toRequest(p));

const saved = storedRequest({stems:['other'], group:['kick','snare','toms','hh','ride','crash'], drum_split:{model:'DrumSep'}});
assert.deepEqual(toRequest(fromRequest(saved)),toRequest(p));
assert(!toRequest(fromRequest(saved)).group.includes('other'));
const emptyGroupSaved = storedRequest({stems:['kick','snare','toms','hh','ride','crash'],group:[],drum_split:{}});
assert.equal(toRequest(fromRequest(emptyGroupSaved)).split_drums,true);
const devicePlan = createPlan({split: true, splitDrums: true});
assert.deepEqual(devicePlan.devices, {separation: 'auto', guitar: 'auto', drums: 'auto', dereverb: 'auto'});
devicePlan.devices.guitar = 'cuda';
devicePlan.devices.drums = 'cpu';
assert.deepEqual(fromRequest(toRequest(devicePlan)).devices, devicePlan.devices);
assert.deepEqual(fromRequest(storedRequest({stems: toRequest(devicePlan).stems,
  drum_split: {}, lead_rhythm_split: {}, devices: devicePlan.devices})).devices, devicePlan.devices);

assert.equal(storedRequest({stems: ['vocals', 'instrumental'], devices: {separation: 'cuda'}}), null);

const vocalPlan = createPlan({enabled: ['vocals'], dereverb: 'sucial', devices: {dereverb: 'cuda'}});
assert.equal(describePlan(vocalPlan).passes, 2);
assert.deepEqual(toRequest(vocalPlan).stems, ['vocals']);
assert.equal(toRequest(vocalPlan).dereverb, 'sucial');
assert.equal(fromRequest(toRequest(vocalPlan)).devices.dereverb, 'cuda');
assert.equal(storedRequest({stems: ['vocals', 'vocals-dry', 'vocals-ambience'],
  vocal_dereverb: {model: 'sucial'}}).dereverb, 'sucial');
assert.equal(createPlan({enabled: ['vocals'], grouped: ['vocals'], dereverb: 'sucial'}).dereverb, '');

const guitarPlan = createPlan({enabled: ['guitar'], split: true});
assert.equal(toRequest(guitarPlan).separation_model, undefined);
assert.equal(toRequest(guitarPlan).guitar_model, undefined);
guitarPlan.separationModel = 'sw';
guitarPlan.guitarModel = 'drypaint';
const guitarRequest = toRequest(guitarPlan);
assert.deepEqual(guitarRequest.stems, ['lead', 'rhythm']);
assert.equal(guitarRequest.separation_model, 'sw');
assert.equal(guitarRequest.guitar_model, 'drypaint');
assert.deepEqual(toRequest(fromRequest(guitarRequest)), guitarRequest);
const restoredGuitar = storedRequest({stems: ['lead', 'rhythm'], separation_model: 'sw',
  lead_rhythm_split: {model: 'drypaint'}});
assert.deepEqual(toRequest(fromRequest(restoredGuitar)), guitarRequest);
setSplit(guitarPlan, false);
assert.equal(toRequest(guitarPlan).guitar_model, undefined);
assert.equal(toRequest(guitarPlan).separation_model, 'sw');

console.log('Drum, vocal and guitar plan model tests passed');
