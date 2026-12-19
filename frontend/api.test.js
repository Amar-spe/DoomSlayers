import {expect, test} from 'vitest'
import {command} from './api'

test('controls wait for a measured epoch', () => {
  expect(command('STOP', null, null)).toBeNull()
  expect(command('STOP', null, {controlEpoch: 0, mode: 'NORMAL'}).body.expectedControlEpoch).toBe(0)
})
test('approval is scoped to the pending revision and mode', () => {
  const state = {runId:'r', serviceId:'s', revision:2, approval:{status:'PENDING', runId:'r',
    serviceId:'s', expectedRevision:2, expectedControlEpoch:1, approvalId:'a'}}
  const control = {mode:'NORMAL', controlEpoch:1}
  expect(command('APPROVE', state, control).body.approvalId).toBe('a')
  expect(command('APPROVE', state, {...control, mode:'SAFE'})).toBeNull()
  expect(command('DENY', state, {...control, controlEpoch:2})).toBeNull()
  expect(command('APPROVE', {...state, revision:3}, control)).toBeNull()
})
