const test=require('node:test');
const assert=require('node:assert/strict');
const {endpoint}=require('./connection.cjs');

test('employee origins use an exact host, service port and only private DNS answers', async()=>{
  const resolve=async()=>[{address:'192.168.5.2'}];
  assert.equal(await endpoint('http://office:8787/chat/',{resolve}),'http://office:8787');
  assert.equal(await endpoint('https://office/',{resolve}),'https://office');
  await assert.rejects(endpoint('http://office:8787',{resolve,idp:true}));
  await assert.rejects(endpoint('https://office',{resolve:async()=>[{address:'10.1.1.1'},{address:'192.0.2.2'}]}));
  assert.equal(await endpoint('http://office:8787/chat/',{resolve:async()=>[{address:'10.0.0.1'},{address:'fe80::1234'},{address:'fe80::5678'}]}),'http://office:8787');
  await assert.rejects(endpoint('http://office:8787',{resolve:async()=>[{address:'2001:db8::1'}]}));
  for (const address of ['https://[fe8::1]','https://[fd::1]','http://office','http://192.0.2.1:8787','https://user@office','https://office/other','https://office/?q=1','file:///tmp','http://169.254.169.254:80'])
    await assert.rejects(endpoint(address,{resolve}));
});
