import { useTranslation } from 'react-i18next'

import { LoadState, PageLink } from './board'
import { useBoard } from './boardData'
import { PageTitle } from './ui'

/** The latest real-provider eval report, or the no-show model card, as plain text (T12 Part B,
 * Section 5.5). Read from the repository's files by the API; nothing is rewritten here. */
export function Report({ kind }: { kind: 'eval' | 'modelCard' }) {
  const { t } = useTranslation()
  const report = useBoard(kind, (api) => (kind === 'eval' ? api.evalReport() : api.modelCard()), 300_000)
  const r = report.data
  return (
    <>
      <PageTitle sub={r?.git_sha ? t('reports.evalSub', { name: r.name, sha: r.git_sha.slice(0, 7) }) : r?.name}>
        {kind === 'eval' ? t('reports.evalTitle') : t('reports.modelCardTitle')}
      </PageTitle>
      <p className="mb-4">
        <PageLink page="governance">{t('reports.back')}</PageLink>
      </p>
      {!r ? (
        report.isError ? (
          <p className="text-body">{t('reports.missing')}</p>
        ) : (
          <LoadState error={false} />
        )
      ) : (
        <pre
          tabIndex={0}
          aria-label={kind === 'eval' ? t('reports.evalTitle') : t('reports.modelCardTitle')}
          className="max-h-[70dvh] overflow-auto rounded-kiosk border-2 border-line bg-surface p-4 font-mono text-sm whitespace-pre-wrap"
        >
          {r.markdown}
        </pre>
      )}
    </>
  )
}
