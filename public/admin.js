const $ = (selector) => document.querySelector(selector);
let state = null;
let currentRoundId = null;

async function api(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } });
  const data = response.headers.get('content-type')?.includes('json') ? await response.json() : null;
  if (!response.ok) { const error = new Error(data?.error || '操作失败'); error.status = response.status; throw error; }
  return data;
}
function statusText(draw) { return draw.status === 'rolling' ? `正在抽取 ${draw.prizeName}` : draw.status === 'revealed' ? `${draw.prizeName} 已揭晓` : '待机'; }
function render() {
  $('#count').textContent = state.participantCount;
  $('#winner-count').textContent = state.winners.length;
  $('#eligible').textContent = state.participantCount - state.winners.length;
  $('#draw-status').textContent = statusText(state.draw);
  currentRoundId = state.draw.status === 'rolling' ? state.draw.roundId : null;
  $('#prize-list').innerHTML = state.prizes.length ? state.prizes.map((prize) => `<article class="prize-row"><div><strong>${escapeHtml(prize.name)}</strong><span>${prize.winnerCount} 名中奖者</span></div><button class="button ${state.draw.status === 'rolling' && state.draw.prizeId === prize.id ? '' : 'secondary'}" data-draw="${prize.id}">${state.draw.status === 'rolling' && state.draw.prizeId === prize.id ? '停止开奖' : '开始抽奖'}</button><button class="button ghost delete" data-delete="${prize.id}" aria-label="删除 ${escapeHtml(prize.name)}">删除</button></article>`).join('') : '<p class="empty">还没有奖项，先添加一个奖项。</p>';
  $('#winner-list').innerHTML = state.winners.length ? state.winners.map((winner) => `<div class="list-row"><span>${winner.phoneMasked}</span><small>${escapeHtml(winner.prizeName)}</small></div>`).join('') : '<p class="empty">开奖后将在这里显示。</p>';
  renderParticipants();
}
function renderParticipants() { const query = $('#search').value.trim(); const rows = state.participants.filter((item) => !query || item.phoneMasked.includes(query) || String(item.id).includes(query)); $('#participant-list').innerHTML = rows.length ? rows.map((item) => `<div class="participant-item"><span>#${String(item.id).padStart(3, '0')}</span>${item.phoneMasked}</div>`).join('') : '<p class="empty">暂无匹配参与者。</p>'; }
function escapeHtml(value) { return String(value).replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' })[char]); }
async function loadState() { state = await api('/api/admin/state'); render(); }
async function loadQr() { const data = await api(`/api/qr?origin=${encodeURIComponent(location.origin)}`); $('#qr-image').src = data.dataUrl; $('#qr-url').textContent = data.origin; $('#download-qr').onclick = () => { const link = document.createElement('a'); link.href = data.dataUrl; link.download = '现场报名二维码.png'; link.click(); }; }

$('#login-form').addEventListener('submit', async (event) => { event.preventDefault(); const message = $('#login-message'); try { await api('/api/admin/login', { method: 'POST', body: JSON.stringify({ password: $('#password').value }) }); $('#login-view').classList.add('hidden'); $('#admin-view').classList.remove('hidden'); await Promise.all([loadState(), loadQr()]); connectEvents(); } catch (error) { message.className = 'error'; message.textContent = error.message; } });
$('#prize-form').addEventListener('submit', async (event) => { event.preventDefault(); const formElement = event.currentTarget; const form = new FormData(formElement); try { await api('/api/admin/prizes', { method: 'POST', body: JSON.stringify({ name: form.get('name'), winnerCount: Number(form.get('winnerCount')) }) }); formElement.reset(); formElement.winnerCount.value = 1; $('#control-message').textContent = ''; await loadState(); } catch (error) { showControlError(error.message); } });
$('#prize-list').addEventListener('click', async (event) => {
  const drawId = event.target.dataset.draw;
  const deleteId = event.target.dataset.delete;
  try {
    if (drawId) {
      if (state.draw.status === 'rolling' && state.draw.prizeId === Number(drawId)) await api('/api/admin/draw/stop', { method: 'POST', body: JSON.stringify({ roundId: currentRoundId }) });
      else await api('/api/admin/draw/start', { method: 'POST', body: JSON.stringify({ prizeId: Number(drawId) }) });
    }
    if (deleteId) {
      const prize = state.prizes.find((item) => item.id === Number(deleteId));
      const prompt = prize?.actualWinnerCount > 0
        ? '确定删除这个奖项？将同时删除该奖项的全部中奖记录，中奖者会恢复抽奖资格。'
        : '确定删除这个奖项？';
      if (confirm(prompt)) await api(`/api/admin/prizes/${deleteId}`, { method: 'DELETE' });
    }
    await loadState();
  } catch (error) { showControlError(error.message); }
});
$('#search').addEventListener('input', renderParticipants);
$('#logout').addEventListener('click', async () => { await api('/api/admin/logout', { method: 'POST' }); location.reload(); });
function showControlError(text) { $('#control-message').textContent = text; $('#control-message').className = 'status-message error'; }
function connectEvents() { const events = new EventSource('/api/events'); events.addEventListener('state', () => loadState().catch(() => {})); }
api('/api/admin/session').then(({ authenticated }) => { if (!authenticated) return; $('#login-view').classList.add('hidden'); $('#admin-view').classList.remove('hidden'); return Promise.all([loadState(), loadQr()]).then(connectEvents); }).catch(() => {});
