import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

import { en } from './locales/en'

// Languages offered on the welcome screen. Hindi is listed but not active until its locale file
// (src/i18n/locales/hi.ts, same keys as en.ts) is added to `resources` and `active` is set.
export const LANGUAGES = [
  { code: 'en', labelKey: 'welcome.english', active: true },
  { code: 'hi', labelKey: 'welcome.hindi', active: false },
] as const

export const resources = { en: { translation: en } } as const

void i18n.use(initReactI18next).init({
  resources,
  lng: 'en',
  fallbackLng: 'en',
  interpolation: { escapeValue: false }, // React already escapes
  returnNull: false,
})

export default i18n
