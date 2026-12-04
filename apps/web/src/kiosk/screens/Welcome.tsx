import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { LANGUAGES } from '@/i18n'

import { Title } from '../Shell'

export function Welcome({ onStart }: { onStart: () => void }) {
  const { t, i18n } = useTranslation()
  return (
    <>
      <Title sub={t('welcome.subtitle')}>{t('welcome.title')}</Title>
      <fieldset className="mb-10">
        <legend className="mb-4 text-lead font-semibold">{t('welcome.language')}</legend>
        <div className="grid gap-4 sm:grid-cols-2">
          {LANGUAGES.map((lang) => {
            const selected = i18n.language === lang.code
            return (
              <Button
                key={lang.code}
                variant={selected ? 'primary' : 'secondary'}
                aria-pressed={selected}
                disabled={!lang.active}
                onClick={() => void i18n.changeLanguage(lang.code)}
                className="flex-col gap-1"
              >
                <span className="flex items-center gap-2">
                  {selected ? <Check aria-hidden className="size-6" /> : null}
                  {t(lang.labelKey)}
                </span>
                {lang.active ? null : (
                  <span className="text-body font-normal">{t('welcome.comingSoon')}</span>
                )}
              </Button>
            )
          })}
        </div>
      </fieldset>
      <Button onClick={onStart} className="mt-auto w-full">
        {t('welcome.start')}
      </Button>
    </>
  )
}
