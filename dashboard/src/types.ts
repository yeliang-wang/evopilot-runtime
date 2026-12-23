export interface Issue {code:string;path:string;message:string;remedy:string;rule:string;}
export interface GraphNode {id:string;source:'base'|'project';stage:string;dependsOn:string[];checks:string[];}
export interface Field {id:string;path:string;stage:string;type:string;policy:'CONFIGURABLE'|'CONSTRAINED'|'ADDITIVE'|'LOCKED';required:boolean;providers:string[];question:string;rules:Record<string,unknown>;}
export interface Base {pin:{id:string;version:string;digest:string;schemaVersion:string};fields:Field[];stages:{id:string;requires:string[];checks:string[]}[];slots:Record<string,{predecessor:string;successor:string;types:string[]}>;actions:{id:string;version:string;type:string;digest:string;parameterSchema:Record<string,string>}[];}
export interface BaseTransitionPreview {from:Base['pin'];to:Base['pin'];sourceRevisionId:string;addedRequiredFields:string[];removedSlots:string[];tightenedConstraints:{path:string;before:unknown;after:unknown}[];schemaChanged:boolean;retainedExtensionIds:string[];issues:Issue[];previewDigest:string;sourceRewritten:false;}
export interface Validation {ready:boolean;validationDigest:string|null;issues:Issue[];compilation:{valid:boolean;effective:{nodes:GraphNode[];semanticDigest:string;fieldSources:Record<string,string>}|null;issues:Issue[]};baseTransition?:BaseTransitionPreview|null;}
export interface Summary {id:string;sourceDigest:string;semanticDigest:string|null;structurallyValid:boolean;issues:Issue[];}
export interface DefinitionView {projectId:string;revision:number;draft:Summary|null;active:Summary|null;}
export interface Session {projectId:string;principalId:string;permissions:string[];csrf:string;expiresAt:string;serviceId:string;workspaceId:string;}
export interface Receipt {projectId:string;requestId:string;operation:string;principalId:string;revision:number;result:{status:string;revisionId:string;activeRevisionId:string|null;issues:Issue[]};}
export interface Stage {status:'PENDING'|'RUNNING'|'UNKNOWN'|'FAILED'|'PASSED';attempts:number;requestId:string|null;requestedAt:string|null;receiptRef:string|null;outcomeDigest:string|null;expiresAt:string|null;}
export interface MonitoredAttempt {
 ordinal:number;requestId:string;previousRequestId:string|null;phase:string|null;
 provider:'gitlab'|'github'|null;pipelineId:string|null;observationRef:string|null;blocker:string|null;
 intent:{mode:'dispatch'|'advance';state:'QUEUED'|'CLAIMED'|'STOPPED'|'COMPLETED'}|null;
}
export interface MemoryProjection {
 at:number; stale:boolean; blocked:string[]; unknown:string[];
 completed:number; failures:number; lessons:number;
 waitMs:number|null; workMs:number|null; diagnosis:string;
 adjustment:string|null; effect:string|null;
 previousPriority?:string[]; priority?:string[];
 history?:{at:number;action:string;effect:string|null}[];
}
export interface MonitoredInstance {
 memory?:MemoryProjection;
 orchestration?:RunProjection;
 id:string;createdAt:string;definitionRevisionId:string;base:Base['pin'];goalRef:string;targetRef:string;loopRef:string;
 candidateDigest:string|null;graph:GraphNode[];stages:Record<string,Stage>;
 recovery?:Record<string,{attempts:MonitoredAttempt[];historyComplete:boolean}>;
 candidateHandoff?:{
  candidateDigest:string;nextStageId:'verification';status:'WAITING_E2E';blockingStageIds:string[];
  origin?:{provider:'gitlab'|'github';sourceCommit:string;pipelineId:string;jobId:string|null;archiveDigest:string}|null;
 }|null;
}
export interface PipelineRun {
 runId:string;state:'waiting'|'running'|'failed'|'recovering'|'completed';sequence:number;executed:number;reused:number;
}
export interface ProjectPipeline {stale:boolean;runs:PipelineRun[];}
export interface MonitorPage {projectId:string;revision:number;instances:MonitoredInstance[];nextAfter:string|null;observedAt:string;readOnly:true;projectPipeline?:ProjectPipeline;}
export type CompletedAuthorityResponse={status:401;code:'UNAUTHENTICATED'|'BROWSER_SESSION_REVOKED'}|{status:403;code:'FORBIDDEN'};
export interface Pending {projectId:string;principalId:string;serviceId:string;requestId:string;operation:string;completedAuthorityResponse?:CompletedAuthorityResponse;}

export type ExecutionRoute='host-subagent'|'opencode';
export interface ObservedAttempt {
 attemptId:string;operationId:string;decision:'ACCEPT'|'REJECT'|null;evidenceDigest:string|null;
 hostState:string|null;waiting:string|null;recovery:string;actualRoute:ExecutionRoute|null;
 callCount:number;observedModel:string|null;requestId:string|null;tokens:number|null;costMicros:number|null;
}
export interface ObservedTask {
 id:string;roleId:string;route:ExecutionRoute;phase:string;dependsOn:string[];
 waiting:string|null;attemptId:string|null;attempts:ObservedAttempt[];
}
export interface RunProjection {control:string;tasks:ObservedTask[];historyDigest:string;}
