#!/usr/bin/env node
/*
 * End-to-end headless test:
 *   1. start bridge_server.py on a test port with a test token
 *   2. copy the addon into test/test_project and run Godot headless
 *      (GODOT_BIN env, default "godot")
 *   3. drive tools over HTTP /rpc: ping, get_scene_tree, add_node,
 *      set_property, get_property, connect_signal, save_scene, delete_node
 *   4. assert results and the saved .tscn contents
 */
'use strict';
const { spawn, execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const PROJ = path.join(__dirname, 'test_project');
const PORT = 18765;
const TOKEN = 'test-token-123';
const BASE = `http://127.0.0.1:${PORT}`;
const GODOT = process.env.GODOT_BIN || 'godot';

let failures = 0;
function check(name, cond, extra) {
  console.log((cond ? 'PASS' : 'FAIL') + ' ' + name + (extra ? ' :: ' + extra : ''));
  if (!cond) failures++;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function rpc(method, params, token = TOKEN) {
  const res = await fetch(BASE + '/rpc', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params: params || {} }),
  });
  return { status: res.status, body: await res.json() };
}

(async () => {
  // copy addon into the test project
  fs.rmSync(path.join(PROJ, 'addons'), { recursive: true, force: true });
  fs.cpSync(path.join(ROOT, 'addons'), path.join(PROJ, 'addons'), { recursive: true });
  const savedPath = path.join(PROJ, 'saved_test.tscn');
  fs.rmSync(savedPath, { force: true });

  const server = spawn('python3', [path.join(ROOT, 'server', 'bridge_server.py')], {
    env: { ...process.env, BRIDGE_PORT: String(PORT), BRIDGE_TOKEN: TOKEN,
      BRIDGE_QUEUE_FILE: path.join(__dirname, '.tmp-queue.json') },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  server.stdout.on('data', (d) => process.stdout.write('[server] ' + d));
  server.stderr.on('data', (d) => process.stdout.write('[server!] ' + d));
  await sleep(600);

  const godot = spawn(GODOT, ['--headless', '--path', PROJ], {
    env: { ...process.env, BRIDGE_URL: `ws://127.0.0.1:${PORT}`, BRIDGE_TOKEN: TOKEN },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  godot.stdout.on('data', (d) => process.stdout.write('[godot] ' + d));
  godot.stderr.on('data', (d) => process.stdout.write('[godot!] ' + d));

  try {
    // wait for plugin connection
    let connected = false;
    for (let i = 0; i < 50 && !connected; i++) {
      await sleep(300);
      try {
        const h = await (await fetch(BASE + '/health')).json();
        connected = h.pluginConnected;
      } catch {}
    }
    check('plugin connected via WebSocket', connected);

    const bad = await rpc('ping', {}, 'wrong-token');
    check('bad token rejected with 401', bad.status === 401);

    const ping = await rpc('ping');
    check('ping', ping.body.result && ping.body.result.pong === true, JSON.stringify(ping.body.result));

    const tree0 = await rpc('get_scene_tree');
    check('get_scene_tree root Main', tree0.body.result.tree.name === 'Main');

    const add = await rpc('add_node', { parent_path: '.', type: 'Button', name: 'PlayButton',
      properties: { text: 'Play', position: { $type: 'Vector2', x: 40, y: 60 } } });
    check('add_node Button', add.body.result.path === 'PlayButton', JSON.stringify(add.body));

    const set = await rpc('set_property', { path: 'PlayButton', property: 'text', value: 'Start' });
    check('set_property text=Start', set.body.result.value === 'Start');

    const get = await rpc('get_property', { path: 'PlayButton', property: 'position' });
    check('get_property position Vector2', get.body.result.value.$type === 'Vector2' && get.body.result.value.x === 40,
      JSON.stringify(get.body.result.value));

    const conn = await rpc('connect_signal', { from_path: 'PlayButton', signal: 'pressed', to_path: '.', method: '_on_button_pressed' });
    check('connect_signal pressed->_on_button_pressed', conn.body.result.connected === true, JSON.stringify(conn.body));

    const save = await rpc('save_scene', { path: 'res://saved_test.tscn' });
    check('save_scene', save.body.result.saved === true, JSON.stringify(save.body));
    await sleep(300);
    const tscn = fs.existsSync(savedPath) ? fs.readFileSync(savedPath, 'utf8') : '';
    check('saved .tscn contains PlayButton', tscn.includes('PlayButton'));
    check('saved .tscn contains signal connection', tscn.includes('[connection signal="pressed"'));
    check('saved .tscn contains text Start', tscn.includes('Start'));

    const del = await rpc('delete_node', { path: 'PlayButton' });
    check('delete_node', del.body.result.deleted === 'PlayButton');
    const tree1 = await rpc('get_scene_tree');
    check('tree after delete has no PlayButton',
      !JSON.stringify(tree1.body.result.tree).includes('PlayButton'));

    const unknown = await rpc('no_such_tool');
    check('unknown tool returns error', !!(unknown.body.error && unknown.body.error.message.includes('unknown tool')));
  } finally {
    godot.kill('SIGTERM');
    server.kill('SIGTERM');
    await sleep(400);
  }
  console.log(failures === 0 ? 'ALL TESTS OK' : failures + ' FAILURES');
  process.exit(failures === 0 ? 0 : 1);
})().catch((err) => { console.error(err); process.exit(1); });
