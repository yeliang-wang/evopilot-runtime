import { mainV011 } from './roadmap-v011.mjs';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { mainV010 } from './roadmap-v010.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const raw = process.argv.slice(2);
const packageVersion = JSON.parse(readFileSync(new URL('../package.json',import.meta.url),'utf8')).version;
const args = raw[0] === '--release' && ['0.10.0','0.11.0'].includes(raw[1])
  ? ['--release','--version',raw[1],...raw.slice(2)]
  : raw[0] === '--check' && !raw.includes('--version') && ['0.10.0','0.11.0'].includes(packageVersion)
    ? [...raw,'--version','0.11.0']
    : raw;
const intent = args[args.indexOf('--intent') + 1];
const version = args.includes('--version') ? args[args.indexOf('--version') + 1] : null;
if (version === '0.11.0' || intent?.startsWith('runtime-v0.11/')) mainV011(root, args);
else if (version === '0.10.0' || intent?.startsWith('runtime-v0.10/')) mainV010(root, args);
else if (version !== null) {
  process.stdout.write(JSON.stringify({status:'UNKNOWN', reasons:['Unsupported governance version'], productAcceptance:'NOT_EVALUATED', releaseAuthorized:false}) + '\n');
  process.exitCode = 1;
} else {
  const {governanceMain} = await import('../dist/governance.js');
  governanceMain(root, args);
}
