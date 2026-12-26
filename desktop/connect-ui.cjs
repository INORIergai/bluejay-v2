const input=document.querySelector('input');
const statusLine=document.querySelector('p');
input.oninput=()=>{statusLine.textContent=/^http:/i.test(input.value)
  ?'HTTP 无加密保护，密码、令牌和文件可能被他人读取。建议使用 HTTPS。':'';};
document.querySelector('form').onsubmit=async e=>{
  e.preventDefault();
  const button=document.querySelector('button');
  button.disabled=true;
  try {statusLine.textContent=await window.agentAPI.connect(input.value);}
  catch {statusLine.textContent='连接失败，请核对地址和证书。';}
  finally {button.disabled=false;}
};
