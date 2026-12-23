import {useEffect,useState} from 'react';
import {ApiError,readMonitorPages} from './api';
import {memoryLabel,summarizeInstance} from './model';
import type {Session} from './types';

interface Snapshot {revision:number;observedAt:string;rows:ReturnType<typeof summarizeInstance>[]}
export function Overview({session,onAuthLost}:{session:Session;onAuthLost:()=>void}){
 const [page,setPage]=useState<Snapshot|null>(null);
 const [error,setError]=useState(false),[filter,setFilter]=useState(''),[query,setQuery]=useState('');
 useEffect(()=>{
  let closed=false,timer:ReturnType<typeof setTimeout>|undefined;
  async function refresh(){
   try{
    const result=await readMonitorPages(session.projectId,Infinity);
    if(closed)return;
    const rows=result.instances.map(summarizeInstance).sort((a,b)=>b.createdAt.localeCompare(a.createdAt));
    setPage({rows,revision:result.revision,observedAt:result.observedAt});
    setError(false);
   }catch(e){
    if(closed)return;
    if(e instanceof ApiError&&(e.status===401||e.status===403)){onAuthLost();return;}
    setError(true);
   }
   timer=setTimeout(refresh,15000);
  }
  void refresh();
  return ()=>{closed=true;clearTimeout(timer);};
 },[session.projectId,session.serviceId,session.principalId,session.csrf]);
 const rows=page?.rows??[],needle=query.trim().toLowerCase();
 const visible=rows.filter(r=>(!filter||filter===r.state)&&[r.id,...r.roles].some(v=>v.toLowerCase().includes(needle)));
 return <>
  <div className="page-heading"><div><p className="eyebrow">PROJECT OVERVIEW</p><h1>项目总览</h1>
   <p>当前连接仅展示项目 <strong>{session.projectId}</strong> 的生命周期实例。此页面只读。</p></div>
   {page?<span className="muted">修订 {page.revision} · {new Date(page.observedAt).toLocaleTimeString()}</span>:null}
  </div>
  {error?<div className="notice error" role="alert">未能刷新项目数据。{page?'以下为上次核对的快照。':'正在重试。'}</div>:null}
  {!page?<section className="panel" role="status">正在核对实例…</section>:<>
   <div className="run-metrics" aria-label="实例状态筛选">
    {['','进行中','等待中','需核对','已暂停','已完成','已取消'].map(state=>
     <button type="button" key={state} aria-pressed={filter===state} onClick={()=>setFilter(state)}>
      {state||'全部实例'}<strong>{state?rows.filter(r=>r.state===state).length:rows.length}</strong>
     </button>)}
   </div>
   <section className="panel" data-testid="project-overview" data-snapshot-revision={page.revision}>
    <div className="overview-toolbar"><h2>实例列表 <span className="muted">{visible.length} / {rows.length}</span></h2>
     <input type="search" aria-label="筛选实例或角色" placeholder="搜索实例或角色" value={query} onChange={e=>setQuery(e.target.value)}/>
    </div>
    {visible.length?<div className="table-scroll"><table><thead><tr>
     <th>实例</th><th>状态</th><th>已通过阶段</th><th>任务数</th><th>复盘与证据</th><th>调整效果</th><th>创建时间</th>
    </tr></thead><tbody>{visible.map(row=><tr key={row.id} data-instance-id={row.id}>
     <td><a className="run-link" href={'/monitor?instance='+encodeURIComponent(row.id)}>{row.id} ↗</a></td>
     <td>{row.state}</td><td>{row.passed} / {row.total}</td><td>{row.tasks}</td>
     <td className="memory-cell">{row.memory?<>{error||row.memory.stale?<span className="status UNKNOWN">快照待更新</span>:null}
      <span>阻塞 {row.memory.blocked.length} · 待核对 {row.memory.unknown.length}</span>
      <small>{memoryLabel(row.memory.diagnosis)}</small></>:'暂无复盘'}</td>
     <td className="memory-cell">{row.memory?<>{row.memory.effect?memoryLabel(row.memory.effect):'尚无结论'}
      <small>{row.memory.adjustment?memoryLabel(row.memory.adjustment):'无调整记录'}</small></>:'—'}</td>
     <td><time dateTime={row.createdAt}>{new Date(row.createdAt).toLocaleString()}</time></td>
    </tr>)}</tbody></table></div>:<p role="status">{rows.length?'没有符合筛选条件的实例。':'项目暂无生命周期实例。'}</p>}
   </section>
  </>}
 </>;
}
