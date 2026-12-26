'use strict';
// Only the authenticated Bluejay model and MCP gateway share this HTTP port.
// Landlock independently enforces TCP port restrictions for the whole process.
const net = require('node:net');
const gateway = new URL(process.env.STAFFDECK_MODEL_BASE_URL);
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const normalized = Array.isArray(args[0]) ? args[0] : args;
  const input = normalized[0];
  const options = input && typeof input === 'object' ? input : {port:input,host:normalized[1]};
  if (options.path || options.host !== '127.0.0.1' || Number(options.port) !== Number(gateway.port))
    throw new Error('Worker connection outside the local gateway');
  return Reflect.apply(connect, this, args);
};
