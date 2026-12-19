import {test,expect} from 'vitest'
import {requests,Command} from '../worker/contracts'
test('reject injected role and unsupported commands',()=>{
 expect(requests.session.safeParse({role:'admin'}).success).toBe(false)
 expect(Command.safeParse({name:'shell'}).success).toBe(false)
})
test('require scoped replay',()=>{
 const target={serviceId:'a',operationId:'o'}
 expect(Command.safeParse({name:'replayStage',target}).success).toBe(false)
 expect(Command.safeParse({name:'replayStage',target:{...target,stageId:'s'}}).success).toBe(true)
})
