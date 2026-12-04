import 'i18next'

import type { Messages } from './locales/en'

// Typed keys: t('welcome.start') is checked by tsc; a missing key fails the build.
declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'translation'
    resources: { translation: Messages }
  }
}
