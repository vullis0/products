const carrierPrefixes = [
  '30', '31', '32', '33', '34', '35', '36', '37', '38', '39',
  '45', '47', '49',
  '50', '51', '52', '53', '55', '56', '57', '58', '59',
  '62', '65', '66', '67',
  '70', '71', '72', '73', '75', '76', '77', '78',
  '80', '81', '82', '83', '84', '85', '86', '87', '88', '89',
  '90', '91', '92', '93', '95', '96', '97', '98', '99'
];

export function isRegistrationView(search) {
  return new URLSearchParams(search).get('view') === 'register';
}

export function getWinnerLayout(count, compactViewport = false) {
  if (compactViewport) return { density: 'mobile', pageSize: 8, pageCount: Math.max(1, Math.ceil(count / 8)) };
  if (count <= 4) return { density: 'spacious', pageSize: 4, pageCount: 1 };
  if (count <= 8) return { density: 'standard', pageSize: 8, pageCount: 1 };
  if (count <= 16) return { density: 'compact', pageSize: 16, pageCount: 1 };
  if (count <= 24) return { density: 'dense', pageSize: 24, pageCount: 1 };
  return { density: 'paged', pageSize: 20, pageCount: Math.max(1, Math.ceil(count / 20)) };
}

export function maskGeneratedPhone(random = Math.random) {
  const prefix = carrierPrefixes[Math.floor(random() * carrierPrefixes.length)];
  const suffix = String(Math.floor(random() * 10000)).padStart(4, '0');
  return `1${prefix}****${suffix}`;
}
