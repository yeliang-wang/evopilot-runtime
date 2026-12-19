import { constants, closeSync, fsyncSync, fstatSync, lstatSync, mkdirSync, openSync, readFileSync, readSync, realpathSync, writeFileSync } from 'node:fs';
import { basename, dirname, isAbsolute, join, parse, resolve } from 'node:path';
import { createHash, timingSafeEqual } from 'node:crypto';
import { canonical, exact, record, reject, slug, string } from './errors.js';

export const PERMISSIONS = ['read','draft.write','definition.activate','execution.request','decision.record','release.request'] as const;
export type Permission = typeof PERMISSIONS[number];
export interface Principal { readonly id: string; readonly projects: readonly string[]; readonly permissions: readonly Permission[]; readonly revision: number; readonly expiresAt: string; }
export const tokenDigest = (token: string): string => createHash('sha256').update(token).digest('hex');

export function ensurePrivateRoot(root: string): void {
  if (!isAbsolute(root) || resolve(root) !== root || root === parse(root).root) reject('UNSAFE_STATE', 'A canonical absolute private directory is required');
  const parent = dirname(root);
  if (realpathSync(parent) !== parent) reject('UNSAFE_STATE', 'State ancestors must not be symlinks');
  try { mkdirSync(root, { mode: 0o700 }); } catch (e) { if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e; }
  const stat = lstatSync(root);
  if (!stat.isDirectory() || stat.isSymbolicLink() || stat.uid !== process.getuid?.() || (stat.mode & 0o777) !== 0o700) reject('UNSAFE_STATE', 'State directory must be private and owned by this OS user');
}
export function privateFile(path: string, create = false): void {
  if (create) {
    try { const fd = openSync(path, constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY | constants.O_NOFOLLOW, 0o600); closeSync(fd); }
    catch (e) { if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e; }
  }
  const stat = lstatSync(path);
  if (!stat.isFile() || stat.isSymbolicLink() || stat.uid !== process.getuid?.() || stat.nlink !== 1 || (stat.mode & 0o777) !== 0o600) reject('UNSAFE_STATE', 'Private regular owned file required');
}
export function readPrivateJson(path: string): unknown {
  privateFile(path);
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const stat = fstatSync(fd);
    if (stat.size > 131072 || stat.nlink !== 1 || stat.uid !== process.getuid?.() || (stat.mode & 0o777) !== 0o600) reject('UNSAFE_AUTH', 'Invalid protected credential configuration');
    return JSON.parse(readFileSync(fd, 'utf8')) as unknown;
  } catch { return reject('UNSAFE_AUTH', 'Protected credential configuration could not be read', 503); }
  finally { closeSync(fd); }
}
export interface Credential extends Principal { readonly tokenDigest: string; }
function credentials(value: unknown, workspaceId: string): readonly Credential[] {
  const config = record(value); exact(config, ['schema','workspaceId','principals']);
  if (config.schema !== 'runtime-auth/v1' || config.workspaceId !== workspaceId || !Array.isArray(config.principals) || config.principals.length > 128) reject('UNSAFE_AUTH', 'Credential configuration does not match this workspace', 503);
  const ids = new Set<string>(), tokens = new Set<string>();
  return config.principals.map(v => {
    const p = record(v); exact(p, ['id','projects','permissions','revision','expiresAt','tokenDigest']);
    const id = slug(p.id), hash = string(p.tokenDigest);
    if (ids.has(id) || tokens.has(hash) || !/^[a-f0-9]{64}$/.test(hash)) reject('UNSAFE_AUTH', 'Duplicate or invalid principal', 503);
    ids.add(id); tokens.add(hash);
    if (!Array.isArray(p.projects) || !p.projects.length || p.projects.length > 1000 || !Array.isArray(p.permissions) || !p.permissions.length || !Number.isSafeInteger(p.revision) || Number(p.revision) < 1) reject('UNSAFE_AUTH', 'Invalid principal scope', 503);
    const projects = p.projects.map(slug);
    const permissions = p.permissions.map(v => {
      if (!PERMISSIONS.includes(v as Permission)) return reject('UNSAFE_AUTH', 'Unknown permission', 503);
      return v as Permission;
    });
    const expiresAt = string(p.expiresAt);
    if (new Set(projects).size !== projects.length || new Set(permissions).size !== permissions.length || !Number.isFinite(Date.parse(expiresAt))) reject('UNSAFE_AUTH', 'Invalid principal metadata', 503);
    return Object.freeze({ id, tokenDigest: hash, projects: Object.freeze(projects), permissions: Object.freeze(permissions), revision: Number(p.revision), expiresAt });
  });
}
/** Operator-only bootstrap; no remote endpoint can create credentials or widen scope. */
export function initializeCredentials(root: string, workspaceId: string, principals: readonly Credential[]): void {
  ensurePrivateRoot(root); slug(workspaceId);
  const value = { schema: 'runtime-auth/v1', workspaceId, principals };
  credentials(value, workspaceId);
  const fd = openSync(join(root, 'auth.json'), constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
  try { writeFileSync(fd, canonical(value)); fsyncSync(fd); } finally { closeSync(fd); }
}
export function assertCredentials(root: string, workspaceId: string): void { credentials(readPrivateJson(join(root,'auth.json')),workspaceId); }
/** Current authority metadata only; never return or export stored token digests. */
export function currentPrincipal(root:string,workspaceId:string,id:string):Principal|null {
  const found=credentials(readPrivateJson(join(root,'auth.json')),workspaceId).find(p=>p.id===id);
  if(!found)return null;
  const {tokenDigest:unused,...principal}=found;return Object.freeze(principal);
}
export function authenticate(root: string, workspaceId: string, authorization: string | undefined, now = Date.now()): Principal {
  if (!authorization || !/^Bearer [a-zA-Z0-9_-]{32,256}$/.test(authorization)) return reject('UNAUTHENTICATED', 'A valid service credential is required', 401);
  const actual = Buffer.from(tokenDigest(authorization.slice(7)), 'hex');
  const principal = credentials(readPrivateJson(join(root, 'auth.json')), workspaceId).find(p => timingSafeEqual(actual, Buffer.from(p.tokenDigest, 'hex')));
  if (!principal || Date.parse(principal.expiresAt) <= now) return reject('UNAUTHENTICATED', 'A valid service credential is required', 401);
  const { tokenDigest: unused, ...publicPrincipal } = principal;
  return Object.freeze(publicPrincipal);
}
export function authorize(principal: Principal, projectId: string, permission: Permission, now = Date.now()): void {
  slug(projectId);
  if (Date.parse(principal.expiresAt) <= now || !principal.projects.includes(projectId) || !principal.permissions.includes(permission)) reject('FORBIDDEN', 'Current project permission is required', 403);
}

export interface HostConnection {
  schema:'runtime-host-connection/v1';origin:string;workspaceId:string;projectId:string;
  principalId:string;serviceId:string;version:string;tokenRef:string;
}
export function localOrigin(value:unknown):string{
  let url:URL;try{url=new URL(string(value,2048));}catch{return reject('INVALID_URL','Use the exact loopback Runtime origin');}
  if(url.protocol!=='http:'||!['127.0.0.1','localhost'].includes(url.hostname)||url.username||url.password||url.search||url.hash||url.pathname!=='/'||!url.port)reject('INVALID_URL','Use the exact loopback Runtime origin');
  return url.origin;
}
function protectedPath(path:string):void{
  if(!isAbsolute(path)||resolve(path)!==path||realpathSync(path)!==path)reject('UNSAFE_AUTH','Use a canonical protected local configuration file',503);
}

/** The operator installs this file in the private service root. Browser input
 * cannot select a registry, journal or grant. Recheck it on every snapshot. */
export function projectMonitorRegistration(root:string,workspaceId:string,actor:Principal,projectId:string){
  authorize(actor,projectId,'read');
  const path=join(root,'project-monitor.json');
  if(!lstatSync(path,{throwIfNoEntry:false}))return;
  protectedPath(path);
  const config=record(readPrivateJson(path));
  exact(config,['schema','workspaceId','projects']);
  if(config.schema!=='runtime-project-monitor-registry/v1'||config.workspaceId!==workspaceId||
     !Array.isArray(config.projects)||config.projects.length>128)return;
  const entries=config.projects.map(record);
  const invalid=():never=>reject('MONITOR_REGISTRATION','Cannot verify the local project monitor',503);
  if(new Set(entries.map(entry=>slug(entry.projectId))).size!==entries.length)return invalid();
  const entry=entries.find(item=>item.projectId===projectId);
  if(!entry)return;
  exact(entry,['projectId','readers','expiresAt','ledgerPath','ledgerId','bindingDigest','dev','ino']);
  if(!Array.isArray(entry.readers)||!entry.readers.length||entry.readers.length>128)return invalid();
  const readers=new Map<string,number>();
  for(const item of entry.readers){
    const reader=record(item);
    exact(reader,['principalId','revision']);
    const id=slug(reader.principalId);
    if(readers.has(id)||!Number.isSafeInteger(reader.revision)||Number(reader.revision)<1)return invalid();
    readers.set(id,Number(reader.revision));
  }
  if(readers.get(actor.id)!==actor.revision)return;
  const current=currentPrincipal(root,workspaceId,actor.id);
  if(!current||current.revision!==actor.revision)return;
  authorize(current,projectId,'read');
  const expiresAt=string(entry.expiresAt,64);
  if(!expiresAt.endsWith('Z')||!(Date.parse(expiresAt)>Date.now()))return invalid();
  const ledgerId=string(entry.ledgerId,64),bindingDigest=string(entry.bindingDigest,64);
  if(!/^[a-f0-9]{64}$/.test(ledgerId)||!/^[a-f0-9]{64}$/.test(bindingDigest))return invalid();
  const ledgerPath=string(entry.ledgerPath,4096),folder=dirname(ledgerPath);
  if(basename(ledgerPath)!=='journal.sqlite3'||basename(folder)!==projectId)return invalid();
  protectedPath(ledgerPath);
  for(const dir of [root,folder,dirname(folder)]){
    const stat=lstatSync(dir);
    if(!stat.isDirectory()||stat.uid!==process.getuid?.()||(stat.mode&0o777)!==0o700)return invalid();
  }
  privateFile(ledgerPath);
  const stat=lstatSync(ledgerPath,{bigint:true});
  if(String(stat.dev)!==entry.dev||String(stat.ino)!==entry.ino)return invalid();
  // Only the controller's rollback journal profile is supported. WAL readers
  // can create shared-memory files even on an otherwise read-only connection.
  for(const suffix of ['-journal','-wal','-shm']){
    if(lstatSync(ledgerPath+suffix,{throwIfNoEntry:false}))return invalid();
  }
  const fd=openSync(ledgerPath,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try{
    const file=fstatSync(fd,{bigint:true}),header=Buffer.alloc(20);
    if(file.dev!==stat.dev||file.ino!==stat.ino||readSync(fd,header,0,20,0)!==20||
       header.toString('ascii',0,16)!=='SQLite format 3\0'||header[18]!==1||header[19]!==1)return invalid();
  }finally{closeSync(fd);}
  return {projectId,ledgerPath,ledgerId,bindingDigest,expiresAt,dev:entry.dev,ino:entry.ino};
}

export function readHostConnection(path:string):HostConnection{
  protectedPath(path);const v=record(readPrivateJson(path));exact(v,['schema','origin','workspaceId','projectId','principalId','serviceId','version','tokenRef']);
  if(v.schema!=='runtime-host-connection/v1'||localOrigin(v.origin)!==v.origin)reject('INVALID_CONNECTION','Invalid Runtime Host connection');
  slug(v.workspaceId);slug(v.projectId);slug(v.principalId);string(v.serviceId,128);string(v.version,128);protectedPath(string(v.tokenRef,4096));return v as unknown as HostConnection;
}
/** Credentials stay in their protected file. No token is part of the plugin
 * manifest, a URL, an argument, project YAML, or a returned service identity. */
export function hostHeaders(connection:HostConnection):{Authorization:string}{
  protectedPath(connection.tokenRef);const c=record(readPrivateJson(connection.tokenRef));exact(c,['schema','workspaceId','principalId','projectId','token']);
  if(c.schema!=='runtime-client-credential/v1'||c.workspaceId!==connection.workspaceId||c.projectId!==connection.projectId||c.principalId!==connection.principalId||! /^[A-Za-z0-9_-]{32,256}$/.test(string(c.token,256)))reject('CREDENTIAL_SCOPE','Runtime credential differs from the exact connection',403);
  return{Authorization:'Bearer '+c.token};
}
