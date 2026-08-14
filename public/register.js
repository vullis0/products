const form = document.querySelector('#register-form');
const phone = document.querySelector('#phone');
const message = document.querySelector('#form-message');
const button = form.querySelector('button');

function updateState(state) { document.querySelector('#participant-count').textContent = state.participantCount; }
fetch('/api/public-state').then((response) => response.json()).then(updateState);
const events = new EventSource('/api/events');
events.addEventListener('state', (event) => updateState(JSON.parse(event.data)));

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  message.textContent = '';
  message.className = 'form-message';
  button.disabled = true;
  button.textContent = '正在加入...';
  try {
    const response = await fetch('/api/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ phone: phone.value }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '报名失败，请重试');
    document.querySelector('#participant-id').textContent = `#${String(data.participant.id).padStart(3, '0')}`;
    document.querySelector('#masked-phone').textContent = data.participant.phoneMasked;
    document.querySelector('#form-view').classList.add('hidden');
    document.querySelector('#success-view').classList.remove('hidden');
  } catch (error) {
    message.textContent = error.message;
    message.classList.add('error');
    button.disabled = false;
    button.textContent = '立即参与';
  }
});
