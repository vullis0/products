const carrierPrefixes = ['30', '35', '36', '37', '38', '39'];

export function isRegistrationView(search) {
  return new URLSearchParams(search).get('view') === 'register';
}

export function maskGeneratedPhone(random = Math.random) {
  const prefix = carrierPrefixes[Math.floor(random() * carrierPrefixes.length)];
  const suffix = String(Math.floor(random() * 10000)).padStart(4, '0');
  return `1${prefix}****${suffix}`;
}
