// @vitest-environment node
import { spawn, spawnSync, type ChildProcess } from 'child_process';
import fs from 'fs';
import http from 'http';
import os from 'os';
import path from 'path';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const HOOK = path.resolve(__dirname, '..', 'front-door-peer-hook.cjs');

// A front door in miniature: a plain Node HTTP server that reports the chain its handlers see, on requests and upgrades.
const FRONT_DOOR = `
  const server = require('http').createServer((req, res) => {
    res.end(JSON.stringify({ chain: req.headers['x-forwarded-for'] ?? null }));
  });
  server.on('upgrade', (req, socket) => {
    socket.end(
      'HTTP/1.1 101 Switching Protocols\\r\\nconnection: upgrade\\r\\nupgrade: websocket\\r\\n' +
        'x-seen-chain: ' + (req.headers['x-forwarded-for'] ?? '') + '\\r\\n\\r\\n',
    );
  });
  server.listen(0, () => console.log('ready ' + server.address().port));
`;

// Emits one `request` per peer straight through the patched server, the way Node does for a parsed request.
const EMIT_PEERS = `
  const server = new (require('http').Server)();
  const seen = [];
  server.on('request', (req) => seen.push(req.headers['x-forwarded-for'] ?? null));
  server.on('close', () => seen.push('closed'));
  for (const remoteAddress of JSON.parse(process.argv[1])) {
    server.emit('request', { headers: {}, socket: { remoteAddress } }, {});
  }
  server.emit('close');
  console.log(JSON.stringify(seen));
`;

function emitPeers(peers: Array<string | null>, preloads: string[] = [HOOK]): Array<string | null> {
  const flags = preloads.flatMap((file) => ['--require', file]);
  const run = spawnSync(process.execPath, [...flags, '-e', EMIT_PEERS, JSON.stringify(peers)], { encoding: 'utf8' });
  expect(run.status, run.stderr).toBe(0);
  return JSON.parse(run.stdout);
}

let frontDoor: ChildProcess;
let port: number;

beforeAll(async () => {
  frontDoor = spawn(process.execPath, ['--require', HOOK, '-e', FRONT_DOOR], { stdio: ['ignore', 'pipe', 'inherit'] });
  port = await new Promise<number>((resolve, reject) => {
    frontDoor.once('error', reject);
    frontDoor.stdout?.once('data', (chunk: Buffer) => resolve(Number(String(chunk).trim().split(' ')[1])));
  });
});

afterAll(() => {
  frontDoor.kill('SIGKILL');
});

function chainSeenBy(headers: Record<string, string>): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, headers }, (res) => {
      let body = '';
      res.on('data', (chunk) => (body += chunk));
      res.on('end', () => resolve((JSON.parse(body) as { chain: string | null }).chain));
    });
    req.on('error', reject).end();
  });
}

function chainSeenByUpgrade(headers: Record<string, string>): Promise<string> {
  return new Promise((resolve, reject) => {
    const req = http.request({
      host: '127.0.0.1',
      port,
      headers: { connection: 'Upgrade', upgrade: 'websocket', ...headers },
    });
    req.on('upgrade', (res, socket) => {
      socket.destroy();
      resolve(String(res.headers['x-seen-chain']));
    });
    req.on('error', reject).end();
  });
}

describe('front door peer hook, on real connections', () => {
  it('states the peer when the visitor sent no chain', async () => {
    expect(await chainSeenBy({})).toBe('127.0.0.1');
  });

  it('keeps what the visitor sent first and appends the peer after it', async () => {
    expect(await chainSeenBy({ 'x-forwarded-for': '127.0.0.1' })).toBe('127.0.0.1, 127.0.0.1');
    expect(await chainSeenBy({ 'x-forwarded-for': '203.0.113.7' })).toBe('203.0.113.7, 127.0.0.1');
    expect(await chainSeenBy({ 'x-forwarded-for': '203.0.113.7, 10.0.0.9' })).toBe('203.0.113.7, 10.0.0.9, 127.0.0.1');
  });

  it('treats an empty chain as no chain', async () => {
    expect(await chainSeenBy({ 'x-forwarded-for': '' })).toBe('127.0.0.1');
  });

  it('does the same for a WebSocket upgrade', async () => {
    expect(await chainSeenByUpgrade({})).toBe('127.0.0.1');
    expect(await chainSeenByUpgrade({ 'x-forwarded-for': '203.0.113.7' })).toBe('203.0.113.7, 127.0.0.1');
  });
});

describe('front door peer hook, on the address Node reports', () => {
  it('writes an IPv4 peer of a dual-stack listener as a plain IPv4 address and leaves other spellings alone', () => {
    expect(emitPeers(['::ffff:10.0.0.5', '10.0.0.5', '::1', 'fd7a:115c:a1e0::1', '::ffff:192.168.1.20'])).toEqual([
      '10.0.0.5',
      '10.0.0.5',
      '::1',
      'fd7a:115c:a1e0::1',
      '192.168.1.20',
      'closed',
    ]);
  });

  it('states nothing for a connection that has no peer any more, and passes other events through', () => {
    expect(emitPeers([null])).toEqual([null, 'closed']);
  });

  it('appends the peer once even when a second copy of the hook is loaded in the same process', () => {
    const copyDir = fs.mkdtempSync(path.join(os.tmpdir(), 'peer-hook-'));
    const copy = path.join(copyDir, 'copy.cjs');
    try {
      fs.copyFileSync(HOOK, copy);
      expect(emitPeers(['10.0.0.9'], [HOOK, copy])).toEqual(['10.0.0.9', 'closed']);
    } finally {
      fs.rmSync(copyDir, { recursive: true, force: true });
    }
  });
});
