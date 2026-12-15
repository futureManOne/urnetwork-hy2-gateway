'use strict';

const $ = id => document.getElementById(id);
const names = new Intl.DisplayNames(['zh-CN'], {type: 'region'});
let status = null;
let choices = [];
let selected = null;
let busy = false;
let useCode = false;

function credentialMode(code) {
  useCode = code;
  $('key').value = '';
  $('key').placeholder = code ? '一次性登录码' : 'urn_…';
  $('credential-label').textContent = code ? 'URnetwork 一次性登录码' : 'URnetwork API Key';
  $('key-help').hidden = code;
  $('code-help').hidden = !code;
  $('save').textContent = code ? '生成并保存专用密钥' : '验证并保存';
  $('mode').textContent = code ? '改用已有 API Key' : '没有 API Key？使用一次性登录码';
}
$('mode').onclick = () => credentialMode(!useCode);

function label(row) {
  return /^[A-Z]{2}$/.test(row.code) ? names.of(row.code) || row.name : row.name;
}

function notify(text, error = false) {
  $('notice').textContent = text;
  $('notice').classList.toggle('error', error);
}

function loggedOut() {
  status = selected = null;
  choices = [];
  $('countries').replaceChildren();
  $('password').value = $('key').value = $('search').value = '';
  $('login').hidden = false;
  credentialMode(false);
  $('dashboard').hidden = $('logout').hidden = true;
  notify('');
}

async function api(action, body = {}) {
  const response = await fetch('/api/' + action, {
    method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-URX-Client': 'web'},
    body: JSON.stringify(body),
  });
  if (response.status === 401) {
    loggedOut();
    throw new Error('请登录后再试。');
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '请求失败，请刷新后再试。');
  return data;
}

function updateAction() {
  $('apply').disabled = busy || !selected || status?.cleanup;
  $('apply').textContent = selected && status?.pending?.id === selected.id ? '重试同步' : '切换并同步';
  $('selected').textContent = selected ? '将切换至 ' + label(selected) : '请选择国家';
  $('hint').textContent = status?.active || status?.pending
    ? '免费档切换会先释放本工具创建的旧代理，期间可能短暂中断。'
    : '仅同步指定的 3x-ui 入站，数字表示可用提供者数量。';
}

function renderStatus(data) {
  status = data;
  $('login').hidden = true;
  $('dashboard').hidden = $('logout').hidden = false;
  $('active').textContent = data.active ? label(data.active)
    : data.interrupted ? '等待恢复' : '尚未同步';
  $('delay').textContent = data.active ? '上次连通测试通过' +
    (Number.isFinite(data.delay) ? ' · ' + data.delay + ' ms' : '')
    : data.interrupted ? '旧代理已释放，请重试或重新选择国家。' : '选择一个国家，将代理写入指定出站。';
  $('inbound').textContent = data.inbounds.join('、');
  $('outbound').textContent = '→ ' + data.tag;
  $('connection').textContent = data.connected ? '已保存 URnetwork 凭证' : '连接 URnetwork';
  $('setup').open = !data.connected;
  $('mode').hidden = data.connected;
  if (data.connected) credentialMode(false);
  $('picker').hidden = !data.connected;
  $('recovery').hidden = !(data.pending || data.cleanup);
  $('reason').textContent = data.cleanup ? '新出站已生效，旧代理尚未确认释放。'
    : data.pending ? label(data.pending) + ' 的代理已创建。可复用它重试，不会重复创建。' : '';
  $('retry').textContent = data.cleanup ? '重试清理' : '重试同步';
  updateAction();
}

function renderCountries() {
  const query = $('search').value.trim().toLowerCase();
  const list = $('countries');
  list.replaceChildren();
  const exactCode = /^[a-z]{2}$/.test(query) && choices.some(c => c.code.toLowerCase() === query);
  for (const row of choices) {
    const name = label(row);
    if (exactCode ? row.code.toLowerCase() !== query
      : ![name, row.code, row.name].join(' ').toLowerCase().includes(query)) continue;
    const button = document.createElement('button');
    button.className = 'country';
    button.setAttribute('aria-pressed', String(row.id === selected?.id));
    button.title = name + (row.code ? ' · ' + row.name : '');
    for (const [cls, text] of [['code', row.code || '◎'], ['name', name], ['count', row.count || '']]) {
      const part = document.createElement(cls === 'count' ? 'small' : 'span');
      part.className = cls;
      part.textContent = text;
      button.append(part);
    }
    button.onclick = () => {
      if (busy) return;
      selected = row;
      list.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
      updateAction();
    };
    list.append(button);
  }
  if (!list.childElementCount) list.textContent = '没有找到匹配的国家。';
}

async function countries() {
  choices = (await api('countries')).items;
  selected = null;
  $('search').value = '';
  renderCountries();
  updateAction();
}

async function run(task, pending) {
  if (busy) return;
  busy = true;
  const controls = [...document.querySelectorAll('button:not(.country), input')];
  controls.forEach(el => el.disabled = true);
  notify(pending);
  try {
    const result = await task();
    notify(result || '');
  } catch (err) {
    if (status) {
      try { renderStatus(await api('status')); } catch (_) { /* Keep the original error. */ }
    }
    notify(err instanceof TypeError || err instanceof SyntaxError
      ? '连接中断，请刷新查看最新状态。' : err.message, true);
    $('notice').scrollIntoView({block: 'nearest'});
  } finally {
    busy = false;
    controls.forEach(el => el.disabled = false);
    updateAction();
  }
}

async function load() {
  renderStatus(await api('status'));
  if (status.connected) await countries();
}

$('login').onsubmit = event => {
  event.preventDefault();
  const password = $('password').value;
  $('password').value = '';
  run(async () => { await api('login', {password}); await load(); }, '正在登录…');
};
$('logout').onclick = () => run(async () => { await api('logout'); loggedOut(); }, '正在退出…');
$('connect').onsubmit = event => {
  event.preventDefault();
  const key = $('key').value.trim();
  $('key').value = '';
  run(async () => {
    const result = useCode
      ? await api('provision', {code: key, revision: status.revision})
      : await api('key', {key, revision: status.revision});
    renderStatus(result.status);
    await countries();
    return result.message;
  }, '正在验证 3x-ui 和 URnetwork…');
};
$('search').oninput = renderCountries;
$('refresh').onclick = () => run(load, '正在刷新…');
function submit(action) {
  run(async () => {
    const result = await api(action, {country: selected?.id, revision: status.revision});
    selected = null;
    renderStatus(result.status);
    renderCountries();
    return result.message;
  }, '正在检查代理并同步出站，请稍候…');
}
$('apply').onclick = () => submit('switch');
$('retry').onclick = () => submit('retry');
run(async () => {
  try { await load(); } catch (err) {
    if ($('login').hidden) throw err;
  }
}, '正在连接控制台…');
