// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('../../../client/mattermost/channels/node_modules/jsdom');

test('submission is single-flight, preserves posted fields, and unlocks after Back', () => {
    const dom = new JSDOM(`<form data-busy-label="Working"><input name="csrf" value="test"><input name="code" value="123456"><button type="submit">Continue</button></form>`, {runScripts: 'outside-only'});
    const {window} = dom;
    window.eval(fs.readFileSync(__dirname + '/../guduu_node_identity/static/language.js', 'utf8'));
    const form = window.document.querySelector('form');
    const button = form.querySelector('button');
    const submit = () => form.dispatchEvent(new window.Event('submit', {cancelable: true}));
    assert.equal(submit(), true);
    assert.equal(button.disabled, true);
    assert.equal(button.textContent, 'Working');
    assert.equal(form.getAttribute('aria-busy'), 'true');
    assert.equal(new window.FormData(form).get('code'), '123456');
    assert.equal(new window.FormData(form).get('csrf'), 'test');
    assert.equal(submit(), false);
    window.dispatchEvent(new window.Event('pageshow'));
    assert.equal(button.disabled, false);
    assert.equal(button.textContent, 'Continue');
    assert.equal(submit(), true);
    window.close();
});
