'use strict';
/**
 * Node --require preload of the frontend front door: appends the TCP peer this process actually saw to
 * `x-forwarded-for` on every HTTP request and upgrade, before Next or anything else reads the headers.
 *
 * Why: the front door is the first process that sees the real connection, yet Next fills `x-forwarded-for` only when
 * it is missing and passes a visitor-written value on untouched. The backend trusts the loopback front door and takes
 * the right-most hop it was not told about as the source, so a device on the LAN could write `127.0.0.1` there and be
 * read as this machine. With the real peer appended, the last hop of the chain is one the visitor cannot write.
 *
 * It states a fact and judges nothing: no configuration, no local-versus-LAN distinction (the backend decides what a
 * source means, see app/remote_access/trust_zone.py). It never replaces the incoming value, because tunnels and
 * proxies on this machine carry their visitor's address in it.
 *
 * Loaded with `--require` on the command line: both launchers strip NODE_OPTIONS from the frontend's environment.
 */
const http = require('http');

const PATCHED = Symbol.for('myrm.frontDoorPeerHook');
// Node reports an IPv4 peer of a dual-stack listener as `::ffff:a.b.c.d`; the backend compares plain addresses.
const MAPPED_IPV4 = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/i;

function appendPeer(req) {
  const raw = req.socket && req.socket.remoteAddress;
  if (!raw) {
    return;
  }
  const mapped = MAPPED_IPV4.exec(raw);
  const peer = mapped ? mapped[1] : raw;
  const incoming = req.headers['x-forwarded-for'];
  req.headers['x-forwarded-for'] = incoming ? `${incoming}, ${peer}` : peer;
}

// A second copy of this file in the same process must not append the peer a second time: the chain would then end
// in two equal hops.
if (!http.Server.prototype[PATCHED]) {
  const emit = http.Server.prototype.emit;
  http.Server.prototype.emit = function emitWithPeer(event, ...args) {
    if (event === 'request' || event === 'upgrade') {
      appendPeer(args[0]);
    }
    return emit.call(this, event, ...args);
  };
  Object.defineProperty(http.Server.prototype, PATCHED, { value: true });
}
