// SPDX-License-Identifier: GPL-3.0-or-later
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function manager(channel = {}) {
    const elements = {};
    const document = {
        addEventListener() {},
        getElementById(id) {
            return elements[id] ??= { style: {}, reset() {} };
        },
    };
    const ctx = vm.createContext({ document, setTimeout, clearTimeout, console });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../root/usr/local/filament-ui/html/script.js'), 'utf8'), ctx);
    ctx.slot = {
        channel: 1, uid: [], spool_id: null, filament_exists: true,
        filament: { type: 'PLA', subtype: 'Silk', brand: 'eSun', first_color: 'EF7AA4' },
        ...channel,
    };
    ctx.run = code => vm.runInContext(code, ctx);
    ctx.run('channelsData = [slot]; wsReady = true;');
    return ctx;
}

test('Create uses the untagged channel and omits tag storage', () => {
    const ui = manager();
    assert.equal(ui.canCreateSpool(ui.slot), true);
    ui.applyCreateSpoolDefaults = data => { ui.defaults = data; };
    ui.prepareCreateSpoolForm(1);
    const { type, variant, vendor, color } = ui.defaults;
    assert.deepEqual([type, variant, vendor, color], ['PLA', 'Silk', 'eSun', 'EF7AA4']);
    const payload = ui.buildSpoolPayload(7, { uid: '', net_weight: '750' });
    assert.deepEqual(JSON.parse(JSON.stringify(payload)), {
        filament_id: 7, initial_weight: 750, remaining_weight: 750,
    });
});

test('blank and encoded tags still work, assigned slots stay protected', () => {
    const ui = manager({ uid: [1, 2, 3, 4] });
    assert.equal(ui.canCreateSpool(ui.slot), true);
    assert.equal(ui.buildSpoolPayload(7, { uid: '01020304', net_weight: 500 }).extra.card_uids, '"01020304"');
    ui.slot.spool_id = 60;
    assert.equal(ui.canCreateSpool(ui.slot), false);
    assert.equal(ui.canCreateSpool(undefined), false);
});

test('read tags never sends a reset, but Reset still clears', async () => {
    const ui = manager({ spool_id: 60 });
    const commands = [];
    ui.showStatus = () => {};
    ui.sendGcode = async text => commands.push(...text.split('\n'));
    await ui.refreshSingleChannel(1);
    await ui.refreshAllChannels();
    assert.deepEqual(commands, [1, 0, 1, 2, 3].map(n => 'FILAMENT_DT_UPDATE CHANNEL=' + n));
    await ui.resetChannel(1);
    assert.equal(commands.at(-1), 'FILAMENT_DT_CLEAR CHANNEL=1');
});

test('printer edits retain the spool and require consent before changing identity', async () => {
    const ui = manager({ spool_id: 60 });
    const sent = [];
    ui.sendGcode = async text => sent.push(text);
    const edit = { vendor: 'eSun', type: 'PLA', variant: 'Silk', color: 'EF7AA4' };
    const save = () => ui.sendFilamentEdit(ui.slot, edit, ['SET_PRINT_FILAMENT_CONFIG', 'CONFIG_EXTRUDER=1', 'FORCE=1']);
    ui.requestConfirmation = async () => false;
    assert.equal(await save(), true);
    assert.match(sent[0], /FILAMENT_SPOOL_ID=60\b/);
    assert.match(sent[0], /EXPECTED_SPOOL_ID=60\b/);
    edit.type = 'PLA+';
    assert.equal(await save(), false);
    assert.equal(sent.length, 1);
    ui.requestConfirmation = async () => true;
    assert.equal(await save(), true);
    assert.match(sent[1], /FILAMENT_SPOOL_ID=60\b/);
    ui.requestConfirmation = async () => { ui.run('channelsData = [{...slot, spool_id: 62}]'); return true; };
    await assert.rejects(save(), /changed/i);
    assert.equal(sent.length, 2);
});

test('a failed tagless assignment cannot create a second spool on retry', async () => {
    const ui = manager();
    ui.run('spoolmanTagApi = true');
    ui.applyCreateSpoolDefaults = ui.showStatus = ui.closeModal = () => {};
    ui.prepareCreateSpoolForm(1);
    ui.FormData = class extends Map {
        constructor() {
            super(Object.entries({name: 'Silk Pink', material: 'PLA', vendor: 'eSun',
                variant: 'Silk', color: 'EF7AA4', diameter: 1.75, density: 1.24, net_weight: 750}));
        }
    };
    const requests = [];
    ui.fetchSpoolmanList = async path => path === '/v1/filament' ? [
        {id: 7, material: 'PLA', vendor: {name:'eSun'}, extra: {variant:'"Silk"'}, color_hex: 'EF7AA4'},
    ] : [];
    ui.spoolmanRequest = async (method, path, options) => {
        requests.push([method, path, options.body]);
        return {id: 61};
    };
    ui.sendGcode = async () => { throw new Error('Request timeout'); };
    const submit = () => ui.handleCreateSpool({preventDefault() {}, currentTarget:{reportValidity:()=>true}});
    await submit();
    await submit();
    assert.deepEqual(requests.map(r => r[1]), ['/v1/spool']);
    assert.equal(requests[0][2].filament_id, 7);
    assert.equal(requests[0][2].extra, undefined);
    assert.match(ui.document.getElementById('create-spool-notice').textContent, /61/);
});

test('User Filament form sends the current spool ID on a confirmed PLA+ to PLA correction', async () => {
    const ui = manager({spool_id:60, filament:{brand:'eSun',type:'PLA+',first_color:'EF7AA4'}});
    const sent = [];
    ui.FormData = class extends Map {
        constructor() { super(Object.entries({channel: '1', type: 'PLA', brand:'eSun', subtype:''})); }
    };
    ui.showStatus = ui.closeModal = () => {};
    ui.sendGcode = async text => sent.push(text);
    ui.run('colorSlotState[0].enabled = true; hsvToHex = () => "EF7AA4";');
    ui.requestConfirmation = async () => true;
    await ui.handleOverwriteFilament({preventDefault(){}, target:{editingChannel:ui.slot}});
    assert.equal(sent.length, 1);
    assert.match(sent[0], /FILAMENT_SPOOL_ID=60\b/);
});
