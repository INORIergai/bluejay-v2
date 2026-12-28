const {lookup} = require('node:dns').promises;
const {isIP} = require('node:net');

function internal(address) {
  if (isIP(address)===4) return /^(?:10\.|127\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(address);
  return isIP(address)===6 && (address==='::1' || /^(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):/i.test(address));
}

async function endpoint(value, {idp=false, resolve=lookup}={}) {
  const invalid = '请使用内网主机名和端口，地址不得包含凭证、查询或其他路径';
  if (typeof value!=='string' || !/^https?:\/\/[^\\?#@\s/]+(?:\/(?:chat\/?)?)?$/i.test(value.trim()))
    throw Error(invalid);
  const u = new URL(value.trim());
  if (idp && u.protocol!=='https:') throw Error('身份服务必须使用 HTTPS');
  const host = u.hostname.replace(/^\[|\]$/g,'');
  if (u.protocol==='http:' && !u.port && !/:80(?:\/|$)/.test(value.trim()))
    throw Error('HTTP 地址必须明确指定端口');
  const list = isIP(host) ? [{address:host}] : await resolve(host,{all:true});
  if (!list.length || !list.every(item=>internal(item.address))) throw Error('仅允许内网服务器');
  return u.origin;
}

module.exports={endpoint};
