import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useReducer, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { api, ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'

import { Booked } from './screens/Booked'
import { CheckIn } from './screens/CheckIn'
import { Complaint } from './screens/Complaint'
import { Question } from './screens/Question'
import { Consent, Emergency, FollowUp, FollowUpConfirm, Message } from './screens/Simple'
import { Summary } from './screens/Summary'
import { Welcome } from './screens/Welcome'
import { Shell } from './Shell'
import { holdsPatientData, initialState, reducer, type Action, type Screen } from './state'
import { useIdle } from './useIdle'

type Op = () => Promise<Action>

export function Kiosk() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [state, dispatch] = useReducer(reducer, initialState)
  const [inlineError, setInlineError] = useState<{ message: string; retry: boolean } | null>(null)
  const lastOp = useRef<Op | null>(null)
  const mutation = useMutation({ mutationFn: (op: Op) => op(), retry: false, gcTime: 0 })
  const busy = mutation.isPending
  const { screen, session } = state

  const reset = useCallback(() => {
    // Clear everything about the patient: screen state, the session token, cached requests.
    lastOp.current = null
    setInlineError(null)
    mutation.reset()
    queryClient.clear()
    dispatch({ type: 'reset' })
  }, [mutation, queryClient])

  const idle = useIdle(holdsPatientData(screen) && !busy, reset)

  const run = useCallback(
    async (op: Op, onCheckIn = false) => {
      lastOp.current = op
      setInlineError(null)
      try {
        dispatch(await mutation.mutateAsync(op))
        lastOp.current = null
      } catch (error) {
        const e = error instanceof ApiError ? error : new ApiError(0, null)
        if (e.kind === 'network') setInlineError({ message: t('error.network'), retry: true })
        else if (onCheckIn && (e.kind === 'session' || e.kind === 'invalid'))
          setInlineError({ message: t('checkin.notFound'), retry: false })
        else if (e.kind === 'invalid') setInlineError({ message: t('error.generic'), retry: false })
        else dispatch({ type: 'failed', message: e.detail }) // 503 front desk, 409, 404...
      }
    },
    [mutation, t],
  )
  const retry = useCallback(() => {
    if (lastOp.current) void run(lastOp.current)
  }, [run])

  const error = inlineError?.message ?? null
  const onRetry = inlineError?.retry ? retry : undefined

  const content = (s: Screen) => {
    switch (s.name) {
      case 'welcome':
        return <Welcome onStart={() => dispatch({ type: 'start' })} />
      case 'checkin':
        return (
          <CheckIn
            error={error}
            onRetry={onRetry}
            onBack={() => dispatch({ type: 'back' })}
            onSubmit={(body) =>
              void run(async () => ({ type: 'checkedIn', response: await api.checkIn(body) }), true)
            }
          />
        )
      case 'followUp':
        return (
          <FollowUp
            prompt={s.prompt}
            onAnswer={(answer) =>
              answer === 'no' || !session
                ? dispatch({ type: 'followUpAnswered', answer: 'no' })
                : void run(async () => {
                    try {
                      return { type: 'followUpDetails', details: await api.followUpDetails(session) }
                    } catch (e) {
                      // Never a dead end: without the details, go on as a follow-up anyway.
                      if (e instanceof ApiError && e.kind !== 'network')
                        return { type: 'followUpAnswered', answer: 'yes' }
                      throw e
                    }
                  })
            }
          />
        )
      case 'followUpConfirm':
        return (
          <FollowUpConfirm
            details={s.details}
            onConfirm={() => dispatch({ type: 'followUpAnswered', answer: 'yes' })}
            onChange={() => dispatch({ type: 'followUpAnswered', answer: 'no' })}
          />
        )
      case 'consent':
        return (
          <Consent
            error={error}
            onRetry={onRetry}
            onAnswer={(accepted) =>
              session &&
              void run(async () => {
                const reply = await api.consent(session, {
                  accepted,
                  follow_up_answer: accepted ? state.followUpAnswer : null,
                })
                return reply.status === 'consented' ? { type: 'consented' } : { type: 'declined' }
              })
            }
          />
        )
      case 'declined':
        return (
          <Message
            title={t('declined.title')}
            body={t('declined.body')}
            action={t('declined.done')}
            onAction={reset}
          />
        )
      case 'complaint':
        return (
          <Complaint
            followUp={state.followUpAnswer === 'yes'}
            error={error}
            onRetry={onRetry}
            onSubmit={(body) =>
              session &&
              void run(async () => ({ type: 'step', step: await api.complaint(session, body) }))
            }
          />
        )
      case 'question':
        return (
          <Question
            step={s.step}
            error={error}
            onRetry={onRetry}
            onAnswer={(body) =>
              session &&
              void run(async () => ({ type: 'step', step: await api.answer(session, body) }))
            }
          />
        )
      case 'emergency':
        return <Emergency onStaffDone={reset} />
      case 'summary':
        return (
          <Summary
            step={s.step}
            error={error}
            onRetry={onRetry}
            onWrong={() => dispatch({ type: 'somethingWrong' })}
            onConfirm={() =>
              session && void run(async () => ({ type: 'step', step: await api.confirm(session) }))
            }
          />
        )
      case 'wrong':
        return (
          <Message
            title={t('wrong.title')}
            body={t('wrong.body')}
            action={t('app.startOver')}
            onAction={reset}
          />
        )
      case 'booked':
        return <Booked step={s.step} onDone={reset} />
      case 'error':
        return (
          <>
            <Message
              title={t('error.title')}
              body={s.message ?? t('error.frontDesk')}
              action={t('app.startOver')}
              onAction={reset}
            />
          </>
        )
    }
  }

  const key = `${state.visit}-${screen.name}-${screen.name === 'question' ? screen.step.question_id : ''}`
  return (
    <Shell busy={busy} tone={screen.name === 'emergency' ? 'danger' : 'normal'}>
      <div key={key} className="flex flex-1 flex-col">
        {content(screen)}
      </div>
      <Dialog
        open={idle.warning}
        onOpenChange={(open) => !open && idle.stillHere()}
        title={t('idle.title')}
        description={t('idle.body', { seconds: idle.secondsLeft })}
      >
        <Button onClick={idle.stillHere}>{t('idle.stay')}</Button>
      </Dialog>
    </Shell>
  )
}
