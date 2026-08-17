export const CONTACT_PHONE_MESSAGE = '请输入手机号码或带区号的座机号码，如 0577-67590053'

const CONTACT_PHONE_PATTERN = /^(?:1[3-9]\d{9}|0\d{2,3}-\d{7,8})$/

export function isContactPhone(value) {
  const phone = String(value || '').trim()
  return !phone || CONTACT_PHONE_PATTERN.test(phone)
}

export function validateContactPhone(_rule, value, callback) {
  if (isContactPhone(value)) {
    callback()
    return
  }
  callback(new Error(CONTACT_PHONE_MESSAGE))
}
