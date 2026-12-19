import {z} from 'zod'
export const contractVersion='3.0'
export const id=z.string().regex(/^[a-zA-Z0-9][\w.-]{0,95}$/)
const count=z.number().int().nonnegative().safe()
const fields=z.record(id,z.union([z.string().max(160),z.boolean(),z.number().finite()])).refine(v=>Object.keys(v).length<=24)
const serviceId=id, workflowId=id, requestKey=id, runId=id, expectedRevision=count, expectedControlEpoch=count
export const PlannerMode=z.enum(['LLM','FIXTURE'])
export const ExternalMode=z.enum(['OFF','LIVE','FIXTURE'])
export const RunStatus=z.enum(['HEALTHY','DETECTED','INVESTIGATING','PLANNING','AWAITING_APPROVAL','RECOVERING','VERIFYING','WATCHING','RESOLVED','PARTIAL','ESCALATED'])
export const requests={
 session:z.strictObject({credential:z.string().max(256).optional()}),
 start:z.strictObject({serviceId,workflowId,scenarioId:id,requestKey,plannerMode:PlannerMode,externalMode:ExternalMode}),
 services:z.strictObject({templateId:id,displayName:z.string().trim().min(1).max(60),config:fields,requestKey}),
 operations:z.strictObject({runId,expectedRevision,serviceId,workflowId,requestKey,input:fields}),
 approve:z.strictObject({approvalId:id,runId,serviceId,expectedRevision,expectedControlEpoch,decision:z.enum(['APPROVE','DENY']),credential:z.string().max(256).optional()}),
 control:z.strictObject({mode:z.enum(['NORMAL','SAFE','STOP']),expectedControlEpoch,requestKey,credential:z.string().min(1).max(256)}),
 benchmarks:z.strictObject({serviceId,workflowId,scenarioIds:z.array(id).min(1).max(8),requestKey})
}
export const Target=z.strictObject({serviceId,componentId:id.optional(),workflowId:id.optional(),operationId:id.optional(),stageId:id.optional(),queueId:id.optional()})
export const reads=z.enum(['inspectHealth','probeEndpoint','readLogs','readMetrics','inspectDependencies','inspectQueue','readOperation','readProjection','compareEffects'])
export const repairs=z.enum(['resumeWorker','restartComponent','unblockQueue','replayStage','refreshProjection','reconnectDependency'])
const note=z.string().trim().min(1).max(512)
export const Command=z.union([
 z.strictObject({name:reads,target:Target}),
 z.strictObject({name:repairs,target:Target}).refine(({name,target:t})=>Boolean(name==='replayStage'?t.operationId&&t.stageId:name==='refreshProjection'?t.operationId:name==='unblockQueue'?t.queueId:t.componentId)),
 z.strictObject({name:z.literal('observeExternal'),target:Target,purpose:z.literal('DIAGNOSIS')}),
 z.strictObject({name:z.literal('wait'),ticks:z.literal(1)}),
 z.strictObject({name:z.literal('escalate'),reason:note})
])
const refs=z.array(id).max(32)
export const Hypothesis=z.strictObject({hypothesisId:id,summary:note,supportingEvidenceIds:refs,contradictingEvidenceIds:refs,status:z.enum(['plausible','weakened','supported','unresolved'])})
export const Decision=z.strictObject({stepId:id,runId,serviceId,expectedRevision,expectedControlEpoch,hypotheses:z.array(Hypothesis).max(6),command:Command,evidenceIds:refs,reason:note})
export type Decision=z.infer<typeof Decision>
export type Command=z.infer<typeof Command>
export type Target=z.infer<typeof Target>
